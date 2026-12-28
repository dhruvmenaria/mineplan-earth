"""Contours and sections (survey.contours) on ground whose lines are known by formula: circles of a cone, straight lines
of a slope, clipping to an area, small loops and missing data, the reported distance to the ground; the levels,
crossings and soil / mineral areas of a section, a long line at the model's own cell size, and true north."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
from shapely.geometry import LineString, Polygon  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from survey import contours as C  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_terrain import X0, Y0, at, dem, grid, heap, said  # noqa: E402


def cone(x, y):
    return 310.25 - 0.25 * np.hypot(x - 60, y - 60)          # RL 310.25 at (60, 60), falling 1 in 4


def test_the_contours_of_a_cone_are_circles_of_the_right_size(tmp_path):
    x, y = grid()
    d = T.inspect_dem(dem(tmp_path / "cone.tif", cone(x, y)))
    c = C.contours(d, at(5, 5, 115, 115), 1.0)
    got = {}
    for q in c["lines"]:
        got.setdefault(q["rl"], []).append(q)
    for rl in (298, 300, 305, 309):
        q, = got[rl]
        r = np.hypot(np.array(q["coords"])[:, 0] - (X0 + 60), np.array(q["coords"])[:, 1] - (Y0 - 60))
        assert q["closed"] and r == pytest.approx((310.25 - rl) * 4, abs=0.15) and q["index"] == (rl % 5 == 0)
    assert got[310][0]["closed"] if 310 in got else c["left_out"] == 1        # radius 1 m: 3 m², a small loop
    assert c["fit_p95_m"] < 0.03 and c["cell_m"] == [0.5, 0.5] and said(c) == []
    assert all(at(5, 5, 115, 115).buffer(1e-6).covers(LineString(q["coords"])) for q in c["lines"])
    assert len(got[295]) == 4 and not got[295][0]["closed"]                   # cut by the area into four corners


def test_a_slope_an_interval_and_missing_data(tmp_path):
    x, y = grid()
    z = 300 + 0.1 * x
    z[(x > 50) & (x < 70) & (y > 50) & (y < 70)] = -10000
    d = T.inspect_dem(dem(tmp_path / "slope.tif", z))
    c = C.contours(d, at(10, 10, 110, 110), 0.5, smooth_m=0)
    assert sorted({q["rl"] for q in c["lines"]}) == pytest.approx(np.arange(301, 311.01, 0.5), abs=1e-9) or \
        sorted({q["rl"] for q in c["lines"]}) == pytest.approx(np.arange(301.5, 311, 0.5), abs=1e-9)
    six = [q for q in c["lines"] if q["rl"] == 306]
    assert len(six) == 2 and all(p[0] == pytest.approx(X0 + 60, abs=0.01) for q in six for p in q["coords"])
    assert any("no lines are drawn there" in w for w in c["warnings"])
    with pytest.raises(SurveyError, match="larger interval"):
        C.contours(T.inspect_dem(dem(tmp_path / "steep.tif", 300 + 10 * x)), at(10, 10, 110, 110), 0.5)
    with pytest.raises(SurveyError, match="No contour"):
        C.contours(T.inspect_dem(dem(tmp_path / "flat.tif", np.full(x.shape, 300.4))), at(10, 10, 110, 110), 1)


def test_too_small_an_interval_is_refused_before_a_large_file_is_read(tmp_path, monkeypatch):
    """On a real file of 2.9 GB the app read for two and a half minutes, only to ask for a larger interval."""
    x, y = grid()
    d, area = T.inspect_dem(dem(tmp_path / "steep.tif", 300 + 10 * x)), at(10, 10, 110, 110)
    assert len({q["rl"] for q in C.contours(d, area, 5.0, max_cells=5000)["lines"]}) in range(195, 202)       # what fits is still drawn
    monkeypatch.setattr(C, "read_surface", lambda *a, **k: pytest.fail("the whole area was read"))
    with pytest.raises(SurveyError, match=r"At least 1,\d{3} contour levels between RL .*: choose a larger interval, 5 m or more\."):
        C.contours(d, area, 0.5, max_cells=5000)


def test_smoothing_keeps_a_slope_and_tames_noise(tmp_path):
    x, y = grid()
    rng = np.random.default_rng(1)
    noisy = 300 + 0.1 * x + rng.normal(0, 0.05, x.shape)
    d = T.inspect_dem(dem(tmp_path / "noisy.tif", noisy))
    raw, smooth = C.contours(d, at(10, 10, 110, 110), 1, smooth_m=0), C.contours(d, at(10, 10, 110, 110), 1, smooth_m=1.5)
    assert smooth["vertices"] < 0.7 * raw["vertices"] and smooth["fit_p95_m"] < 0.15
    for q in smooth["lines"]:
        assert np.array(q["coords"])[:, 0].mean() == pytest.approx(X0 + (q["rl"] - 300) * 10, abs=0.25)


def test_contours_as_an_overlay_layer(tmp_path):
    x, y = grid()
    d = T.inspect_dem(dem(tmp_path / "cone.tif", cone(x, y)))
    area = at(5, 5, 115, 115)
    c = C.contours(d, area, 1.0)
    a, b = C.overlay_record(c, d, area), C.overlay_record(C.contours(d, area, 2.0), d, area)
    assert a["sha256"] == C.overlay_record(c, d, area)["sha256"] != b["sha256"] and a["crs_label"].startswith("EPSG:32643")
    assert {f["name"] for f in a["features"]} == {"", "RL 295", "RL 300", "RL 305"} | ({"RL 310"} if any(
        q["rl"] == 310 for q in c["lines"]) else set())
    assert a["report"]["features"] == len(c["lines"]) and a["features"][3]["note"].startswith("RL ")


def test_a_section_shows_the_ground_the_crossings_and_soil_apart_from_mineral(tmp_path):
    x, y = grid()
    z = np.where(x < 60, 300.0, 290.0)                       # an old pit in the east half
    d = T.inspect_dem(dem(tmp_path / "bench.tif", z))
    line = LineString([(X0 + 10, Y0 - 50), (X0 + 110, Y0 - 50)])
    pit, road = at(60, 0, 120, 120), LineString([(X0 + 30, Y0 - 10), (X0 + 30, Y0 - 90)])
    s = C.section(d, line, "A", features=[dict(name="Old pit", category="p", geom=pit), dict(name="Road", category="r", geom=road),
                                          dict(name="Far", category="q", geom=at(0, 100, 5, 110))],
                  cuts=[dict(name="Year 1", geom=at(40, 40, 80, 60), floor_rl=288.0, cover_m=3.0, worked=[pit])])
    assert s["length_m"] == 100 and (s["min_rl"], s["max_rl"]) == (290, 300)
    assert [(q["name"], round(q["from"], 6), round(q["to"], 6)) for q in s["crossings"]] == [("Road", 20, 20), ("Old pit", 50, 100)]
    cut, = s["cuts"]
    assert (cut["chainage"][0], cut["chainage"][-1]) == pytest.approx((30, 70))
    assert cut["cover_m2"] == pytest.approx(20 * 3, abs=1.0)     # the soil lies only on ground not yet worked
    assert cut["cover_m2"] + cut["mineral_m2"] == pytest.approx(20 * 12 + 20 * 2, abs=3)
    assert min(cut["bottom"]) == 288 and any("no benches" in w for w in s["warnings"])
    with pytest.raises(SurveyError, match="crosses itself"):
        C.section(d, LineString([(X0 + 10, Y0 - 10), (X0 + 50, Y0 - 50), (X0 + 50, Y0 - 10), (X0 + 10, Y0 - 50)]))


def test_missing_data_and_bends_are_said(tmp_path):
    x, y = grid()
    z = 300 + heap(x, y)
    z[(x > 90) & (x < 100)] = -10000
    d = T.inspect_dem(dem(tmp_path / "gap.tif", z))
    s = C.section(d, LineString([(X0 + 20, Y0 - 60), (X0 + 60, Y0 - 60), (X0 + 110, Y0 - 61)]), "B")
    assert None in s["rl"] and any("No height data along 1" in w for w in s["warnings"])
    assert s["bends"] == pytest.approx([40]) and any("1 bend" in w for w in s["warnings"])


def test_a_long_line_is_read_at_the_models_own_cells(tmp_path, monkeypatch):
    x, y = grid(900, 0.1)
    d = T.inspect_dem(dem(tmp_path / "fine.tif", 300 + 0.5 * (np.floor(x * 5) % 2), cell=0.1))     # steps 20 cm wide
    seen = []
    real = T.read_surface
    monkeypatch.setattr(T, "read_surface", lambda *a, **k: seen.append(real(*a, **k)) or seen[-1])
    dd, _x, _y, z = T.sample_line(d, LineString([(X0 + 1, Y0 - 1), (X0 + 89, Y0 - 89)]))
    assert len(seen) >= 2 and all(q.native for q in seen) and np.isfinite(z).all() and len(dd) > 1000
    assert z.max() - z.min() > 0.45                            # not averaged away


def test_true_north_in_the_grid():
    from pyproj import CRS
    wkt = CRS.from_epsg(32643).to_wkt()
    assert C.true_north(wkt, 500000, 2700000) == pytest.approx(0, abs=1e-6)      # on the central meridian
    east = C.true_north(wkt, 600000, 2700000)                    # 1° east of it: grid north lies east of true north
    lat = math.radians(24.4)
    assert east == pytest.approx(-math.degrees(math.radians(0.986) * math.sin(lat)), abs=0.01)
