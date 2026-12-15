"""Section 8 two-way checks (guide 8.3 - 8.6).

* conservation  — every DXF entity of a plate is resolved exactly once and reaches the KMZ
                  (or is excluded / carried by a pillar placemark, with the reason written down)
* round trip    — every placemark read back from the KMZ, taken back to drawing coordinates and
                  compared with the true DXF geometry: Hausdorff <= 0.05 m, polygon area within 0.1 %
* projection    — an independent Krüger transverse-Mercator series against pyproj (<= 1 cm)
* area          — planar UTM area / areal scale factor against the geodesic area
* pillars       — printed coordinate -> drawing and drawn corner -> lon/lat, both directions
* determinism   — SHA-256 of every output; a second run must give identical bytes
"""
from __future__ import annotations

import collections
import dataclasses
import hashlib
import math
import os
import re

import numpy as np
import shapely
from pyproj import Proj
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from .kml import KmzGeoms, parse_coords
from .util import BoundedCache, entity_geoms, hatch_polygon, polygons_of, ring_area_ha


# ------------------------------------------------------------------ conservation
NOT_DRAWN = {"PILLARPT": "carried by the pillar placemark at its corner, or recorded as having none", "EXCLUDED": "excluded with a written reason",
             "UNSUPPORTED": "listed as unsupported (tool limitation)", "EXTRACTION_ERROR": "listed as a read error (tool problem)"}


def conservation(D, C, index, failed=frozenset(), pillars=None):
    """Guide 8.3: entities read = map (resolved / excluded / unsupported / unresolved) + sheet + excluded + outside,
    every handle exactly once; every map entity reaches its plate KMZ or is listed with a reason.
    pillars: plate -> names of the pillar placemarks written in its KMZ. A pillar letter recorded as carried by a
    pillar placemark that is not written there counts as a lost text, and a point on a lease corner as a lost entity."""
    model = [e.dxf.handle for e in D.entities]
    ledger_ok = len(model) == len(set(model)) == len(D.ledger) and set(model) == set(D.ledger)
    out = {"_ledger": {"entities": len(model), "ledger": len(D.ledger), "ok": ledger_ok,
                       "dispositions": dict(collections.Counter(v["disposition"] for v in D.ledger.values()))}}
    for pk, p in D.plates.items():
        if pk in failed or pk not in index:               # reported as a plate export failure instead
            continue
        in_kmz = collections.defaultdict(set)              # handle -> folder paths (source placemarks only)
        for h, folder in index[pk]:                        # features.placemark_index of the written tree
            in_kmz[h].add(folder)
        map_h = [h for h, v in D.ledger.items() if v["plate"] == pk and v["disposition"] == "map"]
        items = {it["h"]: it for it in C.items[pk]}
        labs = {l["h"]: l for l in C.labels[pk]}
        missing = [h for h in map_h if h not in items and h not in labs]
        extra = [h for h in list(items) + list(labs) if D.ledger.get(h, {}).get("disposition") != "map"]
        dup = [h for h, n in collections.Counter([it["h"] for it in C.items[pk]] + [l["h"] for l in C.labels[pk]]).items() if n > 1]
        unclassified = [h for h, it in items.items() if not it["feat"]]
        written = None if pillars is None or pk not in pillars else set(pillars[pk])
        pts = [h for h, it in items.items() if it["feat"] == "PILLARPT" and it.get("carried_by")]
        pts_not_written = [h for h in pts if written is not None and items[h]["carried_by"] not in written]
        lost = [h for h, it in items.items() if it["feat"] not in NOT_DRAWN and h not in in_kmz] + pts_not_written
        carried = [h for h, l in labs.items() if l["feat"] == "PILLARTXT" and l.get("carried_by")]
        not_written = [h for h in carried if written is not None and labs[h]["carried_by"] not in written]
        lost_txt = [h for h, l in labs.items() if l["feat"] not in ("PILLARTXT", "EXCLUDED") and h not in in_kmz] + not_written
        multi = {h: sorted(v) for h, v in in_kmz.items() if len(v) > 1 and h in items}
        out[pk] = {"entities": len(items), "items": len(items), "texts": len(labs), "missing": missing + extra, "duplicated": dup,
                   "unclassified": unclassified, "lost": lost, "lost_text": lost_txt, "multi_folder": multi,
                   "pillar_letters": {"carried": len(carried) - len(not_written),
                                      "no_placemark": [h for h, l in labs.items() if l["feat"] == "PILLARTXT" and l.get("no_placemark")],
                                      "claimed_not_written": not_written},
                   "pillar_points": {"carried": len(pts) - len(pts_not_written),
                                     "no_placemark": [h for h, it in items.items() if it["feat"] == "PILLARPT" and it.get("no_placemark")],
                                     "claimed_not_written": pts_not_written},
                   "not_drawn": dict(collections.Counter(it["feat"] for it in items.values() if it["feat"] in NOT_DRAWN)),
                   "ok": ledger_ok and not (missing or extra or dup or unclassified or lost or lost_txt)}
    return out


