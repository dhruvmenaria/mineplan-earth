"""Pits and dumps suggested from a measured elevation model: drafts for a person to accept, correct or delete. (Roads: survey/roads.py.)

Nothing is read from the photo's colours. The heights show where the ground stands clearly below or above the ground around it, with
a side too steep to be natural there; they do not show who made it or when. So a natural hollow with steep banks can be named a pit, a pit
filled to the old level is not seen, and a building's name never comes out of here.

1. Things narrower than OBJECT_M that stand up steeply (trees, buildings, machines) are taken off.
2. A dug hollow is one in which water would stand up to a steep shore; a heap is the same upside down. Both are found by raising a level through the
   ground step by step (closed). Ground with faces round it on several sides is taken for the floor of a pit that is open on one side (below_faces).
3. The old ground is stretched like a skin over all this from the untouched ground around it (old_ground). Untouched ground that then lies far off
   it is left out, and the skin is stretched again.
4. Pit: ground more than EDGE_M below the old ground, somewhere more than CORE_M, large enough, with a steep side; dump: the same above it.
   Narrow necks are cut, pieces close together are joined, small islands are left out. Pieces that are tiny beside the largest are only counted.

What it cannot tell: waste from a mineral stack, a crusher's ramp or a natural mound. A pit that is open to a hillside comes out too small on the open side, and
in a surface model (DSM) a wood can look like a dump. add_found() keeps the outlines as drafts and says so in their notes."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from survey.raster import SurveyError
from survey.terrain import read_surface

CELLS = 1_200_000                 # the ground is looked at on a grid of at most this many cells
CELL_M = 1.0                    # and no finer than this
MARGIN_M = 150.0                # ground around the lease that shows the old level
OBJECT_M = 12.0                 # what is narrower than this and stands up steeply is no dump
STEP_M = 0.5                    # the level is raised in steps of this
LEVELS = 200                    # at most so many of them
STEEP = math.tan(math.radians(25))
FACE = math.tan(math.radians(42))    # steeper than a dump stands and than most hillsides
FOOT = 2.5
ROUND = 4
ROAD_M = 20.0                   # a way into a pit is narrower than this
GENTLE = math.tan(math.radians(20))
EDGE_M, CORE_M = 1.0, 2.5       # outlined where the ground is this far off the old level; counts when it is this far off somewhere
MIN_AREA = 200.0                # m²
NECK_M = 3.0                    # half the width of the narrowest part that is kept
JOIN_M = 6.0                    # gaps narrower than this are closed
SIDES = {"pit": (FACE, 0.2), "dump": (STEEP, 0.5)}       # of the outline at least this share must be so steep
REACH_M = 6.0                   # so far the outline follows the slope from CORE_M down to EDGE_M; flat ground beyond is no part of it
ROUGH_TOP = 0.6                 # metres off a smoothed copy: treetops, not a heap of stone or soil (measured: heaps 0.16 to 0.39, an orchard 0.76)
SMALL = 0.01                    # a piece with less than this share of the m³ of the largest of its kind is a small one


@dataclass
class Found:
    kind: str                   # pit | dump
    geom: object                # shapely Polygon in the elevation model's CRS
    area: float
    off: float                  # largest depth or height against the old ground (98 % of the ground is less), metres
    side: float                 # share of the outline with a steep side
    volume: float               # m³ against the old ground: for the order only


PIT, DUMP, ROAD = "disturbed / excavated ground", "stockpile (candidate)", "road / track"      # their categories in the project
SAME_ROAD_M = 8.0               # a suggested road that runs within this of a drawn one is that road
ORIGIN, PILLARS = "suggest:", "pillars:"


def _disc(m, cell):
    import cv2
    r = max(1, round(m / cell))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _blur(a, m, cell):
    import cv2
    return cv2.GaussianBlur(a, (0, 0), max(m / cell, 0.3), borderType=cv2.BORDER_REPLICATE)


def _fill_gaps(z):
    """Cells without heights take the nearest height (they are left out of every result)."""
    import cv2
    ok = np.isfinite(z)
    if ok.all():
        return z.astype(np.float32), ok
    _d, lab = cv2.distanceTransformWithLabels((~ok).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    src = np.zeros(lab.max() + 1, np.float32)
    src[lab[ok]] = z[ok]
    return src[lab].astype(np.float32), ok


def slope(z, cell):
    """Steepness over about 3 m, so that stones and noise do not count."""
    s = _blur(z, 1.0, cell)
    gy, gx = np.gradient(s, cell)
    return np.hypot(gx, gy)


def without_objects(z, cell):
    """The ground without trees, buildings and machines: what an opening of OBJECT_M takes away counts as an object where it stands up steeply."""
    import cv2
    low = cv2.morphologyEx(z, cv2.MORPH_OPEN, _disc(OBJECT_M / 2, cell))
    up = (z - low > 1.0).astype(np.uint8)
    n, lab, st, _c = cv2.connectedComponentsWithStats(up, connectivity=4)
    if n < 2:
        return z
    steep = np.bincount(lab.ravel(), weights=(slope(z, cell) > 1.0).ravel(), minlength=n) / np.maximum(st[:, cv2.CC_STAT_AREA], 1)
    small = st[:, cv2.CC_STAT_AREA] * cell * cell < 40 * OBJECT_M ** 2
    gone = (steep > 0.3) & small
    gone[0] = False
    gone = cv2.dilate(gone[lab].astype(np.uint8), _disc(1.5, cell)) > 0
    return np.where(gone, low, z)


def closed(z, ok, steep, cell, share=0.5):
    """Hollows that were dug: ground where water would stand up to a level at which at least `share` of the shore is steep. (A natural valley fills up with a
    flat shore; a pit in it counts up to its rim.) For heaps the same with -z."""
    import cv2
    out = ~ok
    out[0, :] = out[-1, :] = out[:, 0] = out[:, -1] = True
    found = np.zeros(z.shape, bool)
    lo, hi = float(z[ok].min()), float(z[ok].max())
    near = cv2.dilate(steep.astype(np.uint8), _disc(1.5, cell)) > 0
    step = max(STEP_M, (hi - lo) / LEVELS)
    for q in np.arange(lo + step, hi + step, step):
        m = (z < q).astype(np.uint8)
        n, lab, st, _c = cv2.connectedComponentsWithStats(m, connectivity=8, ltype=cv2.CV_32S)
        good = st[:, cv2.CC_STAT_AREA] * cell * cell >= MIN_AREA / 4
        good[0] = False
        good[lab[out]] = False
        if not good.any():
            continue
        r, c = np.nonzero((m > 0) & (cv2.erode(m, np.ones((3, 3), np.uint8)) == 0))
        on, st = lab[r, c], near[r, c]
        good &= np.bincount(on, weights=st, minlength=n) >= share * np.maximum(np.bincount(on, minlength=n), 1)
        if good.any():
            found |= good[lab]
    return found


def _given_back(made, gentle, cell):
    """Without the ground that runs on into untouched ground without a steep side or a neck narrower than ROAD_M between them: a valley beside the pit, not its floor."""
    import cv2
    wide = cv2.morphologyEx(gentle.astype(np.uint8), cv2.MORPH_OPEN, _disc(ROAD_M / 2, cell))
    n, lab = cv2.connectedComponents(wide, connectivity=4, ltype=cv2.CV_32S)
    out = np.bincount(lab.ravel(), weights=(~made).ravel(), minlength=n) > 0.5 * np.bincount(lab.ravel(), minlength=n)
    out[0] = False
    return made & ~out[lab]


def below_faces(z, cell):
    """Ground with faces too steep for a hillside or a dump standing round it, each no farther off than FOOT times its height, in at least ROUND of eight
    directions: the floor of a pit that is open on one side. Ground beside one straight cliff or one heap has them in three."""
    import cv2
    k = max(1, round(3 / cell))
    size = (max(2, z.shape[1] // k), max(2, z.shape[0] // k))
    face = (slope(z, cell) > FACE).astype(np.uint8)
    face = cv2.morphologyEx(cv2.morphologyEx(face, cv2.MORPH_CLOSE, _disc(2, cell)), cv2.MORPH_OPEN, _disc(1, cell))
    low = float(z.min()) - 1e4
    top = cv2.dilate(np.where(cv2.dilate(face, _disc(2, cell)) > 0, z, low).astype(np.float32), np.ones((k, k), np.uint8))
    top = cv2.resize(top, size, interpolation=cv2.INTER_NEAREST)
    floor = cv2.resize(z, size, interpolation=cv2.INTER_AREA)
    most = int(FOOT * float(np.ptp(z)) / (cell * k)) + 1
    seen = np.zeros(floor.shape, np.uint8)
    for dr, dc in ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1)):
        fall = cell * k * math.hypot(dr, dc) / FOOT
        t, step = top, 1                                                # 1, 2, 4 … cells on in each round: every distance is covered
        while step <= most:
            moved = np.full(t.shape, low, np.float32)
            r, c = step * dr, step * dc
            if abs(r) >= t.shape[0] or abs(c) >= t.shape[1]:
                break
            moved[max(-r, 0):t.shape[0] - max(r, 0), max(-c, 0):t.shape[1] - max(c, 0)] = t[max(r, 0):t.shape[0] + min(r, 0), max(c, 0):t.shape[1] + min(c, 0)]
            t, step = np.maximum(t, moved - fall * step), step * 2
        seen += floor < t - EDGE_M
    return cv2.resize((seen >= ROUND).astype(np.uint8), (z.shape[1], z.shape[0]), interpolation=cv2.INTER_NEAREST) > 0


def _with_steep_side(mask, steep, cell, share):
    """The pieces of the mask whose edge is steep for at least this share."""
    import cv2
    m = mask.astype(np.uint8)
    n, lab, st, _c = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n < 2:
        return mask & False
    ring = cv2.dilate(m, _disc(2, cell)) - cv2.erode(m, _disc(3, cell), borderValue=0) > 0
    near = cv2.dilate(np.where(mask, lab, 0).astype(np.float32), _disc(2, cell)).astype(np.int32)
    tot = np.bincount(near[ring], minlength=n)
    has = np.bincount(near[ring & steep], minlength=n)
    keep = has >= share * np.maximum(tot, 1)
    keep[0] = False
    return keep[lab]


def _carry(z, known, cell):
    """The known ground, and a surface stretched from it over the rest like a skin: it never rises above or sinks below the ground around a gap. Worked out on
    small copies first, each the start for the next finer one."""
    import cv2
    ref = float(np.median(z[known]))
    v, w = [np.where(known, z - ref, 0).astype(np.float32)], [known.astype(np.float32)]
    while min(v[-1].shape) > 8 and len(v) < 9:
        size = ((v[-1].shape[1] + 1) // 2, (v[-1].shape[0] + 1) // 2)
        a, b = cv2.resize(w[-1], size, interpolation=cv2.INTER_AREA), cv2.resize(w[-1] * v[-1], size, interpolation=cv2.INTER_AREA)
        v.append(np.where(a > 0, b / np.maximum(a, 1e-6), 0).astype(np.float32))
        w.append((a > 0).astype(np.float32))
    out = np.full(v[-1].shape, float((v[-1] * w[-1]).sum() / max(w[-1].sum(), 1)), np.float32)
    side = np.array([[0, .25, 0], [.25, 0, .25], [0, .25, 0]], np.float32)
    for a, b in zip(reversed(v), reversed(w)):
        out = cv2.resize(out, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_LINEAR)
        fix = b > 0
        for _ in range(60):
            out[fix] = a[fix]
            out = cv2.filter2D(out, -1, side, borderType=cv2.BORDER_REPLICATE)
        out[fix] = a[fix]
    return out + ref


def old_ground(z, ok, cell):
    """(the ground as it was before digging and dumping, the ground it was taken from)."""
    import cv2
    s = slope(z, cell)
    steep = s > STEEP
    faces = cv2.morphologyEx(steep.astype(np.uint8), cv2.MORPH_OPEN, _disc(1, cell)) > 0
    gentle = ok & (s < GENTLE)
    made = _given_back(closed(z, ok, steep, cell), gentle, cell) | _given_back(closed(-z, ok, steep, cell), gentle, cell) | below_faces(z, cell)
    known = gentle & ~(cv2.dilate((faces | made).astype(np.uint8), _disc(4, cell)) > 0)
    if known.sum() < 0.02 * ok.sum():
        raise SurveyError("Too little untouched ground around the workings to tell the old ground level. Draw the pits and dumps by hand.")
    base = _carry(z, known, cell)
    rim = cv2.dilate((~ok).astype(np.uint8), _disc(5, cell)) > 0
    k = max(1, round(5 / cell))
    rim[:k] = rim[-k:] = rim[:, :k] = rim[:, -k:] = True
    for _ in range(3):
        d = z - base
        n, lab = cv2.connectedComponents(known.astype(np.uint8), connectivity=4, ltype=cv2.CV_32S)
        size = np.bincount(lab.ravel(), minlength=n)
        off = np.bincount(lab.ravel(), weights=(np.abs(d) > CORE_M).ravel(), minlength=n) / np.maximum(size, 1)
        off[np.unique(lab[rim])] = 0                                    # ground that goes on beyond the heights is a terrace or a hillside, as far as can be seen
        bad = known & (np.abs(d) > CORE_M) & (off[lab] > 0.5)
        if not bad.any() or (known & ~bad).sum() < 0.02 * ok.sum():
            break
        known &= ~bad
        base = _carry(z, known, cell)
    return base, known


def _pieces(d, steep, cell, ok, share):
    """Masks of the ground that lies off the old level: d is positive there."""
    import cv2
    edge = ((d > EDGE_M) & ok).astype(np.uint8)
    m = cv2.morphologyEx(((d > CORE_M) & ok).astype(np.uint8), cv2.MORPH_OPEN, _disc(NECK_M, cell))
    for _ in range(round(REACH_M / cell)):
        m = cv2.dilate(m, _disc(cell, cell)) & edge
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, _disc(NECK_M / 2, cell))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disc(JOIN_M / 2, cell)) & ok.astype(np.uint8)
    n, lab, st, _c = cv2.connectedComponentsWithStats(m, connectivity=4)
    core = np.bincount(lab.ravel(), weights=(d > CORE_M).ravel(), minlength=n) * cell * cell
    keep = (st[:, cv2.CC_STAT_AREA] * cell * cell >= MIN_AREA) & (core >= MIN_AREA / 4)
    keep[0] = False
    return _with_steep_side(keep[lab], steep, cell, share)


def window(dem, area, bounds, margin):
    """The part of the file to look at: around `area` with a margin, else `bounds`, else all of it. SurveyError when the file does not cover it."""
    a, _b, c, _d, e, f = dem.transform
    full = (c, f + e * dem.height, c + a * dem.width, f)
    if area is not None:
        x0, y0, x1, y1 = area.bounds
        bounds = (x0 - margin, y0 - margin, x1 + margin, y1 + margin)
    bounds = bounds or full
    b = (max(bounds[0], full[0]), max(bounds[1], full[1]), min(bounds[2], full[2]), min(bounds[3], full[3]))
    if b[2] - b[0] < 20 or b[3] - b[1] < 20:
        raise SurveyError(f"{dem.name} does not cover this place.")
    return b


def find(dem, area=None, bounds=None, small=False, check=lambda: None):
    """([Found, the largest first], {'left_out': how many small ones, 'cell', 'known'}) for the ground of `area` (a polygon in the model's CRS; None: the whole file, or `bounds`).
    check() is called between the steps and may raise to stop."""
    import rasterio.features as RF
    from affine import Affine
    from shapely.geometry import Polygon, shape
    b = window(dem, area, bounds, MARGIN_M)
    surf = read_surface(dem, b, margin=0, max_cells=int(min(CELLS, max(400, (b[2] - b[0]) * (b[3] - b[1]) / CELL_M ** 2))))
    if not np.isfinite(surf.z).sum() >= 400:
        raise SurveyError(f"{dem.name} has no heights here.")
    cell = (surf.dx + surf.dy) / 2
    check()
    z, ok = _fill_gaps(surf.z)
    raw = z
    z = without_objects(z, cell)
    check()
    base, known = old_ground(z, ok, cell)
    check()
    s, top = slope(z, cell), np.abs(raw - _blur(raw, 2.0, cell))
    t = Affine(surf.dx, 0, surf.x0, 0, -surf.dy, surf.y0)
    out, left = [], 0
    for kind, d in (("pit", base - z), ("dump", z - base)):
        steep, share = s > SIDES[kind][0], SIDES[kind][1]
        m = _pieces(d, steep, cell, ok, share)
        got = []
        for g, _v in RF.shapes(m.astype(np.uint8), mask=m, connectivity=4, transform=t):
            g = shape(g)
            g = Polygon(g.exterior, [r for r in g.interiors if Polygon(r).area >= MIN_AREA])
            g = g.buffer(cell / 2, join_style="round").buffer(-cell / 2).simplify(max(1.0, cell))
            g = max(getattr(g, "geoms", [g]), key=lambda q: q.area).buffer(0)
            if g.geom_type != "Polygon" or g.is_empty or (area is not None and g.intersection(area).area < MIN_AREA):
                continue
            inside = RF.geometry_mask([g], m.shape, t, invert=True) & ok
            v = d[inside]
            if kind == "dump" and v.size and float(np.median(top[inside])) > ROUGH_TOP:
                continue
            if v.size:
                edge = _edge_share(g, steep, surf)
                got.append(Found(kind, g, g.area, float(np.percentile(v, 98)), edge, float(np.maximum(v, 0).sum() * surf.cell_area)))
        got.sort(key=lambda q: -q.volume)
        big = [q for q in got if small or q.volume >= SMALL * got[0].volume]
        left += len(got) - len(big)
        out += big
    return out, {"left_out": left, "cell": cell, "known": float(known.sum() / max(ok.sum(), 1))}


def _edge_share(g, steep, surf):
    n = max(24, int(g.exterior.length / surf.dx))
    p = [g.exterior.interpolate(i / n, normalized=True) for i in range(n)]
    c = np.clip(((np.array([q.x for q in p]) - surf.x0) / surf.dx).astype(int), 0, steep.shape[1] - 1)
    r = np.clip(((surf.y0 - np.array([q.y for q in p])) / surf.dy).astype(int), 0, steep.shape[0] - 1)
    import cv2
    return float((cv2.dilate(steep.astype(np.uint8), _disc(2, surf.dx))[r, c] > 0).mean())


# ------------------------------------------------------------------------------------------------ into the project
def _free_name(project, word):
    names = {f.name.casefold() for f in project.features()}
    return next(n for n in (f"{word} {i}" for i in range(1, 10_000)) if n.casefold() not in names)


def _workings(project):
    """Every shape that already says what is there: what was drawn or accepted, and what was rejected (it is not suggested again)."""
    from survey.folderplan import DUMP as D, PIT as P, row_of
    return [f for f in project.features() if f.kind == "polygon" and (f.origin.startswith(ORIGIN) or row_of(f.name, f.category, f.kind) in (P, D))]


def add_found(ss, found, dem, roads=None):
    """Keep the outlines and the roads as DRAFT shapes on the photo, as one step that can be undone. Suggestions of an earlier run that nobody touched are replaced;
    ground that already has a pit or dump, and a road that is already drawn, are left alone. roads None: they were not looked for, so those that are there stay.
    Returns {'pit', 'dump', 'road': how many were added, 'there': already drawn, 'outside': not on the photo}."""
    from shapely.geometry import Polygon, box
    from survey.overlay import Placer
    from survey.terrain import filled_note
    g, p, info = ss.georef(), ss.project, ss.info
    if g is None:
        raise SurveyError("Position the photo first: the outlines are placed by position.")
    place, frame, res = Placer(g, dem.crs_wkt), box(0, 0, info.width, info.height), {"pit": 0, "dump": 0, "there": 0, "outside": 0}
    px = lambda ring: [tuple(q) for q in place.pixels([list(c[:2]) for c in ring.coords])]
    with p.group("suggest from the heights"):
        for f in p.features("draft"):
            if f.origin.startswith(ORIGIN) and p.untouched(f.uid) and (roads is not None or f.kind == "polygon"):
                p.delete(f.uid)
        there = [f.geometry().buffer(0) for f in _workings(p)]
        for q in found:
            shape = Polygon(px(q.geom.exterior), [px(r) for r in q.geom.interiors]).buffer(0).intersection(frame)
            shape = max((s for s in getattr(shape, "geoms", [shape]) if s.geom_type == "Polygon"), key=lambda s: s.area, default=None)
            if shape is None or shape.is_empty:
                res["outside"] += 1
                continue
            if any(shape.intersection(t).area > 0.5 * min(shape.area, t.area) for t in there):
                res["there"] += 1
                continue
            pit = q.kind == "pit"
            note = (f"SUGGESTED from the heights in {dem.name}, not measured on the ground: up to about {q.off:.0f} m {'below' if pit else 'above'} the old ground level as far as "
                    f"it can be told, {100 * q.side:.0f} % of the outline has a steep side. Check it on the photo."
                    + ("" if pit else " A mineral stack, a ramp or a natural mound looks the same: rename it (Stack 1) or delete it."))
            more = filled_note(dem, q.geom)
            p.add_feature("polygon", list(shape.exterior.coords)[:-1], name=_free_name(p, "Pit" if pit else "Dump"), category=PIT if pit else DUMP,
                          note=note + (" " + more if more else ""), holes=[list(r.coords)[:-1] for r in shape.interiors], origin=ORIGIN + dem.name)
            res[q.kind] += 1
        if roads is not None:
            _add_roads(ss, roads, dem, place, frame, res)
        p.mark("suggested", {"file": dem.name, "fingerprint": dem.fingerprint, **res})
    ss.changed("suggest")
    return res


def _add_roads(ss, roads, dem, place, frame, res):
    """The part of add_found for roads: centre lines, each with the width the heights show (Distance checks and the plans use it; it can be changed there)."""
    from shapely.geometry import LineString
    from survey.folderplan import row_of
    from survey.terrain import filled_note
    p, res["road"] = ss.project, 0
    there = [f for f in p.features() if f.kind == "line" and f.origin.startswith(ORIGIN)                # whatever a suggested one was renamed to
             or f.kind in ("line", "polygon") and row_of(f.name, f.category, f.kind) == "EXIST. ROAD"]
    there = [(f.geometry(), f.geometry().length if f.kind == "line" and f.origin.startswith(ORIGIN) else math.inf) for f in there]
    for q in roads:
        x, y = q.geom.coords[0][:2]
        a, b, c = map(np.array, place.pixels([(x, y), (x + 10, y), (x, y + 10)]))
        metre = (np.hypot(*(b - a)) + np.hypot(*(c - a))) / 20                             # pixels
        line = LineString(place.pixels([c[:2] for c in q.geom.coords]))
        near = [(g, g.buffer(SAME_ROAD_M * metre), long) for g, long in there if g.distance(line) < SAME_ROAD_M * metre]
        if any(line.intersection(wide).length > 0.5 * line.length or g.intersection(line.buffer(SAME_ROAD_M * metre)).length > 0.5 * long for g, wide, long in near):
            res["there"] += 1
            continue
        parts = line.intersection(frame)
        parts = [s for s in getattr(parts, "geoms", [parts]) if s.geom_type == "LineString" and s.length >= 20 * metre]
        if not parts:
            res["outside"] += 1
            continue
        wide = max(round(2 * q.width) / 2, 2.0)
        note = (f"SUGGESTED from the heights in {dem.name}, not measured on the ground: a strip about {wide:g} m wide that is level across"
                + (f", nine tenths of it not steeper than 1 in {1 / q.grade:.0f}" if q.grade > 0.02 else "")
                + ". Check it on the photo: the edge of a field or yard, a bank or a bench can look the same. The width is without drains and bunds; correct it in Distance checks.")
        more = filled_note(dem, q.geom)
        for s in parts:
            uid = p.add_feature("line", list(s.coords), name=_free_name(p, "Road"), category=ROAD, note=note + (" " + more if more else ""), origin=ORIGIN + dem.name)
            ss.set_setback_kind(uid, "", wide)
            res["road"] += 1


def lease_polygon(rows):
    """The lease as a polygon in longitude and latitude, with the pillars in the order of the list; SurveyError when that order cannot be its edge."""
    from shapely.geometry import Polygon
    g = Polygon([(float(r["lon"]), float(r["lat"])) for r in rows]) if len(rows) >= 3 else None
    if g is None or not g.is_valid or g.area == 0:
        raise SurveyError("The lease line cannot be drawn from the pillar list: " + (
            "it needs at least three pillars." if g is None else "joined in the order of the list, the lines cross. Put the pillars in their order along the boundary."))
    return g


def add_lease(ss, rows, source):
    """The pillars of the folder and the line that joins them, as DRAFT shapes on the photo. Returns a sentence about what was done ('' = they were there)."""
    from survey.setbacks import LEASE
    g, p, info = ss.georef(), ss.project, ss.info
    if g is None:
        raise SurveyError("Position the photo first: the lease line is placed by position.")
    if any(f.origin.startswith(PILLARS) for f in p.features()):
        return ""
    lease = lease_polygon(rows)
    pts = [tuple(map(float, g.lonlat_to_pixel(x, y))) for x, y in list(lease.exterior.coords)[:-1]]
    on = [0 <= x <= info.width and 0 <= y <= info.height for x, y in pts]
    if not any(on):
        return "The pillars of this folder do not lie on this photo, so no lease line was drawn. Check that the photo and the pillar list belong together."
    note, origin = f"From the pillar list of the folder ({source}). Not surveyed in this program.", PILLARS + source
    with p.group("lease line from the pillars"):
        if all(on):
            uid = p.add_feature("polygon", pts, name="Lease boundary", category="other", note=note, origin=origin)
        for r, xy, inside in zip(rows, pts, on):
            if inside:
                p.add_feature("point", [xy], name=f"Pillar {r['name']}", category="marker / reference (unverified)", note=note, origin=origin)
    if not all(on):
        return f"{on.count(False)} of {len(on)} pillars lie outside the photo, so only the others were drawn, and no lease line."
    ss.set_setback_kind(uid, LEASE)
    return f"The lease line through {len(pts)} pillars was drawn as a draft."
