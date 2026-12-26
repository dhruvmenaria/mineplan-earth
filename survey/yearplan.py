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


def _layout(g, d, inside, on=None, stand=None, kept=None, beside=None, lowest=-np.inf):
    """The benches inside `inside`. on: cells taken by the haul road (with the half face at its edge), standing at `stand` with
    `kept` metres of cover dug; beside: the cover that may be dug next to it, down to its level; no floor below `lowest` is dug."""
    dug_ok = inside & np.isfinite(g.z)
    fresh = ~g.worked & (d.cover_m > 0)
    head = np.where(fresh, g.z - d.cover_m, g.z)                 # the top of the mineral
    cover = np.zeros(g.z.shape)
    free = dug_ok if on is None else dug_ok & ~on
    start = free
    if d.cover_m > 0:
        n = max(1, math.ceil(d.cover_m / d.cover_bench_h - 1e-9))
        h = d.cover_m / n
        run = h / math.tan(math.radians(d.cover_face_deg)) if d.cover_face_deg < 90 else 0.0
        edge = fresh & ~dug_ok
        if on is not None:                                       # cover left under the road is a wall of cover like the edge
            edge |= on & fresh & (kept < d.cover_m - EPS)
        dist = _edge_distance(edge, g.cell)
        for i in range(n):
            cover += np.where(dist >= i * (d.cover_berm_w + run) + run / 2 - EPS, h, 0.0)
        room = np.clip(np.where(np.isfinite(g.z), g.z, 0) - max(d.floor_rl, lowest), 0, None)
        if on is not None:
            cover = np.maximum(cover, beside)
        cover = np.where(fresh & free, np.minimum(cover, room), 0.0)
        start = free & (dist >= n * run + (n - 1) * d.cover_berm_w + d.ahead_m - EPS)
    rock = head.copy()
    if on is not None:
        rock[on], cover[on] = stand[on], kept[on]
    top = rock[start].max(initial=-np.inf)
    if not np.isfinite(top) or top <= d.floor_rl + EPS:
        return rock, cover
    for j in range(math.ceil((top - d.floor_rl) / d.bench_h - 1e-9) - 1, -1, -1):
        level = d.floor_rl + j * d.bench_h
        if level < lowest - EPS:
            break
        ok = start & (rock > level + EPS)
        if d.face_run > 0:                                       # the first crest stays inside the limit
            ok &= _far(~start & (rock > level + EPS) & (True if on is None else ~on), d.face_run / 2, g.cell)
        ok &= _far(rock > level + d.bench_h + EPS, d.berm_w + d.face_run, g.cell)
        if d.min_width > 0 and ok.any():                         # only where a machine of this width fits
            low = ok | (rock <= level + EPS)
            r = d.min_width / 2 - g.cell / 2
            core = _far(~low, r, g.cell)
            ok &= ~_far(core, r + g.cell, g.cell) if core.any() else False
        rock = np.where(ok, level, rock)
    return rock, cover


def bench(g, d, inside, road=None):
    """Lay out the pit inside `inside`. Returns (rock, cover): the mineral surface after digging and the metres of cover
    dug, on the grid. A larger `inside` never digs less anywhere. road (survey.haulroad.Laid): nothing is dug below its surface,
    the benches beneath keep their berm from it, and no floor below its lower end is dug."""
    rock, cover = _layout(g, d, inside)
    if road is None:
        return rock, cover
    on, head = road.on, np.where(~g.worked & (d.cover_m > 0), g.z - d.cover_m, g.z)
    now = np.where(on, np.maximum(surface(g, d, rock, cover), np.minimum(road.level, g.z)), np.inf)   # dug to the road, no deeper
    kept = np.where(on, np.clip(g.z - now, 0, cover), 0.0) if d.cover_m > 0 else np.zeros(g.z.shape)
    fixed = np.minimum(head, now)
    stand = np.where(on & (road.level > g.z + EPS), road.level, fixed)                                 # on fill over lower ground
    beside = np.clip(g.z - road.near, 0, cover) if d.cover_m > 0 else None
    rock2, cover2 = _layout(g, d, inside, on, stand, kept, beside, road.bottom)
    if not road.whole:
        return np.where(on, fixed, rock2), cover2
    most = np.maximum(rock, road.over(g, d))                     # beside the road nothing stands more than one bench above it
    trim = ~on & (rock2 > most + EPS)
    return np.where(on, fixed, np.where(trim, most, rock2)), np.where(trim, np.maximum(cover, cover2), cover2)