# ------------------------------------------------------------------ round trip
def _coords(g):
    if g.geom_type == "Polygon":
        return np.asarray(g.exterior.coords)[:, :2]
    return np.asarray(g.coords)[:, :2]


def _directed(a, b):
    """max over the vertices of a of the distance to the segments of b (STRtree, O(n log m))."""
    ca, cb = _coords(a), _coords(b)
    if len(cb) < 2:
        return float(np.max(np.hypot(ca[:, 0] - cb[0, 0], ca[:, 1] - cb[0, 1])))
    segs = shapely.linestrings(np.stack([cb[:-1], cb[1:]], axis=1))
    tree = STRtree(segs)
    _, d = tree.query_nearest(shapely.points(ca), return_distance=True, all_matches=False)
    return float(d.max()) if len(d) else 0.0


def hausdorff(a, b):
    """Symmetric Hausdorff distance, vertex-to-segment in both directions (never smaller than the true value
    by more than the vertex spacing of the other line, and exact for the polylines compared here)."""
    return max(_directed(a, b), _directed(b, a))


def hole_differences(written, source, tol):
    """The holes of a written polygon against the holes of its source polygon, paired one for one.

    The outer-ring Hausdorff distance alone cannot see a hole that is missing, added or moved, and the area check
    sees a missing or added hole only when it is large against the polygon (validation of 4-7 December 2026). Each
    hole is paired one for one within the tolerance when such a pairing exists. Nearest-centroid pairing is used
    only to describe the unmatched differences, never to decide whether valid geometry passes.
    -> (missing, added, moved, worst): source holes without a written partner, written holes without a source
    partner, pairs farther apart than tol, and the largest distance of a pair (0.0 when there are none)."""
    a = [LineString(r.coords) for r in written.interiors]
    b = [LineString(r.coords) for r in source.interiors]
    if not a and not b:
        return 0, 0, 0, 0.0
    if not a or not b:
        return len(b), len(a), 0, 0.0
    from .matching import pair_shapes
    pairs, added, missing = pair_shapes(a, b, tol, hausdorff)
    return missing, added, sum(d > tol for _, _, d in pairs), max((d for _, _, d in pairs), default=0.0)


def _fine_extractor(D, params):
    """A second, independent read of the true geometry: curves to 2 mm (and finer for small curved rings),
    no densifying; blocks/faces through the app's DXFExtractor with the same fine tolerance."""
    from .extract import Extractor
    fine = dataclasses.replace(params, curve_sagitta_m=0.002, curve_max_segment_m=1e9, roundtrip_area_pct=0.002)
    return Extractor(D.doc, D.path, fine, D.unit_to_m_inv, D.rules["structural"].get("omit_entity_types", ["RAY", "XLINE"]))


def parts_envelope(parts):
    """Envelope of several geometries = the envelope of their union, without the overlay: a union can raise a GEOS
    TopologyException on nearly coincident segments (seen on a real 1.75 GB drawing), the envelope cannot. Same
    result type as envelope(union): a Polygon, or a LineString / Point for a degenerate extent."""
    return shapely.envelope(shapely.GeometryCollection(list(parts)))


