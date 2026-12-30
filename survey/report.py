"""Survey summary report: quantities of the ACCEPTED features, a map picture and the record of how they were made.

For each accepted feature: kind, category, name, how it was made (drawn by hand, an Assist proposal with its method,
or imported from a file), when it was reviewed, and its size — area, perimeter and length on the WGS 84 ellipsoid
(geodesic) and, when the positioning CRS is projected in metres, in that grid too. Totals by category and overall.
Drafts and rejected features are counted, not measured. An unpositioned image is reported in image pixels only, and
says so on every page.

The map picture shows the features over a reduced read of the image (the same bounded reads as Assist: stored
overviews, display overviews or a small direct read; never the whole original at full resolution). When no bounded
read is possible the features are drawn on a plain background and the report says why.

Outputs, in <project>/reports/: summary_<time>.html (self-contained, printable — the browser's Print → Save as PDF
gives a PDF), .csv (one row per feature, for spreadsheets), .json (everything) and .png (the map). Each is written
under a temporary name and renamed when complete.

Quantities come from features digitised on imagery through the recorded positioning. They are not surveyed areas:
no heights or volumes (RGB gives none), not legal or lease boundaries, and the image's positioning is as stated.
"""
from __future__ import annotations

import base64
import csv
import html
import io
import json
import math
import os
import time
from pathlib import Path

from survey import SURVEY_VERSION
from survey.raster import SurveyError

MAP_MAX_SIDE = 1600
PALETTE = ("#e53935", "#1e88e5", "#43a047", "#fb8c00", "#8e24aa", "#00acc1", "#fdd835", "#6d4c41", "#d81b60",
           "#546e7a")
DISCLAIMER = ("Quantities of features digitised on survey imagery through the image's recorded positioning. They are "
              "not surveyed areas, not legal or lease boundaries, and carry no heights or volumes (RGB imagery gives "
              "none). Precision of the numbers is not survey accuracy.")


def made_by(f):
    o = f.origin or ""
    if o.startswith("proposal:"):
        return "Assist (" + " ".join(o.split()[1:]) + "), reviewed"
    if o.startswith("import:"):
        return "imported from " + o[len("import:"):].rsplit(" ", 1)[0] + ", reviewed"
    if o.startswith("suggest:"):
        return "suggested from the heights in " + o[len("suggest:"):] + ", reviewed"
    if o.startswith("pillars:"):
        return "from the pillar list " + o[len("pillars:"):] + ", reviewed"
    return "drawn by the reviewer"


def quantities(project, georef):
    """{'features': [rows], 'categories': {category: totals}, 'overall': totals, 'counts': by status, 'units'}."""
    feats = project.features("accepted")
    rows = []
    for f in feats:
        g = f.geometry()
        r = {"uid": f.uid, "name": f.name, "kind": f.kind, "category": f.category or "(none)", "made_by": made_by(f),
             "reviewed": f.reviewed or "", "note": f.note, "vertices": len(f.coords) + sum(len(h) for h in f.holes),
             "holes": len(f.holes)}
        if georef is not None:
            c = g.centroid if f.kind != "polygon" else g.representative_point()
            lon, lat = georef.pixel_to_lonlat(c.x, c.y)
            r.update(lon=round(lon, 8), lat=round(lat, 8))
            if f.kind != "point":
                m = georef.measure(g)
                for k in ("area_m2", "perimeter_m", "length_m", "planar_area_m2", "planar_perimeter_m",
                          "planar_length_m"):
                    if k in m:
                        r[k] = m[k]
        else:
            if f.kind == "polygon":
                r.update(area_px=g.area, perimeter_px=g.length)
            elif f.kind == "line":
                r["length_px"] = g.length
        rows.append(r)
    cats = {}
    for r in rows:
        t = cats.setdefault(r["category"], {"features": 0, "points": 0, "lines": 0, "polygons": 0})
        _add(t, r)
    overall = {"features": 0, "points": 0, "lines": 0, "polygons": 0}
    for r in rows:
        _add(overall, r)
    return {"features": rows, "categories": dict(sorted(cats.items())), "overall": overall,
            "counts": project.counts(), "units": "metres (geodesic, WGS 84)" if georef is not None else "image pixels"}


def _add(t, r):
    t["features"] += 1
    t[{"point": "points", "line": "lines", "polygon": "polygons"}[r["kind"]]] += 1
    for k in ("area_m2", "length_m", "perimeter_m", "planar_area_m2", "planar_length_m", "area_px", "length_px"):
        if k in r:
            t[k] = t.get(k, 0.0) + r[k]


