"""Guide 8.5: compare an output KMZ with an IBM-approved KMZ (golden set).

Each approved placemark is matched to an output placemark in a folder of the same name by Hausdorff
distance; scores per folder: found, missing, extra, geometry error.

A placemark is compared part by part: every part of a MultiGeometry pairs one for one with a part of the same
kind, and each polygon is compared with its own outer ring and holes. A placemark is found only if every part
pairs within the tolerance (validation report of 3 December 2026, F4: comparing outer rings only scored a
missing hole as a 100 % match; independent review of the same day: pooling every boundary of a placemark
scored parts that swapped roles, such as a hole and a separate line, as a 100 % match although the filled area
changed by half). Each error says which difference it is: parts (a different number of parts of some kind),
missing hole, added hole, outline (a polygon's outer ring farther than the tolerance), changed hole, line
or point; when several parts differ, the error is named after the first of these and its text lists them all."""
from __future__ import annotations

import collections
import re
import zipfile
import xml.etree.ElementTree as ET

from pyproj import Transformer
import shapely
from shapely import STRtree
from shapely.geometry import GeometryCollection, LineString, Point

NS = "{http://www.opengis.net/kml/2.2}"
SHAPES = ("Point", "LineString", "LinearRing", "Polygon", "MultiGeometry")


def _norm(s):
    return re.sub(r"[^A-Z0-9]+", " ", (s or "").upper()).strip()


def _coordinates(node):
    text = node.findtext(NS + "coordinates") or ""
    return [tuple(float(v) for v in t.split(",")[:2]) for t in text.split()]


def _parts(node):
    """A KML geometry as parts: (kind, [rings]); a polygon's rings are its outer ring then its holes."""
    tag = node.tag[len(NS):]
    if tag == "Point":
        return [("Point", [_coordinates(node)])]
    if tag in ("LineString", "LinearRing"):
        return [("LineString", [_coordinates(node)])]
    if tag == "Polygon":
        outer = [_coordinates(ring) for b in node.findall(NS + "outerBoundaryIs") for ring in b.findall(NS + "LinearRing")]
        holes = [_coordinates(ring) for b in node.findall(NS + "innerBoundaryIs") for ring in b.findall(NS + "LinearRing")]
        return [("Polygon", outer[:1] + holes)] if outer else []
    if tag == "MultiGeometry":
        return [part for child in node if child.tag[len(NS):] in SHAPES for part in _parts(child)]
    return []


def _read(path):
    if str(path).lower().endswith(".kmz"):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".kml"))
            txt = z.read(name).decode("utf-8")
    else:
        with open(path, encoding="utf-8") as fh:
            txt = fh.read()
    txt = re.sub(r'xmlns="[^"]+"', 'xmlns="http://www.opengis.net/kml/2.2"', txt, count=1)
    root = ET.fromstring(txt)
    out = []

    def rec(el, path):
        for ch in el:
            if ch.tag in (NS + "Folder", NS + "Document"):
                rec(ch, path + (ch.findtext(NS + "name") or "",))
            elif ch.tag == NS + "Placemark":
                parts = [part for g in ch if g.tag[len(NS):] in SHAPES for part in _parts(g)]
                parts = [(kind, rings) for kind, rings in parts if rings and rings[0]]
                if not parts:
                    continue
                kinds = sorted({kind for kind, _ in parts})
                out.append({"folder": path[-1] if path else "", "path": " / ".join(path[1:]),
                            "name": ch.findtext(NS + "name") or "", "parts": parts,
                            # Comparable with placemarks of the same geometry kind(s), however many parts.
                            "tag": "+".join(kinds),
                            "pts": [p for _, rings in parts for r in rings for p in r]})
    rec(root, ())
    return out


