"""Two surveys compared (survey.compare, survey.comparesheet): volumes known beforehand come out, with noise, a height shift, other cells and
either file first; what makes the figures doubtful is said; the differences from the year plan are the ones that were made; the PDF's text
stays on the paper and its maps keep their scale. All ground here is made up."""
from __future__ import annotations

import copy
import dataclasses
import io
import re
import sys
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from shapely.geometry import box  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from survey import backfill as B  # noqa: E402
from survey import compare as C  # noqa: E402
from survey import comparesheet as R  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey import wastedump as W  # noqa: E402
from survey import yearplan as Y  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_plansheet import DESIGN, context, feat  # noqa: E402
from test_survey_terrain import X0, Y0, at, dem, grid  # noqa: E402

OLD, NEW = "01-01-2026", "01-06-2026"
PIT, HEAP, ROAD = at(25, 25, 55, 55), at(65, 25, 95, 50), at(2, 80, 118, 118)
AREAS = [dict(uid="p", name="Pit", category="", geom=PIT), dict(uid="h", name="Heap", category="", geom=HEAP)]
NAMES = (("mine", "Name of mine"), ("holder", "Lease holder"), ("purpose", "Purpose"), ("survey_date", "Date of survey"))


def ground(x, y):
    return 300 + 2 * np.sin(x / 20) + x * 0.03


def worked(x, y):
    """5 m dug on 20 × 20 m (2,000 m³) and 3 m put down on 20 × 15 m (900 m³)."""
    return ground(x, y) - 5 * ((x > 30) & (x < 50) & (y > 30) & (y < 50)) + 3 * ((x > 70) & (x < 90) & (y > 30) & (y < 45))


@pytest.fixture()
def make(tmp_path):
    def f(z, kind="DTM", datum="EGM96", **k):
        f.n += 1
        return T.inspect_dem(dem(tmp_path / f"d{f.n}.tif", z, **k), kind, datum)
    f.n = 0
    return f


@pytest.fixture()
def pair(make):
    x, y = grid()
    return make(ground(x, y)), make(worked(x, y) + 0.12)


def test_known_volumes_with_a_height_shift_whichever_file_is_the_projects(pair):
    a, b = pair
    for base, other, d1, d2 in ((a, b, OLD, NEW), (b, a, NEW, OLD)):
        r = C.compare(base, other, d1, d2, AREAS, [ROAD])["record"]
        assert (r["earlier"]["date"], r["later"]["date"], r["days"]) == (OLD, NEW, 151)
        assert r["earlier"]["name"] == a.name and r["later"]["name"] == b.name
        assert r["shift_m"] == pytest.approx(0.12, abs=1e-3) and r["limit_m"] == pytest.approx(0.02) and not r["typed_limit"]
        pit, heap = r["rows"]
        assert pit["dug_m3"] == pytest.approx(2000, rel=1e-3) and heap["put_m3"] == pytest.approx(900, rel=1e-3)
        assert pit["put_m3"] == heap["dug_m3"] == 0 and pit["changed_m2"] == pytest.approx(400, rel=0.01)
        assert pit["deepest_m"] == pytest.approx(5, abs=0.02) and heap["highest_m"] == pytest.approx(3, abs=0.02)
        assert r["whole"]["dug_m3"] == pytest.approx(2000, rel=1e-3) and r["whole"]["put_m3"] == pytest.approx(900, rel=1e-3)
        assert [(p["what"], p["where"]) for p in r["places"]] == [(C.DUG, "Pit"), (C.PUT, "Heap")] and r["rest"]["dug_m3"] == 0
        x0, y0, x1, y1 = r["places"][0]["box"]
        assert box(x0, y0, x1, y1).within(at(29.4, 29.4, 50.6, 50.6)) and box(x0, y0, x1, y1).contains(at(30, 30, 50, 50))    # a cell wider at most
        assert "0.12 m higher" in " ".join(r["notes"]) and "OUTSIDE" not in " ".join(r["notes"])


