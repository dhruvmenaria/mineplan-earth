"""The plan report: the year-wise draft (survey.yearplan) as one PDF for the lease holder and the Qualified Person who checks it.

A4 pages with what was stated, the years, the waste, the haul road, the distance checks and the open points, each with room for the
Qualified Person's decision; then the drawings at their true scale (survey.plansheet, survey.drawings).

Nothing is worked out here that the plan does not hold. The figures are added up again before they are printed and the report is
refused when they do not agree. What was not stated is printed as NOT STATED, and what is not in the plan is said on its own page.
It is a draft for checking: not a mining plan, and not a form that any rule prescribes.
"""
from __future__ import annotations

import re
import time
from functools import lru_cache

from survey import accuracy as A
from survey import setbacks as S
from survey.drawings import INK, MUTED, NOT_STATED
from survey.raster import SurveyError

W, H, SIDE, TOP, FOOT = 210, 297, 15, 24, 19            # an upright A4 page and its margins, in millimetres
WIDE = W - 2 * SIDE
RULE, PALE = "#c9c9c9", "#f3f3f3"
MINERAL, FILLED, DUMPED, NO_ROOM = "#257de0", "#00b894", "#f47230", "#6a4ce2"     # the reference palette's colours
OUTLINES = {"pit limit": ("#257de0", "-"), "waste dump": ("#f47230", (0, (5, 2))), "lease boundary": ("#00b894", (0, (7, 2, 1, 2)))}
BOOKS = {
    "MCDR 2017": "Mineral Conservation and Development Rules, 2017: IBM's copy updated to 31 January 2026.",
    "MCR 2016": "Minerals (Other than Atomic and Hydro Carbons Energy Minerals) Concession Rules, 2016: IBM's copy amended up to 30 March 2026.",
    "RMMCR 2017": "Rajasthan Minor Mineral Concession Rules, 2017: the gazette of 1 March 2017. Later amendments were not read."}
NOT_IN_PLAN = ("ground water and drainage; the grade of the mineral and how deep it goes; blasting; the stability of faces, fill and dump; "
               "machines, people and costs; dust, noise and trees; mine closure")


def _day(when):
    """'2026-12-26 10:00:00' as 26-12-2026, the way dates stand on the sheets."""
    return "-".join(reversed(when[:10].split("-")))


def n(v, form="{:,.0f}"):
    return "—" if v is None else form.format(v)


