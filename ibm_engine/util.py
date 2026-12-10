"""Shared helpers: true geometry (step 7), colours, text, DMS parsing, fits, areas."""
from __future__ import annotations

import math
import random
import re

import numpy as np
from ezdxf import colors
from ezdxf import path as ezpath
from ezdxf.render import hatching
from pyproj import Geod
from shapely import set_precision
from shapely.geometry import GeometryCollection, LineString, Point, Polygon
from shapely.ops import unary_union

from .params import DEFAULT

GEOD = Geod(ellps="WGS84")
TEXT_TYPES = ("MTEXT", "TEXT")
LINEAR_TYPES = ("LINE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ARC", "ELLIPSE", "CIRCLE")


def hkey(handle: str) -> int:
    """Sort key for DXF handles (hex) — every loop is ordered by this (guide 8.6)."""
    try:
        return int(handle, 16)
    except (TypeError, ValueError):
        return 0


# ----------------------------------------------------------------------------- geometry (step 7)
def _flat(p, dist):
    out = []
    for v in p.flattening(distance=dist, segments=8):
        q = (v.x, v.y)
        if not out or math.dist(q, out[-1]) > 1e-9:
            out.append(q)
    return out


def _ring_ap(pts):
    a = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        a += x1 * y2 - x2 * y1
    per = sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))
    return abs(a) / 2, per


def _flat_adaptive(p, dist, ring, rel):
    """Flatten to the sagitta tolerance; a closed curved ring is flattened finer when needed so that its
    area error ((2/3)·s·perimeter / area) stays below rel (default: half of the round-trip area tolerance)."""
    return _flat_adaptive_used(p, dist, ring, rel)[0]


def _flat_adaptive_used(p, dist, ring, rel):
    """_flat_adaptive, and the sagitta tolerance it used: (points, tolerance)."""
    pts = _flat(p, dist)
    if ring and len(pts) >= 4 and getattr(p, "has_curves", True):
        a, per = _ring_ap(pts)
        if a > 0 and per > 0:
            need = 1.5 * rel * a / per
            if need < dist:
                used = max(need, dist * 1e-4)
                return _flat(p, used), used
    return pts, dist


def densify(pts, maxlen):
    if len(pts) < 2:
        return pts
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        n = int(math.dist(a, b) / maxlen)
        for i in range(1, n + 1):
            t = i / (n + 1)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        out.append(b)
    return out


def is_curvy(e):
    t = e.dxftype()
    if t in ("SPLINE", "ARC", "CIRCLE", "ELLIPSE"):
        return True
    if t == "LWPOLYLINE":
        return any(abs(p[4]) > 1e-12 for p in e.get_points())
    if t == "POLYLINE":
        return any(abs(v.dxf.get("bulge", 0)) > 1e-12 for v in e.vertices)
    return False


def is_closed_flag(e):
    t = e.dxftype()
    if t == "CIRCLE":
        return True
    if t == "LWPOLYLINE":
        return bool(e.closed)
    if t == "POLYLINE":
        return bool(e.is_closed)
    if t == "SPLINE":
        return bool(e.closed)
    return False


