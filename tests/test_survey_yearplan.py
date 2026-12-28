"""The year-wise draft (survey.yearplan) against pits worked out by hand: level benches, sloping faces, cover dug in its
own benches ahead of the mineral, an old pit, years that never pass their target and add up to the whole, a separate
check of every year-end face, dump room, and refusals when something is not stated. Small made-up ground only."""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).parent))
from survey import terrain as T  # noqa: E402
from survey import yearplan as Y  # noqa: E402
from survey.backfill import Fill  # noqa: E402
from survey.haulroad import HaulRoad  # noqa: E402
from survey.wastedump import Dump, Heap, add_dump, dump_foot, dump_shapes, dumped  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_terrain import HEAP_M3, at, dem, grid  # noqa: E402

PIT = at(10, 10, 110, 110)                                         # 100 × 100 m
HARD = Y.Design(floor_rl=288, bench_h=3, berm_w=5, face_deg=90, cover_m=0, density=2.5, recovery_pct=80)


@pytest.fixture
def flat(tmp_path):
    x, _y = grid()
    return T.inspect_dem(dem(tmp_path / "flat.tif", np.full(x.shape, 300.0)), "DTM", "EGM96")


def squares(*sides):
    return sum(v * v for v in sides)


def test_benches_of_a_square_pit_by_hand(flat):
    p = Y.plan(flat, PIT, HARD, 1, start="north")
    r, = p["years"]
    assert r["mineral_m3"] == pytest.approx(3 * squares(100, 90, 80, 70), rel=1e-6)       # 5 m berms on every side
    assert r["rom_t"] == pytest.approx(r["mineral_m3"] * 2.5) and r["saleable_t"] == pytest.approx(r["rom_t"] * 0.8)
    assert r["deepest_rl"] == 288 and r["cover_m3"] == 0 and r["waste_m3"] == pytest.approx(r["mineral_m3"] * 0.2)
    assert any("standing in the walls" in f and "26 %" in f for f in p["findings"])        # 1 − 29400 / 40000
    assert any("No haul road ramp" in f for f in p["findings"])
    slope = Y.plan(flat, PIT, dataclasses.replace(HARD, face_deg=45), 1, start="north")["years"][0]
    assert slope["mineral_m3"] == pytest.approx(3 * squares(97, 81, 65, 49), rel=1e-6)     # half a face in, then 5 + 3 m
    sloped = sum((a * a + b * b + a * b) for a, b in ((100, 94), (84, 78), (68, 62), (52, 46)))   # the true frustums
    assert slope["mineral_m3"] == pytest.approx(sloped, rel=2e-3)


def test_cover_is_dug_in_its_own_benches_ahead_of_the_mineral(flat):
    d = dataclasses.replace(HARD, cover_m=3, topsoil_m=0.5, cover_bench_h=1.5, cover_berm_w=2, cover_face_deg=90, ahead_m=4, swell=1.25)
    p = Y.plan(flat, PIT, d, 1, start="north")
    r, = p["years"]
    assert r["cover_m3"] == pytest.approx(1.5 * squares(100, 96), rel=1e-6)
    assert r["topsoil_m3"] == pytest.approx(0.5 * 100 ** 2, rel=1e-6)
    assert r["mineral_m3"] == pytest.approx(3 * squares(88, 78, 68), rel=1e-6)             # 2 m berm + 4 m ahead, from RL 297
    waste = r["mineral_m3"] * 0.2
    assert r["dump_room_m3"] == pytest.approx((r["cover_m3"] - r["topsoil_m3"] + waste) * 1.25)
    assert r["topsoil_room_m3"] == pytest.approx(r["topsoil_m3"] * 1.25)


def test_an_old_pit_has_no_cover_and_needs_no_new_berm(tmp_path):
    x, y = grid()
    old = at(40, 40, 80, 80)
    z = np.where((x > 40) & (x < 80) & (y > 40) & (y < 80), 291.0, 300.0)                  # 9 m deep, upright walls
    d = T.inspect_dem(dem(tmp_path / "old.tif", z), "DTM")
    des = dataclasses.replace(HARD, cover_m=3, cover_bench_h=3, cover_berm_w=3, cover_face_deg=90, ahead_m=3)
    p = Y.plan(d, PIT, des, 1, worked=[old])
    r, = p["years"]
    assert r["cover_m3"] == pytest.approx(3 * (100 ** 2 - 40 ** 2), rel=1e-6)
    ring = 94 ** 2 - 40 ** 2                                                                # RL 297 → 294, 3 m behind the cover
    assert r["mineral_m3"] == pytest.approx(3 * (ring + 84 ** 2 - 40 ** 2 + 74 ** 2), rel=1e-6)
    few = Y.plan(d, PIT, des, 4, worked=[old])
    first = few["grid"]["ends"][0][0] < few["grid"]["head"] - 1e-6
    assert first[(few["grid"]["ground"].worked)].any()                                     # it starts in the old pit
    with pytest.raises(SurveyError, match="start from the old pit"):
        Y.plan(d, PIT, des, 1)


