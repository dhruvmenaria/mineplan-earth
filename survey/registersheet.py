"""The quantity register (survey.register) as a PDF, and as rows for a spreadsheet: what was dug and put down by year, month, area and survey."""
from __future__ import annotations

import datetime

from survey import register as G
from survey.drawings import INK, MUTED, NOT_STATED
from survey.planreport import RULE, SIDE, WIDE, Flow, _Page, _wide, bind, n, one_line

DUG, PUT = "#dc3c3d", "#2370cd"                 # as in survey.comparesheet: red went down, blue went up
MOST_AREAS = 12                                 # areas listed by year; all of them are in the CSV
WAIT, SMALL = "—", 5.6                          # nothing to print; the size of the figures at the bars


def _signed(v):
    return WAIT if v is None else "0" if abs(v) < 0.5 else f"{v:+,.0f}".replace("-", "−")


def _sure(v):
    return WAIT if v is None else "±" + n(v)


def _net(r):
    return None if r["dug_m3"] is None else r["put_m3"] - r["dug_m3"]


def _tonnes(r, w):
    return WAIT if w is None or r["dug_m3"] is None else n(r["dug_m3"] * w)


# ------------------------------------------------------------------------------------------------ the picture
def _ticks(a, b):
    """The firsts of months to write below the picture, at most twelve."""
    months = (b.year - a.year) * 12 + b.month - a.month + 1
    step = next(s for s in (1, 2, 3, 6, 12, 24, 60, 120, 600) if months / s <= 12)
    out, y, m = [], a.year, a.month
    while datetime.date(y, m, 1) <= b:
        if (y * 12 + m - 1) % step == 0 and datetime.date(y, m, 1) >= a:
            out.append(datetime.date(y, m, 1))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def _picture(f, lines):
    """Bars as wide as the time between two surveys and as high as the m³ in 30 days, so that the size of a bar is its volume."""
    got = G.rows(lines)
    on, gaps = [r for r in got if not r["gap"] and r["counted"]], [r for r in got if r["gap"]]
    if len(on) < 2:
        return
    f.need(88)
    f.text("How fast it went, between one survey and the next", size=9.5, bold=True, gap=0.5)
    f.text("Up: put down. Down: dug. The height is m³ in 30 days, so the size of a bar is its volume; the figures are the m³ of the whole period.", size=7.5, color=MUTED)
    ax = f.axes(66)
    a, b = on[0]["from"].toordinal(), on[-1]["to"].toordinal()
    mm = ax.get_position().width * 210
    k = mm / (b - a)
    per = lambda r, key: r["figures"][key] / r["days"] * 30
    high, low = (max(max(per(r, key) for r in on), 0.0) for key in ("put_m3", "dug_m3"))
    room = 0.13 * max(high + low, 1.0)
    ax.set_xlim(a, b)
    ax.set_ylim(-low - room, high + room)
    for r in gaps:
        ax.axvspan(r["from"].toordinal(), r["to"].toordinal(), facecolor="#efefef", edgecolor="#bdbdbd", hatch="////", lw=0, zorder=1)
        if r["days"] * k > _wide("not surveyed", 6, False) + 1:
            ax.text((r["from"].toordinal() + r["to"].toordinal()) / 2, high + room * 0.35, "not surveyed", fontsize=6, color=MUTED, ha="center", va="baseline", parse_math=False)
    bare = 0
    for r in on:
        x, w = r["from"].toordinal(), r["days"]
        for key, sign, colour in (("put_m3", 1, PUT), ("dug_m3", -1, DUG)):
            v = per(r, key)
            if v <= 0:
                continue
            ax.bar(x, sign * v, width=w, align="edge", color=colour, edgecolor="white", linewidth=0.8, zorder=2)
            t = n(r["figures"][key])
            if w * k > _wide(t, SMALL, False) + 0.5:
                ax.text(x + w / 2, sign * v + sign * room * (0.18 if sign > 0 else 0.62), t, fontsize=SMALL, color=INK, ha="center", va="baseline", parse_math=False, zorder=3)
            else:
                bare += 1
    ax.axhline(0, color=INK, lw=0.7, zorder=4)
    ax.grid(axis="y", zorder=0)
    ax.yaxis.set_major_formatter(lambda v, _i: f"{abs(v):,.0f}")
    ticks = _ticks(on[0]["from"], on[-1]["to"])
    ax.set_xticks([t.toordinal() for t in ticks], [f"{t:%b %Y}" for t in ticks])
    at = SIDE
    for colour, t in ((PUT, "put down"), (DUG, "dug")):
        f.page.box(at, f.y + 0.4, 3, 2.2, fc=colour)
        f.page.put(at + 4.2, f.y + 0.6, t, 6.8)
        at += 4.2 + _wide(t, 6.8, False) + 5
    if bare:
        f.page.put(at, f.y + 0.6, f"There was no room for {bare} of the figures: see the table of the periods.", 6.3, color=MUTED)
    f.y -= 5


