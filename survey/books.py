"""The tonnes in the mine's books (weighbridge) set beside the tonnes that follow from the quantity register (survey.register).

What the survey leads to, for a span of time:

    mineral in the ground (m³) = dug in the pit − waste
    tonnes dug                 = mineral × t/m³ in the ground
    tonnes sent away           = tonnes dug − what the stockpile grew by (m³ × t/m³ loose)

* The books hold either what was produced (weighed out of the pit) or what was despatched (weighed out of the mine). The user says which.
* The waste is what the dump grew by, divided by the swell factor, or is typed for each month, or is stated to be none. Nothing is assumed.
* Books are kept by calendar month and surveys are not. Only spans with a survey at both ends of whole months are compared (survey.register: within
  3 days of the first of a month), so no volume is divided by days here. What lies outside such spans is named.
* A difference has more than one possible cause. The figures say how large it is and whether it is the same every time; they do not say who is wrong.

No published text read for this app names a difference that is allowed. The user may type a limit.
"""
from __future__ import annotations

import calendar
import datetime
import statistics

from survey import register as G
from survey.raster import SurveyError

PRODUCTION, DESPATCHES = "production", "despatches"
DUMP, TYPED, NONE = "dump", "typed", "none"
WHAT = {PRODUCTION: "production: weighed out of the pit", DESPATCHES: "despatches: weighed out of the mine"}
WASTE = {DUMP: "what the dump grew by", TYPED: "typed for each month", NONE: "none: all that is dug is mineral"}
MAX_T = 1e9


def ident(d):
    """The key of a month: '2026-04'."""
    return f"{d:%Y-%m}"


def month_name(k):
    y, m = (int(v) for v in k.split("-"))
    return f"{calendar.month_name[m]} {y}"


def _next(d):
    return (d.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)


def _months(a, b):
    out = []
    while a < b:
        out.append(ident(a))
        a = _next(a)
    return out


def span_name(months):
    """'April 2026', 'May to July 2026' or 'November 2025 to January 2026'."""
    a, b = month_name(months[0]), month_name(months[-1])
    return a if a == b else f"{a.split()[0]} to {b}" if a[-4:] == b[-4:] else f"{a} to {b}"


def used(s):
    """{'pit' | 'dump' | 'stock': key} of the areas the figures rest on."""
    out = {"pit": s.get("pit")}
    if s.get("waste") == DUMP:
        out["dump"] = s.get("dump")
    if s.get("basis") == DESPATCHES and s.get("stock"):
        out["stock"] = s["stock"]
    return out


def check(s):
    """The stated values, or SurveyError with what is missing. s: pit, density, basis, waste, dump, swell, stock ('' = no stockpile), stock_density, limit."""
    def need(v, name, lo, hi):
        if v is None:
            raise SurveyError(f"State the {name}.")
        if not lo <= v <= hi:
            raise SurveyError(f"The {name} must be between {lo:g} and {hi:g}, not {v:g}.")
    if not s.get("pit"):
        raise SurveyError("Choose the pit: the area whose digging the books count.")
    need(s.get("density"), "weight of the mineral in the ground (t/m³)", 0.5, 6)
    if s.get("basis") not in WHAT:
        raise SurveyError("Say what the tonnes in the books are: production or despatches.")
    if s.get("waste") not in WASTE:
        raise SurveyError("Say how much of what is dug is waste: from the dump, typed for each month, or none.")
    if s["waste"] == DUMP:
        if not s.get("dump"):
            raise SurveyError("Choose the dump the waste goes to.")
        need(s.get("swell"), "swell factor of the waste (m³ on the dump for 1 m³ in the ground)", 1, 3)
    if s["basis"] == DESPATCHES:
        if s.get("stock") is None:
            raise SurveyError("Choose the stockpile, or say that there is none: what is dug and not sent away yet lies there.")
        if s["stock"]:
            need(s.get("stock_density"), "weight of the stockpile (t/m³, loose)", 0.5, 5)
    if len(set(used(s).values())) < len(used(s)):
        raise SurveyError("The pit, the dump and the stockpile must be three different areas.")
    if s.get("limit") is not None:
        need(s["limit"], "difference that is still in order (%)", 0.1, 100)
    return s