def surface(g, d, rock, cover):
    """The level of the ground after digging, cover that is still there included."""
    return np.where(~g.worked & (d.cover_m > 0), rock + (d.cover_m - cover), rock)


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
         tick=None, road=None, fill=None):
    """The year-wise draft. target_t: ROM tonnes a year (None: what the pit holds, shared evenly over the years);
    max_t: the most ROM a year may have. Returns a dict with 'years' (a row each), 'total', 'findings', and the grids
    under 'grid' (year-end surfaces) for drawing. tick(fraction) may raise to cancel. road: survey.haulroad.HaulRoad;
    fill: survey.backfill.Fill (None: not in the plan)."""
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
    if road is not None:
        road.check()
    if fill is not None:
        fill.check(d)
    g = Ground(dem, limit, worked, margin_m=d.berm_w + d.face_run + 5, max_cells=max_cells)
    if g.cell > min(d.berm_w, d.cover_berm_w or d.berm_w) / 2:
        raise SurveyError(f"This pit is too large to draw {min(d.berm_w, d.cover_berm_w or d.berm_w):g} m benches in one plan (the grid "
                          f"would be {g.cell:.2f} m). Plan a smaller part of it.")
    reach = _reach(g, start)
    head = np.where(~g.worked & (d.cover_m > 0), g.z - d.cover_m, g.z)
    finite = np.isfinite(g.z)

    def rom(rock):
        return float((head - rock)[finite].sum() * g.area * d.density)
    tick(0.02)
    way, without = None, None
    if road is not None:
        from survey.haulroad import lay
        without = rom(bench(g, d, g.inside)[0])
        if without > 0:
            way = lay(g, d, road, lambda: tick(0.03))
    tick(0.05)
    last_rock, last_cover = bench(g, d, g.inside, way)
    holds = rom(last_rock)
    if holds <= 0:
        raise SurveyError("With these benches no mineral can be dug inside this pit limit: the limit is too narrow, the cover too "
                          "thick, or the floor too high.")
    if way is not None and holds < 0.05 * without:
        raise SurveyError(f"This haul road leaves hardly anything to dig: {holds:,.0f} t of {without:,.0f} t. Try a steeper gradient, a tighter turn, a "
                          "narrower road or another place to enter, or leave the haul road blank.")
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
                rock, cov = bench(g, d, g.inside & (reach <= mid), way)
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
            if holds - rom(now[0]) < 1:                           # nothing is left for a year of its own
                now, r1 = (last_rock, last_cover), r_max
        rows.append(dict(_year(g, d, name, prev, now, max_t), advance_m=r1 - r0))
        ends.append(now)
        done, r0, prev = rom(now[0]), r1, now
        if holds - done < 1:
            break
    tick(0.95)
    fills = None
    if fill is not None:
        from survey.backfill import place
        fills = place(g, d, ends, rows, way, fill)
    if way is not None:
        for r, e in zip(rows, ends):
            r["road_rl"], r["road_m"] = _road_at(g, d, way, *e)
    out = {"years": rows, "holds_t": holds, "left_t": max(0.0, holds - done), "target_t": want, "max_t": max_t, "asked_years": years,
           "start": start, "cell_m": g.cell, "design": d.to_dict(), "total": _total(rows, d),
           "road": None if way is None else dict(width=road.width, grade=road.grade, radius=road.radius, way=way.way, length_m=way.length,
                                                 bottom=way.bottom, reached=way.reached, slid=way.slid, without_t=without,
                                                 fill_m3=float(np.clip(way.level - g.z, 0, None)[way.on & np.isfinite(g.z)].sum() * g.area),
                                                 line=[[round(v, 3) for v in q] for q in way.line]),
           "grid": {"ground": g, "head": head, "ends": ends, "road": way, "fills": fills}}
    out["findings"] = _findings(g, d, dem, out, share, target_t)
    if fills is not None:
        from survey.backfill import findings
        out["findings"] = findings(g, d, rows, fills, fill) + out["findings"]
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


