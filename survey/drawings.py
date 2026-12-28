"""Contour and section drawings as files: DXF, KMZ and true-scale PDF sheets (survey.contours makes the lines).

* contours_dxf: lines at their true level (polyline elevation = RL) in the elevation model's CRS, index contours and
  their level texts on their own layers, a .prj beside it.
* contours_kmz: the same lines for Google Earth, on the ground, named by their level.
* sections_dxf: chainage as X and the true RL as Y, metres 1:1; several sections side by side.
* sections_pdf: one sheet per section at a true scale, the same for lengths and heights. MCDR 2017 rule 31(1) (IBM copy
  updated to 31 January 2026) asks for the names of mine and lease holder, the purpose, true north, the date of
  observation, a scale at least 25 cm long and suitably divided, and a scale of 1:500, 1:1000 or 1:2000. The sheet has a
  place for each of them; what was not stated is printed as NOT STATED. Every sheet is a DRAFT until a Qualified Person
  has checked and signed it.

Each file is written under a temporary name; DXF and KMZ are read back and compared before the rename.
"""
from __future__ import annotations

import math
import os
import re
import time
import zipfile
from pathlib import Path

import numpy as np

from survey.export import _replace_atomic, _with_suffix, xml_text
from survey.raster import SurveyError

SCALES = (500, 1000, 2000)
SHEETS = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}
INK, MUTED, GRID = "#191919", "#666666", "#d9d9d9"
COVER, MINERAL = "#f47230", "#257de0"                 # the reference palette's validated slots 2 and 1
NOT_STATED = "NOT STATED"
YEAR_COLOURS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")   # the palette's order


def year_colours(n):
    """One colour per plan year: the palette's eight in their fixed order; for a longer plan one hue from light to dark,
    because years are an order and hues are never used twice."""
    if n <= len(YEAR_COLOURS):
        return list(YEAR_COLOURS[:n])
    lo, hi = (0xb7, 0xd3, 0xf6), (0x0d, 0x36, 0x6b)
    return ["#" + "".join(f"{round(a + (b - a) * i / (n - 1)):02x}" for a, b in zip(lo, hi)) for i in range(n)]


def nice_step(minimum):
    """The smallest of 1, 2, 5, 10, 20, 50 … (and 0.1, 0.2, 0.5) that is at least `minimum`."""
    e = 10.0 ** math.floor(math.log10(minimum))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= minimum * (1 - 1e-9))


def _tmp(out):
    return out.with_name(f"partial-{os.getpid()}-{out.name}")


def _prj(out, crs_wkt):
    from pyproj import CRS
    p = out.with_suffix(".prj")
    t = _tmp(p)
    t.write_text(CRS.from_wkt(crs_wkt).to_wkt("WKT1_ESRI"), encoding="ascii")
    os.replace(t, p)
    return p


def _new_dxf(note):
    import ezdxf
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"], doc.header["$MEASUREMENT"] = 6, 1
    for k, v in note.items():
        doc.header.custom_vars.append(k, v)
    return doc


def _finish_dxf(doc, out, check):
    import ezdxf
    tmp = _tmp(out)
    try:
        doc.saveas(str(tmp))
        back = ezdxf.readfile(str(tmp))
        if back.audit().has_errors or not check(back.modelspace()):
            raise SurveyError(f"Read-back of {out.name} failed; nothing was written.")
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()


# ---------------------------------------------------------------------------------------------------- contours
def contours_dxf(c, dem, out_path):
    out = _with_suffix(out_path, ".dxf")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = _new_dxf({"MINEPLAN_CRS": dem.crs_label, "MINEPLAN_SOURCE": dem.name,
                    "MINEPLAN_HEIGHTS": f"{dem.kind}; height reference {dem.datum or NOT_STATED}",
                    "MINEPLAN_NOTE": f"Contours every {c['interval']:g} m, ground smoothed {c['smooth_m']:g} m. DRAFT."})
    for name, colour in (("MP_CONTOUR", 34), ("MP_CONTOUR_INDEX", 30), ("MP_CONTOUR_TEXT", 30)):
        doc.layers.add(name, color=colour)
    msp = doc.modelspace()
    for q in c["lines"]:
        pts = q["coords"][:-1] if q["closed"] else q["coords"]
        msp.add_lwpolyline(pts, format="xy", close=q["closed"], dxfattribs={
            "layer": "MP_CONTOUR_INDEX" if q["index"] else "MP_CONTOUR", "elevation": q["rl"]})
        if q["index"]:
            for x, y, a in _label_places(q["coords"]):
                t = msp.add_text(f"{q['rl']:g}", height=1.5, rotation=a, dxfattribs={"layer": "MP_CONTOUR_TEXT"})
                t.set_placement((x, y, q["rl"]))

    def check(msp2):
        got = list(msp2.query("LWPOLYLINE"))
        return len(got) == len(c["lines"]) and all(
            abs(e.dxf.elevation - q["rl"]) < 1e-9 and e.closed == q["closed"]
            and np.allclose(np.array(e.get_points("xy")), np.array(q["coords"][:-1] if q["closed"] else q["coords"]), atol=1e-6)
            for e, q in zip(got, c["lines"]))
    _finish_dxf(doc, out, check)
    _prj(out, dem.crs_wkt)
    return out


