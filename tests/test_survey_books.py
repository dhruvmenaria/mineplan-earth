"""The mine's books beside the survey (survey.books, survey.booksheet): the tonnes against a calculation by hand, only whole months are compared, nothing is
assumed for what was not stated or typed, a constant difference and a passing one are told apart, and the report's text stays on the paper."""
from __future__ import annotations

import io
import random
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("rasterio")

sys.path.insert(0, str(Path(__file__).parent))
from survey import books as B  # noqa: E402
from survey import booksheet as R  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_register import NAMES, fig, line, register  # noqa: E402

SET = dict(pit="area:pit", density=2.5, basis=B.DESPATCHES, waste=B.DUMP, dump="area:dump", swell=1.3, stock="area:stock", stock_density=1.6, limit=5.0)


def month(a, b, dug, dump=0.0, stock=0.0, sure=(20.0, 10.0, 5.0), **k):
    """A line of the register with a pit, a dump and a stockpile that grew (or shrank) by so many m³."""
    p, d, s = sure
    return line(a, b, dug + max(-stock, 0), dump + max(stock, 0), areas=[("Pit", fig(dug, 0, p)), ("Dump", fig(0, dump, d)), ("Stock", fig(max(-stock, 0), max(stock, 0), s))], **k)


def typed(**k):
    return {"20" + q[1:3] + "-" + q[3:]: dict(t=float(v)) if not isinstance(v, tuple) else dict(t=float(v[0]), waste_m3=v[1]) for q, v in k.items()}


THREE = (month("31-03-2026", "01-05-2026", 10000, 2600, 500), month("01-05-2026", "17-05-2026", 5000, 1300, 0), month("17-05-2026", "30-06-2026", 9000, 1300, -200))


def test_the_tonnes_against_a_calculation_by_hand():
    ls = register(*THREE)
    res = B.compare(ls, dict(set=SET, months=typed(m2604=18000, m2605=15000, m2606=15400)))
    a, b = res["rows"]
    # April: (10,000 − 2,600 / 1.3) × 2.5 − 500 × 1.6; May and June together, because the survey of 17 May is no month's end
    assert (a["label"], a["waste_m3"], a["mined_t"], a["stock_t"], a["due_t"]) == ("April 2026", 2000, 20000, 800, 19200) and (b["label"], b["due_t"]) == ("May to June 2026", 30320)
    assert (a["diff_t"], a["pct"], b["diff_t"]) == (-1200, -6.25, 80) and a["fits"] == pytest.approx((18000 + 800) / 8000) and b["books_t"] == 30400
    assert a["sure_t"] == pytest.approx(20 * 2.5 + 10 / 1.3 * 2.5 + 5 * 1.6)
    t = res["total"]
    assert (t["due_t"], t["books_t"], len(t["months"])) == (49520, 48400, 3) and t["sure_t"] == pytest.approx(a["sure_t"] + b["sure_t"])
    assert "49,520 t dug and not in stock" in B.headline(res) and "1,120 t (2.3 %) less than was measured. That is within the 5 %" in B.headline(res)
    assert B.over(a, 5.0) and not B.over(b, 5.0) and B.over(a, None) is None
    # the same, when the books hold what came out of the pit: the stock does not count
    r = B.compare(ls, dict(set=dict(SET, basis=B.PRODUCTION, stock=None, limit=None), months=typed(m2604=20000)))["rows"][0]
    assert (r["due_t"], r["diff_t"], r["fits"]) == (20000, 0, 2.5) and B.says(r) == "just what was measured"
    # waste typed for each month, and none
    r = B.compare(ls, dict(set=dict(SET, waste=B.TYPED), months=typed(m2604=(18000, 1000.0), m2605=(1, 0.0), m2606=(1, 500.0))))["rows"]
    assert [q["mineral_m3"] for q in r] == [9000, 13500]
    assert B.compare(ls, dict(set=dict(SET, waste=B.NONE), months={}))["rows"][0]["mineral_m3"] == 10000


def test_only_whole_months_are_compared():
    ls = register(month("10-01-2026", "31-01-2026", 1), month("31-01-2026", "28-02-2026", 2), month("28-02-2026", "20-03-2026", 3), month("15-04-2026", "30-04-2026", 4),
                  month("30-04-2026", "31-05-2026", 5), month("31-05-2026", "12-06-2026", 6))
    windows, loose = B.spans(ls)
    assert [(w["months"], len(w["lines"])) for w in windows] == [(["2026-02"], 1), (["2026-05"], 1)]
    assert [(f"{q['from']:%d-%m}", f"{q['to']:%d-%m}") for q in loose] == [("10-01", "31-01"), ("28-02", "20-03"), ("15-04", "30-04"), ("31-05", "12-06")]
    assert "no survey stands at the end of the month before it" in loose[0]["why"] and "were not surveyed" in loose[1]["why"] and "yet" in loose[3]["why"]
    # every line is in one span or in one loose part, whatever the dates
    rnd = random.Random(3)
    import datetime
    for _ in range(60):
        d, ls = datetime.date(2025, 1, 1) + datetime.timedelta(days=rnd.randrange(40)), []
        for _i in range(10):
            e = d + datetime.timedelta(days=rnd.choice([rnd.randrange(1, 50), 30, 31]))
            ls.append(month(f"{d:%d-%m-%Y}", f"{e:%d-%m-%Y}", 1))
            d = e + datetime.timedelta(days=rnd.choice([0, 0, 0, 9]))
        windows, loose = B.spans(register(*ls))
        inside = [q["id"] for w in windows for q in w["lines"]]
        days = sum((q["to"] - q["from"]).days for q in loose)
        assert len(set(inside)) == len(inside) and days == sum(B.G.days(q) for q in ls if q["id"] not in inside)
        got = [m for w in windows for m in w["months"]]
        assert got == sorted(set(got)) and [k for k, _b in B.months(register(*ls))]


