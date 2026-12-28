"""The quantity register (survey.register, survey.registersheet): no day counts twice, months and years add up to the lines, what is estimated or
missing is called so, another project's register is only read, and the report's text stays on the paper."""
from __future__ import annotations

import copy
import datetime
import io
import json
import random
import re
import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("rasterio")

sys.path.insert(0, str(Path(__file__).parent))
from survey import register as G  # noqa: E402
from survey import registersheet as R  # noqa: E402
from survey.raster import SurveyError  # noqa: E402

NAMES = (("mine", "Name of mine"), ("holder", "Lease holder"), ("purpose", "Purpose"), ("survey_date", "Date of survey"))
CHECKED = "RMSE 4 cm at 31 independent points"


def fig(dug, put, sure=10.0, m2=1e4, net=None, missing=0.0):
    return dict(dug_m3=float(dug), put_m3=float(put), sure_m3=sure, all_net_m3=float(put - dug if net is None else net), changed_m2=100.0, area_m2=m2, missing_m2=missing)


def saved(a, b, dug, put, sure=10.0, areas=(), rest=(0, 0), kind="DTM", shift=0.02, notes=(), when="2026-12-26 10:00:00", net=None, m2=1e4):
    """A comparison as the project keeps it (the parts the register takes)."""
    side = lambda d: dict(name=f"dtm {d}.tif", kind=kind, datum="MSL", date=d)
    return dict(when=when, record=dict(earlier=side(a), later=side(b), rows=[dict(f, name=n, uid=n) for n, f in areas], whole=fig(dug, put, sure, m2, net), rest=fig(*rest),
                                       limit_m=0.05, shift_m=shift, spread_m=0.01, cell_m=0.5, notes=list(notes)))


def line(a, b, dug, put=0, files=None, checked=(CHECKED, CHECKED), where=None, **k):
    return G.line(saved(a, b, dug, put, **k), files or (a, b), checked, where, "one")


def register(*lines):
    out = []
    for q in lines:
        out = G.put_in(out, q)
    return out


def on(lines):
    why = G.counted(lines)
    return [G.period(q) for q in sorted(lines, key=G.span) if not why[q["id"]]]


# ------------------------------------------------------------------------------------------------ what is added up
def test_no_day_counts_twice():
    a, b, c = line("01-01-2026", "01-02-2026", 100), line("01-02-2026", "01-03-2026", 200), line("01-01-2026", "01-03-2026", 290)
    for order in ((a, b, c), (c, b, a), (b, c, a)):
        assert on(register(*order)) == [G.period(a), G.period(b)]                                  # the short ones; the long one is their check
    ls = register(a, b, c)
    assert G.total([q for q in ls if not G.counted(ls)[q["id"]]])["dug_m3"] == 300 and "its days are already in 01-01-2026 to 01-02-2026, 01-02-2026" in G.counted(ls)[c["id"]]
    d = line("15-02-2026", "15-05-2026", 900)                                                      # overlaps b: the way that covers most days
    assert on(register(a, b, d)) == [G.period(a), G.period(d)] and on(register(b, d)) == [G.period(d)]
    assert on(register(a, c)) == [G.period(c)]
    # what the user leaves out is not counted, and frees its days
    ls = register(a, b, c)
    ls = [dict(q, use=False, reason="wrong file") if q["id"] == b["id"] else q for q in ls]
    assert on(ls) == [G.period(c)] and G.counted(ls)[b["id"]] == "wrong file"
    # many random periods: never an overlap, and as many days as the best of all choices
    rnd, day0 = random.Random(4), datetime.date(2026, 1, 1)
    for _ in range(60):
        got = set()
        while len(got) < 8:
            x = rnd.randrange(0, 60)
            got.add((x, x + rnd.randrange(1, 25)))
        ls = register(*(line(*(f"{day0 + datetime.timedelta(days=v):%d-%m-%Y}" for v in q), 1) for q in got))
        taken = [G.span(q) for q in ls if not G.counted(ls)[q["id"]]]
        assert all(p[1] <= q[0] for p, q in zip(taken, taken[1:]))
        best = 0
        for mask in range(256):
            some = sorted(q for i, q in enumerate(got) if mask >> i & 1)
            if all(p[1] <= q[0] for p, q in zip(some, some[1:])):
                best = max(best, sum(q[1] - q[0] for q in some))
        assert sum((q[1] - q[0]).days for q in taken) == best


