"""Contours from a measured elevation model (survey.terrain), and the levels along a section line.

contours(): lines of equal level inside an area, every `interval` metres. The ground is first smoothed a little
(a Gaussian of `smooth_m` metres, stated on the result), because a raw 5–15 cm model gives ragged lines round every
stone; closed loops smaller than `min_loop_m2` are left out and counted. How far the drawn lines are from the
measured ground is worked out and reported (95 % of the points), never assumed. Areas without data have no lines.

section(): the measured ground along a line, where it crosses accepted features, and the cuts worked out in the
project (floor level, cover and mineral kept apart). A cut is drawn as it was calculated: straight down at its
outline. Benches and berms are not designed here, and the drawing says so.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np

from survey.raster import SurveyError
from survey.terrain import _covered, _heights, _open, read_surface, sample_line

MAX_LEVELS = 400
MAX_VERTICES = 400_000
CONTOUR_CELLS = 1_500_000


def _smooth(z, sx, sy):
    """Gaussian smoothing (sigma in cells) that ignores cells without data and does not grow into them."""
    ok = np.isfinite(z)
    mean = float(z[ok].mean())
    num, den = np.where(ok, z - mean, 0.0), ok.astype(np.float64)
    for axis, s in ((1, sx), (0, sy)):
        if s < 0.3:
            continue
        r = min(60, int(math.ceil(3 * s)))
        w = np.exp(-0.5 * (np.arange(r + 1) / s) ** 2)
        for k, arr in enumerate((num, den)):
            out = arr * w[0]
            for i in range(1, min(r, arr.shape[axis] - 1) + 1):
                lo = [slice(None), slice(None)]
                hi = [slice(None), slice(None)]
                lo[axis], hi[axis] = slice(None, -i), slice(i, None)
                out[tuple(lo)] += w[i] * arr[tuple(hi)]
                out[tuple(hi)] += w[i] * arr[tuple(lo)]
            if k == 0:
                num = out
            else:
                den = out
    return np.where(ok, num / np.where(ok, den, 1.0) + mean, np.nan)


def _relief(dem, area, n=12):
    """(lowest, highest) of small patches spread over the area, or None: what can be known of a large file without reading all of it."""
    from shapely.geometry import Point
    from shapely.prepared import prep
    a, _b, x0, _d, e, y0 = dem.transform
    lo_x, lo_y, hi_x, hi_y = area.bounds
    near, got = prep(area), []
    with _open(dem) as ds:
        for i in range(n):
            for j in range(n):
                x, y = lo_x + (hi_x - lo_x) * (j + 0.5) / n, lo_y + (hi_y - lo_y) * (i + 0.5) / n
                c, r = int((x - x0) / a) - 4, int((y - y0) / e) - 4
                if 0 <= c <= dem.width - 8 and 0 <= r <= dem.height - 8 and near.contains(Point(x, y)):
                    got.append(float(_heights(ds, c, r, 8, 8).mean()))
    got = [v for v in got if math.isfinite(v)]
    return (min(got), max(got)) if got else None


def _too_many(lo, hi, interval, least=""):
    n = math.floor(hi / interval + 1e-9) - math.ceil(lo / interval - 1e-9) + 1
    if n > MAX_LEVELS:
        fits = next((f"{v:g} m or more" for v in (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50) if v > interval and 1.2 * (hi - lo) / v <= MAX_LEVELS), "")
        raise SurveyError(f"{least}{n:,} contour levels between RL {lo:.1f} and {hi:.1f}: choose a larger interval{', ' + fits if fits else ''}.")


def contours(dem, area, interval, smooth_m=0.5, index_every=5, min_loop_m2=10.0, max_cells=CONTOUR_CELLS):
    """Contour lines inside `area` (a polygon in the model's CRS): {'lines': [{'rl', 'index', 'closed', 'coords'}],
    'interval', 'smooth_m', 'cell_m', 'min_rl', 'max_rl', 'left_out', 'fit_p95_m', 'warnings'}."""
    import shapely
    from contourpy import LineType, contour_generator
    if area.geom_type not in ("Polygon", "MultiPolygon") or area.is_empty:
        raise SurveyError("Contours need an area.")
    if not (0.05 <= interval <= 100):
        raise SurveyError("The contour interval must be between 0.05 and 100 m.")
    if not (0 <= smooth_m <= 10):
        raise SurveyError("Smoothing must be between 0 and 10 m.")
    x0, y0, x1, y1 = area.bounds
    if (x1 - x0) * (y1 - y0) / (dem.cell[0] * dem.cell[1]) > max_cells:             # reading it all can take minutes: no need for that to say no
        seen = _relief(dem, area)
        if seen:
            _too_many(*seen, interval, "At least ")
    surf = read_surface(dem, area.bounds, margin=3 + math.ceil(3 * smooth_m / min(dem.cell)), max_cells=max_cells)
    share, _have, _missing, warn = _covered(surf, area, dem)
    warn = [w.replace("its volume is NOT included", "no lines are drawn there").replace("Large area: worked", "Large area: drawn")
            .replace("drawn out on", "drawn from") for w in warn]
    z = _smooth(surf.z, smooth_m / surf.dx, smooth_m / surf.dy) if smooth_m else surf.z
    inside = z[(share > 0) & np.isfinite(z)]
    lo, hi = float(inside.min()), float(inside.max())
    _too_many(lo, hi, interval)
    k0, k1 = math.ceil(lo / interval - 1e-9), math.floor(hi / interval + 1e-9)
    x, y = surf.centres()
    gen = contour_generator(x, y, np.ma.masked_invalid(z), line_type=LineType.Separate, corner_mask=True)
    shapely.prepare(area)
    cell = max(surf.dx, surf.dy)
    lines, left_out, total = [], 0, 0
    for k in range(k0, k1 + 1):
        keep = []
        for c in gen.lines(k * interval):
            if len(c) < 3:
                continue
            closed = bool((c[0] == c[-1]).all())
            if closed and len(c) >= 4 and shapely.Polygon(c).area < min_loop_m2:
                left_out += 1
                continue
            keep.append(shapely.LineString(c))
        if not keep:
            continue
        for g in shapely.intersection(np.array(keep, dtype=object), area):
            g = shapely.line_merge(g) if g.geom_type == "MultiLineString" else g
            for part in getattr(g, "geoms", [g]):
                if part.geom_type != "LineString" or part.length < 2 * cell:
                    continue
                q = shapely.simplify(part, 0.25 * cell)
                xy = shapely.get_coordinates(q)
                total += len(xy)
                lines.append({"rl": round(k * interval, 6), "index": k % index_every == 0, "closed": bool(q.is_ring),
                              "coords": [[float(a), float(b)] for a, b in xy]})
        if total > MAX_VERTICES:
            raise SurveyError("Too many contour lines for one drawing: choose a larger interval, a smaller area or more "
                              "smoothing.")
    if not lines:
        raise SurveyError(f"No contour falls in this area: the ground lies between RL {lo:.2f} and {hi:.2f}. Choose a smaller "
                          "interval.")
    pts = np.concatenate([np.asarray(q["coords"]) for q in lines])
    want = np.concatenate([np.full(len(q["coords"]), q["rl"]) for q in lines])
    step = max(1, len(pts) // 40_000)
    off = np.abs(surf.sample(pts[::step, 0], pts[::step, 1]) - want[::step])
    off = off[np.isfinite(off)]
    return {"lines": lines, "interval": interval, "index_every": index_every, "smooth_m": smooth_m, "vertices": total,
            "cell_m": [surf.dx, surf.dy], "min_rl": lo, "max_rl": hi, "left_out": left_out, "warnings": warn,
            "fit_p95_m": float(np.percentile(off, 95)) if off.size else None}


def overlay_record(c, dem, area):
    """The contours as an overlay layer (survey.overlay record) in the model's own CRS: it is shown, hidden and
    removed like any other layer and follows the image's positioning. Only index contours carry a label."""
    import time
    import uuid
    key = f"contours|{dem.fingerprint}|{c['interval']}|{c['smooth_m']}|{c['cell_m']}|{area.wkb_hex}"
    feats = [{"kind": "line", "coords": q["coords"], "holes": [], "name": f"RL {q['rl']:g}" if q["index"] else "",
              "layer": f"contours {c['interval']:g} m", "description": "", "category": "", "note": f"RL {q['rl']:g}", "i": i}
             for i, q in enumerate(c["lines"])]
    return {"id": uuid.uuid4().hex[:10], "name": f"Contours {c['interval']:g} m ({dem.name})", "path": dem.path,
            "sha256": hashlib.sha256(key.encode()).hexdigest(), "format": "CONTOURS", "crs": dem.crs_wkt,
            "crs_label": dem.crs_label, "features": feats, "shown": True, "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "report": {"features": len(feats), "vertices": c["vertices"], "kinds": {"line": len(feats)}}}


# ---------------------------------------------------------------------------------------------------- sections
def _spans(line, geom):
    """[(from, to)] chainages where the line runs inside a polygon."""
    import shapely
    g = line.intersection(geom)
    out = []
    for part in getattr(g, "geoms", [g]):
        if part.geom_type == "LineString" and part.length > 0:
            c = [shapely.line_locate_point(line, shapely.Point(q)) for q in (part.coords[0], part.coords[-1])]
            out.append((float(min(c)), float(max(c))))
    out.sort()
    merged = []
    for a, b in out:                                    # a bend of the line inside the polygon splits nothing
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def section(dem, line, name="", features=(), cuts=(), years_of=None):
    """The section along `line`. features: dicts name, category, geom; cuts: dicts name, geom, floor_rl, cover_m,
    worked (polygons where the cover is gone). years_of(d, x, y, z): the year-wise plan along the line
    (survey.yearplan.section_years). All geometry in the model's CRS."""
    import shapely
    from shapely.geometry import Point
    if line.geom_type != "LineString" or line.length <= 0:
        raise SurveyError("A section needs a line.")
    if not line.is_simple:
        raise SurveyError("This line crosses itself; draw the section as a simple line.")
    crossings, at = [], []
    for f in features:
        g = f["geom"]
        if not g.intersects(line):
            continue
        if g.geom_type in ("Polygon", "MultiPolygon"):
            for a, b in _spans(line, g):
                crossings.append({"name": f["name"], "category": f["category"], "from": a, "to": b})
        elif g.geom_type == "LineString":
            hit = g.intersection(line)
            for q in getattr(hit, "geoms", [hit]):
                m = float(shapely.line_locate_point(line, Point(q.coords[0])))
                crossings.append({"name": f["name"], "category": f["category"], "from": m, "to": m})
    spans = []
    for c in cuts:
        gone = [s for w in c.get("worked", ()) for s in _spans(line, w)]
        for a, b in _spans(line, c["geom"]):
            spans.append((c, a, b, gone))
            at += [a, b] + [v + e for s in gone for v in s for e in (-1e-3, 1e-3)]
    d, x, y, z = sample_line(dem, line, at)
    drawn = []
    for c, a, b, gone in spans:
        floor, cover = float(c["floor_rl"]), float(c["cover_m"] or 0)
        idx = np.nonzero((d >= a - 1e-9) & (d <= b + 1e-9))[0]
        fresh = np.ones(len(idx), bool)
        for s0, s1 in gone:
            fresh &= ~((d[idx] >= s0) & (d[idx] <= s1))
        top = z[idx]
        bot = np.minimum(top, floor)
        mid = np.where(fresh, np.maximum(bot, top - cover), top)       # under the cover, or the ground where it is gone
        ok = np.isfinite(top)
        runs = np.split(np.arange(len(idx)), np.nonzero(np.diff(ok.astype(int)))[0] + 1)
        for r in runs:
            if len(r) < 2 or not ok[r[0]] or not (top[r] > bot[r]).any():
                continue
            t, m, q, dd = top[r], mid[r], bot[r], d[idx][r]
            drawn.append({"name": c["name"], "floor_rl": floor, "cover_m": cover, "chainage": dd.tolist(), "top": t.tolist(),
                          "mid": m.tolist(), "bottom": q.tolist(), "cover_m2": float(np.trapezoid(t - m, dd)),
                          "mineral_m2": float(np.trapezoid(m - q, dd))})
    ok = np.isfinite(z)
    crossings.sort(key=lambda q: (q["from"], q["to"]))
    warn = []
    if not ok.all():
        gap = float(np.diff(d)[~(ok[1:] & ok[:-1])].sum())
        warn.append(f"No height data along {gap:,.1f} m of this line: the ground is not drawn there.")
    straight = len(line.coords) == 2
    if not straight:
        warn.append(f"The section line has {len(line.coords) - 2} bend(s): distances are along the line.")
    years = years_of(d, x, y, z) if years_of else []
    if years and not any(q["pieces"] for q in years):
        years = []
        warn.append("The year-wise plan digs or dumps nothing along this line.")
    if years:
        warn.append("Years are from the year-wise DRAFT; faces are drawn upright at the middle of the slope.")
    if drawn:
        warn.append("Cuts are drawn straight down, as calculated: no benches or berms are designed.")
    return {"name": name, "chainage": d.tolist(), "rl": [float(v) if k else None for v, k in zip(z, ok)],
            "length_m": float(line.length), "min_rl": float(z[ok].min()), "max_rl": float(z[ok].max()), "cuts": drawn,
            "years": years, "crossings": crossings, "bends": [float(shapely.line_locate_point(line, Point(q))) for q in line.coords[1:-1]],
            "start": [float(x[0]), float(y[0])], "end": [float(x[-1]), float(y[-1])], "line": [list(q) for q in line.coords],
            "warnings": warn}


def true_north(crs_wkt, x, y):
    """Direction of true north in the grid at (x, y): degrees clockwise from grid north."""
    from pyproj import CRS, Transformer
    tr = Transformer.from_crs(CRS.from_wkt(crs_wkt), 4326, always_xy=True)
    lon, lat = tr.transform(x, y)
    e, n = tr.transform(lon, lat + 1e-3, direction="INVERSE")
    return math.degrees(math.atan2(e - x, n - y))


__all__ = ["contours", "overlay_record", "section", "true_north"]