def entity_geoms(e, params=DEFAULT, u=1.0, area_rel=None):
    """DXF entity -> list of (kind, data); kind in line|ring|point|hatch.
    Bulges, OCS extrusion, splines and arcs go through ezdxf.path (true curves),
    then are flattened to the sagitta tolerance and densified to <= 1 m.
    u = drawing units per metre; area_rel = allowed relative area error of curved rings."""
    dist = params.curve_sagitta_m * u
    rel = area_rel if area_rel is not None else params.roundtrip_area_pct / 100 / 2
    t = e.dxftype()
    if t == "POINT":
        p = e.dxf.location
        return [("point", [(p.x, p.y)])]
    if t in LINEAR_TYPES:
        if t == "POLYLINE" and e.get_mode() not in ("AcDb2dPolyline", "AcDb3dPolyline"):
            return []
        p = ezpath.make_path(e)
        out = []
        closed = is_closed_flag(e)
        for sp in (p.sub_paths() if p.has_sub_paths else [p]):
            pts = _flat_adaptive(sp, dist, closed or sp.is_closed, rel)
            if len(pts) < 2:
                continue
            if closed and math.dist(pts[0], pts[-1]) > 1e-6:
                pts = pts + [pts[0]]
            if is_curvy(e):
                pts = densify(pts, params.curve_max_segment_m * u)
            gap = math.dist(pts[0], pts[-1])
            # a ring needs >= 4 positions: a closed 2-vertex polyline (A -> B -> A) encloses nothing and is drawn as
            # the line CAD shows (it was dropped from the KMZ and broke Polygon() before)
            out.append(("ring" if (closed or gap < 1e-6) and len(pts) > 3 else "line", pts))
        return out
    if t == "HATCH":
        paths, trimmed, shared = hatch_rings(e, params, u, area_rel=area_rel)
        rings = [pts for _, pts, _ in paths if pts is not None]       # a malformed path is reported by the audit
        lines = []
        if not e.dxf.solid_fill:
            # ezdxf jiggles the pattern origin with random(); seed it from the handle so the
            # output is byte-identical on every run (guide 8.6), and restore the global state.
            state = random.getstate()
            random.seed(hkey(e.dxf.handle))
            try:
                for a, b in hatching.hatch_entity(e):
                    lines.append(((a.x, a.y), (b.x, b.y)))
            except Exception:
                pass
            finally:
                random.setstate(state)
        pl = e.pattern.lines if e.pattern else []
        data = {
            "rings": rings, "pattern_lines": lines, "pattern": e.dxf.pattern_name.upper().split(",")[0].strip(),
            "angle": e.dxf.get("pattern_angle", 0), "scale": e.dxf.get("pattern_scale", 1),
            "def_angles": [round(l.angle, 3) for l in pl],
            "def_spacing": [round(math.hypot(*l.offset), 4) for l in pl],
            "solid": bool(e.dxf.solid_fill)}
        if trimmed:
            data["trimmed_edges"] = trimmed     # (path, edge, overshoot in drawing units), disclosed by classify
        if shared:
            data["shared_curves"] = shared      # (path, path, length in drawing units) sampled once, disclosed
        return [("hatch", data)]
    return []


class BoundedCache:
    """Least-recently-used cache of at most n values, rebuilt by make() on a miss. Used where a whole plate's derived
    geometry used to be kept: rebuilding is deterministic, so callers get the same values with bounded memory."""

    def __init__(self, n):
        import collections
        self.n = n
        self._d = collections.OrderedDict()

    def get(self, key, make):
        if key in self._d:
            self._d.move_to_end(key)
            return self._d[key]
        v = self._d[key] = make()
        if len(self._d) > self.n:
            self._d.popitem(last=False)
        return v


def safe_union(geoms):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return GeometryCollection()
    try:
        return unary_union(geoms)
    except Exception:
        try:
            return unary_union([set_precision(g.buffer(0) if g.geom_type in ("Polygon", "MultiPolygon") else g, 0.001)
                                for g in geoms])
        except Exception:
            return unary_union([set_precision(g, 0.01).buffer(0) if g.geom_type in ("Polygon", "MultiPolygon")
                                else set_precision(g, 0.01) for g in geoms])


def hatch_polygon(rings):
    """Outer ring + islands -> one polygon with holes (never overlapping polygons)."""
    polys = [set_precision(Polygon(r).buffer(0), 0.0005) for r in rings if len(r) >= 4]
    polys = [p for p in polys if p.area > 1e-6]
    if not polys:
        return None
    polys.sort(key=lambda p: -p.area)
    res = []
    for p in polys:
        for i, q in enumerate(res):
            if q.contains(p.representative_point()):
                res[i] = q.difference(p)
                break
        else:
            res.append(p)
    return safe_union(res)


SAME_CURVE_M = 1e-6          # two curved edges this close everywhere along a stretch are one source curve there
SHARED_STRETCH_M = 0.01      # shorter coincidences (curves that cross or touch) are not a shared boundary