# ------------------------------------------------------------------------------------------------ the pages
def against(plan, got):
    """The rows of the plan's years up to the last one surveyed: planned, dug, and what part of the plan and of the year that is. got: {label: year of by()}."""
    out = []
    for y in sorted(plan):
        if y <= max(got):
            r = got.get(y)
            here = r is not None and r["dug_m3"] is not None
            out.append([y, n(plan[y]), n(r["dug_m3"]) if here else WAIT, f"{100 * r['dug_m3'] / plan[y]:.0f} %" if here and plan[y] > 0 else WAIT,
                        f"{100 * r['days'] / r['of']:.0f} %" if here else "NOT SURVEYED"])
    return out


def _time_table(f, title, got, w):
    cols = [(title, 34, "l"), ("Dug m³", 24, "r"), ("Put down m³", 24, "r"), ("Net m³", 24, "r"), ("How sure m³", 22, "r")] + ([("Dug t", 22, "r")] if w else []) + [("Based on", 44, "l")]
    f.table(cols, [[r["label"], n(r["dug_m3"]), n(r["put_m3"]), _signed(_net(r)), _sure(r["sure_m3"])] + ([_tonnes(r, w)] if w else []) + [G.basis(r)] for r in got], size=7.3)


def _by_time(f, state, data):
    lines, w = state["lines"], G.weight(state, G.SITE)
    f.title("1  By year, April to March", 45)
    _time_table(f, "Year", G.by(lines, unit=G.YEAR), w)
    if data["planned"]:
        plan, pit = data["planned"]["years"], data["planned"]["pit"]
        got = {r["label"]: r for r in G.by(lines, pit, G.YEAR)}
        name = dict(G.names(lines)).get(pit)
        if name and set(got) & set(plan):
            f.need(35)
            f.text(f"Against the year-wise plan of {data['planned']['when']}: {one_line(name, 90, 9, True)}", size=9, bold=True)
            f.table([("Year", 34, "l"), ("The plan digs m³", 32, "r"), ("Dug m³", 30, "r"), ("Dug, of the plan", 30, "r"), ("Days surveyed, of the year", 40, "r")], against(plan, got))
            f.text("Mineral, waste and cover together, as they lie in the ground. A year that is surveyed only in part shows only what was dug in that part. Whether it was dug at the right place does not show here: that is in the comparison of two surveys "
                   "with the plan.", size=7.5, color=MUTED)
    _picture(f, lines)
    f.title("2  By month", 45)
    _time_table(f, "Month", G.by(lines), w)
    f.text(f"A survey within {G.NEAR} days of the first of a month counts as taken on it. \"Divided by days\" is an ESTIMATE: the survey period runs over the end of the month, and the work "
           "is taken as even on every day of it. For measured months, survey at the end of every month.", size=7.5, color=MUTED)