def test_noise_is_not_counted_and_the_uncertainty_is_said(make):
    rng, (x, y) = np.random.default_rng(3), grid()
    a, b = make(ground(x, y) + rng.normal(0, 0.04, x.shape)), make(worked(x, y) + 0.12 + rng.normal(0, 0.05, x.shape))
    r = C.compare(a, b, OLD, NEW, AREAS, [ROAD])["record"]
    assert 0.1 < r["limit_m"] < 0.16 and r["noise_m"] == pytest.approx(0.064, abs=0.01) and r["blocks"] >= 30
    assert r["place_count"] == 2 and r["rows"][0]["dug_m3"] == pytest.approx(2000, rel=0.004) and r["rows"][1]["put_m3"] == pytest.approx(900, rel=0.004)
    assert r["rows"][0]["sure_m3"] == pytest.approx(r["spread_m"] * r["rows"][0]["changed_m2"]) and r["rows"][0]["sure_m3"] > 0.5
    # nothing changed at all: nothing is reported
    r = C.compare(a, make(ground(x, y) + rng.normal(0, 0.05, x.shape)), OLD, NEW, AREAS, [ROAD])["record"]
    assert r["place_count"] == 0 and r["whole"]["dug_m3"] == r["whole"]["put_m3"] == 0
    assert "No place changed" in " ".join(r["notes"])


def test_other_cells_and_another_coordinate_system(pair, tmp_path):
    from pyproj import Transformer
    from rasterio.transform import from_origin

    def save(name, z, cell, ox, oy, crs):
        with rasterio.open(tmp_path / name, "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=1, dtype="float32", crs=crs,
                           transform=from_origin(ox, oy, cell, cell), nodata=-10000.0) as ds:
            ds.write(z.astype("float32"), 1)
        return T.inspect_dem(tmp_path / name, "DTM", "EGM96")
    v = (np.arange(480) + 0.5) * 0.23
    x, y = np.meshgrid(v + 3.07, v + 1.4)
    other = save("fine.tif", worked(x, y) + 0.12, 0.23, X0 + 3.07, Y0 - 1.4, "EPSG:32643")
    r = C.compare(pair[0], other, OLD, NEW, AREAS, [ROAD])["record"]
    assert r["rows"][0]["dug_m3"] == pytest.approx(2000, rel=0.02) and r["rows"][1]["put_m3"] == pytest.approx(900, rel=0.02)
    # the same ground in the neighbouring zone, turned against the first grid
    there = Transformer.from_crs("EPSG:32643", "EPSG:32644", always_xy=True)
    x0, y0, x1, y1 = there.transform_bounds(X0, Y0 - 120, X0 + 120, Y0)
    cell = 0.25
    X, Yy = np.meshgrid(x0 + (np.arange(int((x1 - x0) / cell)) + 0.5) * cell, y1 - (np.arange(int((y1 - y0) / cell)) + 0.5) * cell)
    E, N = there.transform(X, Yy, direction="INVERSE")
    r = C.compare(pair[0], save("z44.tif", worked(E - X0, Y0 - N) + 0.12, cell, x0, y1, "EPSG:32644"), OLD, NEW, AREAS, [ROAD])["record"]
    assert r["rows"][0]["dug_m3"] == pytest.approx(2000, rel=0.02) and r["rows"][1]["put_m3"] == pytest.approx(900, rel=0.02)
    assert "two coordinate systems" in " ".join(r["notes"])


def test_offset_tilt_and_changed_reference_ground_are_found(make, pair):
    x, y = grid()
    rough = lambda x, y: 300 + 4 * np.sin(x / 9) * np.cos(y / 7)
    say = lambda a, b, road: " ".join(C.compare(a, b, OLD, NEW, AREAS, [road])["record"]["notes"])
    t = say(make(rough(x, y)), make(rough(x + 1.2, y - 0.9)), at(2, 60, 118, 118))
    m = re.search(r"lie about ([\d.]+) m apart sideways", t)
    assert m and float(m[1]) == pytest.approx(1.5, abs=0.2)
    t = say(pair[0], make(ground(x, y) + 0.002 * x), ROAD)
    assert "about 20 cm every 100 m" in t and "tilted" in t
    t = say(pair[0], make(worked(x, y) - 2.0 * ((x > 4) & (x < 24) & (y > 84) & (y < 104))), ROAD)
    assert "unchanged did change: by -2.00 m" in t
    t = say(*pair, ROAD)
    assert not re.search("sideways|tilted|did change", t)


