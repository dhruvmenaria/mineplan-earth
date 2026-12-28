"""The quantity register: the comparisons of two surveys (survey.compare) that were kept, added up by survey, by month and by year.

A line is a copy of one comparison's figures as they were on the day it was kept. Nothing is measured again here. How it is added up:

* No day counts twice. Of lines whose periods overlap, those are added up that cover the most days, and of equal cover the shorter periods.
  A long comparison over the same days as several short ones is not added; it is the check on them.
* A month or a year gets a line's figures as measured when the line lies inside it. A survey within 3 days of the first of a month counts as
  taken on that day. A line that runs over the end of a month or year is divided by days, which is an estimate and is called one.
* Days that no line covers are named. Nothing is filled in for them.
* The ± of a sum is the sum of the ±: the shifts of surveys that follow one another are not independent. One line without a ± leaves the
  sum without one.
* Dug and put down are what was moved between two surveys. Ground dug in one period and filled in the next counts in both; the net does not.
"""
from __future__ import annotations

import calendar
import datetime
import math
import re
import sqlite3
import time
import uuid
from pathlib import Path

from survey.raster import SurveyError

SITE, REST = "site:", "rest:"                   # keys of the whole ground and of what lies outside all areas; an area is "area:<name>"
FIGURES = ("dug_m3", "put_m3", "sure_m3", "all_net_m3", "changed_m2", "area_m2", "missing_m2")
NEAR = 3                                        # days: a survey this close to the first of a month counts as taken on it
MONTH, YEAR = "month", "year"
MAX_LINES = 600                                 # fifty years of months


def day(text):
    """The date of '26-12-2026'."""
    d, m, y = (int(v) for v in text.split("-"))
    return datetime.date(y, m, d)


def says(d):
    return f"{d:%d-%m-%Y}"


def key(name):
    """An area is known by its name, so that the same area of two projects is one."""
    return "area:" + " ".join(str(name).split()).casefold()


def place(dem):
    """[west, south, east, north] in degrees of an elevation file (its saved dict), to tell whether two registers are of one site."""
    from pyproj import CRS, Transformer
    dx, _b, x, _d, dy, y = dem["transform"][:6]
    w, h = dem["width"], dem["height"]
    t = Transformer.from_crs(CRS.from_wkt(dem["crs_wkt"]), 4326, always_xy=True)
    got = t.transform_bounds(min(x, x + w * dx), min(y, y + h * dy), max(x, x + w * dx), max(y, y + h * dy), densify_pts=21)
    return [round(float(v), 7) for v in got]


def line(saved, files, checked=("", ""), where=None, project=""):
    """A comparison, as the project keeps it, as a line of the register. files: the fingerprints of the earlier and the later file; checked: what
    is known of their accuracy, in words; where: see place()."""
    r = saved["record"]
    take = lambda q: {k: q.get(k) for k in FIGURES}
    areas = {}
    for q in r["rows"]:
        k = key(q["name"])
        if k in areas:                          # two shapes with one name are one area here
            areas[k] = dict(_add([areas[k], take(q)]), name=areas[k]["name"])
        else:
            areas[k] = dict(take(q), name=" ".join(q["name"].split()))
    side = lambda q, f, c: {k: q[k] for k in ("name", "kind", "datum", "date")} | {"file": f, "checked": c}
    return {"id": uuid.uuid4().hex[:12], "compared": saved["when"], "kept": time.strftime("%Y-%m-%d %H:%M:%S"), "project": project, "where": where,
            "earlier": side(r["earlier"], files[0], checked[0]), "later": side(r["later"], files[1], checked[1]),
            "limit_m": r["limit_m"], "shift_m": r["shift_m"], "spread_m": r["spread_m"], "cell_m": r["cell_m"],
            "areas": areas, "whole": take(r["whole"]), "rest": take(r["rest"]) if r["rest"] else None,
            "notes": [t for t in r["notes"] if "OUTSIDE the lease boundary" in t or "not a close survey" in t or t.startswith(("ONLY CHANGES", "A ROUGH TOTAL", "PROBABLY NOT MEASURED"))], "use": True, "reason": ""}


def span(q):
    return day(q["earlier"]["date"]), day(q["later"]["date"])


def period(q):
    return f"{q['earlier']['date']} to {q['later']['date']}"


def days(q):
    a, b = span(q)
    return (b - a).days


def same_period(lines, q):
    """The line of the register with the same two dates, or None."""
    return next((v for v in lines if span(v) == span(q)), None)