def _rough(tmp_path):
    x, y = grid()
    rng = np.random.default_rng(5)
    z = 302 + 4 * np.sin(x / 23) + 3 * np.cos(y / 31) + rng.normal(0, 0.1, x.shape)
    z[(x - 60) ** 2 + (y - 55) ** 2 < 20 ** 2] = 293.0                                      # an old pit with steep walls
    return T.inspect_dem(dem(tmp_path / "rough.tif", z), "DSM"), at(38, 33, 82, 77)


def test_years_keep_to_the_target_add_up_and_are_safe_every_year(tmp_path):
    d, old = _rough(tmp_path)
    des = dataclasses.replace(HARD, floor_rl=287, face_deg=70, berm_w=4, cover_m=2, cover_bench_h=1, cover_berm_w=1.5,
                              cover_face_deg=60, ahead_m=3, min_width=8)
    p = Y.plan(d, PIT, des, 5, worked=[old], first_year="2027-28", target_t=30_000, max_t=32_000)
    assert [r["year"] for r in p["years"]][:2] == ["2027-28", "2028-29"]
    for r in p["years"]:
        assert 0 < r["rom_t"] <= 30_000 * (1 + 1e-9) and not r["over_limit"]
    assert all(r["rom_t"] > 0.93 * 30_000 for r in p["years"][:-1])                        # close to the target, never above
    assert p["total"]["rom_t"] + p["left_t"] == pytest.approx(p["holds_t"], abs=2)
    g, head, ends = (p["grid"][k] for k in ("ground", "head", "ends"))
    before = (head, np.zeros(head.shape))
    ok = np.isfinite(g.z)
    for rock, cov in ends:
        assert (rock[ok] <= before[0][ok] + 1e-6).all() and (cov >= before[1] - 1e-6).all()  # nothing is put back
        assert Y.faces_ok(g, des, head, rock)
        dug = head - rock > 1e-6
        assert (cov[dug & ~g.worked & ok] == pytest.approx(2.0))                             # no mineral under uncut cover
        before = (rock, cov)
    assert not any("INTERNAL" in f for f in p["findings"]) and any("DSM" in f for f in p["findings"])
    thin = [r for r in p["years"] if r["advance_m"] < 8]                                   # narrower than the stated 8 m
    assert bool(thin) == any("moves out less than the 8 m" in f for f in p["findings"]) and all(r["advance_m"] > 0 for r in p["years"])
    spoilt = ends[-1][0].copy()                                                             # the check does notice a bad face
    i, j = np.argwhere((head - spoilt > 1e-6) & g.inside)[0]
    spoilt[i, j] -= 3.5
    assert not Y.faces_ok(g, des, head, spoilt)


def test_sharing_the_pit_a_limit_and_a_pit_that_runs_out(flat):
    even = Y.plan(flat, PIT, HARD, 4, start="west")
    t = [r["rom_t"] for r in even["years"]]
    assert len(t) == 4 and sum(t) == pytest.approx(even["holds_t"]) and max(t) < 1.1 * min(t)
    capped = Y.plan(flat, PIT, HARD, 4, start="west", max_t=40_000)
    assert max(r["rom_t"] for r in capped["years"]) <= 40_000 and capped["left_t"] > 50_000
    assert any("leaves" in f and "after the plan" in f for f in capped["findings"])
    short = Y.plan(flat, PIT, HARD, 10, start="west", target_t=60_000)
    assert len(short["years"]) == 4 and any("worked out in Year 4" in f for f in short["findings"])
    xs = [np.nonzero(e[0] < even["grid"]["head"] - 1e-6)[1].max() for e in even["grid"]["ends"]]
    assert xs == sorted(xs) and xs[0] < xs[-1]                                               # it moves from west to east


def test_shared_years_do_not_leave_the_shortfalls_to_the_last(flat):
    """Every year ends a little short, because the working moves in steps. Those tonnes are spread, not left for the last year."""
    for n, start in ((20, "west"), (7, "north")):
        p = Y.plan(flat, PIT, HARD, n, start=start)
        t = [y["rom_t"] for y in p["years"]]
        assert len(t) == n and sum(t) == pytest.approx(p["holds_t"]) and p["target_t"] == pytest.approx(p["holds_t"] / n)
        assert min(t) > 0.98 * p["target_t"] and max(t) < 1.025 * p["target_t"], (n, t)       # was 8 % short to 4 % over in 20 years
    most = p["holds_t"] / 7 * 1.02
    assert all(y["rom_t"] <= most * (1 + 1e-9) for y in Y.plan(flat, PIT, HARD, 7, start="north", max_t=most)["years"])


