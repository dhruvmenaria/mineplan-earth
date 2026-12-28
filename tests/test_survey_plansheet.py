"""Plan sheets (survey.plansheet): the paper scale is measured, the sheet is chosen by the rule's three scales, nothing missing is
hidden (NOT STATED, no lease boundary, names left out, contours not drawn), kinds that share a colour differ in dashes, and
the year-wise PDF has an overview and a page for each year end whose totals are the plan's."""
from __future__ import annotations

import dataclasses
import re
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from survey import plansheet as P  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey import yearplan as Y  # noqa: E402
from survey.backfill import Fill  # noqa: E402
from survey.haulroad import HaulRoad  # noqa: E402
from survey.wastedump import Dump, add_dump  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_terrain import X0, Y0, at, dem, grid  # noqa: E402

DESIGN = Y.Design(floor_rl=291, bench_h=3, berm_w=5, face_deg=90, cover_m=3, topsoil_m=0.5, cover_bench_h=3, cover_berm_w=3,
                  cover_face_deg=90, ahead_m=5, density=2.5, recovery_pct=80, swell=1.25)


def feat(uid, geom, name="", category="other", kind=""):
    return dict(uid=uid, name=name or uid, category=category, kind=kind, geom=geom)


def context(feats, area, info=None, **k):
    return dict(dict(dem=info, crs_label="EPSG:32643", north=0.0, area=area, features=feats, markers=[], contours=None, contour_note=""), **k)


def words(m):
    return [t.get_text() for t in m.page.texts] + [t.get_text() for t in m.ax.texts]


def test_the_sheet_is_really_at_its_scale():
    for area, want in (((0, 0, 100, 80), ("A3", 500)), ((0, 0, 250, 150), ("A3", 1000)), ((0, 0, 400, 300), ("A2", 1000)),
                       ((0, 0, 700, 450), ("A1", 1000)), ((0, 0, 1400, 900), ("A1", 2000)), ((0, 0, 2000, 1400), ("A0", 2000))):
        assert P.choose(area) == want, area
        m = P.surface_plan(context([feat("a", box(*area))], area), {})
        m.fig.canvas.draw() if hasattr(m.fig.canvas, "draw") else None
        px = m.ax.transData.transform([(area[0], area[1]), (area[0] + 50, area[1] + 40)])
        mm = (px[1] - px[0]) / m.fig.dpi * 25.4
        assert mm == pytest.approx([50_000 / want[1], 40_000 / want[1]], rel=1e-6)            # both ways alike
        assert m.fig.get_size_inches() * 25.4 == pytest.approx(P.SHEETS[want[0]])
        assert f"1:{want[1]} ({want[0]} sheet)" in words(m)
        x0, y0, x1, y1 = m.frame
        assert x0 < area[0] and y0 < area[1] and x1 > area[2] and y1 > area[3]
    assert P.choose((0, 0, 100, 80), 2000) == ("A3", 2000)
    with pytest.raises(SurveyError, match="does not fit an A0"):
        P.choose((0, 0, 700, 3000))
    with pytest.raises(SurveyError, match="1:500, 1:1000 or 1:2000"):
        P.choose((0, 0, 10, 10), 750)


def test_surface_plan_says_what_is_there_and_what_is_not():
    feats = [feat("p", at(20, 20, 90, 90), "Final pit"), feat("o", at(30, 30, 80, 80), "Old pit", "disturbed / excavated ground"),
             feat("r", LineString([(X0 + 5, Y0 - 100), (X0 + 115, Y0 - 100)]), "Road A", "road / track", "village road"),
             feat("s", LineString([(X0 + 5, Y0 - 110), (X0 + 115, Y0 - 110)]), "Road B", "road / track", "public road"),
             feat("m", Point(X0 + 5, Y0 - 5), "Pillar 1", P.MARKER), feat("far", at(5000, 5000, 5050, 5050), "Far away", "vegetation")]
    marks = [dict(name="Pillar 1", lat=24.5, lon=-75.0125)]
    m = P.surface_plan(context(feats, at(0, 0, 120, 120).bounds, markers=marks), dict(mine="Test mine"))
    t = words(m)
    assert "Test mine" in t and t.count("NOT STATED") == 3 and "none on this sheet" in t
    assert any("NO LEASE BOUNDARY" in q for q in t) and any("no elevation file was used" in q for q in t)
    assert {"village road", "public road", "disturbed / excavated ground", "marks and other points"} <= set(t)
    assert "Far away" not in t and "vegetation" not in t and "lease boundary" not in t               # only what is on the sheet
    assert "24°30'00.00\"N" in t and "75°00'45.00\"W" in t
    assert not any("contour every" in q for q in t) and m.left_out == 0
    spot = next(q for q in m.ax.texts if q.get_text() == "Final pit").get_position()                   # beside the old pit, not on it
    assert not feats[1]["geom"].contains(Point(spot))
    looks = P._looks(feats)
    a, b = looks["village road", True], looks["public road", True]
    assert a[0] == b[0] and a[3] != b[3]
    with_lease = P.surface_plan(context(feats + [feat("l", at(2, 2, 118, 118), "Lease", kind="lease boundary")], at(0, 0, 120, 120).bounds), {})
    assert "lease boundary" in words(with_lease) and not any("NO LEASE" in q for q in words(with_lease))


