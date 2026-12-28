"""The accuracy check of an elevation file (survey.accuracy) as a PDF for whoever has to rely on the heights; its map layers and CSV rows."""
from __future__ import annotations

import hashlib
import time
import uuid

import numpy as np

from survey.accuracy import AROUND, CONTROL, ENOUGH, INDEPENDENT, OK, OPEN, areas, beyond, cm, control_points, line
from survey.drawings import INK, MUTED, NOT_STATED
from survey.planreport import FOOT, RULE, SIDE, H, W, WIDE, Flow, _Page, _wide, bind, n, one_line

HIGH, LOW, UNUSED = "#2370cd", "#dc3c3d", "#8a8a8a"                 # the file is too high, too low (as in survey.comparesheet), not counted
ON_PHOTO = {"high": "#40a9ff", "low": "#ff5252", "none": "#ffd600"}
STANDARD = "American Society for Photogrammetry and Remote Sensing, Positional Accuracy Standards for Digital Geospatial Data, Edition 2, Version 2 (2024)"
PROCEDURE = "IBM's Standard Operating Procedure for drone surveys under rule 34A(5) of MCDR 2017, version 2 of March 2023"


def remark(p):
    """What the table says about a point."""
    if p["diff"] is None:
        return p["why"]
    out = ["DOES NOT FIT"] if p["bad"] else []
    if not p["use"]:
        out.append("left out: " + (p["reason"] or "NO REASON GIVEN"))
    out += [t for t in (p["awkward"], p["code"]) if t]
    return ", ".join(out)


# ------------------------------------------------------------------------------------------------ the pages
def _verdict(j):
    if j["stats"] is None:
        return "Nothing can be said: none of the points has a height in the file."
    s = j["stats"]
    out = f"At {j['n']} point{'s' * (j['n'] != 1)} the file is out by {cm(j['total'])} (RMSE), and by {cm(max(abs(s['low']), abs(s['high'])))} at the worst one. "
    if j["verdict"] is None:
        return out + "No limit was stated, so the report does not say whether that is good enough."
    if j["verdict"] == OPEN:
        return out + f"That is within the stated limit of {cm(j['limit'])}, but {j['n']} points are too few to judge the file by."
    if j["verdict"] != OK:
        return out + f"That is MORE than the stated limit of {cm(j['limit'])}."
    return out + f"That is within the stated limit of {cm(j['limit'])}" + (
        "." if j["independent"] and j["upto"] <= j["limit"] else f", but {'with so few points ' if j['n'] < ENOUGH else ''}the true figure may be up to {cm(j['upto'])}." if j["independent"] else
        ", but it is not shown to be an independent check.")


def _result(f, j):
    s, e = j["stats"], j["every"]
    f.title("1  The result", 60)
    if s is None:
        f.text("No figures.")
        return
    f.text("Difference = height in the file less height measured on the ground: + means that the file is too high there.", size=7.5, color=MUTED)
    rows = [["RMSE at the points (root mean square error)", cm(s["rmse"]), cm(e["rmse"]) if e else ""]]
    if j["own"] is not None:
        rows.append([f"RMSE with the points' own error of {cm(j['own'])}", cm(j["total"]), ""])
    rows += [["With so few points the true RMSE may be up to", cm(j["upto"]) if j["upto"] else "not known", ""]] if j["n"] < ENOUGH else []
    rows += [["Mean difference (the same everywhere)", cm(s["mean"], True), cm(e["mean"], True) if e else ""], ["Median difference", cm(s["median"], True), cm(e["median"], True) if e else ""],
             ["Scatter round the mean (standard deviation)", cm(s["sd"]) if s["sd"] is not None else "—", cm(e["sd"]) if e and e["sd"] is not None else ""],
             ["Lowest and highest difference", f"{cm(s['low'], True)} and {cm(s['high'], True)}", f"{cm(e['low'], True)} and {cm(e['high'], True)}" if e else ""],
             ["Points counted", str(s["n"]), str(e["n"]) if e else ""],
             ["Limit stated by the user (RMSE)", cm(j["limit"]) if j["limit"] is not None else "none", ""]]
    cols = [("", 90, "l"), ("Difference", 50, "r")] + ([("With the points left out", 40, "r")] if e else [])
    f.table(cols, [r[:len(cols)] for r in rows], strong=("RMSE at the points (root mean square error)",))