def check_month(t, waste):
    for v, name in ((t, "tonnes"), (waste, "waste")):
        if v is not None and not 0 <= v <= MAX_T:
            raise SurveyError(f"The {name} of a month must be 0 or more" + (" and at most 1,000 million." if v > 0 else "."))


# ------------------------------------------------------------------------------------------------ spans of whole months
def spans(lines):
    """(windows, loose): the shortest spans of whole months with a survey at both ends, [{'months', 'lines'}], and what lies outside them,
    [{'from', 'to', 'why'}]."""
    why, out, loose = G.counted(lines), [], []
    on = sorted((q for q in lines if not why[q["id"]]), key=G.span)
    held, start, last = [], None, None

    def drop(reason):
        nonlocal held
        if held:
            loose.append({"from": G.span(held[0])[0], "to": G.span(held[-1])[1], "why": reason})
        held = []
    for q in on:
        a, b = (G._on(v) for v in G.span(q))
        if held and a > last:
            drop("no survey ends it at the end of a month, and the days after it were not surveyed")
        if not held:
            start = a
        held.append(q)
        last = max(b, a)
        if last.day == 1 and last > start:
            if start.day == 1:
                out.append({"months": _months(start, last), "lines": held})
                held = []
            else:
                drop("no survey stands at the end of the month before it")
    drop("no survey ends it at the end of a month yet")
    return out, loose


def months(lines):
    """The months to type the books for: [(key, what the register holds for it)]."""
    return [(ident(r["from"]), G.basis(r)) for r in G.by(lines)]


# ------------------------------------------------------------------------------------------------ the comparison
def _grown(figs):
    return sum(f["put_m3"] - f["dug_m3"] for f in figs)


def _row(label, window, s, typed, names):
    """What the survey leads to and what the books show for one window. 'why': the reason when the two cannot be compared."""
    qs, need, why = window["lines"], used(s), []
    figs = {k: [G.figures(q, a) for q in qs] for k, a in need.items()}
    for k, got in figs.items():
        gone = [G.period(q) for q, f in zip(qs, got) if f is None]
        if gone:
            why.append(f"{names.get(need[k], 'the ' + k)} was not among the areas of {G._list(gone, 2)}")
    out = {"label": label, "months": window["months"], "lines": len(qs), "dug_m3": None, "waste_m3": None, "mineral_m3": None, "mined_t": None, "stock_t": None, "due_t": None,
           "sure_t": None, "books_t": None, "diff_t": None, "pct": None, "fits": None}
    blank = [m for m in window["months"] if (typed.get(m) or {}).get("t") is None]
    if blank:
        why.append("no tonnes typed for " + G._list([month_name(m) for m in blank], 3))
    else:
        out["books_t"] = float(sum(typed[m]["t"] for m in window["months"]))
    unsaid = [m for m in window["months"] if (typed.get(m) or {}).get("waste_m3") is None] if s["waste"] == TYPED else []
    if unsaid:
        why.append("no waste typed for " + G._list([month_name(m) for m in unsaid], 3) + " (type 0 when there was none)")
    if None not in figs["pit"]:
        out["dug_m3"] = sum(f["dug_m3"] for f in figs["pit"])
    if out["dug_m3"] is not None and None not in figs.get("dump", []) and None not in figs.get("stock", []) and not unsaid:
        waste = _grown(figs["dump"]) / s["swell"] if "dump" in figs else sum(typed[m]["waste_m3"] for m in window["months"]) if s["waste"] == TYPED else 0.0
        stock = _grown(figs["stock"]) * s["stock_density"] if "stock" in figs else 0.0
        out.update(waste_m3=waste, mineral_m3=out["dug_m3"] - waste, mined_t=(out["dug_m3"] - waste) * s["density"], stock_t=stock)
        out["due_t"] = out["mined_t"] - stock
        if not any(f["sure_m3"] is None for got in figs.values() for f in got):
            weigh = {"pit": s["density"], "dump": s["density"] / s["swell"] if "dump" in figs else 0.0, "stock": s["stock_density"] if "stock" in figs else 0.0}
            out["sure_t"] = sum(weigh[k] * f["sure_m3"] for k, got in figs.items() for f in got)
    out["why"] = "; ".join(why)
    return _against(out)


