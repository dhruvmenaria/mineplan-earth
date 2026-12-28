"""The mine's books beside the survey (survey.books) as a PDF, and as rows for a spreadsheet."""
from __future__ import annotations

from survey import books as B
from survey import register as G
from survey.drawings import INK, MUTED, NOT_STATED
from survey.planreport import DUMPED, MINERAL, SIDE, Flow, _Page, _wide, bind, n, one_line
from survey.registersheet import SMALL, WAIT, _signed, _sure, _ticks

SURVEY, BOOKS = MINERAL, DUMPED                 # blue and orange: the first two colours of the plan report


def _word(res):
    """What the books hold, as a noun."""
    return "despatched" if res["set"]["basis"] == B.DESPATCHES else "produced"


def _verdict(r, limit):
    far = B.over(r, limit)
    return "" if far is None else "MORE" if far else "within"


# ------------------------------------------------------------------------------------------------ the pages
def _result(f, res):
    f.title("1  The result", 45)
    s, done = res["set"], [r for r in res["rows"] if r["diff_t"] is not None]
    if not done:
        f.text("Nothing could be compared. The reasons stand under Points to check.")
        return
    limit = s.get("limit")
    cols = [("Months", 44, "l"), ("Survey t", 25, "r"), ("How sure t", 21, "r"), (f"Books t, {_word(res)}", 27, "r"), ("Books less survey t", 27, "r"), ("%", 18, "r")]
    f.table(cols + ([(f"Limit {limit:g} %", 18, "l")] if limit is not None else []),
            [[r["label"], n(r["due_t"]), _sure(r["sure_t"]), n(r["books_t"]), _signed(r["diff_t"]), B.pct(r["pct"])] + ([_verdict(r, limit)] if limit is not None else [])
             for r in [*done, *([res["total"]] if len(done) > 1 else [])]], total=len(done) > 1)
    f.text("Survey: " + ("the tonnes dug less what the stockpile grew by." if s["basis"] == B.DESPATCHES else "the tonnes dug.") + " How sure: what they move by if the height shift between "
           "two surveys is out; it holds neither the accuracy of the surveys nor of the t/m³. The % is of the survey.", size=7.5, color=MUTED)
    if res["years"]:
        f.need(35)
        f.text("By year, April to March", size=9, bold=True)
        f.table([("Year", 44, "l"), ("Survey t", 25, "r"), (f"Books t, {_word(res)}", 27, "r"), ("Books less survey t", 27, "r"), ("%", 18, "r"), ("Based on", 30, "l")],
                [[r["label"], n(r["due_t"]), n(r["books_t"]), _signed(r["diff_t"]), B.pct(r["pct"]), f"{r['of']} of 12 months"] for r in res["years"]])
        if any(B._year(r["months"][0]) != B._year(r["months"][-1]) for r in done):
            f.text("Spans that run over the end of March are in the table above but in neither year.", size=7.5, color=MUTED)


