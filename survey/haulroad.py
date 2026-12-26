"""A haul road into the year-wise pit (survey.yearplan): laid down along the wall at the stated width, gradient and tightest turn.

lay() walks the centre line on the planning grid. From the place where the road enters, it keeps to the wall of the benched pit
and goes down at 1 in `grade`. Where the next bench down starts further in, it runs level across the berm until it can go on down.
At every step the whole width must lie on ground that the bench rules allow to be dug to the road's level, so the wall beside the
road keeps its benches and berms, and earlier turns of the road are walls like any other. Both ways round are tried;
the one that leaves more mineral to dig is kept.

The pit is then laid out again round the road (yearplan.bench): nothing is dug below its surface, and the benches beneath keep their berm
from its edge. Floors that the road cannot reach are not dug, and the plan says how much that leaves.

The road is a first draft: no superelevation, passing places, drains or safety bunds of its own (the stated width must hold
them), and no check against a regulation, because none of the texts read gives a figure.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from survey.raster import SurveyError
from survey.yearplan import EPS, SIDES, _edge_distance, bench, surface

STEPS = 12_000


@dataclass(frozen=True)
class HaulRoad:
    """What the user states. at: (x, y) of the place it enters, in the elevation model's CRS; else side: a key of SIDES."""
    width: float
    grade: float                        # 1 in …
    radius: float                       # tightest turn, on the centre line
    side: str = ""
    at: tuple | None = None

    def check(self):
        for v, name, lo, hi in ((self.width, "width of the haul road (m)", 3, 40), (self.grade, "gradient of the haul road (1 in …)", 5, 40),
                                (self.radius, "tightest turn of the haul road (m)", 3, 100)):
            if v is None or not math.isfinite(v):
                raise SurveyError(f"State the {name}, or leave all the haul road fields blank for no road.")
            if not lo <= v <= hi:
                raise SurveyError(f"The {name} must be between {lo:g} and {hi:g}, not {v:g}.")
        if self.radius < self.width / 2 + 1:
            raise SurveyError(f"A road {self.width:g} m wide cannot turn on a centre line of {self.radius:g} m: at least {self.width / 2 + 1:g} m.")
        if self.at is None and self.side not in SIDES:
            raise SurveyError("Choose where the haul road enters the pit.")
        return self