# Features the plate tree does not draw (features.SKIP_FOLDER without LEASE and UNRESOLVED, which are written in
# their own folders) and those conservation lists as not drawn: a source part of these is not expected in the KMZ.
NOT_WRITTEN = frozenset(NOT_DRAWN) | {"PILLARTXT", "GRID", "GEOCOORD", None}
# classify: a hatch boundary piece enclosing less than this is not written as a polygon, and the item records how many
# (it["degenerate_parts"], decision 26). Only such a disclosed piece may be absent from the KMZ.
MINOR_PART_M2 = 0.01
CANCEL_EVERY = 256


def point_represented(it):
    """An INSERT written as one point (a recognised symbol, or a block without converted parts): features.item_pms.
    Its parts are not expected as polygons."""
    return it.get("t") == "INSERT" and bool(it.get("symbol") or not it.get("children"))


def roundtrip(D, C, kmz_path, pk, params):
    """KMZ -> lon/lat -> UTM -> drawing coordinates, compared with the true DXF geometry.

    Each written placemark is compared with its source entity (Hausdorff, area, holes). Every polygon part of a source
    entity is also accounted for: the written polygons of a handle are paired one for one with the entity's source
    parts within the tolerance, wherever they sit in the KMZ, so a part that is missing, or a written polygon that
    repeats a part already written, fails the check (validation of 7 December 2026: a two-part hatch written with one
    part passed). A source entity with polygon parts but no polygon placemark at all fails as well. Parts not expected
    in the KMZ are named, not guessed: point representations of blocks, features the plate does not draw, and hatch
    pieces under 0.01 m² that the item discloses as not written."""
    u = D.unit_to_m_inv
    tol = params.roundtrip_hausdorff_m * u
    geoms = KmzGeoms(kmz_path)              # the saved KMZ, streamed (never the whole text or tree)
    items = {it["h"]: it for it in C.items[pk]}
    fine = _fine_extractor(D, params)
    check = getattr(D, "check_cancel", None) or (lambda: None)
    # reference geometry per source entity, rebuilt on a miss (deterministic): bounded instead of the whole plate
    cache = BoundedCache(512)
    keys = BoundedCache(1024)

    def reference(it):
        # tiled extraction keeps no source entity: its fine geometry was read in the tile and stored
        gi = fine.geometry(it["e"]) if it.get("e") is not None else it["fine"]
        g = gi["geoms"]
        lines = [LineString(x) for k, x in g if k in ("line", "ring") and len(x) >= 2]
        polys = [Polygon(x) for k, x in g if k == "ring" and len(x) >= 4]
        hatch = []
        for k, x in g:
            if k == "hatch":
                hp = hatch_polygon(x["rings"])
                if hp is not None:
                    hatch += polygons_of(hp)
        polys += hatch
        polys += [Polygon(c["pts"], c.get("holes") or []) for c in gi["children"] if c["kind"] == "poly" and len(c["pts"]) >= 4]
        pts = [Point(x[0]) for k, x in g if k == "point"]
        # the entity's polygon parts, each once, as features.item_pms writes them: a block's ring and polygon parts
        # (its "ring" geoms repeat those parts without holes), otherwise the closed rings and the hatch regions
        if gi["children"]:
            parts = [Polygon(c["pts"], c.get("holes") or []) for c in gi["children"]
                     if c["kind"] in ("poly", "ring") and len(c["pts"]) >= 4]
        else:
            parts = [Polygon(x) for k, x in g if k == "ring" and len(x) >= 4] + hatch
        return lines, polys, pts, parts
    worst, n, fails = 0.0, 0, []
    hole_worst, holes_checked = 0.0, 0
    area_worst = 0.0
    bounded = 0.0          # worst relative area change that is within the perimeter × displacement bound
    # component accounting: handle -> [number of source parts, parts are real polygons (not lines taken as rings),
    # candidate lists of the written polygons]. Small integers only, never geometry.
    accounted = {}
    visited = set()
    area_e = (params.curve_sagitta_m + 2 * 111320.0 * 10 ** -params.output_decimals) * u

    def part_bounds(h, pool):
        return keys.get(("b", h), lambda: shapely.bounds(np.array(pool, dtype=object)).reshape(-1, 4))

    def candidates(h, kp, pool):
        """Indices of compatible source parts, including their holes and area. A Hausdorff
        distance within tol implies every bounding-box side within tol, so the boxes select the parts to measure."""
        b = part_bounds(h, pool)
        k = np.asarray(kp.bounds)
        near = np.nonzero(np.all(np.abs(b - k) <= tol, axis=1))[0]
        result = []
        for i, j in enumerate(near):
            if i % CANCEL_EVERY == 0:
                check()
            q = pool[j]
            if hausdorff(kp, q) > tol:
                continue
            if kp.interiors or q.interiors:
                missing, added, moved, _ = hole_differences(kp, q, tol)
                if missing or added or moved:
                    continue
            if (q.area > 0 and abs(kp.area - q.area) / q.area * 100 > params.roundtrip_area_pct
                    and abs(kp.area - q.area) > q.length * area_e):
                continue
            result.append(int(j))
        return tuple(result)
    for name, tag, rings, _, desc, st in geoms:
        if st.startswith(("#label", "#tree", "#pillar", "#dpoly", "#hline")):
            continue
        m = re.search(r"DXF handle (\w+)", desc)
        if not m or m.group(1) not in items:
            continue
        it = items[m.group(1)]
        ref_lines, ref_polys, ref_pts, ref_parts = cache.get(it["h"], lambda: reference(it))
        back = [[D.from_utm(pk, D.to_utm.transform(lon, lat)) for lon, lat in parse_coords(r)] for r in rings]
        n += 1
        if n % CANCEL_EVERY == 0:
            check()
        if it["h"] not in visited:
            visited.add(it["h"])
            if ref_parts and not point_represented(it):
                accounted[it["h"]] = [len(ref_parts), True, []]
        if tag == "Point" and it["t"] == "INSERT" and it.get("symbol"):
            # a recognised symbol is one point: it must sit inside the block's true extent
            parts = ref_lines + ref_polys + ref_pts
            if parts:
                b = parts_envelope(parts).buffer(tol)
                d = b.exterior.distance(Point(back[0][0])) if not b.contains(Point(back[0][0])) else 0.0
            else:
                d = 0.0
        elif tag == "Point":
            d = min((q.distance(Point(back[0][0])) for q in ref_pts or [Point(1e12, 1e12)]), default=1e12)
            if ref_lines and d > tol:
                d = min(l.distance(Point(back[0][0])) for l in ref_lines)
        elif tag == "LineString":
            kl = LineString(back[0])
            # cheap pre-selection (end points + length), Hausdorff only for the closest candidates. The per-candidate
            # parts of the key are computed once per source entity (an entity can give thousands of pieces); the
            # same shapely / float operations in the same order, so the ranking is unchanged.
            if ref_lines:
                lk = keys.get(("l", it["h"]), lambda: (np.array([Point(l.coords[0]) for l in ref_lines], dtype=object),
                                                       np.array([Point(l.coords[-1]) for l in ref_lines], dtype=object),
                                                       [l.length for l in ref_lines]))
                ds = shapely.distance(lk[0], Point(kl.coords[0]))
                de = shapely.distance(lk[1], Point(kl.coords[-1]))
                kll = kl.length
                kv = [ds[i] + abs(lk[2][i] - kll) + de[i] for i in range(len(ref_lines))]
                ranked = [ref_lines[i] for i in sorted(range(len(ref_lines)), key=kv.__getitem__)]
            else:
                ranked = []
            d = min((hausdorff(kl, l) for l in ranked[:2]), default=1e12)
        else:
            kp = Polygon(back[0], back[1:])
            def poly_keys():
                cand0 = ref_polys or [Polygon(l.coords) for l in ref_lines if len(l.coords) >= 4]
                return cand0, np.array([q.centroid for q in cand0], dtype=object), [q.area for q in cand0]
            ck = keys.get(("p", it["h"]), poly_keys)
            cand = ck[0]
            compatible = ()
            pool = ref_parts or cand
            if cand and not point_represented(it):
                # a polygon written from lines (an open lease ring closed within its gap) still pairs one for one
                acc = accounted.setdefault(it["h"], [len(pool), bool(ref_parts), []])
                compatible = candidates(it["h"], kp, pool)
                acc[2].append(compatible)
            if not cand:
                d = 1e12
            else:
                kc = kp.centroid
                dc = shapely.distance(ck[1], kc)
                ka = kp.area
                kv = [dc[i] + abs(ck[2][i] - ka) ** 0.5 for i in range(len(cand))]
                ranked = [cand[i] for i in sorted(range(len(cand)), key=kv.__getitem__)]
                # An outer-ring tie must not select the wrong holes. Complete
                # compatible candidates are also the edges used by part accounting.
                best = pool[compatible[0]] if compatible else min(ranked[:2], key=lambda q: hausdorff(kp, q))
                d = hausdorff(kp, best)
                if kp.interiors or best.interiors:         # holes: one for one, missing / added / moved
                    missing, added, moved, hw = hole_differences(kp, best, tol)
                    hole_worst = max(hole_worst, hw * D.unit_to_m)
                    holes_checked += 1
                    if missing:
                        fails.append((it["h"], name, f"{missing} hole(s) of the source not written"))
                    if added:
                        fails.append((it["h"], name, f"{added} hole(s) written that the source does not have"))
                    if moved:
                        fails.append((it["h"], name, f"{moved} hole(s) moved or changed (up to {hw * D.unit_to_m:.3f} m)"))
                if best.area > 0:
                    ad = abs(kp.area - best.area) / best.area * 100
                    # documented bound: a boundary displaced by at most e (curve flattening sagitta + two output
                    # coordinate steps) changes the area by at most perimeter × e — the relative limit alone would
                    # fail every small curved symbol or millimetre-sized ring on coordinate rounding.
                    e = area_e
                    ok_abs = abs(kp.area - best.area) <= best.length * e
                    if ad > params.roundtrip_area_pct and not ok_abs:
                        area_worst = max(area_worst, ad)
                        fails.append((it["h"], name, f"area differs {ad:.3f} % (more than perimeter × {e / u * 1000:.1f} mm)"))
                    elif ad <= params.roundtrip_area_pct:
                        area_worst = max(area_worst, ad)
                    else:
                        bounded = max(bounded, ad)
        dm = d * D.unit_to_m
        worst = max(worst, dm if dm < 1e9 else 0)
        if d > tol:
            fails.append((it["h"], name, f"Hausdorff {dm:.3f} m" if dm < 1e9 else "no source geometry to compare"))
    parts = component_accounting(D, items, accounted, visited, lambda it: cache.get(it["h"], lambda: reference(it))[3], check)
    fails += parts.pop("fails")
    return {"placemarks": n, "worst_m": worst, "worst_area_pct": area_worst, "bounded_area_pct": bounded, "fails": fails, "ok": not fails,
            "polygons_with_holes": holes_checked, "worst_hole_m": hole_worst, **parts}