# ------------------------------------------------------------------------------------------------ text on pages
@lru_cache(maxsize=20000)
def _wide(word, size, bold):
    """The width of a word in millimetres."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import text_to_path
    prop = FontProperties(family="DejaVu Sans", size=size, weight="bold" if bold else "normal")
    return text_to_path.get_text_width_height_descent(word, prop, False)[0] * 25.4 / 72


def wrap(text, width, size, bold=False):
    """The lines of a text that is `width` millimetres wide; a word longer than a line is broken."""
    out, space = [], _wide(" ", size, bold)
    for para in str(text).split("\n"):
        line, used = "", 0.0
        for word in para.split():
            while _wide(word, size, bold) > width:
                k, over = 1, len(word)                   # the first k letters fit, `over` letters do not
                while over - k > 1:
                    mid = (k + over) // 2
                    k, over = (mid, over) if _wide(word[:mid], size, bold) <= width else (k, mid)
                if line:
                    out.append(line)
                    line, used = "", 0.0
                out.append(word[:k])
                word = word[k:]
            w = _wide(word, size, bold)
            if line and used + space + w > width:
                out.append(line)
                line, used = word, w
            else:
                line, used = (f"{line} {word}", used + space + w) if line else (word, w)
        out.append(line)
    return out


def one_line(text, width, size, bold=False, lines=1):
    """The text on one line (or a few), cut with '…' when it is longer."""
    got = wrap(text, width, size, bold)
    if len(got) > lines:
        got = got[:lines - 1] + [wrap(" ".join(got[lines - 1:]), width - _wide(" …", size, bold), size, bold)[0] + " …"]
    return "\n".join(got)


class _Page:
    size, k, left_out = "A4", None, 0

    def __init__(self, head):
        from matplotlib.figure import Figure
        self.fig = Figure(figsize=(W / 25.4, H / 25.4), facecolor="white")
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, W)
        self.ax.set_ylim(0, H)
        self.ax.axis("off")
        self.words = []                                  # what is printed on it, in order: for the tests
        if head:
            self.put(SIDE, H - 14, one_line(head, WIDE, 7), 7, color=MUTED)
            self.rule(H - 17)

    def put(self, x, y, text, size=8.5, bold=False, color=INK, ha="left"):
        self.words.append(text)
        self.ax.text(x, y, text, fontsize=size, weight="bold" if bold else "normal", color=color, ha=ha, va="baseline", parse_math=False)

    def rule(self, y, x0=SIDE, x1=W - SIDE, color=RULE, lw=0.5):
        self.ax.plot([x0, x1], [y, y], color=color, lw=lw, solid_capstyle="butt")

    def box(self, x, y, w, h, fc=PALE, ec="none", lw=0.6):
        from matplotlib.patches import Rectangle
        self.ax.add_patch(Rectangle((x, y), w, h, fc=fc, ec=ec, lw=lw, zorder=0.5))

    def foot(self, i, of):
        self.rule(15)
        self.put(SIDE, 11, "DRAFT — not valid until checked and signed by a Qualified Person", 6.5, color=MUTED)
        self.put(W - SIDE, 11, f"page {i} of {of}", 6.5, color=MUTED, ha="right")


class Flow:
    """Writes down the pages from top to bottom and begins a new one when the next piece does not fit."""

    def __init__(self, head, first=None):
        self.head, self.pages, self.marks = head, [], []
        if first is None:
            self.new()
        else:
            self.pages.append(first)
            self.y = H - TOP

    @property
    def page(self):
        return self.pages[-1]

    def new(self):
        self.pages.append(_Page(self.head))
        self.y = H - TOP

    def need(self, h):
        if self.y - h < FOOT:
            self.new()

    def title(self, text, keep=45):
        """A numbered heading; `keep` millimetres must follow it on the same page."""
        if self.y < H - TOP:
            self.y -= 5
        self.need(keep)
        self.marks.append((text, len(self.pages)))
        self.page.put(SIDE, self.y - 5, text, 13, bold=True)
        self.y -= 11

    def text(self, text, size=8.5, bold=False, color=INK, x=SIDE, width=None, gap=2.0):
        step = size * 0.3528 * 1.42
        for line in wrap(text, width or W - SIDE - x, size, bold):
            self.need(step)
            self.y -= step
            self.page.put(x, self.y + step * 0.25, line, size, bold, color)
        self.y -= gap

    def table(self, cols, rows, size=7.3, total=False, strong=(), least=0.0, write_in=False):
        """cols: [(title, width in mm, 'l' | 'r')]. The heads are printed again on every page. total: the last row is the total.
        strong: texts printed bold. least: the least height of a row. write_in: a line before the last column, which is left to write in."""
        k = WIDE / sum(c[1] for c in cols)
        wide, step, pad = [c[1] * k for c in cols], size * 0.3528 * 1.35, 1.3
        xs = [SIDE + sum(wide[:i]) for i in range(len(cols))]

        def row(cells, bold, shade=False):
            lines = [wrap(c, wd - 2 * pad, size, bold or c in strong) for c, wd in zip(cells, wide)]
            lines = [q if len(q) <= 14 else q[:13] + ["…"] for q in lines]
            h = max(least if not bold else 0, max(len(q) for q in lines) * step + 2 * pad)
            return cells, lines, h, bold, shade

        def draw(r):
            cells, lines, h, bold, shade = r
            if shade:
                self.page.box(SIDE, self.y - h, WIDE, h)
            for c, q, x, wd, col in zip(cells, lines, xs, wide, cols):
                for i, line in enumerate(q):
                    right = col[2] == "r"
                    self.page.put(x + (wd - pad if right else pad), self.y - pad - step * (i + 0.78), line, size, bold or c in strong,
                                  ha="right" if right else "left")
            if write_in:
                self.page.ax.plot([xs[-1] - pad] * 2, [self.y, self.y - h], color=RULE, lw=0.5)
            self.y -= h
            self.page.rule(self.y)
        head = row([c[0] for c in cols], True, True)
        body = [row([str(c) for c in r], total and i == len(rows) - 1) for i, r in enumerate(rows)]
        self.need(head[2] + sum(r[2] for r in body[:2]))
        draw(head)
        for i, r in enumerate(body):
            last_two = r[2] + (body[i + 1][2] if total and i == len(body) - 2 else 0)        # a total never stands alone on a page
            if self.y - last_two < FOOT:
                self.new()
                draw(head)
            draw(r)
        self.y -= 3

    def axes(self, h, left=16, below=11):
        """Axes `h` millimetres high over the width of the text, with room for the numbers on the left and below."""
        self.need(h + 4)
        a = self.page.fig.add_axes([(SIDE + left) / W, (self.y - h + below) / H, (WIDE - left - 2) / W, (h - below - 6) / H])
        self.y -= h + 3
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            a.spines[s].set_color(RULE)
        a.tick_params(labelsize=6.5, colors=INK, width=0.4, length=0)
        a.grid(axis="y", color="#e5e5e5", lw=0.5)
        a.set_axisbelow(True)
        a.yaxis.set_major_formatter(lambda v, _i: f"{v:,.0f}")
        return a


# ------------------------------------------------------------------------------------------------ the figures
def check_sums(rec):
    """Add the plan's figures up again; a report is not made from figures that do not agree."""
    rows, total, d = rec["years"], rec["total"], rec["design"]
    near = lambda a, b: abs(a - b) <= 1 + 1e-6 * abs(b)
    bad = [k for k, v in total.items() if v is not None and not near(sum(r.get(k) or 0 for r in rows), v)]
    for r in rows:
        if not near(r["mineral_m3"] * d["density"], r["rom_t"]) or not near(r["rom_t"] * d["recovery_pct"] / 100, r["saleable_t"]):
            bad.append(f"tonnes of {r['year']}")
        loose = _loose(r, d)
        if loose is not None and not near((r.get("backfill_m3") or 0) + r["dump_room_m3"], loose):
            bad.append(f"waste of {r['year']}")
        if r.get("dump_m3") is not None and r["dump_m3"] > r["dump_room_m3"] + 1:
            bad.append(f"dump of {r['year']}")
    if bad:
        raise SurveyError(f"The figures of this plan do not add up ({', '.join(bad)}). Work the plan out again.")