def _category_colours(categories):
    return {c: PALETTE[i % len(PALETTE)] for i, c in enumerate(sorted(categories))}


def map_picture(project, info, pyramid, georef, colours, max_side=MAP_MAX_SIDE):
    """(PNG bytes, (x0, y0, x1, y1) source box, note). The image under the accepted features (their extent plus a
    margin; the whole image when there are none) read at a bounded scale, with the features drawn on it."""
    from PIL import Image, ImageDraw
    feats = project.features("accepted")
    W, H = info.width, info.height
    if feats:
        xs = [x for f in feats for x, _ in f.coords]
        ys = [y for f in feats for _, y in f.coords]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        m = max(64.0, 0.08 * max(x1 - x0, y1 - y0))
        box = [max(0.0, x0 - m), max(0.0, y0 - m), min(float(W), x1 + m), min(float(H), y1 + m)]
    else:
        box = [0.0, 0.0, float(W), float(H)]
    bw, bh = box[2] - box[0], box[3] - box[1]
    k = max(bw, bh) / max_side
    k = max(k, 1.0 / 4)                          # never magnify a small extent more than 4 ×
    ow, oh = max(1, int(round(bw / k))), max(1, int(round(bh / k)))
    note = ""
    try:
        from survey.assist import read_patch
        rgb, alpha, patch, source, _bad = read_patch(info, pyramid, tuple(box), max_side=max(ow, oh))
        import numpy as np
        img = Image.fromarray(np.moveaxis(rgb, 0, -1), "RGB").convert("RGBA")
        bg = Image.new("RGBA", img.size, (235, 235, 235, 255))
        img = Image.alpha_composite(bg, Image.merge("RGBA", (*img.split()[:3], Image.fromarray(alpha))))
        img = img.resize((ow, oh), Image.BILINEAR)
        note = f"Image: {source}."
    except Exception as exc:                      # no bounded read possible: plain background, said in the report
        img = Image.new("RGBA", (ow, oh), (245, 245, 245, 255))
        note = f"Image not shown ({str(exc).splitlines()[0][:160]}); features on a plain background."
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    sx, sy = ow / bw, oh / bh
    to = lambda p: ((p[0] - box[0]) * sx, (p[1] - box[1]) * sy)
    for f in feats:
        col = colours.get(f.category or "(none)", PALETTE[0])
        rgb_c = tuple(int(col[i:i + 2], 16) for i in (1, 3, 5))
        pts = [to(p) for p in f.coords]
        if f.kind == "polygon" and len(pts) >= 3:
            d.polygon(pts, fill=rgb_c + (70,), outline=rgb_c + (255,), width=3)
            for h in f.holes:
                if len(h) >= 3:
                    d.polygon([to(p) for p in h], fill=(0, 0, 0, 0), outline=rgb_c + (255,), width=2)
        elif f.kind == "line" and len(pts) >= 2:
            d.line(pts, fill=rgb_c + (255,), width=4)
        elif pts:
            x, y = pts[0]
            d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=rgb_c + (255,), outline=(255, 255, 255, 255), width=2)
    img = Image.alpha_composite(img, over)
    if georef is not None:
        _scale_bar(img, georef, box, sx)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue(), box, note


def _scale_bar(img, georef, box, sx):
    """A scale bar (bottom left) from the geodesic length of a horizontal line through the box centre."""
    from PIL import ImageDraw
    from shapely.geometry import LineString
    cy = (box[1] + box[3]) / 2
    try:
        mpp = georef.measure(LineString([(box[0], cy), (box[2], cy)]))["length_m"] / (box[2] - box[0])
    except Exception:
        return
    target = img.width * 0.2 / sx * mpp                         # about a fifth of the picture, in metres
    nice = max(v for v in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000) if v <= max(target, 1))
    px = nice / mpp * sx
    from PIL import ImageFont
    try:
        font = ImageFont.load_default(size=16)
    except TypeError:                                            # Pillow before 10.1
        font = ImageFont.load_default()
    d = ImageDraw.Draw(img)
    x0, y0 = 16, img.height - 22
    d.rectangle((x0 - 8, y0 - 30, x0 + px + 12, y0 + 12), fill=(255, 255, 255, 230))
    d.rectangle((x0, y0 - 4, x0 + px, y0 + 4), fill=(20, 20, 20, 255))
    d.text((x0, y0 - 27), f"{nice:g} m" if nice < 1000 else f"{nice / 1000:g} km", fill=(20, 20, 20, 255), font=font)