def hatch_rings(e, params=DEFAULT, u=1.0, area_rel=None):
    """The boundary paths of a HATCH flattened as util.entity_geoms uses them.

    -> ([(path index, ring or None, error)], trimmed [(path, edge, overshoot)], shared [(path, path, length)]).

    Each path is flattened on its own, so where two loops share a boundary curve (adjacent regions of one hatch), each
    loop samples its own copy at its own tolerance and the two polylines differ; snapped and joined, they can enclose
    slivers that no loop and no drawing has (Mitra 1142A / 13CA7, 10 December 2026). Where two curved edges of different
    loops are proven to be the same source curve - densely sampled, they lie within SAME_CURVE_M of each other along a
    stretch of at least SHARED_STRETCH_M - that stretch is sampled once, from the curve, at the finer of the two loops'
    own tolerances, and both loops use those vertices between their own end points (review of 10 December 2026: taking
    one loop's vertices for the other coarsened a narrow loop). A replacement that would leave a loop invalid where it
    was valid, or split it into more pieces, is not made. Nothing is closed or filled: a gap between boundaries that are
    not the same curve, however narrow, is left exactly as drawn."""
    dist = params.curve_sagitta_m * u
    rel = area_rel if area_rel is not None else params.roundtrip_area_pct / 100 / 2
    out, trimmed, curves, used = [], [], [], {}
    many = len(e.paths) > 1
    for i, bp in enumerate(e.paths):
        try:
            hp = hatch_boundary_path(bp, e, params.vertex_dedup_m * u, trimmed, i, curves if many else None)
            pts, used[i] = _flat_adaptive_used(hp, dist, True, rel)
            if len(pts) < 3:
                out.append((i, None, "fewer than 3 positions"))
                continue
            if math.dist(pts[0], pts[-1]) > 1e-6:
                pts = pts + [pts[0]]
            out.append((i, pts, None))
        except Exception as exc:  # malformed boundary path: reported by the audit
            out.append((i, None, f"{type(exc).__name__}: {exc}"))
    shared = _sample_shared_curves(out, curves, used, SAME_CURVE_M * u, SHARED_STRETCH_M * u, dist) if len(curves) > 1 else []
    return out, trimmed, shared