def _m2(a):
    """An area for a message: three decimals, or three significant figures for pieces under 1 cm²."""
    return f"{a:.3f} m²" if a >= 0.0001 else f"{a:.3g} m²"


def _disclosed_minor(it, area_m2):
    return area_m2 < MINOR_PART_M2 and bool(it.get("degenerate_parts"))


def component_accounting(D, items, accounted, visited, parts_of, check):
    """Every source polygon part of a plate's entities against the written polygons, one for one (see roundtrip).

    accounted: handle -> [source parts, real polygon parts, candidate index lists of the written polygons].
    A written polygon without any candidate already fails on its Hausdorff distance; it is taken to stand for one of
    the unpaired source parts, so a moved part is reported once. -> {fails, components_*}"""
    from .matching import max_pairing
    a2 = D.unit_to_m ** 2
    fails = []
    checked = missing_total = repeated_total = excluded_total = 0
    for h, (n_src, real, written) in accounted.items():
        checked += 1
        pairs = max_pairing(written, check=check)
        used = set(pairs.values())
        unpaired = [j for j in range(n_src) if j not in used]
        stray = sum(1 for i, c in enumerate(written) if not c)                 # reported by their Hausdorff distance
        repeated = sum(1 for i, c in enumerate(written) if c and i not in pairs)
        if repeated:
            repeated_total += repeated
            fails.append((h, "", f"{repeated} written polygon(s) repeat a source part already written once"))
        if not real or not unpaired:
            continue
        it = items[h]
        pool = parts_of(it)
        areas = [pool[j].area * a2 for j in unpaired]
        excused = [a for a in areas if _disclosed_minor(it, a)]
        excluded_total += len(excused)
        left = sorted((a for a in areas if not _disclosed_minor(it, a)), reverse=True)
        lost = len(left) - stray
        if lost > 0:
            missing_total += lost
            fails.append((h, "", f"{lost} of {n_src} source polygon part(s) not written (largest {_m2(left[0])})"))
    unchecked = 0
    for i, (h, it) in enumerate(items.items()):
        if i % CANCEL_EVERY == 0:
            check()
        if h in visited or it.get("feat") in NOT_WRITTEN or point_represented(it) or (it.get("sub") and it["sub"][0] == "tree"):
            continue
        if it.get("e") is None and "fine" not in it:          # no independent reading of this entity to compare with
            unchecked += 1
            continue
        pool = parts_of(it)
        if not pool:
            continue
        areas = sorted((q.area * a2 for q in pool), reverse=True)
        left = [a for a in areas if not _disclosed_minor(it, a)]
        excluded_total += len(areas) - len(left)
        checked += 1
        if left:
            missing_total += len(left)
            fails.append((h, "", f"{len(left)} source polygon part(s), none written as a polygon (largest {_m2(left[0])})"))
    return {"fails": fails, "components_checked": checked, "components_missing": missing_total,
            "components_repeated": repeated_total, "components_excluded": excluded_total, "components_unchecked": unchecked}