def apart(lines, q):
    """Whether a line is of another site than the register: its ground overlaps none of the others."""
    known = [v["where"] for v in lines if v.get("where")]
    a = q.get("where")
    return bool(a and known) and not any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] for b in known)


def put_in(lines, q, replace=False):
    """The lines with one more. A line with the same two dates is only replaced when asked for."""
    old = same_period(lines, q)
    if old is not None and not replace:
        raise SurveyError(f"The register already has {period(q)}.")
    if apart(lines, q):
        raise SurveyError(f"{period(q)} was measured somewhere else: its elevation files do not overlap those of this register. One register holds one site.")
    if old is None and len(lines) >= MAX_LINES:
        raise SurveyError(f"The register holds at most {MAX_LINES} lines.")
    return sorted([v for v in lines if v is not old] + [q], key=span)


def read_project(path):
    """The register of another survey project: {'lines', 'weights', 'books' (what survey.books keeps, or None)}. The file is opened for reading only."""
    p = Path(path)
    if not p.is_file():
        raise SurveyError(f"No survey project at {p}.")
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            got = dict(con.execute("SELECT key, value FROM meta WHERE key IN ('register', 'books')").fetchall())
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        raise SurveyError(f"{p.name} is not a survey project that can be read: {exc}") from exc
    import json
    state = {k: json.loads(v) for k, v in got.items()}
    lines = (state.get("register") or {}).get("lines") or []
    if not lines:
        raise SurveyError(f"The register of {p.name} is empty. Open that project, compare its two surveys in step 8 and keep the comparison there first.")
    return {"lines": lines, "weights": state["register"].get("weights") or {}, "books": state.get("books")}


def merge(lines, others):
    """(lines with those of another project, how many were new, periods that were here already with other figures)."""
    new, other = 0, []
    for q in sorted(others, key=span):
        old = same_period(lines, q)
        if old is None:
            lines = put_in(lines, q)
            new += 1
        elif any(abs((old["whole"][k] or 0) - (q["whole"][k] or 0)) > 1 for k in ("dug_m3", "put_m3")):
            other.append(period(q))
    return lines, new, other


# ------------------------------------------------------------------------------------------------ what is added up
def counted(lines):
    """({id of every line: '' when it is added up, else why not}). See the top of this file."""
    out = {q["id"]: (q["reason"] or "left out, NO REASON GIVEN") if not q["use"] else "" for q in lines}
    free = sorted((q for q in lines if q["use"]), key=lambda q: (span(q)[1], span(q)[0]))
    best = [((0, 0), [])]                                                        # after the first i lines: ((days, lines), which)
    for i, q in enumerate(free):
        a = span(q)[0]
        k = next((j for j in range(i, 0, -1) if span(free[j - 1])[1] <= a), 0)
        (d, n), had = best[k]
        with_it = ((d + days(q), n + 1), had + [i])
        best.append(max(best[i], with_it, key=lambda v: v[0]))
    taken = set(best[-1][1])
    for i, q in enumerate(free):
        if i not in taken:
            a, b = span(q)
            over = [period(free[j]) for j in sorted(taken, key=lambda j: span(free[j])) if span(free[j])[0] < b and span(free[j])[1] > a]
            out[q["id"]] = "its days are already in " + (", ".join(over) if len(over) < 4 else f"{over[0]} and {len(over) - 1} more lines")
    return out


def figures(q, area=SITE):
    """The figures of a line for an area (a key), or None when the area is not in it."""
    return q["whole"] if area == SITE else q["rest"] if area == REST else q["areas"].get(area)


def _add(parts):
    out = {k: sum(p[k] or 0.0 for p in parts) for k in FIGURES}
    if any(p["sure_m3"] is None for p in parts):
        out["sure_m3"] = None
    return out


def total(lines, area=SITE):
    """The sum of the lines given, or None when none of them has the area."""
    got = [f for f in (figures(q, area) for q in lines) if f]
    return dict(_add(got), lines=len(got)) if got else None


def names(lines):
    """[(key, name)] of the areas in the register, the ones with the most moved first; the name is the latest one."""
    seen, moved = {}, {}
    for q in sorted(lines, key=span):
        for k, f in q["areas"].items():
            seen[k] = f["name"]
            moved[k] = moved.get(k, 0.0) + f["dug_m3"] + f["put_m3"]
    return [(k, seen[k]) for k in sorted(seen, key=lambda k: (-moved[k], k))]