def test_missing_heights_are_left_standing(tmp_path):
    x, y = grid()
    z = np.full(x.shape, 300.0)
    z[(x > 55) & (x < 65) & (y > 55) & (y < 65)] = -10000
    d = T.inspect_dem(dem(tmp_path / "gap.tif", z), "DTM")
    p = Y.plan(d, PIT, HARD, 1, start="north")
    assert any("No height data over 100 m²" in f for f in p["findings"])
    rock = p["grid"]["ends"][0][0]
    g = p["grid"]["ground"]
    assert not np.isfinite(rock[~np.isfinite(g.z) | (g.z == np.inf)]).any()
    assert p["years"][0]["mineral_m3"] < 3 * (squares(100, 90, 80, 70) - 4 * 100)


def test_what_is_not_stated_is_refused(flat):
    for kw, why in ((dict(bench_h=None), "bench height"), (dict(cover_m=2.0), "bench height in the cover"),
                    (dict(recovery_pct=0), "recovery"), (dict(face_deg=20), "slope of the bench face"),
                    (dict(cover_m=1.0, topsoil_m=2.0), "topsoil")):
        with pytest.raises(SurveyError, match=why):
            Y.plan(flat, PIT, dataclasses.replace(HARD, **kw), 1, start="north")
    with pytest.raises(SurveyError, match="more than the yearly limit"):
        Y.plan(flat, PIT, HARD, 1, start="north", target_t=10, max_t=5)
    with pytest.raises(SurveyError, match="no mineral can be dug"):
        Y.plan(flat, PIT, dataclasses.replace(HARD, floor_rl=301), 1, start="north")
    with pytest.raises(SurveyError, match="too large to draw"):
        Y.plan(flat, PIT, HARD, 1, start="north", max_cells=900)
    with pytest.raises(SurveyError, match="not a plan year"):
        Y.year_names("27-28", 2)
    assert Y.year_names("2099", 2) == ["2099-00", "2100-01"] and Y.year_names("", 2) == ["Year 1", "Year 2"]


def test_the_years_as_polygons(flat):
    p = Y.plan(flat, PIT, HARD, 2, start="north")
    total = 0
    for i in range(2):
        s = Y.year_shapes(p, i)
        assert {q["rl"] for q in s} <= {288, 291, 294, 297} and all(q["geom"].is_valid for q in s)
        assert sum(q["geom"].area for q in s) == pytest.approx(p["years"][i]["area_m2"], rel=0.02)
        assert all(PIT.buffer(0.6).covers(q["geom"]) for q in s)
        total += len(s)
    assert total >= 8


def test_the_years_along_a_section_match_the_pit(flat, tmp_path):
    from shapely.geometry import LineString
    from survey import contours as C
    from survey import drawings as D
    from test_survey_terrain import X0, Y0
    d = dataclasses.replace(HARD, cover_m=3, cover_bench_h=3, cover_berm_w=3, cover_face_deg=90, ahead_m=4)
    p = Y.plan(flat, PIT, d, 3, start="west", first_year="2027")
    line = LineString([(X0 + 2, Y0 - 60), (X0 + 118, Y0 - 60)])
    s = C.section(flat, line, "Section A", years_of=lambda *a: Y.section_years(p, *a))
    assert [y["year"] for y in s["years"]] == ["2027-28", "2028-29", "2029-30"]
    assert sum(y["cover_m2"] for y in s["years"]) == pytest.approx(3 * 100, abs=2)           # the whole width, 3 m deep
    assert sum(y["mineral_m2"] for y in s["years"]) == pytest.approx(3 * (92 + 82 + 72), abs=6)  # benches from RL 297
    assert min(min(q["bottom"]) for y in s["years"] for q in y["pieces"]) == 288
    first = [q["chainage"][0] for q in s["years"][0]["pieces"]]
    last = [q["chainage"][-1] for q in s["years"][2]["pieces"]]
    assert min(first) == pytest.approx(8, abs=0.6) and max(last) == pytest.approx(108, abs=0.6)
    pdf, info = D.sections_pdf([s], flat, tmp_path / "s", {}, {"north": 0.0, "frame": None, "polygons": []})
    assert pdf.is_file() and info[0]["scale"] == 500
    import ezdxf
    doc = ezdxf.readfile(str(D.sections_dxf([s], flat, tmp_path / "s")))
    assert {"MP_SECTION_2027-28", "MP_SECTION_2029-30_COVER"} <= {q.dxf.layer for q in doc.modelspace().query("LWPOLYLINE")}
    far = C.section(flat, LineString([(X0 + 2, Y0 - 3), (X0 + 118, Y0 - 3)]), "B", years_of=lambda *a: Y.section_years(p, *a))
    assert far["years"] == [] and any("digs or dumps nothing" in w for w in far["warnings"])