def _sample_shared_curves(paths, curves, used, same, stretch_min, dist):
    """Make loops that share a proven source curve use one sampling of it (see hatch_rings). Changes `paths` in place.
    used: each path's own sagitta tolerance. -> [(earlier path, later path, stretch length)]. Each curve is sampled
    densely (within same / 4) for the proof and its segments indexed, so a point's distance to a curve is one
    nearest-segment lookup."""
    import numpy as np
    import shapely
    cache = {}

    def curve_points(k, tol):
        """The curve alone, flattened as the rings are (_flat): ezdxf closes a single-edge path with a straight line back
        to its start, which is not part of the curve and is left out."""
        seg = curves[k][2]
        pts = _flat(seg, tol)
        cmds = seg.commands()
        if cmds and cmds[-1].type == ezpath.Command.LINE_TO and len(pts) > 2:
            pts = pts[:-1]
        return pts

    def dense(k):
        if k not in cache:
            arr = np.asarray(curve_points(k, same / 4), dtype=float)
            cache[k] = (arr, shapely.STRtree(shapely.linestrings(np.stack([arr[:-1], arr[1:]], axis=1))))
        return cache[k]

    def nearest(k, pts):
        """(distance, nearest segment index) of each point to curve k, in the points' order."""
        pts = np.asarray(pts, dtype=float)
        (src, seg), d = dense(k)[1].query_nearest(shapely.points(pts), return_distance=True, all_matches=False)
        dist_, idx = np.full(len(pts), np.inf), np.zeros(len(pts), dtype=int)
        dist_[src], idx[src] = d, seg
        return dist_, idx

    def health(ring):
        poly = Polygon(ring)
        return poly.is_valid, len(polygons_of(poly.buffer(0)))

    def resample(ring, k, lo_seg, hi_seg, stretch, canon):
        """The ring with its run along the stretch replaced by the common vertices between its own run end points;
        None if the ring does not run along the stretch exactly once."""
        body = ring[:-1]
        d, idx = nearest(k, body)
        flags = list((d <= same) & (idx >= lo_seg) & (idx < hi_seg))
        starts = [i for i in range(len(body)) if flags[i] and not flags[i - 1]]
        if len(starts) != 1:
            return None
        k0 = starts[0]
        body, flags = body[k0:] + body[:k0], flags[k0:] + flags[:k0]
        run = flags.index(False) if False in flags else len(flags)
        if run < 2:
            return None
        first, last = body[0], body[run - 1]
        t0, t1 = stretch.project(Point(first)), stretch.project(Point(last))
        lo, hi = min(t0, t1), max(t0, t1)
        inner = [q for t, q in canon if lo + same < t < hi - same]
        if t0 > t1:
            inner.reverse()
        new = [first] + inner + [last] + body[run:]
        return new + [new[0]]
    rings = {i: pts for i, pts, _ in paths if pts is not None}
    # candidate pairs: curves of different loops whose boxes (widened by the sampling tolerance) meet
    tree = shapely.STRtree([shapely.box(*c[3]) for c in curves])
    left, right = tree.query(shapely.box(*(np.array([c[3] for c in curves]).T
                                           + np.array([[-dist], [-dist], [dist], [dist]]))))
    pairs = sorted({(int(x), int(y)) for x, y in zip(left, right) if curves[x][0] < curves[y][0]})
    done = []
    for a, b in pairs:
        pa, pb = curves[a][0], curves[b][0]
        if pa not in rings or pb not in rings:
            continue
        coords = dense(b)[0]
        on = np.flatnonzero(nearest(a, coords)[0] <= same)
        if len(on) < 2 or on[-1] - on[0] + 1 != len(on):
            continue                                          # no single coincident stretch: both stay as drawn
        stretch = LineString(coords[on[0]:on[-1] + 1])
        if stretch.length < stretch_min:
            continue
        # one sampling of the stretch, from the curve, at the finer of the two loops' tolerances
        tol = min(used.get(pa, dist), used.get(pb, dist))
        canon = sorted((stretch.project(Point(q)), q) for q in curve_points(b, tol) if stretch.distance(Point(q)) <= same)
        new_b = resample(rings[pb], b, on[0], on[-1], stretch, canon)
        a_lo, a_hi = nearest(a, [coords[on[0]], coords[on[-1]]])[1]
        new_a = resample(rings[pa], a, min(a_lo, a_hi), max(a_lo, a_hi) + 1, stretch, canon)
        if new_a is None or new_b is None:
            continue                                          # a loop does not run along the stretch once
        worse = False
        for old_r, new_r in ((rings[pa], new_a), (rings[pb], new_b)):
            (v0, n0), (v1, n1) = health(old_r), health(new_r)
            worse |= (v0 and not v1) or n1 > n0
        if worse:
            continue                                          # never leave a loop broken: both stay as drawn
        rings[pa], rings[pb] = new_a, new_b
        done.append((pa, pb, stretch.length))
    if done:
        for k, (i, pts, err) in enumerate(paths):
            if pts is not None:
                paths[k] = (i, rings[i], err)
    return done


