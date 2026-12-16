"""DXF export of the reviewed survey layer (ACCEPTED features only), for CAD.

The same accepted features the KML export reads, from the same project. Coordinates are planar, in the project's
positioning CRS when it is projected; a geographic positioning (degrees) is written in the WGS 84 UTM zone of the
features instead (a drawing in degrees is not usable in CAD). The CRS is named in the drawing's header (custom
property MINEPLAN_CRS), in a .prj file beside the DXF and in the report. DXF itself has no CRS: whoever opens it must
know it.

* One layer per category (`MP_<category>`, `MP_UNCATEGORISED` when none), each with its own colour; a `_LABEL` layer
  beside it carries the feature names as TEXT.
* Points are POINT entities; lines open LWPOLYLINEs; polygons a closed LWPOLYLINE for the outer ring and one per
  hole (same layer). No elevation: Z is 0 — RGB imagery gives no heights.
* Each entity carries the review record as XDATA (application MINEPLAN): uid, name, category, note, status,
  reviewed, revision, origin and ring (outer / hole n).
* Units: $INSUNITS metres (or feet) from the CRS's axis unit.

The file is written under a temporary name, READ BACK (ezdxf), checked — every accepted feature present once per ring
with its coordinates within 1e-6 CRS units, layers and names as written, and ezdxf's audit without errors — and only
then renamed. Features digitised on imagery are not surveyed, legal or lease boundaries.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from survey import SURVEY_VERSION
from survey.export import DISCLAIMER, ExportResult, _replace_atomic, _source_state, _with_suffix
from survey.geo import georef
from survey.raster import SurveyError

APPID = "MINEPLAN"
LAYER_PREFIX = "MP_"
# AutoCAD colour index: distinct, readable on dark and light backgrounds
PALETTE = (1, 3, 5, 6, 30, 4, 2, 140, 200, 40, 94, 170)
_BAD = re.compile(r"[<>/\\\":;?*|=`\x00-\x1f]")


def layer_name(category):
    """A valid, readable DXF layer name for a category."""
    c = _BAD.sub("_", (category or "").strip()).strip(" .") or "UNCATEGORISED"
    return (LAYER_PREFIX + re.sub(r"_+", "_", c.upper().replace(" ", "_")).strip("_"))[:200]


def _crs_for(g, feats):
    """(CRS, to_planar(geom) function, label, note). Projected positioning: its own CRS; geographic: UTM zone."""
    if g.crs.is_projected:
        return g.crs, g.to_crs, g.crs_label, ""
    import shapely
    from pyproj import CRS, Transformer
    from pyproj.aoi import AreaOfInterest
    from pyproj.database import query_utm_crs_info
    from shapely.geometry import MultiPoint
    pts = []
    for f in feats:
        pts.extend(g.pixel_to_lonlat(x, y) for x, y in f.coords)
    c = MultiPoint(pts).centroid
    info = query_utm_crs_info(datum_name="WGS 84", area_of_interest=AreaOfInterest(c.x, c.y, c.x, c.y))
    if not info:
        raise SurveyError("No UTM zone covers these features; DXF needs planar coordinates.")
    utm = CRS.from_epsg(int(info[0].code))
    tr = Transformer.from_crs("EPSG:4326", utm, always_xy=True)

    def to_planar(geom):
        ll = g.to_lonlat(geom)
        return shapely.transform(ll, lambda a: __import__("numpy").column_stack(tr.transform(a[:, 0], a[:, 1])))
    epsg = utm.to_epsg()
    label = f"EPSG:{epsg} ({utm.name})"
    return utm, to_planar, label, (f"The image is positioned in {g.crs_label} (degrees); the DXF is written in "
                                   f"{label} so that CAD gets metres.")


def _rings(geom):
    """[(role, [(x, y), …])] of a planar geometry: ('point'|'line'|'outer'|'hole n', coordinates)."""
    t = geom.geom_type
    if t == "Point":
        return [("point", [(geom.x, geom.y)])]
    if t == "LineString":
        return [("line", list(geom.coords))]
    out = [("outer", list(geom.exterior.coords)[:-1])]
    out += [(f"hole {i + 1}", list(r.coords)[:-1]) for i, r in enumerate(geom.interiors)]
    return out


def _xdata(f, role):
    """XDATA tags (group 1000 strings ≤ 255 characters; a long note is split into numbered parts)."""
    items = [("uid", f.uid), ("ring", role), ("name", f.name), ("category", f.category), ("status", f.status),
             ("reviewed", f.reviewed or ""), ("revision", str(f.revision)),
             ("origin", f.origin or "drawn by the reviewer")]
    note = f.note or ""
    parts = [note[i:i + 240] for i in range(0, len(note), 240)] or [""]
    items += [(f"note{i + 1 if len(parts) > 1 else ''}", p) for i, p in enumerate(parts)]
    return [(1000, f"{k}={_BAD_X.sub(' ', v)}"[:255]) for k, v in items]


_BAD_X = re.compile(r"[\x00-\x1f]")


def _parse_xdata(e):
    try:
        tags = e.get_xdata(APPID)
    except Exception:
        return None
    d = {}
    for code, val in tags:
        if code == 1000 and "=" in val:
            k, v = val.split("=", 1)
            d[k] = v
    if any(k.startswith("note") for k in d):
        d["note"] = "".join(d.pop(k) for k in sorted([k for k in d if k.startswith("note")],
                                                      key=lambda k: int(k[4:] or 0)))
    return d


def build_dxf(project, feats, g):
    """(ezdxf document, crs label, crs WKT, note, expected {uid: {role: coords}}, layers)."""
    import ezdxf
    from ezdxf.enums import TextEntityAlignment
    crs, to_planar, label, note = _crs_for(g, feats)
    unit = (crs.axis_info[0].unit_name if crs.axis_info else "") or ""
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 6 if unit in ("metre", "meter") else 2 if "foot" in unit else 0
    doc.header["$MEASUREMENT"] = 1
    doc.header.custom_vars.append("MINEPLAN_CRS", label)
    doc.header.custom_vars.append("MINEPLAN_SOURCE", project.source.name)
    doc.header.custom_vars.append("MINEPLAN_NOTE", "Accepted survey features; Z = 0 (no heights from RGB imagery). "
                                                   "Not surveyed, legal or lease boundaries.")
    doc.appids.add(APPID)
    msp = doc.modelspace()
    layers, expected = {}, {}
    geoms = {f.uid: to_planar(f.geometry()) for f in feats}
    ext = [geom.bounds for geom in geoms.values()]
    span = max(max(b[2] for b in ext) - min(b[0] for b in ext), max(b[3] for b in ext) - min(b[1] for b in ext), 1.0)
    text_h = max(0.2, min(5.0, span / 150.0))
    for f in feats:
        lay = layer_name(f.category)
        if lay not in layers:
            col = PALETTE[len(layers) % len(PALETTE)]
            layers[lay] = col
            doc.layers.add(lay, color=col)
            doc.layers.add(lay + "_LABEL", color=col)
        geom = geoms[f.uid]
        expected[f.uid] = {}
        for role, pts in _rings(geom):
            expected[f.uid][role] = [(float(x), float(y)) for x, y in pts]
            if role == "point":
                e = msp.add_point((pts[0][0], pts[0][1], 0.0), dxfattribs={"layer": lay})
            else:
                e = msp.add_lwpolyline(pts, format="xy", close=role != "line", dxfattribs={"layer": lay})
            e.set_xdata(APPID, _xdata(f, role))
        if f.name:
            at = geom if geom.geom_type == "Point" else geom.representative_point() if geom.geom_type == "Polygon" \
                else geom.interpolate(0.5, normalized=True)
            t = msp.add_text(_BAD_X.sub(" ", f.name)[:250], height=text_h,
                             dxfattribs={"layer": lay + "_LABEL", "style": "Standard"})
            t.set_placement((at.x, at.y), align=TextEntityAlignment.MIDDLE_CENTER)
    return doc, label, crs.to_wkt(), note, expected, layers


def _readback(path, feats, expected, layers):
    import ezdxf
    doc = ezdxf.readfile(str(path))
    problems, worst = [], 0.0
    auditor = doc.audit()
    if auditor.has_errors:
        problems.append(f"audit: {len(auditor.errors)} error(s)")
    seen = {}
    by_uid = {f.uid: f for f in feats}
    for e in doc.modelspace():
        d = _parse_xdata(e)
        if not d or "uid" not in d:
            continue
        uid, role = d["uid"], d.get("ring", "")
        if uid not in by_uid:
            problems.append(f"unexpected feature {uid}")
            continue
        f = by_uid[uid]
        if (uid, role) in seen:
            problems.append(f"{uid} {role} twice")
        if e.dxf.layer != layer_name(f.category):
            problems.append(f"{uid}: layer {e.dxf.layer}")
        if d.get("name") != _BAD_X.sub(" ", f.name) or d.get("note", "") != _BAD_X.sub(" ", f.note or "") \
                or d.get("status") != f.status:
            problems.append(f"{uid}: review record differs")
        if e.dxftype() == "POINT":
            pts = [(e.dxf.location.x, e.dxf.location.y)]
        else:
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if role != "line" and not e.closed:
                problems.append(f"{uid} {role}: ring not closed")
        want = expected.get(uid, {}).get(role)
        if want is None or len(want) != len(pts):
            problems.append(f"{uid} {role}: {len(pts)} vertices, expected {len(want) if want else 0}")
        else:
            for (a, b), (c, dd) in zip(pts, want):
                worst = max(worst, abs(a - c), abs(b - dd))
        seen[(uid, role)] = True
    for uid, roles in expected.items():
        for role in roles:
            if (uid, role) not in seen:
                problems.append(f"{uid} {role} missing")
    missing = [lay for lay in layers if lay not in doc.layers]
    if missing:
        problems.append(f"layers missing: {missing}")
    if worst > 1e-6:
        problems.append(f"coordinate difference {worst:.3g} exceeds 1e-6")
    return {"ok": not problems, "checked": len(feats), "entities": len(seen), "max_error_crs_units": worst,
            "problems": problems}


def export_dxf(project, out_path, cancel=None):
    """Write accepted features to a DXF (+ .prj) and read it back. Returns ExportResult. Raises PositioningRequired
    when the image is not positioned, SurveyError when nothing is accepted, the georeferencing changed or the
    read-back differs."""
    g = georef(project.positioning)
    state, why = _source_state(project)
    feats = project.features("accepted")
    counts = project.counts()
    if not feats:
        raise SurveyError(f"No accepted features to export ({counts['draft']} draft, {counts['rejected']} rejected). "
                          "Accept the features to export in Map & review.")
    out = _with_suffix(out_path, ".dxf")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc, label, wkt, note, expected, layers = build_dxf(project, feats, g)
    if cancel is not None:
        cancel()
    tmp = out.with_name(f"partial-{os.getpid()}-{out.name}")
    prj = out.with_suffix(".prj")
    try:
        doc.saveas(str(tmp))
        rb = _readback(tmp, feats, expected, layers)
        if not rb["ok"]:
            raise SurveyError(f"Read-back of {out.name} failed: {rb['problems'][:5]}")
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    from pyproj import CRS
    ptmp = prj.with_name(prj.name + ".partial")
    ptmp.write_text(CRS.from_wkt(wkt).to_wkt("WKT1_ESRI"), encoding="ascii")
    os.replace(ptmp, prj)
    res = ExportResult(path=str(out), format="dxf", exported=len(feats),
                       skipped={"draft": counts["draft"], "rejected": counts["rejected"]}, readback=rb,
                       source_state=state, source_note=why, crs=label, prj=str(prj), layers=sorted(layers),
                       crs_note=note)
    info = project.source
    rep = {"export": str(out), "format": "dxf", "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "survey_version": SURVEY_VERSION, "project": str(project.path),
           "source": {"path": info.path, "name": info.name, "size": info.size, "fingerprint": info.fingerprint,
                      "width": info.width, "height": info.height, "check": state, "check_text": why},
           "positioning": project.positioning.to_dict(), "crs": label, "crs_note": note, "layers": sorted(layers),
           "exported": len(feats), "skipped_by_status": res["skipped"], "readback": rb, "limits": DISCLAIMER,
           "z": "0 for every vertex: RGB imagery gives no heights"}
    path = Path(str(out) + ".report.json")
    rtmp = path.with_name(path.name + ".partial")
    rtmp.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    os.replace(rtmp, path)
    res["report"] = str(path)
    return res


__all__ = ["export_dxf", "build_dxf", "layer_name"]
