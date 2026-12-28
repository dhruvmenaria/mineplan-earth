"""The comparison of two surveys (survey.compare) as a PDF: A4 pages with the figures, how sure they are and what is open, then the coloured
map at its true scale (red: dug, blue: put down) and, when a plan year was chosen, the pit against the plan. Also the map layers and the CSV rows.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from types import SimpleNamespace

import numpy as np

from survey.compare import AS_PLANNED, BEHIND, DUG, EARLY, NEVER, PUT, doubt
from survey.accuracy import line as accuracy_line
from survey.drawings import INK, MUTED, NOT_STATED
from survey.planreport import Flow, _Page, bind, n
from survey.raster import SurveyError

STEPS = (1.0, 2.0, 5.0)                                   # metres: where the colours change, after the smallest change that counts
REDS, BLUES = ("#f9c9c5", "#f18a80", "#dc3c3d", "#8f1d1e"), ("#cce3fd", "#84b9f3", "#2370cd", "#0f4a96")      # one hue each way, light to dark
PLAN = {BEHIND: ("#f2a600", "////", "planned by then, not dug yet"), EARLY: ("#257de0", "....", "dug early: planned for a later year"),
        NEVER: ("#ec4647", "xxxx", "dug where the plan never digs"), AS_PLANNED: ("#9a9a9a", None, "dug as planned")}
ON_PHOTO = {DUG: "#ff5252", PUT: "#40a9ff", BEHIND + 10: "#ffd600", EARLY + 10: "#00e5ff", NEVER + 10: "#f50057"}
WORD = {DUG: "dug", PUT: "put down"}


def _bands(limit):
    """[(from, to)] in metres of the colour classes."""
    edges = [limit] + [s for s in STEPS if s > limit * 1.5]
    return list(zip(edges, edges[1:] + [None]))


def _say(a, b):
    a = f"{a:.2f}" if a < 1 else f"{a:.2f}".rstrip("0").rstrip(".")       # a limit worked out from the ground has many decimals
    return f"{a} to {b:g} m" if b is not None else f"more than {a} m"


# ------------------------------------------------------------------------------------------------ the text pages
def _figures(f, r):
    f.title("1  Dug and put down, by area", 50)
    f.text("Volumes as they lie: dug ground is measured in the ground, a dump as it stands (loose). Areas may lie inside one another, so they are not "
           "added up. ± is what the volume moves by if the height shift is out as much there as it differs between the pieces of unchanged ground.",
           size=7.5, color=MUTED)
    rows = [[q["name"], n(q["dug_m3"]), n(q["put_m3"]), "±" + n(q["sure_m3"]) if q["sure_m3"] is not None else "not known", n(q["changed_m2"]),
             n(q["deepest_m"] or None, "{:.1f}"), n(q["highest_m"] or None, "{:.1f}")]
            for q in [*r["rows"], *([dict(r["rest"], name="Outside these areas")] if r["rest"] else []), dict(r["whole"], name="All the ground in both files")]]
    f.table([("Area", 56, "l"), ("Dug m³", 22, "r"), ("Put down m³", 22, "r"), ("How sure m³", 22, "r"), ("Changed m²", 20, "r"), ("Deepest cut m", 19, "r"),
             ("Highest rise m", 19, "r")], rows, strong=("All the ground in both files",))
    if r["places"]:
        f.need(35)
        f.text("The largest places", bold=True, size=9)
        f.table([("No.", 9, "l"), ("What", 18, "l"), ("m³", 20, "r"), ("m²", 18, "r"), ("Most, m", 14, "r"), ("E", 22, "r"), ("N", 24, "r"), ("Where", 55, "l")],
                [[str(i), WORD[p["what"]], n(p["m3"]), n(p["m2"]), n(p["most_m"], "{:.1f}"), f"{p['x']:.0f}", f"{p['y']:.0f}", p["where"]]
                 for i, p in enumerate(r["places"], 1)])
        if r["place_count"] > len(r["places"]):
            f.text(f"{r['place_count'] - len(r['places'])} smaller places are in the figures above but not in this list.", size=7.5, color=MUTED)


def _against(f, r, data):
    f.title("2  Against the year-wise plan", 50)
    p = r["plan"]
    if p is None:
        f.text("Not compared: no year of the plan was chosen.")
        return
    f.text(f"The later survey against the pit the plan of {data['plan_when']} asks for at the end of {p['year']}.")
    f.table([(f"Inside the pit limit, to the end of {p['year']}", 80, "l"), ("Planned", 33, "r"), ("Measured", 33, "r"), ("Measured less planned", 34, "r")],
            [[t, n(a), n(b), n(b - a, "{:+,.0f}")] for t, a, b in (
                ("ROM t", p["rom_due_t"], p["rom_done_t"]), ("Cover m³", p["cover_due_m3"], p["cover_done_m3"]), ("Dug in all m³", p["due_m3"], p["done_m3"]))]
            + ([["On the dump m³ (loose)", n(p["dump_due_m3"]), n(data["dump_m3"]), n(data["dump_m3"] - p["dump_due_m3"], "{:+,.0f}")]]
               if p["dump_due_m3"] is not None and data["dump_m3"] is not None else []))
    for w in r["plan_words"]:
        f.text("•  " + w, gap=0.8)


def _surveys(f, r, data):
    f.title("3  The two surveys, and how sure this is", 50)
    a, b = r["earlier"], r["later"]
    f.table([("", 50, "l"), ("Earlier survey", 65, "l"), ("Later survey", 65, "l")], [
        ["Date", a["date"], b["date"]], ["Elevation file", a["name"], b["name"]], ["It is a", a["kind"], b["kind"]],
        ["Height reference", a["datum"] or NOT_STATED, b["datum"] or NOT_STATED],
        ["Checked against measured points", *(accuracy_line(j) for j in data.get("accuracy", (None, None)))]])
    cm = lambda v: "—" if v is None else f"{100 * v:.0f} cm" if v >= 0.0095 else "less than 1 cm"
    part, whole = ("piece", ", each counted once") if r.get("rough") else ("block", " of 10 m")
    how = "typed by the user" if r["typed_limit"] else "from the scatter on the unchanged ground"
    f.table([("How it was compared", 90, "l"), ("Value", 90, "l")], [
        ["Ground marked as unchanged", f"{r['unchanged_m2']:,.0f} m² in {r['blocks']} {part}{'s' * (r['blocks'] != 1)}{whole}" if r["shift_m"] is not None else "NONE"],
        ["Height shift found there and taken out (later − earlier)", "none could be found" if r["shift_m"] is None else f"{r['shift_m']:+.2f} m"],
        ["Scatter of single cells there", cm(r["noise_m"])], [f"Scatter between the {part}s", cm(r["spread_m"])],
        ["Smallest change that counts", f"{r['limit_m']:.2f} m, {how}"],
        *([["Left out: water and vegetation drawn on the map", f"{r['left_out']['m2']:,.0f} m²"]] if r.get("left_out") else []),
        ["If one survey is 10 cm out at the working, the volumes move by", f"about {0.1 * r['whole']['changed_m2']:,.0f} m³ in all"], ["Cells", f"{r['cell_m']:.2f} m"]])
    if r.get("pieces"):                                     # not in comparisons kept before 28-12-2026
        f.table([("Unchanged ground, piece by piece", 60, "l"), ("Marked m²", 24, "r"), ("Used m²", 24, "r"), ("Height difference there", 38, "r"), ("Scatter of single cells", 34, "r")],
                [[q["name"], n(q["m2"]), n(q["used_m2"]), f"{q['shift_m']:+.2f} m", cm(q["scatter_m"])] for q in r["pieces"]])


def text_pages(data):
    """The A4 pages. data: record (survey.compare.compare), sheet and names (as for survey.planreport), accuracy (results of survey.accuracy.judge for
    the earlier and the later file, None where not checked),
    plan_when, dump_m3 (measured on the plan's dump, or None), left_out."""
    r = data["record"]
    a, b = r["earlier"]["date"], r["later"]["date"]
    f = Flow(f"What changed between {a} and {b}   ·   {(data['sheet'].get('mine') or '').strip() or NOT_STATED}", _Page(""))
    f.y += 10
    f.text(f"What changed between {a} and {b}", size=16, bold=True, gap=0.5)
    f.text(f"Two surveys compared   ·   report made {time.strftime('%d-%m-%Y')}", color=MUTED, gap=3)
    f.table([("Mine", 45, "l"), ("", 135, "l")], [[t, (data["sheet"].get(k) or "").strip() or NOT_STATED] for k, t in data["names"] if k != "survey_date"])
    w, month = r["whole"], r["days"] / 30.44
    f.text(f"In {r['days']:,} days {w['dug_m3']:,.0f} m³ was dug and {w['put_m3']:,.0f} m³ was put down on the {w['area_m2'] / 1e4:,.1f} ha that both files cover"
           + (f": about {w['dug_m3'] / month:,.0f} m³ dug a month." if month >= 1 else "."), size=9.5, gap=2.5)
    if doubt(r):
        f.text(doubt(r), size=9.5, bold=True, gap=2.5)
    _figures(f, r)
    _against(f, r, data)
    _surveys(f, r, data)
    f.title("4  Points to check", 40)
    f.table([("No.", 9, "l"), ("Point", 121, "l"), ("Decision, name and date", 50, "l")], [[str(i), t, ""] for i, t in enumerate(points(data), 1)],
            size=7.6, least=9, write_in=True)
    f.text("What was dug and filled again between the two dates cannot be seen, nor why the ground changed. Volumes are not tonnes unless the density and "
           "the cover are known. The figures are as good as the two surveys; independent checkpoints show how good that is.")
    if data["left_out"]:
        f.text("Not in this report: " + " ".join(data["left_out"]))
    return f.pages


def points(data):
    """What is still open, the names that are missing first."""
    gone = [t.lower() for k, t in data["names"] if k != "survey_date" and not (data["sheet"].get(k) or "").strip()]
    return ([f"Not stated for this report: {', '.join(gone)}."] if gone else []) + data["record"]["notes"]


# ------------------------------------------------------------------------------------------------ the maps
def _colour_grid(change, box):
    """(RGBA picture, its extent) of the changes inside the box."""
    s, (h, w) = change.surf, change.surf.z.shape
    c0, c1 = max(0, int((box[0] - s.x0) / s.dx)), min(w, int((box[2] - s.x0) / s.dx) + 1)
    r0, r1 = max(0, int((s.y0 - box[3]) / s.dy)), min(h, int((s.y0 - box[1]) / s.dy) + 1)
    code, m = change.code[r0:r1, c0:c1], np.abs(np.nan_to_num(change.mean[r0:r1, c0:c1]))
    out = np.zeros((*code.shape, 4), np.uint8)
    out[~change.ok[r0:r1, c0:c1]] = (222, 222, 222, 255)
    for i, (lo, _hi) in enumerate(_bands(change.limit)):
        for what, ramp in ((DUG, REDS), (PUT, BLUES)):
            colour = ramp[i + len(ramp) - len(_bands(change.limit))]
            out[(code == what) & (m >= (lo if i else 0))] = (*(int(colour[j:j + 2], 16) for j in (1, 3, 5)), 255)
    return out, (s.x0 + c0 * s.dx, s.x0 + c1 * s.dx, s.y0 - r1 * s.dy, s.y0 - r0 * s.dy)


def _features(m, ctx):
    from survey.plansheet import _features as draw, _legend
    items = draw(m, ctx, quiet=True)
    m.py -= 26
    m.heading("Legend")
    return lambda: _legend(m, items)


def change_map(ctx, sheet, change, record, scale=None):
    """The coloured map as a sheet. ctx: survey.session.sheet_inputs with 'area' set."""
    from survey.plansheet import _Map
    r = record
    m = _Map(f"WHAT CHANGED, {r['earlier']['date']} TO {r['later']['date']}", ctx["area"], sheet, ctx, scale, None, small=True)
    rgba, extent = _colour_grid(change, m.frame)
    if rgba.size:
        m.ax.imshow(rgba, extent=extent, interpolation="nearest", aspect="auto", zorder=1.2)
        m.ax.set_xlim(m.frame[0], m.frame[2])
        m.ax.set_ylim(m.frame[1], m.frame[3])
    for i, p in enumerate(r["places"], 1):                             # the sign is printed too: colour is not the only way to tell
        if m.frame[0] < p["x"] < m.frame[2] and m.frame[1] < p["y"] < m.frame[3]:
            if not m.name(p["x"], p["y"], f"{i}: {'−' if p['what'] == DUG else '+'}{p['m3']:,.0f} m³", 6):
                m.left_out += 1
    legend = _features(m, ctx)
    shapes = {f["uid"]: f["geom"] for f in ctx["features"]}
    for q in r["rows"]:
        if q["uid"] in shapes:
            m.place(shapes[q["uid"]], q["name"][:28], 6)
    bands = _bands(change.limit)
    for what, ramp, t in ((DUG, REDS, "lower by"), (PUT, BLUES, "higher by")):
        for i, (a, b) in enumerate(bands):
            m.key(f"{t} {_say(a, b)}", ramp[i + len(ramp) - len(bands)], 1)
    m.key("no heights in one of the files" + (", or left out" if r.get("left_out") else ""), "#dedede", 1)
    legend()
    m.heading("Volumes")
    m.table(["Area", "Dug m³", "Put down m³", "± m³"], [[q["name"][:22], n(q["dug_m3"]), n(q["put_m3"]), n(q["sure_m3"])] for q in
                                                        [*r["rows"][:14], dict(r["whole"], name="All, in both files")]], (36, 16, 18, 14))
    m.strip([f"Red: lower than on {r['earlier']['date']}. Blue: higher. Numbers: the places in the report's list.",
             f"Changes of less than {r['limit_m']:.2f} m and places under 10 m² are not shown."] + m.write(r["notes"]))
    m.footnote()
    return m


def plan_map(ctx, sheet, against, record, scale=None):
    """The later survey against the plan's pit at the end of the chosen year."""
    from survey.plansheet import _Map
    p = record["plan"]
    m = _Map(f"PLAN AND SURVEY — END OF {p['year']}", ctx["area"], sheet, ctx, scale, None)
    got = against.shapes()
    for v, g in got:
        m.area(g, PLAN[v][0], 0.35, PLAN[v][1], lw=0.5, z=2.4)
    for v, g in sorted(got, key=lambda q: -q[1].area)[:12]:
        if m.mm(1) ** 2 * g.area > 60:
            m.place(g, {BEHIND: "not dug yet", EARLY: "early", NEVER: "not in the plan", AS_PLANNED: "as planned"}[v], 5.5)
    legend = _features(m, ctx)
    for v, (colour, hatch, t) in PLAN.items():
        m.key(t, colour, 0.35, hatch)
    m.area(ctx["limit"], INK, 0, lw=1.3, z=4)
    m.key("pit limit", INK, 0, line=True, lw=1.3)
    legend()
    m.heading(f"To the end of {p['year']}")
    m.table(["", "Planned", "Measured"], [["ROM t", n(p["rom_due_t"]), n(p["rom_done_t"])], ["Cover m³", n(p["cover_due_m3"]), n(p["cover_done_m3"])],
                                          ["Dug in all m³", n(p["due_m3"]), n(p["done_m3"])]], (30, 24, 24))
    m.strip([f"Survey of {record['later']['date']} against the plan's pit at the end of {p['year']}."] + m.write(record["plan_words"]))
    m.footnote()
    return m


def drawings(ctx, sheet, result, areas, scale=None):
    """([(title, maker)], [why a map is not in the report]). areas: polygons the map should show whole."""
    import shapely
    from survey.plansheet import choose
    c, r, out, left = result["change"], result["record"], [], []
    sheet = dict(sheet, survey_date=f"{r['earlier']['date']} and {r['later']['date']}")
    e, l = r["earlier"], r["later"]
    ctx = dict(ctx, dem=SimpleNamespace(name=f"{e['name'][:21]}, {l['name'][:21]}", kind=e["kind"] if e["kind"] == l["kind"] else f"{e['kind']}, {l['kind']}",
                                        datum=e["datum"] if e["datum"] == l["datum"] else f"{e['datum'] or NOT_STATED}, {l['datum'] or NOT_STATED}"))
    both = shapely.box(*c.bounds)
    places = [shapely.box(*p["box"]) for p in r["places"]]
    near = [q.intersection(both) for q in (*areas, *places) if q.intersects(both)]
    tries = [[shapely.union_all(near).buffer(10).bounds] if near else [], [c.bounds]]
    for box in (q for t in tries for q in t):
        try:
            choose(box, scale, small=True)
        except SurveyError as exc:
            why = str(exc)
            continue
        out.append(("the coloured map", lambda box=box: change_map(dict(ctx, area=box), sheet, c, r, scale)))
        break
    else:
        left.append(f"The coloured map: {why}")
    if result["against"] is not None:
        try:
            box = ctx["limit"].buffer(12).bounds
            choose(box, scale)
            out.append(("the pit against the plan", lambda box=box: plan_map(dict(ctx, area=box), sheet, result["against"], r, scale)))
        except SurveyError as exc:
            left.append(f"The pit against the plan: {exc}")
    return out, left


def write(out_path, data, maps=(), tick=None):
    """Writes the PDF; returns (path, one record a page)."""
    from survey.plansheet import _write
    return _write(out_path, bind(text_pages(data), maps, "comparison", "all points: part 4"), tick)


# ------------------------------------------------------------------------------------------------ map layers and CSV
def layers(result, info, name=""):
    """Overlay records of the places that changed and, when compared, of the differences from the plan."""
    c, r = result["change"], result["record"]
    when, got = f"{r['earlier']['date']} to {r['later']['date']}", c.shapes()
    out = [_layer(info, f"{t} {when}", ON_PHOTO[v], [(f"{'−' if v == DUG else '+'}{p['m3']:,.0f} m³, up to {p['most_m']:.1f} m", g) for p, g in got if p["what"] == v], r)
           for v, t in ((DUG, "Dug"), (PUT, "Put down"))]
    if result["against"] is not None:
        shapes = result["against"].shapes()
        out += [_layer(info, f"Plan {r['plan']['year']}: {t}", ON_PHOTO[v + 10], [(t, g) for q, g in shapes if q == v], r)
                for v, t in ((BEHIND, "not dug yet"), (EARLY, "dug early"), (NEVER, "dug, not in the plan"))]
    return [q for q in out if q]


def _layer(info, name, colour, shapes, r):
    if not shapes:
        return None
    ring = lambda q: [[float(x), float(y)] for x, y in q.coords[:-1]]
    feats = [{"kind": "polygon", "coords": ring(g.exterior), "holes": [ring(h) for h in g.interiors], "name": t, "layer": name, "description": "", "category": "",
              "note": f"{r['earlier']['name']} and {r['later']['name']}", "i": i} for i, (t, g) in enumerate(shapes)]
    key = f"change|{name}|{r['earlier']}|{r['later']}|{r['limit_m']}|{time.time_ns()}"
    return {"id": uuid.uuid4().hex[:10], "name": name, "path": info.path, "format": "CHANGE", "shown": True, "colour": colour,
            "sha256": hashlib.sha256(key.encode()).hexdigest(), "crs": info.crs_wkt, "crs_label": info.crs_label, "features": feats,
            "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "report": {"features": len(feats), "vertices": sum(len(f["coords"]) for f in feats), "kinds": {"polygon": len(feats)}}}


def csv_rows(r):
    """(head, rows) for a spreadsheet: the areas, the places, the plan, and the notes."""
    keys = ["dug_m3", "put_m3", "sure_m3", "all_net_m3", "changed_m2", "area_m2", "missing_m2", "deepest_m", "highest_m"]
    rows = [["AREA", q["name"], *(q[k] for k in keys)] for q in [*r["rows"], *([dict(r["rest"], name="Outside these areas")] if r["rest"] else []),
                                                                 dict(r["whole"], name="All the ground in both files")]]
    rows += [["PLACE", f"{WORD[p['what']]}, {p['where']}, {p['x']:.1f} E {p['y']:.1f} N", *((p["m3"], None) if p["what"] == DUG else (None, p["m3"])), None, None,
              p["m2"], None, None, *((p["most_m"], None) if p["what"] == DUG else (None, p["most_m"]))] for p in r["places"]]
    rows += [["PLAN", f"{k}: {v}"] for k, v in (r["plan"] or {}).items() if v is not None]
    rows += [["VALUE", f"{t} survey: {r[k]['date']}, {r[k]['name']}, {r[k]['kind']}, height reference {r[k]['datum'] or NOT_STATED}"]
             for k, t in (("earlier", "Earlier"), ("later", "Later"))]
    rows += [["VALUE", f"Shift taken out: {'none could be found' if r['shift_m'] is None else format(r['shift_m'], '+.3f') + ' m'}"],
             ["VALUE", f"Smallest change that counts: {r['limit_m']:.3f} m"]]
    rows += [["VALUE", f"Unchanged ground '{q['name']}': {q['used_m2']:.0f} of {q['m2']:.0f} m² used, height difference there {q['shift_m']:+.3f} m"] for q in r.get("pieces") or []]
    return ["what", "name", *keys], rows + [["NOTE", t] for t in [*r["plan_words"], *r["notes"]]]


__all__ = ["write", "text_pages", "drawings", "change_map", "plan_map", "layers", "csv_rows", "points"]
