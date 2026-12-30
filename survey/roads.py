"""Roads suggested from a measured elevation model: centre lines and widths as drafts for a person to accept, correct or delete.

Nothing is read from the photo. A road shows in the heights as a strip that is level across, smooth, not steep along, a few metres wide and longer than anything
else of that kind, with the ground bending away on both sides (a bank, a berm, a drain, a drop). A road that lies flush with the ground beside it does not show,
and a field edge, a drain bank, the edge of a yard or a bench can look the same.

1. scores(): how much each place looks like such a strip, in each of WAYS directions and several widths. The weights of the properties were fitted to roads
   traced by eye on the photo of a public granite quarry (Zenodo 17322409): fitted on one half of the site they told a road from other ground in 90 to 92 %
   of the pairs on the other half, with heights every 0.5 m, every metre, and smoothed.
2. ahead(): the scores are added up along the best path that bends no more than a road can, REACH_M to each side. Trees and gaps cost, but do not end it.
3. trace(): the strongest places are followed in both directions until the ground no longer looks like a road.
4. network(): roads lead to roads. A line that is only fairly clear stays when it joins one that is clear.
5. In a pit a strip without a gradient is a bench and is left out.

On that quarry (56 ha) about eight tenths of the roads came out, within 5 m, and two thirds of what was suggested lay on a road or a track. No other site with
roads was there to check it on; on a beach and a glacier (98 and 115 ha, no roads) nothing was suggested."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from survey.raster import SurveyError

CELLS = 3_200_000                # the ground is looked at on a grid of at most this many cells
CELL_M, COARSEST_M = 0.5, 1.05   # and no finer than this; coarser than that a road does not show
WAYS = 24                        # directions in half a turn
HALF_WIDTHS = (1.75, 2.5, 3.5, 4.5)
SIDE_M = 2.0                     # so far beyond the edge the ground must have bent away
PIECE_M = 9.0                    # heights are averaged over this length along the road
WEIGHTS = (5.91, 0.94, -0.83, -0.48, 0.09, -2.25, 0.41, -0.34, -0.66)      # see scores(), in the order of the terms
LEVEL = -5.48
STEP_M, REACH_M = 2.0, 40.0
CLEAR, CLEAR_M = 1.6, 90.0       # a clear road: this mean score over at least this length
FAIR, LINK = 1.2, 0.8            # joins a kept road at one end; at both ends
SHORTEST_M = 60.0
NETWORK_M = 200.0                # roads that hang together are at least this long
TOUCH_M = 12.0                   # an end this near to another line joins it
POINT_M = 25.0                   # so does one that points at it from no farther than this; the gap is left open
BESIDE_M = 9.0                   # a line that runs along a better one at less than this is the same road
BENCH = 0.018                    # flatter than this in a pit: a bench (level ones measured 0 to 0.008, the roads in the quarry 0.025 and more)
MARGIN_M = 100.0                 # ground around the lease that is looked at too
NEAR_M = 50.0                    # a road that comes no nearer to the lease than this is left out


@dataclass
class Road:
    geom: object                 # shapely LineString in the elevation model's CRS
    width: float                 # level ground across, m (median)
    length: float                # m
    score: float                 # mean score: for the order and the choice only
    grade: float                 # the gradient that nine tenths of it stay below


def _stroke(way, length, cell):
    """The kernel that averages along a direction."""
    n = int(math.ceil(length / cell / 2))
    k = np.zeros((2 * n + 3, 2 * n + 3), np.float32)
    for q in np.arange(-length / 2, length / 2 + 1e-6, cell / 4):
        x, y = n + 1 + q / cell * math.cos(way), n + 1 + q / cell * math.sin(way)
        i, j = int(x), int(y)
        k[j, i] += (1 - x + i) * (1 - y + j)
        k[j, i + 1] += (x - i) * (1 - y + j)
        k[j + 1, i] += (1 - x + i) * (y - j)
        k[j + 1, i + 1] += (x - i) * (y - j)
    return k / k.sum()


def _along(z, way, cell):
    """(heights averaged along a direction, how rough the ground is along it): banks beside a road that runs this way do not count as rough."""
    import cv2
    f = lambda a, m: cv2.filter2D(a, -1, _stroke(way, m, cell), borderType=cv2.BORDER_REPLICATE)
    fine = z - f(z, 4.0)
    return f(z, PIECE_M), np.sqrt(np.maximum(f(np.minimum(fine * fine, 0.25), PIECE_M), 0))


def _terms(at, high, rough, usual, q):
    """The properties of a strip of half width q that WEIGHTS go with. at(field, across, on) reads a field beside and along the strip."""
    bend = lambda m: np.tanh(np.abs(m) / 0.3)
    mid, left, right = at(high, 0), at(high, -q), at(high, q)
    tilt, edge = (right - left) / (2 * q), (left + right) / 2
    x, y = bend(at(high, -q - SIDE_M) - left + tilt * SIDE_M), bend(at(high, q + SIDE_M) - right - tilt * SIDE_M)
    on = (at(rough, 0) + at(rough, -0.6 * q) + at(rough, 0.6 * q)) / 3 + 0.01
    off = (at(rough, -q - SIDE_M) + at(rough, q + SIDE_M)) / 2 + 0.01
    steep = np.abs(at(high, 0, 6) - at(high, 0, -6)) / 12
    return (np.minimum(x, y), np.maximum(x, y),                             # the ground bends away on both sides, on one
            np.minimum(np.abs(tilt) / 0.1, 3), np.minimum(np.abs(mid - edge) / 0.1, 3),      # level across
            np.minimum(np.abs((at(high, -q / 2) + at(high, q / 2)) / 2 - edge) / 0.1, 3),
            np.clip(np.log(on / usual), -2, 3), np.clip(np.log(off / on), -2, 3),            # smooth, and smoother than beside it
            np.minimum(np.maximum(steep - 0.1, 0) / 0.05, 4), q / 3.5)


def _ground(z, ok, cell):
    """(heights a little smoothed, the usual roughness of this ground)."""
    import cv2
    s = cv2.GaussianBlur(z, (0, 0), max(0.4 / cell, 0.3), borderType=cv2.BORDER_REPLICATE)
    return s, max(float(np.median([np.median(_along(s, math.pi * i / 4, cell)[1][ok]) for i in range(4)])), 0.02) + 0.01


def scores(z, ok, cell, check=lambda: None):
    """(scores, cells per output cell): for each direction and each output cell (about 1 m) how much a road seems to run through it; above 0 = more likely than
    not among the places the weights were fitted to."""
    import cv2
    s, usual = _ground(z, ok, cell)
    k = max(1, round(1 / cell))
    h, w = z.shape[0] // k, z.shape[1] // k
    out = np.empty((WAYS, h, w), np.float32)
    for i in range(WAYS):
        check()
        a = math.pi * i / WAYS
        cx, cy = math.cos(a) / cell, math.sin(a) / cell

        def at(m, across, on=0.0):
            t = np.float32([[k, 0, (k - 1) / 2 - across * cy + on * cx], [0, k, (k - 1) / 2 + across * cx + on * cy]])
            return cv2.warpAffine(m, t, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        high, rough = _along(s, a, cell)
        out[i] = np.max([sum(c * t for c, t in zip(WEIGHTS, _terms(at, high, rough, usual, q))) + LEVEL for q in HALF_WIDTHS], axis=0)
    return out, k


def ahead(q, cell, check=lambda: None):
    """(2 WAYS, h, w): the best sum of scores over the next REACH_M, starting here in one of the ways of a full turn and turning by at most one way a step."""
    import cv2
    n, step = 2 * WAYS, STEP_M / cell
    v, new, flags = np.zeros((n, *q.shape[1:]), np.float32), np.empty((n, *q.shape[1:]), np.float32), cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
    size = (q.shape[2], q.shape[1])
    for _ in range(round(REACH_M / STEP_M)):
        check()
        v[:WAYS] += q
        v[WAYS:] += q
        for i in range(n):
            a = 2 * math.pi * i / n
            best = np.maximum(np.maximum(v[i - 1], v[i]), v[(i + 1) % n])
            new[i] = cv2.warpAffine(best, np.float32([[1, 0, step * math.cos(a)], [0, 1, step * math.sin(a)]]), size, flags=flags, borderMode=cv2.BORDER_CONSTANT, borderValue=-2.0)
        v, new = new, v
    return v


def trace(q, v, cell, level, check=lambda: None):
    """[(points in cells, mean score)], the strongest first: from the places whose surroundings score at least `level` along the road, on until the mean over the
    last 30 m falls below 0 or the line meets one that is there, or itself."""
    import cv2
    h, w = q.shape[1:]
    n, step, last = 2 * WAYS, STEP_M / cell, round(30 / STEP_M)
    total = (v[:WAYS] + v[WAYS:] + q) / (2 * round(REACH_M / STEP_M) + 1)
    way, top = total.argmax(0), total.max(0)
    done, lines = np.zeros((h, w), np.uint8), []
    when, near = np.zeros((h, w), np.int32), round(20 / STEP_M)             # the number of the step that went through a cell

    def follow(x, y, i, now):
        pts, got = [], []
        for now in range(now, now + 5000):
            a = 2 * math.pi * i / n
            x, y = x + step * math.cos(a), y + step * math.sin(a)
            r, c = round(y), round(x)
            if not (1 <= r < h - 1 and 1 <= c < w - 1):
                break
            i = max(((i - 1) % n, i, (i + 1) % n), key=lambda j: v[j, r, c] + q[j % WAYS, r, c])
            pts.append((x, y))
            got.append(float(q[i % WAYS, r, c]))
            if done[r, c] or 0 < when[r, c] < now - near:
                return pts, got, True
            old = when[r - 1:r + 2, c - 1:c + 2]
            old[old == 0] = now
            if len(got) >= last and np.mean(got[-last:]) < 0:
                break
        while got and (len(got) < 4 or np.mean(got[-4:]) < 0):             # the last metres, where nothing was found, are taken back
            pts.pop()
            got.pop()
        return pts, got, False
    for _ in range(4000):
        r, c = divmod(int(top.argmax()), w)
        if top[r, c] < level:
            break
        check()
        i = int(way[r, c])
        when[:] = 0
        on, got1, met1 = follow(c, r, i, 1)
        when[when > 0] = np.where(when[when > 0] <= near, 9999, 1)           # its first metres are where the way back starts too
        back, got2, met2 = follow(c, r, i + WAYS, 9999)
        pts, got = back[::-1] + [(c, r)] + on, got2[::-1] + [float(q[i, r, c])] + got1
        good = len(pts) * STEP_M >= SHORTEST_M * (0.6 if met1 or met2 else 1) and np.mean(got) > 0
        p = np.round(np.array(pts)).astype(np.int32)
        mask = np.zeros((h, w), np.uint8)
        cv2.polylines(mask, [p], False, 1, max(1, round((14 if good else 5) / cell)))
        cv2.circle(mask, (c, r), 2, 1, -1)
        top[mask > 0] = -99
        if good:
            cv2.polylines(done, [p], False, 1, 3)
            lines.append((np.array(pts, float), float(np.mean(got))))
    return lines


def _length(p):
    return float(np.hypot(*np.diff(p, axis=0).T).sum())


def _off(p, line):
    """How far each of the points p is from the points of a line."""
    return np.sqrt(((p[:, None] - line[None]) ** 2).sum(2)).min(1)


def _meets(p, e, line, cell):
    """How the end e (0, -1) of the points p meets a line: 2 = joins it, 1 = points at it over a gap, 0 = neither."""
    d = line - p[e]
    far = np.hypot(*d.T) * cell
    if far.min() <= TOUCH_M:
        return 2
    inner = p[min(8, len(p) - 1)] if e == 0 else p[max(-9, -len(p))]
    out = (p[e] - inner) / max(np.hypot(*(p[e] - inner)), 1e-9)
    near = far <= POINT_M
    return int(bool((near & (d @ out * cell > math.cos(math.radians(30)) * far)).any()))


def network(lines, cell, clear=CLEAR, fair=FAIR):
    """The lines that belong to roads: clear ones, those that join them, and of these only what hangs together over NETWORK_M."""
    own = []
    for p, s in lines:                                                      # the strongest first; one that runs along it is the same road
        if not any((_off(p, o) < BESIDE_M / cell).mean() > 0.5 for o, _s in own):
            own.append((p, s))
    n = len(own)
    meets = [[{j: how for j in range(n) if j != i and (how := _meets(p, e, own[j][0], cell))} for e in (0, -1)] for i, (p, _s) in enumerate(own)]
    kept = {i for i, (p, s) in enumerate(own) if s >= clear and _length(p) * cell >= CLEAR_M}
    while True:
        more = set()
        for i in set(range(n)) - kept:
            ends = [bool(meets[i][e].keys() & kept) for e in (0, 1)]
            if (own[i][1] >= fair and (any(ends) or any(i in meets[j][e] for j in kept for e in (0, 1)))) or (own[i][1] >= LINK and all(ends)):
                more.add(i)
        if not more:
            break
        kept |= more
    group = {i: i for i in kept}

    def root(i):
        while group[i] != i:
            i = group[i]
        return i
    for i in kept:
        for j in (meets[i][0].keys() | meets[i][1].keys()) & kept:
            group[root(i)] = root(j)
    long = {}
    for i in kept:
        long[root(i)] = long.get(root(i), 0) + _length(own[i][0]) * cell
    return [(own[i][0], own[i][1], _joined(i, own, meets, kept)) for i in sorted(kept) if long[root(i)] >= NETWORK_M]


def _joined(i, own, meets, kept):
    """[the point its start is led to, the same for its end] (None: it ends where it was found). Two ends that meet each other are led once."""
    p, res = own[i][0], []
    for e in (0, -1):
        got, back = None, p[e] - (p[min(4, len(p) - 1)] if e == 0 else p[max(-5, -len(p))])
        for j in (j for j, how in meets[i][e].items() if how == 2 and j in kept):
            q = own[j][0]
            d = _off(q, p[e][None])
            k = int(d.argmin())
            if (j < i or k not in (0, len(q) - 1)) and (q[k] - p[e]) @ back >= 0 and (got is None or d[k] < got[0]):       # never backwards
                got = (float(d[k]), q[k])
        res.append(None if got is None else got[1])
    return res


def _smooth(p, cell):
    """Points without the small zigzag of the steps; the ends stay."""
    import cv2
    q = cv2.GaussianBlur(p.astype(np.float32), (1, 2 * round(8 / STEP_M) + 1), 0, sigmaY=6 / STEP_M, borderType=cv2.BORDER_REPLICATE).astype(float)
    q[0], q[-1] = p[0], p[-1]
    return q


def _across(z, p, cell):
    """(level width, gradient, middle) along a line in cells of z: how far the ground goes on level to both sides, the median over its length in metres; the
    gradient over 10 m; and how far the middle of the level ground lies beside the line at each point."""
    import cv2
    t = np.gradient(p, axis=0)
    t /= np.maximum(np.hypot(*t.T), 1e-9)[:, None]
    off = np.arange(-9, 9.01, 0.25)
    x, y = p[:, 0, None] - t[:, 1, None] * off / cell, p[:, 1, None] + t[:, 0, None] * off / cell
    g = cv2.remap(cv2.GaussianBlur(z, (0, 0), max(0.3 / cell, 0.3)), x.astype(np.float32), y.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    g = cv2.blur(g, (1, 5))                                                  # over about 10 m along the road
    c = len(off) // 2
    level = np.abs(g - np.median(g[:, c - 3:c + 4], axis=1)[:, None] - (g[:, c + 5] - g[:, c - 5])[:, None] / 2.5 * off) < 0.2      # a tilt of its own is no edge
    right = np.argmin(np.c_[level[:, c:], np.zeros(len(p), bool)], axis=1) * 0.25
    left = np.argmin(np.c_[level[:, c::-1], np.zeros(len(p), bool)], axis=1) * 0.25
    k = max(1, round(10 / STEP_M))
    d = np.hypot(*(p[k:] - p[:-k]).T) * cell if len(p) > k else np.array([1.0])
    rise = np.abs(g[k:, c] - g[:-k, c]) / np.maximum(d, 1) if len(p) > k else np.array([0.0])
    return left + right, rise, (right - left) / 2


def find(dem, area=None, bounds=None, pits=(), small=False, check=lambda: None):
    """([Road, the longest first], {'left_out': lines that were not clear enough, 'benches', 'cell'}) for the ground of `area` (a polygon in the model's CRS; None:
    the whole file, or `bounds`). pits: polygons in which a level strip is a bench. small: also what is less clear. check() is called between the steps and may
    raise to stop."""
    import cv2
    from shapely.geometry import LineString, MultiPoint
    from survey.suggest import _fill_gaps, window
    from survey.terrain import read_surface
    b = window(dem, area, bounds, MARGIN_M)
    cell = max(CELL_M, *dem.cell, math.sqrt((b[2] - b[0]) * (b[3] - b[1]) / CELLS))
    if cell > COARSEST_M:
        raise SurveyError(f"Roads are not suggested here: they need heights at least every metre, and at most {CELLS * COARSEST_M ** 2 / 1e4:.0f} ha at a time.")
    surf = read_surface(dem, b, margin=0, max_cells=int(max(400, 1.02 * (b[2] - b[0]) * (b[3] - b[1]) / cell ** 2)))
    if not np.isfinite(surf.z).sum() >= 400:
        raise SurveyError(f"{dem.name} has no heights here.")
    cell = (surf.dx + surf.dy) / 2
    z, ok = _fill_gaps(surf.z)
    q, k = scores(z, ok, cell, check)
    wide = k * cell
    q = np.clip(q, -2.5, 2.5)
    r = max(1, round(4 / cell))
    blind = cv2.dilate((~ok).astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=1) > 0
    q[:, blind[k // 2::k, k // 2::k][:q.shape[1], :q.shape[2]]] = -2.5
    v = ahead(q, wide, check)
    lines = trace(q, v, wide, 0.35, check)
    del v
    net = network(lines, wide, *((1.2, 0.8) if small else ()))
    out, benches, pits = [], 0, [p for p in pits if not p.is_empty]
    for p, s, led in net:
        fine = _smooth(p, wide) * k + (k - 1) / 2
        width, rise, _mid = _across(z, fine, cell)
        world = lambda c: np.c_[surf.x0 + (c[:, 0] + 0.5) * surf.dx, surf.y0 - (c[:, 1] + 0.5) * surf.dy]
        xy = world(fine)
        if pits and np.median(rise) < BENCH and sum(MultiPoint(xy).intersection(g).length + sum(g.covers(q) for q in MultiPoint(xy).geoms) for g in pits) > 0.6 * len(xy):
            benches += 1
            continue
        start, end = (np.empty((0, 2)) if q is None else world(q[None] * k + (k - 1) / 2) for q in led)
        xy = np.vstack([start, xy, end])
        g = LineString(xy).simplify(0.6)
        if area is not None and g.distance(area) > NEAR_M:
            continue
        out.append(Road(g, float(np.median(width)), g.length, s, float(np.percentile(rise, 90))))
    out.sort(key=lambda o: -o.length)
    return out, {"left_out": len(lines) - len(net), "benches": benches, "cell": cell}