def _loose(r, d):
    """The waste of a year after digging: rejects and cover without the topsoil, times the swell factor."""
    return None if d["swell"] is None else (r["cover_m3"] - r["topsoil_m3"] + r["waste_m3"]) * d["swell"]


def urgent(data):
    """What must be settled before the plan is used at all."""
    rec, c = data["rec"], data["checks"]
    out = [f for f in rec["findings"] if f.startswith("INTERNAL CHECK FAILED")]
    if c:
        close = [r for r in c["rows"] if r["status"] == S.TOO_CLOSE]
        out += [f"The pit limit goes outside the lease boundary: {r['why']}." for r in close if _outside(r)]
        rest = [r["name"] for r in close if not _outside(r)]
        if rest:
            out.append(f"The pit limit is too close to {', '.join(rest[:4])}{f' and {len(rest) - 4} more' if len(rest) > 4 else ''}.")
    else:
        out.append("The distances to roads, buildings, water and the lease boundary have not been checked.")
    if data["dump_out_m2"] > 1:
        out.append(f"{data['dump_out_m2']:,.0f} m² of the dump lies outside the lease boundary.")
    j = data.get("accuracy")
    if j is not None and j["constant"] is not None:
        out.append(f"The elevation file lies about {A.cm(j['constant'], True)} from the points measured on the ground, almost everywhere: every RL is in doubt.")
    elif j is not None and j["verdict"] == A.OUT:
        out.append(f"The elevation file is out by {A.cm(j['total'])} (RMSE), more than the limit of {A.cm(j['limit'])} stated for it.")
    over = _no_room(rec)
    if over > 1:
        out.append(f"{over:,.0f} m³ of waste finds no room on the dump.")
    if rec["max_t"] is not None and any(r["over_limit"] for r in rec["years"]):
        out.append("A year digs more than the yearly limit that was stated.")
    return out


def _outside(r):
    return r["kind"] == S.LEASE and r["gap_m"] < 0


def _no_room(rec):
    return sum(max(0.0, r["dump_room_m3"] - r["dump_m3"]) for r in rec["years"] if r.get("dump_m3") is not None)


def open_points(data):
    """Everything that is still open, in the order of the report: gaps first, then the plan's own findings."""
    rec, c, dem = data["rec"], data["checks"], data["dem"]
    gone = [t.lower() for k, t in data["names"] if not (data["sheet"].get(k) or "").strip()]
    out = [f"Not stated for this report: {', '.join(gone)}."] if gone else []
    if not dem.datum:
        out.append("The height reference of the elevation file is not stated: every RL holds only within that file.")
    j = data.get("accuracy")
    if j is None:
        out.append("The elevation file has not been checked against points measured on the ground: how good its heights are is not known.")
    else:
        out.append(f"Accuracy of the elevation file: {A.line(j)}." + (f" All {len(j['notes'])} notes are in the accuracy report." if len(j["notes"]) > 1 else ""))
    if rec["max_t"] is None:
        out.append("No yearly limit was stated, so the tonnes are not compared with the quantity permitted.")
    if rec["design"]["swell"] is None:
        out.append("No swell factor was stated, so the room the waste needs is not worked out.")
    if not rec.get("dump"):
        out.append("No dump area was chosen: where the waste goes is not shown.")
    if c is None:
        out.append("The distances to roads, buildings, water and the lease boundary are not checked.")
    else:
        for status, what in ((S.TOO_CLOSE, "is TOO CLOSE"), (S.CONFIRM, "is to be confirmed"), (S.NO_RULE, "has no distance in the rules read")):
            out += [f"The pit limit goes outside the lease boundary: {r['why']}." if _outside(r) else f"{r['name']} ({r['kind']}) {what}: {r['why']}."
                    for r in c["rows"] if r["status"] == status]
        out += [w for w in c["warnings"] if not w.startswith("Only the ")]
    if data["dump_out_m2"] > 1:
        out.append(f"{data['dump_out_m2']:,.0f} m² of the dump lies OUTSIDE the lease boundary.")
    return out + [f for f in rec["findings"] if not S.is_plan_note(f) and "of the dump lies OUTSIDE the lease" not in f]      # both checked again above