def _label_places(coords, every=150.0):
    """(x, y, readable angle) about every `every` metres of a contour that is long enough for a text."""
    p = np.asarray(coords)
    seg = np.hypot(*np.diff(p, axis=0).T)
    d = np.concatenate([[0], np.cumsum(seg)])
    if d[-1] < 15:
        return
    n = max(1, int(d[-1] // every))
    for k in range(n):
        s = d[-1] * (k + 0.5) / n
        i = min(int(np.searchsorted(d, s, "right")) - 1, len(seg) - 1)
        a = p[i] + (p[i + 1] - p[i]) * ((s - d[i]) / seg[i] if seg[i] else 0)
        ang = math.degrees(math.atan2(*(p[i + 1] - p[i])[::-1]))
        yield float(a[0]), float(a[1]), (ang + 90) % 180 - 90


def contours_kmz(c, dem, out_path):
    from pyproj import CRS, Transformer
    from survey.overlay import read_kml
    out = _with_suffix(out_path, ".kmz")
    out.parent.mkdir(parents=True, exist_ok=True)
    tr = Transformer.from_crs(CRS.from_wkt(dem.crs_wkt), 4326, always_xy=True)
    note = (f"From {dem.name} ({dem.kind}). Levels in the file's height reference: {dem.datum or NOT_STATED}. Every "
            f"{c['interval']:g} m; ground smoothed {c['smooth_m']:g} m. DRAFT, for viewing.")
    parts = ['<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
             f"<name>Contours {c['interval']:g} m</name><description>{xml_text(note)}</description>",
             '<Style id="i"><LineStyle><color>ff3072f4</color><width>2.5</width></LineStyle></Style>',
             '<Style id="n"><LineStyle><color>cc3072f4</color><width>1.2</width></LineStyle></Style>']
    for title, index in (("Index contours", True), ("Contours", False)):
        group = [q for q in c["lines"] if q["index"] == index]
        if not group:
            continue
        parts.append(f"<Folder><name>{title}</name>")
        for q in group:
            lon, lat = tr.transform(*np.asarray(q["coords"]).T)
            xy = " ".join(f"{a:.9f},{b:.9f}" for a, b in zip(lon, lat))
            parts.append(f"<Placemark><name>RL {q['rl']:g}</name><styleUrl>#{'i' if index else 'n'}</styleUrl><LineString>"
                         f"<tessellate>1</tessellate><coordinates>{xy}</coordinates></LineString></Placemark>")
        parts.append("</Folder>")
    parts.append("</Document></kml>")
    tmp = _tmp(out)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", "".join(parts))
        got, _rep = read_kml(tmp)
        if sorted(f["name"] for f in got) != sorted(f"RL {q['rl']:g}" for q in c["lines"]):
            raise SurveyError(f"Read-back of {out.name} failed; nothing was written.")
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    return out


# --------------------------------------------------------------------------------------------------- year plan
YEAR_ACI = (1, 30, 2, 3, 4, 5, 6, 140, 34, 94, 170, 200)


def plan_dxf(years, limit, dump, dem, out_path, title, road=None, fills=(), dumps=()):
    """The year-wise draft: every year on its own layer, each bench floor as closed polylines at its level; the pit limit
    and the dump area. years: [(name, [{'what', 'rl', 'geom'}])] (survey.yearplan.year_shapes); road: yearplan.road_shape, its centre line
    in 3D; fills: [(name, yearplan.fill_shapes)], the outline of the waste filled back by each year's end at the level of its top;
    dumps: [(name, wastedump.dump_shapes, wastedump.dump_foot)], the flat parts of the dump at each year's end at their level and its foot in 3D."""
    out = _with_suffix(out_path, ".dxf")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = _new_dxf({"MINEPLAN_CRS": dem.crs_label, "MINEPLAN_SOURCE": dem.name, "MINEPLAN_NOTE": f"{title}. DRAFT, not a mine plan.",
                    "MINEPLAN_HEIGHTS": f"{dem.kind}; height reference {dem.datum or NOT_STATED}"})
    msp, want = doc.modelspace(), 0
    for name, colour, g in (("MP_PIT_LIMIT", 7, limit), ("MP_DUMP_AREA", 8, dump)):
        doc.layers.add(name, color=colour)
        if g is not None:
            msp.add_lwpolyline(list(g.exterior.coords)[:-1], close=True, dxfattribs={"layer": name})
            want += 1
    for i, (year, shapes) in enumerate(years):
        layer = "MP_PLAN_" + re.sub(r"[^0-9A-Za-z-]+", "_", year)
        colour = YEAR_ACI[i % len(YEAR_ACI)]
        for suffix in ("", "_COVER", "_TEXT"):
            doc.layers.add(layer + suffix, color=colour)
        for q in shapes:
            on = layer if q["what"] != "cover" else layer + "_COVER"
            for ring in (q["geom"].exterior, *q["geom"].interiors):
                msp.add_lwpolyline(list(ring.coords)[:-1], close=True, dxfattribs={"layer": on, "elevation": q["rl"] or 0.0})
                want += 1
            if q["geom"].area >= 60:
                p = q["geom"].representative_point()
                msp.add_text(f"{year} RL {q['rl']:g}" if q["rl"] is not None else f"{year} {'haul road' if q['what'] == 'road' else 'cover'}",
                             height=1.5, dxfattribs={"layer": layer + "_TEXT"}).set_placement((p.x, p.y))
    for year, shapes in fills:
        layer = "MP_FILL_" + re.sub(r"[^0-9A-Za-z-]+", "_", year)
        if shapes:
            doc.layers.add(layer, color=33)
        for q in shapes:
            for ring in (q["geom"].exterior, *q["geom"].interiors):
                msp.add_lwpolyline(list(ring.coords)[:-1], close=True, dxfattribs={"layer": layer, "elevation": q["rl"]})
                want += 1
    feet = 0
    for year, shapes, foot in dumps:
        layer = "MP_DUMP_" + re.sub(r"[^0-9A-Za-z-]+", "_", year)
        if foot:
            doc.layers.add(layer, color=32)
            doc.layers.add(layer + "_FOOT", color=34)
        for q in shapes:
            for ring in (q["geom"].exterior, *q["geom"].interiors) if q["what"] == "flat" else ():
                msp.add_lwpolyline(list(ring.coords)[:-1], close=True, dxfattribs={"layer": layer, "elevation": q["rl"]})
                want += 1
        for ring in foot:
            msp.add_polyline3d(ring[:-1], close=True, dxfattribs={"layer": layer + "_FOOT"})
            feet += 1
    if road is not None:
        doc.layers.add("MP_HAUL_ROAD", color=1)
        doc.layers.add("MP_HAUL_ROAD_EDGE", color=1)
        msp.add_polyline3d(road["line"], dxfattribs={"layer": "MP_HAUL_ROAD"})
        for g in getattr(road["geom"], "geoms", [road["geom"]]):
            msp.add_lwpolyline(list(g.exterior.coords)[:-1], close=True, dxfattribs={"layer": "MP_HAUL_ROAD_EDGE"})
            want += 1
    _finish_dxf(doc, out, lambda m: len(m.query("LWPOLYLINE")) == want and all(e.closed for e in m.query("LWPOLYLINE"))
                and len(m.query("POLYLINE")) == (road is not None) + feet)
    _prj(out, dem.crs_wkt)
    return out


# ---------------------------------------------------------------------------------------------------- sections
def _runs(d, z):
    """Pieces of the ground line between gaps in the data."""
    out, run = [], []
    for a, b in zip(d, z):
        if b is None:
            if len(run) > 1:
                out.append(run)
            run = []
        else:
            run.append((a, b))
    return out + ([run] if len(run) > 1 else [])


def ends(name):
    """The letters at the two ends of a section: 'Section A' → ('A', "A'")."""
    t = re.sub(r"(?i)^\s*(cross[- ]?)?section\b[\s:.-]*", "", name or "").strip()[:12] or "A"
    m = re.fullmatch(r"(\w+)\s*[-–]\s*(\w+['′]?)", t)
    return (m.group(1), m.group(2)) if m else (t, t + "'")


def sections_dxf(secs, dem, out_path):
    out = _with_suffix(out_path, ".dxf")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = _new_dxf({"MINEPLAN_AXES": "X = distance along the section (m), Y = RL (m)", "MINEPLAN_SOURCE": dem.name,
                    "MINEPLAN_HEIGHTS": f"{dem.kind}; height reference {dem.datum or NOT_STATED}", "MINEPLAN_NOTE": "DRAFT"})
    for name, colour in (("MP_SECTION_GROUND", 7), ("MP_SECTION_COVER", 30), ("MP_SECTION_FLOOR", 5), ("MP_SECTION_GRID", 8),
                         ("MP_SECTION_CROSSING", 3), ("MP_SECTION_TEXT", 7)):
        doc.layers.add(name, color=colour)
    msp, x0, want = doc.modelspace(), 0.0, []

    def text(t, x, y, h=1.5, a=0):
        msp.add_text(t[:120], height=h, rotation=a, dxfattribs={"layer": "MP_SECTION_TEXT"}).set_placement((x, y))
    for s in secs:
        (lo, hi), L = _rl_range(s, 0), s["length_m"]
        step = nice_step(max((hi - lo) / 12, 0.5))
        for k in range(math.ceil(lo / step), math.floor(hi / step) + 1):
            msp.add_line((x0, k * step), (x0 + L, k * step), dxfattribs={"layer": "MP_SECTION_GRID"})
            text(f"RL {k * step:g}", x0 - 12, k * step)
        for run in _runs(s["chainage"], s["rl"]):
            pts = [(x0 + a, b) for a, b in run]
            want.append(pts)
            msp.add_lwpolyline(pts, dxfattribs={"layer": "MP_SECTION_GROUND"})
        for c in s["cuts"]:
            d = [x0 + v for v in c["chainage"]]
            msp.add_lwpolyline([(d[0], c["top"][0]), *zip(d, c["bottom"]), (d[-1], c["top"][-1])],
                               dxfattribs={"layer": "MP_SECTION_FLOOR"})
            if c["cover_m2"] > 0:
                msp.add_lwpolyline(list(zip(d, c["mid"])), dxfattribs={"layer": "MP_SECTION_COVER"})
        for i, yr in enumerate(s.get("years", [])):
            layer = "MP_SECTION_" + re.sub(r"[^0-9A-Za-z-]+", "_", yr["year"])
            for suffix in ("", "_COVER", *(f"_{k.upper()}" for k in ("fill", "dump") if any(q["kind"] == k for q in yr["pieces"]))):
                if layer + suffix not in doc.layers:
                    doc.layers.add(layer + suffix, color=YEAR_ACI[i % len(YEAR_ACI)])
            for q in yr["pieces"]:
                d = [x0 + v for v in q["chainage"]]
                msp.add_lwpolyline([*zip(d, q["top"]), *zip(d[::-1], q["bottom"][::-1])], close=True,
                                   dxfattribs={"layer": layer + {"cover": "_COVER", "fill": "_FILL", "dump": "_DUMP"}.get(q["kind"], "")})
        for q in s["crossings"]:
            for m in {q["from"], q["to"]}:
                msp.add_line((x0 + m, lo), (x0 + m, hi + 3), dxfattribs={"layer": "MP_SECTION_CROSSING"})
            text(q["name"], x0 + (q["from"] + q["to"]) / 2, hi + 3.5, a=90)
        a, b = ends(s["name"])
        text(a, x0, hi + 6, 3)
        text(b, x0 + L, hi + 6, 3)
        text(f"{s['name']} - natural scale, lengths and heights in metres - DRAFT", x0, lo - 5, 2)
        x0 += L + 40

    def check(msp2):
        got = [e.get_points("xy") for e in msp2.query('LWPOLYLINE[layer=="MP_SECTION_GROUND"]')]
        return len(got) == len(want) and all(np.allclose(np.array(g), np.array(w), atol=1e-6) for g, w in zip(got, want))
    _finish_dxf(doc, out, check)
    return out


PUT = {"fill": "....", "dump": "xxxx"}                            # hatching of the waste put down


def _rl_range(s, pad):
    lo = min([s["min_rl"]] + [min(c["bottom"]) for c in s["cuts"]]
             + [min(q["bottom"]) for y in s.get("years", []) for q in y["pieces"]])
    hi = max([s["max_rl"]] + [max(q["top"]) for y in s.get("years", []) for q in y["pieces"] if q["kind"] == "dump"])
    step = nice_step(max((hi - lo) / 6, 0.5))
    return math.floor((lo - pad) / step) * step, hi


# the sheet, in millimetres
BORDER, STRIP, BAR, HEAD, AXIS, LABELS, FOOT = 8, 44, 15, 12, 16, 26, 9


def choose_sheet(s, scale=None):
    """(sheet name, scale): the most detailed of the three scales on A4 or A3; a longer section at 1:2000 (or the asked
    scale) on a larger sheet."""
    lo, hi = _rl_range(s, 1)

    def fits(sheet, k):
        w, h = SHEETS[sheet]
        return (s["length_m"] / k * 1000 <= w - 2 * BORDER - AXIS - 8
                and (hi - lo) / k * 1000 <= h - 2 * BORDER - STRIP - BAR - HEAD - LABELS - FOOT)
    if scale is not None and scale not in SCALES:
        raise SurveyError("The scale must be 1:500, 1:1000 or 1:2000.")
    for sheets, scales in ((("A4", "A3"), SCALES), (("A2", "A1", "A0"), (2000,))) if scale is None else ((tuple(SHEETS), (scale,)),):
        for k in scales:
            for sh in sheets:
                if fits(sh, k):
                    return sh, k
    raise SurveyError(f"{s['name']} is too long or too high ({s['length_m']:,.0f} m, RL {lo:.0f} to {hi:.0f}) for an A0 sheet at "
                      f"1:{scale or 2000}. Draw it in shorter pieces.")


def sheet_page(size, title):
    """(figure, page axes in millimetres, text style) of an empty sheet: border, title strip, title and DRAFT note."""
    from matplotlib.figure import Figure
    from matplotlib.patches import Rectangle
    W, H = SHEETS[size]
    fig = Figure(figsize=(W / 25.4, H / 25.4), facecolor="white")
    page = fig.add_axes([0, 0, 1, 1])
    page.set_xlim(0, W)
    page.set_ylim(0, H)
    page.axis("off")
    pt = dict(color=INK, fontsize=8, va="center")
    page.add_patch(Rectangle((BORDER, BORDER), W - 2 * BORDER, H - 2 * BORDER, fill=False, ec=INK, lw=0.8))
    page.plot([BORDER, W - BORDER], [BORDER + STRIP] * 2, color=INK, lw=0.8)
    page.text(BORDER + 4, H - BORDER - HEAD / 2, title, color=INK, fontsize=13, weight="bold", va="center")
    page.text(W - BORDER - 4, H - BORDER - HEAD / 2, "DRAFT — not valid until checked and signed by a Qualified Person", ha="right",
              **dict(pt, color=MUTED))
    return fig, page, pt


def scale_bar(page, pt, W, k):
    """A scale bar 25 cm long, the first part divided (MCDR 2017 rule 31(1)(c))."""
    from matplotlib.patches import Rectangle
    bx, by = (W - 250) / 2, BORDER + STRIP + 5.5
    for i in range(10):
        page.add_patch(Rectangle((bx + 25 * i, by), 25, 1.6, fc=INK if i % 2 == 0 else "white", ec=INK, lw=0.5))
    for i in range(1, 5):
        page.plot([bx + 5 * i] * 2, [by, by + 1.6], color="white", lw=0.6)
    for i in range(0, 11):
        page.text(bx + 25 * i, by - 2.2, f"{25 * i * k / 1000:g}" + (" m" if i == 10 else ""), ha="center", **dict(pt, fontsize=6.5))


def particulars(page, pt, W, sheet, scale_text, dem, notes, columns=1):
    """The title strip: names, purpose, date, scale and heights on the left, notes in the middle, the signing line. Notes that do
    not fit are not dropped silently: the last line says so."""
    import textwrap
    v = lambda key: (sheet.get(key) or "").strip() or NOT_STATED
    rows = [("Name of mine", v("mine")), ("Lease holder", v("holder")), ("Purpose", v("purpose")),
            ("Date of survey", v("survey_date")), ("Scale", scale_text),
            ("Heights", f"{dem.name[:44]} ({dem.kind}); reference {dem.datum or NOT_STATED}" if dem else "none on this sheet")]
    for i, (t, val) in enumerate(rows):
        y = BORDER + STRIP - 5 - 6.2 * i
        page.text(BORDER + 4, y, t, **dict(pt, fontsize=7, color=MUTED))
        page.text(BORDER + 28, y, val[:70], **dict(pt, fontsize=7.5))
    mid = BORDER + 128 if W < 400 else BORDER + 190
    text = [ln for n in notes for ln in textwrap.wrap(n, 62 if W < 400 or columns > 1 else 95)]
    if len(text) > 9 * columns:
        text[9 * columns - 1:] = ["… more notes in the app."]
    for i, n in enumerate(text):
        page.text(mid + 82 * (i // 9), BORDER + STRIP - 5 - 3.7 * (i % 9), n, **dict(pt, fontsize=6.3))
    page.text(BORDER + 4, BORDER + 2.6, f"Drawn {time.strftime('%d-%m-%Y')} by MinePlan Earth.   Checked by: ____________________   "
              "Signature and date: ____________________", **dict(pt, fontsize=6.5, color=MUTED))


def _figure(s, dem, sheet, plan, scale):
    from matplotlib.patches import Rectangle
    size, k = choose_sheet(s, scale)
    W, H = SHEETS[size]
    a, b = ends(s["name"])
    fig, page, pt = sheet_page(size, f"SECTION {a}–{b}")

    # the section itself, at true scale: millimetres of paper = metres / scale × 1000
    lo, hi = _rl_range(s, 1)
    w, h = s["length_m"] / k * 1000, (hi - lo) / k * 1000
    x0 = BORDER + AXIS + (W - 2 * BORDER - AXIS - 8 - w) / 2
    top = H - BORDER - HEAD - LABELS
    top -= 0.35 * max(0.0, top - h - (BORDER + STRIP + BAR + FOOT))          # a low section sits nearer the middle
    y0 = top - h
    ax = fig.add_axes([x0 / W, y0 / H, w / W, h / H])
    ax.set_xlim(0, s["length_m"])
    ax.set_ylim(lo, hi)
    ax.patch.set_alpha(0)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
        ax.spines[side].set_linewidth(0.6)
    ystep, xstep = nice_step(4.5 * k / 1000), nice_step(20 * k / 1000)
    ax.set_yticks(np.arange(math.ceil(lo / ystep), math.floor(hi / ystep) + 1) * ystep)
    ax.set_xticks(np.arange(0, math.floor(s["length_m"] / xstep) + 1) * xstep)
    ax.tick_params(labelsize=7, colors=MUTED, width=0.5, length=2.5)
    ax.yaxis.set_major_formatter(lambda v, _p: f"RL {v:g}")
    ax.grid(axis="y", color=GRID, lw=0.4)
    ax.set_axisbelow(True)
    page.text(x0 + w / 2, y0 - FOOT + 1.5, "distance along the section (m)", ha="center", **dict(pt, fontsize=7, color=MUTED))
    used = set()
    for c in s["cuts"]:
        d = c["chainage"]
        ax.fill_between(d, c["mid"], c["bottom"], color=MINERAL, lw=0, alpha=0.55)
        used.add("mineral")
        if c["cover_m2"] > 0:
            ax.fill_between(d, c["top"], c["mid"], color=COVER, lw=0, alpha=0.75)
            ax.plot(d, c["mid"], color="white", lw=1.4)
            used.add("cover")
        ax.plot([d[0], *d, d[-1]], [c["top"][0], *c["bottom"], c["top"][-1]], color=INK, lw=0.8, ls=(0, (5, 3)))
    years = s.get("years", [])
    fills = [(yr["year"], q) for yr in years for q in yr["pieces"] if q["kind"] == "fill"]

    def seen(q):                                           # the lower edge of what the fill leaves in sight of a dug piece
        low = np.array(q["bottom"])
        for _y, b in fills:
            low = np.maximum(low, np.interp(q["chainage"], b["chainage"], b["top"], left=-np.inf, right=-np.inf))
        return low

    def write_in(q, low, text, wide):                      # where the piece is thick enough over the whole word, near its middle
        d, top, half = np.array(q["chainage"]), np.array(q["top"]), wide / 2 * k / 1000
        best = None
        for i in np.nonzero((d >= d[0] + half) & (d <= d[-1] - half))[0]:
            thick = float((top - low)[abs(d - d[i]) <= half].min())
            score = min(thick, 6 * k / 1000) - abs(i / len(d) - 0.5) * k / 1000
            if thick > 2.6 * k / 1000 and (best is None or score > best[0]):
                best = score, i
        if best:
            i = best[1]
            ax.text(d[i], (top[i] + low[i]) / 2, text, ha="center", va="center", color=INK, fontsize=6)
    for yr, col in zip(years, year_colours(len(years))):
        for q in yr["pieces"]:
            soil = q["kind"] == "cover"
            if q["kind"] in PUT:                           # filled back over the finished floor: dotted; put on the dump: crossed
                ax.fill_between(q["chainage"], q["top"], q["bottom"], facecolor=_mix(col, 0.12), edgecolor=col, hatch=PUT[q["kind"]], lw=0.4)
                continue
            ax.fill_between(q["chainage"], q["top"], q["bottom"], facecolor=_mix(col, 0.35 if soil else 0.75), edgecolor=col if soil else "white",
                            hatch="////" if soil else None, lw=0.0 if soil else 0.5)
        big = max((q for q in yr["pieces"] if q["kind"] == "mineral"), key=lambda q: q["chainage"][-1] - q["chainage"][0], default=None)
        if big:                                            # the year's name on its widest piece
            write_in(big, seen(big), yr["year"], 13)
    for name in dict.fromkeys(y for y, _q in fills):
        q = max((q for y, q in fills if y == name), key=lambda q: q["chainage"][-1] - q["chainage"][0])
        write_in(q, np.array(q["bottom"]), f"filled {name}", 20)
    for yr in years:
        q = max((q for q in yr["pieces"] if q["kind"] == "dump"), key=lambda q: q["chainage"][-1] - q["chainage"][0], default=None)
        if q:
            write_in(q, np.array(q["bottom"]), f"dump {yr['year']}", 20)
    for run in _runs(s["chainage"], s["rl"]):
        ax.plot(*zip(*run), color=INK, lw=1.1, solid_joinstyle="round", clip_on=False)
    placed, omitted = [], 0
    for q in s["crossings"]:                               # one upright name per crossing, none on top of another
        for m in {q["from"], q["to"]}:
            page.plot([x0 + m / k * 1000] * 2, [top, top + 2], color=MUTED, lw=0.5)
        m = x0 + (q["from"] + q["to"]) / 2 / k * 1000
        if any(abs(m - a) < 3.2 for a in placed):
            omitted += 1
            continue
        if q["to"] > q["from"]:
            page.plot([x0 + q["from"] / k * 1000, x0 + q["to"] / k * 1000], [top + 2] * 2, color=MUTED, lw=0.5)
        page.text(m, top + 3, q["name"][:26], rotation=90, ha="center", va="bottom", color=INK, fontsize=6.5)
        placed.append(m)

    # legend, scale bar of 25 cm, title strip, key plan
    ly = BORDER + STRIP + BAR + 1.0
    lx = BORDER + 4
    items = [("line", "measured ground")] + [(n, t) for n, t in (("cover", "cover (soil, overburden)"), ("mineral", "mineral ground dug"))
                                             if n in used] + ([("floor", "floor of the cut")] if s["cuts"] else [])
    if years:
        cols = year_colours(len(years))
        pick = list(range(len(years))) if len(years) <= len(YEAR_COLOURS) else [0, len(years) - 1]
        items += [(cols[i], years[i]["year"] + (" …" if len(pick) == 2 and i == 0 and len(years) > 2 else "")) for i in pick]
        items.append(("hatch", "hatched: cover, dug first"))
        kinds = {q["kind"] for y in years for q in y["pieces"]}
        items += [(k, t) for k, t in (("fill", "dotted: waste filled back"), ("dump", "crossed: waste dump")) if k in kinds]
    marks = dict(PUT, hatch="////")
    for n, t in items:
        if n.startswith("#") or n in marks:
            page.add_patch(Rectangle((lx, ly - 1.3), 7, 2.6, fc="white" if n in marks else _mix(n, 0.75), ec=MUTED if n in marks else "none",
                                     lw=0.4, hatch=marks.get(n)))
        elif n in ("line", "floor"):
            page.plot([lx, lx + 7], [ly] * 2, color=INK, lw=1.1 if n == "line" else 0.8, ls="-" if n == "line" else (0, (5, 3)))
        else:
            page.add_patch(Rectangle((lx, ly - 1.3), 7, 2.6, fc=COVER if n == "cover" else MINERAL, alpha=0.75 if n == "cover" else 0.55))
        page.text(lx + 8.5, ly, t, **dict(pt, fontsize=7))
        lx += 12 + 1.45 * len(t)
    scale_bar(page, pt, W, k)
    bear = (math.degrees(math.atan2(s["end"][0] - s["start"][0], s["end"][1] - s["start"][1])) - plan["north"]) % 360
    notes = [f"{a}: {s['start'][0]:.1f} E, {s['start'][1]:.1f} N", f"{b}: {s['end'][0]:.1f} E, {s['end'][1]:.1f} N ({dem.crs_label.split(' (')[0][:34]})",
             f"Direction {a} to {b}: {bear:.1f}° from true north"]
    notes += s["warnings"] + ([f"{omitted} crossing name(s) left out for space."] if omitted else [])
    particulars(page, pt, W, sheet, f"1:{k}, lengths and heights alike ({size} sheet)", dem, notes)
    _key_plan(fig, W, H, s, plan, a, b)
    return fig, ax, {"sheet": size, "scale": k, "names_left_out": omitted}


def _mix(colour, share):
    """The colour mixed with white: share 1 is the colour itself."""
    v = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(255 - (255 - c) * share):02x}" for c in v)


def _key_plan(fig, W, H, s, plan, a, b):
    side = STRIP - 6
    kp = fig.add_axes([(W - BORDER - side - 3) / W, (BORDER + 3) / H, side / W, side / H])
    kp.set_aspect("equal")
    for poly in plan.get("polygons", []):
        kp.plot(*poly.exterior.xy, color="#9a9a9a", lw=0.5)
    if plan.get("frame") is not None:
        kp.plot(*plan["frame"].exterior.xy, color=MUTED, lw=0.7, ls=(0, (3, 2)))
    kp.plot(*zip(*s["line"]), color=INK, lw=1.4)
    x0, x1 = kp.get_xlim()
    y0, y1 = kp.get_ylim()
    r = max(x1 - x0, y1 - y0) * 0.72                      # room beside the plan for the north arrow
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    kp.set_xlim(cx - r, cx + r)
    kp.set_ylim(cy - r, cy + r)
    for t, (x, y), (ox, oy) in ((a, s["start"], s["end"]), (b, s["end"], s["start"])):       # away from the other end: on a small plan the two meet
        side = abs(x - ox) >= abs(y - oy)
        out = -1 if (x < ox if side else y < oy) else 1
        kp.annotate(t[:12], (x, y), textcoords="offset points", xytext=(3 * out, 0) if side else (0, 3 * out), fontsize=6.5, color=INK, weight="bold",
                    ha=("right" if out < 0 else "left") if side else "center", va="center" if side else "top" if out < 0 else "bottom")
    kp.set_xticks([])
    kp.set_yticks([])
    for sp in kp.spines.values():
        sp.set_linewidth(0.4)
        sp.set_color(MUTED)
    n = math.radians(plan["north"])
    nx, ny = 0.92, 0.82
    kp.annotate("", (nx + 0.13 * math.sin(n), ny + 0.13 * math.cos(n)), (nx, ny), xycoords="axes fraction",
                textcoords="axes fraction", arrowprops=dict(arrowstyle="-|>", color=INK, lw=0.8, mutation_scale=6))
    kp.text(nx, ny - 0.02, "true N", transform=kp.transAxes, fontsize=5, ha="center", va="top", color=INK)
    kp.text(0.03, 0.02, "key plan", transform=kp.transAxes, fontsize=5, color=MUTED)


def sections_pdf(secs, dem, out_path, sheet, plan, scale=None):
    """One sheet per section. sheet: mine, holder, purpose, survey_date; plan: north (degrees of true north in the grid),
    frame and polygons for the key plan. Returns (path, [{'sheet', 'scale', 'names_left_out'}])."""
    from matplotlib import rc_context
    from matplotlib.backends.backend_pdf import PdfPages
    out = _with_suffix(out_path, ".pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp, infos = _tmp(out), []
    try:
        with rc_context({"pdf.fonttype": 42, "font.family": "DejaVu Sans", "text.parse_math": False}), PdfPages(tmp) as pdf:
            for s in secs:
                fig, _ax, info = _figure(s, dem, sheet, plan, scale)
                pdf.savefig(fig)
                infos.append(info)
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    return out, infos


__all__ = ["plan_dxf", "contours_dxf", "contours_kmz", "sections_dxf", "sections_pdf", "choose_sheet", "nice_step", "ends", "SCALES"]
