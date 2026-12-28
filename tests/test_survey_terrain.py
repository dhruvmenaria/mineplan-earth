"""Heights and volumes (survey.terrain) against shapes whose volume is known by formula: a truncated pyramid on level
and on sloping ground, a pit, cover kept apart from mineral (also where the ground is already worked), missing data
reported and never filled, coarse reads of a large area, profiles, and refusal of pictures, degrees, feet and
unstated cover. Small made-up terrain only."""
from __future__ import annotations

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


HEAP_M3 = 6.0 / 3 * (60 ** 2 + 36 ** 2 + 60 * 36)           # frustum: toe 60 m, top 36 m, 6 m high


def test_a_heap_of_known_volume_on_level_and_on_sloping_ground(tmp_path):
    x, y = grid()
    flat = T.inspect_dem(dem(tmp_path / "flat.tif", 300 + heap(x, y)), "DSM", "EGM96")
    assert flat.crs_label.startswith("EPSG:32643") and flat.cell == (0.5, 0.5) and flat.datum == "EGM96"
    poly = at(29, 29, 91, 91)
    for base, level in (("edge surface", None), ("edge plane", None), ("level", 300.0)):
        v = T.volume(flat, poly, base, level)
        assert v["above_m3"] == pytest.approx(HEAP_M3, rel=2e-3) and v["below_m3"] < 1 and v["warnings"] == []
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
    assert any("FALLING" in m for m in v["warnings"]) and T.volume(h, right)["warnings"] == []
    pit = T.inspect_dem(dem(tmp_path / "pit.tif", sloping - heap(x, y)))
    assert any("RISING" in m for m in T.volume(pit, inside)["warnings"]) and T.volume(pit, right)["warnings"] == []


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