def _pairs_within(xs, ys, tol, close):
    """Largest one-for-one pairing of xs with ys using only pairs that are `close`: {index in xs: index in ys}.

    Augmenting paths, so near-duplicate parts cannot block a pairing that exists. Candidate pairs are those whose
    bounding boxes, widened by the tolerance, meet (a Hausdorff distance within the tolerance implies that); boxes
    also work for degenerate rings, which a distance predicate can skip."""
    if not xs or not ys:
        return {}
    tree = STRtree([y["geom"] for y in ys])
    adj = collections.defaultdict(list)
    b = shapely.bounds([x["geom"] for x in xs])
    left, right = tree.query(shapely.box(b[:, 0] - tol, b[:, 1] - tol, b[:, 2] + tol, b[:, 3] + tol))
    for i, j in zip(left.tolist(), right.tolist()):
        if close(xs[i], ys[j]):
            adj[i].append(j)
    match_l, match_r = {}, {}
    for start in range(len(xs)):
        prev, seen, queue, end = {}, set(), [start], None
        for u in queue:
            for j in adj[u]:
                if j in seen:
                    continue
                seen.add(j)
                prev[j] = u
                if j not in match_r:
                    end = j
                    break
                queue.append(match_r[j])
            if end is not None:
                break
        j = end
        while j is not None:
            u = prev[j]
            nxt = match_l.get(u)
            match_l[u], match_r[j] = j, u
            j = None if u == start else nxt
    return match_l


def _nearest_pairs(xs, ys, dist):
    """Greedy nearest pairing of what could not be paired within tolerance, to say what differs."""
    order = sorted((dist(x, y), i, j) for i, x in enumerate(xs) for j, y in enumerate(ys))
    used_i, used_j, out = set(), set(), []
    for d, i, j in order:
        if i not in used_i and j not in used_j:
            used_i.add(i)
            used_j.add(j)
            out.append((d, xs[i], ys[j]))
    return out


# When several parts differ, the placemark's error is named after the first of these.
_PRIORITY = ("missing hole", "added hole", "outline", "changed hole", "line", "point")
_NAME = {"Polygon": "outline", "LineString": "line", "Point": "point"}


def _part_difference(ca, cb, tol):
    """(kind, reason, distance in metres) of the first difference between two placemarks' parts, or None.

    Parts are compared one for one and each polygon with its own holes, so parts that swap roles (a ring that is a
    polygon's hole in one and a separate line in the other) are a difference even when every boundary is drawn
    (independent review of 3 December 2026). If every part pairs with one of the same kind whose outer ring, holes
    or line lie within the tolerance, the filled areas also differ by at most the tolerance along the boundary."""
    na = collections.Counter(c["kind"] for c in ca)
    nb = collections.Counter(c["kind"] for c in cb)
    if na != nb:
        text = lambda n: ", ".join(f"{k} {n[k]}" for k in sorted(n))  # noqa: E731
        return "parts", f"parts: approved {text(na)}; output {text(nb)}", None

    def ring_close(h, k):
        return h["geom"].hausdorff_distance(k["geom"]) <= tol

    def close(p, q):
        if p["geom"].hausdorff_distance(q["geom"]) > tol:
            return False
        if p["kind"] != "Polygon":
            return True
        return len(p["holes"]) == len(q["holes"]) and len(_pairs_within(p["holes"], q["holes"], tol, ring_close)) == len(p["holes"])

    found = []
    for kind in sorted(na):
        xs, ys = [c for c in ca if c["kind"] == kind], [c for c in cb if c["kind"] == kind]
        paired = _pairs_within(xs, ys, tol, close)
        if len(paired) == len(xs):
            continue
        rest_x = [x for i, x in enumerate(xs) if i not in paired]
        rest_y = [y for j, y in enumerate(ys) if j not in set(paired.values())]
        for d, p, q in _nearest_pairs(rest_x, rest_y, lambda p, q: p["geom"].hausdorff_distance(q["geom"])):
            if kind != "Polygon" or d > tol:
                found.append((_NAME[kind], _NAME[kind], d))
            elif len(p["holes"]) != len(q["holes"]):
                what = "missing hole" if len(p["holes"]) > len(q["holes"]) else "added hole"
                found.append((what, f"{what}: approved {len(p['holes'])}, output {len(q['holes'])}", d))
            else:
                worst = max((dh for dh, _, _ in _nearest_pairs(p["holes"], q["holes"],
                                                                lambda h, k: h["geom"].hausdorff_distance(k["geom"]))),
                            default=d)
                found.append(("changed hole", "changed hole", worst))
    if not found:
        return None
    found.sort(key=lambda f: _PRIORITY.index(f[0]))
    reasons = list(dict.fromkeys(f[1] for f in found))
    return found[0][0], "; ".join(reasons), max(f[2] for f in found)