# ------------------------------------------------------------------ projection (independent Krüger series)
def kruger_utm(lon, lat, zone, south=False):
    """Krüger n-series (6th order, Karney 2011) for UTM on WGS 84 — written independently of pyproj."""
    a, f = 6378137.0, 1 / 298.257223563
    n = f / (2 - f)
    A = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64 + n ** 6 / 256)
    al = [0,
          n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16 + 41 * n ** 4 / 180 - 127 * n ** 5 / 288 + 7891 * n ** 6 / 37800,
          13 * n ** 2 / 48 - 3 * n ** 3 / 5 + 557 * n ** 4 / 1440 + 281 * n ** 5 / 630 - 1983433 * n ** 6 / 1935360,
          61 * n ** 3 / 240 - 103 * n ** 4 / 140 + 15061 * n ** 5 / 26880 + 167603 * n ** 6 / 181440,
          49561 * n ** 4 / 161280 - 179 * n ** 5 / 168 + 6601661 * n ** 6 / 7257600,
          34729 * n ** 5 / 80640 - 3418889 * n ** 6 / 1995840,
          212378941 * n ** 6 / 319334400]
    k0 = 0.9996
    e = math.sqrt(f * (2 - f))
    phi = math.radians(lat)
    lam = math.radians(lon) - math.radians(zone * 6 - 183)
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi_p = math.atan2(t, math.cos(lam))
    eta_p = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xi = xi_p + sum(al[j] * math.sin(2 * j * xi_p) * math.cosh(2 * j * eta_p) for j in range(1, 7))
    eta = eta_p + sum(al[j] * math.cos(2 * j * xi_p) * math.sinh(2 * j * eta_p) for j in range(1, 7))
    return 500000 + k0 * A * eta, k0 * A * xi + (10000000 if south else 0)