def _road_at(g, d, way, rock, cover):
    """(level, metres along it) down to which the road is made at a year end, without a gap from the top."""
    s = surface(g, d, rock, cover)
    gap = way.on & np.isfinite(way.chain) & (s > np.maximum(way.level, 0) + 0.05) & (g.z > way.level + EPS)
    end = min(way.length, float(way.chain[gap].min())) if gap.any() else way.length
    line = np.array(way.line)
    return float(np.interp(end, line[:, 3], line[:, 2])), end


def _total(rows, d):
    keys = ["rom_t", "saleable_t", "mineral_m3", "cover_m3", "topsoil_m3", "waste_m3"] + (
        ["dump_room_m3", "topsoil_room_m3"] if d.swell is not None else []) + (
        ["waste_loose_m3", "backfill_m3"] if rows and "backfill_m3" in rows[0] else [])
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
    out += _road_findings(p) + [
            "The floor, the cover and the recovery are as stated by the user; mineral at depth is not proved by a survey."]
    return out


def _road_findings(p):
    r = p["road"]
    if r is None:
        return ["No haul road ramp is designed: a ramp needs room and takes mineral out of the figures."]
    out = [f"Haul road {r['width']:g} m wide at 1 in {r['grade']:g}, {r['length_m']:,.0f} m long, {r['way']} down to RL {r['line'][-1][2]:g}. It leaves "
           f"{r['without_t'] - p['holds_t']:,.0f} t standing ({100 * (1 - p['holds_t'] / r['without_t']):.0f} % of this pit)."]
    if not r["reached"]:
        out.append(f"The road finds no room to go below RL {r['line'][-1][2]:g}, so no floor below RL {r['bottom']:g} is dug or counted. A steeper "
                   "gradient, a tighter turn or a narrower road reaches deeper.")
    if r["slid"] > 0:
        out.append(f"From the place stated the road gets stuck, so it enters {r['slid']:,.0f} m further along the edge.")
    late, deep = [], np.inf
    for y in p["years"]:
        deep = min(deep, np.inf if y["deepest_rl"] is None else y["deepest_rl"])
        if y["road_rl"] > deep + 0.05:
            late.append((y["year"], y["road_rl"], deep))
    if late:
        out.append(f"The road is made as the digging reaches it. At the end of {late[0][0]} it is down to RL {late[0][1]:.1f} and the floor is at RL "
                   f"{late[0][2]:g}" + (f"; the same holds in {len(late)} years, last in {late[-1][0]}" if len(late) > 1 else "")
                   + f". Until then a temporary ramp is needed inside the working: {max(q[1] - q[2] for q in late) * r['grade']:,.0f} m long at 1 in "
                   f"{r['grade']:g} at its longest. It is not in the figures, and if the working has no room for it, the years must be shared out otherwise.")
    if r["fill_m3"] > 20:
        out.append(f"The road needs about {r['fill_m3']:,.0f} m³ of fill where the ground is already lower than the road, without the slopes at its sides.")
    out.append("The road's width, gradient and turn are as stated: confirm them against the Metalliferous Mines Regulations and the trucks used. The "
               "width must hold the drain and the safety bund too.")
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
def replan(dem, limit, worked, rec):
    """Work a saved plan out again from what was typed, to draw it. Refused when it does not give the saved figures."""
    from survey.gcp import parse_coordinate
    typed = rec["typed"]
    n = lambda k: parse_coordinate(typed[k], False, "x") if (typed.get(k) or "").strip() else None
    road, fill = rec.get("road_spec"), rec.get("fill_spec")
    if road:
        from survey.haulroad import HaulRoad
        road = HaulRoad(**dict(road, at=tuple(road["at"]) if road.get("at") else None))
    if fill:
        from survey.backfill import Fill
        fill = Fill(**fill)
    p = plan(dem, limit, Design(**rec["design"]), rec["asked_years"], rec["start"], n("target_t"), n("max_t"), worked,
             typed.get("first_year", ""), road=road or None, fill=fill or None)
    if [y["year"] for y in p["years"]] != [y["year"] for y in rec["years"]] or \
            abs(p["total"]["rom_t"] - rec["total"]["rom_t"]) > 1 + 1e-6 * rec["total"]["rom_t"]:
        raise SurveyError("The saved plan does not come out the same now. Work it out again in step 7.")
    return p