def hatch_boundary_path(bp, e, tol, trimmed=None, index=None, curves=None):
    """ezdxf path of one hatch boundary path. In an edge path, a spline edge that runs past the loop's corners (both
    neighbouring corners lie on its curve within tol, but not at its ends) is replaced by the exact piece between those
    corners, in the loop's direction. Joined as drawn, the extra curve and the straight joins back to the corners make
    the loop cross itself and add or remove thin lenses beside the curve (Mitra 1142A / 13CA7: splines stored whole and
    reversed, 7.6 cm and 84 cm past the corners, while the neighbouring loop uses the trimmed pieces). An edge whose
    ends already meet its neighbours, and every other path, is used exactly as drawn. trimmed collects
    (index, edge, overshoot); curves collects (index, edge, its own path, bounding box) of every curved edge."""
    from ezdxf.entities.boundary_paths import EdgePath
    if isinstance(bp, EdgePath) and len(bp.edges) > 1:
        edges, done = _trim_spline_edges(list(bp.edges), tol)
        if done:
            fixed = EdgePath()
            fixed.edges = edges
            fixed.path_type_flags = bp.path_type_flags
            if trimmed is not None:
                trimmed.extend((index, j, over) for j, over in done)
            bp = fixed
    if curves is not None and isinstance(bp, EdgePath):
        from ezdxf.entities.boundary_paths import ArcEdge, EllipseEdge, SplineEdge
        for j, ed in enumerate(bp.edges):
            if isinstance(ed, (ArcEdge, EllipseEdge, SplineEdge)):
                seg = ezpath.from_hatch_edge_path([ed], ocs=e.ocs(), elevation=e.dxf.elevation.z)
                box = ezpath.bbox([seg])
                curves.append((index, j, seg, (box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y)))
    return ezpath.from_hatch_boundary_path(bp, ocs=e.ocs(), elevation=e.dxf.elevation.z)


def _trim_spline_edges(edges, tol):
    from ezdxf.entities.boundary_paths import SplineEdge
    from ezdxf.math import BSpline, Vec2
    out, done, n = [], [], len(edges)
    for j, ed in enumerate(edges):
        if not isinstance(ed, SplineEdge) or not len(ed.control_points):
            out.append(ed)
            continue
        try:
            s = BSpline(ed.control_points, order=ed.degree + 1, knots=ed.knot_values, weights=ed.weights or None)
            P, Q = Vec2(edges[j - 1].end_point), Vec2(edges[(j + 1) % n].start_point)
            S, E = Vec2(s.point(0)), Vec2(s.point(s.max_t))
            if P.distance(S) <= tol and Q.distance(E) <= tol:
                out.append(ed)                                   # meets its neighbours as drawn
                continue
            tp, tq = s.point_inversion(P), s.point_inversion(Q)
            if P.distance(Vec2(s.point(tp))) > tol or Q.distance(Vec2(s.point(tq))) > tol or abs(tp - tq) < 1e-9:
                out.append(ed)                                   # a corner is not on the curve: keep it as drawn
                continue
            lo, hi = sorted((tp, tq))
            far = s.point(hi)
            piece = s.split(lo)[1] if lo > 1e-12 else s
            th = piece.point_inversion(far)
            if th < piece.max_t - 1e-12:
                piece = piece.split(th)[0]
            if tp > tq:
                piece = piece.reverse()
            new = SplineEdge()
            new.degree = piece.degree
            new.knot_values = list(piece.knots())
            new.control_points = [Vec2(c) for c in piece.control_points]
            new.weights = list(piece.weights()) if piece.is_rational else []
            new.rational = int(piece.is_rational)
            new.periodic = 0
            over = max(min(P.distance(S), P.distance(E)), min(Q.distance(S), Q.distance(E)))
            out.append(new)
            done.append((j, over))
        except Exception:                                        # an edge that cannot be evaluated stays as drawn
            out.append(ed)
    return out, done


def polygons_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [x for x in getattr(g, "geoms", []) if x.geom_type == "Polygon"]


# ----------------------------------------------------------------------------- colour / linetype
def _layer(doc, name):
    """Layer table entry or None (an entity may sit on a layer missing from the LAYER table; AutoCAD treats
    such a layer as colour 7, CONTINUOUS — ezdxf raises instead)."""
    try:
        return doc.layers.get(name)
    except Exception:
        return None


def resolve_aci(e, doc, insert=None):
    c = e.dxf.get("color", 256)
    if c == 0 and insert is not None:
        c = insert.dxf.get("color", 256)
    if c in (0, 256):
        lay = _layer(doc, e.dxf.layer)
        c = abs(lay.dxf.color) if lay else 7
    return c


