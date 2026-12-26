"""The waste dump of the year-wise plan (survey.yearplan), built up in terraces year by year.

MCDR 2017 rule 37(5) asks that a dump be terraced and stabilised. How the shape is worked out here, on a grid:

* The foot stays inside the drawn area. From every place on its edge the side rises at the stated slope, from the ground there.
* Terrace levels are counted from the lowest foot up, a terrace height apart, the last one at the stated top. Above each level the next
  side starts a terrace width further in. On a hillside the dump leans on the ground behind it.
* With a narrowest working width stated, a terrace is only built where its flat top is that wide.
* The dump is built one terrace height at a time over the whole area, from the bottom up; within one it moves on from the stated side,
  with a tipping face at the same slope. Waste is never moved again.

The waste of a year is what the pit gives, loosened by the swell factor, without the topsoil and without what is filled back.
Not in it: a ramp up the dump, drains and walls at its foot, settling, the strength of the ground and of the dump.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from survey.raster import SurveyError
from survey.terrain import read_surface
from survey.yearplan import EPS, PLAN_CELLS, SIDES, _edge_distance, _far

NEAR_PIT = "pit side"
THIN = 0.05                                                      # less than this is not drawn or counted as covered
SMOOTH = 3                                                       # cells: its edges run slowly across the grid and would show as steps


@dataclass(frozen=True)
class Dump:
    """What the user states. lift_m and berm_m both None: one side slope without terraces."""
    top_rl: float
    slope_deg: float
    lift_m: float | None = None
    berm_m: float | None = None
    start: str = NEAR_PIT

    def check(self):
        def need(v, name, lo, hi):
            if v is None or not math.isfinite(v):
                raise SurveyError(f"State the {name}.")
            if not lo <= v <= hi:
                raise SurveyError(f"The {name} must be between {lo:g} and {hi:g}, not {v:g}.")
        need(self.top_rl, "top level of the dump (RL)", -500, 9000)
        need(self.slope_deg, "side slope of the dump (degrees)", 10, 45)
        if self.lift_m is not None or self.berm_m is not None:
            need(self.lift_m, "height of the dump's terraces (m)", 1, 50)
            need(self.berm_m, "width of the dump's terraces (m)", 1, 100)
        if self.start != NEAR_PIT and self.start not in SIDES:
            raise SurveyError("Choose where the dumping starts.")
        return self

    @property
    def rise(self):
        return math.tan(math.radians(self.slope_deg))


class Heap:
    """The dump on its own grid. z: the ground today; levels: the terraces; tops: the surface when each of them is full; rooms: the m³
    below each; years: the surface at the end of each year (filled in by build)."""

    def __init__(self, dem, area, spec, limit=None, width=0.0, max_cells=PLAN_CELLS):
        import cv2
        spec.check()
        if area.geom_type != "Polygon" or not area.is_valid:
            raise SurveyError("The dump must be one valid polygon.")
        s = self.surf = read_surface(dem, area.bounds, max_cells=max_cells)
        self.spec, self.width, self.years = spec, width, []
        self.cell, self.area = (s.dx + s.dy) / 2, s.cell_area
        have = np.isfinite(s.z)
        want = s.share_inside(area) >= 0.5
        if limit is not None:                                    # never on the pit itself
            want &= s.share_inside(limit) < 0.5
        self.no_data_m2 = float((want & ~have).sum() * self.area)
        ok = want & have
        ok[[0, -1], :] = ok[:, [0, -1]] = False                  # at the edge of the model there is no ground to stand on
        if not ok.any():
            raise SurveyError("The elevation model has no data on this dump area, or all of it lies on the pit.")
        if have.all():
            self.z = s.z.astype(float)
        else:                                                    # a gap counts as ground at the level of its nearest neighbour
            _d, lab = cv2.distanceTransformWithLabels((~have).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            known = np.zeros(int(lab.max()) + 1)
            known[lab[have]] = s.z[have]
            self.z = np.where(have, np.nan_to_num(s.z), known[lab])
        self.ok = ok
        self.ring = (cv2.dilate(ok.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & ~ok
        self.foot = float(self.z[self.ring].min())
        self.levels, self.tops = self._shape(spec.top_rl)
        self.rooms = [self.volume(t) for t in self.tops]
        if self.rooms[-1] <= 0:
            raise SurveyError(f"Nothing fits on this dump area up to RL {spec.top_rl:g}: the ground is as high as that already, or the area is too "
                              "narrow for the stated slope and working width.")

    def volume(self, top):
        return float((top - self.z)[self.ok].sum() * self.area)

    def _levels(self, top):
        h = self.spec.lift_m
        if h is None or self.foot + h >= top:
            return [top]
        first = self.foot + h
        if h >= 2:
            first = math.floor(first * 2 + 1e-9) / 2             # whole or half metres: easier to set out, and never higher than stated
        n = math.ceil((top - first) / h - 1e-9)
        if n > 60:
            raise SurveyError(f"Up to RL {top:g} this dump would need {n + 1} terraces. Use higher terraces.")
        return [first + k * h for k in range(n)] + [top]

    def _side(self, top):
        """The highest surface that keeps the slope from every foot at the edge; feet are taken in steps, each at its lowest."""
        lv = self.z[self.ring]
        if lv.min() >= top:
            return np.full(self.z.shape, np.inf)
        lo, hi = float(lv.min()), min(float(lv.max()), top)
        k = np.floor((self.z - lo) / max(0.1, (hi - lo) / 60) + 1e-9)
        out = np.full(self.z.shape, np.inf)
        for i in np.unique(k[self.ring & (self.z < top)]):
            here = self.ring & (k == i)
            out = np.minimum(out, float(self.z[here].min()) + self.spec.rise * _edge_distance(here, self.cell))
        return out

    def _shape(self, top):
        levels, rise, side = self._levels(top), self.spec.rise, self._side(top)
        now, tops = self.z, []
        for n, level in enumerate(levels):
            cap, base = np.minimum(level, side), self.ok
            if n:
                under = levels[n - 1]
                low = (self.ok | self.ring) & (now < under - 0.01)
                cap = np.minimum(cap, under + rise * np.clip(_edge_distance(low, self.cell) - self.spec.berm_m, 0, None))
                base = self.ok & (now >= under - 0.01)
            if self.width > 0:                                   # only where the flat top is wide enough to work on, square corners included
                flat = base & (cap >= level - 0.01)
                r = self.width / 2 - self.cell / 2
                core = flat & _far(~(flat | (base & (self.z >= level))), r, self.cell)
                fits = flat & ~_far(core, 1.5 * r + self.cell, self.cell) if core.any() else np.zeros_like(flat)
                if not fits.any():
                    cap = self.z
                elif (fits != flat).any():
                    cap = np.minimum(cap, level - rise * _edge_distance(fits, self.cell))
            now = np.where(base, np.maximum(now, cap), now)
            tops.append(now)
        return levels, tops

    def at(self, volume, way):
        """The surface when `volume` m³ lie on it. way: metres along the direction of dumping, on the grid."""
        if volume <= 0:
            return self.z.copy()
        if volume >= self.rooms[-1]:
            return self.tops[-1]
        n = next(i for i, v in enumerate(self.rooms) if v > volume)
        before, full, level = self.tops[n - 1] if n else self.z, self.tops[n], self.levels[n]
        grow = lambda r: np.maximum(before, np.minimum(full, level - self.spec.rise * np.clip(way - r, 0, None)))
        w = way[self.ok]
        lo, hi = float(w.min()) - (level - float(self.z[self.ok].min())) / self.spec.rise - self.cell, float(w.max())
        for _i in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self.volume(grow(mid)) <= volume else (lo, mid)
        return grow(lo)

    def build(self, amounts, pit=None):
        """The surface at the end of each year from the loose m³ of each year; what does not fit is left out. Returns the rows."""
        ex, ny = SIDES.get(self.spec.start, (0, 0))
        X, Y = np.meshgrid(*self.surf.centres())
        if self.spec.start == NEAR_PIT:                          # away from the pit
            m = (float(X[self.ok].mean()), float(Y[self.ok].mean()))
            ex, ny = (pit.centroid.x - m[0], pit.centroid.y - m[1]) if pit is not None else (0, 1)
        k = math.hypot(ex, ny) or 1.0
        way = -(X * ex + Y * ny) / k
        total, was, rows, self.years = 0.0, 0.0, [], []
        for a in amounts:
            total += a
            top = self.at(total, way)
            on = self.ok & (top - self.z > THIN)
            have = self.volume(top)
            rows.append({"dump_m3": have - was, "dump_rl": float(top[on].max()) if on.any() else None,
                         "dump_area_m2": float(on.sum() * self.area),
                         "dump_ready_m2": float((on & (self.tops[-1] - top < 0.01)).sum() * self.area)})
            self.years.append(top)
            was = have
        return rows

    def shape_ok(self, top):
        """A separate check of a finished surface: no side steeper than stated, a terrace of full width at every level, nothing above
        the top or below the ground. Written differently from _shape on purpose."""
        import cv2
        t, on = top, self.ok & (top - self.z > THIN)
        if (t < self.z - 1e-6).any() or (t[on] > self.spec.top_rl + 1e-6).any() or (np.abs(t - self.z)[~self.ok] > 1e-9).any():
            return False
        for axis, d in ((0, self.surf.dy), (1, self.surf.dx)):
            for s in (1, -1):
                fall = t - np.roll(t, s, axis)
                if (fall[on] > self.spec.rise * d + 0.02).any():
                    return False
        if self.spec.berm_m is None:
            return True
        r = int(math.floor(self.spec.berm_m / self.cell - 1 + 1e-6))
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        disc = (xx ** 2 + yy ** 2 <= r * r).astype(np.uint8)
        seen = np.where(self.ok | self.ring, t, 1e6).astype(np.float32)
        near = cv2.erode(seen, disc, borderType=cv2.BORDER_CONSTANT, borderValue=1e6)
        return not any((on & (t > level + 0.05) & (near < level - 0.05)).any() for level in self.levels[:-1])

    def higher(self, need):
        """The lowest top level at which `need` m³ fit on this area with the same slope and terraces; None when no height is enough."""
        step, best = self.spec.lift_m or 2.0, self.rooms[-1]
        for j in range(1, 13):
            top = self.spec.top_rl + j * step
            room = self.volume(self._shape(top)[1][-1])
            if room >= need:
                return top
            if room <= best * 1.001:
                return None
            best = room
        return None


def add_dump(p, dem, area, spec, limit, lease=None):
    """Put each year's waste of a plan on the dump: adds dump_* to its rows, the Heap to its grid and the findings (first in the list).
    lease: the lease boundary as a polygon. Returns the Heap."""
    d = p["design"]
    heap = Heap(dem, area, spec, limit, d["min_width"])
    out = _place(p, area, limit)
    if d["swell"] is None:
        out.insert(0, "State the swell factor: without it the room the waste takes on the dump is not known, and the dump is not built up.")
    else:
        rows = p["years"]
        for r, q in zip(rows, heap.build([r["dump_room_m3"] for r in rows], limit)):
            r.update(q)
        p["total"]["dump_m3"] = sum(r["dump_m3"] for r in rows)
        p["grid"]["dump"] = heap
        out = _findings(p, heap, out)
        bad = [r["year"] for r, t in zip(rows, heap.years) if not heap.shape_ok(t)]
        if bad:
            out.insert(0, f"INTERNAL CHECK FAILED for {', '.join(bad)}: the dump is steeper than stated or lacks a terrace. Do not use this plan.")
    if lease is not None and area.difference(lease).area > 1:
        out.insert(0, f"{area.difference(lease).area:,.0f} m² of the dump lies OUTSIDE the lease boundary.")
    if heap.no_data_m2 > 0:
        out.append(f"No height data over {heap.no_data_m2:,.0f} m² of the dump area: nothing is dumped there.")
    p["findings"] = out + p["findings"]
    return heap


def _place(p, area, limit):
    over = area.intersection(limit).area
    if over > 1:
        return [f"{over:,.0f} m² of the dump lies inside the pit limit and is not used. RMMCR 2017 rule 29(23) allows dumping there only as "
                "simultaneous backfilling."]
    return []


def _findings(p, heap, out):
    s, rows, need = heap.spec, p["years"], 0.0
    room, all_ = heap.rooms[-1], sum(r["dump_room_m3"] for r in rows)
    for r in rows:
        need += r["dump_room_m3"]
        r["dump_need_total_m3"] = need
        if need > room * (1 + 1e-9) + 1:
            top = heap.higher(all_)
            out.insert(0, f"The dump is full in {r['year']}: it holds {room:,.0f} m³ and the waste needs {all_:,.0f} m³ by the end of the plan. "
                       + (f"On this area it fits with the top at RL {top:g}." if top is not None else
                          "No greater height makes it fit on this area: draw a larger one, or fill more back."))
            break
    end, last = heap.years[-1], rows[-1]
    if last["dump_rl"] is None:
        return out + ["Nothing goes to the dump in these years."]
    height = last["dump_rl"] - heap.foot
    flat = sum(1 for v in heap.levels if v < last["dump_rl"] - 0.05)
    out.append(f"By the end of the plan the dump covers {last['dump_area_m2']:,.0f} m² and reaches RL {last['dump_rl']:.1f}, {height:.1f} m above its lowest foot"
               + (f", with {flat} terrace{'s' * (flat > 1)} {s.berm_m:g} m wide." if s.lift_m is not None and flat else "."))
    peak = float(heap.tops[-1][heap.ok & (heap.tops[-1] - heap.z > THIN)].max())
    if peak < s.top_rl - THIN:
        out.append(f"The stated top of RL {s.top_rl:g} is never reached: the area is so narrow that the sides meet at RL {peak:.1f}.")
    if heap.width <= 0:
        out.append("No narrowest working width is stated, so a terrace of the dump may be too narrow for a truck to turn.")
    if s.lift_m is None:
        out.append("The dump has no terraces: MCDR 2017 rule 37(5) asks that dumps be terraced. State a terrace height and width.")
    if last["dump_ready_m2"] > 1:
        out.append(f"{last['dump_ready_m2']:,.0f} m² of its sides and terraces are finished by then and can be planted (MCDR 2017 rule 37(5)); "
                   "topsoil may be used for that (rule 36(2)).")
    gap = p["grid"]["ground"].limit.distance(_outline(heap, end))
    if gap < height:
        out.append(f"The dump stands {gap:,.0f} m from the pit limit and is {height:.0f} m high: RMMCR 2017 rule 29(22) asks that it be away from the "
                   "workings, without a figure.")
    t = p["total"]
    if t["cover_m3"] - t["topsoil_m3"] > 1 and t["waste_m3"] > 1:
        out.append("Overburden and mineral rejects go on this one dump. MCDR 2017 rule 37(1) asks for separate dumps: ask whether they must be apart.")
    out.append("The ground under the dump must first be proved for mineral (MCDR 2017 rule 14(4)) and its foot secured against washing out (rule "
               "37(2)). No ramp, drain or wall is designed, and its stability is not checked.")
    return out


def _outline(heap, top):
    import shapely
    from survey.yearplan import _outlines
    return shapely.union_all([g for _v, g in _outlines(heap, (heap.ok & (top - heap.z > THIN)).astype(np.int32), 0, SMOOTH)])


# --------------------------------------------------------------------------------------------------- for drawing
def dump_shapes(p, i):
    """The dump at the end of year i: [{'what' ('flat' | 'slope'), 'rl' (of a flat part), 'geom'}]. A flat part ends at the crest of the
    side below it and at the foot of the one above."""
    from survey.yearplan import _outlines
    heap = p["grid"].get("dump")
    if heap is None:
        return []
    top = heap.years[i]
    on = heap.ok & (top - heap.z > THIN)
    code = on.astype(np.int32)
    for n, level in enumerate(heap.levels):
        code[on & (np.abs(top - level) < 0.02)] = n + 2
    return [{"what": "slope" if v == 1 else "flat", "rl": None if v == 1 else heap.levels[v - 2], "geom": q} for v, q in _outlines(heap, code, smooth=SMOOTH)]


def dumped(p, i):
    """Where waste is put on the dump in year i, as polygons."""
    from survey.yearplan import _outlines
    heap = p["grid"].get("dump")
    if heap is None:
        return []
    before = heap.years[i - 1] if i else heap.z
    return [q for _v, q in _outlines(heap, (heap.ok & (heap.years[i] - before > THIN)).astype(np.int32), smooth=SMOOTH)]


def dump_foot(p, i):
    """The foot of the dump at the end of year i: closed lines [(x, y, ground level)]."""
    heap = p["grid"].get("dump")
    g = _outline(heap, heap.years[i]) if heap is not None else None
    if g is None or g.is_empty:
        return []
    s, out = heap.surf, []
    for part in getattr(g, "geoms", [g]):
        for ring in (part.exterior, *part.interiors):
            x, y = np.array(ring.coords).T
            c = np.clip(((x - s.x0) / s.dx).astype(int), 0, heap.z.shape[1] - 1)
            r = np.clip(((s.y0 - y) / s.dy).astype(int), 0, heap.z.shape[0] - 1)
            out.append([(float(a), float(b), float(v)) for a, b, v in zip(x, y, heap.z[r, c])])
    return out


__all__ = ["Dump", "Heap", "NEAR_PIT", "add_dump", "dump_shapes", "dumped", "dump_foot"]