# ------------------------------------------------------------------------------------------------ the pages
def _stated(f, data):
    f.title("1  What was stated")
    f.text("Every value below was typed by the user for this plan. The app fills in none of them, and none was read from the photo.", color=MUTED)
    for group, rows in data["stated"]:
        f.table([(group, 110, "l"), ("Value", 70, "l")], [[a, b or "not stated"] for a, b in rows])
    f.text("What the plan rests on", bold=True, size=9.5)
    f.table([("Item", 45, "l"), ("Source", 135, "l")], [[a, b or NOT_STATED] for a, b in data["sources"]])


def _years(f, data):
    rec = data["rec"]
    d, t = rec["design"], rec["total"]
    f.title("2  The years", 70)
    f.text(f"The pit is dug from the {rec['start'] if rec['start'] == 'old pit' else rec['start'] + ' side'}. Within its benches it holds "
           f"{rec['holds_t']:,.0f} t ROM; the plan takes {t['rom_t']:,.0f} t of it in {_years_word(rec)}"
           + (f" and leaves {rec['left_t']:,.0f} t." if rec["left_t"] > 1 else "."))
    rows = [[r["year"], n(r["rom_t"]), n(r["saleable_t"]), n(r["mineral_m3"]), n(r["cover_m3"]), n(r["topsoil_m3"]), n(r["stripping"], "{:.2f}"),
             n(r["area_m2"]), n(r["deepest_rl"], "{:g}"), n(r["advance_m"], "{:.1f}")] for r in rec["years"]]
    rows.append(["TOTAL", n(t["rom_t"]), n(t["saleable_t"]), n(t["mineral_m3"]), n(t["cover_m3"]), n(t["topsoil_m3"]),
                 n(t["cover_m3"] / t["rom_t"] if t["rom_t"] else None, "{:.2f}"), "", "", ""])
    f.table([("Year", 18, "l"), ("ROM t", 21, "r"), ("Saleable t", 21, "r"), ("Mineral m³", 19, "r"), ("Cover m³", 18, "r"), ("of which topsoil m³", 18, "r"),
             ("Cover m³ per t ROM", 16, "r"), ("Ground dug m²", 17, "r"), ("Deepest floor RL", 16, "r"), ("Moves out m", 16, "r")], rows, total=True)
    f.text(f"Volumes are measured in the ground, before loosening. ROM = mineral × {d['density']:g} t/m³; saleable = ROM × {d['recovery_pct']:g} %. "
           "'Moves out' is how far the working advances in that year.", size=7.5, color=MUTED)
    f.need(72)
    f.text("ROM dug in each year (t)", bold=True, size=9)
    ax, ys = f.axes(56), [r["rom_t"] for r in rec["years"]]
    _bars(ax, rec["years"], [("ROM", MINERAL, ys)], None)
    if rec["max_t"] is not None:
        line = ax.axhline(rec["max_t"], color=INK, lw=0.9, ls=(0, (5, 3)))
        ax.set_ylim(0, max(max(ys), rec["max_t"]) * 1.08)
        ax.legend([line], [f"yearly limit stated: {rec['max_t']:,.0f} t"], loc="lower right", bbox_to_anchor=(1, 1.0), frameon=False, fontsize=6.5,
                  borderpad=0, handlelength=2.6)


def _bars(ax, years, parts, legend):
    """Bars of one or more parts on top of each other; the totals stand under the years while there is room (they are all in the table)."""
    x, base = range(len(years)), [0.0] * len(years)
    for name, colour, v in parts:
        ax.bar(x, v, 0.62, bottom=base, color=colour, ec="white", lw=1.0, label=name)
        base = [a + b for a, b in zip(base, v)]
    ax.set_ylim(0, max(max(base), 1) * 1.05)
    ax.set_xlim(-0.6, max(len(years), 4) - 0.4)
    few = len(years) <= 12
    ax.set_xticks(list(x), [f"{r['year']}\n{v:,.0f}" if few else r["year"] for r, v in zip(years, base)], rotation=0 if few else 90)
    if legend:
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncols=len(parts), frameon=False, fontsize=6.5, borderpad=0, handlelength=1.2)