def rgb_of(e, doc, insert=None):
    """Colour order: entity true colour -> entity ACI -> ByBlock -> ByLayer (true colour, ACI)."""
    tc = e.dxf.get("true_color")
    if tc is not None:
        return tuple(colors.int2rgb(tc)), f"true colour #{tc:06X}"
    c = e.dxf.get("color", 256)
    if c == 0 and insert is not None:
        tc = insert.dxf.get("true_color")
        if tc is not None:
            return tuple(colors.int2rgb(tc)), f"ByBlock true colour #{tc:06X}"
        c = insert.dxf.get("color", 256)
        if c not in (0, 256):
            return tuple(colors.aci2rgb(c)), f"ByBlock ACI {c}"
    if c in (0, 256):
        lay = _layer(doc, e.dxf.layer)
        if lay is not None and lay.dxf.get("true_color") is not None:
            return tuple(colors.int2rgb(lay.dxf.true_color)), "layer true colour"
        c = abs(lay.dxf.color) if lay else 7
        return tuple(colors.aci2rgb(c)), f"ByLayer ACI {c}"
    return tuple(colors.aci2rgb(c)), f"ACI {c}"


def linetype_of(e, doc):
    lt = e.dxf.get("linetype", "BYLAYER")
    if lt.upper() == "BYLAYER":
        lay = _layer(doc, e.dxf.layer)
        lt = lay.dxf.linetype if lay else "Continuous"
    if lt.upper() == "BYBLOCK":
        lt = "Continuous"
    return lt


def linetype_class(lt: str) -> str:
    """Comparable linetype family: CONT, or the name without its trailing size digits."""
    u = (lt or "CONTINUOUS").upper()
    if u in ("CONTINUOUS", "BYLAYER", "BYBLOCK", ""):
        return "CONT"
    u = re.sub(r"W\d+$", "", u)          # ACAD_ISO02W100 -> ACAD_ISO02
    u = re.sub(r"(X2|2|\.5X)$", "", u)    # DASHED2 / DASHEDX2 -> DASHED
    return u


def is_dashed(lt: str) -> bool:
    return linetype_class(lt) != "CONT"


def kml_color(rgb, alpha=255):
    r, g, b = rgb
    return f"{alpha:02x}{b:02x}{g:02x}{r:02x}"


def kml_decode(s):
    a, b, g, r = (int(s[i:i + 2], 16) for i in (0, 2, 4, 6))
    return (r, g, b), a


# ----------------------------------------------------------------------------- text
def text_plain(e) -> str:
    t = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
    t = (t.replace("%%d", "°").replace("%%D", "°").replace("%%c", "Ø").replace("%%C", "Ø")
         .replace("%%p", "±").replace("%%P", "±").replace("\\v", "").replace("\x0b", ""))
    t = re.sub(r"%%[uUoO]", "", t).replace("\t", " ")
    t = re.sub(r"\s*\n\s*", " / ", t.strip())
    return re.sub(r"\s{2,}", " ", t).strip()


def text_height(e) -> float:
    if e.dxftype() == "MTEXT":
        return float(e.dxf.get("char_height", 2.5) or 2.5)
    return float(e.dxf.get("height", 2.5) or 2.5)


def norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}
ROMAN_INV = {v: k for k, v in ROMAN.items()}
_ORD_WORDS = "FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH"
_YR_NUM = r"(?:(VIII|VII|VI|IX|IV|X|V|III|II|I)|(\d{1,2})|(" + _ORD_WORDS + r"))"
_YEAR_LABEL = [re.compile(r"^\s*" + _YR_NUM + r"\s*(?:ST|ND|RD|TH)?\.?\s*(?:YR|YRS|YEAR|YEARS)\.?\s*$", re.I),
               re.compile(r"^\s*(?:YR|YEAR)\.?\s*[-:]?\s*" + _YR_NUM + r"\s*(?:ST|ND|RD|TH)?\.?\s*$", re.I)]


