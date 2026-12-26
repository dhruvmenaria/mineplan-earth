"""A first draft of a year-wise working plan inside a pit limit the user drew, on the measured ground.

The pit is laid out in benches, and the cover (topsoil, soil, kankar, overburden) is dug in benches of its own ahead
of the mineral, as RMMCR 2017 rule 29(19) and MCDR 2017 rule 13 ask. Every year-end pit follows the same bench rules as
the final one, not only the last.

How a pit is laid out on the grid (bench():):

* Cover lies `cover_m` thick on ground that is not yet worked. From the pit's edge inwards it is dug in benches of at
  most `cover_bench_h`, each followed by a berm; the mineral starts `ahead_m` behind the foot of the last one.
* Mineral benches have level floors every `bench_h` metres up from the deepest floor. A place is dug down to a floor only
  when nothing nearer than one berm plus one bench face stands more than one bench above that floor. So no face is
  higher than one bench and no berm is narrower than stated, also beside an old pit wall or on sloping ground.
* Faces are drawn upright at the middle of the sloping face, which keeps the volume right; the first crest is set back so
  that the sloping face stays inside the pit limit.

How the years are cut (plan()): the working moves away from the old pit, or from one side, and each year ends where the
year's tonnes are reached. A year never gets more than its target; the grid makes it slightly less. Mineral, cover,
topsoil, waste and the dump room they need are measured year by year on the ground.

Not in this draft, and said with every result: haul road ramps, ground water, grade, geology below the surface, blasting
and slope stability. The floor and the thickness of the cover are what the user stated. It is a starting point for the
mining engineer, not a mine plan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields

import numpy as np

from survey.raster import SurveyError
from survey.terrain import read_surface

PLAN_CELLS = 250_000
SIDES = {"north": (0, 1), "north-east": (1, 1), "east": (1, 0), "south-east": (1, -1), "south": (0, -1),
         "south-west": (-1, -1), "west": (-1, 0), "north-west": (-1, 1)}
OLD_PIT = "old pit"
EPS = 1e-6


@dataclass(frozen=True)
class Design:
    """Everything the user states. Nothing here has a default except what is optional."""
    floor_rl: float
    bench_h: float
    berm_w: float
    face_deg: float
    cover_m: float
    density: float
    recovery_pct: float
    topsoil_m: float = 0.0
    cover_bench_h: float | None = None
    cover_berm_w: float | None = None
    cover_face_deg: float | None = None
    ahead_m: float | None = None
    min_width: float = 0.0
    swell: float | None = None

    def check(self):
        def need(v, name, lo, hi):
            if v is None or not math.isfinite(v):
                raise SurveyError(f"State the {name}.")
            if not lo <= v <= hi:
                raise SurveyError(f"The {name} must be between {lo:g} and {hi:g}, not {v:g}.")
        need(self.floor_rl, "deepest floor (RL)", -500, 9000)
        need(self.bench_h, "bench height (m)", 0.5, 30)
        need(self.berm_w, "bench width (m)", 0.5, 100)
        need(self.face_deg, "slope of the bench face (degrees)", 30, 90)
        need(self.cover_m, "thickness of the cover (m; 0 if there is none)", 0, 200)
        need(self.density, "density (t/m³)", 0.5, 6)
        need(self.recovery_pct, "recovery (%)", 1, 100)
        need(self.topsoil_m, "thickness of the topsoil (m)", 0, 20)
        need(self.min_width, "narrowest working width (m)", 0, 200)
        if self.topsoil_m > self.cover_m:
            raise SurveyError("The topsoil is part of the cover: it cannot be thicker than the cover.")
        if self.cover_m > 0:
            need(self.cover_bench_h, "bench height in the cover (m)", 0.5, 30)
            need(self.cover_berm_w, "bench width in the cover (m)", 0.5, 100)
            need(self.cover_face_deg, "slope of the cover face (degrees)", 20, 90)
            need(self.ahead_m, "distance the cover is kept ahead of the mineral (m)", 0.5, 200)
        if self.swell is not None:
            need(self.swell, "swell factor", 1, 3)
        return self

    @property
    def face_run(self):
        return self.bench_h / math.tan(math.radians(self.face_deg)) if self.face_deg < 90 else 0.0

    def to_dict(self):
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _far(standing, reach, cell):
    """Cells whose centre is at least `reach` metres from the edge of every standing cell."""
    import cv2
    if reach <= 0 or not standing.any():
        return ~standing
    d = cv2.distanceTransform((~standing).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return d * cell - cell / 2 >= reach - EPS


def _edge_distance(standing, cell):
    import cv2
    if not standing.any():
        return np.full(standing.shape, np.inf, np.float32)
    d = cv2.distanceTransform((~standing).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return np.maximum(d * cell - cell / 2, 0)


class Ground:
    """The planning grid: levels, the pit limit and the ground that is already worked."""

    def __init__(self, dem, limit, worked=(), margin_m=30.0, max_cells=PLAN_CELLS):
        try:
            import cv2  # noqa: F401
        except ImportError as exc:
            raise SurveyError("The year-wise plan needs the package opencv-python-headless (see requirements-survey.txt).") from exc
        if limit.geom_type != "Polygon" or not limit.is_valid:
            raise SurveyError("The pit limit must be one valid polygon.")
        self.surf = read_surface(dem, limit.bounds, margin=3 + math.ceil(margin_m / min(dem.cell)), max_cells=max_cells)
        s = self.surf
        if abs(s.dx - s.dy) > 0.02 * max(s.dx, s.dy):
            raise SurveyError(f"{dem.name} has cells that are not square ({s.dx:.3f} × {s.dy:.3f} m).")
        self.cell, self.area = (s.dx + s.dy) / 2, s.cell_area
        self.z = np.where(np.isfinite(s.z), s.z, np.inf)          # no data: treated as standing ground, never dug
        self.inside = s.share_inside(limit) >= 0.5
        self.worked = np.zeros(self.z.shape, bool)
        for w in worked:
            if w.intersects(limit.buffer(margin_m)):
                self.worked |= s.share_inside(w) >= 0.5
        self.limit = limit
        self.no_data_m2 = float((self.inside & ~np.isfinite(self.z)).sum() * self.area)
        if not (self.inside & np.isfinite(self.z)).any():
            raise SurveyError("The elevation model has no data inside this pit limit.")


def bench(g, d, inside):
    """Lay out the pit inside `inside`. Returns (rock, cover): the mineral surface after digging and the metres of cover
    dug, on the grid. A larger `inside` never digs less anywhere."""
    dug_ok = inside & np.isfinite(g.z)
    fresh = ~g.worked & (d.cover_m > 0)
    head = np.where(fresh, g.z - d.cover_m, g.z)                 # the top of the mineral
    cover = np.zeros(g.z.shape)
    start = dug_ok
    if d.cover_m > 0:
        n = max(1, math.ceil(d.cover_m / d.cover_bench_h - 1e-9))
        h = d.cover_m / n
        run = h / math.tan(math.radians(d.cover_face_deg)) if d.cover_face_deg < 90 else 0.0
        dist = _edge_distance(fresh & ~dug_ok, g.cell)
        for i in range(n):
            cover += np.where(dist >= i * (d.cover_berm_w + run) + run / 2 - EPS, h, 0.0)
        room = np.clip(np.where(np.isfinite(g.z), g.z, 0) - d.floor_rl, 0, None)
        cover = np.where(fresh & dug_ok, np.minimum(cover, room), 0.0)
        start = dug_ok & (dist >= n * run + (n - 1) * d.cover_berm_w + d.ahead_m - EPS)
    rock = head.copy()
    top = rock[start].max(initial=-np.inf)
    if not np.isfinite(top) or top <= d.floor_rl + EPS:
        return rock, cover
    for j in range(math.ceil((top - d.floor_rl) / d.bench_h - 1e-9) - 1, -1, -1):
        level = d.floor_rl + j * d.bench_h
        ok = start & (rock > level + EPS)
        if d.face_run > 0:                                       # the first crest stays inside the limit
            ok &= _far(~start & (rock > level + EPS), d.face_run / 2, g.cell)
        ok &= _far(rock > level + d.bench_h + EPS, d.berm_w + d.face_run, g.cell)
        if d.min_width > 0 and ok.any():                         # only where a machine of this width fits
            low = ok | (rock <= level + EPS)
            r = d.min_width / 2 - g.cell / 2
            core = _far(~low, r, g.cell)
            ok &= ~_far(core, r + g.cell, g.cell) if core.any() else False
        rock = np.where(ok, level, rock)
    return rock, cover


def _reach(g, start):
    """How far the working has moved when it gets to each cell (m), from the old pit or from one side."""
    if start == OLD_PIT:
        old = g.worked & g.inside
        if not old.any():
            raise SurveyError("No accepted 'disturbed / excavated ground' polygon lies inside this pit limit, so the plan cannot "
                              "start from the old pit. Draw and accept it, or start from a side.")
        # from the middle of the old pit to its edge, then outwards: a wide old pit is not deepened all at once
        r = np.where(old, -_edge_distance(~old, g.cell), _edge_distance(old, g.cell))
        return r - r[g.inside].min()
    if start not in SIDES:
        raise SurveyError(f"Unknown starting place {start!r}.")
    x, y = np.meshgrid(*g.surf.centres())
    ex, ny = SIDES[start]
    along = -(ex * x + ny * y) / math.hypot(ex, ny)              # grows away from the starting side
    along = along + 1e-4 * (x - x.mean() if ny else y - y.mean())  # cells of one row are taken one after the other
    return along - along[g.inside].min()


def year_names(first, years):
    """'2027-28', '2028-29', … from a first year such as 2027 or '2027-28'; 'Year 1', … when it is not stated."""
    t = str(first or "").strip()
    if not t:
        return [f"Year {i + 1}" for i in range(years)]
    try:
        y = int(t[:4])
        ok = 1990 <= y <= 2100 and (len(t) == 4 or (len(t) == 7 and t[4] in "-–/" and int(t[5:]) == (y + 1) % 100))
    except ValueError:
        ok = False
    if not ok:
        raise SurveyError(f"'{first}' is not a plan year. Write it like 2027-28.")
    return [f"{y + i}-{(y + i + 1) % 100:02d}" for i in range(years)]


def plan(dem, limit, design, years, start=OLD_PIT, target_t=None, max_t=None, worked=(), first_year="", max_cells=PLAN_CELLS,
         tick=None):
    """The year-wise draft. target_t: ROM tonnes a year (None: what the pit holds, shared evenly over the years);
    max_t: the most ROM a year may have. Returns a dict with 'years' (a row each), 'total', 'findings', and the grids
    under 'grid' (year-end surfaces) for drawing. tick(fraction) may raise to cancel."""
    d = design.check()
    if not (isinstance(years, int) and 1 <= years <= 30):
        raise SurveyError("The plan must cover 1 to 30 years.")
    names = year_names(first_year, years)
    for v, n in ((target_t, "yearly target"), (max_t, "yearly limit")):
        if v is not None and not v > 0:
            raise SurveyError(f"The {n} must be more than 0 tonnes.")
    if target_t is not None and max_t is not None and target_t > max_t + EPS:
        raise SurveyError(f"The yearly target ({target_t:,.0f} t) is more than the yearly limit ({max_t:,.0f} t).")
    tick = tick or (lambda f: None)
    g = Ground(dem, limit, worked, margin_m=d.berm_w + d.face_run + 5, max_cells=max_cells)
    if g.cell > min(d.berm_w, d.cover_berm_w or d.berm_w) / 2:
        raise SurveyError(f"This pit is too large to draw {min(d.berm_w, d.cover_berm_w or d.berm_w):g} m benches in one plan (the grid "
                          f"would be {g.cell:.2f} m). Plan a smaller part of it.")
    reach = _reach(g, start)
    head = np.where(~g.worked & (d.cover_m > 0), g.z - d.cover_m, g.z)
    finite = np.isfinite(g.z)

    def rom(rock):
        return float((head - rock)[finite].sum() * g.area * d.density)
    tick(0.05)
    last_rock, last_cover = bench(g, d, g.inside)
    holds = rom(last_rock)
    if holds <= 0:
        raise SurveyError("With these benches no mineral can be dug inside this pit limit: the limit is too narrow, the cover too "
                          "thick, or the floor too high.")
    share = target_t is None
    want = holds / years if share else target_t
    if max_t is not None:
        want = min(want, max_t)
    rows, ends, done, r0 = [], [], 0.0, 0.0
    prev = (head, np.zeros(g.z.shape))
    r_max = float(reach[g.inside].max()) + g.cell
    for i, name in enumerate(names):
        if holds - done <= want * (1 + 1e-9) or (share and i == years - 1 and holds - done <= (max_t or np.inf)):
            now, r1 = (last_rock, last_cover), r_max
        else:
            lo, hi, now = r0, r_max, None
            while hi - lo > g.cell / 6 or now is None:            # the furthest face that does not go over the target
                mid = (lo + hi) / 2
                rock, cov = bench(g, d, g.inside & (reach <= mid))
                if rom(rock) - done <= want:
                    lo, now = mid, (rock, cov)
                else:
                    hi = mid
                if hi - lo < 1e-3:
                    now = now or prev
                    break
                tick(0.05 + 0.85 * (i + (1 - (hi - lo) / (r_max - r0 + EPS))) / years)
            r1 = lo
            if rom(now[0]) - done <= 0:
                raise SurveyError(f"{want:,.0f} t a year is less than the smallest step of this working in {name}. Use a higher target, "
                                  "fewer years, or another starting place.")
        rows.append(dict(_year(g, d, name, prev, now, max_t), advance_m=r1 - r0))
        ends.append(now)
        done, r0, prev = rom(now[0]), r1, now
        if holds - done < 1:
            break
    tick(0.95)
    out = {"years": rows, "holds_t": holds, "left_t": max(0.0, holds - done), "target_t": want, "max_t": max_t, "asked_years": years,
           "start": start, "cell_m": g.cell, "design": d.to_dict(), "total": _total(rows, d),
           "grid": {"ground": g, "head": head, "ends": ends}}
    out["findings"] = _findings(g, d, dem, out, share, target_t)
    bad = [names[i] for i, (rock, _c) in enumerate(ends) if not faces_ok(g, d, head, rock)]
    if bad:
        out["findings"].insert(0, f"INTERNAL CHECK FAILED for {', '.join(bad)}: a face is higher than one bench. Do not use this plan.")
    return out


def _year(g, d, name, before, after, max_t):
    ok = np.isfinite(g.z)
    rock = np.where(ok, before[0] - after[0], 0.0)
    cov = after[1] - before[1]
    top = np.minimum(after[1], d.topsoil_m) - np.minimum(before[1], d.topsoil_m)
    mineral, cover, topsoil = (float(v.sum() * g.area) for v in (rock, cov, top))
    moved = (rock > EPS) | (cov > EPS)
    cut = rock > EPS
    waste = mineral * (1 - d.recovery_pct / 100)
    t = mineral * d.density
    return {"year": name, "rom_t": t, "saleable_t": t * d.recovery_pct / 100, "mineral_m3": mineral, "cover_m3": cover,
            "topsoil_m3": topsoil, "waste_m3": waste, "area_m2": float(moved.sum() * g.area),
            "deepest_rl": float(after[0][cut].min()) if cut.any() else None,
            "dump_room_m3": None if d.swell is None else (cover - topsoil + waste) * d.swell,
            "topsoil_room_m3": None if d.swell is None else topsoil * d.swell,
            "stripping": (cover / t) if t > 0 else None, "over_limit": bool(max_t is not None and t > max_t * (1 + 1e-9))}


def _total(rows, d):
    keys = ["rom_t", "saleable_t", "mineral_m3", "cover_m3", "topsoil_m3", "waste_m3"] + (
        ["dump_room_m3", "topsoil_room_m3"] if d.swell is not None else [])
    return {k: sum(r[k] for r in rows) for k in keys}


def faces_ok(g, d, head, rock):
    """A separate check of a finished surface: around every dug place, nothing within one berm width may stand more than
    one bench above it. Written differently from bench() on purpose."""
    import cv2
    dug = np.isfinite(g.z) & (head - rock > EPS)
    if not dug.any():
        return True
    r = int(math.floor(d.berm_w / g.cell + 1e-6))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    disc = ((xx ** 2 + yy ** 2) * g.cell ** 2 <= d.berm_w ** 2 + EPS).astype(np.uint8)
    solid = np.where(np.isfinite(rock), rock, d.floor_rl - 1e3) - d.floor_rl       # no-data cells are not judged here
    around = cv2.dilate(solid.astype(np.float32), disc, borderType=cv2.BORDER_CONSTANT, borderValue=-1e4)
    return bool((around[dug] - solid[dug] <= d.bench_h + 0.01).all())


def _findings(g, d, dem, p, share, target_t):
    out = []
    n = len(p["years"])
    if share and p["max_t"] is not None and p["left_t"] > 1:
        out.append(f"The yearly limit leaves {p['left_t']:,.0f} t of this pit for after the plan.")
    if not share and n < p["asked_years"]:
        out.append(f"The pit is worked out in {p['years'][-1]['year']}, year {n} of {p['asked_years']}: it holds {p['holds_t']:,.0f} t, "
                   f"and the target asks for {target_t * p['asked_years']:,.0f} t.")
    elif not share and p["years"][-1]["rom_t"] < 0.9 * target_t:
        out.append(f"The last year reaches only {p['years'][-1]['rom_t']:,.0f} t: the pit is worked out.")
    thin = [y for y in p["years"] if y["advance_m"] < d.min_width]
    if thin:
        w = min(thin, key=lambda y: y["advance_m"])
        out.append(f"In {len(thin)} year(s) the working moves out less than the {d.min_width:g} m stated as the narrowest working width (only "
                   f"{w['advance_m']:.1f} m in {w['year']}): start from one side, or take more tonnes in fewer years.")
    straight = float(np.where(g.inside & np.isfinite(g.z), np.clip(p["grid"]["head"] - d.floor_rl, 0, None), 0).sum() * g.area * d.density)
    if straight > p["holds_t"] * 1.01:
        out.append(f"The benches and berms leave {straight - p['holds_t']:,.0f} t standing in the walls ({100 * (1 - p['holds_t'] / straight):.0f} % of "
                   "what a straight-down figure would claim).")
    if d.berm_w < d.bench_h or (d.cover_m > 0 and d.cover_berm_w < d.cover_bench_h):
        out.append("A bench is narrower than it is high: confirm it against the Metalliferous Mines Regulations and the mine's permission.")
    if g.no_data_m2 > 0:
        out.append(f"No height data over {g.no_data_m2:,.0f} m² of the pit limit: nothing is dug there or close to it.")
    if g.surf.native is False:
        out.append(f"Worked out on {g.cell:.2f} m cells averaged from the elevation model.")
    if dem.kind != "DTM":
        out.append("The heights are from a DSM or an unknown model: trees, sheds and vehicles inside the pit are counted as ground.")
    out += ["No haul road ramp is designed: a ramp needs room and takes mineral out of the figures.",
            "The floor, the cover and the recovery are as stated by the user; mineral at depth is not proved by a survey."]
    return out


# ------------------------------------------------------------------------------------------------------- waste
def dump_room(dem, area, top_rl, slope_deg, max_cells=PLAN_CELLS):
    """How much a dump on `area` can hold: sides rising from its edge at slope_deg up to a flat top at top_rl, measured
    above the present ground. {'room_m3', 'top_m2', 'highest_m'}."""
    from survey.terrain import _base
    if area.geom_type != "Polygon" or not area.is_valid:
        raise SurveyError("The dump must be one valid polygon.")
    if top_rl is None or not math.isfinite(top_rl):
        raise SurveyError("State the top level of the dump (RL).")
    if slope_deg is None or not 10 <= slope_deg <= 45:
        raise SurveyError("State the side slope of the dump, between 10 and 45 degrees.")
    s = read_surface(dem, area.bounds, max_cells=max_cells)
    share = s.share_inside(area)
    ok = np.isfinite(s.z) & (share > 0)
    if not ok.any():
        raise SurveyError("The elevation model has no data on this dump area.")
    foot, _rms = _base(s, area, "edge surface", None)
    cell = (s.dx + s.dy) / 2
    side = foot + _edge_distance(share <= 0, cell) * math.tan(math.radians(slope_deg))
    top = np.minimum(side, top_rl)
    fill = np.where(ok, np.clip(top - np.nan_to_num(s.z), 0, None), 0) * share
    return {"room_m3": float(fill.sum() * s.cell_area), "highest_m": float(fill.max()),
            "top_m2": float(((side >= top_rl) & ok).sum() * s.cell_area)}


def waste_balance(p, room_m3, dump, limit):
    """Findings on the dump: enough room year by year, and not on the pit (RMMCR 2017 rule 29(23))."""
    out, need = [], 0.0
    for r in p["years"]:
        if r["dump_room_m3"] is None:
            return ["State the swell factor to check the dump room."]
        need += r["dump_room_m3"]
        r["dump_need_total_m3"] = need
        if need > room_m3 * (1 + 1e-9) and not out:
            out.append(f"The dump is full in {r['year']}: it holds {room_m3:,.0f} m³ and the waste needs {p['total']['dump_room_m3']:,.0f} m³ by "
                       "the end of the plan.")
    over = dump.intersection(limit).area
    if over > 1:
        out.append(f"{over:,.0f} m² of the dump lies inside the pit limit. RMMCR 2017 rule 29(23) allows that only as simultaneous "
                   "backfilling.")
    return out


# --------------------------------------------------------------------------------------------------- for drawing
def year_shapes(p, i, min_m2=5.0):
    """What year i dug, as polygons: [{'rl' (floor, None for cover only), 'geom'}] in the elevation model's CRS."""
    import rasterio.features as RF
    import shapely
    from affine import Affine
    from shapely.geometry import shape
    g, d = p["grid"]["ground"], p["design"]
    before = p["grid"]["ends"][i - 1] if i else (p["grid"]["head"], np.zeros(g.z.shape))
    rock, cov = p["grid"]["ends"][i]
    ok = np.isfinite(g.z)
    code = np.zeros(g.z.shape, np.int32)
    code[ok & (cov - before[1] > EPS)] = 1
    cut = ok & (np.where(ok, before[0], 0) - np.where(ok, rock, 0) > EPS)
    code[cut] = 2 + np.round((rock[cut] - d["floor_rl"]) / d["bench_h"]).astype(np.int32)
    if not code.any():
        return []
    s = g.surf
    t = Affine(s.dx, 0, s.x0, 0, -s.dy, s.y0)
    got = [(shape(q), int(v)) for q, v in RF.shapes(code, mask=code > 0, connectivity=4, transform=t)]
    geoms = shapely.coverage_simplify([q for q, _v in got], 1.5 * g.cell)
    out = [{"rl": None if v == 1 else d["floor_rl"] + (v - 2) * d["bench_h"], "geom": q} for q, (_o, v) in zip(geoms, got)
           if q.geom_type == "Polygon" and q.area >= min_m2]
    return sorted(out, key=lambda q: (q["rl"] is None, q["rl"] or 0))


__all__ = ["Design", "Ground", "OLD_PIT", "SIDES", "bench", "plan", "faces_ok", "dump_room", "waste_balance", "year_shapes",
           "year_names"]