def test_the_same_period_is_only_replaced_when_asked():
    a, again = line("01-01-2026", "01-02-2026", 100), line("01-01-2026", "01-02-2026", 111)
    ls = register(a)
    with pytest.raises(SurveyError, match="already has 01-01-2026 to 01-02-2026"):
        G.put_in(ls, again)
    assert [q["whole"]["dug_m3"] for q in G.put_in(ls, again, replace=True)] == [111]
    with pytest.raises(SurveyError, match="One register holds one site"):
        G.put_in(register(line("01-01-2026", "01-02-2026", 1, where=[74.0, 24.0, 74.1, 24.1])), line("01-02-2026", "01-03-2026", 1, where=[75.0, 24.0, 75.1, 24.1]))
    assert len(register(line("01-01-2026", "01-02-2026", 1, where=[74.0, 24.0, 74.1, 24.1]), line("01-02-2026", "01-03-2026", 1, where=[74.05, 24.05, 74.2, 24.2]))) == 2


def test_months_and_years_by_hand():
    # 31 March to 1 May is April; 1 May to 15 July is 75 days: 31 in May, 30 in June, 14 in July; then nothing till 1 September
    ls = register(line("31-03-2026", "01-05-2026", 1000, 800), line("01-05-2026", "15-07-2026", 7500, 0), line("01-09-2026", "30-09-2026", 60, 60))
    m = {r["label"]: r for r in G.by(ls)}
    assert list(m) == ["April 2026", "May 2026", "June 2026", "July 2026", "August 2026", "September 2026"]
    assert (m["April 2026"]["dug_m3"], m["April 2026"]["put_m3"], m["April 2026"]["sure_m3"], G.basis(m["April 2026"])) == (1000, 800, 10, "1 period")
    assert [m[f"{t} 2026"]["dug_m3"] for t in ("May", "June", "July")] == pytest.approx([3100, 3000, 1400]) and m["May 2026"]["sure_m3"] is None
    assert G.basis(m["June 2026"]) == "divided by days" and G.basis(m["July 2026"]) == "divided by days; 14 of 31 days"
    assert m["August 2026"]["dug_m3"] is None and G.basis(m["August 2026"]) == "NOT SURVEYED" and G.basis(m["September 2026"]) == "1 period"
    # the year ends on 31 March; a survey two days late does not split it
    y = G.by(register(line("02-04-2025", "30-03-2026", 5000), line("30-03-2026", "10-04-2026", 1100)), unit=G.YEAR)
    assert [(r["label"], r["dug_m3"], G.basis(r)) for r in y] == [("2025-26", 5000, "1 period"), ("2026-27", 1100, "1 period; 9 of 365 days")]
    y = G.by(register(line("01-03-2027", "01-05-2027", 6100)), unit=G.YEAR)
    assert [(r["label"], r["dug_m3"]) for r in y] == [("2026-27", pytest.approx(3100)), ("2027-28", pytest.approx(3000))]
    # a few days round the first of a month are not lost
    assert [(r["label"], r["dug_m3"]) for r in G.by(register(line("30-01-2026", "02-02-2026", 50)))] in ([("January 2026", 50)], [("February 2026", 50)])


def test_the_parts_always_add_up_to_the_whole():
    rnd = random.Random(9)
    for _ in range(25):
        d, ls = datetime.date(2025, 1, 1) + datetime.timedelta(days=rnd.randrange(60)), []
        for _i in range(12):
            e = d + datetime.timedelta(days=rnd.randrange(1, 70))
            areas = [("Pit", fig(rnd.random() * 1e4, 5))] if rnd.random() < 0.8 else []
            ls = G.put_in(ls, line(f"{d:%d-%m-%Y}", f"{e:%d-%m-%Y}", rnd.random() * 1e4, rnd.random() * 1e4, areas=areas))
            d = e + datetime.timedelta(days=rnd.choice([0, 0, 0, 20]))
        G.check_sums(ls)
        for unit in (G.MONTH, G.YEAR):
            got = G.by(ls, unit=unit)
            assert sum(r["dug_m3"] or 0 for r in got) == pytest.approx(G.total(ls)["dug_m3"]) and all(p["to"] == q["from"] for p, q in zip(got, got[1:]))
            assert all(r["days"] <= r["of"] for r in got)
        assert [r for r in G.rows(ls) if not r["gap"]][-1]["sum_dug_m3"] == pytest.approx(G.total(ls)["dug_m3"])