def test_names_that_do_not_fit_are_counted_and_long_notes_say_so():
    many = [feat(f"b{i}", at(50 + i, 50, 50.9 + i, 59), f"Building number {i}", "structure") for i in range(12)]
    m = P.surface_plan(context(many, at(0, 0, 120, 120).bounds), {})
    printed = sum(q.get_text().startswith("Building") for q in m.ax.texts)
    assert m.left_out == 12 - printed > 0 and any(q == f"{m.left_out} name(s) left out for space" for q in words(m))
    long = context(many, at(0, 0, 120, 120).bounds, contour_note=" ".join(["a long finding about this ground"] * 60))
    assert "… more notes in the app." in words(P.surface_plan(long, {}))
    marks = [dict(name=f"P{i}", lat=24.0, lon=75.0) for i in range(200)]
    t = words(P.surface_plan(context(many, at(0, 0, 120, 120).bounds, markers=marks), {}))
    left = next(int(q.split("; ")[-1].split()[0]) for q in t if "not listed" in q)
    assert left + sum(q == "24°00'00.00\"N" for q in t) == 200


def test_holes_stay_empty_whichever_way_they_are_drawn():
    """The top of a dump lies in the hole of its sides: filled by mistake, it would be shown as a side."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    outer, hole = [(0, 0), (90, 0), (90, 90), (0, 90)], [(30, 30), (60, 30), (60, 60), (30, 60)]
    for a in (outer, outer[::-1]):
        for b in (hole, hole[::-1]):
            m = P._Map("t", (0, 0, 90, 90), {}, context([], None), 1000, [])
            m.area(Polygon(a, [b]), "#ff0000", 1.0, z=5)
            canvas = FigureCanvasAgg(m.fig)
            canvas.draw()
            img = np.asarray(canvas.buffer_rgba())
            see = lambda x, y: tuple(img[img.shape[0] - 1 - int(q[1]), int(q[0])][:3]) if (q := m.ax.transData.transform((x, y))) is not None else None
            assert see(15, 45) == (255, 0, 0) and see(47, 43) == (255, 255, 255)


def test_seconds_never_reach_sixty():
    assert P._dms(24.999999999, "NS") == "25°00'00.00\"N" and P._dms(-0.5, "NS") == "0°30'00.00\"S"


def test_contours_of_a_sheet(tmp_path):
    x, y = grid()
    slope = T.inspect_dem(dem(tmp_path / "s.tif", 300 + x * 0.3), "DTM", "EGM96")              # 36 m of fall in 120 m
    area = at(30, 30, 90, 90).bounds
    c, note = P.ground_lines(slope, area)
    assert note == "" and c["interval"] == 2                                                    # 1 m would be 36 lines
    assert min(q["coords"][0][0] for q in c["lines"]) < area[0] - 5                             # they run on to the edge of the map
    assert P.ground_lines(slope, area, interval=5)[0]["interval"] == 5
    c, note = P.ground_lines(slope, at(60, 30, 180, 90).bounds)
    assert c and "covers 50 %" in note
    ctx = context([feat("a", at(60, 30, 110, 90))], at(60, 30, 180, 90).bounds, slope, contours=c, contour_note=note)
    text = " ".join(words(P.surface_plan(ctx, {})))
    assert "covers 50 %" in text and "contour every" in text and "reference EGM96" in text
    assert P.ground_lines(slope, at(500, 0, 600, 100).bounds) == (None, "No contours: the elevation file does not cover this area.")
    flat = T.inspect_dem(dem(tmp_path / "f.tif", np.full(x.shape, 300.2)), "DSM", "")
    c, note = P.ground_lines(flat, area)
    assert c is None and note.startswith("No contours: No contour falls in this area")
    assert any("No contour falls" in q for q in words(P.surface_plan(context([feat("a", at(30, 30, 90, 90))], area, flat, contour_note=note), {})))


@pytest.fixture
def plan(tmp_path):
    x, _y = grid()
    info = T.inspect_dem(dem(tmp_path / "p.tif", np.full(x.shape, 300.0)), "DTM", "EGM96")
    limit, dump = at(10, 10, 80, 80), at(85, 10, 118, 80)
    p = Y.plan(info, limit, DESIGN, 3, start="north", first_year="2027-28")
    ctx = context([feat("p", limit, "Final pit"), feat("d", dump, "Dump"), feat("h", at(20, 85, 30, 95), "Shed", "structure")],
                  None, info, pit="p", dump="d", limit=limit, dump_geom=dump, name="Final pit", when="2026-12-25 22:00:00")
    ctx["area"] = P.year_area(ctx, limit, dump)
    return p, ctx


def test_year_sheets_show_every_year_and_the_totals_of_the_plan(plan, tmp_path):
    p, ctx = plan
    pdf, pages = P.year_plan_pdf(ctx, tmp_path / "out" / "years", dict(mine="Test mine"), p)
    raw = pdf.read_bytes()
    assert len(pages) == 4 == len(re.findall(rb"/Type /Page\b", raw)) and {(q["sheet"], q["scale"]) for q in pages} == {("A3", 500)}
    w, h = map(float, re.search(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+)", raw).groups())
    assert (w / 72 * 25.4, h / 72 * 25.4) == pytest.approx((420, 297), abs=0.1)
    m = P.year_plan(ctx, {}, p, None)
    t = words(m)
    for y in p["years"]:
        assert y["year"] in [q.get_text() for q in m.ax.texts] and f"first dug in {y['year']}" in t               # named on its ground
    total = p["total"]
    assert {f"{total['rom_t']:,.0f}", f"{total['saleable_t']:,.0f}", f"{total['cover_m3']:,.0f}"} <= set(t)
    assert "waste dump" in t and "pit limit: Final pit" in t and "RL 291" in t and "NO LEASE BOUNDARY" not in " ".join(t)
    assert "not a mine plan" in " ".join(t) and "No haul road ramp" in " ".join(t)
    m = P.year_plan(ctx, {}, p, 1)
    t = words(m)
    two = sum(y["rom_t"] for y in p["years"][:2])
    assert f"{two:,.0f}" in t and p["years"][2]["year"] not in t and "dug in earlier years" in t
    assert "YEAR-WISE PLAN — END OF 2028-29" in t
    assert "dug in earlier years" not in words(P.year_plan(ctx, {}, p, 0))


def test_year_sheets_with_a_haul_road_and_waste_filled_back(plan):
    _p, ctx = plan
    d = dataclasses.replace(DESIGN, floor_rl=294, recovery_pct=40)
    p = Y.plan(ctx["dem"], ctx["limit"], d, 3, start="west", first_year="2027-28", road=HaulRoad(6, 10, 6, "east"), fill=Fill(300, 35, 8))
    assert p["total"]["backfill_m3"] > 500
    t = words(P.year_plan(ctx, {}, p, None))
    assert {"haul road 6 m wide, 1 in 10", "road RL 294", "filled to RL 300.0", "waste filled back by the end", "Filled m³",
            f"{p['total']['backfill_m3']:,.0f}"} <= set(t)
    one = " ".join(q.replace("•", " ").strip() for q in t)
    for f in p["findings"]:                                             # every remark is on the sheet, whole
        assert " ".join(f.split()) in " ".join(one.split()), f
    assert "more notes in the app" not in one
    first = words(P.year_plan(ctx, {}, p, 0))
    assert "waste filled back by then" not in first and not any(q.startswith("filled to") for q in first)
    assert "haul road, part not joined yet" in first and "haul road 6 m wide, 1 in 10" not in first      # dug from the west, entered from the east


def test_year_sheets_show_the_dump_growing(plan):
    p, ctx = plan
    assert "waste dump" in words(P.year_plan(ctx, {}, p, None))                 # a plan without the dump worked out: only its area
    add_dump(p, ctx["dem"], ctx["dump_geom"], Dump(309, 40, 5, 3), ctx["limit"])
    t = words(P.year_plan(ctx, {}, p, None))
    assert {"edge of the dump area", "waste dump: top and terraces", "waste dump: sides", "dump RL 309"} <= set(t) and "waste dump" not in t
    assert not any(q.startswith("put on the dump") for q in t)
    t = words(P.year_plan(ctx, {}, p, 0))
    assert "put on the dump in 2027-28" in t and "dump RL 305" in t


def test_the_lease_is_shown_when_it_costs_nothing(plan):
    _p, ctx = plan
    near = ctx["area"]
    for lease, wide in ((at(2, 2, 125, 95), True), (at(-400, -400, 600, 600), False)):
        got = P.year_area(dict(ctx, features=ctx["features"] + [feat("l", lease, kind="lease boundary")]), ctx["limit"], ctx["dump_geom"])
        assert (got != near) == wide and P.choose(got) == P.choose(near)


def test_many_years_still_fit_the_panel(plan):
    _p, ctx = plan
    p = Y.plan(ctx["dem"], ctx["limit"], DESIGN, 12, start="north", first_year="2027-28")
    t = words(P.year_plan(ctx, {}, p, None))
    assert len(p["years"]) == 12 and "first dug in 2027-28 (first)" in t and "first dug in 2038-39 (last)" in t
    assert "TOTAL" in t and f"{p['total']['rom_t']:,.0f}" in t and not any("do not fit" in q for q in t)
    m = P._Map("x", ctx["area"], {}, ctx, None, [])
    m.py -= 70                                         # thirty years, the most a plan can have, under a legend
    assert m.table(["Year", "a"], [[n, 1] for n in Y.year_names("2027-28", 30)] + [["TOTAL", 30]], (13, 14), size=5.3) == 0


def test_a_stopped_sheet_leaves_no_file(plan, tmp_path):
    p, ctx = plan

    def tick(f):
        if f > 0.4:
            raise RuntimeError("stopped")
    with pytest.raises(RuntimeError):
        P.year_plan_pdf(ctx, tmp_path / "stop" / "years", {}, p, tick=tick)
    assert list((tmp_path / "stop").iterdir()) == []


def test_a_photo_positioned_in_degrees_is_still_drawn_in_metres(tmp_path):
    import survey_synth as SS
    from affine import Affine
    from survey.session import SurveySession
    d = 0.5 / 111_000                                                                          # about half a metre a pixel
    img = SS.geotiff(tmp_path / "deg.tif", width=400, height=400, crs=4326, transform=Affine(d, 0, 75.0, 0, -d, 24.5), striped=False)
    ss = SurveySession()
    ss.open_image(img, tmp_path / "p" / "deg.mpsurvey")
    try:
        with pytest.raises(SurveyError, match="no accepted features"):
            ss.sheet_inputs()
        a = ss.project.add_feature("polygon", [[100, 100], [300, 100], [300, 300], [100, 300]], name="Yard", category="other")
        b = ss.project.add_feature("point", [[100, 100]], name="Pillar 1", category=P.MARKER)
        c = ss.project.add_feature("polygon", [[10, 10], [30, 10], [30, 30]], name="Not accepted", category="other")
        for u in (a, b):
            ss.project.set_status(u, "accepted")
        ctx = ss.sheet_inputs(area=a)
        assert "326" in ctx["crs_label"] and {f["uid"] for f in ctx["features"]} == {a, b} and c not in str(ctx["features"])
        x0, y0, x1, y1 = ctx["area"]
        assert y1 - y0 == pytest.approx(100, rel=0.01) and x1 - x0 == pytest.approx(100 * np.cos(np.radians(24.5)), rel=0.01)
        assert (ctx["markers"][0]["lat"], ctx["markers"][0]["lon"]) == pytest.approx((24.5 - 100 * d, 75.0 + 100 * d), abs=1e-9)
        pdf, (page,) = P.surface_plan_pdf(dict(ctx, contours=None, contour_note=""), tmp_path / "deg", ss.sheet())
        assert pdf.is_file() and page["sheet"] == "A3" and page["scale"] == 1000             # 100 m is 200 mm at 1:500
    finally:
        ss.close()


def test_the_contours_are_seen_inside_the_areas(tmp_path):
    """The fill of an accepted area lies under the contours: on a real quarry both pits were blank, because the fill covered every line in them."""
    from matplotlib.colors import to_rgba
    x, y = grid()
    d = T.inspect_dem(dem(tmp_path / "pit.tif", 300 - 12 * np.exp(-((x - 60) ** 2 + (y - 60) ** 2) / 500)))
    area = at(0, 0, 120, 120).bounds
    c, note = P.ground_lines(d, area)
    feats = [feat("p", at(30, 30, 90, 90), "Pit"), feat("w", at(50, 50, 70, 70), "Pond", "water (candidate)"), feat("s", at(35, 75, 45, 85), "Heap", "stockpile (candidate)")]
    m = P.surface_plan(context(feats, area, d, contours=c, contour_note=note), {})
    lines = [q.get_zorder() for q in m.ax.lines if to_rgba(q.get_color()) == to_rgba(P.CONTOUR)]
    fills = [q for q in m.ax.patches if q.get_facecolor()[3] > 0 or q.get_hatch()]
    edges = [q.get_zorder() for q in m.ax.patches if q.get_facecolor()[3] == 0 and not q.get_hatch()]
    assert len(lines) > 5 and len(fills) == 3 and max(q.get_zorder() for q in fills) < min(lines) and max(lines) < min(edges)
