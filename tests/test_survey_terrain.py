"""Heights and volumes (survey.terrain) against shapes whose volume is known by formula: a truncated pyramid on level
and on sloping ground, a pit, cover kept apart from mineral (also where the ground is already worked), missing data
reported and never filled, coarse reads of a large area, profiles, and refusal of pictures, degrees, feet and
unstated cover. Small made-up terrain only."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from shapely.geometry import LineString, box  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey.raster import SurveyError  # noqa: E402

X0, Y0 = 500000.0, 2700000.0


def dem(path, z, cell=0.5, crs="EPSG:32643", nodata=-10000.0, dtype="float32", unit=None, count=1):
    from rasterio.transform import from_origin
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path, "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=count, dtype=dtype,
                           crs=crs, transform=from_origin(X0, Y0, cell, cell), nodata=nodata) as ds:
            for b in range(count):
                ds.write(z.astype(dtype), b + 1)
            if unit:
                ds.units = [unit] * count
    return path


def grid(n=240, cell=0.5):
    """(x, y) metres east and south of the corner at the cell centres of an n × n model."""
    v = (np.arange(n) + 0.5) * cell
    return np.meshgrid(v, v)


def at(x0, y0, x1, y1):
    """A box given in metres east / south of the model's corner."""
    return box(X0 + x0, Y0 - y1, X0 + x1, Y0 - y0)


def heap(x, y, height=6.0, toe=30.0, slope=0.5):
    """A square heap centred at (60, 60): toe half-width 30 m, sides 1 in 2, flat top at `height`."""
    r = np.maximum(abs(x - 60), abs(y - 60))
    return np.clip((toe - r) * slope, 0, height)


def said(result):
    """The warnings, without the one that ground drawn by a formula rightly gets: it has no fine detail, as measured ground has."""
    return [w for w in result["warnings"] if "not a close survey" not in w]


HEAP_M3 = 6.0 / 3 * (60 ** 2 + 36 ** 2 + 60 * 36)           # frustum: toe 60 m, top 36 m, 6 m high


def test_a_heap_of_known_volume_on_level_and_on_sloping_ground(tmp_path):
    x, y = grid()
    flat = T.inspect_dem(dem(tmp_path / "flat.tif", 300 + heap(x, y)), "DSM", "EGM96")
    assert flat.crs_label.startswith("EPSG:32643") and flat.cell == (0.5, 0.5) and flat.datum == "EGM96"
    poly = at(29, 29, 91, 91)
    for base, level in (("edge surface", None), ("edge plane", None), ("level", 300.0)):
        v = T.volume(flat, poly, base, level)
        assert v["above_m3"] == pytest.approx(HEAP_M3, rel=2e-3) and v["below_m3"] < 1 and said(v) == []
        assert v["area_m2"] == pytest.approx(62 ** 2) and v["missing_m2"] == 0 and v["max_rl"] == pytest.approx(306)
        assert v["m3_per_10cm"] == pytest.approx(384.4)
    slope = T.inspect_dem(dem(tmp_path / "slope.tif", 300 + 0.05 * x - 0.03 * y + heap(x, y)))
    assert T.volume(slope, poly)["above_m3"] == pytest.approx(HEAP_M3, rel=2e-3)
    level = T.volume(slope, poly, "level", 300.0)             # one flat base is wrong on a slope: that is why it asks
    assert abs(level["net_m3"] - HEAP_M3) > 0.1 * HEAP_M3


def test_a_pit_is_measured_below_its_rim_and_a_bad_edge_is_reported(tmp_path):
    x, y = grid()
    d = T.inspect_dem(dem(tmp_path / "pit.tif", 300 - heap(x, y)))
    v = T.volume(d, at(29, 29, 91, 91))
    assert v["below_m3"] == pytest.approx(HEAP_M3, rel=2e-3) and v["above_m3"] < 1
    corner = 300 + heap(x, y) + np.where((x < 40) & (y < 40), 5.0, 0.0)   # the edge runs over another heap
    w = T.volume(T.inspect_dem(dem(tmp_path / "corner.tif", corner)), at(29, 29, 91, 91))
    assert any("base matters" in m for m in w["warnings"]) and w["other_base"]["base"] == "edge plane"
    side = 300 + heap(x, y) + np.where((x < 32) & (y < 60), 5.0, 0.0)
    w = T.volume(T.inspect_dem(dem(tmp_path / "side.tif", side)), at(29, 29, 91, 91))
    assert any("uneven" in m for m in w["warnings"])