def test_opened_ground_year_ends_and_a_plan_worked_out_again(flat):
    p = Y.plan(flat, PIT, HARD, 3, start="north")
    got = Y.opened(p)
    assert {i for i, _q in got} == {0, 1, 2} and sum(q.area for _i, q in got) == pytest.approx(100 ** 2, rel=0.01)
    assert not any(a.intersection(b).area > 0.01 for n, (_i, a) in enumerate(got) for _j, b in got[n + 1:])
    end = Y.end_shapes(p, 2)
    assert {q["rl"] for q in end} == {288, 291, 294, 297} and sum(q["geom"].area for q in end) == pytest.approx(100 ** 2, rel=0.01)
    assert next(q["geom"].area for q in end if q["rl"] == 288) == pytest.approx(70 ** 2, rel=0.01)
    rec = {k: p[k] for k in ("design", "asked_years", "start", "years", "total")} | {"typed": {"target_t": "", "first_year": ""}}
    again = Y.replan(flat, PIT, [], rec)
    assert again["total"] == p["total"]
    with pytest.raises(SurveyError, match="does not come out the same"):
        Y.replan(flat, PIT, [], rec | {"years": [dict(y, rom_t=y["rom_t"] + (50 if i else -50)) for i, y in enumerate(rec["years"][:2])] + rec["years"][2:]})


# ------------------------------------------------------------------------------------- haul road and backfilling
ROAD = HaulRoad(width=8, grade=10, radius=8, side="north")
TWO = dataclasses.replace(HARD, floor_rl=294)                       # two benches: 100 and 90 m square


def test_a_haul_road_keeps_its_gradient_width_and_benches(flat):
    p = Y.plan(flat, PIT, TWO, 2, start="north", road=ROAD)
    r, g, way = p["road"], p["grid"]["ground"], p["grid"]["road"]
    x, y, rl, along = np.array(r["line"]).T
    assert rl[0] == pytest.approx(300, abs=0.01) and rl[-1] == 294 and r["reached"] and r["bottom"] == 294
    step, down = np.diff(along), -np.diff(rl)
    assert (down >= -1e-9).all() and (down <= step / 10 + 1e-6).all()                       # never steeper than 1 in 10, never up again
    assert np.hypot(np.diff(x), np.diff(y)) == pytest.approx(step, abs=0.02)
    assert r["length_m"] == pytest.approx(along[-1], abs=0.001) and 60 <= r["length_m"] <= 60 + 40                    # 6 m down, and level across the berm
    assert y[0] == pytest.approx(PIT.bounds[3], abs=0.6) and x[0] == pytest.approx(PIT.centroid.x, abs=0.6)       # in from the north
    end = Y.surface(g, Y.Design(**p["design"]), *p["grid"]["ends"][-1])
    turn = np.gradient(np.unwrap(np.arctan2(np.gradient(y), np.gradient(x))), along)
    assert abs(turn[2:-2]).max() <= 1 / 8 * 1.15
    for i in range(5, len(x) - 5, 5):                                                       # clear over its full width
        nx, ny = -(y[i + 1] - y[i - 1]), x[i + 1] - x[i - 1]
        for k in np.linspace(-3.5, 3.5, 8) / np.hypot(nx, ny):
            c, q = int((x[i] + k * nx - g.surf.x0) / g.surf.dx), int((g.surf.y0 - y[i] - k * ny) / g.surf.dy)
            assert end[q, c] == pytest.approx(rl[i], abs=0.35), (i, k)
    for rock, _cov in p["grid"]["ends"]:
        assert Y.faces_ok(g, TWO, p["grid"]["head"], rock)
    bare = Y.plan(flat, PIT, TWO, 2, start="north")
    assert bare["total"]["rom_t"] == pytest.approx(r["without_t"], rel=1e-6) and p["total"]["rom_t"] < bare["total"]["rom_t"]
    assert p["years"][-1]["road_rl"] == 294 and p["years"][0]["road_rl"] <= 300
    said = " ".join(p["findings"])
    assert "Haul road 8 m wide at 1 in 10" in said and "Metalliferous Mines Regulations" in said and "No haul road ramp" not in said
    shape = Y.road_shape(p)
    assert shape["geom"].area == pytest.approx(8 * r["length_m"], rel=0.03) and shape["rl"] == 294
    assert "road" in {q["what"] for q in Y.end_shapes(p, 1)} and all(q["rl"] is None for q in Y.end_shapes(p, 1) if q["what"] == "road")
    cells = way.on.sum() * g.area                                                           # with every cell it touches and a round end
    assert shape["geom"].area <= cells <= shape["geom"].area + r["length_m"] * g.cell + 4 ** 2 * np.pi / 2 + 10


def test_haul_road_where_asked_and_refused_where_it_cannot_be(flat):
    x0, y0, x1, y1 = PIT.bounds
    p = Y.plan(flat, PIT, TWO, 1, start="north", road=HaulRoad(8, 10, 8, at=(x1 + 3, y0 + 40)))
    assert p["road"]["line"][0][:2] == pytest.approx((x1, y0 + 40), abs=0.6)
    for bad, why in ((dict(width=None), "State the width"), (dict(grade=None), "State the gradient"), (dict(grade=2), "between 5 and 40"),
                     (dict(radius=4), "cannot turn"), (dict(side=""), "Choose where")):
        with pytest.raises(SurveyError, match=why):
            Y.plan(flat, PIT, TWO, 1, road=dataclasses.replace(ROAD, **bad))
    with pytest.raises(SurveyError, match="room to turn|hardly anything"):                  # 24 m pit, 8 m road
        Y.plan(flat, at(40, 40, 64, 64), TWO, 1, start="north", road=ROAD)
    steep = Y.plan(flat, at(20, 20, 70, 70), HARD, 1, start="north", road=dataclasses.replace(ROAD, grade=12))      # too small to go down 12 m
    assert not steep["road"]["reached"] and steep["years"][-1]["deepest_rl"] == steep["road"]["bottom"] > 288
    assert any("no floor below" in f for f in steep["findings"])