def test_what_cannot_be_compared_is_refused(pair, make, tmp_path):
    a, b = pair
    x, y = grid()
    for args, why in ((dict(other_date=OLD), "same date"), (dict(other_date="31-02-2026"), "not a date"), (dict(other_date="2026-06-01"), "day-month-year"),
                      (dict(other_date="01-06-2199"), "future"), (dict(unchanged=()), "Mark some ground"), (dict(limit=0.001), "between 0.02 and 10"),
                      (dict(unchanged=[at(2, 2, 5, 5)]), "less than 25 m²"), (dict(other=a), "Both files are the same")):
        k = dict(base=a, other=b, base_date=OLD, other_date=NEW, areas=AREAS, unchanged=[ROAD], limit=None) | args
        with pytest.raises(SurveyError, match=why):
            C.compare(**k)
    from rasterio.transform import from_origin
    with rasterio.open(tmp_path / "far.tif", "w", driver="GTiff", width=100, height=100, count=1, dtype="float32", crs="EPSG:32643",
                       transform=from_origin(X0 + 5000, Y0, 0.5, 0.5)) as ds:
        ds.write(np.full((100, 100), 300, "float32"), 1)
    with pytest.raises(SurveyError, match="do not cover the same ground"):
        C.compare(a, T.inspect_dem(tmp_path / "far.tif", "DTM", "EGM96"), OLD, NEW, AREAS, [ROAD])
    # heights measured from two different zeros: only with unchanged ground
    for datum in ("WGS84 ellipsoid", ""):
        c = make(worked(x, y) - 62.0, datum=datum)
        with pytest.raises(SurveyError, match="height reference is not the same"):
            C.compare(a, c, OLD, NEW, AREAS, (), 0.1)
        r = C.compare(a, c, OLD, NEW, AREAS, [ROAD])["record"]
        assert r["shift_m"] == pytest.approx(-62, abs=1e-3) and r["rows"][0]["dug_m3"] == pytest.approx(2000, rel=2e-3)
        assert (datum or "NOT STATED") in " ".join(r["notes"])


def test_without_unchanged_ground_the_shift_stays_in_and_it_is_said(pair):
    r = C.compare(*pair, OLD, NEW, AREAS, (), 0.2)["record"]
    t = " ".join(r["notes"])
    assert r["shift_m"] is None and r["typed_limit"] and r["rows"][0]["sure_m3"] is None
    assert r["rows"][0]["dug_m3"] == pytest.approx(400 * 4.88, rel=0.01) and "is NOT found or taken out: every 10 cm" in t
    r = C.compare(*pair, OLD, NEW, AREAS, (), 0.05)["record"]                      # below the shift: the whole ground seems raised
    assert r["whole"]["put_m3"] > 2000


def test_missing_heights_and_work_outside_the_lease(pair, make):
    x, y = grid()
    z = worked(x, y)
    z[(x > 30) & (x < 40) & (y > 30) & (y < 50)] = -10000.0                          # half of the pit was not surveyed
    z[(x > 100) & (x < 110) & (y > 60) & (y < 70)] -= 2                               # 200 m³ somewhere else
    r = C.compare(pair[0], make(z), OLD, NEW, AREAS, [ROAD], lease=at(20, 20, 98, 118))["record"]
    pit, t = r["rows"][0], " ".join(r["notes"])
    assert pit["dug_m3"] == pytest.approx(1000, rel=0.01) and 200 <= pit["missing_m2"] < 220             # and the cells touching the hole
    assert re.search(r"Pit \(2[01]\d m²\)", t) and re.search(r"(19\d|20\d) m³ was dug OUTSIDE the lease", t)
    assert r["rest"]["dug_m3"] == pytest.approx(200, rel=0.04) and "Outside all the drawn areas" in t
    assert [p["where"] for p in r["places"]][-1] == "outside the areas"


# ------------------------------------------------------------------------------------------------ against the plan
BIG = at(10, 10, 100, 100)