def test_nothing_is_assumed():
    for change, why in ((dict(pit=None), "Choose the pit"), (dict(density=None), "State the weight of the mineral"), (dict(density=25), "between 0.5 and 6"), (dict(basis=None), "production or despatches"),
                        (dict(waste=None), "how much of what is dug is waste"), (dict(dump=None), "Choose the dump"), (dict(swell=None), "State the swell factor"), (dict(swell=0.8), "between 1 and 3"),
                        (dict(stock=None), "say that there is none"), (dict(stock_density=None), "weight of the stockpile"), (dict(stock="area:dump"), "three different areas"),
                        (dict(limit=0), "still in order")):
        with pytest.raises(SurveyError, match=re.escape(why)):
            B.check(dict(SET, **change))
    B.check(dict(SET, basis=B.PRODUCTION, stock=None, stock_density=None, waste=B.NONE, dump=None, swell=None, limit=None))          # what is not used need not be stated
    with pytest.raises(SurveyError, match="tonnes of a month must be 0 or more"):
        B.check_month(-1, None)
    ls = register(THREE[0], line("01-05-2026", "31-05-2026", 5, areas=[("Pit", fig(5, 0))]))
    res = B.compare(ls, dict(set=SET, months=typed(m2605=1)))
    assert res["total"] is None and "no tonnes typed for April 2026" in res["rows"][0]["why"] and "Dump was not among the areas of 01-05-2026 to 31-05-2026" in res["rows"][1]["why"]
    assert res["rows"][0]["due_t"] == 19200 and res["rows"][1]["due_t"] is None and "Nothing can be compared yet: no tonnes typed" in B.headline(res)          # the survey's side is shown already
    res = B.compare(ls, dict(set=dict(SET, waste=B.TYPED), months=typed(m2604=5)))
    assert "no waste typed for April 2026 (type 0 when there was none)" in res["rows"][0]["why"]
    res = B.compare(register(month("10-01-2026", "20-02-2026", 1)), dict(set=SET, months={}))
    assert res["rows"] == [] and "no survey stands at both ends of a whole month" in B.headline(res)


def year(rnd, factor, noise=0.0, shift=0.0, n=8):
    """n months whose books are factor times what the survey leads to, with noise in each month and tonnes that slip from one month into the next."""
    ends = ["31-12-2025", "31-01-2026", "28-02-2026", "31-03-2026", "30-04-2026", "31-05-2026", "30-06-2026", "31-07-2026", "31-08-2026"][:n + 1]
    ls = register(*(month(a, b, rnd.uniform(9e3, 14e3), rnd.uniform(2e3, 3e3), rnd.uniform(-500, 500)) for a, b in zip(ends, ends[1:])))
    due = [r["due_t"] for r in B.compare(ls, dict(set=SET, months={}))["rows"]]
    late = [shift * rnd.uniform(-1, 1) for _ in due] + [0.0]
    return ls, {f"2026-{i + 1:02d}": dict(t=d * factor * (1 + rnd.uniform(-noise, noise)) + late[i - 1] * (i > 0) - late[i] * (i < n - 1)) for i, d in enumerate(due)}


def test_what_stands_out_is_called_by_its_name():
    rnd = random.Random(7)
    say = lambda ls, m, **k: " ".join(B.findings(B.compare(ls, dict(set=dict(SET, **k), months=m)), ls))
    t = say(*year(rnd, 0.92, 0.01))
    assert re.search(r"about the same every time \(−[78]\.\d % on average\)", t) and re.search(r"would agree at 2\.(29|3\d) instead of 2\.5", t) and "swell factor" in t and "timing" not in t
    t = say(*year(rnd, 1.0, 0.0, 3000.0))
    assert "often comes from timing" in t and "about the same every time" not in t
    for _ in range(40):                                                              # honest books within 1.5 %: no alarm
        t = say(*year(rnd, 1.0, 0.015))
        assert "timing" not in t and "same every time" not in t and "More than 5 %" not in t
    ls, m = year(rnd, 1.0)
    assert "no stockpile" in say(ls, m, stock="") and "all that is dug in the pit is mineral" in say(ls, m, waste=B.NONE) and "0.1 t/m³ more or less moves the measured tonnes" in say(ls, m)
    ls = register(month("31-12-2025", "31-01-2026", 1000, 2000))
    assert "the waste is as much as all that was dug or more" in say(ls, typed(m2601=5))
    gap = register(month("31-12-2025", "31-01-2026", 1e4, notes=["9 m³ was dug OUTSIDE the lease boundary."]), month("28-02-2026", "31-03-2026", 1e4, sure=(None, 1.0, 1.0)))
    t = say(gap, typed(m2601=25000, m2603=25000))
    assert "NOT SURVEYED: 31-01-2026 to 28-02-2026" in t and "OUTSIDE the lease" in t and "How sure the survey is, is not known" in t