ONE = dataclasses.replace(HARD, floor_rl=294, bench_h=6, recovery_pct=20, swell=1.25)
FILL = Fill(top_rl=305, slope_deg=45, keep_m=10)


def test_backfilling_by_hand(flat, tmp_path):
    """One 6 m bench over 100 × 100 m, dug from the west in two equal years. In the second year the first 50 m are worked out; 10 m are
    kept free, so 40 m can be filled: level at the old ground, and a 45° slope of 6 m towards the digging."""
    from shapely.geometry import LineString
    from survey import contours as C
    from survey import drawings as D
    from test_survey_terrain import X0, Y0
    p = Y.plan(flat, PIT, ONE, 2, start="west", fill=FILL)
    a, b = p["years"]
    room = 100 * (34 * 6 + 6 * 6 / 2)
    assert a["backfill_m3"] == 0 and a["dump_room_m3"] == a["waste_loose_m3"] == pytest.approx(30_000 * 0.8 * 1.25, rel=0.01)
    assert b["backfill_m3"] == pytest.approx(room, rel=0.03) and b["dump_room_m3"] == pytest.approx(b["waste_loose_m3"] - b["backfill_m3"])
    assert p["total"]["backfill_m3"] == b["backfill_m3"]
    assert any("goes back into the worked-out pit" in f for f in p["findings"]) and any("14(4)" in f for f in p["findings"])
    assert Y.fill_shapes(p, 0) == []
    q, = Y.fill_shapes(p, 1)
    assert q["rl"] == pytest.approx(300, abs=0.01) and q["geom"].area == pytest.approx(40 * 100, rel=0.03)      # never above the old ground
    assert q["geom"].bounds[2] <= PIT.bounds[0] + 40 + 0.6
    line = LineString([(X0 + 2, Y0 - 60), (X0 + 118, Y0 - 60)])
    s = C.section(flat, line, "Section A", years_of=lambda *v: Y.section_years(p, *v))
    assert [y["fill_m2"] for y in s["years"]] == pytest.approx([0, room / 100], abs=6)
    pdf, _info = D.sections_pdf([s], flat, tmp_path / "s", {}, {"north": 0.0, "frame": None, "polygons": []})
    import ezdxf
    doc = ezdxf.readfile(str(D.sections_dxf([s], flat, tmp_path / "s")))
    on = {e.dxf.layer for e in doc.modelspace().query("LWPOLYLINE")}
    assert pdf.is_file() and f"MP_SECTION_{b['year']}_FILL".replace(" ", "_") in on
    little = Y.plan(flat, PIT, dataclasses.replace(ONE, recovery_pct=90), 2, start="west", fill=FILL)["years"][1]
    assert little["backfill_m3"] == pytest.approx(little["waste_loose_m3"], rel=1e-3) and little["dump_room_m3"] == pytest.approx(0, abs=5)
    for bad, why in ((dict(top_rl=None), "State the top of the fill"), (dict(slope_deg=60), "between 10 and 45"), (dict(top_rl=290), "not above")):
        with pytest.raises(SurveyError, match=why):
            Y.plan(flat, PIT, ONE, 2, fill=dataclasses.replace(FILL, **bad))
    with pytest.raises(SurveyError, match="swell factor"):
        Y.plan(flat, PIT, dataclasses.replace(ONE, swell=None), 2, fill=FILL)


def test_fill_keeps_off_the_road_and_the_plan_comes_out_the_same_again(flat, tmp_path):
    d = dataclasses.replace(ONE, floor_rl=294, bench_h=3)
    road = dataclasses.replace(ROAD, side="east")
    p = Y.plan(flat, PIT, d, 3, start="west", road=road, fill=FILL)
    fills, way = p["grid"]["fills"], p["grid"]["road"]
    assert p["total"]["backfill_m3"] > 1000 and all((now >= was).all() for was, now in zip(fills, fills[1:]))
    assert all((t[way.on] == 0).all() for t in fills)
    assert all(y["backfill_m3"] + y["dump_room_m3"] == pytest.approx(y["waste_loose_m3"]) for y in p["years"])
    rec = {k: p[k] for k in ("design", "asked_years", "start", "years", "total")} | {
        "typed": {"target_t": "", "first_year": ""}, "road_spec": dataclasses.asdict(road), "fill_spec": dataclasses.asdict(FILL)}
    again = Y.replan(flat, PIT, [], json.loads(json.dumps(rec)))
    assert again["total"] == p["total"] and again["road"]["line"] == p["road"]["line"]
    import ezdxf
    from survey import drawings as D
    out = D.plan_dxf([(y["year"], Y.year_shapes(p, i)) for i, y in enumerate(p["years"])], PIT, None, flat, tmp_path / "p", "t",
                     Y.road_shape(p), [(y["year"], Y.fill_shapes(p, i)) for i, y in enumerate(p["years"])])
    m = ezdxf.readfile(str(out)).modelspace()
    centre, = m.query('POLYLINE[layer=="MP_HAUL_ROAD"]')
    assert [v.dxf.location.z for v in centre.vertices] == pytest.approx([q[2] for q in p["road"]["line"]])
    assert len(m.query('LWPOLYLINE[layer=="MP_HAUL_ROAD_EDGE"]')) == 1
    assert {round(e.dxf.elevation) for e in m.query("LWPOLYLINE") if e.dxf.layer.startswith("MP_FILL_")} == {300}