def rows(lines, area=SITE):
    """The register for one area, in order of date: a dict for every line, and one for every gap between the lines added up ('gap': True)."""
    why, out, last = counted(lines), [], None
    dug = put = 0.0
    for q in sorted(lines, key=lambda q: (span(q)[0], bool(why[q["id"]]), span(q)[1])):
        a, b = span(q)
        f, on = figures(q, area), not why[q["id"]]
        if on:
            if last and a > last:
                out.append({"gap": True, "from": last, "to": a, "days": (a - last).days})
            last = b
            dug, put = dug + (f["dug_m3"] if f else 0.0), put + (f["put_m3"] if f else 0.0)
        out.append({"gap": False, "id": q["id"], "from": a, "to": b, "days": (b - a).days, "figures": f, "counted": on, "why": why[q["id"]],
                    "sum_dug_m3": dug if on else None, "sum_put_m3": put if on else None})
    return out


def _on(d):
    """The first of a month when d lies within NEAR days of it, else d."""
    first = d.replace(day=1)
    after = (first + datetime.timedelta(days=32)).replace(day=1)
    return first if (d - first).days <= NEAR else after if (after - d).days <= NEAR else d


def _bucket(d, unit):
    """(label, first day, first day after) of the month or of the year from April to March that d lies in."""
    if unit == MONTH:
        a = d.replace(day=1)
        return f"{calendar.month_name[d.month]} {d.year}", a, (a + datetime.timedelta(days=32)).replace(day=1)
    y = d.year - (d.month < 4)
    return f"{y}-{(y + 1) % 100:02d}", datetime.date(y, 4, 1), datetime.date(y + 1, 4, 1)


def by(lines, area=SITE, unit=MONTH):
    """The lines added up by month or by year (April to March): [{'label', 'from', 'to', 'of' (its days), 'days' (covered), 'dug_m3', 'put_m3',
    'sure_m3', 'whole' (lines entirely in it), 'split' (lines divided by days)}], with the months in between that no line covers."""
    why, got = counted(lines), {}
    for q in lines:
        f = figures(q, area)
        if why[q["id"]] or f is None:
            continue
        a, b = (_on(v) for v in span(q))
        if a >= b:                              # a few days round the first of a month: all of it goes where its middle lies
            a0, b0 = span(q)
            parts = [(_bucket(a0 + (b0 - a0) / 2, unit), 1.0, 0)]
        else:
            parts, at = [], a
            while at < b:
                t = _bucket(at, unit)
                end = min(b, t[2])
                parts.append((t, (end - at).days / (b - a).days, (end - at).days))
                at = end
        for t, share, n in parts:
            r = got.setdefault(t[1], {"label": t[0], "from": t[1], "to": t[2], "of": (t[2] - t[1]).days, "days": 0, "dug_m3": 0.0, "put_m3": 0.0, "sure_m3": 0.0,
                                      "whole": 0, "split": 0})
            r["days"] += n
            r["dug_m3"] += share * f["dug_m3"]
            r["put_m3"] += share * f["put_m3"]
            r["whole" if len(parts) == 1 else "split"] += 1
            r["sure_m3"] = None if len(parts) > 1 or f["sure_m3"] is None or r["sure_m3"] is None else r["sure_m3"] + f["sure_m3"]
    if got:
        d, last = min(got), max(got)
        while d < last:
            t = _bucket(d, unit)
            got.setdefault(t[1], {"label": t[0], "from": t[1], "to": t[2], "of": (t[2] - t[1]).days, "days": 0, "dug_m3": None, "put_m3": None, "sure_m3": None,
                                  "whole": 0, "split": 0})
            d = t[2]
    return [got[k] for k in sorted(got)]


def basis(r):
    """What a month or year of by() rests on, in words."""
    n = r["whole"] + r["split"]
    if not n:
        return "NOT SURVEYED"
    out = f"{n} period{'s' * (n != 1)}" if not r["split"] else "divided by days"
    return out + (f"; {r['days']} of {r['of']} days" if r["days"] < r["of"] else "")


# ------------------------------------------------------------------------------------------------ what is open
def _net(f):
    return f["put_m3"] - f["dug_m3"]