def _waste(f, data):
    rec = data["rec"]
    d, rows, dumped = rec["design"], rec["years"], rec.get("dump_spec") and rec["years"][0].get("dump_m3") is not None
    f.title("3  Waste, topsoil and the dump", 60)
    if d["swell"] is None:
        f.text("No swell factor was stated, so only volumes in the ground are known. The room the waste takes when loose is not worked out.")
        f.table([("Year", 30, "l"), ("Rejects m³", 50, "r"), ("Cover without topsoil m³", 50, "r"), ("Topsoil m³", 50, "r")],
                [[r["year"], n(r["waste_m3"]), n(r["cover_m3"] - r["topsoil_m3"]), n(r["topsoil_m3"])] for r in rows]
                + [["TOTAL", *(n(sum(q(r) for r in rows)) for q in (lambda r: r["waste_m3"], lambda r: r["cover_m3"] - r["topsoil_m3"],
                                                                     lambda r: r["topsoil_m3"]))]], total=True)
        return
    filled, over = "backfill_m3" in rows[0], _no_room(rec) > 1
    f.text(f"Rejects and cover without the topsoil, made loose by the swell factor of {d['swell']:g}. Topsoil is stored apart and is not on the dump.")
    cols = [("Year", lambda r: r["year"], 20), ("Rejects, in the ground m³", lambda r: r["waste_m3"], 24),
            ("Cover without topsoil, in the ground m³", lambda r: r["cover_m3"] - r["topsoil_m3"], 28), ("Loose waste m³", lambda r: _loose(r, d), 24)]
    cols += [("Filled back into the pit m³", lambda r: r["backfill_m3"], 24)] * filled
    cols += ([("Put on the dump m³", lambda r: r["dump_m3"], 24)] if dumped else [("Room needed on a dump m³", lambda r: r["dump_room_m3"], 24)])
    cols += [("NO ROOM FOR m³", lambda r: max(0.0, r["dump_room_m3"] - r["dump_m3"]), 20)] * over
    cols += [("Topsoil store, loose m³", lambda r: r["topsoil_room_m3"], 24)]
    f.table([(t, w, "l" if i == 0 else "r") for i, (t, _q, w) in enumerate(cols)],
            [[r["year"], *(n(q(r)) for _t, q, _w in cols[1:])] for r in rows] + [["TOTAL", *(n(sum(q(r) for r in rows)) for _t, q, _w in cols[1:])]], total=True)
    parts = [("filled back into the pit", FILLED, [r["backfill_m3"] for r in rows])] if filled else []
    parts += [("on the dump" if dumped else "room needed on a dump", DUMPED, [r["dump_m3"] if dumped else r["dump_room_m3"] for r in rows])]
    parts += [("no room for it", NO_ROOM, [r["dump_room_m3"] - r["dump_m3"] for r in rows])] if over else []
    f.need(74)
    f.text("Where the loose waste of each year goes (m³)", bold=True, size=9)
    _bars(f.axes(58), rows, parts, len(parts) > 1)
    if dumped:
        s, foot, put = rec["dump_spec"], data["dump_foot"], 0.0
        out = []
        for r in rows:
            put += r["dump_m3"]
            out.append([r["year"], n(put), n(r["dump_rl"], "{:.1f}"), n(None if r["dump_rl"] is None else r["dump_rl"] - foot, "{:.1f}"),
                        n(r["dump_area_m2"]), n(r["dump_ready_m2"])])
        f.need(50)
        f.text("The dump at the end of each year", bold=True, size=9)
        f.table([("Year", 26, "l"), ("On the dump, total m³", 32, "r"), ("Its top RL", 24, "r"), ("Above its lowest foot m", 32, "r"),
                 ("Ground covered m²", 32, "r"), ("Sides and terraces finished m²", 34, "r")], out)
        f.text((f"Terraces {s['lift_m']:g} m high and {s['berm_m']:g} m wide, " if s["lift_m"] is not None else "No terraces, ")
               + f"sides at {s['slope_deg']:g}°, top stated at RL {s['top_rl']:g}. Built to that top the area holds {rec['room']['room_m3']:,.0f} m³.",
               size=7.5, color=MUTED)


def _road(f, data):
    rec, r = data["rec"], data["road"]
    f.title("4  The haul road", 60)
    if r is None:
        f.text("No haul road was stated, so none is designed. A ramp needs room inside the pit and would lower the tonnes of this plan.")
        return
    f.table([("Haul road", 90, "l"), ("Value", 90, "l")], [
        ["Full width, with drain and safety bund", f"{r['width']:g} m"], ["Gradient", f"1 in {r['grade']:g}"],
        ["Tightest turn, on the centre line", f"{r['radius']:g} m"], ["Enters the pit at", str(rec.get("entry_name") or "—")],
        ["Length and way down", f"{r['length_m']:,.0f} m, {r['way']}"], ["Lowest level reached", f"RL {r['line'][-1][2]:.1f}"],
        ["ROM left standing for the road", f"{max(0.0, r['without_t'] - rec['holds_t']):,.0f} t"]])
    f.table([("Year end", 60, "l"), ("Road made down to RL", 60, "r"), ("Length made m", 60, "r")],
            [[y["year"], n(y["road_rl"], "{:.1f}"), n(y["road_m"])] for y in rec["years"]])


def _distances(f, data):
    c = data["checks"]
    f.title("5  Distance checks of the pit limit", 60)
    if c is None:
        f.text("NOT CHECKED. No rules were chosen for the distance checks, so nothing is known here about roads, buildings, water, railways or "
               "the lease boundary.", bold=True)
        return
    f.text(f"Rules chosen by the user: {c['rules']}. Distances are horizontal, from the pit limit to what was drawn on the photo. The dump area "
           "is not checked against these distances.")
    if c["rows"]:
        f.table([("Feature", 28, "l"), ("It is a", 28, "l"), ("Measured m", 17, "r"), ("Rule asks m", 15, "r"), ("Clause", 32, "l"),
                 ("Result", 22, "l"), ("Why", 38, "l")],
                [[r["name"], r["kind"], "outside" if _outside(r) else f"{r['gap_m']:.1f}", n(r["need_m"], "{:g}"),
                  r["clause"] or "—", r["status"], r["why"] or "—"] for r in c["rows"]], strong=(S.TOO_CLOSE,))
    else:
        f.text("No protected feature is drawn and accepted, so there was nothing to measure to.", bold=True)
    for w in c["warnings"]:
        f.text("•  " + w, size=8, gap=0.8)
    f.text("A shorter distance may be allowed in writing by the authority; the app cannot know that. OK here is not an approval.", size=7.5, color=MUTED)