def test_year_colours_are_never_used_twice():
    from survey.drawings import year_colours
    for n in (1, 5, 8, 9, 30):
        assert len(set(year_colours(n))) == n


# ------------------------------------------------------------------------------------------------- the waste dump
YARD = at(30, 30, 90, 90)                                          # 60 m square


def frustum(a, b, h):
    return h / 3 * (a * a + b * b + a * b)


def test_a_dump_without_and_with_terraces_by_hand(flat):
    from math import atan, degrees
    plain = Heap(flat, YARD, Dump(306.0, degrees(atan(0.5))))                               # sides 1 in 2, 6 m high
    assert plain.rooms == [pytest.approx(HEAP_M3, rel=0.01)] and plain.levels == [306]
    h = Heap(flat, YARD, Dump(306, 45, 3, 4))                                               # 3 m up, 4 m back, 3 m up
    assert h.levels == [303, 306] and h.rooms == pytest.approx([frustum(60, 54, 3), frustum(60, 54, 3) + frustum(46, 40, 3)], rel=1e-3)
    row, col = np.array(h.z.shape) // 2
    x = h.surf.centres()[0]
    line = h.tops[-1][row][(x > x[col] - 30) & (x < x[col] + 30)]
    assert (np.abs(line - 303) < 0.01).sum() * h.cell == pytest.approx(2 * 4, abs=1.1) and (np.abs(line - 306) < 0.01).sum() * h.cell == pytest.approx(40, abs=1.1)
    assert h.higher(h.rooms[-1] + 1000) == 309 and h.higher(1e6) is None
    wide = Heap(flat, YARD, Dump(306, 45, 3, 4), width=45)                                  # 45 m machines do not fit on 40 m
    assert wide.rooms[-1] == pytest.approx(wide.rooms[0], rel=1e-6) and wide.rooms[0] == pytest.approx(h.rooms[0], rel=1e-6)
    for bad, why in ((dict(slope_deg=80), "side slope"), (dict(lift_m=None), "State the height of the dump's terraces"), (dict(berm_m=None), "State the width"),
                     (dict(top_rl=None), "State the top level"), (dict(start="up"), "where the dumping starts"), (dict(top_rl=299), "Nothing fits")):
        with pytest.raises(SurveyError, match=why):
            Heap(flat, YARD, dataclasses.replace(Dump(306, 45, 3, 4), **bad))


def test_a_dump_grows_from_its_side_and_the_separate_check_sees_faults(flat):
    h = Heap(flat, YARD, Dump(306, 45, 3, 4, "west"))
    rows = h.build([4000, 4000, 20000])
    assert [r["dump_m3"] for r in rows] == pytest.approx([4000, 4000, h.rooms[-1] - 8000], abs=2)          # the last year does not fit
    assert [r["dump_rl"] for r in rows] == [303, 303, 306] and rows[0]["dump_area_m2"] < rows[1]["dump_area_m2"] < rows[2]["dump_area_m2"] + 1
    assert rows[2]["dump_ready_m2"] == rows[2]["dump_area_m2"] == pytest.approx(3600)
    X = h.surf.centres()[0]
    first = np.nonzero((h.years[0] > 300.05).any(axis=0))[0]
    assert X[first[0]] == pytest.approx(YARD.bounds[0], abs=0.6) and X[first[-1]] < YARD.bounds[0] + 35       # from the west, tipping face included
    assert all((b >= a).all() for a, b in zip([h.z, *h.years], h.years)) and all(h.shape_ok(t) for t in h.years + h.tops)
    steep = np.where(h.ok, 303.0, 300.0)                                                    # upright sides
    no_terrace = Heap(flat, YARD, Dump(306, 45)).tops[-1]
    assert not h.shape_ok(steep) and not h.shape_ok(no_terrace) and not h.shape_ok(np.where(h.tops[-1] > 305.9, 307, h.tops[-1]))