def _against(r):
    if not r["why"] and r["due_t"] is not None:
        r["diff_t"] = r["books_t"] - r["due_t"]
        r["pct"] = 100 * r["diff_t"] / r["due_t"] if r["due_t"] > 0 else None
        r["fits"] = (r["books_t"] + r["stock_t"]) / r["mineral_m3"] if r["mineral_m3"] > 0 else None
    return r


def _sum(label, rows):
    """Several compared rows as one."""
    out = {"label": label, "months": [m for r in rows for m in r["months"]], "lines": sum(r["lines"] for r in rows), "why": ""}
    for k in ("dug_m3", "waste_m3", "mineral_m3", "mined_t", "stock_t", "due_t", "books_t"):
        out[k] = sum(r[k] for r in rows)
    out["sure_t"] = None if any(r["sure_t"] is None for r in rows) else sum(r["sure_t"] for r in rows)
    return _against(dict(out, diff_t=None, pct=None, fits=None))


def _year(m):
    y, k = (int(v) for v in m.split("-"))
    return y - (k < 4)


def compare(lines, state):
    """Everything: {'set', 'rows' (a dict a window, see _row), 'loose' (see spans), 'total' (of the rows that could be compared, or None), 'years'
    ([April to March] when there is more than one), 'names'}. state: {'set': stated values, 'months': {'2026-04': {'t', 'waste_m3'}}}."""
    s, typed, names = check(state["set"]), state.get("months") or {}, dict(G.names(lines))
    windows, loose = spans(lines)
    rows = [_row(span_name(w["months"]), w, s, typed, names) for w in windows]
    done = [r for r in rows if r["diff_t"] is not None]
    years = {}
    for r in done:
        if _year(r["months"][0]) == _year(r["months"][-1]):
            years.setdefault(_year(r["months"][0]), []).append(r)
    got = [dict(_sum(f"{y}-{(y + 1) % 100:02d}", v), of=len({m for r in v for m in r["months"]})) for y, v in sorted(years.items())]
    return {"set": s, "rows": rows, "loose": loose, "total": _sum("Together", done) if done else None, "years": got if len({_year(m) for r in done for m in r["months"]}) > 1 else [],
            "names": names}


def over(r, limit):
    """Whether a compared row lies outside the limit; None without a limit or without a percentage."""
    return None if limit is None or r["pct"] is None else abs(r["pct"]) > limit


# ------------------------------------------------------------------------------------------------ in words
def pct(v):
    return "—" if v is None else "0 %" if abs(v) < 0.05 else (f"{v:+.1f} %" if abs(v) < 100 else f"{v:+,.0f} %").replace("-", "−")


def says(r):
    """'1,200 t (5.9 %) less than was measured'"""
    if abs(r["diff_t"]) < 0.5:
        return "just what was measured"
    share = f" ({abs(r['pct']):.1f} %)" if r["pct"] is not None else ""
    return f"{abs(r['diff_t']):,.0f} t{share} {'more' if r['diff_t'] > 0 else 'less'} than was measured"


def headline(res):
    t, s = res["total"], res["set"]
    if t is None:
        return "Nothing can be compared yet: " + (res["rows"][0]["why"] + "." if res["rows"] else "no survey stands at both ends of a whole month.")
    n = len(t["months"])
    sent = s["basis"] == DESPATCHES
    out = (f"Over {n} month{'s' * (n != 1)} the survey shows {t['due_t']:,.0f} t {'dug and not in stock' if sent else 'dug'}, and the books show {t['books_t']:,.0f} t "
           f"{'despatched' if sent else 'produced'}: {says(t)}.")
    far = over(t, s.get("limit"))
    if far is not None:
        out += f" That is {'MORE than' if far else 'within'} the {s['limit']:g} % the user allows."
    if t["sure_t"] is not None and abs(t["diff_t"]) <= t["sure_t"] and abs(t["diff_t"]) >= 0.5:
        out += f" The survey itself is only sure to ±{t['sure_t']:,.0f} t."
    return out