def _fmt_area(m2):
    return f"{m2:,.1f} m² ({m2 / 1e4:,.4f} ha)"


def _fmt_len(m):
    return f"{m:,.2f} m" if m < 1000 else f"{m / 1000:,.3f} km ({m:,.1f} m)"


def build(project, info, pyramid, georef, out_folder, cancel=None):
    """Write the report files. Returns {'html', 'csv', 'json', 'png', 'counts', 'overall'}."""
    q = quantities(project, georef)
    counts = q["counts"]
    if not q["features"]:
        raise SurveyError(f"No accepted features to report ({counts['draft']} draft, {counts['rejected']} rejected). "
                          "Accept features in Map & review first.")
    if cancel is not None:
        cancel()
    colours = _category_colours(q["categories"])
    png, box, map_note = map_picture(project, info, pyramid, georef, colours)
    if cancel is not None:
        cancel()
    pos = project.positioning
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(out_folder)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"summary_{project.name}_{stamp}"
    rec = {"format": "mineplan-survey-summary-1", "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "survey_version": SURVEY_VERSION, "project": str(project.path),
           "source": {"name": info.name, "path": info.path, "size": info.size, "fingerprint": info.fingerprint,
                      "width": info.width, "height": info.height},
           "positioning": {"kind": pos.kind, "origin": pos.origin, "user_supplied": pos.user_supplied,
                           "crs": georef.crs_label if georef is not None else None},
           "units": q["units"], "counts": counts, "overall": q["overall"], "categories": q["categories"],
           "features": q["features"], "map": {"box_px": box, "note": map_note}, "limits": DISCLAIMER}
    files = {}
    _write(stem.with_suffix(".png"), png)
    files["png"] = str(stem.with_suffix(".png"))
    _write(stem.with_suffix(".json"), json.dumps(rec, indent=1).encode("utf-8"))
    files["json"] = str(stem.with_suffix(".json"))
    _write(stem.with_suffix(".csv"), _csv(q, georef))
    files["csv"] = str(stem.with_suffix(".csv"))
    _write(stem.with_suffix(".html"), _html(rec, png, colours, georef).encode("utf-8"))
    files["html"] = str(stem.with_suffix(".html"))
    return dict(files, counts=counts, overall=q["overall"], map_note=map_note, project=str(project.path))


def _write(path, data):
    tmp = Path(path).with_name(Path(path).name + ".partial")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _csv(q, georef):
    cols = ["name", "kind", "category", "made_by", "reviewed"]
    cols += (["area_m2", "area_ha", "perimeter_m", "length_m", "planar_area_m2", "planar_length_m", "lat", "lon"]
             if georef is not None else ["area_px", "perimeter_px", "length_px"])
    cols += ["holes", "vertices", "note", "uid"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in q["features"]:
        row = dict(r)
        if "area_m2" in row:
            row["area_ha"] = row["area_m2"] / 1e4
        for k, v in list(row.items()):
            if isinstance(v, float):
                row[k] = round(v, 4)
        w.writerow(row)
    return ("﻿" + buf.getvalue()).encode("utf-8")          # BOM: Excel reads UTF-8 names correctly


def _html(rec, png, colours, georef):
    e = html.escape
    pos = rec["positioning"]
    c = rec["counts"]
    o = rec["overall"]
    metric = georef is not None

    def tot(t):
        bits = []
        if metric:
            if t.get("area_m2"):
                bits.append(_fmt_area(t["area_m2"]))
            if t.get("length_m"):
                bits.append("lines " + _fmt_len(t["length_m"]))
        else:
            if t.get("area_px"):
                bits.append(f"{t['area_px']:,.0f} px²")
            if t.get("length_px"):
                bits.append(f"lines {t['length_px']:,.1f} px")
        return ", ".join(bits) or "—"
    cat_rows = "".join(
        f"<tr><td><span class='sw' style='background:{colours.get(k, '#999')}'></span>{e(k)}</td><td>{t['features']}</td>"
        f"<td>{t['polygons']} / {t['lines']} / {t['points']}</td><td>{e(tot(t))}</td></tr>"
        for k, t in rec["categories"].items())
    feat_rows = []
    for r in rec["features"]:
        if metric:
            size = (_fmt_area(r["area_m2"]) + f"<br><small>outer perimeter {_fmt_len(r['perimeter_m'])}</small>"
                    if "area_m2" in r else _fmt_len(r["length_m"]) if "length_m" in r else "—")
            where = f"{r['lat']:.6f}, {r['lon']:.6f}" if "lat" in r else ""
        else:
            size = (f"{r['area_px']:,.0f} px²" if "area_px" in r else f"{r['length_px']:,.1f} px" if "length_px" in r else "—")
            where = ""
        feat_rows.append(f"<tr><td>{e(r['name'] or '(unnamed)')}</td><td>{e(r['kind'])}</td><td>{e(r['category'])}</td>"
                         f"<td>{size}</td><td>{e(where)}</td><td>{e(r['made_by'])}</td><td>{e(r['reviewed'][:10])}</td></tr>")
    warn = ("" if metric else "<p class='warn'>NOT POSITIONED: this image has no usable positioning. Sizes are in image "
            "pixels, not metres.</p>")
    user = "<p class='warn'>Positioning USER-SUPPLIED, not verified.</p>" if pos["user_supplied"] else ""
    img64 = base64.b64encode(png).decode("ascii")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Survey summary — {e(rec['source']['name'])}</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1b2a30}} h1{{font-size:22px;margin:0 0 4px}}
