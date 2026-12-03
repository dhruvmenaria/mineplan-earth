"""Guide 8.5: compare an output KMZ with an IBM-approved KMZ (golden set).

Each approved placemark is matched to an output placemark in a folder of the same name by Hausdorff
distance; scores per folder: found, missing, extra, geometry error.

A placemark is compared as one whole geometry: the outer ring and every hole of each polygon, and every part
of a MultiGeometry. Distances are measured between boundaries, so a missing, added or moved hole is a
difference (validation report of 3 December 2026, F4: comparing outer rings only scored a missing hole as a
100 % match). A different number of holes or parts is a geometry error at any distance, and each error says
which: missing hole, added hole, changed hole, outline, or parts."""
from __future__ import annotations

import collections
import re
import zipfile
import xml.etree.ElementTree as ET

from pyproj import Transformer
from shapely.geometry import GeometryCollection, LineString, Point, Polygon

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


def _holes(x):
    return sum(len(rings) - 1 for kind, rings in x["parts"] if kind == "Polygon")


def compare(output_kmz, approved_kmz, tol_m=0.5):
    a, b = _read(approved_kmz), _read(output_kmz)
    allp = [p for x in a + b for p in x["pts"]]
    if not allp:
        raise ValueError("No coordinates in the KMZ files.")
    lon0 = sum(p[0] for p in allp) / len(allp)
    lat0 = sum(p[1] for p in allp) / len(allp)
    zone = int((lon0 + 180) // 6) + 1
    tf = Transformer.from_crs(4326, (32600 if lat0 >= 0 else 32700) + zone, always_xy=True)

    def shapes(x):
        """(whole boundary, outer rings only) in metres: holes are part of the first, not of the second."""
        whole, outline = [], []
        for kind, rings in x["parts"]:
            rings = [[tf.transform(*p) for p in r] for r in rings]
            if kind == "Point":
                whole.append(Point(rings[0][0])); outline.append(whole[-1])
            elif kind == "LineString":
                whole.append(LineString(rings[0]) if len(rings[0]) > 1 else Point(rings[0][0])); outline.append(whole[-1])
            elif len(rings[0]) < 3:     # a degenerate outer ring: compare its points as a line
                whole.append(LineString(rings[0]) if len(rings[0]) > 1 else Point(rings[0][0])); outline.append(whole[-1])
            else:
                polygon = Polygon(rings[0], [r for r in rings[1:] if len(r) >= 3])
                whole.append(polygon.boundary)
                outline.append(polygon.exterior)
        one = lambda gs: gs[0] if len(gs) == 1 else GeometryCollection(gs)  # noqa: E731
        return one(whole), one(outline)
    for x in a + b:
        x["g"], x["outline"] = shapes(x)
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
        best = min(cands, key=lambda y: x["g"].hausdorff_distance(y["g"]))
        d = x["g"].hausdorff_distance(best["g"])
        used.add(id(best))
        reason = None
        if len(x["parts"]) != len(best["parts"]):
            reason = f"parts: approved {len(x['parts'])}, output {len(best['parts'])}"
        elif _holes(x) > _holes(best):
            reason = f"missing hole: approved {_holes(x)}, output {_holes(best)}"
        elif _holes(x) < _holes(best):
            reason = f"added hole: approved {_holes(x)}, output {_holes(best)}"
        elif d > tol_m:
            reason = "changed hole" if x["outline"].hausdorff_distance(best["outline"]) <= tol_m else "outline"
        if reason is None:
            score[x["folder"]]["found"] += 1
        else:
            score[x["folder"]]["geometry error"] += 1
            kinds[reason.split(":")[0]] += 1
            errors.append((x["folder"], x["name"], round(d, 2), reason))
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