def projection_check(D):
    if not D.zone:
        return {"ok": True, "worst_m": 0.0, "n": 0, "note": "no UTM zone (mapping source_crs used)"}
    ref = D.ref_plate()
    south = D.utm_epsg >= 32700
    pts = [(s["lon"], s["lat"]) for s in D.supplied.values()] + D.to_lonlat(D.reference, ref["lease_ring"])
    worst = 0.0
    for lon, lat in pts:
        e1, n1 = D.to_utm.transform(lon, lat)
        e2, n2 = kruger_utm(lon, lat, D.zone, south)
        worst = max(worst, math.hypot(e1 - e2, n1 - n2))
    return {"ok": worst <= 0.01, "worst_m": worst, "n": len(pts)}


def area_check(D):
    ref = D.ref_plate()
    utm = D.to_utm_pts(D.reference, ref["lease_ring"])
    planar = Polygon(utm).area
    ll = D.to_lonlat(D.reference, ref["lease_ring"])
    geo = ring_area_ha(ll + [ll[0]]) * 10000
    c = Polygon(ll).centroid
    k2 = 1.0
    if D.zone:
        try:
            k2 = Proj(f"EPSG:{D.utm_epsg}").get_factors(c.x, c.y).areal_scale
        except Exception:
            k2 = 1.0
    corr = planar / k2
    diff = (corr - geo) / geo * 100 if geo else 0.0
    res = {"planar_m2": planar, "areal_scale": k2, "planar_corrected_m2": corr, "geodesic_m2": geo, "diff_pct": diff,
           "ok": abs(diff) < 0.2}
    if D.title_area_ha:
        res["title_ha"] = D.title_area_ha
        res["title_diff_pct"] = (geo / 10000 - D.title_area_ha) / D.title_area_ha * 100
        res["title_ok"] = abs(res["title_diff_pct"]) <= 0.5
    return res


