"""Export of the reviewed survey layer: KML / KMZ (and GeoPackage) of ACCEPTED features only.

Coordinates come from the stored pixel geometry through the project's recorded positioning (full affine, then pyproj
to WGS84 longitude, latitude). An unpositioned project raises PositioningRequired: no file is written that would
only look geographic. Drafts and rejected features are counted in the report, never exported.

Each file is written under a temporary name in the destination folder and renamed when complete, so an interrupted
export never leaves a partial file under the final name. It is then READ BACK from disk: every accepted feature must
be present once with its coordinates equal to the expected values (to 1e-9 degree in KML, 1e-6 CRS unit in the
GeoPackage); a mismatch fails the export and removes the file. A JSON report records source identity, positioning,
counts and the read-back result.

KML holds no heights here (clampToGround). Lines between vertices are drawn straight by the viewer; over a site of a
few kilometres the difference from straight lines in the source CRS is far below the image's pixel spacing. Precision
of the numbers is not survey accuracy, and features digitised on imagery are not legal or surveyed boundaries.
"""
from __future__ import annotations

import json
import os
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from survey import SURVEY_VERSION
from survey.geo import PositioningRequired, georef
from survey.raster import SurveyError

NS = "{http://www.opengis.net/kml/2.2}"
STYLE = {"draft": "ff0080ff", "accepted": "ff3cb371"}
KIND_STYLE = {"point": "pt", "line": "ln", "polygon": "pg"}
DISCLAIMER = ("Digitised by a reviewer on survey imagery. Not a surveyed, legal or lease boundary. Coordinates come "
              "from the image's positioning; their precision is not survey accuracy.")


class ExportResult(dict):
    """path, format, exported, skipped (by status), readback {'ok', 'checked', 'max_error'}, report path."""


def _fmt(v):
    return f"{v:.9f}"


def _coords_text(lonlat):
    return " ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in lonlat)


def _feature_rings(g, feat):
    """[[(lon, lat), ...], ...]: one list for a point or line; for a polygon the outer ring (closed, counter-clockwise)
    followed by its holes (closed, clockwise)."""
    from shapely.geometry import polygon as P
    geom = g.to_lonlat(feat.geometry())
    if feat.kind == "point":
        return [[geom.coords[0]]]
    if feat.kind == "line":
        return [list(geom.coords)]
    o = P.orient(geom, 1.0)
    return [list(o.exterior.coords)] + [list(r.coords) for r in o.interiors]


def _feature_lonlat(g, feat):
    return _feature_rings(g, feat)[0]


def _measure_text(g, feat):
    if feat.kind == "point":
        return ""
    m = g.measure(feat.geometry())
    if "length_m" in m:
        return f"Length {m['length_m']:.2f} m (geodesic)"
    return f"Area {m['area_m2']:.1f} m² ({m['area_m2'] / 1e4:.4f} ha), perimeter {m['perimeter_m']:.2f} m (geodesic)"