h2{{font-size:16px;margin:22px 0 6px;border-bottom:1px solid #ccd;padding-bottom:3px}}
table{{border-collapse:collapse;width:100%;font-size:13px}} td,th{{border:1px solid #d5dbe0;padding:4px 6px;text-align:left;vertical-align:top}}
th{{background:#eef3f5}} .meta td:first-child{{width:180px;color:#4a5a62}} .sw{{display:inline-block;width:12px;height:12px;margin-right:6px;border:1px solid #555;vertical-align:-1px}}
.warn{{background:#fff4e5;color:#7a3d00;padding:6px 8px;border-left:4px solid #e08a00}} .lim{{font-size:12px;color:#4a5a62}}
img.map{{max-width:100%;border:1px solid #ccd}} @page{{size:A4;margin:14mm}} @media print{{body{{margin:0}} h2{{break-after:avoid}} tr{{break-inside:avoid}}}}
</style></head><body>
<h1>Survey summary — {e(rec['source']['name'])}</h1>
<div class="lim">Created {e(rec['created'].replace('T', ' '))} by MinePlan Earth ({e(rec['survey_version'])}). Project {e(Path(rec['project']).name)}.</div>
{warn}{user}
<h2>Totals</h2>
<table class="meta"><tr><td>Accepted features</td><td>{o['features']} ({o['polygons']} polygons, {o['lines']} lines, {o['points']} points)</td></tr>
<tr><td>Total</td><td>{e(tot(o))}</td></tr>
<tr><td>Not included</td><td>{c['draft']} draft, {c['rejected']} rejected (not reviewed or refused)</td></tr>
<tr><td>Units</td><td>{e(rec['units'])}</td></tr></table>
<h2>By category</h2>
<table><tr><th>Category</th><th>Features</th><th>Polygons / lines / points</th><th>Total</th></tr>{cat_rows}</table>
<h2>Map</h2>
<img class="map" alt="map of the accepted features" src="data:image/png;base64,{img64}">
<div class="lim">{e(rec['map']['note'])} Colours as in the category table; outlined holes are not counted in areas.</div>
<h2>Features</h2>
<table><tr><th>Name</th><th>Kind</th><th>Category</th><th>Size</th><th>Position (lat, lon)</th><th>Made by</th><th>Reviewed</th></tr>{''.join(feat_rows)}</table>
<h2>Source and positioning</h2>
<table class="meta"><tr><td>Image</td><td>{e(rec['source']['name'])} — {rec['source']['width']:,} × {rec['source']['height']:,} px, identity {e(rec['source']['fingerprint'][-16:])}</td></tr>
<tr><td>Positioning</td><td>{e(pos['origin'])}</td></tr><tr><td>CRS</td><td>{e(pos['crs'] or 'none')}</td></tr></table>
<h2>Limits</h2><p class="lim">{e(DISCLAIMER)} Areas (holes excluded) and lengths are geodesic on the WGS 84 ellipsoid, perimeters are of the outer
boundary; the CSV also gives planar
values in the positioning grid where it is in metres. The full record is in the JSON file beside this report.</p>
</body></html>
"""


__all__ = ["build", "quantities", "map_picture", "made_by"]