def _picture(f, j, shapes, high=112):
    """Where the points lie and how far the file is out there: ▲ too high, ▼ too low, with the figure where there is room."""
    from matplotlib import patheffects
    from survey.drawings import nice_step
    pts = [p for p in j["points"] if p["diff"] is not None]
    if not pts:
        return
    room = f.y - FOOT - 18
    high = min(high, room) if room >= 80 else high                              # what is left of this page, when that is enough
    f.need(high + 16)
    f.text("Where the points are, and how far the file is out (cm)", bold=True, size=9)
    x, y = [p["x"] for p in pts], [p["y"] for p in pts]
    b = [min(x), min(y), max(x), max(y)]
    for _t, g in shapes:                                                        # an area far away does not make the points small
        q = g.bounds
        if q[0] < b[2] + 400 and q[2] > b[0] - 400 and q[1] < b[3] + 400 and q[3] > b[1] - 400:
            b = [min(b[0], q[0]), min(b[1], q[1]), max(b[2], q[2]), max(b[3], q[3])]
    m = max(6.0, 0.06 * max(b[2] - b[0], b[3] - b[1]))
    b = [b[0] - m, b[1] - m, b[2] + m, b[3] + m]
    k = min(WIDE / (b[2] - b[0]), high / (b[3] - b[1]))                         # millimetres per metre
    w, h = (b[2] - b[0]) * k, (b[3] - b[1]) * k
    left, low = SIDE + (WIDE - w) / 2, f.y - h
    ax = f.page.fig.add_axes([left / W, low / H, w / W, h / H])
    ax.set_xlim(b[0], b[2])
    ax.set_ylim(b[1], b[3])
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_color(RULE)
        s.set_linewidth(0.5)
    halo = [patheffects.Stroke(linewidth=2.4, foreground="white"), patheffects.Normal()]
    marks, taken = [], []

    def write(X, Y, text, size, weight="normal", around=((0, 2.1), (0, -2.9), (2.2, -0.7), (-2.2, -0.7)), must=False):
        """The text beside a place where nothing stands yet; False when there is no room. must: it may stand on the marks of other points."""
        tw, th = _wide(text, size, weight == "bold"), 0.3 * size
        for dx, dy in around:
            cx, cy = (X - b[0]) * k + dx + (tw / 2 if dx > 0 else -tw / 2 if dx < 0 else 0), (Y - b[1]) * k + dy
            box = (cx - tw / 2 - 0.4, cy - 0.3, cx + tw / 2 + 0.4, cy + th)
            if box[0] > 0.5 and box[2] < w - 0.5 and box[1] > 0.5 and box[3] < h - 0.5 and not any(
                    box[0] < q[2] and q[0] < box[2] and box[1] < q[3] and q[1] < box[3] for q in (taken if must else taken + marks)):
                taken.append(box)
                ax.text(b[0] + cx / k, b[1] + cy / k, text, fontsize=size, weight=weight, color=INK, ha="center", va="baseline", path_effects=halo, parse_math=False)
                return True
        return False
    for t, g in shapes:
        for q in getattr(g, "geoms", [g]):
            ax.plot(*q.exterior.xy, color="#9a9a9a", lw=1.0, ls=(0, (7, 2, 1, 2)) if t == "lease boundary" else "-", zorder=1)
    size = j["total"] or 0.05
    for p in pts:
        cx, cy = (p["x"] - b[0]) * k, (p["y"] - b[1]) * k
        marks.append((cx - 1.3, cy - 1.3, cx + 1.3, cy + 1.3))
        big = 26 if abs(p["diff"]) <= size else 48 if abs(p["diff"]) <= 2 * size else 80
        c = UNUSED if not p["use"] else HIGH if p["diff"] > 0 else LOW
        ax.scatter([p["x"]], [p["y"]], s=big, marker="^" if p["diff"] > 0 else "v", color=c, ec="white", lw=0.5, zorder=3)
    bare = 0
    for i, p in enumerate(sorted(pts, key=lambda q: (not q["bad"], -abs(q["diff"])))):       # the ones that matter first: they must not lose their figure
        v = 100 * p["diff"]
        t, look = "0" if abs(v) < 0.05 else (f"{v:+.0f}" if abs(v) >= 9.5 else f"{v:+.1f}").replace("-", "−"), "bold" if p["bad"] else "normal"
        bare += not (write(p["x"], p["y"], t, 6, look) or (i < 12 and write(p["x"], p["y"], t, 6, look, must=True)))
    for t, g in shapes:
        q = g.representative_point()
        if t == "lease boundary":                                               # it is a line: the name stands on it, not in the middle of the site
            q = g.boundary.interpolate(0) if g.boundary.geom_type == "LineString" else q
        write(q.x, q.y, one_line(t, 40, 6), 6, around=((0, 0), (0, 5), (0, -5), (0, 10), (0, -10), (12, 0), (-12, 0)))
    step = nice_step((b[2] - b[0]) / 6)
    f.y = low - 4.4
    bar = step * k
    f.page.ax.plot([W - SIDE - bar, W - SIDE], [f.y + 1, f.y + 1], color=INK, lw=2, solid_capstyle="butt")
    f.page.put(W - SIDE - bar - 2, f.y, f"{step:g} m", 6.5, ha="right")
    at = SIDE
    for mark, colour, t in (("^", HIGH, "file too high"), ("v", LOW, "file too low"), *([("^", UNUSED, "left out")] if j["left"] else [])):
        f.page.ax.scatter([at + 1.5], [f.y + 0.9], s=22, marker=mark, color=colour, lw=0)
        f.page.put(at + 4, f.y, t, 6.8)
        at += 4 + _wide(t, 6.8, False) + 5
    f.y -= 4
    f.page.put(SIDE, f.y, "The larger marks are out by more than once and more than twice the RMSE. Up is grid north."
               + (f" There was no room for {bare} of the figures: see the table." if bare else ""), 6.3, color=MUTED)
    f.y -= 4