def build_kml(project, features, g):
    info = project.source
    pos = project.positioning
    sp = info.pixel_spacing_m()
    head = [f"Source image: {info.name}", f"Identity: {info.fingerprint}", f"Positioning: {pos.origin}",
            f"CRS: {g.crs_label}", ("Declared pixel spacing: " + (f"{sp[0]:.4f} × {sp[1]:.4f} m" if sp else "—")
                                   + " (spacing is not accuracy)"),
            f"Accepted features: {len(features)}", f"Exported {time.strftime('%Y-%m-%d %H:%M')} by MinePlan Earth "
            f"survey {SURVEY_VERSION}", DISCLAIMER]
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"<name>{escape(project.name)} — reviewed survey features</name><open>1</open>",
           f"<description>{escape(chr(10).join(head))}</description>",
           '<Style id="pt"><IconStyle><color>ff3cb371</color><scale>1.0</scale></IconStyle></Style>',
           '<Style id="ln"><LineStyle><color>ff3cb371</color><width>3</width></LineStyle></Style>',
           '<Style id="pg"><LineStyle><color>ff3cb371</color><width>2</width></LineStyle>'
           '<PolyStyle><color>4d3cb371</color></PolyStyle></Style>']
    for kind, title in (("point", "Points"), ("line", "Lines"), ("polygon", "Polygons")):
        group = [f for f in features if f.kind == kind]
        if not group:
            continue
        out.append(f"<Folder><name>{title}</name>")
        for f in group:
            rings = _feature_rings(g, f)
            ll = rings[0]
            desc = "\n".join(x for x in (f"Category: {f.category or '—'}", _measure_text(g, f),
                                         f"Note: {f.note}" if f.note else "", f"Reviewed: {f.reviewed or '—'}",
                                         DISCLAIMER) if x)
            ext = "".join(f'<Data name="{k}"><value>{escape(str(v))}</value></Data>' for k, v in (
                ("uid", f.uid), ("kind", f.kind), ("category", f.category), ("status", f.status),
                ("reviewed", f.reviewed or ""), ("revision", f.revision), ("source_fingerprint", info.fingerprint),
                ("origin", f.origin or "drawn by the reviewer"), ("pixel_coords", json.dumps(f.coords)),
                ("pixel_holes", json.dumps(f.holes))))
            if kind == "point":
                geo = f"<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{_coords_text(ll)}</coordinates></Point>"
            elif kind == "line":
                geo = (f"<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode>"
                       f"<coordinates>{_coords_text(ll)}</coordinates></LineString>")
            else:
                inner = "".join(f"<innerBoundaryIs><LinearRing><coordinates>{_coords_text(r)}</coordinates></LinearRing>"
                                "</innerBoundaryIs>" for r in rings[1:])
                geo = (f"<Polygon><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><outerBoundaryIs>"
                       f"<LinearRing><coordinates>{_coords_text(ll)}</coordinates></LinearRing></outerBoundaryIs>{inner}"
                       "</Polygon>")
            out.append(f"<Placemark><name>{escape(f.name)}</name><description>{escape(desc)}</description>"
                       f"<styleUrl>#{KIND_STYLE[kind]}</styleUrl><ExtendedData>{ext}</ExtendedData>{geo}</Placemark>")
        out.append("</Folder>")
    out.append("</Document></kml>")
    return "".join(out)


def read_kml_features(path):
    """{uid: (kind, [(lon, lat), ...] outer/only ring, [inner rings])} parsed from a written .kml or .kmz (what is on
    disk)."""
    p = Path(path)
    if p.suffix.lower() == ".kmz":
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                raise SurveyError(f"{p.name}: CRC error in {bad}")
            data = z.read("doc.kml")
    else:
        data = p.read_bytes()
    root = ET.fromstring(data)
    out = {}
    for pm in root.iter(NS + "Placemark"):
        uid = None
        for d in pm.iter(NS + "Data"):
            if d.get("name") == "uid":
                uid = d.findtext(NS + "value")
        for tag, kind in (("Point", "point"), ("LineString", "line"), ("Polygon", "polygon")):
            el = pm.find(f".//{NS}{tag}")
            if el is not None:
                def ring(c):
                    return [tuple(float(v) for v in t.split(",")[:2]) for t in c.text.strip().split()]
                if tag == "Polygon":
                    pts = ring(el.find(f"{NS}outerBoundaryIs//{NS}coordinates"))
                    inner = [ring(c) for c in el.findall(f"{NS}innerBoundaryIs//{NS}coordinates")]
                else:
                    pts, inner = ring(el.find(f".//{NS}coordinates")), []
                if uid in out:
                    raise SurveyError(f"{p.name}: feature {uid} appears twice")
                out[uid] = (kind, pts, inner)
    return out


def _replace_atomic(tmp, final):
    os.replace(tmp, final)