def test_dumps_on_rough_ground_keep_slope_terraces_and_volume(tmp_path):
    x, y = grid()
    rng = np.random.default_rng(7)
    for n in range(6):
        z = 300 + 3 * np.sin(x / rng.uniform(15, 50)) + 0.06 * n * y + rng.normal(0, 0.05, x.shape)
        if n % 2:
            z[90:100, 90:110] = -10000
        info = T.inspect_dem(dem(tmp_path / f"r{n}.tif", z), "DTM")
        h = Heap(info, at(12, 14, 100, 95), Dump(float(np.median(z)) + 9, 34, 4, 3, "south-east"), width=6 * (n > 2))
        got = [r["dump_m3"] for r in h.build([h.rooms[-1] * v for v in (0.2, 0.35, 0.3)])]
        assert got == pytest.approx([h.rooms[-1] * v for v in (0.2, 0.35, 0.3)], rel=2e-3), n
        assert all(h.shape_ok(t) for t in h.years + h.tops), n
        assert (h.no_data_m2 > 0) == bool(n % 2) and max(np.diff(h.levels)) <= 4 and h.levels[0] <= h.foot + 4


def test_the_plan_puts_its_waste_on_the_dump(flat, tmp_path):
    from shapely.geometry import LineString
    from survey import contours as C
    from survey import drawings as D
    from test_survey_terrain import X0, Y0
    pit, yard = at(5, 10, 60, 110), at(65, 10, 118, 110)
    d = dataclasses.replace(HARD, floor_rl=294, swell=1.3, cover_m=3, topsoil_m=0.5, cover_bench_h=3, cover_berm_w=3, cover_face_deg=90, ahead_m=4, min_width=8)
    spec = Dump(312, 37, 4, 3)
    p = Y.plan(flat, pit, d, 3, start="west", first_year="2027-28")
    heap = add_dump(p, flat, yard, spec, pit)
    assert [y["dump_m3"] for y in p["years"]] == pytest.approx([y["dump_room_m3"] for y in p["years"]], rel=1e-3)
    assert p["total"]["dump_m3"] == pytest.approx(heap.volume(heap.years[-1])) and p["years"][-1]["dump_rl"] <= 312
    said = " ".join(p["findings"])
    assert "37(1)" in said and "14(4)" in said and "can be planted" in said and "is full" not in said and "INTERNAL" not in said
    flats = [q for q in dump_shapes(p, 2) if q["what"] == "flat"]
    assert {q["rl"] for q in flats} <= set(heap.levels) and sum(q["geom"].area for q in dump_shapes(p, 2)) == pytest.approx(p["years"][2]["dump_area_m2"], rel=0.02)
    assert dumped(p, 0) and all(yard.buffer(1).covers(g) for g in dumped(p, 0))
    s = C.section(flat, LineString([(X0 + 2, Y0 - 60), (X0 + 119, Y0 - 60)]), "Section A", years_of=lambda *v: Y.section_years(p, *v))
    row = int((heap.surf.y0 - (Y0 - 60)) / heap.surf.dy)
    assert sum(y["dump_m2"] for y in s["years"]) == pytest.approx(float((heap.years[-1] - heap.z)[row][heap.ok[row]].sum() * heap.cell), rel=0.03)
    assert D._rl_range(s, 0)[1] == pytest.approx(p["years"][-1]["dump_rl"], abs=0.01)                          # the sheet reaches above the ground
    import ezdxf
    doc = ezdxf.readfile(str(D.sections_dxf([s], flat, tmp_path / "s")))
    assert "MP_SECTION_2027-28_DUMP" in {e.dxf.layer for e in doc.modelspace().query("LWPOLYLINE")}
    assert D.sections_pdf([s], flat, tmp_path / "s", {}, {"north": 0.0, "frame": None, "polygons": []})[0].is_file()
    out = D.plan_dxf([(y["year"], Y.year_shapes(p, i)) for i, y in enumerate(p["years"])], pit, yard, flat, tmp_path / "p", "t",
                     dumps=[(y["year"], dump_shapes(p, i), dump_foot(p, i)) for i, y in enumerate(p["years"])])
    m = ezdxf.readfile(str(out)).modelspace()
    assert {round(e.dxf.elevation, 3) for e in m.query('LWPOLYLINE[layer=="MP_DUMP_2029-30"]')} == {q["rl"] for q in flats}
    foot, = m.query('POLYLINE[layer=="MP_DUMP_2029-30_FOOT"]')
    assert foot.is_closed and {round(v.dxf.location.z, 2) for v in foot.vertices} == {300.0}
    rec = {k: p[k] for k in ("design", "asked_years", "start", "years", "total")} | {
        "typed": {"target_t": "", "first_year": "2027-28"}, "dump_spec": dataclasses.asdict(spec)}
    again = Y.replan(flat, pit, [], json.loads(json.dumps(rec)), yard)
    assert [y["dump_m3"] for y in again["years"]] == [y["dump_m3"] for y in p["years"]]