def _volumes(f, j, shapes):
    rows = areas(j, shapes)
    f.title("2  What it means for the volumes", 45)
    if not rows:
        f.text("No accepted area is drawn, so nothing is worked out." if j["stats"] else "Not known.")
        return
    s = j["stats"]
    f.table([("Area", 52, "l"), ("Size m²", 28, "r"), (f"If out by the mean of {cm(abs(s['mean']))}, m³", 36, "r"), (f"If out by the RMSE of {cm(j['total'])}, m³", 36, "r"),
             ("Points on it", 18, "r"), ("Share the points surround", 22, "r")],
            [[r["name"], n(r["area_m2"]), "±" + n(r["mean_m3"]), "±" + n(r["rmse_m3"]), str(r["inside"]), f"{100 * r['share']:.0f} %"] for r in rows])
    f.text("This is what a volume moves by when the whole area is out by that much: a cut down to a level, or a comparison with another survey. A heap or a pit measured "
           "from its own edge hardly changes when the file is too high or too low by the same amount everywhere.", size=7.5, color=MUTED)
    far = beyond(rows)
    if far:
        f.text("•  " + far)
    a, b = j["levels"]
    f.text(f"•  The points lie between {a:,.1f} and {b:,.1f} m. Much deeper or higher than that the file was not checked.")


def _points(f, j):
    f.title("3  The points", 45)
    key = lambda p: (p["diff"] is None, not p["bad"], -abs(p["diff"] or 0))
    f.text("The largest differences first.", size=7.5, color=MUTED)
    f.table([("Point", 26, "l"), ("E", 23, "r"), ("N", 25, "r"), ("Measured m", 21, "r"), ("In the file m", 21, "r"), ("Difference", 20, "r"), ("Remark", 44, "l")],
            [[p["name"], f"{p['x']:.2f}", f"{p['y']:.2f}", f"{p['z']:.3f}", "—" if p["file"] is None else f"{p['file']:.3f}", "—" if p["diff"] is None else cm(p["diff"], True),
              remark(p)] for p in sorted(j["points"], key=key)], size=6.8)