def _outlines(g, code, min_m2=5.0):
    """[(code, polygon)] of a grid of whole numbers (0 = nothing); neighbours share exactly the same edge."""
    import rasterio.features as RF
    import shapely
    from affine import Affine
    from shapely.geometry import shape
    if not code.any():
        return []
    s = g.surf
    t = Affine(s.dx, 0, s.x0, 0, -s.dy, s.y0)
    got = [(shape(q), int(v)) for q, v in RF.shapes(code.astype(np.int32), mask=code > 0, connectivity=4, transform=t)]
    geoms = shapely.coverage_simplify([q for q, _v in got], 1.5 * g.cell)
    return [(v, q) for q, (_o, v) in zip(geoms, got) if q.geom_type == "Polygon" and q.area >= min_m2]


def opened(p):
    """[(year index, polygon)]: the ground by the year in which it is first dug, cover included. No overlaps."""
    g = p["grid"]["ground"]
    ok, code = np.isfinite(g.z), np.zeros(g.z.shape, np.int32)
    for i, (rock, cov) in reversed(list(enumerate(p["grid"]["ends"]))):
        dug = ok & ((cov > EPS) | (np.where(ok, p["grid"]["head"], 0) - np.where(ok, rock, 0) > EPS))
        code[dug] = i + 1
    return [(v - 1, q) for v, q in _outlines(g, code)]


ROAD = 1_000_000                                                 # the haul road in a grid of floor numbers


def _shapes(p, code, min_m2=5.0):
    """[{'what' (cover | floor | road), 'rl' (of a floor, else None), 'geom'}] of a grid of floor numbers."""
    g, d = p["grid"]["ground"], p["design"]
    return [{"what": "cover" if v == 1 else "road" if v == ROAD else "floor",
             "rl": None if v in (1, ROAD) else d["floor_rl"] + (v - 2) * d["bench_h"], "geom": q} for v, q in _outlines(g, code, min_m2)]


def _floors(p, rock, dug, bare):
    """Floor numbers: 1 where only cover is off (bare), 2 and up for the benches where mineral is dug, ROAD on the haul road."""
    d, way = p["design"], p["grid"].get("road")
    code = np.zeros(rock.shape, np.int32)
    code[bare] = 1
    code[dug] = 2 + np.maximum(0, np.round((rock[dug] - d["floor_rl"]) / d["bench_h"])).astype(np.int32)
    if way is not None:
        code[way.on & (dug | bare)] = ROAD
    return code


def road_shape(p, i=None):
    """The haul road as made by the end of year i (None: the whole road): {'line' [(x, y, rl)], 'geom' (polygon), 'rl'}; None when there
    is none yet."""
    from shapely.geometry import LineString
    r = p.get("road")
    if r is None:
        return None
    end = r["length_m"] if i is None else p["years"][i]["road_m"]
    line = [q for q in r["line"] if q[3] <= end + 0.01]                # chainages are rounded to the millimetre
    if len(line) < 3 or line[-1][3] <= r["radius"] * math.pi / 2 + r["width"] / 2:                 # only the way in, not dug yet
        return None
    flat = LineString([q[:2] for q in line])
    return {"line": [q[:3] for q in line], "geom": flat.simplify(0.1).buffer(r["width"] / 2, cap_style="flat").buffer(0), "rl": line[-1][2]}


def fill_shapes(p, i):
    """The waste filled back by the end of year i: [{'geom', 'rl' (its highest level)}]."""
    fills = p["grid"].get("fills")
    if fills is None:
        return []
    g, on = p["grid"]["ground"], fills[i] > 0.05
    if not on.any():
        return []
    top = float((_final(p) + fills[i])[on].max())
    return [{"geom": q, "rl": top} for _v, q in _outlines(g, on.astype(np.int32))]


def _final(p):
    """The surface when the last year is dug, without any fill (0 where there are no heights)."""
    g = p["grid"]["ground"]
    return np.where(np.isfinite(g.z), surface(g, Design(**p["design"]), *p["grid"]["ends"][-1]), 0.0)