def test_an_outline_drawn_inside_the_toe_or_the_rim_is_noticed(tmp_path):
    x, y = grid()
    sloping = 300 + 0.05 * x - 0.03 * y
    inside, right = at(39, 39, 81, 81), at(29, 29, 91, 91)
    h = T.inspect_dem(dem(tmp_path / "heap.tif", sloping + heap(x, y)))
    v = T.volume(h, inside)                                  # both edge bases agree, and both are far too small
    assert v["above_m3"] < 0.2 * HEAP_M3 and v["other_base"]["above_m3"] == pytest.approx(v["above_m3"], rel=0.01)
    assert any("FALLING" in m for m in v["warnings"]) and said(T.volume(h, right)) == []
    pit = T.inspect_dem(dem(tmp_path / "pit.tif", sloping - heap(x, y)))
    assert any("RISING" in m for m in T.volume(pit, inside)["warnings"]) and said(T.volume(pit, right)) == []


def test_cover_is_not_counted_as_mineral(tmp_path):
    x, y = grid()
    z = np.where(x < 60, 300.0, 290.0)                       # the east half is an existing pit, 10 m deep
    d = T.inspect_dem(dem(tmp_path / "bench.tif", z))
    area = at(40, 40, 80, 60)                                # 20 × 20 m fresh ground, 20 × 20 m in the pit
    c = T.cut(d, area, 288.0, cover_m=3.0, worked=[at(60, 0, 120, 120)], density=2.5, recovery_pct=80, swell=1.25)
    assert c["total_m3"] == pytest.approx(400 * 12 + 400 * 2)
    assert c["cover_m3"] == pytest.approx(400 * 3)           # only where the ground is not yet worked
    assert c["mineral_ground_m3"] == pytest.approx(5600 - 1200)
    assert c["rom_t"] == pytest.approx(4400 * 2.5) and c["saleable_t"] == pytest.approx(4400 * 2.5 * 0.8)
    assert c["if_cover_ignored_t"] == pytest.approx(5600 * 2.5 * 0.8)      # what one recovery for all would claim
    assert c["dump_room_m3"] == pytest.approx((1200 + 4400 * 0.2) * 1.25)
    bare = T.cut(d, area, 288.0, cover_m=0)
    assert bare["cover_m3"] == 0 and bare["rom_t"] is None and bare["dump_room_m3"] is None   # nothing assumed
    shallow = T.cut(d, at(40, 40, 60, 60), 298.0, cover_m=3.0)
    assert shallow["mineral_ground_m3"] == pytest.approx(0)  # 2 m dug in 3 m of soil is all soil
    assert any("nothing to dig" in w for w in T.cut(d, area, 310.0, cover_m=0)["warnings"])
    with pytest.raises(SurveyError, match="thickness of the cover"):
        T.cut(d, area, 288.0)
    with pytest.raises(SurveyError, match="Recovery"):
        T.cut(d, area, 288.0, cover_m=0, recovery_pct=120)


def test_missing_data_is_reported_and_never_filled(tmp_path):
    x, y = grid()
    z = np.full(x.shape, 305.0)
    z[(x > 50) & (x < 60) & (y > 50) & (y < 70)] = -10000.0
    d = T.inspect_dem(dem(tmp_path / "hole.tif", z))
    v = T.volume(d, at(40, 40, 80, 80), "level", 300.0)
    assert v["missing_m2"] == pytest.approx(200) and v["above_m3"] == pytest.approx((1600 - 200) * 5)
    assert any("NOT included" in w for w in v["warnings"]) and v["min_rl"] == 305
    undeclared = T.inspect_dem(dem(tmp_path / "undeclared.tif", z, nodata=None))
    assert T.volume(undeclared, at(40, 40, 80, 80), "level", 300.0)["missing_m2"] == pytest.approx(200)
    with pytest.raises(SurveyError, match="no data inside"):
        T.volume(d, at(52, 52, 58, 68), "level", 300.0)
    with pytest.raises(SurveyError, match="along more than a fifth"):
        T.volume(d, at(51, 40, 59, 60))
    with pytest.raises(SurveyError, match="outside"):
        T.volume(d, at(500, 500, 600, 600), "level", 300.0)