def _open(f, data):
    f.title("6  Open points for the Qualified Person", 60)
    f.text("The last column is for your decision.", color=MUTED)
    f.table([("No.", 9, "l"), ("Point", 121, "l"), ("Decision, name and date", 50, "l")], [[str(i), p, ""] for i, p in enumerate(open_points(data), 1)],
            size=7.6, least=9, write_in=True)
    f.text("Not in this plan", bold=True, size=9)
    f.text(NOT_IN_PLAN[0].upper() + NOT_IN_PLAN[1:] + ".")


def _books(f, data, text):
    named = [b for b in BOOKS if re.search(rf"(?<!\w){b}", text)]
    f.title("7  Rules named in this report", 40)
    for b in named:
        f.text(f"•  {b}: {BOOKS[b]}", gap=0.8)
    if "MCDR 2017" in named:
        f.text("MCDR 2017 does not apply to minor minerals unless the State has extended it to them (its rule 2). "
               + ("The rules chosen here are for a minor mineral, so confirm which of its rules hold." if data["checks"] and data["checks"]["rules"] == S.RAJASTHAN else
                  "Confirm it if the mineral is a minor one."), gap=0.8)
    f.text("Only what is named here was read. The Metalliferous Mines Regulations, 1961, the conditions of the lease and the environmental clearance were "
           "not. Check every rule in its present wording.")