def end_shapes(p, i):
    """The dug ground at the end of year i as polygons by floor level: see _shapes ('rl' None: only cover is off, or the road)."""
    rock, cov = p["grid"]["ends"][i]
    ok = np.isfinite(p["grid"]["ground"].z)
    dug = ok & (np.where(ok, p["grid"]["head"], 0) - np.where(ok, rock, 0) > EPS)
    return _shapes(p, _floors(p, rock, dug, ok & (cov > EPS)))


def section_years(p, d, x, y, z):
    """What each year digs and fills along a section: [{'year', 'cover_m2', 'mineral_m2', 'fill_m2', 'pieces': [{'kind' (cover |
    mineral | fill), 'chainage', 'top', 'bottom'}]}]. d, x, y, z: chainage, place and measured level of the points along the line."""
    g, s = p["grid"]["ground"], p["grid"]["ground"].surf
    c, r = np.floor((x - s.x0) / s.dx).astype(int), np.floor((s.y0 - y) / s.dy).astype(int)
    h, w = g.z.shape
    on = (c >= 0) & (r >= 0) & (c < w) & (r < h) & np.isfinite(z)
    c, r = np.clip(c, 0, w - 1), np.clip(r, 0, h - 1)
    on &= np.isfinite(g.z[r, c])
    ground = np.where(on, g.z[r, c], 0.0)
    at = lambda a: np.where(on, a[r, c], 0.0)
    before = (p["grid"]["head"], np.zeros(g.z.shape))
    out, fills, put = [], p["grid"].get("fills"), np.zeros(len(z))
    under = at(_final(p)) if fills is not None else None
    for n, (name, now) in enumerate(zip([q["year"] for q in p["years"]], p["grid"]["ends"])):
        r0, c0, r1, c1 = at(before[0]), at(before[1]), at(now[0]), at(now[1])
        pieces, area = [], {"cover": 0.0, "mineral": 0.0, "fill": 0.0}
        had, put = put, at(fills[n]) if fills is not None else put
        extra = () if fills is None else (("fill", put - had, under + put, under + had),)
        for kind, cut, top, bottom in (("cover", c1 - c0, np.where(c0 <= EPS, z, ground - c0), ground - c1),
                                       ("mineral", r0 - r1, np.where(r0 >= ground - EPS, z, r0), r1), *extra):
            hit = on & (cut > EPS)
            for run in np.split(np.arange(len(d)), np.nonzero(np.diff(hit.astype(int)))[0] + 1):
                if not hit[run[0]]:
                    continue
                t, b = np.maximum(top[run], bottom[run]), bottom[run]
                # a face lies between two points: each piece reaches half way to its neighbour, so none is left out
                lo, hi = (d[max(run[0] - 1, 0)] + d[run[0]]) / 2, (d[run[-1]] + d[min(run[-1] + 1, len(d) - 1)]) / 2
                dd, t, b = np.r_[lo, d[run], hi], np.r_[t[0], t, t[-1]], np.r_[b[0], b, b[-1]]
                area[kind] += float(np.trapezoid(t - b, dd))
                pieces.append({"kind": kind, "chainage": dd.tolist(), "top": t.tolist(), "bottom": b.tolist()})
        out.append({"year": name, "cover_m2": area["cover"], "mineral_m2": area["mineral"], "fill_m2": area["fill"], "pieces": pieces})
        before = now
    return out


def year_shapes(p, i, min_m2=5.0):
    """What year i dug, as polygons in the elevation model's CRS: see _shapes."""
    g = p["grid"]["ground"]
    before = p["grid"]["ends"][i - 1] if i else (p["grid"]["head"], np.zeros(g.z.shape))
    rock, cov = p["grid"]["ends"][i]
    ok = np.isfinite(g.z)
    cut = ok & (np.where(ok, before[0], 0) - np.where(ok, rock, 0) > EPS)
    out = _shapes(p, _floors(p, rock, cut, ok & (cov - before[1] > EPS)), min_m2)
    return sorted(out, key=lambda q: (q["rl"] is None, q["rl"] or 0))


__all__ = ["Design", "Ground", "OLD_PIT", "SIDES", "bench", "plan", "faces_ok", "dump_room", "waste_balance", "year_shapes", "end_shapes", "opened",
           "road_shape", "fill_shapes", "surface",
           "section_years", "replan",
           "year_names"]