def test_a_large_area_is_read_coarser_and_says_so(tmp_path):
    x, y = grid()
    d = T.inspect_dem(dem(tmp_path / "flat.tif", 300 + heap(x, y)))
    v = T.volume(d, at(29, 29, 91, 91), max_cells=4000)
    assert v["cell_m"][0] > 0.5 and any("averaged" in w for w in v["warnings"])
    assert v["above_m3"] == pytest.approx(HEAP_M3, rel=0.02)


def test_partly_covered_cells_count_by_their_share(tmp_path):
    x, _y = grid(60, 2.0)
    d = T.inspect_dem(dem(tmp_path / "coarse.tif", np.full(x.shape, 301.0), cell=2.0))
    v = T.volume(d, at(11, 11, 24, 24), "level", 300.0)      # 13 × 13 m on 2 m cells
    assert v["above_m3"] == pytest.approx(169, rel=1e-3)


def test_profile_follows_the_ground(tmp_path):
    x, y = grid()
    d = T.inspect_dem(dem(tmp_path / "flat.tif", 300 + heap(x, y)))
    p = T.profile(d, LineString([(X0 + 20, Y0 - 60), (X0 + 100, Y0 - 60)]))
    ch, rl = np.array(p["chainage_m"]), np.array(p["rl"], float)
    assert p["length_m"] == pytest.approx(80) and p["max_rl"] == pytest.approx(306) and p["missing_points"] == 0
    assert rl == pytest.approx(300 + heap(ch + 20, np.full(ch.shape, 60.0)), abs=0.07)
    with pytest.raises(SurveyError, match="outside"):
        T.profile(d, LineString([(X0 - 500, Y0), (X0 - 400, Y0)]))


def test_files_that_cannot_give_metres_are_refused(tmp_path):
    z = np.full((40, 40), 300.0)
    for name, kw, why in (("picture", dict(dtype="uint8", count=3, nodata=None), "picture"),
                          ("degrees", dict(crs="EPSG:4326", cell=1e-6), "not in metres|position"),
                          ("feet", dict(unit="ft"), "not metres"), ("nowhere", dict(crs=None), "no position")):
        zz = z % 256 if name == "picture" else z
        with pytest.raises(SurveyError, match=why):
            T.inspect_dem(dem(tmp_path / f"{name}.tif", zz, **kw))
    with pytest.raises(SurveyError, match="picture"):
        T.inspect_dem(SS.geotiff(tmp_path / "ortho.tif", width=64, height=64))
    with pytest.raises(SurveyError, match="No file"):
        T.inspect_dem(tmp_path / "absent.tif")


def test_heights_never_come_from_the_small_copies_stored_in_a_file(tmp_path):
    """Found on a real survey, 27-12-2026: a large area was read from the file's overviews, which hold single cells picked out."""
    from rasterio.enums import Resampling
    x, y = grid(400)
    z = 300 + 0.05 * x + np.random.default_rng(4).uniform(0, 3, x.shape)
    for i, marker in enumerate((-999.0, 0.0, -32767.0)):                          # markers above and below the level that is refused anyway
        z2 = z.copy()
        z2[100:200, 100:200] = marker
        z2[300:302, 300:302] = marker                                             # smaller than an averaged cell: the rest of the cell counts
        p = dem(tmp_path / f"o{i}.tif", z2, nodata=marker)
        with rasterio.open(p, "r+") as ds:
            ds.build_overviews([2, 4, 8], Resampling.nearest)
        info = T.inspect_dem(p, "DSM", "x")
        s = T.read_surface(info, at(0, 0, 200, 200).bounds, margin=0, max_cells=100 * 100)
        real = np.where(z2 == marker, np.nan, z2).reshape(100, 4, 100, 4).swapaxes(1, 2).reshape(100, 100, 16)
        assert s.z.shape == (100, 100) and np.isnan(s.z[25:50, 25:50]).all() and np.isfinite(s.z).sum() == 10_000 - 625
        ok = np.isfinite(s.z)
        assert np.abs(s.z[ok] - np.nanmean(real[ok], axis=1)).max() < 1e-3