@pytest.fixture()
def planned(make):
    x, y = grid()
    base = 300 + 0.02 * x
    a = make(base)
    p = Y.plan(a, BIG, DESIGN, 3, start="west", first_year="2027-28")

    def later(i, extra=None):
        """The ground when everything up to the end of year i has been dug as planned (None: nothing)."""
        z = base.copy()
        if i is not None:
            g = p["grid"]["ground"]
            X, Yy = g.surf.centres()
            r0, c0 = int(round((Y0 - Yy[0]) / 0.5 - 0.5)), int(round((X[0] - X0) / 0.5 - 0.5))
            z[r0:r0 + g.z.shape[0], c0:c0 + g.z.shape[1]][g.inside] = Y.surface(g, DESIGN, *p["grid"]["ends"][i])[g.inside]
        if extra:
            extra(z, x, y)
        return make(z + 0.08)

    def go(i, year, extra=None, plan=p):
        res = C.compare(a, later(i, extra), OLD, NEW, [dict(uid="p", name="Pit", category="", geom=BIG)], [at(2, 104, 118, 118)], plan=plan, year=year)
        return res["against"].figures, " ".join(res["record"]["plan_words"]), res
    go.plan, go.base = p, a
    return go


def test_the_survey_against_the_plan(planned):
    rows = planned.plan["years"]
    moved = [y["mineral_m3"] + y["cover_m3"] for y in rows]
    f, t, _r = planned(0, 0)
    assert f["behind_m3"] == f["early_m3"] == f["never_m3"] == 0 and f["done_m3"] == pytest.approx(moved[0], rel=1e-3)
    assert f["rom_done_t"] == pytest.approx(rows[0]["rom_t"], rel=1e-3) and "as the plan has it" in t
    assert f["cover_done_m3"] == pytest.approx(rows[0]["cover_m3"], rel=2e-3)
    f, t, _r = planned(0, 1)
    assert f["behind_m3"] == pytest.approx(moved[1], rel=2e-3) and f["early_m3"] == f["never_m3"] == 0 and "NOT dug yet" in t and "100 % of 2027-28" in t
    f, t, _r = planned(1, 0)
    assert f["early_m3"] == pytest.approx(moved[1], rel=2e-3) and f["behind_m3"] == f["never_m3"] == 0 and "dug early" in t
    f, t, _r = planned(None, 0)
    assert f["behind_m3"] == pytest.approx(moved[0], rel=2e-3) and f["done_m3"] == 0 and f["reached"] == 0

    def deep(z, x, y):
        z[(x > 40) & (x < 50) & (y > 40) & (y < 50)] -= 2
    f, t, res = planned(2, 2, deep)
    assert f["never_m3"] == pytest.approx(200, rel=0.01) and f["reached_year"] is None and "NEVER digs" in t and "the whole plan has" in t
    assert sum(g.area for v, g in res["against"].shapes() if v == C.NEVER) == pytest.approx(100, abs=2)
    assert sum(g.area for v, g in res["against"].shapes() if v == C.AS_PLANNED) > 5000


def test_ground_filled_back_as_planned_is_not_called_undug(planned):
    p = Y.plan(planned.base, BIG, DESIGN, 3, start="west", first_year="2027-28", fill=B.Fill(top_rl=296, slope_deg=37, keep_m=10))
    year = max(i for i, q in enumerate(p["years"]) if q["backfill_m3"] > 100)
    heap = p["grid"]["fills"][year]

    def refill(z, x, y):
        g = p["grid"]["ground"]
        X, Yy = g.surf.centres()
        r0, c0 = int(round((Y0 - Yy[0]) / 0.5 - 0.5)), int(round((X[0] - X0) / 0.5 - 0.5))
        z[r0:r0 + heap.shape[0], c0:c0 + heap.shape[1]] += np.where(g.inside, heap, 0.0)
    f, t, _r = planned(year, year, refill, p)
    assert f["under_m2"] > 100 and "filled waste back" in t
    assert f["behind_m3"] < 0.01 * f["due_m3"] and f["done_m3"] == pytest.approx(f["due_m3"], rel=0.01)


def test_a_plan_made_from_the_later_survey_is_refused(planned, make):
    x, _y = grid()
    with pytest.raises(SurveyError, match="starts from the later survey"):
        C.compare(planned.base, make(300 + 0.02 * x + 0.05), NEW, OLD, [], [at(2, 104, 118, 118)], plan=planned.plan, year=0)