def cross_checks(lines, area=SITE):
    """Every comparison over exactly the same days as several lines that are added up: [{'period', 'lines', 'direct', 'sum', 'sure', 'ok'}], in m³ net."""
    why = counted(lines)
    on, out = [q for q in lines if not why[q["id"]]], []
    for q in lines:
        if not q["use"] or not why[q["id"]]:
            continue
        a, b = span(q)
        inside = [v for v in on if span(v)[0] >= a and span(v)[1] <= b]
        if len(inside) < 2 or sum(days(v) for v in inside) != (b - a).days:
            continue
        f, parts = figures(q, area), [figures(v, area) for v in inside]
        if f is None or None in parts:
            continue
        s = _add(parts)
        known = f["sure_m3"] is not None and s["sure_m3"] is not None
        sure = f["sure_m3"] + s["sure_m3"] if known else 0.05 * max(f["dug_m3"] + f["put_m3"], s["dug_m3"] + s["put_m3"])
        out.append({"period": period(q), "lines": len(inside), "direct": _net(f), "sum": _net(s), "sure": max(sure, 1.0), "known": known,
                    "ok": abs(_net(f) - _net(s)) <= max(sure, 1.0)})
    return out


def _list(texts, most=4):
    return ", ".join(texts[:most]) + (f" and {len(texts) - most} more" if len(texts) > most else "")


def findings(lines):
    """What is missing, doubtful or cannot be seen, in plain sentences, the weightier first."""
    if not lines:
        return []
    why, out = counted(lines), []
    on = [q for q in sorted(lines, key=span) if not why[q["id"]]]
    signed = lambda v: "0" if abs(v) < 0.5 else f"{v:+,.0f}".replace("-", "−")
    for c in cross_checks(lines):
        t = (f"{c['period']} was also compared directly: the ground changed by {signed(c['direct'])} m³ net, and the {c['lines']} periods in it add up to {signed(c['sum'])} m³. "
             f"They differ by {abs(c['direct'] - c['sum']):,.0f} m³, ")
        limit = f"{c['sure']:,.0f} m³ " + ("that these comparisons are sure to" if c["known"] else "(5 % of what was moved; no ± is known)")
        out.append(t + (f"within the {limit}." if c["ok"] else f"MORE than the {limit}. Look for changes too small to count in one period, and for a height shift "
                                                                "that was not taken out."))
    out.sort(key=lambda t: "MORE than" not in t)
    gaps = [r for r in rows(lines) if r["gap"]]
    if gaps:
        out.append("NOT SURVEYED: " + _list([f"{says(r['from'])} to {says(r['to'])} ({r['days']:,} days)" for r in gaps]) + ". What was dug or put down then is not in the sums.")
    for p, q in zip(on, on[1:]):
        a, b = p["later"], q["earlier"]
        if a["date"] == b["date"] and a["file"] != b["file"]:
            out.append(f"The survey of {a['date']} is {a['name']} ({a['kind']}) in one period and {b['name']} ({b['kind']}) in the next. What differs between these two files is in "
                       "neither period.")
    for q in on:
        out += [f"{period(q)}: {t}" for t in q["notes"]]
    for q in lines:
        if not q["use"]:
            out.append(f"Left out by the user: {period(q)} ({q['whole']['dug_m3']:,.0f} m³ dug, {q['whole']['put_m3']:,.0f} m³ put down): {why[q['id']]}.")
    tiled = {c["period"] for c in cross_checks(lines)}
    out += [f"Not added up: {period(q)}, because {why[q['id']]}. No day counts twice." for q in lines if q["use"] and why[q["id"]] and period(q) not in tiled]
    bare = [period(q) for q in on if q["shift_m"] is None]
    if bare:
        out.append(f"No unchanged ground was marked for {_list(bare)}: a height difference between those surveys is still in their volumes.")
    loose = [period(q) for q in on if q["shift_m"] is not None and q["whole"]["sure_m3"] is None]
    if loose:
        out.append(f"How sure the volumes are is not known for {_list(loose)}: too little unchanged ground was marked.")
    for k, name in names(on):
        got = [(q, q["areas"][k]) for q in on if k in q["areas"]]
        if len(got) < len(on):
            gone = [period(q) for q in on if k not in q["areas"]]
            out.append(f"{name} was not among the areas of {_list(gone, 3)}: its sums lack {'that period' if len(gone) == 1 else 'those periods'}.")
        size = [f["area_m2"] for _q, f in got]
        if max(size) > 1.01 * min(size) + 1:
            out.append(f"The outline of {name} is not the same in all periods: {min(size):,.0f} to {max(size):,.0f} m². Its volumes are not all of the same ground.")
        short = [period(q) for q, f in got if f["missing_m2"]]
        if short:
            out.append(f"Part of {name} is not in the files of {_list(short, 3)}: what happened there is not counted.")
    s, rest = total(on), total(on, REST)
    if rest and max(rest["dug_m3"], rest["put_m3"]) > max(20.0, 0.02 * (s["dug_m3"] + s["put_m3"])):
        out.append(f"Outside all the drawn areas {rest['dug_m3']:,.0f} m³ was dug and {rest['put_m3']:,.0f} m³ put down in all.")
    if s and abs(s["all_net_m3"] - _net(s)) > max(50.0, 0.05 * (s["dug_m3"] + s["put_m3"])):
        out.append(f"Changes too small to count add up: with all of them the ground changed by {signed(s['all_net_m3'])} m³ net instead of {signed(_net(s))} m³. Compare the first "
                   "survey with the last one directly and keep that comparison too: it is the check on the sums.")
    ground = [q["whole"]["area_m2"] for q in on]
    if ground and max(ground) > 1.02 * min(ground) + 1:
        out.append(f"The files do not cover the same ground in all periods ({min(ground):,.0f} to {max(ground):,.0f} m²), so the sums of the whole site are not all of the same ground.")
    tops = [period(q) for q in on if {q["earlier"]["kind"], q["later"]["kind"]} != {"DTM"}]
    if tops:
        out.append(f"The heights are not all of bare ground (DTM) in {_list(tops)}: trees, vehicles and sheds appear as changes.")
    files = {}
    for q in on:
        for v in (q["earlier"], q["later"]):
            files[v["file"]] = files.get(v["file"], False) or bool(v["checked"]) and not v["checked"].startswith("NOT CHECKED")
    if files and not all(files.values()):
        n = sum(not v for v in files.values())
        out.append(("None" if n == len(files) else f"Only {len(files) - n}") + f" of the {len(files)} elevation files was checked against points measured on the ground." if len(files) - n < 2 else
                   f"{n} of the {len(files)} elevation files {'was' if n == 1 else 'were'} not checked against points measured on the ground.")
    return out