def test_what_is_said_about_a_dump(flat):
    d = dataclasses.replace(HARD, floor_rl=291, swell=1.3)
    plan = lambda **k: Y.plan(flat, at(5, 10, 60, 110), dataclasses.replace(d, **k), 3, start="north")

    def said(area, spec, lease=None, **k):
        p = plan(**k)
        add_dump(p, flat, area, spec, at(5, 10, 60, 110), lease)
        return p, " ".join(p["findings"])
    p, t = said(at(65, 20, 95, 50), Dump(304, 40, 2, 2))
    assert "The dump is full in Year" in t and "draw a larger one" in t
    assert sum(y["dump_m3"] for y in p["years"]) == pytest.approx(p["grid"]["dump"].rooms[-1]) and p["years"][0]["dump_need_total_m3"] > 0
    p, t = said(at(50, 10, 118, 110), Dump(330, 40), at(0, 0, 100, 120))
    assert "1,000 m² of the dump lies inside the pit limit and is not used" in t and "29(23)" in t and "OUTSIDE the lease boundary" in t
    assert "has no terraces" in t and "37(5)" in t and "stands 0 m from the pit limit" in t and "No narrowest working width" in t
    heap = p["grid"]["dump"]
    assert not heap.ok[:, heap.surf.centres()[0] < 500000 + 59.9].any()
    _p, t = said(at(65, 10, 118, 40), Dump(340, 40))
    assert "never reached" in t
    p, t = said(at(65, 10, 118, 110), Dump(312, 37, 4, 3), swell=None)
    assert "State the swell factor" in t and "dump" not in p["grid"] and dump_shapes(p, 0) == [] and dump_foot(p, 0) == []


def test_the_years_of_a_wide_deep_pit_are_even(tmp_path):
    """One row of cells across a wide, deep pit is several per cent of a year: a part of the row is taken instead. In a real quarry
    five years 'shared evenly' differed by 10 %."""
    wide = T.inspect_dem(dem(tmp_path / "wide.tif", np.full((240, 420), 300.0), cell=1.0), "DTM", "EGM96")
    p = Y.plan(wide, at(20, 20, 400, 220), dataclasses.replace(HARD, floor_rl=240, bench_h=6, berm_w=3), 5, start="north")
    tonnes = [r["rom_t"] for r in p["years"]]
    assert len(tonnes) == 5 and max(tonnes) - min(tonnes) < 0.02 * p["holds_t"] / 5
    assert p["left_t"] < 1 and not any("INTERNAL" in t for t in p["findings"])


def test_ground_that_is_freed_all_at_once_is_said(tmp_path):
    """Two blocks standing free: the last cells of the first one hold up its benches until the face has passed them."""
    z = np.full((130, 80), 270.0)
    z[10:60, 20:60] = z[70:116, 20:60] = 300.0
    blocks = T.inspect_dem(dem(tmp_path / "blocks.tif", z, cell=1.0), "DTM", "EGM96")
    d = dataclasses.replace(HARD, floor_rl=270, bench_h=6, berm_w=6)
    p = Y.plan(blocks, at(5, 5, 75, 125), d, 2, start="north")
    first = p["years"][0]
    assert first["rom_t"] < 0.97 * first["want_t"] < first["want_t"] < first["next_t"]
    assert any(t.startswith("Year 1 ends") and "short" in t and "by hand" in t for t in p["findings"])
    assert sum(y["rom_t"] for y in p["years"]) == pytest.approx(p["holds_t"])
    even = Y.plan(blocks, at(5, 5, 75, 62), d, 2, start="west")
    assert not any("gives way" in t for t in even["findings"])


def test_a_large_pit_with_narrow_benches_gets_a_finer_grid(tmp_path):
    """27 ha with 3 m benches in the cover, as in a real quarry: was refused, because one grid size had to do for every pit."""
    big = T.inspect_dem(dem(tmp_path / "big.tif", np.full((960, 560), 300.0), cell=1.0), "DTM", "EGM96")
    d = dataclasses.replace(HARD, cover_m=3.0, cover_bench_h=3, cover_berm_w=2.5, cover_face_deg=90, ahead_m=5, berm_w=6)
    pit = at(30, 30, 490, 890)
    p = Y.plan(big, pit, d, 1, start="north")
    assert p["cell_m"] <= 1.25 and p["total"]["rom_t"] > 0
    wide = Y.plan(big, pit, dataclasses.replace(d, cover_berm_w=6), 1, start="north")       # not made slower where it is not needed
    assert wide["cell_m"] > 1.25
    with pytest.raises(SurveyError, match="too large to draw 1 m benches"):
        Y.plan(big, pit, dataclasses.replace(d, cover_berm_w=1), 1, start="north")


def test_a_plan_on_heights_that_were_not_measured_says_so(tmp_path):
    from test_survey_terrain import flown_with_a_gap
    d = T.inspect_dem(dem(tmp_path / "gap.tif", flown_with_a_gap()), "DSM", "EGM96")
    said = lambda *b: [t for t in Y.plan(d, at(*b), HARD, 1, start="north")["findings"] if "NOT MEASURED" in t]
    assert len(said(75, 75, 125, 125)) == 1 and not said(10, 10, 60, 60)