def pillar_check(D):
    """Both directions for every printed pillar."""
    ref = D.ref_plate()
    vl = ref["vertex_letters"]
    inv = {v: k for k, v in D.corr.items()}
    rows = []
    for name, s in D.supplied.items():
        if "utm" not in s:
            continue
        corner_letter = inv.get(name, name)
        if corner_letter not in vl:
            continue
        v = ref["lease_ring"][vl.index(corner_letter)]
        back = D.from_utm(D.reference, s["utm"])                    # printed -> drawing
        d_draw = math.dist(back, v) * D.unit_to_m
        lon, lat = D.to_lonlat(D.reference, [v])[0]                  # drawing -> lon/lat
        e1, n1 = D.to_utm.transform(lon, lat)
        d_ll = math.hypot(e1 - s["utm"][0], n1 - s["utm"][1])
        same = ref["lease_ring"][vl.index(name)] if name in vl else None
        rows.append({"pillar": name, "corner_letter": corner_letter, "printed_to_drawing_m": d_draw, "drawing_to_printed_m": d_ll,
                     "same_letter_corner_m": math.dist(D.from_utm(D.reference, s["utm"]), same) * D.unit_to_m if same else None})
    return rows


# ------------------------------------------------------------------ determinism
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def output_hashes(out_dir):
    res = {}
    for root, _, files in os.walk(out_dir):
        for f in sorted(files):
            if f.endswith((".kmz", ".zip", ".csv")):
                p = os.path.join(root, f)
                res[os.path.relpath(p, out_dir).replace(os.sep, "/")] = sha256_file(p)
    return dict(sorted(res.items()))