def _cover(data, contents, urgent_):
    """The first page: what it is, the names, the main figures, what must be settled first, the site picture and the contents."""
    rec, sheet, page = data["rec"], data["sheet"], _Page("")
    f = Flow("", page)
    t, last = rec["total"], rec["years"][-1]
    f.y = H - 14
    f.text("Year-wise plan — draft report", size=18, bold=True, gap=0.5)
    f.text(f"Pit limit: {one_line(rec['name'], 80, 8.5)}   ·   worked out {_day(rec['when'])}   ·   report made {time.strftime('%d-%m-%Y')}", color=MUTED, gap=3)
    names = [[t_, (sheet.get(k) or "").strip() or NOT_STATED] for k, t_ in data["names"]] + ([["Middle of the pit limit", data["place"]]] if data["place"] else [])
    f.table([("Mine", 45, "l"), ("", 135, "l")], [[a, one_line(b, 130, 7.3, lines=2)] for a, b in names])      # one page whatever was typed
    f.text(f"This draft digs {t['rom_t']:,.0f} t ROM ({t['saleable_t']:,.0f} t saleable) in {_years_word(rec)}, {rec['years'][0]['year']}"
           + (f" to {last['year']}" if len(rec["years"]) > 1 else "") + f", down to RL {n(min((y['deepest_rl'] for y in rec['years'] if y['deepest_rl'] is not None), default=None), '{:g}')}. "
           + _waste_line(rec), size=9.5, gap=2.5)
    if urgent_:
        y0 = f.y
        f.y -= 1.5
        f.text("To be settled before this plan is used", bold=True, size=9, x=SIDE + 3, width=WIDE - 6, gap=0.6)
        for u in urgent_[:6]:
            f.text(one_line("•  " + u, WIDE - 6, 8.5, lines=2), size=8.5, x=SIDE + 3, width=WIDE - 6, gap=0.4)
        if len(urgent_) > 6:
            f.text(f"•  and {len(urgent_) - 6} more, see part 6.", size=8.5, x=SIDE + 3, width=WIDE - 6, gap=0.4)
        page.box(SIDE, f.y - 1, WIDE, y0 - f.y + 1, fc="#fff4e5", ec="#b35900")
        f.y -= 4
    low = FOOT + 5 + 3.9 * ((len(contents) + 1) // 2) + 6                    # the contents stand at the foot of the page, in two columns
    if data["photo"] is not None and f.y - low > 45:
        _photo(page, data["photo"], SIDE, low + 3, WIDE, f.y - low - 3)
    page.put(SIDE, low - 5, "Contents", 9, bold=True)
    half = (len(contents) + 1) // 2
    for i, (text, no) in enumerate(contents):
        x, y = SIDE + (WIDE / 2 + 3) * (i // half), low - 10 - 3.9 * (i % half)
        page.put(x, y, one_line(text, WIDE / 2 - 14, 7.5), 7.5)
        page.put(x + WIDE / 2 - 3, y, str(no), 7.5, ha="right")
    assert len(f.pages) == 1
    return page


def _years_word(rec):
    return f"{len(rec['years'])} year{'s' * (len(rec['years']) > 1)}"


def _waste_line(rec):
    t = rec["total"]
    if rec["design"]["swell"] is None:
        return "The room for the waste is not worked out."
    out = f"Its loose waste is {sum(_loose(r, rec['design']) for r in rec['years']):,.0f} m³"
    if "backfill_m3" in t:
        out += f", of which {t['backfill_m3']:,.0f} m³ goes back into the pit"
    end = rec["years"][-1].get("dump_rl")
    return out + (f"; the dump reaches RL {end:.1f}." if end is not None else ".")


def _photo(page, photo, x, y, w, h):
    """The site picture with the outlines of the pit limit, the dump and the lease, as large as the room allows."""
    from matplotlib import patheffects
    x0, y0, x1, y1 = photo["box"]
    k = min(w / (x1 - x0), (h - 8) / (y1 - y0))
    pw, ph = (x1 - x0) * k, (y1 - y0) * k
    left, bottom = x + (w - pw) / 2, y + h - ph
    ax = page.fig.add_axes([left / W, bottom / H, pw / W, ph / H])
    if photo["rgba"] is not None:
        ax.imshow(photo["rgba"], extent=(x0, x1, y1, y0), interpolation="antialiased", aspect="auto")
    ax.set_xlim(x0, x1)
    ax.set_ylim(y1, y0)
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_color(RULE)
        s.set_linewidth(0.5)
    halo = [patheffects.Stroke(linewidth=3.2, foreground="white"), patheffects.Normal()]
    for what, g in photo["shapes"]:
        for q in getattr(g, "geoms", [g]):
            for ring in (q.exterior, *q.interiors):
                ax.plot(*ring.xy, color=OUTLINES[what][0], ls=OUTLINES[what][1], lw=1.7, path_effects=halo)
    if photo["m_per_px"]:
        from survey.drawings import nice_step
        m = nice_step(max((x1 - x0) * photo["m_per_px"] / 8, 0.1))
        a, b, at = x0 + 0.03 * (x1 - x0), x0 + 0.03 * (x1 - x0) + m / photo["m_per_px"], y1 - 0.04 * (y1 - y0)
        ax.plot([a, b], [at, at], color=INK, lw=2.4, path_effects=[patheffects.Stroke(linewidth=5, foreground="white"), patheffects.Normal()], solid_capstyle="butt")
        ax.text((a + b) / 2, at - 0.02 * (y1 - y0), f"{m:g} m", ha="center", va="bottom", fontsize=6.5, color=INK, path_effects=halo)
    at = x
    for what in dict.fromkeys(w_ for w_, _g in photo["shapes"]):
        page.ax.plot([at, at + 9], [bottom - 3.4] * 2, color=OUTLINES[what][0], ls=OUTLINES[what][1], lw=1.7)
        page.put(at + 11, bottom - 4.2, what, 6.8)
        at += 14 + _wide(what, 6.8, False) + 5
    page.put(x + w, bottom - 4.2, one_line(photo["note"], x + w - at, 6.3), 6.3, color=MUTED, ha="right")


def site_picture(info, pyramid, georef, shapes, max_side=1500):
    """The part of the photo around the shapes [(one of OUTLINES, polygon in image pixels)], read at a bounded size (never the whole file at
    full size). When it cannot be read that way, only the outlines are shown and the note says so."""
    import numpy as np
    from shapely import union_all
    from shapely.geometry import LineString
    from survey.assist import read_patch
    x0, y0, x1, y1 = union_all([g for _w, g in shapes]).bounds
    m = max(32.0, 0.08 * max(x1 - x0, y1 - y0))
    box = (max(0.0, x0 - m), max(0.0, y0 - m), min(float(info.width), x1 + m), min(float(info.height), y1 + m))
    rgba, note = None, "The photo as taken; its top may not be north."
    try:
        got = read_patch(info, pyramid, box, max_side=max_side)
    except SurveyError as exc:                                       # said on the page: a report must not fail for its picture
        note = f"Outlines only. {str(exc).split('. ')[0][:80]}."
    else:
        q = got[2]
        rgba, box = np.dstack([np.moveaxis(got[0], 0, -1), got[1]]), (q.col_off, q.row_off, q.col_off + q.width, q.row_off + q.height)
    try:
        cy = (box[1] + box[3]) / 2
        per = georef.measure(LineString([(box[0], cy), (box[2], cy)]))["length_m"] / (box[2] - box[0])
    except Exception:
        per = None
    return {"rgba": rgba, "box": box, "shapes": shapes, "m_per_px": per, "note": note}


# ------------------------------------------------------------------------------------------------ the drawings
def drawings(made, rec, ctx, sheet, sections=(), lease=None, scale=None):
    """([(title, maker)] for pages(), [why a drawing is not in the report]). made: the plan with its grids; ctx: survey.session.sheet_inputs
    with pit, dump, limit, dump_geom, name and when; sections: [(name, inputs of survey.session.section_inputs)]; lease: the lease boundary."""
    from survey import contours, drawings as D, plansheet as P, yearplan as Y
    p, info, out, left = made["plan"], made["info"], [], []
    if lease is None:
        left.append("Surface plan of the lease: no lease boundary is marked.")
    else:
        try:
            whole = dict(ctx, area=lease.buffer(10).bounds)
            P.choose(whole["area"])
            whole["contours"], whole["contour_note"] = P.ground_lines(info, whole["area"])
            out.append(("surface plan of the lease", lambda: P.surface_plan(whole, sheet)))
        except SurveyError as exc:
            left.append(f"Surface plan of the lease: {exc}")
    try:
        years = dict(ctx, area=P.year_area(ctx, made["limit"], made["dump"], scale))
        P.choose(years["area"], scale)
        years["contours"], years["contour_note"] = P.ground_lines(info, years["area"], scale=scale)
        out += [("all years" if i is None else f"end of {p['years'][i]['year']}", lambda i=i: P.year_plan(years, sheet, p, i, scale))
                for i in (None, *range(len(p["years"])))]
    except SurveyError as exc:
        left.append(f"Year sheets: {exc}")
    near = made["limit"] if made["dump"] is None else made["limit"].union(made["dump"])
    cut = 0
    for name, (line, feats, cuts, plan) in sections:
        if not line.intersects(near):
            continue
        cut += 1
        try:
            s = contours.section(info, line, name, feats, cuts, lambda *a: Y.section_years(p, *a))
            D.choose_sheet(s, None)
            out.append((f"section {'–'.join(D.ends(name))}", lambda s=s, plan=plan: _section(s, info, sheet, plan)))
        except SurveyError as exc:
            left.append(f"{name}: {exc}")
    if not cut:
        left.append("Sections: no section has been drawn through the pit or the dump.")
    return out, left


def _section(s, info, sheet, plan):
    from types import SimpleNamespace
    from survey.drawings import _figure
    fig, _ax, q = _figure(s, info, sheet, plan, None)
    return SimpleNamespace(fig=fig, size=q["sheet"], k=q["scale"], left_out=q["names_left_out"])


# ------------------------------------------------------------------------------------------------ the file
def pages(data, drawings=()):
    """The page makers of the report, for plansheet._write. drawings: [(title, function giving an object with .fig and the sheet's
    size, scale and count of names left out)]."""
    rec = data["rec"]
    check_sums(rec)
    mine = (data["sheet"].get("mine") or "").strip()
    f = Flow(f"Year-wise plan — draft report   ·   {rec['name']}" + (f"   ·   {mine}" if mine else ""))
    for part in (_stated, _years, _waste, _road, _distances, _open):
        part(f, data)
    _books(f, data, " ".join(w for q in f.pages for w in q.words))
    if data["left_out"]:
        f.need(20)
        f.text("Drawings not in this report", bold=True, size=9)
        for w in data["left_out"]:
            f.text("•  " + w, gap=0.8)
    contents = [(t, i + 1) for t, i in f.marks] + [(f"Drawing: {t}", 2 + len(f.pages) + i) for i, (t, _m) in enumerate(drawings)]
    if len(contents) > 40:                                           # a plan of many years: its year ends as one line
        contents = contents[:7] + [(f"Drawings ({len(drawings)})", 2 + len(f.pages))]
    return bind([_cover(data, contents, urgent(data)), *f.pages], drawings, "plan report", "all points: part 6")


def bind(text, drawings, what, where):
    """The page makers of one PDF for plansheet._write: the finished text pages, then the drawings, all numbered. where: said on each drawing."""
    of = len(text) + len(drawings)
    for i, q in enumerate(text, 1):
        q.foot(i, of)

    def drawn(i, make):
        m = make()
        w, h = (v * 25.4 for v in m.fig.get_size_inches())
        m.fig.text(1 - 8 / w, 3 / h, f"{what} of {time.strftime('%d-%m-%Y')}, page {i} of {of}   ·   {where}   ·   print at 100 % for the scale to hold", fontsize=6,
                   color=MUTED, ha="right", va="baseline", parse_math=False)
        return m
    return [lambda q=q: q for q in text] + [lambda i=i, make=make: drawn(i, make) for i, (_t, make) in enumerate(drawings, 1 + len(text))]


def write(out_path, data, drawings=(), tick=None):
    """Writes the report; returns (path, [{'sheet', 'scale', 'names_left_out'}], number of open points, what must be settled first).

    data: rec (the saved plan), road (its haul road or None), sheet and names (what the sheets print, [(key, label)]), dem, stated
    [(group, [(label, value)])], sources [(label, text)], checks (survey.setbacks.check for the pit limit, or None), dump_foot (RL of the
    dump's lowest foot), dump_out_m2 (dump outside the lease), place (latitude and longitude), photo (site_picture or None), left_out."""
    from survey.plansheet import _write
    path, info = _write(out_path, pages(data, drawings), tick)
    return path, info, len(open_points(data)), urgent(data)


__all__ = ["write", "pages", "bind", "drawings", "site_picture", "open_points", "urgent", "check_sums", "wrap", "Flow"]