def _by_area(f, state):
    lines, areas = state["lines"], G.names(state["lines"])
    f.title("3  By area", 45)
    why = G.counted(lines)
    on = [q for q in lines if not why[q["id"]]]
    areas = [(k, t) for k, t in areas if G.total(on, k)]
    if not areas:
        f.text("No area was drawn in these comparisons.")
        return
    body, stated = [], False
    for k, t in [*areas, (G.REST, "Outside these areas"), (G.SITE, "All the ground in both files")]:
        s, w = G.total(on, k), G.weight(state, k)
        if s is None:
            continue
        stated = stated or w is not None
        body.append([t, n(s["dug_m3"]), n(s["put_m3"]), _signed(_net(s)), _sure(s["sure_m3"]), _tonnes(s, w) + (f" at {w:g}" if w else ""), f"{s['lines']} of {len(on)}"])
    f.table([("Area", 50, "l"), ("Dug m³", 23, "r"), ("Put down m³", 24, "r"), ("Net m³", 23, "r"), ("How sure m³", 24, "r"), ("Dug t, at t/m³", 30, "r"), ("Periods", 17, "r")], body,
            strong=("All the ground in both files",))
    f.text("Volumes as they lie: dug ground is measured in the ground, a dump as it stands (loose). Areas may lie inside one another, so they are not added up."
           + (" Tonnes are everything dug in the area, waste and cover included, times the t/m³ the user stated." if stated else " No t/m³ was stated, so there are no tonnes."),
           size=7.5, color=MUTED)
    years = G.by(lines, unit=G.YEAR)
    if len(years) > 1:
        f.need(35)
        f.text("Each area by year", size=9, bold=True)
        f.table([("Area", 46, "l"), ("Year", 17, "l"), ("Dug m³", 23, "r"), ("Put down m³", 24, "r"), ("How sure m³", 23, "r"), ("Based on", 47, "l")],
                [[t, r["label"], n(r["dug_m3"]), n(r["put_m3"]), _sure(r["sure_m3"]), G.basis(r)] for k, t in areas[:MOST_AREAS] for r in G.by(lines, k, G.YEAR)])
    if len(areas) > MOST_AREAS and len(years) > 1:
        f.text(f"The {MOST_AREAS} areas with the most moved are listed; the other {len(areas) - MOST_AREAS} are in the CSV.", size=7.5, color=MUTED)


def _periods(f, state):
    f.title("4  Every period between two surveys", 45)
    body = []
    for r in G.rows(state["lines"]):
        if r["gap"]:
            body.append([G.says(r["from"]), G.says(r["to"]), n(r["days"]), "not surveyed", "", "", "", "", ""])
            continue
        q = r["figures"]
        body.append([G.says(r["from"]), G.says(r["to"]), n(r["days"]), n(q["dug_m3"]), n(q["put_m3"]), _signed(_net(q)), _sure(q["sure_m3"])]
                    + ([n(r["sum_dug_m3"]), n(r["sum_put_m3"])] if r["counted"] else ["not added", "not added"]))
    f.table([("From", 21, "l"), ("To", 21, "l"), ("Days", 12, "r"), ("Dug m³", 24, "r"), ("Put down m³", 23, "r"), ("Net m³", 19, "r"), ("How sure m³", 22, "r"), ("Dug so far m³", 23, "r"),
             ("Put down so far", 25, "r")], body, size=6.8, strong=("not surveyed",))


def _surveys(f, state):
    f.title("5  The surveys", 45)
    why, seen = G.counted(state["lines"]), {}
    for q in sorted(state["lines"], key=G.span):
        for v in (q["earlier"], q["later"]):
            old = seen.get((v["date"], v["file"]))
            if old is None or not old[1] or old[1].startswith("NOT CHECKED"):                # what was known last
                seen[(v["date"], v["file"])] = (v, v["checked"])
    f.table([("Date", 21, "l"), ("Elevation file", 52, "l"), ("Kind", 13, "l"), ("Height reference", 30, "l"), ("Checked against points measured on the ground", 64, "l")],
            [[v["date"], v["name"], v["kind"], v["datum"] or NOT_STATED, c or "not known"] for (_d, _f), (v, c) in sorted(seen.items(), key=lambda t: (G.day(t[0][0]), t[1][0]["name"]))], size=6.8)
    on = [q for q in sorted(state["lines"], key=G.span) if not why[q["id"]]]
    shift = lambda q: "none could be found" if q["shift_m"] is None else f"{q['shift_m']:+.2f}".replace("-", "−")
    f.need(35)
    f.text("How the periods that are added up were compared", size=9, bold=True)
    f.table([("Period", 46, "l"), ("Height shift taken out m", 36, "r"), ("Smallest change that counts m", 40, "r"), ("Cells m", 16, "r"), ("Compared on", 24, "l"), ("Project", 38, "l")],
            [[G.period(q), shift(q), f"{q['limit_m']:.2f}", f"{q['cell_m']:.2f}", "-".join(reversed(q["compared"][:10].split("-"))), one_line(q["project"] or "this one", 34, 6.8)] for q in on],
            size=6.8)