# ------------------------------------------------------------------------------------------------ the report, the layers and the CSV
def facts(res, sheet=None, **k):
    return dict(dict(record=res["record"], sheet=sheet or {}, names=NAMES, plan_when="26-12-2026", dump_m3=None, left_out=[]), **k)


def said(data):
    return "\n".join(w for p in R.text_pages(data) for w in p.words)


def flat(text):
    return " ".join(text.split())


def test_the_report_says_the_figures_and_what_is_open(pair, planned):
    res = C.compare(*pair, OLD, NEW, AREAS, [ROAD])
    t = flat(said(facts(res)))
    for q in ("What changed between 01-01-2026 and 01-06-2026", "2,000", "900", "Not stated for this report: name of mine, lease holder, purpose.", "0.12 m higher",
              "+0.12 m", "Not compared: no year of the plan was chosen.", "EGM96", "Volumes are not tonnes", "from the scatter on the unchanged ground"):
        assert q in t, q
    assert "step 5" not in t and "step 7" not in t and "NOT STATED" in t
    f, _t, res = planned(0, 1)
    t = flat(said(facts(res, dict(mine="M", holder="H", purpose="P"))))
    assert f"{f['rom_due_t']:,.0f}" in t and f"{f['done_m3'] - f['due_m3']:+,.0f}" in t and "Not stated for this report" not in t and "end of 2028-29" in t
    res = C.compare(*pair, OLD, NEW, AREAS, (), 0.2)
    t = flat(said(facts(res)))
    assert "NONE" in t and "none could be found" in t and "not known" in t and "typed by the user" in t


def test_all_text_stays_on_the_paper(pair):
    from matplotlib.backends.backend_pdf import PdfFile, RendererPdf
    from survey import planreport as P
    r = copy.deepcopy(C.compare(*pair, OLD, NEW, AREAS, [ROAD])["record"])
    long = "Averyveryverylongnamewithoutanyspace" * 5
    r["rows"] = [dict(r["rows"][0], name=long if i % 2 else "Pit $x$ of " + "the northern part " * 5, dug_m3=123456789.0) for i in range(60)]
    r["places"] = [dict(r["places"][0], where=f"{long}, {long}") for _ in range(12)]
    r["place_count"], r["notes"] = 40, [f"Point {i} " + "of the many things to check here " * 6 for i in range(30)]
    r["earlier"]["name"], r["later"]["datum"] = long, "a height reference with a long name " * 4
    data = dict(record=r, sheet=dict(mine=long * 9, holder="B $a$ $b^", purpose="C " * 900), names=NAMES, plan_when="", dump_m3=None, left_out=["The map: " + "too large " * 60])
    pages, pdf = R.text_pages(data), RendererPdf(PdfFile(io.BytesIO()), 72, P.H / 25.4, P.W / 25.4)
    assert len(pages) > 4
    for no, q in enumerate(pages):
        put = []
        for t in q.ax.texts:
            if not t.get_text():
                continue
            w = pdf.get_text_width_height_descent(t.get_text(), t.get_fontproperties(), False)[0] * 25.4 / 72
            (x, y), right = t.get_position(), t.get_ha() == "right"
            x0 = x - w if right else x
            assert x0 >= P.SIDE - 0.1 and x0 + w <= P.W - P.SIDE + 0.6 and 10 < y < P.H - 10, (no, t.get_text())
            put.append((x0, y, x0 + w, y + 0.25 * t.get_fontsize(), t.get_text()))
        over = [(a[4], b[4]) for i, a in enumerate(put) for b in put[:i] if a[0] < b[2] - 0.1 and b[0] < a[2] - 0.1 and a[1] < b[3] and b[1] < a[3]]
        assert over == [], (no, over[:3])