def _source(f, j, data):
    f.title("4  What was compared", 45)
    d, t = j["dem"], data["typed"]
    f.table([("Item", 60, "l"), ("Value", 120, "l")], [
        ["Height file", f"{d['name']}, {d['kind']}, cells of {max(d['cell']):.2f} m"], ["Its height reference", d["datum"] or NOT_STATED],
        ["List of points", data["list"]["name"]], ["Coordinate system of the list", data["list"]["crs"]], ["Columns", data["list"]["how"]],
        ["Height reference of the points", (t.get("datum") or "").strip() or NOT_STATED], ["Points and the height file", "Points " + j["role"] if j["role"] in (INDEPENDENT, CONTROL) else NOT_STATED],
        ["How exact the points are", cm(j["own"]) if j["own"] is not None else NOT_STATED]])
    for q in data["list"]["notes"]:
        f.text("•  " + q)


def _asked(f, j, data):
    f.title("5  What the published texts ask for", 60)
    s, lease = j["stats"], data["lease_m2"]
    odd = sum(bool(p["awkward"]) and not p.get("smooth") for p in j["points"] if p["use"])
    limit = j["limit"]
    rows = [["ASPRS 7.14: at least 30 checkpoints, or say that there are fewer", str(j["n"])],
            ["ASPRS 7.13: away from the control points the file was made with", {INDEPENDENT: "stated: NOT used to make the file", CONTROL: "NOT MET: used to make the file"}.get(j["role"], NOT_STATED)],
            [f"ASPRS 7.13: on open ground, flat or evenly sloping, {AROUND:g} m or more from a step", f"{odd} of {j['n']} on steep or uneven ground"],
            ["ASPRS 7.13: points at least twice as exact as the accuracy asked for", NOT_STATED if j["own"] is None or limit is None else "yes" if j["own"] <= limit / 2 else "NO"],
            ["ASPRS 7.2: mean below a quarter of the RMSE asked for", "no limit stated" if limit is None or s is None else "yes" if abs(s["mean"]) <= limit / 4 else f"NO: {cm(s['mean'], True)}"],
            ["ASPRS 7.2: no point out by more than three times the RMSE asked for", "no limit stated" if limit is None or s is None else
             "yes" if max(abs(s["low"]), abs(s["high"])) <= 3 * limit else "NO"],
            ["IBM 6: ground control points, five per sq km of lease (four below one), three of them permanent, error below 5 cm",
             (f"at least {control_points(lease)} for the {lease / 1e4:,.1f} ha drawn as the lease; " if lease else "") + "how many there were is not known here"],
            ["IBM 10: DSM and DTM with cells of 15 cm", f"cells of {100 * max(j['dem']['cell']):.0f} cm"],
            ["IBM 10: an RMSE report with the survey", "whether this one will do is for IBM to say"]]
    f.table([("Asked for", 110, "l"), ("Here", 70, "l")], rows)
    f.text(f"ASPRS: {STANDARD}. IBM: {PROCEDURE}; a later version was not found on 26 December 2026. It names no limit for the error of the heights. It holds for leases under "
           "MCDR 2017; for a minor mineral ask the State department.", size=7.5, color=MUTED)