# ------------------------------------------------------------------------------------------------ everything for the page, the report and the CSV
def planned(plan, pit):
    """{'years': {label: m³ the year-wise plan digs}, 'pit': key, 'when': day of the plan}, or None without a plan, when its shapes changed since, or
    when its years have no dates. A newer elevation file does not change what was planned."""
    if not plan or not pit or plan.get("stale") and not plan.get("newer_file"):
        return None
    got = {y["year"]: y["mineral_m3"] + y["cover_m3"] for y in plan["years"] if re.fullmatch(r"\d{4}-\d{2}", str(y["year"]))}
    return {"years": got, "pit": key(pit), "when": "-".join(reversed(plan["when"][:10].split("-")))} if got else None


def weight(state, area):
    """The t/m³ stated for an area, or None."""
    return (state.get("weights") or {}).get(area)


def headline(lines):
    """One sentence that says what the register holds."""
    why = counted(lines)
    on = sorted((q for q in lines if not why[q["id"]]), key=span)
    if not on:
        return "The register is empty." if not lines else "No line of the register is added up."
    s = total(on)
    gone = sum(r["days"] for r in rows(lines) if r["gap"])
    sure = f" (±{s['sure_m3']:,.0f} m³ on the whole)" if s["sure_m3"] is not None else ""
    return (f"From {on[0]['earlier']['date']} to {on[-1]['later']['date']}, {s['dug_m3']:,.0f} m³ were dug and {s['put_m3']:,.0f} m³ put down{sure}, in {len(on)} "
            f"period{'s' * (len(on) != 1)} between surveys." + (f" {gone:,} days in between were NOT SURVEYED and are not in it." if gone else ""))


def check_sums(lines):
    """Add everything up again, by line, month and year; a report is not made from sums that do not agree."""
    why = counted(lines)
    on = [q for q in lines if not why[q["id"]]]
    for area in [SITE, REST, *(k for k, _n in names(on))]:
        s = total(on, area)
        for unit in (MONTH, YEAR):
            got = by(lines, area, unit)
            for k in ("dug_m3", "put_m3"):
                if not math.isclose(sum(r[k] or 0.0 for r in got), s[k] if s else 0.0, rel_tol=1e-9, abs_tol=0.01):
                    raise SurveyError("The sums of this register do not agree with its lines. The report is not made.")


__all__ = ["SITE", "REST", "MONTH", "YEAR", "line", "put_in", "merge", "read_project", "counted", "figures", "total", "names", "rows", "by", "basis", "cross_checks", "findings",
           "planned", "weight", "headline", "check_sums", "key", "place", "period", "span", "days"]