# ------------------------------------------------------------------------------------------------ what is said
def test_a_direct_comparison_checks_the_sum():
    parts = [line("01-01-2026", "01-02-2026", 1000, 400), line("01-02-2026", "01-03-2026", 1000, 400)]
    good, bad = (G.findings(register(*parts, line("01-01-2026", "01-03-2026", d, 800))) for d in (2015, 2500))
    assert "They differ by 15 m³, within the 30 m³" in good[0] and "MORE than the 30 m³" in bad[0] and "height shift" in bad[0]
    assert not any("Not added up" in t for t in good)                                              # it is the check, not a loss
    unsure = register(line("01-01-2026", "01-02-2026", 1000, sure=None), parts[1], line("01-01-2026", "01-03-2026", 2050, 400))
    assert "5 % of what was moved" in G.findings(unsure)[0] and G.total(unsure[:2])["sure_m3"] is None


def test_what_is_missing_or_doubtful_is_said():
    pit = lambda m2=1000.0, **k: ("Pit", fig(100, 0, m2=m2, **k))
    ls = register(line("01-01-2026", "01-02-2026", 100, areas=[pit()], notes=["7 m³ was dug OUTSIDE the lease boundary.", "something else"]),
                  line("01-02-2026", "01-03-2026", 100, shift=None, sure=None, files=("other file", "x")), line("01-04-2026", "01-05-2026", 100, areas=[pit(1200.0, missing=50.0)], kind="DSM",
                  rest=(90, 0), checked=("", CHECKED)))
    t = " ".join(G.findings(ls))
    for q in ("NOT SURVEYED: 01-03-2026 to 01-04-2026 (31 days)", "The survey of 01-02-2026 is dtm 01-02-2026.tif (DTM) in one period", "01-01-2026 to 01-02-2026: 7 m³ was dug OUTSIDE",
              "No unchanged ground was marked for 01-02-2026 to 01-03-2026", "Pit was not among the areas of 01-02-2026 to 01-03-2026: its sums lack that period",
              "The outline of Pit is not the same in all periods: 1,000 to 1,200 m²", "Part of Pit is not in the files of 01-04-2026", "Outside all the drawn areas 90 m³",
              "not all of bare ground (DTM) in 01-04-2026 to 01-05-2026", "1 of the 6 elevation files was not checked"):
        assert q in t, q
    assert "something else" not in t and "31 days in between were NOT SURVEYED" in G.headline(ls)
    creep = register(line("01-01-2026", "01-02-2026", 100, net=-900))
    assert "Changes too small to count add up" in " ".join(G.findings(creep)) and "Compare the first survey with the last" in " ".join(G.findings(creep))
    assert G.findings(register(line("01-01-2026", "01-02-2026", 100, areas=[pit()]), line("01-02-2026", "01-03-2026", 100, areas=[pit()]))) == []       # all in order: silent
    assert G.findings([]) == [] and G.headline([]) == "The register is empty."


def test_areas_are_known_by_name():
    ls = register(line("01-01-2026", "01-02-2026", 300, areas=[("Final Pit", fig(100, 0)), ("final  pit", fig(50, 1))]), line("01-02-2026", "01-03-2026", 70, areas=[("FINAL PIT", fig(70, 0))]))
    assert G.names(ls) == [("area:final pit", "FINAL PIT")] and G.total(ls, G.key("Final pit"))["dug_m3"] == 220
    plan = dict(stale=False, when="2026-02-01 09:00:00", years=[dict(year="2025-26", mineral_m3=100.0, cover_m3=20.0), dict(year="Year 2", mineral_m3=1.0, cover_m3=1.0)])
    want = {"years": {"2025-26": 120.0}, "pit": "area:final pit", "when": "01-02-2026"}
    assert G.planned(plan, "Final pit") == G.planned(dict(plan, stale=True, newer_file=True), "Final  Pit") == want        # a newer survey does not change what was planned
    assert G.planned(dict(plan, stale=True, newer_file=False), "Final pit") is None and G.planned(plan, None) is None and G.planned(dict(plan, years=plan["years"][1:]), "Final pit") is None


