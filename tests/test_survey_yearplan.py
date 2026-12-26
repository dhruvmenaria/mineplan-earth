"""The year-wise draft (survey.yearplan) against pits worked out by hand: level benches, sloping faces, cover dug in its
own benches ahead of the mineral, an old pit, years that never pass their target and add up to the whole, a separate
check of every year-end face, dump room, and refusals when something is not stated. Small made-up ground only."""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).parent))
from survey import terrain as T  # noqa: E402
from survey import yearplan as Y  # noqa: E402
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


def test_dump_room_and_the_waste_balance(flat):
    from math import atan, degrees
    area = at(30, 30, 90, 90)                                                               # 60 m square, sides 1 in 2, 6 m high
    room = Y.dump_room(flat, area, 306.0, degrees(atan(0.5)))
    assert room["room_m3"] == pytest.approx(HEAP_M3, rel=0.01) and room["highest_m"] == pytest.approx(6)
    d = dataclasses.replace(HARD, swell=1.3)
    p = Y.plan(flat, PIT, d, 3, start="north")
    need = p["total"]["dump_room_m3"]
    assert Y.waste_balance(p, need * 1.01, at(150, 0, 200, 50), PIT) == []
    full, inside = Y.waste_balance(p, need * 0.5, at(100, 100, 130, 130), PIT)
    assert "full in Year 2" in full and "100 m² of the dump lies inside the pit limit" in inside and "29(23)" in inside
    with pytest.raises(SurveyError, match="side slope"):
        Y.dump_room(flat, area, 306, 80)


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