def text_pages(data):
    """The A4 pages. data: result (survey.accuracy.judge), list {'name', 'crs', 'how', 'notes'}, typed, when, sheet and names (as for
    survey.planreport), shapes [(name, polygon)] in the file's coordinates, lease (polygon or None), lease_m2."""
    j = data["result"]
    mine = (data["sheet"].get("mine") or "").strip()
    f = Flow(f"Accuracy of {one_line(j['dem']['name'], 70, 7)}   ·   {mine or NOT_STATED}", _Page(""))
    f.y += 10
    f.text("How good the heights are", size=16, bold=True, gap=0.5)
    f.text(f"{one_line(j['dem']['name'], 90, 8.5)} checked against points measured on the ground   ·   {data['when']}", color=MUTED, gap=3)
    f.table([("Mine", 45, "l"), ("", 135, "l")], [[t, one_line((data["sheet"].get(k) or "").strip() or NOT_STATED, 130, 7.3, lines=2)] for k, t in data["names"]])
    f.text(_verdict(j), size=9.5, bold=True, gap=2.5)
    _result(f, j)
    _picture(f, j, data["shapes"] + ([("lease boundary", data["lease"])] if data["lease"] is not None else []))
    _volumes(f, j, data["shapes"])
    _points(f, j)
    _source(f, j, data)
    _asked(f, j, data)
    f.title("6  Points to check", 40)
    gone = [t.lower() for k, t in data["names"] if not (data["sheet"].get(k) or "").strip()]
    notes = ([f"Not stated for this report: {', '.join(gone)}."] if gone else []) + j["notes"]
    f.table([("No.", 9, "l"), ("Point", 121, "l"), ("Decision, name and date", 50, "l")], [[str(i), t, ""] for i, t in enumerate(notes or ["Nothing is open."], 1)],
            size=7.6, least=9, write_in=True)
    f.text("Only heights were checked. Whether the file lies in the right place sideways does not show at points on flat ground.")
    return f.pages


def write(out_path, data, tick=None):
    """Writes the PDF; returns (path, one record a page)."""
    from survey.plansheet import _write
    return _write(out_path, bind(text_pages(data), (), "accuracy check", ""), tick)


# ------------------------------------------------------------------------------------------------ map layers and CSV
def layers(j, info, list_name):
    """Overlay records of the points: the file too high, too low, not counted."""
    out, when = [], time.strftime("%d-%m-%Y")
    for key, t, pick in (("high", "Height file too high", lambda p: p["diff"] is not None and p["use"] and p["diff"] > 0),
                         ("low", "Height file too low", lambda p: p["diff"] is not None and p["use"] and p["diff"] <= 0),
                         ("none", "Points not counted", lambda p: p["diff"] is None or not p["use"])):
        pts = [p for p in j["points"] if pick(p)]
        if not pts:
            continue
        name = f"{t} ({when})"
        feats = [{"kind": "point", "coords": [[p["x"], p["y"]]], "holes": [], "name": f"{p['name']}: {'—' if p['diff'] is None else cm(p['diff'], True)}", "layer": name,
                  "description": "", "category": "", "note": remark(p), "i": i} for i, p in enumerate(pts)]
        stamp = f"points|{name}|{list_name}|{info.fingerprint}|{time.time_ns()}"
        out.append({"id": uuid.uuid4().hex[:10], "name": name, "path": info.path, "format": "POINTS", "shown": True, "colour": ON_PHOTO[key],
                    "sha256": hashlib.sha256(stamp.encode()).hexdigest(), "crs": info.crs_wkt, "crs_label": info.crs_label, "features": feats,
                    "added": time.strftime("%Y-%m-%dT%H:%M:%S"), "report": {"features": len(feats), "vertices": len(feats), "kinds": {"point": len(feats)}}})
    return out


def csv_rows(j):
    """(head, rows) for a spreadsheet: the points, the figures and the notes."""
    rows = [["POINT", p["name"], p["x"], p["y"], p["z"], p["file"], p["diff"], "yes" if p["use"] and p["diff"] is not None else "no", remark(p)] for p in j["points"]]
    s = j["stats"]
    if s:
        rows += [["FIGURE", t, None, None, None, None, v] for t, v in (("RMSE", s["rmse"]), ("RMSE with the points' own error", j["total"]), ("Mean", s["mean"]), ("Median", s["median"]),
                                                                       ("Standard deviation", s["sd"]), ("Lowest", s["low"]), ("Highest", s["high"]), ("Limit stated", j["limit"]))]
    rows.append(["FIGURE", line(j)])
    return ["what", "name", "east", "north", "measured_m", "file_m", "difference_m", "counted", "remark"], rows + [["NOTE", t] for t in j["notes"]]


__all__ = ["write", "text_pages", "layers", "csv_rows", "remark"]