def export_kml(project, out_path, kmz=True, cancel=None):
    """Write accepted features to a KMZ (or KML) and read it back. Returns ExportResult. Raises PositioningRequired
    when the project's image is not positioned, SurveyError when there is nothing accepted to export or the read-back
    differs."""
    g = georef(project.positioning)                  # PositioningRequired when not positioned
    feats = project.features("accepted")
    counts = project.counts()
    if not feats:
        raise SurveyError(f"No accepted features to export ({counts['draft']} draft, {counts['rejected']} rejected). "
                          "Accept the features to export in Map & review.")
    out = Path(out_path)
    out = out.with_suffix(".kmz" if kmz else ".kml")
    out.parent.mkdir(parents=True, exist_ok=True)
    text = build_kml(project, feats, g)
    if cancel is not None:
        cancel()
    tmp = out.with_name(f"partial-{os.getpid()}-{out.name}")      # same suffix: read back as what it is
    try:
        if kmz:
            zi = zipfile.ZipInfo("doc.kml", date_time=time.localtime()[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(zi, text.encode("utf-8"))
        else:
            tmp.write_bytes(text.encode("utf-8"))
        rb = _readback(tmp, feats, g)
        if not rb["ok"]:
            raise SurveyError(f"Read-back of {out.name} failed: {rb['problems'][:5]}")
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    res = ExportResult(path=str(out), format="kmz" if kmz else "kml", exported=len(feats),
                       skipped={"draft": counts["draft"], "rejected": counts["rejected"]}, readback=rb)
    res["report"] = _report(project, out, res, g)
    return res


def _readback(path, feats, g):
    got = read_kml_features(path)
    problems, worst = [], 0.0
    for f in feats:
        if f.uid not in got:
            problems.append(f"{f.uid} missing")
            continue
        kind, pts, inner = got[f.uid]
        want = _feature_rings(g, f)
        have = [pts] + inner
        if kind != f.kind or [len(r) for r in have] != [len(r) for r in want]:
            problems.append(f"{f.uid}: {kind} with rings {[len(r) for r in have]}, expected {f.kind} {[len(r) for r in want]}")
            continue
        for hr, wr in zip(have, want):
            for (a, b), (c, d) in zip(hr, wr):
                worst = max(worst, abs(a - c), abs(b - d))
    extra = set(got) - {f.uid for f in feats}
    if extra:
        problems.append(f"unexpected features {sorted(extra)[:5]}")
    if worst > 1e-9:
        problems.append(f"coordinate difference {worst:.3g}° exceeds 1e-9°")
    return {"ok": not problems, "checked": len(feats), "max_error_deg": worst, "problems": problems}


def export_gpkg(project, out_path):
    """Accepted features in the SOURCE CRS as a GeoPackage layer (with review attributes), read back after writing."""
    import geopandas as gpd
    g = georef(project.positioning)
    feats = project.features("accepted")
    if not feats:
        raise SurveyError("No accepted features to export.")
    out = Path(out_path).with_suffix(".gpkg")
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"uid": f.uid, "kind": f.kind, "name": f.name, "category": f.category, "note": f.note, "status": f.status,
             "reviewed": f.reviewed or "", "revision": f.revision, "pixel_coords": json.dumps(f.coords),
             "pixel_holes": json.dumps(f.holes), "origin": f.origin or "drawn by the reviewer",
             "geometry": g.to_crs(f.geometry())} for f in feats]
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=g.crs)
    tmp = out.with_name(f"partial-{os.getpid()}-{out.name}")
    try:
        if tmp.exists():
            tmp.unlink()
        # one layer per geometry type keeps the file readable by every GIS
        for kind in ("point", "line", "polygon"):
            part = gdf[gdf["kind"] == kind]
            if len(part):
                part.to_file(tmp, layer=f"accepted_{kind}s", driver="GPKG", engine="pyogrio")
        back = 0
        worst = 0.0
        import pyogrio
        for layer, _gt in pyogrio.list_layers(tmp):
            r = gpd.read_file(tmp, layer=layer, engine="pyogrio")
            back += len(r)
            for uid, geom in zip(r["uid"], r.geometry):
                exp = next(x for x in rows if x["uid"] == uid)["geometry"]
                worst = max(worst, geom.hausdorff_distance(exp))
        if back != len(feats) or worst > 1e-6:
            raise SurveyError(f"GeoPackage read-back failed: {back} of {len(feats)} features, difference {worst:.3g}")
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    return ExportResult(path=str(out), format="gpkg", exported=len(feats), readback={"ok": True, "checked": back,
                                                                                    "max_error_crs_units": worst})


def _report(project, out, res, g):
    info = project.source
    state, why = project.check_source()
    rep = {"export": str(out), "format": res["format"], "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "survey_version": SURVEY_VERSION, "project": str(project.path),
           "source": {"path": info.path, "name": info.name, "size": info.size, "fingerprint": info.fingerprint,
                      "width": info.width, "height": info.height, "check": state, "check_text": why},
           "positioning": project.positioning.to_dict(), "crs": g.crs_label,
           "exported": res["exported"], "skipped_by_status": res["skipped"], "readback": res["readback"],
           "limits": DISCLAIMER}
    path = Path(str(out) + ".report.json")
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return str(path)


__all__ = ["export_kml", "export_gpkg", "read_kml_features", "PositioningRequired", "ExportResult"]