def findings(res, lines, extra=()):
    """What stands out, what is missing and what the figures rest on. extra: sentences about the areas from whoever knows their shapes."""
    s, t, out = res["set"], res["total"], []
    done = [r for r in res["rows"] if r["diff_t"] is not None]
    for r in done:
        if r["mineral_m3"] <= 0:
            out.append(f"{r['label']}: the waste is as much as all that was dug or more. The dump holds other material too, or the swell factor is wrong.")
    far = sorted((r for r in done if over(r, s.get("limit"))), key=lambda r: -abs(r["diff_t"]))
    if far:
        out.append(f"More than {s['limit']:g} % apart: " + "; ".join(f"{r['label']}, the books show {says(r)}" for r in far[:8]) + (f"; and {len(far) - 8} more" if len(far) > 8 else "") + ".")
    share = [r["pct"] for r in done if r["pct"] is not None]
    if len(share) >= 3 and t["pct"] is not None:
        mid, spread = statistics.mean(share), statistics.stdev(share)
        if abs(mid) > 2 and spread < 0.5 * abs(mid) and len({v > 0 for v in share}) == 1:
            out.append(f"The difference is about the same every time ({pct(mid)} on average). That often comes from something that is always there: the t/m³" +
                       (f" (the two would agree at {t['fits']:.2f} instead of {s['density']:g})" if t["fits"] else "") + (", the swell factor" if s["waste"] == DUMP else "")
                       + ", the setting of the weighbridge, or loads that never pass it.")
        elif max(abs(v) for v in share) > 2 * abs(t["pct"]) + 2 and len({v > 0 for v in share}) == 2:
            out.append(f"Single months are up to {max(abs(v) for v in share):.1f} % apart, but together only {abs(t['pct']):.1f} %. That often comes from timing: material weighed in another month "
                       "than it was dug, or lying in a stock that is not counted.")
    late = [r for r in res["rows"] if r["diff_t"] is None]
    out += [f"{r['label']} is not compared: {r['why']}." for r in late[:12]] + ([f"{len(late) - 12} more spans are not compared for such reasons."] if len(late) > 12 else [])
    out += [f"{G.says(q['from'])} to {G.says(q['to'])} is not compared, because the books are by month: {q['why']}." for q in res["loose"]]
    gaps = [r for r in G.rows(lines) if r["gap"]]
    if gaps:
        out.append("NOT SURVEYED: " + G._list([f"{G.says(r['from'])} to {G.says(r['to'])}" for r in gaps]) + ". The books of those days have nothing to stand beside.")
    if s["basis"] == DESPATCHES and not s["stock"]:
        out.append("It is stated that there is no stockpile. Whatever was dug and still lies on the site makes the books look short.")
    if s["waste"] == NONE:
        out.append("It is stated that all that is dug in the pit is mineral. Cover and waste dug there make the books look short.")
    if t is not None:
        out.append(f"The t/m³ decides: 0.1 t/m³ more or less moves the measured tonnes by {0.1 * t['mineral_m3']:,.0f} t ({10 / s['density']:.1f} %). Use a weight measured in the "
                   "laboratory, with the moisture the material has on the weighbridge.")
        if t["sure_t"] is None:
            out.append("How sure the survey is, is not known for all of these periods: mark enough unchanged ground when two surveys are compared.")
    ours = [f"The outline of {res['names'][k]} is not" for k in used(s).values() if k in res["names"]]
    out += [q for q in G.findings(lines) if "MORE than the" in q or "OUTSIDE the lease" in q or any(q.startswith(o) for o in ours)]
    return [*extra, *out]


__all__ = ["used", "PRODUCTION", "DESPATCHES", "DUMP", "TYPED", "NONE", "WHAT", "WASTE", "check", "check_month", "spans", "months", "month_name", "compare", "over", "headline", "findings", "says",
           "pct", "span_name"]