# ------------------------------------------------------------------------------------------------ another project
def test_another_projects_register_is_only_read(tmp_path):
    p = tmp_path / "other site.mpsurvey"
    theirs = register(line("01-01-2026", "01-02-2026", 100), line("01-02-2026", "01-03-2026", 200))
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    con.commit()
    with pytest.raises(SurveyError, match="is empty"):
        G.read_project(p)
    con.execute("INSERT INTO meta VALUES('register', ?)", (json.dumps({"lines": theirs, "weights": {"area:pit": 2.4}}),))
    con.commit()
    con.close()
    before = p.read_bytes()
    all_of_it = G.read_project(p)
    got = all_of_it["lines"]
    assert all_of_it["weights"] == {"area:pit": 2.4} and all_of_it["books"] is None
    mine = register(line("01-02-2026", "01-03-2026", 230), line("01-03-2026", "01-04-2026", 300))
    ls, new, other = G.merge(mine, got)
    assert new == 1 and other == ["01-02-2026 to 01-03-2026"] and [q["whole"]["dug_m3"] for q in ls] == [100, 230, 300] and p.read_bytes() == before
    assert G.merge(ls, got)[1] == 0 and list(tmp_path.iterdir()) == [p]
    (tmp_path / "x.mpsurvey").write_text("not a project" * 100)
    for bad in ("x.mpsurvey", "none.mpsurvey"):
        with pytest.raises(SurveyError):
            G.read_project(tmp_path / bad)


# ------------------------------------------------------------------------------------------------ the report and the CSV
def years(n=30, areas=2, name="Area"):
    rnd, d, ls = random.Random(2), datetime.date(2024, 3, 31), []
    for i in range(n):
        e = (d.replace(day=1) + datetime.timedelta(days=62)).replace(day=1) - datetime.timedelta(days=1)
        if i == 7:
            e = e.replace(day=12)
        if i != 11:
            ls = G.put_in(ls, line(f"{d:%d-%m-%Y}", f"{e:%d-%m-%Y}", 1e4 * (1 + rnd.random()), 9e3 * rnd.random(), areas=[(f"{name} {k}", fig(5e3 * rnd.random() / (k + 1), 99)) for k in range(areas)]))
        d = e
    return ls


def facts(lines, **k):
    return dict(dict(state=dict(lines=lines, weights={}), when="26-12-2026", sheet={}, names=NAMES, planned=None), **k)


def said(data):
    return " ".join(" ".join(w for p in R.text_pages(data) for w in p.words).split())


def test_the_report_says_what_is_measured_and_what_is_estimated():
    ls = years()
    plan = dict(years={"2024-25": 60000.0, "2025-26": 50000.0, "2040-41": 5.0}, pit="area:area 0", when="01-02-2026")
    t = said(facts(ls, planned=plan, state=dict(lines=ls, weights={"area:area 0": 2.5})))
    for q in ("Quantity register", "By year, April to March", "2024-25", "April 2024", "divided by days", "NOT SURVEYED", "Against the year-wise plan of 01-02-2026: Area 0", "60,000",
              "Each area by year", "Tonnes are everything dug in the area, waste and cover included", " at 2.5", "it is not the accuracy of the surveys",
              "not tonnes sold or despatched", "Not stated for this report: name of mine, lease holder, purpose.", "RMSE 4 cm at 31 independent points"):
        assert q in t, q
    assert "2040-41" not in t and "step 8" not in t and "step 10" not in t                         # years not reached; the reader does not have the app
    s = G.total([q for q in ls if not G.counted(ls)[q["id"]]], "area:area 0")
    assert f"{s['dug_m3'] * 2.5:,.0f} at 2.5" in t
    one = said(facts(register(line("01-01-2026", "01-02-2026", 100))))
    assert "No area was drawn" in one and "How fast it went" not in one
    bad = copy.deepcopy(ls)
    real, G.by = G.by, lambda *a, **k: [dict(r, dug_m3=(r["dug_m3"] or 0) + 1) for r in real(*a, **k)]
    try:
        with pytest.raises(SurveyError, match="do not agree"):
            R.text_pages(facts(bad))
    finally:
        G.by = real