def _how(f):
    f.title("6  How this is added up", 40)
    for t in ("Every figure is a copy of a comparison of two surveys, as it was on the day it was kept. Each comparison has its own report.",
              "No day counts twice. Of comparisons whose periods overlap, those are added up that cover the most days, and of equal cover the shorter periods. A long comparison over the "
              "same days as several short ones is the check on their sum.",
              "Dug and put down are what was moved between two surveys. Ground that was dug in one period and filled in the next counts in both. What was dug and filled again between two "
              "surveys is not seen at all, so surveys closer together show more.",
              "The ± of a sum is the sum of the ±. It is what the volumes move by if the height shift is out; it is not the accuracy of the surveys.",
              "These are volumes measured from surveys, not tonnes sold or despatched."):
        f.text("•  " + t, gap=0.8)


def text_pages(data):
    """The A4 pages. data: state (lines and weights of survey.register), when, sheet and names (as for survey.planreport), planned (what survey.register.planned gives)."""
    state = data["state"]
    lines = state["lines"]
    G.check_sums(lines)
    mine = (data["sheet"].get("mine") or "").strip()
    f = Flow(f"Quantity register   ·   {one_line(mine or NOT_STATED, 120, 7)}", _Page(""))
    f.y += 10
    f.text("Quantity register", size=16, bold=True, gap=0.5)
    f.text(f"What was dug and put down, measured between surveys   ·   {data['when']}", color=MUTED, gap=3)
    named = [(k, t) for k, t in data["names"] if k != "survey_date"]                          # this report has many dates of survey
    f.table([("Mine", 45, "l"), ("", 135, "l")], [[t, one_line((data["sheet"].get(k) or "").strip() or NOT_STATED, 130, 7.3, lines=2)] for k, t in named])
    f.text(G.headline(lines), size=9.5, bold=True, gap=2.5)
    _by_time(f, state, data)
    _by_area(f, state)
    _periods(f, state)
    _surveys(f, state)
    _how(f)
    f.title("7  Points to check", 40)
    gone = [t.lower() for k, t in named if not (data["sheet"].get(k) or "").strip()]
    notes = ([f"Not stated for this report: {', '.join(gone)}."] if gone else []) + G.findings(lines)
    f.table([("No.", 9, "l"), ("Point", 121, "l"), ("Decision, name and date", 50, "l")], [[str(i), t, ""] for i, t in enumerate(notes or ["Nothing is open."], 1)], size=7.6, least=9,
            write_in=True)
    return f.pages


def write(out_path, data, tick=None):
    """Writes the PDF; returns (path, one record a page)."""
    from survey.plansheet import _write
    return _write(out_path, bind(text_pages(data), (), "quantity register", ""), tick)


# ------------------------------------------------------------------------------------------------ CSV
def csv_rows(state):
    """(head, rows) for a spreadsheet: every period, month and year, for the whole ground and for every area, and the notes."""
    lines, out = state["lines"], []
    every = [(G.SITE, "All the ground in both files"), *G.names(lines), (G.REST, "Outside these areas")]
    for k, t in every:
        w = G.weight(state, k)
        for r in G.rows(lines, k):
            q = r.get("figures")
            if r["gap"]:
                out.append(["GAP", t, "", G.says(r["from"]), G.says(r["to"]), r["days"], None, None, None, None, None, "", "NOT SURVEYED"])
            elif q:
                out.append(["PERIOD", t, "", G.says(r["from"]), G.says(r["to"]), r["days"], q["dug_m3"], q["put_m3"], _net(q), q["sure_m3"], q["dug_m3"] * w if w else None,
                            "yes" if r["counted"] else "no", r["why"]])
        for unit, what in ((G.MONTH, "MONTH"), (G.YEAR, "YEAR")):
            for r in G.by(lines, k, unit):
                out.append([what, t, r["label"], G.says(r["from"]), G.says(r["to"] - datetime.timedelta(days=1)), r["days"], r["dug_m3"], r["put_m3"], _net(r), r["sure_m3"],
                            r["dug_m3"] * w if w and r["dug_m3"] is not None else None, "", G.basis(r)])
    return (["what", "area", "month_or_year", "from", "to", "days_covered", "dug_m3", "put_down_m3", "net_m3", "sure_m3", "dug_t", "added_up", "remark"],
            out + [["NOTE", t] for t in G.findings(lines)])


__all__ = ["write", "text_pages", "csv_rows"]