def _picture(f, res):
    """Two bars for every span of months, as high as the tonnes in one month."""
    done = [r for r in res["rows"] if r["diff_t"] is not None]
    if len(done) < 2:
        return
    f.need(80)
    several = any(len(r["months"]) > 1 for r in done)
    f.text("Survey and books, in tonnes a month", size=9.5, bold=True, gap=0.5)
    if several:
        f.text("Where a span holds more than one month, the height is its average.", size=7.5, color=MUTED)
    ax = f.axes(58)
    ends = [(G.day(f"01-{r['months'][0][5:]}-{r['months'][0][:4]}"), B._next(G.day(f"01-{r['months'][-1][5:]}-{r['months'][-1][:4]}"))) for r in done]
    a, b = ends[0][0].toordinal(), ends[-1][1].toordinal()
    k = ax.get_position().width * 210 / (b - a)
    top = max(max(r["due_t"], r["books_t"]) / len(r["months"]) for r in done)
    low = min(0.0, min(r["due_t"] / len(r["months"]) for r in done))
    room = 0.12 * max(top - low, 1.0)
    ax.set_xlim(a, b)
    ax.set_ylim(low - (room if low < 0 else 0), top + room)
    bare = 0
    for r, (p, q) in zip(done, ends):
        x, w = p.toordinal(), (q - p).days
        for i, (key, colour) in enumerate((("due_t", SURVEY), ("books_t", BOOKS))):
            v, half = r[key] / len(r["months"]), 0.42 * w
            x0 = x + 0.07 * w + i * (half + 0.02 * w)
            ax.bar(x0, v, width=half, align="edge", color=colour, edgecolor="white", linewidth=0.5, zorder=2)
            t = n(v)
            if half * k > _wide(t, SMALL, False) + 0.3:
                ax.text(x0 + half / 2, v + room * 0.2 if v >= 0 else v - room * 0.65, t, fontsize=SMALL, color=INK, ha="center", va="baseline", parse_math=False, zorder=3)
            else:
                bare += 1
    ax.axhline(0, color=INK, lw=0.7, zorder=4)
    for (_p, q), (p, _q) in zip(ends, ends[1:]):
        if (p - q).days * k > _wide("not compared", 6, False) + 1:
            ax.text((p.toordinal() + q.toordinal()) / 2, room * 0.3, "not compared", fontsize=6, color=MUTED, ha="center", va="baseline", parse_math=False)
    ticks = [t for t in _ticks(ends[0][0], ends[-1][1]) if t < ends[-1][1]]
    ax.set_xticks([t.toordinal() + 15 for t in ticks], [f"{t:%b %Y}" for t in ticks])            # the name of a month stands below its middle
    at = SIDE
    for colour, t in ((SURVEY, "survey"), (BOOKS, f"books ({_word(res)})")):
        f.page.box(at, f.y + 0.4, 3, 2.2, fc=colour)
        f.page.put(at + 4.2, f.y + 0.6, t, 6.8)
        at += 4.2 + _wide(t, 6.8, False) + 5
    if bare:
        f.page.put(at, f.y + 0.6, "Figures without room at the bars are in the tables.", 6.3, color=MUTED)
    f.y -= 5


def _way(f, res):
    s = res["set"]
    f.title("2  How the tonnes of the survey come about", 45)
    rows = [r for r in res["rows"] if r["due_t"] is not None]
    if not rows:
        f.text("Not worked out: see Points to check.")
        return
    sent = s["basis"] == B.DESPATCHES
    cols = [("Months", 40, "l"), ("Dug m³", 21, "r"), ("Waste m³", 21, "r"), ("Mineral m³", 21, "r"), (f"Dug t, at {s['density']:g}", 23, "r")]
    cols += [("Stock grew by t", 23, "r"), ("Dug and not in stock t", 25, "r")] if sent else []
    f.table(cols + [("Would agree at t/m³", 22, "r")],
            [[r["label"], n(r["dug_m3"]), n(r["waste_m3"]), n(r["mineral_m3"]), n(r["mined_t"])] + ([_signed(r["stock_t"]), n(r["due_t"])] if sent else [])
             + [WAIT if r["fits"] is None else f"{r['fits']:.2f}"] for r in rows])
    f.text("Volumes in the ground. The last column is the t/m³ at which survey and books would agree: when it is the same every time but not the one that was stated, look at the t/m³ first.",
           size=7.5, color=MUTED)


def _stated(f, res, data):
    s, name = res["set"], lambda k: res["names"].get(s.get(k), "not in the register")
    f.title("3  What was stated by the user", 45)
    rows = [["The pit", name("pit")], ["Weight of the mineral in the ground", f"{s['density']:g} t/m³"], ["The books hold", B.WHAT[s["basis"]]], ["Waste taken off", B.WASTE[s["waste"]]]]
    if s["waste"] == B.DUMP:
        rows += [["The dump", name("dump")], ["Swell factor", f"{s['swell']:g} m³ on the dump for 1 m³ in the ground"]]
    if s["basis"] == B.DESPATCHES:
        rows += [["The stockpile", name("stock") if s["stock"] else "stated: there is none"]] + ([["Weight of the stockpile, loose", f"{s['stock_density']:g} t/m³"]] if s["stock"] else [])
    rows.append(["Difference that is still in order", f"{s['limit']:g} %, stated by the user" if s.get("limit") is not None else NOT_STATED])
    f.table([("Item", 70, "l"), ("Value", 110, "l")], rows)
    f.need(35)
    f.text("The books, as typed", size=9, bold=True)
    typed, by = data["months"], s["waste"] == B.TYPED
    keys = [k for k, _b in B.months(data["lines"])]
    f.table([("Month", 60, "l"), (f"Tonnes {_word(res)}", 40, "r")] + ([("Waste m³ in the ground", 40, "r")] if by else []),
            [[B.month_name(k), "not typed" if (typed.get(k) or {}).get("t") is None else n(typed[k]["t"])]
             + (["not typed" if (typed.get(k) or {}).get("waste_m3") is None else n(typed[k]["waste_m3"])] if by else []) for k in keys])


