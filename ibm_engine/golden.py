"""Guide 8.5: compare an output KMZ with an IBM-approved KMZ (golden set).

Each approved placemark is matched to an output placemark in a folder of the same name by Hausdorff
distance; scores per folder: found, missing, extra, geometry error."""
from __future__ import annotations

import collections
import re
import zipfile
import xml.etree.ElementTree as ET

from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon

NS = "{http://www.opengis.net/kml/2.2}"


def _norm(s):
    return re.sub(r"[^A-Z0-9]+", " ", (s or "").upper()).strip()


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
                for tag in ("Point", "LineString", "Polygon"):
                    for g in ch.iter(NS + tag):
                        cs = [c.text.strip() for c in g.iter(NS + "coordinates")]
                        pts = [[tuple(float(v) for v in t.split(",")[:2]) for t in c.split()] for c in cs]
                        out.append({"folder": path[-1] if path else "", "path": " / ".join(path[1:]), "name": ch.findtext(NS + "name") or "",
                                    "tag": tag, "pts": pts})
    rec(root, ())
    return out


def compare(output_kmz, approved_kmz, tol_m=0.5):
    a, b = _read(approved_kmz), _read(output_kmz)
    allp = [p for x in a + b for r in x["pts"] for p in r]
    if not allp:
        raise ValueError("No coordinates in the KMZ files.")
    lon0 = sum(p[0] for p in allp) / len(allp)
    lat0 = sum(p[1] for p in allp) / len(allp)
    zone = int((lon0 + 180) // 6) + 1
    tf = Transformer.from_crs(4326, (32600 if lat0 >= 0 else 32700) + zone, always_xy=True)

    def geom(x):
        rings = [[tf.transform(*p) for p in r] for r in x["pts"]]
        if x["tag"] == "Point":
            return Point(rings[0][0])
        if x["tag"] == "LineString":
            return LineString(rings[0]) if len(rings[0]) > 1 else Point(rings[0][0])
        return Polygon(rings[0], rings[1:]).exterior
    for x in a + b:
        x["g"] = geom(x)
    out_by = collections.defaultdict(list)
    for x in b:
        out_by[_norm(x["folder"])].append(x)
    used = set()
    score = collections.defaultdict(collections.Counter)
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
        if d <= tol_m:
            score[x["folder"]]["found"] += 1
        else:
            score[x["folder"]]["geometry error"] += 1
            errors.append((x["folder"], x["name"], round(d, 2)))
    for y in b:
        if id(y) not in used:
            score[y["folder"]]["extra"] += 1
    tot = collections.Counter()
    for c in score.values():
        tot.update(c)
    n = sum(1 for _ in a)
    return {"approved": n, "output": len(b), "found": tot["found"], "missing": tot["missing"], "extra": tot["extra"],
            "geometry_error": tot["geometry error"], "score_pct": round(100 * tot["found"] / n, 1) if n else 0.0,
            "per_folder": {k: dict(v) for k, v in sorted(score.items())}, "errors": errors[:200], "tolerance_m": tol_m}


def format_report(res):
    L = [f'Golden compare: {res["found"]}/{res["approved"]} approved placemarks found (score {res["score_pct"]} %), '
         f'{res["missing"]} missing, {res["extra"]} extra, {res["geometry_error"]} geometry errors (> {res["tolerance_m"]} m).', ""]
    L.append("| Folder | found | missing | extra | geometry error |")
    L.append("|---|---|---|---|---|")
    for k, v in res["per_folder"].items():
        L.append(f'| {k} | {v.get("found", 0)} | {v.get("missing", 0)} | {v.get("extra", 0)} | {v.get("geometry error", 0)} |')
    return "\n".join(L)