def test_one_pdf_with_the_maps_at_their_scale(planned, tmp_path):
    def more(z, x, y):
        z[(x > 104) & (x < 114) & (y > 20) & (y < 60)] += 3
    _f, _t, res = planned(1, 0, more)
    dump = at(102, 10, 118, 100)
    ctx = context([feat("p", BIG, "Final pit"), feat("d", dump, "Dump"), feat("l", at(1, 1, 119, 119), "Lease", kind="lease boundary")], None, planned.base,
                  pit="p", dump="d", limit=BIG, name="Final pit", when="x")
    sheet = dict(mine="Made-up mine", holder="A", purpose="B")
    maps, left = R.drawings(ctx, sheet, res, [BIG, dump])
    assert [t for t, _m in maps] == ["the coloured map", "the pit against the plan"] and left == []
    m = maps[0][1]()
    text = "\n".join([t.get_text() for t in m.page.texts] + [t.get_text() for t in m.ax.texts])
    for q in ("WHAT CHANGED, 01-01-2026 TO 01-06-2026", "lower by more than 5 m", "higher by 2 to 5 m", "lease boundary", "01-01-2026 and 01-06-2026", "Volumes", "1: −", "2: +"):
        assert q in text, q
    # the colours are where the ground changed, and the sheet still has its scale
    rgba, extent = R._colour_grid(res["change"], m.frame)
    s = res["change"].surf
    r, c = int((extent[3] - (Y0 - 40)) / s.dy), int((X0 + 109 - extent[0]) / s.dx)
    assert tuple(rgba[r, c][:3]) == (0x23, 0x70, 0xcd) and rgba[int((extent[3] - (Y0 - 110)) / s.dy), c][3] == 0
    px = m.ax.transData.transform([(X0, Y0 - 50), (X0 + 50, Y0 - 50)])
    mm = (px[1][0] - px[0][0]) / m.fig.dpi * 25.4
    scale = 50_000 / mm
    assert scale == pytest.approx(round(scale / 500) * 500, rel=1e-3)
    out, info = R.write(tmp_path / "r", facts(res, sheet), maps)
    raw = out.read_bytes()
    texts = [q for q in info if q["scale"] is None]
    assert len(re.findall(rb"/Type /Page\b", raw)) == len(info) == len(texts) + 2 and [q["scale"] for q in info[len(texts):]] == [round(scale)] * 2
    assert not list(tmp_path.glob("*.part")) and out.name == "r.pdf"
    maps, left = R.drawings(dict(ctx, limit=at(-3000, -3000, 3000, 3000)), sheet, res, [BIG])
    assert len(maps) == 1 and "does not fit an A0" in left[0] and "Not in this report" in flat(said(facts(res, sheet, left_out=left)))


def test_the_smallest_band_never_mixes_with_the_next():
    assert R._bands(0.1) == [(0.1, 1.0), (1.0, 2.0), (2.0, 5.0), (5.0, None)]
    assert R._bands(0.9) == [(0.9, 2.0), (2.0, 5.0), (5.0, None)] and R._bands(6.0) == [(6.0, None)]
    assert R._say(0.0961, 1.0) == "0.10 to 1 m" and R._say(5.0, None) == "more than 5 m"


def test_layers_and_csv(planned):
    _f, _t, res = planned(1, 0)
    got = R.layers(res, planned.base)
    assert [q["name"] for q in got] == ["Dug 01-01-2026 to 01-06-2026", "Plan 2027-28: dug early"]
    assert len({q["colour"] for q in got}) == 2 and all(q["format"] == "CHANGE" and q["features"] and q["crs"] == planned.base.crs_wkt for q in got)
    head, rows = R.csv_rows(res["record"])
    assert head[:3] == ["what", "name", "dug_m3"] and all(len(q) <= len(head) for q in rows)
    kinds = [q[0] for q in rows]
    assert {"AREA", "PLACE", "PLAN", "VALUE", "NOTE"} == set(kinds)
    assert next(q for q in rows if q[1] == "Pit")[2] == pytest.approx(res["record"]["rows"][0]["dug_m3"])


def test_the_dump_of_the_plan_is_set_beside_what_was_put_down(planned, make):
    p, yard = planned.plan, at(102, 10, 118, 100)
    W.add_dump(p, planned.base, yard, W.Dump(306, 35, 3, 2), BIG)
    f, _t, res = planned(0, 0)
    assert f["dump_due_m3"] == pytest.approx(p["years"][0]["dump_m3"]) and f["dump_due_m3"] > 0
    t = flat(said(facts(res, dump_m3=1234.0)))
    assert "On the dump m³ (loose)" in t and "1,234" in t and f"{1234 - f['dump_due_m3']:+,.0f}" in t
    assert dataclasses.asdict(DESIGN) == p["design"]