def text_pages(data):
    """The A4 pages. data: state ({'set', 'months'}), lines (of the register), when, sheet and names (as for survey.planreport), extra (see
    survey.books.findings)."""
    res = B.compare(data["lines"], data["state"])
    G.check_sums(data["lines"])
    data = dict(data, months=data["state"].get("months") or {})
    mine = (data["sheet"].get("mine") or "").strip()
    f = Flow(f"Survey and books   ·   {one_line(mine or NOT_STATED, 120, 7)}", _Page(""))
    f.y += 10
    f.text("The survey beside the books", size=16, bold=True, gap=0.5)
    f.text(f"Tonnes measured between surveys, and tonnes {_word(res)} by the weighbridge   ·   {data['when']}", color=MUTED, gap=3)
    named = [(k, t) for k, t in data["names"] if k != "survey_date"]
    f.table([("Mine", 45, "l"), ("", 135, "l")], [[t, one_line((data["sheet"].get(k) or "").strip() or NOT_STATED, 130, 7.3, lines=2)] for k, t in named])
    f.text(B.headline(res), size=9.5, bold=True, gap=2.5)
    _result(f, res)
    _picture(f, res)
    _way(f, res)
    _stated(f, res, data)
    f.title("4  How to read this", 40)
    for t in ("Only spans with a survey at both ends of whole months are compared, so no volume was divided by days.",
              "A difference does not say who is wrong. It can come from the t/m³, the swell factor, moisture, a stock that is not counted, material weighed in another month than it was dug, "
              "loads that were not weighed, or the surveys.",
              "The figures of the books are as the user typed them. They were not checked against slips or returns.",
              "The monthly return under rule 45 of MCDR 2017 (major minerals) asks for production, despatches and stocks in tonnes. No difference that is allowed was found in that text."):
        f.text("•  " + t, gap=0.8)
    f.title("5  Points to check", 40)
    gone = [t.lower() for k, t in named if not (data["sheet"].get(k) or "").strip()]
    notes = ([f"Not stated for this report: {', '.join(gone)}."] if gone else []) + B.findings(res, data["lines"], data.get("extra") or ())
    f.table([("No.", 9, "l"), ("Point", 121, "l"), ("Decision, name and date", 50, "l")], [[str(i), t, ""] for i, t in enumerate(notes or ["Nothing is open."], 1)], size=7.6, least=9,
            write_in=True)
    return f.pages


def write(out_path, data, tick=None):
    """Writes the PDF; returns (path, one record a page)."""
    from survey.plansheet import _write
    return _write(out_path, bind(text_pages(data), (), "survey and books", ""), tick)


def csv_rows(data):
    """(head, rows) for a spreadsheet. data: as for text_pages."""
    res, typed = B.compare(data["lines"], data["state"]), data["state"].get("months") or {}
    keys = ("dug_m3", "waste_m3", "mineral_m3", "mined_t", "stock_t", "due_t", "sure_t", "books_t", "diff_t", "pct", "fits")
    out = [[what, r["label"], len(r["months"]), *(r[k] for k in keys), r["why"]] for what, rows in (("SPAN", res["rows"]), ("YEAR", res["years"]), ("TOTAL", [res["total"]] if res["total"] else []))
           for r in rows]
    out += [["MONTH TYPED", B.month_name(k), 1, None, v.get("waste_m3"), *[None] * 5, None, v.get("t")] for k, v in sorted(typed.items())]
    out += [["STATED", k, None, None, None, None, None, None, None, None, None, None, None, None, res["names"].get(v, v)] for k, v in res["set"].items() if v not in (None, "")]
    return (["what", "months", "number_of_months", "dug_m3", "waste_m3", "mineral_m3", "dug_t", "stock_grew_t", "survey_t", "sure_t", "books_t", "books_less_survey_t", "percent_of_survey",
             "would_agree_at_t_per_m3", "remark"], out + [["NOTE", t] for t in [B.headline(res), *B.findings(res, data["lines"], data.get("extra") or ())]])


__all__ = ["write", "text_pages", "csv_rows"]
