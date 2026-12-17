"""Overlay layers: existing vector files drawn over the survey image, and imported as draft features on request.

Read (never changed): KML and KMZ (Google Earth, WGS 84 longitude/latitude; nested folders become the layer name,
MultiGeometry is split into its parts, heights are ignored), DXF (LWPOLYLINE, POLYLINE, LINE, POINT, SPLINE and
blocks one level deep; the CRS from a .prj beside it or stated by the user; the app's own DXF review record is read
back from its XDATA) and GIS files GDAL reads (GeoPackage, shapefile, GeoJSON…; their own CRS, or the stated one).

An overlay keeps its geometries in their ORIGINAL coordinates and CRS (in the project, with the file's SHA-256), so a
later change of the image's positioning moves the overlay correctly; it is placed on the image through the current
positioning at display time. It is therefore only available on a positioned image, and how well it lines up is a
check of BOTH: a shifted overlay means the image's positioning, the file's coordinates or the stated CRS is wrong.

Import turns selected overlay features into DRAFT features of the review layer (clipped to the image, origin
`import:<file> <sha>`), which must be reviewed and accepted like any other; their imported coordinates are not
verified. Points outside the image and parts entirely outside it are counted, not imported.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
import zipfile
from pathlib import Path

from survey.raster import SurveyError

MAX_FILE_MB = 300
MAX_VERTICES = 1_000_000
KML_NS = re.compile(r"^\{[^}]*\}")
KINDS = ("point", "line", "polygon")


def _tag(e):
    return KML_NS.sub("", e.tag)


def _coords(text):
    """[(x, y)] of a KML coordinates string (lon,lat[,alt] tuples separated by whitespace)."""
    out = []
    for tup in (text or "").split():
        parts = tup.split(",")
        if len(parts) >= 2:
            try:
                out.append((float(parts[0]), float(parts[1])))
            except ValueError:
                continue
    return out


def _text(el, name):
    for c in el:
        if _tag(c) == name:
            return (c.text or "").strip()
    return ""


def _strip_html(s):
    s = re.sub(r"<!\[CDATA\[|\]\]>", "", s or "")
    s = re.sub(r"<br\s*/?>|</p>|</tr>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    import html
    return re.sub(r"[ \t]+", " ", html.unescape(s)).strip()


def _kml_geoms(g, out, counts):
    t = _tag(g)
    if t == "Point":
        c = _coords(_text(g, "coordinates"))
        if c:
            out.append(("point", c[:1], []))
    elif t == "LineString":
        c = _coords(_text(g, "coordinates"))
        if len(c) >= 2:
            out.append(("line", c, []))
    elif t == "LinearRing":
        c = _coords(_text(g, "coordinates"))
        if len(c) >= 3:
            out.append(("polygon", c, []))
    elif t == "Polygon":
        outer, holes = [], []
        for b in g:
            bt = _tag(b)
            if bt in ("outerBoundaryIs", "innerBoundaryIs"):
                for r in b.iter():
                    if _tag(r) == "LinearRing":
                        c = _coords(_text(r, "coordinates"))
                        if bt == "outerBoundaryIs":
                            outer = c
                        elif len(c) >= 3:
                            holes.append(c)
        if len(outer) >= 3:
            out.append(("polygon", outer, holes))
    elif t == "MultiGeometry":
        for c in g:
            _kml_geoms(c, out, counts)
    elif t in ("Track", "MultiTrack", "Model"):
        counts[t] = counts.get(t, 0) + 1


def read_kml(path):
    """(features, report) from a KML or KMZ file; coordinates are WGS 84 longitude/latitude."""
    import xml.etree.ElementTree as ET
    p = Path(path)
    if p.suffix.lower() == ".kmz" or zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            kmls = [n for n in z.namelist() if n.lower().endswith(".kml")]
            if not kmls:
                raise SurveyError(f"{p.name} contains no KML document.")
            name = "doc.kml" if "doc.kml" in kmls else kmls[0]
            data = z.read(name)
    else:
        data = p.read_bytes()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise SurveyError(f"{p.name} is not readable KML: {exc}") from exc
    feats, counts = [], {}

    def walk(el, folders):
        for c in el:
            t = _tag(c)
            if t in ("Folder", "Document"):
                nm = _text(c, "name")
                walk(c, folders + ([nm] if nm and t == "Folder" else []))
            elif t == "Placemark":
                parts = []
                for g in c:
                    _kml_geoms(g, parts, counts)
                name = _text(c, "name")
                desc = _strip_html(_text(c, "description"))
                ext = {}
                for d in c.iter():
                    if _tag(d) == "Data" and d.get("name"):
                        ext[d.get("name")] = _text(d, "value")
                    elif _tag(d) == "SimpleData" and d.get("name"):
                        ext[d.get("name")] = (d.text or "").strip()
                for k, coords, holes in parts:
                    feats.append({"kind": k, "coords": coords, "holes": holes, "name": name, "layer": " / ".join(folders),
                                  "description": desc[:2000], "category": ext.get("category", ""),
                                  "note": ext.get("note", "")})
            elif t in ("NetworkLink", "GroundOverlay", "ScreenOverlay", "PhotoOverlay"):
                counts[t] = counts.get(t, 0) + 1
    walk(root, [])
    rep = {"not read": {k: v for k, v in counts.items()}} if counts else {}
    return feats, rep


def read_dxf(path, max_depth=1):
    """(features, report) from a DXF in its own (unstated) coordinates."""
    import ezdxf
    from ezdxf import recover
    try:
        doc, auditor = recover.readfile(str(path))
    except (IOError, ezdxf.DXFStructureError) as exc:
        raise SurveyError(f"{Path(path).name} is not a readable DXF: {exc}") from exc
    feats, counts = [], {}

    def rec(e):
        d = {}
        try:
            if e.has_xdata("MINEPLAN"):
                for code, val in e.get_xdata("MINEPLAN"):
                    if code == 1000 and "=" in val:
                        k, v = val.split("=", 1)
                        d[k] = d.get(k, "") + v if k.startswith("note") else v
        except Exception:
            pass
        note = "".join(v for k, v in sorted(d.items()) if k.startswith("note"))
        return d.get("name", ""), d.get("category", ""), note, d.get("ring", "")

    def add(kind, pts, e, layer):
        name, cat, note, ring = rec(e)
        feats.append({"kind": kind, "coords": pts, "holes": [], "name": name, "layer": layer, "description": "",
                      "category": cat, "note": note, "_ring": ring, "_uid": (rec_uid(e))})

    def rec_uid(e):
        try:
            for code, val in e.get_xdata("MINEPLAN"):
                if code == 1000 and val.startswith("uid="):
                    return val[4:]
        except Exception:
            return ""
        return ""

    def visit(e, depth, layer=None):
        t = e.dxftype()
        lay = layer or e.dxf.get("layer", "0")
        try:
            if t == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in e.get_points("xy")]
                if e.closed and len(pts) >= 3:
                    add("polygon", pts, e, lay)
                elif len(pts) >= 2:
                    add("line", pts, e, lay)
            elif t == "POLYLINE":
                if e.is_2d_polyline or e.is_3d_polyline:
                    pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
                    if e.is_closed and len(pts) >= 3:
                        add("polygon", pts, e, lay)
                    elif len(pts) >= 2:
                        add("line", pts, e, lay)
                else:
                    counts["POLYLINE mesh"] = counts.get("POLYLINE mesh", 0) + 1
            elif t == "LINE":
                add("line", [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)], e, lay)
            elif t == "POINT":
                add("point", [(e.dxf.location.x, e.dxf.location.y)], e, lay)
            elif t == "SPLINE":
                pts = [(v.x, v.y) for v in e.flattening(0.05)]
                if len(pts) >= 2:
                    add("line", pts, e, lay)
            elif t == "INSERT":
                if depth < max_depth:
                    for v in e.virtual_entities():
                        visit(v, depth + 1, lay)
                else:
                    counts["nested blocks"] = counts.get("nested blocks", 0) + 1
            elif t not in ("TEXT", "MTEXT", "DIMENSION", "HATCH", "VIEWPORT", "ATTRIB", "ATTDEF"):
                counts[t] = counts.get(t, 0) + 1
        except Exception as exc:                  # a damaged entity is counted, not fatal
            counts[f"unreadable {t}"] = counts.get(f"unreadable {t}", 0) + 1
            _ = exc
    for e in doc.modelspace():
        visit(e, 0)
    # the app's own DXF: holes are separate closed polylines of one feature (XDATA ring 'hole n'): rejoin them
    out, by_uid = [], {}
    for f in feats:
        uid, ring = f.pop("_uid"), f.pop("_ring")
        if uid and ring.startswith("hole") and uid in by_uid:
            by_uid[uid]["holes"].append(f["coords"])
            continue
        if uid and ring == "outer":
            by_uid[uid] = f
        out.append(f)
    rep = {"not read": counts} if counts else {}
    if auditor.has_errors:
        rep["dxf repairs"] = len(auditor.errors)
    return out, rep


def read_gis(path):
    """(features, report, CRS WKT or None) from a file GDAL/OGR reads (GeoPackage, shapefile, GeoJSON…)."""
    import pyogrio
    feats, counts = [], {}
    crs = None
    try:
        layers = [l[0] for l in pyogrio.list_layers(str(path))]
    except Exception as exc:
        raise SurveyError(f"{Path(path).name} is not a vector file GDAL can read: {exc}") from exc
    for lay in layers:
        df = pyogrio.read_dataframe(str(path), layer=lay)
        if df.crs is not None:
            w = df.crs.to_wkt()
            if crs is not None and w != crs:
                counts["layers in another CRS (skipped)"] = counts.get("layers in another CRS (skipped)", 0) + 1
                continue
            crs = w
        cols = {c.lower(): c for c in df.columns}
        for _, row in df.iterrows():
            g = row.geometry
            if g is None or g.is_empty:
                continue
            nm = str(row[cols["name"]]) if "name" in cols and row[cols["name"]] is not None else ""
            cat = str(row[cols["category"]]) if "category" in cols and row[cols["category"]] is not None else ""
            note = str(row[cols["note"]]) if "note" in cols and row[cols["note"]] is not None else ""
            for part in getattr(g, "geoms", [g]):
                t = part.geom_type
                if t == "Point":
                    feats.append(_f("point", [(part.x, part.y)], [], nm, lay, cat, note))
                elif t in ("LineString", "LinearRing"):
                    feats.append(_f("line", [(x, y) for x, y, *_ in part.coords], [], nm, lay, cat, note))
                elif t == "Polygon":
                    feats.append(_f("polygon", [(x, y) for x, y, *_ in part.exterior.coords],
                                    [[(x, y) for x, y, *_ in r.coords] for r in part.interiors], nm, lay, cat, note))
                else:
                    counts[t] = counts.get(t, 0) + 1
    return feats, ({"not read": counts} if counts else {}), crs


def _f(kind, coords, holes, name, layer, cat, note):
    return {"kind": kind, "coords": coords, "holes": holes, "name": name, "layer": layer, "description": "",
            "category": cat, "note": note}


def read_file(path, crs_text=""):
    """An overlay record from a vector file: {'id', 'name', 'path', 'sha256', 'format', 'crs' (WKT), 'crs_label',
    'features', 'report', 'shown', 'added'}. KML is WGS 84; GIS files carry their CRS; a DXF (or a GIS file without
    a CRS) uses a .prj beside it, else the CRS the user states. Raises SurveyError."""
    from pyproj import CRS
    from survey.geo import _crs_label, parse_crs
    p = Path(path)
    if not p.is_file():
        raise SurveyError(f"No file at {p}.")
    size = p.stat().st_size
    if size > MAX_FILE_MB * 2 ** 20:
        raise SurveyError(f"{p.name} is {size / 2 ** 20:.0f} MB; overlays are limited to {MAX_FILE_MB} MB.")
    ext = p.suffix.lower()
    crs = None
    if ext in (".kml", ".kmz"):
        feats, rep = read_kml(p)
        fmt, crs = ext[1:].upper(), CRS.from_epsg(4326)
    elif ext == ".dxf":
        feats, rep = read_dxf(p)
        fmt = "DXF"
    else:
        feats, rep, w = read_gis(p)
        fmt = ext[1:].upper() or "GIS"
        crs = CRS.from_wkt(w) if w else None
    if crs is None:
        prj = p.with_suffix(".prj")
        if prj.is_file():
            try:
                crs = CRS.from_user_input(prj.read_text(encoding="utf-8", errors="replace"))
                rep["crs from"] = prj.name
            except Exception:
                crs = None
    if crs is None:
        if not (crs_text or "").strip():
            raise SurveyError(f"{p.name} does not say which coordinate system it is in. State it (the CRS field) and "
                              "add the file again.")
        crs = parse_crs(crs_text)
        rep["crs stated by the user"] = crs_text.strip()
    if not feats:
        raise SurveyError(f"{p.name} contains no points, lines or polygons the app reads" +
                          (f" ({rep['not read']})" if rep.get("not read") else "") + ".")
    nv = sum(len(f["coords"]) + sum(len(h) for h in f["holes"]) for f in feats)
    if nv > MAX_VERTICES:
        raise SurveyError(f"{p.name} has {nv:,} vertices; overlays are limited to {MAX_VERTICES:,}.")
    for i, f in enumerate(feats):
        f["i"] = i
        f["coords"] = [[float(x), float(y)] for x, y in f["coords"]]
        f["holes"] = [[[float(x), float(y)] for x, y in h] for h in f["holes"]]
    h = hashlib.sha256(p.read_bytes()).hexdigest()
    rep.update(features=len(feats), vertices=nv,
               kinds={k: sum(f["kind"] == k for f in feats) for k in KINDS if any(f["kind"] == k for f in feats)})
    return {"id": uuid.uuid4().hex[:10], "name": p.name, "path": str(p.resolve()), "sha256": h, "format": fmt,
            "crs": crs.to_wkt(), "crs_label": _crs_label(crs), "features": feats, "report": rep, "shown": True,
            "added": time.strftime("%Y-%m-%dT%H:%M:%S")}


class Placer:
    """Places overlay coordinates on the image through the current positioning (Georef): CRS → positioning CRS →
    pixel. One Placer per (overlay CRS, positioning)."""

    def __init__(self, georef, crs_wkt):
        from pyproj import CRS, Transformer
        self.g = georef
        src = CRS.from_wkt(crs_wkt)
        self.same = src.equals(georef.crs)
        self.tr = None if self.same else Transformer.from_crs(src, georef.crs, always_xy=True)

    def pixels(self, coords):
        import numpy as np
        a = np.asarray(coords, float)
        if a.size == 0:
            return []
        X, Y = (a[:, 0], a[:, 1]) if self.same else self.tr.transform(a[:, 0], a[:, 1], errcheck=False)
        px, py = self.g.crs_to_pixel(np.asarray(X), np.asarray(Y))
        return [[float(x), float(y)] for x, y in zip(np.atleast_1d(px), np.atleast_1d(py))
                if np.isfinite(x) and np.isfinite(y)]


def place(overlay, georef):
    """[(feature, pixel coords, pixel holes)] of an overlay on the image (all features, inside or not)."""
    pl = Placer(georef, overlay["crs"])
    out = []
    for f in overlay["features"]:
        c = pl.pixels(f["coords"])
        if len(c) != len(f["coords"]):
            continue
        out.append((f, c, [pl.pixels(h) for h in f["holes"]]))
    return out


def coverage(overlay, georef, width, height):
    """{'inside', 'partly', 'outside'} feature counts against the image rectangle (how well it overlaps at all)."""
    from shapely.geometry import box
    frame = box(0, 0, width, height)
    n = {"inside": 0, "partly": 0, "outside": 0}
    for f, c, holes in place(overlay, georef):
        g = _geom(f["kind"], c, holes)
        if g is None:
            continue
        if frame.contains(g):
            n["inside"] += 1
        elif frame.intersects(g):
            n["partly"] += 1
        else:
            n["outside"] += 1
    return n


def _geom(kind, c, holes):
    from shapely.geometry import LineString, Point, Polygon
    try:
        if kind == "point":
            return Point(c[0])
        if kind == "line":
            return LineString(c) if len(c) >= 2 else None
        g = Polygon(c, [h for h in holes if len(h) >= 3] or None)
        return g if g.is_valid else g.buffer(0)
    except Exception:
        return None


def import_features(project, overlay, georef, indexes=None, category=None):
    """Add overlay features (all, or those with index in `indexes`) as DRAFT features, clipped to the image.
    Returns {'imported', 'clipped', 'outside', 'invalid'}. `category` overrides the file's own category."""
    from shapely.geometry import box
    from survey.store import CATEGORIES
    info = project.source
    frame = box(0, 0, info.width, info.height)
    origin = f"import:{overlay['name']} {overlay['sha256'][:12]}"
    res = {"imported": 0, "clipped": 0, "outside": 0, "invalid": 0}
    want = None if indexes is None else set(indexes)
    for f, c, holes in place(overlay, georef):
        if want is not None and f["i"] not in want:
            continue
        g = _geom(f["kind"], c, holes)
        if g is None or g.is_empty:
            res["invalid"] += 1
            continue
        if not frame.intersects(g):
            res["outside"] += 1
            continue
        part = g if frame.contains(g) else g.intersection(frame)
        if part is not g:
            res["clipped"] += 1
        cat = category if category is not None else (f.get("category") if f.get("category") in CATEGORIES else "")
        note = "; ".join(x for x in (f.get("note") or "", f.get("description") or "",
                                     f"layer {f['layer']}" if f.get("layer") else "") if x)[:2000]
        name = (f.get("name") or "")[:200]
        for piece in getattr(part, "geoms", [part]):
            kind = {"Point": "point", "LineString": "line", "Polygon": "polygon"}.get(piece.geom_type)
            if kind is None or kind != f["kind"]:
                continue
            if kind == "point":
                coords, hs = [[piece.x, piece.y]], []
            elif kind == "line":
                coords, hs = [list(p) for p in piece.coords], []
            else:
                coords = [list(p) for p in list(piece.exterior.coords)[:-1]]
                hs = [[list(p) for p in list(r.coords)[:-1]] for r in piece.interiors]
            try:
                project.add_feature(kind, coords, name=name, category=cat, note=note, holes=hs, origin=origin)
                res["imported"] += 1
            except SurveyError:
                res["invalid"] += 1
    return res


__all__ = ["read_file", "read_kml", "read_dxf", "read_gis", "place", "coverage", "import_features", "Placer"]