def parse_year_label(s):
    """'II YR', 'ii yr.', 'IST YR', '1st Year', 'YEAR III', 'FIRST YEAR' -> 2, 2, 1, 1, 3, 1; anything else -> None.
    One parser for every year label (never a second regex that can disagree with the first)."""
    for rx in _YEAR_LABEL:
        m = rx.match(s or "")
        if not m:
            continue
        r, d, w = m.group(1), m.group(2), m.group(3)
        if r:
            return ROMAN_INV.get(r.upper())
        if d:
            n = int(d)
            return n if 1 <= n <= 20 else None
        if w:
            return ORDINAL.get(w.upper())
    return None
ORDINAL = {"FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5, "SIXTH": 6, "SEVENTH": 7,
           "EIGHTH": 8, "NINTH": 9, "TENTH": 10, "1ST": 1, "2ND": 2, "3RD": 3, "4TH": 4, "5TH": 5}

# ----------------------------------------------------------------------------- coordinates
_DMS = r"(\d{1,3})\s*[°º˚d:\s]\s*(\d{1,2})\s*['’′m:\s]\s*(\d{1,2}(?:\.\d+)?)\s*(?:\"|”|″|''|s)?"
_LAT = re.compile(r"(?:\b([NS])\s*:?\s*" + _DMS + r")|(?:" + _DMS + r"\s*([NS])\b)", re.I)
_LON = re.compile(r"(?:\b([EW])\s*:?\s*" + _DMS + r")|(?:" + _DMS + r"\s*([EW])\b)", re.I)
_DEC = re.compile(r"(\d{1,3}\.\d{4,})\s*°?\s*([NSEW])", re.I)


def dms2dd(d, m, s):
    return float(d) + float(m) / 60 + float(s) / 3600


def dd2dms(x, pos, neg):
    h = pos if x >= 0 else neg
    x = abs(x)
    d = int(x)
    m = int((x - d) * 60)
    s = (x - d - m / 60) * 3600
    if round(s, 2) >= 60:
        s = 0
        m += 1
    if m == 60:
        m = 0
        d += 1
    return f"{d}°{m:02d}'{s:05.2f}\"{h}"


def _one(rx, s, pos_h):
    m = rx.search(s)
    if not m:
        return None
    g = m.groups()
    if g[0]:
        hemi, d, mi, se = g[0], g[1], g[2], g[3]
    else:
        d, mi, se, hemi = g[4], g[5], g[6], g[7]
    v = dms2dd(d, mi, se)
    return (-v if hemi.upper() != pos_h else v), m.group(0).strip()


def parse_latlon(s: str):
    """Return (lat, lon, raw_lat, raw_lon) from one text, or partial (lat, None, ...)."""
    s2 = s.replace("/", " ").replace("|", " ")
    lat = _one(_LAT, s2, "N")
    lon = _one(_LON, s2, "E")
    if lat is None or lon is None:
        dec = {h.upper(): float(v) for v, h in _DEC.findall(s2)}
        if lat is None and ("N" in dec or "S" in dec):
            lat = (dec.get("N", -dec.get("S", 0)), f"{dec.get('N', dec.get('S'))}")
        if lon is None and ("E" in dec or "W" in dec):
            lon = (dec.get("E", -dec.get("W", 0)), f"{dec.get('E', dec.get('W'))}")
    return (lat[0] if lat else None, lon[0] if lon else None,
            lat[1] if lat else None, lon[1] if lon else None)


_NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")
INDIA_LAT, INDIA_LON = (5.0, 40.0), (60.0, 100.0)


def _range_kind(v):
    """Without a hemisphere letter or column header, a value is latitude or longitude by its range.
    Valid for India only (latitudes 5–40°, longitudes 60–100° never overlap)."""
    if INDIA_LAT[0] <= v <= INDIA_LAT[1]:
        return "lat"
    if INDIA_LON[0] <= v <= INDIA_LON[1]:
        return "lon"
    return None