@dataclass
class Laid:
    """The road on the planning grid."""
    on: np.ndarray                      # the cells it takes
    level: np.ndarray                   # its surface there (0 elsewhere)
    chain: np.ndarray                   # metres along it (inf elsewhere)
    bottom: float                       # no floor below this level is dug
    line: list = field(default_factory=list)      # [(x, y, rl, chainage)]
    way: str = ""
    reached: bool = True                # it gets down to the deepest floor
    whole: bool = True                  # False while it is being laid
    slid: float = 0.0                   # metres along the edge from the stated place to where it enters

    _near: np.ndarray | None = None
    _over: np.ndarray | None = None

    def over(self, g, d):
        """How low the ground beside the road is taken: within one berm's width of it at most one bench above the lowest road there,
        within two berms two benches, within three three; and never more than that much under the highest (inf elsewhere)."""
        import cv2
        if self._over is None:
            r = int(math.floor(d.berm_w / g.cell + 1e-6)) + 1
            yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
            disc = ((xx ** 2 + yy ** 2) * g.cell ** 2 <= d.berm_w ** 2 + EPS).astype(np.uint8)
            low, high = (np.where(self.on, self.level, v).astype(np.float32) for v in (1e6, -1e6))
            most, least = np.full(low.shape, np.inf), np.full(low.shape, -np.inf)
            for k in (1, 2, 3):
                low = cv2.erode(low, disc, borderType=cv2.BORDER_CONSTANT, borderValue=1e6)
                high = cv2.dilate(high, disc, borderType=cv2.BORDER_CONSTANT, borderValue=-1e6)
                most, least = np.minimum(most, low + k * d.bench_h), np.maximum(least, high - k * d.bench_h)
            self._over = np.where(most < 1e5, np.maximum(most, least), np.inf)
        return self._over

    @property
    def near(self):
        """For every cell of the grid, the level of the road at the nearest place on it."""
        import cv2
        if self._near is None:
            _d, lab = cv2.distanceTransformWithLabels((~self.on).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            level = np.zeros(lab.max() + 1)
            level[lab[self.on]] = self.level[self.on]
            self._near = level[lab]
        return self._near

    @property
    def length(self):
        return self.line[-1][3] if self.line else 0.0


def entry(limit, road, slide=0.0):
    """(point on the pit limit, unit vector into the pit) where the road enters; slide: metres along the limit from there."""
    from shapely.geometry import LineString, Point
    ring = limit.exterior
    if road.at is not None:
        s = ring.project(Point(road.at))
    else:
        c, (ex, ny) = limit.centroid, SIDES[road.side]
        n = 2 * max(limit.bounds[2] - limit.bounds[0], limit.bounds[3] - limit.bounds[1]) / math.hypot(ex, ny)
        hit = ring.intersection(LineString([(c.x, c.y), (c.x + ex * n, c.y + ny * n)]))
        pts = [q for q in getattr(hit, "geoms", [hit]) if not q.is_empty]
        s = ring.project(max((Point(q.coords[0]) for q in pts), key=c.distance)) if pts else 0.0
    s = (s + slide) % ring.length
    p = ring.interpolate(s)
    a, b = (ring.interpolate((s + k) % ring.length) for k in (-1.0, 1.0))
    t = np.array([b.x - a.x, b.y - a.y]) / (math.hypot(b.x - a.x, b.y - a.y) or 1.0)
    n = np.array([-t[1], t[0]])
    return np.array([p.x, p.y]), n if limit.contains(Point(p.x + 0.5 * n[0], p.y + 0.5 * n[1])) else -n


def _cover_run(d):
    if d.cover_m <= 0 or d.cover_face_deg >= 90:
        return 0.0
    return d.cover_m / max(1, math.ceil(d.cover_m / d.cover_bench_h - 1e-9)) / math.tan(math.radians(d.cover_face_deg))


class _NoTurn(SurveyError):
    pass


class _Walk:
    """One way round. Places are (u, v): metres right of and below the grid's corner."""

    def __init__(self, g, d, road, turn, tick, slide=0.0):
        self.g, self.d, self.r, self.tick = g, d, road, tick
        self.cell, self.half = g.cell, road.width / 2
        self.shoulder = self.half + max(d.face_run, _cover_run(d)) / 2       # the face beneath starts beyond the road's edge
        self.ds = max(g.cell, 0.5)
        shape = g.z.shape
        self.on, self.level = np.zeros(shape, bool), np.zeros(shape)
        self.chain, self.best = np.full(shape, np.inf), np.full(shape, np.inf)
        self.line, self.cache = [], {}
        self.flat_z = np.where(np.isfinite(g.z), g.z, 0).astype(np.float32)
        p, n = entry(g.limit, road, slide)
        s = g.surf
        self.p = np.array([p[0] - s.x0, s.y0 - p[1]])
        n = np.array([n[0], -n[1]])
        along = turn * np.array([-n[1], n[0]])
        self.dir = math.atan2(along[1], along[0])
        self.wall = 1.0 if np.dot(-n, [-math.sin(self.dir), math.cos(self.dir)]) > 0 else -1.0   # on which hand the wall is
        self.start = (self.p.copy(), n, along)
        k = np.linspace(1, -1, 9) * self.wall / road.radius
        # a step is safe when after it there is still a way on: one of these bends, for a third of a turn
        m = max(3, math.ceil(2.1 * road.radius / self.ds))
        self.k, self.safe = k, np.stack([self._arcs(k, m, q * self.wall / road.radius) for q in (-1, -0.5, 0, 0.5, 1)], axis=1)
        self.far = self._arcs(k, max(3, math.ceil(1.2 * road.radius / self.ds)), None)

    def _arcs(self, k, m, after):
        """Places reached from (0, 0) heading along u: a step with curvature k, then m − 1 more with `after` (None: k again)."""
        turn = np.column_stack([k] + [np.full(len(k), after) if after is not None else k] * (m - 1)) * self.ds
        a = np.cumsum(turn, axis=1) - turn / 2
        return np.stack([np.cumsum(np.cos(a), axis=1), np.cumsum(np.sin(a), axis=1)], axis=-1) * self.ds

    def _put(self, arcs):
        c, s = math.cos(self.dir), math.sin(self.dir)
        return arcs @ np.array([[c, s], [-s, c]]) + self.p

    def _read(self, a, q):
        import cv2
        uv = (q / self.cell - 0.5).astype(np.float32)
        return cv2.remap(np.asarray(a, np.float32), uv[..., 0].reshape(-1, 1), uv[..., 1].reshape(-1, 1), cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=0).reshape(q.shape[:-1])

    def _survey(self, upto):
        """Lay the pit out round the road up to this chainage: what stands now."""
        keep = self.on & (self.chain <= upto)
        part = Laid(keep, np.where(keep, self.level, 0), self.chain, -np.inf, whole=False) if keep.any() else None
        self.s = surface(self.g, self.d, *bench(self.g, self.d, self.g.inside, part))
        if part is not None:
            self.s = np.where(keep, np.maximum(self.s, self.level), self.s)                    # where the road is on fill
        self.steps = np.unique(self.s[np.isfinite(self.s)])
        self.ground = np.unique(self.g.z[self.g.inside & np.isfinite(self.g.z)])
        self.cache, self.seen = {}, self.at

    def _blocked(self, rl):
        """Where the road cannot be at this level: outside the limit, walls that must stand, ground more than a bench below it."""
        return ~self.g.inside | (self.s > rl + EPS) | (self.g.z < rl - self.d.bench_h - EPS)

    def _room(self, rl, signed=False):
        """Metres to the nearest place where the road cannot be; signed: below zero inside such a place."""
        key = (np.searchsorted(self.steps, rl + EPS), np.searchsorted(self.ground, rl - self.d.bench_h - EPS), signed)
        if key not in self.cache:
            no = self._blocked(rl)
            a = _edge_distance(no, self.cell)
            if signed:
                a = np.where(no, -_edge_distance(~no, self.cell) if (~no).any() else -1e3, a)
            if len(self.cache) > 8:
                self.cache.clear()
            self.cache[key] = np.minimum(a, 1e4).astype(np.float32)
        return self.cache[key]

    def _paint(self, rl):
        r = int(self.shoulder / self.cell) + 2
        c0, r0 = (int(q / self.cell) for q in self.p)
        ys, xs = slice(max(0, r0 - r), max(0, r0 + r + 1)), slice(max(0, c0 - r), max(0, c0 + r + 1))
        shape = self.on[ys, xs].shape
        if 0 in shape:
            return
        v, u = np.mgrid[ys.start:ys.start + shape[0], xs.start:xs.start + shape[1]]
        q = ((u + 0.5) * self.cell - self.p[0]) ** 2 + ((v + 0.5) * self.cell - self.p[1]) ** 2
        hit = (q <= self.shoulder ** 2 + EPS) & (q < self.best[ys, xs]) & self.g.inside[ys, xs] & np.isfinite(self.g.z[ys, xs])
        if rl is not None:
            hit &= (q <= self.half ** 2 + EPS) | (self.s[ys, xs] <= rl + EPS)
        self.best[ys, xs][hit] = q[hit]
        self.level[ys, xs][hit] = self.g.z[ys, xs][hit] if rl is None else rl
        self.chain[ys, xs][hit] = self.at
        self.on[ys, xs] |= hit

    def _note(self, rl):
        s = self.g.surf
        self.line.append((s.x0 + self.p[0], s.y0 - self.p[1], rl, self.at, self.dir))

    def _ground_here(self):
        return float(self._read(self.flat_z, self.p[None])[0])

    def _across(self, room, ok, base):
        """The turn for a level step across the berm: away from the wall, and back in time to run along the next wall."""
        off = -self.wall * math.atan2(math.sin(self.dir - base), math.cos(self.dir - base))          # how far it has turned from the wall
        if off > 0:
            n = max(1, round(off * self.r.radius / self.ds))
            back = self._put(self._arcs(self.k[:1], n, self.k[0]))[0, -1]
            if ok[0] and self._read(room, back[None])[0] >= self.half:
                return 0
        gain = self._read(room, self._put(self.far)[:, -1])
        return int(np.argmax(np.where(ok, gain, -np.inf)))

    def go(self):
        g, d, road = self.g, self.d, self.r
        (p0, n, along), self.at = self.start, 0.0
        m = max(3, math.ceil(road.radius * math.pi / 2 / self.ds))
        heading = self.dir
        for i in range(m + 1):                                  # in from the limit on the ground as it is, turning to the wall
            f = i / m * math.pi / 2
            self.p, self.at = p0 + road.radius * (math.sin(f) * n + (1 - math.cos(f)) * along), road.radius * f
            self.dir = math.atan2(*(math.cos(f) * n + math.sin(f) * along)[::-1])
            c, r = int(self.p[0] / self.cell), int(self.p[1] / self.cell)
            if i > m // 4 and not (0 <= r < g.z.shape[0] and 0 <= c < g.z.shape[1] and g.inside[r, c] and np.isfinite(g.z[r, c])):
                raise _NoTurn("There is no room to turn into the pit where the haul road enters. Choose another place or a tighter turn.")
            self._paint(None)
            self._note(self._ground_here())
        self.dir, self.first = heading, len(self.line)
        rl = self._ground_here()
        if any(abs(q[2] - rl) > (self.at - q[3]) / road.grade + 0.5 for q in self.line):
            raise _NoTurn("The ground where the haul road enters is steeper than the road may be. Choose another place.")
        self._survey(-1)
        dug = (self.s < g.z - EPS) & np.isfinite(g.z) & g.inside
        target = float(self.s[dug].min()) if dug.any() else rl
        gap = max(math.pi * road.radius, 2 * (road.width + d.berm_w + d.face_run))
        longest = 3 * math.pi * road.radius + 4 * (road.width + d.berm_w + d.face_run + (d.ahead_m or 0) + d.cover_m * 2)
        flat, keep, reached = 0.0, (self.first, rl), rl <= target + EPS
        for step in range(STEPS):
            if reached:
                break
            if step % 40 == 0:
                self.tick()
            if self.at - self.seen > 1.5 * road.radius and self.at - gap > 0:
                self._survey(self.at - gap)
            down = max(rl - self.ds / road.grade, target)
            floor = d.floor_rl + math.floor((rl - d.floor_rl) / d.bench_h + 1e-9) * d.bench_h
            if rl > floor + EPS:                                # land on the floor of the bench, not a little above it
                down = max(down, floor)
            safe = self._put(self.safe)
            ok = (self._read(self._room(down), safe) >= self.half - EPS).all(axis=2).any(axis=1)
            if ok.any():
                i, rl, flat = int(np.argmax(ok)), down, 0.0       # as close to the wall as the turn allows
            else:
                ok = (self._read(self._room(rl), safe) >= self.half - EPS).all(axis=2).any(axis=1)
                flat += self.ds
                if not ok.any() or flat > longest:
                    self.why = ("no way on" if not ok.any() else "no way down", rl, self.at, flat)
                    break
                if flat <= self.ds * 1.5:
                    base = self.dir                             # along the wall: the way to go on after the berm is crossed
                i = self._across(self._room(down, True), ok, base)
            a = self.dir + self.k[i] * self.ds / 2
            self.p = self.p + self.ds * np.array([math.cos(a), math.sin(a)])
            self.dir += self.k[i] * self.ds
            self.at += self.ds
            self._paint(rl)
            self._note(rl)
            reached = rl <= target + EPS
            if flat == 0.0:
                keep = (len(self.line), rl)
        bottom = d.floor_rl + max(0, math.ceil((keep[1] - d.floor_rl) / d.bench_h - 1e-6)) * d.bench_h
        self.line = self.line[:keep[0]]                         # a level run that led nowhere is not part of the road
        while len(self.line) > self.first and self.line[-2][2] < bottom - EPS:                    # nor is half a way to a floor
            self.line.pop()
        end = self.line[-1][3]
        gone = self.on & (self.chain > end + EPS)
        self.on &= ~gone
        self.level[~self.on], self.chain[~self.on] = 0.0, np.inf
        self._survey(end)
        self._pockets()
        return Laid(self.on, self.level, self.chain, bottom, [q[:4] for q in self.line], reached=reached)

    def _pockets(self):
        """Corners between the road and the wall, cut off from the pit, stay at the level of the road beside them."""
        import cv2
        mark = np.ones(self.on.shape, np.uint8)
        idx = {}
        for i, (x, y, _rl, _s, _d) in enumerate(self.line):
            c, r = int((x - self.g.surf.x0) / self.cell), int((self.g.surf.y0 - y) / self.cell)
            if 0 <= r < mark.shape[0] and 0 <= c < mark.shape[1]:
                mark[r, c] = 0
                idx[r, c] = i
        dist, lab = cv2.distanceTransformWithLabels(mark, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        near = np.zeros(lab.max() + 1, int)
        for (r, c), i in idx.items():
            near[lab[r, c]] = i
        who = near[lab]
        q = np.array([(x - self.g.surf.x0, self.g.surf.y0 - y, rl, s, a) for x, y, rl, s, a in self.line])
        v, u = np.mgrid[0:mark.shape[0], 0:mark.shape[1]]
        du, dv = (u + 0.5) * self.cell - q[who, 0], (v + 0.5) * self.cell - q[who, 1]
        side = (-np.sin(q[who, 4]) * du + np.cos(q[who, 4]) * dv) * self.wall
        far = 1.5 * (self.r.radius + self.half)
        level = np.where(who < self.first, self.g.z, q[who, 2])                      # beside the entrance: the ground as it is
        want = (~self.on & self.g.inside & np.isfinite(self.g.z) & (side > 0) & (dist * self.cell <= far) & (self.s < level - EPS)
                & (who > 0) & (who < len(q) - 1))
        n, comp = cv2.connectedComponents((want | self.on).astype(np.uint8), connectivity=4)
        touch = np.zeros(n, bool)
        touch[np.unique(comp[self.on])] = True
        want &= touch[comp]
        self.on |= want
        self.level[want], self.chain[want] = level[want], q[who, 3][want]


def lay(g, d, road, tick=None):
    """The road for this pit: of the two ways round, the one that leaves more mineral to dig. Raises SurveyError when neither gets down to any mineral floor."""
    road.check()
    if road.width < 3 * g.cell:
        raise SurveyError(f"This pit is too large to draw a {road.width:g} m road in one plan (the grid is {g.cell:.2f} m).")
    best, why = None, None
    head = np.where(~g.worked & (d.cover_m > 0), g.z - d.cover_m, g.z)
    # from the stated place; when the road does not get down from there, also from a little along the edge
    for slide in (0, 1, -1, 2, -2):
        if abs(slide) == 2 and best is not None:
            break
        for turn in (1, -1):
            try:
                got = _Walk(g, d, road, turn, tick or (lambda: None), slide * road.radius).go()
            except _NoTurn as exc:
                why = exc
                continue
            rock, _c = bench(g, d, g.inside, got)
            m3 = float((head - rock)[np.isfinite(g.z)].sum() * g.area)
            got.slid = abs(slide) * road.radius
            if m3 > 0 and (best is None or m3 > best[0] * (1.02 if slide else 1 + 1e-6)):
                best = (m3, got)
        if best is not None and best[1].reached:
            break
    if best is None:
        raise SurveyError(str(why) if why else "This haul road finds no way down to the mineral inside the pit limit. Try a steeper gradient, a "
                          "tighter turn, a narrower road or another place to enter, or leave the haul road blank.")
    got = best[1]
    x, y = (np.array([q[k] for q in got.line]) for k in (0, 1))
    turned = np.unwrap(np.arctan2(y - g.limit.centroid.y, x - g.limit.centroid.x))
    got.way = "anticlockwise" if turned[-1] > turned[0] else "clockwise"
    return got


__all__ = ["HaulRoad", "Laid", "entry", "lay"]