def written_output(D, kmz_path, pk):
    """Parse the written KMZ independently of the writer and check what a reader will get:
    finite coordinates, longitude first (inside the drawing's own control region), closed rings with >= 4
    positions, holes inside their outer ring, every styleUrl resolving, and the LEASE BOUNDARY compared
    vertex by vertex (stable identity: DXF handle) with the source lease transformed once — no snapping,
    repair or simplification allowed. A numerical round trip is not geographic accuracy (see report)."""
    import math as _m
    from .kml import iter_kmz, parse_coords
    ids = set()

    def note_id(el):
        i = el.get("id")
        if i:
            ids.add(i)
    p = D.plates[pk]
    c = p["lease_poly"].centroid
    lon0, lat0 = D.to_lonlat(pk, [(c.x, c.y)])[0]
    out = {"placemarks": 0, "nonfinite": 0, "out_of_region": 0, "open_rings": 0, "short_rings": 0, "holes_outside": 0,
           "bad_style_refs": 0, "lease": None}
    refs = collections.Counter()            # styleUrl -> geometries using it; resolved against every id after the pass
    lease_rings = None
    for name, tag, rings, _, desc, st in iter_kmz(kmz_path, note_id):
        out["placemarks"] += 1
        if st:
            refs[st.lstrip("#")] += 1
        if lease_rings is None and tag == "Polygon" and name == "LEASE BOUNDARY":
            lease_rings = rings
        for r in rings:
            pts = [tuple(float(v) for v in t.split(",")[:2]) for t in r.split()]
            if any(not (_m.isfinite(x) and _m.isfinite(y)) for x, y in pts):
                out["nonfinite"] += 1
                continue
            if any(abs(x - lon0) > 0.5 or abs(y - lat0) > 0.5 for x, y in pts):
                out["out_of_region"] += 1
            if tag == "Polygon":
                if pts[0] != pts[-1]:
                    out["open_rings"] += 1
                if len(pts) < 4:
                    out["short_rings"] += 1
        if tag == "Polygon" and len(rings) > 1:
            outer = Polygon(parse_coords(rings[0]))
            for h in rings[1:]:
                if not outer.buffer(1e-9).contains(Polygon(parse_coords(h))):
                    out["holes_outside"] += 1
    out["bad_style_refs"] = sum(n for s, n in refs.items() if s not in ids)
    if lease_rings is not None:
        kp = parse_coords(lease_rings[0])[:-1]
        src = D.to_lonlat(pk, p["lease_ring"])
        same_n = len(kp) == len(src)
        to = D.to_utm
        ku = [to.transform(x, y) for x, y in kp]
        su = [to.transform(x, y) for x, y in src]
        dmax = max(min(_m.dist(a, b) for b in ku) for a in su) if ku else float("inf")
        ak, as_ = Polygon(ku).area, Polygon(su).area
        lk, ls = Polygon(ku).length, Polygon(su).length
        out["lease"] = {"vertices_source": len(src), "vertices_kmz": len(kp), "same_vertex_count": same_n, "max_vertex_m": dmax,
                        "area_diff_pct": (ak - as_) / as_ * 100 if as_ else float("nan"),
                        "perimeter_diff_pct": (lk - ls) / ls * 100 if ls else float("nan")}
    lz = out["lease"] or {}
    out["ok"] = (not any(out[k] for k in ("nonfinite", "out_of_region", "open_rings", "short_rings", "holes_outside", "bad_style_refs"))
                 and bool(lz) and lz["same_vertex_count"] and lz["max_vertex_m"] <= 0.001 and abs(lz["area_diff_pct"]) <= 0.001)
    return out


def profile_checks(D, R, profile_path=None):
    """Checks of the written files against a versioned destination profile (draft). Never 'suitable for submission'."""
    import json as _json
    from pathlib import Path as _P
    pp = _P(profile_path) if profile_path else _P(__file__).resolve().parent / "profiles" / "ibm_kmz_draft_v0.json"
    prof = _json.loads(pp.read_text(encoding="utf-8"))
    rules = prof["rules"]
    rows = []
    wo = R.get("written", {})
    rows.append(("archive: KMZ with doc.kml", all(k["checks"].get("19 KMZ valid") for k in R["kmz"].values())))
    rows.append((f'coordinates ≥ {rules["min_decimals"]} decimals', all(check_ok(k["checks"].get("19 ≥7 decimals", True)) for k in R["kmz"].values())))
    rows.append(("one KMZ per converted plate", len(R["kmz"]) == len(D.plates)))
    rows.append(("every requested plate exported", not D.skipped and not R.get("plate_failures")))
    rows.append(("LEASE BOUNDARY polygon in every KMZ", all(w.get("lease") for w in wo.values())))
    rows.append(("polygon rings closed (≥ 4 positions)", all(not w["open_rings"] and not w["short_rings"] for w in wo.values())))
    rows.append(("style references resolve", all(not w["bad_style_refs"] for w in wo.values())))
    rows.append(("WGS 84 lon,lat order (inside the drawing's region)", all(not w["out_of_region"] and not w["nonfinite"] for w in wo.values())))
    return {"profile": f'{prof["id"]} v{prof["version"]}', "status": prof["status"], "rows": rows, "unknown": prof.get("unknown", []),
            "all_ok": all(ok for _, ok in rows)}


def check_ok(v):
    return v[0] if isinstance(v, tuple) else bool(v)