def parse_coord_row(cells):
    """Cells of one coordinate-table row (text strings in x order, the pillar name removed).
    -> dict(lat, lon, raw) | dict(easting, northing, raw) | None. Accepts lat+lon in one cell, one cell each
    (DMS with or without hemisphere, decimal degrees), D M S split over six cells, or Easting / Northing."""
    joined = " | ".join(cells)
    lat, lon, _, _ = parse_latlon(joined)
    if lat is not None and lon is not None:
        return {"lat": lat, "lon": lon, "raw": joined}
    vals = {}
    for cell in cells:
        la, lo, _, _ = parse_latlon(cell)
        if la is not None:
            vals.setdefault("lat", la)
            continue
        if lo is not None:
            vals.setdefault("lon", lo)
            continue
        m = re.fullmatch(r"\s*" + _DMS + r"\s*", cell)
        if m:
            v = int(m.group(1)) + int(m.group(2)) / 60 + float(m.group(3)) / 3600
        else:
            m2 = re.fullmatch(r"\s*(\d{1,3}\.\d{4,})\s*°?\s*", cell)
            if not m2:
                continue
            v = float(m2.group(1))
        k = _range_kind(v)
        if k:
            vals.setdefault(k, v)
    if "lat" in vals and "lon" in vals:
        return {"lat": vals["lat"], "lon": vals["lon"], "raw": joined}
    nums = [float(x) for x in _NUM.findall(" ".join(cells))]
    if len(nums) == 6 and all(n >= 0 for n in nums):
        a = nums[0] + nums[1] / 60 + nums[2] / 3600
        b = nums[3] + nums[4] / 60 + nums[5] / 3600
        ka, kb = _range_kind(a), _range_kind(b)
        if {ka, kb} == {"lat", "lon"} and nums[1] < 60 and nums[4] < 60 and nums[2] < 60 and nums[5] < 60:
            return {"lat": a if ka == "lat" else b, "lon": b if kb == "lon" else a, "raw": joined}
    big = [n for n in nums if n >= 1e5]
    if len(big) == 2:
        e, n = sorted(big)
        if 1e5 <= e <= 9e5 and 5e5 <= n <= 1e7:
            return {"easting": e, "northing": n, "raw": joined}
    return None


# ----------------------------------------------------------------------------- fits
def fit_rigid(src, dst):
    """Kabsch/SVD rotation + shift, no scale, never a mirror."""
    S = np.array(src, float)
    D = np.array(dst, float)
    cs, cd = S.mean(0), D.mean(0)
    H = (S - cs).T @ (D - cd)
    U, _, Vt = np.linalg.svd(H)
    R = Vt.T @ U.T
    if np.linalg.det(R) < 0:
        Vt[1] *= -1
        R = Vt.T @ U.T
    t = cd - R @ cs
    res = [float(np.linalg.norm(R @ s + t - d)) for s, d in zip(S, D)]
    return R, t, res


def rms(res):
    return math.sqrt(sum(r * r for r in res) / len(res)) if res else float("nan")


def rot_deg(R):
    return math.degrees(math.atan2(R[1, 0], R[0, 0]))


def ring_area_ha(lonlat):
    a, _ = GEOD.polygon_area_perimeter([p[0] for p in lonlat], [p[1] for p in lonlat])
    return abs(a) / 10000.0


def poly_area_ha(poly_ll):
    tot = 0.0
    for p in polygons_of(poly_ll):
        tot += ring_area_ha(list(p.exterior.coords))
        for h in p.interiors:
            tot -= ring_area_ha(list(h.coords))
    return tot


def clean_polys(parts, u=1.0):
    """make_valid, drop holes < 0.5 m², simplify 0.01 m, remove necks < 1 cm (derived polygons only).
    u = drawing units per metre."""
    from shapely.validation import make_valid
    out = []
    a_min, h_min = 1.0 * u * u, 0.5 * u * u
    for q in parts:
        g = make_valid(q) if not q.is_valid else q
        for x in polygons_of(g):
            if x.area < a_min:
                continue
            x = Polygon(x.exterior, [h for h in x.interiors if Polygon(h).area > h_min and len(h.coords) >= 4])
            x = x.simplify(0.01 * u, preserve_topology=True).buffer(0).buffer(-0.005 * u, join_style=2).buffer(0.005 * u, join_style=2)
            for y in polygons_of(x):
                if y.area >= a_min and y.is_valid:
                    out.append(y)
    return out