def facts(ls, months, s=SET, **k):
    return dict(dict(lines=ls, state=dict(set=s, months=months), when="26-12-2026", sheet={}, names=NAMES, extra=[]), **k)


def said(data):
    return " ".join(" ".join(w for p in R.text_pages(data) for w in p.words).split())


def test_the_report_and_the_csv():
    ls, m = year(random.Random(1), 0.9)
    t = said(facts(ls, m, extra=["Pit and Dump lie partly on one another."]))
    for q in ("The survey beside the books", "MORE than the 5 % the user allows", "By year, April to March", "2025-26", "3 of 12 months", "2026-27", "5 of 12 months", "How the tonnes of the survey come about",
              "What was stated by the user", "1.3 m³ on the dump for 1 m³ in the ground", "The books, as typed", "A difference does not say who is wrong", "rule 45 of MCDR 2017",
              "Pit and Dump lie partly on one another", "Not stated for this report: name of mine, lease holder, purpose.", "They were not checked against slips or returns"):
        assert q in t, q
    assert "step 10" not in t and "step 7" not in t                                  # the reader does not have the app
    first = B.compare(ls, dict(set=SET, months=m))["rows"][0]
    assert f"{first['due_t']:,.0f}" in t and f"{first['books_t']:,.0f}" in t
    t = said(facts(ls, {}, dict(SET, basis=B.PRODUCTION, stock=None, limit=None)))
    assert "Nothing could be compared" in t and "not typed" in t and "Stock grew" not in t and "The stockpile" not in t
    head, rows = R.csv_rows(facts(ls, m))
    assert all(len(r) <= len(head) for r in rows) and [r[0] for r in rows].count("SPAN") == 8 and next(r for r in rows if r[0] == "SPAN")[8] == first["due_t"]
    assert ["STATED", "pit"] == next(r for r in rows if r[0] == "STATED")[:2] and any(r[0] == "NOTE" for r in rows)


def test_all_text_stays_on_the_paper(tmp_path):
    from matplotlib.backends.backend_pdf import PdfFile, RendererPdf
    from survey import planreport as P
    long, rnd, ls, ends = "Averyveryverylongnamewithoutanyspace" * 4, random.Random(8), [], []
    for y in (2023, 2024, 2025):
        ends += [f"{'31 28 31 30 31 30 31 31 30 31 30 31'.split()[k]}-{k + 1:02d}-{y}" for k in range(12)]
    ends.pop(9)
    for a, b in zip(ends, ends[1:]):
        big = 1e3 if b.startswith("31-08-2024") else 1.0
        ls = register(*ls, line(a, b, 1, areas=[(long, fig(big * rnd.uniform(9e3, 2e4), 0)), ("Dump", fig(0, 2e3)), ("Stock", fig(0, 100))]))
    s = dict(SET, pit=B.G.key(long))
    months = {k: dict(t=rnd.uniform(1e4, 9e4)) for k, _b in B.months(ls)}
    months.pop("2024-03")
    data = facts(ls, months, s, sheet=dict(mine=long * 5, holder="$a$ $b^", purpose="P " * 800), extra=[f"{long} and Dump lie partly on one another."])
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
    few = R.text_pages(facts(*year(rnd, 1.0, 0.1, n=5)))
    for some, least in ((pages, 0), (few, 8)):                                       # figures at the bars stand on nothing else, and the names of the months stay on the paper
        ax = next(a for q in some for a in q.fig.axes[1:])
        (x0, x1), (y0, y1), box, put = ax.get_xlim(), ax.get_ylim(), ax.get_position(), []
        kx, ky = box.width * P.W / (x1 - x0), box.height * P.H / (y1 - y0)
        for t in ax.texts:
            (x, y), w = t.get_position(), size(t)
            put.append((x * kx - w / 2, y * ky, x * kx + w / 2, y * ky + 0.25 * t.get_fontsize(), t.get_text()))
        assert len(put) >= least and [(a[4], b[4]) for i, a in enumerate(put) for b in put[:i] if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]] == []
        for v, t in zip(ax.get_xticks(), ax.get_xticklabels()):
            mid, w = box.x0 * P.W + (v - x0) * kx, size(t)
            assert mid - w / 2 > P.SIDE - 1 and mid + w / 2 < P.W - P.SIDE + 3, t.get_text()
    out, info = R.write(tmp_path / "a", data)
    assert out.name == "a.pdf" and len(re.findall(rb"/Type /Page\b", out.read_bytes())) == len(info) == len(pages) and list(tmp_path.iterdir()) == [out]