def test_all_text_stays_on_the_paper(tmp_path):
    from matplotlib.backends.backend_pdf import PdfFile, RendererPdf
    from survey import planreport as P
    long = "Averyveryverylongnamewithoutanyspace" * 4
    ls = years(34, 15, long)
    big = [dict(q, whole={k: (v or 0) * 1e4 for k, v in q["whole"].items()}) if i == 3 else q for i, q in enumerate(ls)]
    big[5] = dict(big[5], use=False, reason="$x$ " + "a long reason " * 30)
    big[2]["later"]["name"], big[2]["project"] = long, long
    data = facts(big, sheet=dict(mine=long * 5, holder="$a$ $b^", purpose="P " * 800), planned=dict(years={"2024-25": 1e9}, pit=G.key(long + " 0"), when="01-02-2026"))
    pages, pdf = R.text_pages(data), RendererPdf(PdfFile(io.BytesIO()), 72, P.H / 25.4, P.W / 25.4)
    size = lambda t: pdf.get_text_width_height_descent(t.get_text(), t.get_fontproperties(), False)[0] * 25.4 / 72
    for no, q in enumerate(pages):
        put = []
        for t in q.ax.texts:
            if t.get_text():
                (x, y), w = t.get_position(), size(t)
                x0 = x - w if t.get_ha() == "right" else x
                assert x0 >= P.SIDE - 0.1 and x0 + w <= P.W - P.SIDE + 0.6 and 10 < y < P.H - 10 and not t.get_parse_math(), (no, t.get_text())
                put.append((x0, y, x0 + w, y + 0.25 * t.get_fontsize(), t.get_text()))
        over = [(a[4], b[4]) for i, a in enumerate(put) for b in put[:i] if a[0] < b[2] - 0.1 and b[0] < a[2] - 0.1 and a[1] < b[3] and b[1] < a[3]]
        assert over == [], (no, over[:3])
    for some, least in ((pages, 4), (R.text_pages(facts(years(18))), 30)):                         # the figures at the bars do not stand on one another
        ax = next(a for q in some for a in q.fig.axes[1:])
        (x0, x1), (y0, y1), box = ax.get_xlim(), ax.get_ylim(), ax.get_position()
        kx, ky, put = box.width * P.W / (x1 - x0), box.height * P.H / (y1 - y0), []
        for t in ax.texts:
            (x, y), w = t.get_position(), size(t)
            put.append((x * kx - w / 2, y * ky, x * kx + w / 2, y * ky + 0.25 * t.get_fontsize(), t.get_text()))
            assert y0 <= y <= y1
        assert len(put) >= least and [(a[4], b[4]) for i, a in enumerate(put) for b in put[:i] if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]] == []
    out, info = R.write(tmp_path / "a", data)
    assert out.name == "a.pdf" and len(re.findall(rb"/Type /Page\b", out.read_bytes())) == len(info) == len(pages) and list(tmp_path.iterdir()) == [out]


def test_the_csv_holds_every_line():
    ls = register(line("01-01-2026", "01-02-2026", 100, areas=[("Pit", fig(90, 0))]), line("01-03-2026", "01-04-2026", 50))
    head, rows = R.csv_rows(dict(lines=ls, weights={"area:pit": 2.0}))
    assert all(len(r) <= len(head) for r in rows)
    pit = [r for r in rows if r[:2] == ["PERIOD", "Pit"]]
    assert len(pit) == 1 and pit[0][6:11] == [90.0, 0.0, -90.0, 10.0, 180.0] and pit[0][11] == "yes"
    assert ["GAP", "All the ground in both files", "", "01-02-2026", "01-03-2026", 28] == next(r for r in rows if r[0] == "GAP")[:6]
    month = next(r for r in rows if r[0] == "MONTH" and r[2] == "January 2026")
    assert month[3:7] == ["01-01-2026", "31-01-2026", 31, 100.0] and any(r[0] == "NOTE" for r in rows)