def test_a_coarse_model_spread_over_small_cells_is_named(tmp_path):
    """A 30 m satellite model resampled to survey-sized cells, as shared with a real quarry survey, must not pass as a survey."""
    from rasterio.enums import Resampling
    n, rng = 900, np.random.default_rng(4)
    real = np.zeros((n, n))
    for size in (450, 150, 50, 15, 5, 1):                   # rough at every size, as ground is
        real += np.kron(rng.normal(0, 0.02 * size ** 0.8, (n // size, n // size)), np.ones((size, size)))
    real += 300
    seen = T.inspect_dem(dem(tmp_path / "real.tif", real, cell=0.5), "DSM", "EGM96")
    assert seen.detail_m <= 1.0 and T.coarse(seen) == ""
    mean = lambda k: real.reshape(n // k, k, n // k, k).mean(axis=(1, 3))
    with rasterio.open(dem(tmp_path / "30m.tif", mean(60), cell=30.0)) as ds:
        smooth = {q: ds.read(1, out_shape=(n, n), resampling=Resampling[q]) for q in ("bilinear", "cubic")}
    for name, z in {**smooth, "nearest": np.kron(mean(10), np.ones((10, 10)))}.items():
        d = T.inspect_dem(dem(tmp_path / f"{name}.tif", z, cell=0.5), "DSM", "EGM96")
        assert 2.5 <= d.detail_m <= 40 and "NO DETAIL FINER" in T.coarse(d), (name, d.detail_m)
        assert any("not a close survey" in w for w in T.volume(d, at(60, 60, 200, 200))["warnings"])
        assert T.DemInfo.from_dict(d.to_dict()) == d
    assert "cells of 30 m" in T.coarse(T.inspect_dem(tmp_path / "30m.tif"))
    whole = T.inspect_dem(dem(tmp_path / "whole.tif", np.round(smooth["bilinear"] * 5), cell=0.05, dtype="int16", nodata=None), "DSM", "EGM96")
    assert whole.step_m == 1 and "WHOLE METRES" in T.coarse(whole)          # the real file: steps of 1 m looked like roughness
    half = T.inspect_dem(dem(tmp_path / "half.tif", np.round(real * 2) / 2), "DSM", "EGM96")
    assert half.step_m == 0.5 and "STEPS OF 0.5 m" in T.coarse(half) and seen.step_m is None
    flat = T.inspect_dem(dem(tmp_path / "steps.tif", 300 + 5.0 * (real > 300)), "DSM", "EGM96")
    assert flat.step_m is None                                              # two levels are a pit with a floor, not rounding
    old = {k: v for k, v in seen.to_dict().items() if k not in ("detail_m", "step_m")}      # a project saved before this was measured
    assert T.coarse(T.DemInfo.from_dict(old)) == ""


def test_a_pit_outlined_with_long_slanting_straight_edges(tmp_path):
    """Points in a straight line give triangles without any height: matplotlib refused them, so a real quarry drawn with 17 corners had no volume."""
    from shapely.geometry import Polygon
    n = 900
    x, y = grid(n)
    pit = Polygon([(X0 + a, Y0 - b) for a, b in ((61.3, 40.7), (300.9, 77.1), (388.2, 401.6), (203.4, 377.9), (45.8, 251.2))])
    ground = 800 + 0.02 * x - 0.03 * y                                      # a sloping field, dug 4 m deep over 50 x 40 m
    d = T.inspect_dem(dem(tmp_path / "slant.tif", ground - 4.0 * ((x > 150) & (x < 200) & (y > 150) & (y < 190))), "DTM", "EGM96")
    v = T.volume(d, pit)
    assert v["below_m3"] == pytest.approx(8000, rel=1e-3) and v["above_m3"] < 5 and v["other_base"]["below_m3"] == pytest.approx(8000, rel=1e-3)


def flown_with_a_gap(n=400, seed=3):
    """Rough ground at 0.5 m cells, with 40 x 40 m in the middle filled in smoothly from its rim, as survey software does."""
    x, y = grid(n)
    z = 300 + 0.05 * x + np.random.default_rng(seed).normal(0, 0.03, x.shape)
    gap = (abs(x - 100) < 20) & (abs(y - 100) < 20)
    return np.where(gap, 300 + 0.05 * x + 2 * np.sin((x - 80) / 40 * np.pi) * np.sin((y - 80) / 40 * np.pi), z)


def test_heights_the_survey_software_made_up_are_named(tmp_path):
    """A real drone file was 51 m wrong at a measured point, in a gap filled with smooth heights. Nothing in the file marks such ground."""
    d = T.inspect_dem(dem(tmp_path / "gap.tif", flown_with_a_gap()), "DSM", "EGM96")
    m2, share = T.filled(d, at(70, 70, 130, 130))
    assert m2 == pytest.approx(1600, rel=0.1) and share == pytest.approx(1600 / 3600, rel=0.1)
    assert T.filled(d)[1] == pytest.approx(0.04, abs=0.015) and T.filled(d, at(10, 10, 60, 190)) == (0.0, 0.0)
    for r in (T.volume(d, at(70, 70, 130, 130)), T.cut(d, at(70, 70, 130, 130), 290.0, 0.0)):
        assert any(re.match(r"About 4[0-9] % of this area", w) and "NOT MEASURED" in w for w in r["warnings"])
    assert not any("NOT MEASURED" in w for w in T.volume(d, at(10, 10, 60, 190))["warnings"])


def test_ordinary_files_are_not_said_to_be_made_up(tmp_path):
    x, y = grid(400)
    rng = np.random.default_rng(5)
    bumps = 300 + 0.05 * x + rng.normal(0, 0.03, x.shape)
    road = np.where(abs(x - 100) < 6, 300 + 0.05 * x + rng.normal(0, 0.004, x.shape), bumps)              # hard, even ground among rough
    for name, z in (("bumps", bumps), ("road", road), ("centimetres", np.round(road, 2)), ("formula", 300 + 3 * np.sin(x / 9)), ("flat", np.full(x.shape, 300.0)),
                    ("metres", np.round(300 + 0.2 * x))):
        d = T.inspect_dem(dem(tmp_path / f"{name}.tif", z), "DTM", "EGM96")
        assert T.filled(d, at(90, 5, 110, 195))[1] < 0.01 and T.filled_note(d) == "", name
    pond = np.where((abs(x - 100) < 30) & (abs(y - 100) < 30), 299.5, bumps)
    note = T.filled_note(T.inspect_dem(dem(tmp_path / "pond.tif", pond), "DSM", "EGM96"), at(75, 75, 125, 125))
    assert "still water" in note and "100 %" in note


def in_degrees(path, src, cell=None, nodata=-10000.0, dtype="float32", crs="EPSG:4326"):
    """The file `src` as drone software saves it when nobody chose a coordinate system: in latitude and longitude."""
    from rasterio.enums import Resampling
    from rasterio.warp import calculate_default_transform, reproject
    with rasterio.open(src) as a:
        t, w, h = calculate_default_transform(a.crs, crs, a.width, a.height, *a.bounds, **({"resolution": cell} if cell else {}))
        z = np.full((h, w), -10000.0 if nodata is None else nodata, "float64")
        reproject(rasterio.band(a, 1), z, src_nodata=a.nodata, dst_transform=t, dst_crs=crs, dst_nodata=z[0, 0], resampling=Resampling.bilinear)
        with rasterio.Env(GDAL_PAM_ENABLED="NO"), rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=1, dtype=dtype, crs=crs, transform=t, nodata=nodata) as b:
            b.write(z.astype(dtype), 1)
    return path


def test_a_file_in_degrees_is_read_in_metres(tmp_path):
    """Both large files of a real survey came in latitude and longitude and were refused."""
    x, y = grid(400)
    z = 300 + 0.05 * x + heap(x - 40, y - 40) + np.random.default_rng(4).normal(0, 0.03, x.shape)
    plain = T.inspect_dem(dem(tmp_path / "utm.tif", z), "DSM", "EGM96")
    f = in_degrees(tmp_path / "deg.tif", tmp_path / "utm.tif")
    with rasterio.open(f, "r+") as ds:                                     # small copies that lie: they must never be read
        ds.build_overviews([2, 4, 8, 16], rasterio.enums.Resampling.nearest)
        for i in range(4):
            assert ds.overviews(1)
    before = f.read_bytes()
    d = T.inspect_dem(f, "DSM", "EGM96")
    assert d.crs_label.startswith("EPSG:32643") and d.degrees.startswith("EPSG:4326") and plain.degrees == ""
    assert d.cell[0] == pytest.approx(0.5, abs=0.06) and T.coarse(d) == "" and T.DemInfo.from_dict(d.to_dict()) == d
    pit = at(60, 60, 140, 140)
    for base in ("edge plane", "level"):
        a, b = (T.volume(q, pit, base=base, level=305.0 if base == "level" else None) for q in (plain, d))
        assert b["above_m3"] == pytest.approx(a["above_m3"], rel=0.005) and b["area_m2"] == pytest.approx(a["area_m2"], rel=0.005)
    a, b = (T.read_surface(q, at(20, 20, 180, 180).bounds, max_cells=3000) for q in (plain, d))
    X, Y = np.meshgrid(X0 + np.arange(40, 160, 7.0), Y0 - np.arange(40, 160, 7.0))
    assert not b.native and np.abs(a.sample(X, Y) - b.sample(X, Y)).max() < 0.15 and abs(np.mean(a.sample(X, Y) - b.sample(X, Y))) < 0.01
    edge = T.read_surface(d, at(-5, -5, 205, 205).bounds).z                # what lies beyond the file is no height, whatever the view fills in
    assert np.nanmin(edge) > 299.5
    assert f.read_bytes() == before


def test_unmarked_no_data_in_a_file_in_degrees_is_never_mixed_into_heights(tmp_path):
    x, y = grid(200)
    z = 300 + np.random.default_rng(4).normal(0, 0.03, x.shape)
    z[60:90, 60:90] = -10000.0
    dem(tmp_path / "utm.tif", z)
    d = T.inspect_dem(in_degrees(tmp_path / "deg.tif", tmp_path / "utm.tif", nodata=None), "DSM", "EGM96")
    got = T.read_surface(d, at(0, 0, 100, 100).bounds).z
    assert np.isnan(got).any() and np.nanmin(got) > 299.5 and np.nanmax(got) < 300.5


def test_a_satellite_model_in_degrees_is_still_called_one(tmp_path):
    x, y = grid(120, cell=30.0)
    dem(tmp_path / "utm.tif", 300 + 40 * np.sin(x / 400) * np.cos(y / 500), cell=30.0)
    d = T.inspect_dem(in_degrees(tmp_path / "srtm.tif", tmp_path / "utm.tif", cell=1 / 3600, nodata=-32768, dtype="int16"), "DSM", "EGM96")
    assert "cells of" in T.coarse(d) and "WHOLE METRES" in T.coarse(d) and d.cell[0] == pytest.approx(30, abs=2)


def test_the_zone_of_a_file_in_degrees():
    from pyproj import CRS
    wgs, italy = CRS.from_epsg(4326), CRS.from_epsg(6706)
    assert [T._utm(wgs, b).to_epsg() for b in ((77.4, 12.8, 77.5, 12.9), (74.6, 25.1, 74.7, 25.2), (28.0, -26.2, 28.1, -26.1), (179.9, 1, 180, 2))] == [32643, 32643, 32735, 32660]
    own = T._utm(italy, (7.0, 45.6, 7.1, 45.7))
    assert own.is_projected and "zone 32" in own.name and own.geodetic_crs.datum == italy.datum
    assert T._utm(wgs, (500000, 2.6e6, 500100, 2.7e6)) is None
    wrapped = CRS.from_proj4("+proj=longlat +ellps=bessel +towgs84=598.1,73.7,418.2,0.202,0.045,-2.455,6.7 +no_defs +type=crs")      # with a way to WGS 84 round it
    assert wrapped.is_bound and T._utm(wrapped, (7.0, 45.6, 7.1, 45.7)).is_projected