def compare(output_kmz, approved_kmz, tol_m=0.5):
    a, b = _read(approved_kmz), _read(output_kmz)
    allp = [p for x in a + b for p in x["pts"]]
    if not allp:
        raise ValueError("No coordinates in the KMZ files.")
    lon0 = sum(p[0] for p in allp) / len(allp)
    lat0 = sum(p[1] for p in allp) / len(allp)
    zone = int((lon0 + 180) // 6) + 1
    tf = Transformer.from_crs(4326, (32600 if lat0 >= 0 else 32700) + zone, always_xy=True)

    def line(ring):
        """A ring or line as a line; one repeated point as a point (a zero-length line is not a valid geometry)."""
        return LineString(ring) if len(set(ring)) > 1 else Point(ring[0])

    def shapes(x):
        """(whole boundary in metres, the parts): each part is {kind, geom} and a polygon's part also has its holes;
        geom is a point, a line or a polygon's outer ring."""
        whole, parts = [], []
        for kind, rings in x["parts"]:
            rings = [[tf.transform(*p) for p in r] for r in rings if r]
            if kind == "Point":
                parts.append({"kind": "Point", "geom": Point(rings[0][0])})
            elif kind == "LineString" or len(rings[0]) < 3:     # a degenerate outer ring: compare its points as a line
                parts.append({"kind": "LineString", "geom": line(rings[0])})
            else:
                parts.append({"kind": "Polygon", "geom": line(rings[0] + rings[0][:1]),
                              "holes": [{"geom": line(r)} for r in rings[1:]]})
            whole += [parts[-1]["geom"]] + [h["geom"] for h in parts[-1].get("holes", [])]
        return (whole[0] if len(whole) == 1 else GeometryCollection(whole)), parts
    for x in a + b:
        x["g"], x["components"] = shapes(x)
    out_by = collections.defaultdict(list)
    for x in b:
        out_by[_norm(x["folder"])].append(x)
    used = set()
    score = collections.defaultdict(collections.Counter)
    kinds = collections.Counter()
    errors = []
    for x in a:
        f = _norm(x["folder"])
        cands = [y for y in out_by.get(f, []) if id(y) not in used and y["tag"] == x["tag"]]
        if not cands:
            score[x["folder"]]["missing"] += 1
            continue
        # The nearest output placemark, unless one about as near (within the tolerance) matches part for part:
        # placemarks whose parts swapped roles can have the same boundary as the right one.
        ranked = sorted(((x["g"].hausdorff_distance(y["g"]), k, y) for k, y in enumerate(cands)), key=lambda t: t[:2])
        d, _, best = ranked[0]
        diff = _part_difference(x["components"], best["components"], tol_m)
        for dy, _, y in ranked[1:]:
            if diff is None or dy > d + tol_m:
                break
            other = _part_difference(x["components"], y["components"], tol_m)
            if other is None:
                d, best, diff = dy, y, None
        used.add(id(best))
        if diff is None:
            score[x["folder"]]["found"] += 1
        else:
            kind, reason, dist = diff
            score[x["folder"]]["geometry error"] += 1
            kinds[kind] += 1
            errors.append((x["folder"], x["name"], round(max(d, dist or 0.0), 2), reason))
    for y in b:
        if id(y) not in used:
            score[y["folder"]]["extra"] += 1
    tot = collections.Counter()
    for c in score.values():
        tot.update(c)
    n = sum(1 for _ in a)
    return {"approved": n, "output": len(b), "found": tot["found"], "missing": tot["missing"], "extra": tot["extra"],
            "geometry_error": tot["geometry error"], "score_pct": round(100 * tot["found"] / n, 1) if n else 0.0,
            "geometry_error_kinds": dict(kinds),
            "per_folder": {k: dict(v) for k, v in sorted(score.items())}, "errors": errors[:200], "tolerance_m": tol_m}


def format_report(res):
    L = [f'Golden compare: {res["found"]}/{res["approved"]} approved placemarks found (score {res["score_pct"]} %), '
         f'{res["missing"]} missing, {res["extra"]} extra, {res["geometry_error"]} geometry errors (> {res["tolerance_m"]} m, '
         f'or a different number of holes or parts).', ""]
    if res.get("geometry_error_kinds"):
        L[-1:-1] = ["Geometry errors by kind: " + ", ".join(f"{k} {v}" for k, v in sorted(res["geometry_error_kinds"].items()))]
    L.append("| Folder | found | missing | extra | geometry error |")
    L.append("|---|---|---|---|---|")
    for k, v in res["per_folder"].items():
        L.append(f'| {k} | {v.get("found", 0)} | {v.get("missing", 0)} | {v.get("extra", 0)} | {v.get("geometry error", 0)} |')
    return "\n".join(L)
