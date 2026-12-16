"""Drone-survey M1 core (no Tk): read-only inspection, coordinate transforms (pixel corner/centre, rotation, axis
order, world files), crop/resize patch transforms, bounded tile reads, display overviews (alpha-weighted, cancellation,
unreadable strips, transient failures), the tile worker (stale requests, stop, handles released), memory bounds, the
reviewed feature store (save/reopen/history/validation/source identity) and KML/KMZ/GeoPackage export with read-back.
All images are small synthetic files made here."""
from __future__ import annotations

import json
import math
import os
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import geo, pixels, pyramid, raster, tiles  # noqa: E402
from survey.export import export_gpkg, export_kml, read_kml_features  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402


@pytest.fixture
def striped(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    return SS.geotiff(src / "striped.tif", transparent_cols=100)


# ---------------------------------------------------------------------------------------------- inspection
def test_inspection_reports_what_the_file_declares(tmp_path, striped):
    info = raster.inspect(striped)
    assert (info.width, info.height, info.count) == (1000, 700, 4)
    assert info.positioning == "declared" and info.georeferenced and info.crs_epsg == 32643
    assert info.mask_kind == "alpha" and info.alpha_band == 4 and info.rgb_bands == [1, 2, 3]
    assert info.striped and not info.tiled and info.stored_overviews == [] and pyramid.needs_overviews(info)
    assert info.pixel_spacing_m() == pytest.approx((0.05, 0.05))
    assert info.row_bytes == 4000 and info.fingerprint.startswith("sampled-sha256-v1:")
    tiled = raster.inspect(SS.geotiff(tmp_path / "tiled.tif", striped=False, overviews=[2, 4]))
    assert tiled.tiled and tiled.stored_overviews == [2, 4] and not pyramid.needs_overviews(tiled)
    jpg = raster.inspect(SS.jpeg(tmp_path / "photo.jpg"))
    assert jpg.positioning == "none" and not jpg.has_transform and jpg.mask_kind == "none"
    assert jpg.stored_overviews == [] and pyramid.needs_overviews(jpg)
    nod = raster.inspect(SS.geotiff(tmp_path / "nodata.tif", nodata=0, transparent_cols=5))
    assert nod.mask_kind == "nodata" and nod.rgb_bands == [1, 1, 1]
    nocrs = raster.inspect(SS.geotiff(tmp_path / "nocrs.tif", crs=None))
    assert nocrs.positioning == "transform-without-crs" and not geo.from_source(nocrs).usable
    rows = dict(info.summary_rows())
    assert "not survey accuracy" in rows["Pixel spacing"] and "alpha band 4" in rows["Transparency"]


def test_inspection_tiles_and_overviews_never_write_beside_the_original(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    tif = SS.geotiff(src / "a.tif")
    jpg = SS.jpeg(src / "b.jpg")
    before = SS.folder_state(src)
    for p in (tif, jpg):
        info = raster.inspect(p)
        pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1")
        with rasterio.Env(**raster.READ_ENV):
            ts = tiles.TileSource(info, pyr, threads="1")
            for z in (-2, -1, 0, 1):
                for k in tiles.visible_tiles(z, 0, 0, 800, 600, info.width, info.height):
                    assert ts.read((z,) + k).status == "ok"
            ts.close()
    assert SS.folder_state(src) == before          # no .aux.xml, .ovr or anything else appeared


# ---------------------------------------------------------------------------------------------- coordinates
def test_pixel_corner_and_centre_conventions_match_rasterio(striped):
    info = raster.inspect(striped)
    g = geo.georef(geo.from_source(info))
    assert g.pixel_to_crs(0, 0) == pytest.approx(SS.ORIGIN)                     # corner of the first pixel
    with rasterio.open(striped) as ds:
        for row, col in ((0, 0), (10, 20), (699, 999)):
            assert g.pixel_to_crs(col + 0.5, row + 0.5) == pytest.approx(ds.xy(row, col, offset="center"), abs=1e-9)
            assert g.pixel_to_crs(col, row) == pytest.approx(ds.xy(row, col, offset="ul"), abs=1e-9)
    x, y = 123.25, 456.75
    lon, lat = g.pixel_to_lonlat(x, y)
    assert g.lonlat_to_pixel(lon, lat) == pytest.approx((x, y), abs=1e-6)       # numerical round trip only


def test_utm_to_wgs84_axis_order_is_longitude_first(tmp_path):
    from rasterio.transform import from_origin
    p = SS.geotiff(tmp_path / "eq.tif", width=10, height=10, transform=from_origin(500000, 10, 1, 1))
    g = geo.georef(geo.from_source(raster.inspect(p)))
    lon, lat = g.pixel_to_lonlat(0, 10)                                         # UTM 43N (500000, 0)
    assert lon == pytest.approx(75.0, abs=1e-9) and lat == pytest.approx(0.0, abs=1e-9)
    ll = SS.geotiff(tmp_path / "ll.tif", width=10, height=10, crs="EPSG:4326",
                    transform=from_origin(70.5, 27.5, 0.001, 0.001))
    g2 = geo.georef(geo.from_source(raster.inspect(ll)))
    assert g2.pixel_to_lonlat(2, 3) == pytest.approx((70.502, 27.497), abs=1e-12)  # no swap for EPSG:4326


def test_rotated_transform_is_applied_in_full(tmp_path):
    from affine import Affine
    t = Affine.translation(500000, 2700000) @ Affine.rotation(30) @ Affine.scale(0.05, -0.05)
    p = SS.geotiff(tmp_path / "rot.tif", width=50, height=40, transform=t)
    info = raster.inspect(p)
    assert info.rotated and info.pixel_size == pytest.approx((0.05, 0.05))
    g = geo.georef(geo.from_source(info))
    with rasterio.open(p) as ds:
        assert g.pixel_to_crs(10.5, 20.5) == pytest.approx(ds.xy(20, 10), abs=1e-9)
    assert g.crs_to_pixel(*g.pixel_to_crs(7.0, 9.0)) == pytest.approx((7.0, 9.0), abs=1e-7)   # float64 at UTM magnitudes


def test_world_file_uses_pixel_centre_and_matches_gdal(tmp_path):
    from affine import Affine
    aff = Affine(0.04, 0.0, 600000.0, 0.0, -0.04, 3000000.0)
    text = geo.world_file_text(aff)
    assert text.split()[4] == repr(600000.02)                       # the centre of the top-left pixel
    w = tmp_path / "x.jgw"
    w.write_text(text, encoding="ascii")
    assert tuple(geo.parse_world_file(w))[:6] == pytest.approx(tuple(aff)[:6])
    j = SS.jpeg(tmp_path / "with_world.jpg", world=text)            # GDAL reads the sidecar itself
    with rasterio.open(j) as ds:
        assert tuple(ds.transform)[:6] == pytest.approx(tuple(aff)[:6])
    bad = tmp_path / "bad.jgw"
    bad.write_text("1\n2\n3\n", encoding="ascii")
    with pytest.raises(SurveyError):
        geo.parse_world_file(bad)


def test_user_positioning_needs_an_explicit_crs(tmp_path):
    info = raster.inspect(SS.jpeg(tmp_path / "p.jpg"))
    w = tmp_path / "p_world.jgw"
    w.write_text(geo.world_file_text(rasterio.transform.from_origin(600000, 3000000, 0.04, 0.04)), encoding="ascii")
    with pytest.raises(SurveyError):
        geo.from_world_file(info, w, "")                            # never defaulted from anywhere
    with pytest.raises(SurveyError):
        geo.from_world_file(info, w, "not a crs")
    pos = geo.from_world_file(info, w, "32643")
    assert pos.usable and pos.user_supplied and pos.supplied["world_file_sha256"] and "not verified" in pos.origin
    assert geo.georef(pos).pixel_to_crs(0, 0) == pytest.approx((600000, 3000000))
    with pytest.raises(geo.PositioningRequired):
        geo.georef(geo.from_source(info))


def test_crop_and_resize_change_the_patch_transform(striped):
    """A view/inference patch: crop with a halo, resized by half. Patch pixel centres map back to the source pixels
    they were resampled from, and the patch transform equals T · translate · scale."""
    info = raster.inspect(striped)
    halo = 4
    patch = geo.Patch(info.fingerprint, col_off=200 - halo, row_off=100 - halo, width=128 + 2 * halo,
                      height=96 + 2 * halo, out_width=68, out_height=52, halo=halo, resampling="nearest")
    from affine import Affine
    T = Affine(*info.transform)
    assert tuple(patch.transform(T))[:6] == pytest.approx(tuple(T @ Affine.translation(196, 96) @ Affine.scale(2, 2))[:6])
    from rasterio.enums import Resampling
    from rasterio.windows import Window
    with rasterio.open(striped) as ds:
        out = ds.read([1, 2], window=Window(patch.col_off, patch.row_off, patch.width, patch.height),
                      out_shape=(2, patch.out_height, patch.out_width), resampling=Resampling.nearest)
    for py in (0, 7, 51):
        for px in (0, 33, 67):
            sx, sy = patch.to_source_pixel(px + 0.5, py + 0.5)
            assert out[0, py, px] == int(sx) % 256 and out[1, py, px] == int(sy) % 256
            assert patch.from_source_pixel(sx, sy) == pytest.approx((px + 0.5, py + 0.5))
    g = geo.georef(geo.from_source(info))
    X, Y = patch.transform(T) @ (10.5, 20.5)                       # patch georeferencing = source georeferencing
    assert (X, Y) == pytest.approx(g.pixel_to_crs(*patch.to_source_pixel(10.5, 20.5)))


# ---------------------------------------------------------------------------------------------- tiles
def test_tile_math_and_bounded_native_reads(striped):
    info = raster.inspect(striped)
    assert tiles.span(0) == 256 and tiles.span(-2) == 1024 and tiles.span(2) == 64
    assert tiles.min_zoom(1000, 700) == -2 and tiles.fit_zoom(1000, 700, 800, 600) == -1
    assert tiles.tile_window(0, 3, 2, 1000, 700) == (768, 512, 1000, 700)
    assert tiles.tile_window(0, 4, 0, 1000, 700) is None
    vis = tiles.visible_tiles(0, 300, 200, 512, 256, 1000, 700)
    assert vis[0] == (2, 1) and set(vis) == {(1, 0), (2, 0), (3, 0), (1, 1), (2, 1), (3, 1)}
    with rasterio.Env(**raster.READ_ENV):
        ts = tiles.TileSource(info, None, threads="1")
        r = ts.read((0, 1, 1))
        assert r.status == "ok" and r.source == "native" and r.rgb.shape == (256, 256, 3)
        exp = SS.pattern(256, 256, 256, 256)
        assert (r.rgb[..., 0] == exp[0]).all() and (r.rgb[..., 1] == exp[1]).all()
        m = ts.read((1, 4, 2))                                      # magnified ×2: each source pixel twice
        assert m.status == "ok" and m.rgb[0, 0, 0] == m.rgb[1, 1, 0] == (4 * 128) % 256
        edge = ts.read((0, 3, 2))                                   # partial tile: outside shown as canvas colour
        assert edge.rgb[200, 240].tolist() == [220, 226, 229] and edge.rgb[10, 10, 0] == (768 + 10) % 256
        t0 = ts.read((0, 0, 0))                                     # transparent columns shown as a checkerboard
        assert tuple(t0.rgb[0, 0]) in pixels.CHECKER and tuple(t0.rgb[0, 150]) == (150, 0, 0)
        assert ts.plan(-1) == ("direct", 2) and ts.read((-1, 0, 0)).status == "ok"
        far = ts.read((-2, 0, 0))
        assert far.status == "needs-overviews" and far.rgb is None  # never decodes the whole image for a view
        ts.close()


def test_stored_overviews_are_used_when_present(tmp_path):
    info = raster.inspect(SS.geotiff(tmp_path / "o.tif", width=2000, height=1500, striped=False, overviews=[2, 4, 8]))
    with rasterio.Env(**raster.READ_ENV):
        ts = tiles.TileSource(info, None, threads="1")
        assert ts.plan(-3) == ("stored", 8)
        assert ts.read((-3, 0, 0)).status == "ok"
        ts.close()


# ---------------------------------------------------------------------------------------------- display overviews
def test_alpha_weighted_halving_does_not_darken_edges():
    rgb = np.zeros((3, 2, 2), np.uint8)
    rgb[:, :, 1] = 255                                              # right column white, left column black
    a = np.zeros((2, 2), np.uint8)
    a[:, 1] = 255                                                   # ... and the black column transparent
    out, oa = pixels.down2(rgb, a)
    assert out[:, 0, 0].tolist() == [255, 255, 255] and oa[0, 0] == 128
    o2, a2 = pixels.down2(np.full((3, 3, 3), 90, np.uint8), np.full((3, 3), 255, np.uint8))   # odd: padded transparent
    assert o2.shape == (3, 2, 2) and o2[0, 1, 1] == 90 and a2[1, 1] == 64 and a2[0, 0] == 255


def test_display_overviews_match_the_source(tmp_path, striped):
    info = raster.inspect(striped)
    est = pyramid.estimate(info)
    assert est["levels"] == [2, 4] and est["decoded_bytes"] == 1000 * 700 * 4
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1", band_rows=64, chunk_cols=300,
                        compress="DEFLATE")                         # lossless levels: the filter is checked exactly
    assert [l["factor"] for l in pyr.levels] == [2, 4] and pyr.bad_rows == []
    assert pyramid.Pyramid.find(tmp_path / "cache", info).folder == pyr.folder
    from affine import Affine
    with rasterio.open(striped) as src, rasterio.open(pyr.path(pyr.levels[0])) as l1:
        assert (l1.width, l1.height) == (500, 350) and l1.crs.to_epsg() == 32643
        assert tuple(l1.transform)[:6] == pytest.approx(tuple(Affine(*info.transform) @ Affine.scale(2))[:6])
        ref, ra = pixels.down2(src.read([1, 2, 3]), src.read(4))
        got, mask = l1.read([1, 2, 3]), l1.read_masks(1)
        visible = ra >= 128
        assert (got[:, visible] == ref[:, visible]).all()          # band/chunk seams reproduce the reference exactly
        assert (mask[ra < 128] == 0).all() and (mask[visible] == 255).all()
        with rasterio.open(pyr.path(pyr.levels[1])) as l2:          # the next level is the halving of the first
            r2, _a2 = pixels.down2(ref, ra)
            assert (l2.read([1, 2, 3])[:, l2.read_masks(1) > 0] == r2[:, l2.read_masks(1) > 0]).all()
    jp = pyramid.build(info, tmp_path / "cache_jpeg", gdal_cache_mb=64, threads="1")      # the default: JPEG Q85
    with rasterio.open(jp.path(jp.levels[0])) as lj:
        diff = np.abs(lj.read([1, 2, 3]).astype(int) - ref.astype(int))[:, ra == 255]
        assert np.median(diff) <= 2 and jp.manifest["settings"]["compress"] == "JPEG"
    assert raster.inspect(striped).fingerprint == info.fingerprint
    with open(striped, "r+b") as fh:                                # a modified source: the cache no longer matches
        fh.seek(info.size // 2)
        fh.write(b"\x00" * 64)
    assert pyramid.Pyramid.find(tmp_path / "cache", raster.inspect(striped)) is None


def test_cancelled_build_leaves_nothing(tmp_path, striped):
    info = raster.inspect(striped)
    calls = {"n": 0}

    class Stop(Exception):
        pass

    def cancel():
        calls["n"] += 1
        if calls["n"] > 3:
            raise Stop()
    with pytest.raises(Stop):
        pyramid.build(info, tmp_path / "cache", cancel=cancel, gdal_cache_mb=64, threads="1", band_rows=64, chunk_cols=300)
    assert list((tmp_path / "cache").iterdir()) == []               # neither the final nor the temporary folder
    assert pyramid.Pyramid.find(tmp_path / "cache", info) is None


def test_an_abandoned_build_folder_is_removed_by_the_next_build(tmp_path, striped):
    import subprocess
    info = raster.inspect(striped)
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    dead = int(done.stdout)                                         # a process that has ended
    (tmp_path / "cache" / f"{pyramid.cache_key(info)}.building-{dead}-1").mkdir(parents=True)
    alive = tmp_path / "cache" / f"{pyramid.cache_key(info)}.building-{os.getppid()}-1"
    alive.mkdir()                                                   # a running process's build is left alone
    pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1")
    names = sorted(p.name for p in (tmp_path / "cache").iterdir())
    assert names == sorted([pyramid.cache_key(info), alive.name])
    assert pyramid._pid_alive(os.getpid()) and not pyramid._pid_alive(dead)


def test_unreadable_strip_is_recorded_and_shown_not_hidden(tmp_path, striped):
    SS.corrupt_strip(striped, 333)
    info = raster.inspect(striped)
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1", band_rows=64, chunk_cols=1000)
    assert pyr.bad_rows == [[333, 333]]
    with rasterio.Env(**raster.READ_ENV):
        ts = tiles.TileSource(info, pyr, threads="1")
        bad = ts.read((0, 1, 1))                                    # rows 256–511 include row 333
        assert bad.status == "partial" and "row(s) 333 (hatched)" in bad.message
        assert all(tuple(px) in ((196, 40, 40), (255, 236, 236)) for px in bad.rgb[333 - 256, :240])   # only that row
        exp = SS.pattern(240, 256, 256, 256)
        good = [y for y in range(256) if y != 333 - 256]
        assert (bad.rgb[good, :240, 0] == exp[0][good]).all() and (bad.rgb[good, :240, 1] == exp[1][good]).all()
        assert ts.read((0, 1, 0)).status == "ok" and ts.read((-1, 0, 0)).status == "ok"
        ts.close()


def test_a_transient_read_failure_is_retried_and_counted(tmp_path, striped, monkeypatch):
    info = raster.inspect(striped)
    real = pixels.read_rgba
    state = {"failed": False}

    def flaky(ds, inf, window, *a, **k):
        if not state["failed"] and window.row_off == 128:
            state["failed"] = True
            raise rasterio.errors.RasterioIOError("simulated transient decode failure")
        return real(ds, inf, window, *a, **k)
    monkeypatch.setattr(pixels, "read_rgba", flaky)
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1", band_rows=64, chunk_cols=1000)
    assert state["failed"] and pyr.manifest["transient_read_failures"] == 1 and pyr.bad_rows == []


def test_band_height_shrinks_to_the_block_cache_budget(tmp_path):
    wide = SS.geotiff(tmp_path / "wide.tif", width=20000, height=64)
    info = raster.inspect(wide)                                     # 80 000 bytes per row
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=8, threads="1", band_rows=256)
    assert pyr.manifest["settings"]["band_rows"] * info.row_bytes * 1.3 <= 8 * 2 ** 20


# ---------------------------------------------------------------------------------------------- worker
def _drain(worker, n, timeout=20):
    got, t0 = [], time.monotonic()
    while len(got) < n and time.monotonic() - t0 < timeout:
        try:
            got.append(worker.results.get(timeout=0.1))
        except Exception:
            pass
    return got


def test_worker_serves_reads_bounds_its_cache_skips_stale_requests_and_releases_the_file(tmp_path):
    p = SS.geotiff(tmp_path / "w.tif", width=3000, height=2000)
    info = raster.inspect(p)
    w = tiles.TileWorker(info, None, session_id=7, gdal_cache_mb=32, tile_cache_mb=1, threads="1")
    keys = [(0,) + k for k in tiles.visible_tiles(0, 0, 0, 3000, 2000, info.width, info.height)]
    w.want(keys)
    got = _drain(w, len(keys))
    assert len(got) == len(keys) and all(sid == 7 and r.status == "ok" for sid, r in got)
    assert w.cache_bytes <= 1 * 2 ** 20 and len(w.cache) <= 5                 # 1 MB budget = 5 tiles of 192 KB
    w.want(keys[:2])                                                        # replaced wanted set: no old work left
    _drain(w, 2)
    many = [(1,) + k for k in tiles.visible_tiles(1, 0, 0, 6000, 4000, info.width, info.height)]
    w.want(many)
    w.want([many[0]])                                                       # the view moved on at once
    time.sleep(0.5)
    assert w.stats["reads"] < len(keys) + 2 + len(many) and w.stats["skipped"] > 0
    t0 = time.monotonic()
    assert w.stop(5) and time.monotonic() - t0 < 5
    assert not w.alive and SS.release(p)                                    # its dataset handles are closed


def test_tile_reads_stay_within_a_bounded_memory_budget(tmp_path):
    from ibm_engine import memory
    p = SS.geotiff(tmp_path / "big.tif", width=24000, height=3000)          # 288 MB decoded, a few MB on disk
    info = raster.inspect(p)
    w = tiles.TileWorker(info, None, session_id=1, gdal_cache_mb=64, tile_cache_mb=16, threads="1")
    base = memory.rss_mb()
    with memory.Sampler(0.05) as s:
        for ty in range(0, 11, 3):
            keys = [(0, tx, ty) for tx in range(0, 94, 6)]
            w.want(keys)
            _drain(w, len(keys))
    w.stop()
    if base is not None and s.peak_mb is not None:
        assert s.peak_mb - base < 64 + 16 + 120, (base, s.peak_mb)          # cache budgets + one band + overhead
    assert w.cache_bytes <= 16 * 2 ** 20


# ---------------------------------------------------------------------------------------------- the project store
def _project(tmp_path, image):
    info = raster.inspect(image)
    return Project.create(tmp_path / "proj" / "site.mpsurvey", info, geo.from_source(info))


def test_features_save_reopen_and_keep_their_history(tmp_path, striped):
    proj = _project(tmp_path, striped)
    pt = proj.add_feature("point", [(10.25, 20.75)], name="Gate & <office>", category="structure")
    ln = proj.add_feature("line", [(100, 100), (400.5, 300.125), (400.5, 300.125), (600, 100)], category="road / track")
    pg = proj.add_feature("polygon", [(200, 200), (300, 200), (300, 260), (200, 260), (200, 200)])
    assert proj.feature(ln).coords == [[100.0, 100.0], [400.5, 300.125], [600.0, 100.0]]   # duplicate vertex dropped
    assert len(proj.feature(pg).coords) == 4                                           # closing vertex not stored
    proj.set_status(pt, "accepted")
    proj.set_status(pg, "rejected")
    proj.edit(ln, note="graded track")
    proj.close()
    again = Project.open(tmp_path / "proj" / "site.mpsurvey")
    f = {x.uid: x for x in again.features()}
    assert f[pt].status == "accepted" and f[pt].coords == [[10.25, 20.75]] and f[pt].name == "Gate & <office>"
    assert f[ln].note == "graded track" and f[pg].status == "rejected" and again.counts() == {
        "draft": 1, "accepted": 1, "rejected": 1}
    again.set_status(ln, "accepted")
    assert again.edit(ln, coords=[(100, 100), (500, 500)]) == "draft"                 # moved geometry: re-review
    again.delete(pg)
    acts = [h["action"] for h in again.history()]
    assert acts[0] == "create" and acts.count("add") == 3 and "delete" in acts
    assert next(h for h in again.history(pg) if h["action"] == "delete")["detail"]["before"]["status"] == "rejected"
    again.close()


def test_invalid_features_are_refused(tmp_path, striped):
    proj = _project(tmp_path, striped)
    for kind, pts in (("line", [(1, 1), (1, 1)]), ("polygon", [(0, 0), (10, 0)]), ("polygon", [(0, 0), (5, 5), (10, 10)]),
                      ("polygon", [(0, 0), (10, 10), (10, 0), (0, 10)]), ("point", [(5000, 5)]), ("point", [(1, 2), (3, 4)])):
        with pytest.raises(SurveyError):
            proj.add_feature(kind, pts)
    assert proj.counts() == {"draft": 0, "accepted": 0, "rejected": 0}
    proj.close()


def test_a_failed_transaction_leaves_the_last_saved_state(tmp_path, striped, monkeypatch):
    proj = _project(tmp_path, striped)
    uid = proj.add_feature("point", [(5, 5)])
    real = proj._log

    def boom(*a, **k):
        real(*a, **k)
        raise OSError("disk full (simulated)")
    monkeypatch.setattr(proj, "_log", boom)
    with pytest.raises(OSError):
        proj.set_status(uid, "accepted")
    monkeypatch.setattr(proj, "_log", real)
    assert proj.feature(uid).status == "draft" and [h["action"] for h in proj.history(uid)] == ["add"]
    proj.close()


def test_source_identity_moves_changes_and_georeferencing_changes(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    img = SS.jpeg(src / "site.jpg")
    proj = _project(tmp_path, img)
    assert proj.check_source() == ("ok", "")
    (src / "site.jgw").write_text(geo.world_file_text(rasterio.transform.from_origin(600000, 3e6, 0.04, 0.04)),
                                  encoding="ascii")
    assert proj.check_source()[0] == "georef-changed"               # a sidecar appeared after the project was made
    (src / "site.jgw").unlink()
    moved = tmp_path / "elsewhere.jpg"
    img.rename(moved)
    assert proj.check_source()[0] == "moved"
    other = SS.jpeg(tmp_path / "other.jpg", width=901)
    with pytest.raises(SurveyError):
        proj.relocate(other)
    proj.relocate(moved)
    assert proj.check_source() == ("ok", "")
    with open(moved, "r+b") as fh:
        fh.seek(200)
        fh.write(b"\x00\x01" * 8)
    assert proj.check_source()[0] == "changed"
    proj.close()


# ---------------------------------------------------------------------------------------------- export
def test_export_writes_only_accepted_features_and_reads_them_back(tmp_path, striped):
    proj = _project(tmp_path, striped)
    a = proj.add_feature("polygon", [(200, 100), (300, 100), (300, 150), (200, 150)], name='Pit "A" & <b>')
    b = proj.add_feature("line", [(150, 50), (450, 650)])
    c = proj.add_feature("point", [(500.5, 350.5)])
    proj.add_feature("point", [(600, 600)])                          # stays a draft
    r = proj.add_feature("point", [(700, 600)])
    for uid in (a, b, c):
        proj.set_status(uid, "accepted")
    proj.set_status(r, "rejected")
    res = export_kml(proj, tmp_path / "out" / "site")
    assert res["exported"] == 3 and res["skipped"] == {"draft": 1, "rejected": 1} and res["readback"]["ok"]
    got = read_kml_features(res["path"])
    assert set(got) == {a, b, c}
    from pyproj import Transformer
    tr = Transformer.from_crs(32643, 4326, always_xy=True)
    with rasterio.open(striped) as ds:                               # independent: rasterio's transform + pyproj
        X, Y = ds.transform @ (500.5, 350.5)
    assert got[c][1][0] == pytest.approx(tr.transform(X, Y), abs=1e-9)
    ring = got[a][1]
    assert ring[0] == ring[-1] and len(ring) == 5
    area2 = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]))
    assert area2 > 0                                                  # counter-clockwise outer boundary
    with zipfile.ZipFile(res["path"]) as z:
        assert z.namelist() == ["doc.kml"] and z.testzip() is None
        assert "Pit &quot;A&quot; &amp; &lt;b&gt;" in z.read("doc.kml").decode() or 'Pit "A" &amp; &lt;b&gt;' in z.read("doc.kml").decode()
    rep = json.loads(Path(res["report"]).read_text(encoding="utf-8"))
    assert rep["source"]["check"] == "ok" and rep["readback"]["ok"] and rep["exported"] == 3
    kml = export_kml(proj, tmp_path / "out" / "site_plain", kmz=False)
    assert Path(kml["path"]).suffix == ".kml" and set(read_kml_features(kml["path"])) == {a, b, c}
    gp = export_gpkg(proj, tmp_path / "out" / "site")
    import geopandas as gpd
    import pyogrio
    layers = {n for n, _ in pyogrio.list_layers(gp["path"])}
    assert layers == {"accepted_points", "accepted_lines", "accepted_polygons"}
    pts = gpd.read_file(gp["path"], layer="accepted_points")
    assert pts.crs.to_epsg() == 32643 and pts.geometry.iloc[0].coords[0] == pytest.approx((X, Y), abs=1e-6)
    proj.close()


def test_measurements_need_positioning_and_use_metres(tmp_path, striped):
    proj = _project(tmp_path, striped)
    g = geo.georef(proj.positioning)
    from shapely.geometry import LineString, Polygon
    m = g.measure(Polygon([(0, 0), (100, 0), (100, 50), (0, 50)]))   # 5 m × 2.5 m at 0.05 m pixels
    assert m["planar_area_m2"] == pytest.approx(12.5) and m["area_m2"] == pytest.approx(12.5, rel=2e-3)
    assert g.measure(LineString([(0, 0), (300, 400)]))["planar_length_m"] == pytest.approx(25.0)
    proj.close()
    jproj = _project(tmp_path / "j", SS.jpeg(tmp_path / "p.jpg"))
    with pytest.raises(geo.PositioningRequired):
        geo.georef(jproj.positioning).measure(Polygon([(0, 0), (1, 0), (1, 1)]))
    jproj.close()


def test_unpositioned_image_cannot_export_until_positioning_is_supplied(tmp_path):
    img = SS.jpeg(tmp_path / "lease.jpg")
    proj = _project(tmp_path, img)
    uid = proj.add_feature("polygon", [(10, 10), (200, 10), (200, 100)])
    proj.set_status(uid, "accepted")
    with pytest.raises(geo.PositioningRequired):
        export_kml(proj, tmp_path / "out" / "lease")
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())   # nothing written
    w = tmp_path / "supplied.jgw"
    w.write_text(geo.world_file_text(rasterio.transform.from_origin(600000, 3000000, 0.04, 0.04)), encoding="ascii")
    proj.set_positioning(geo.from_world_file(proj.source, w, "EPSG:32643"))
    res = export_kml(proj, tmp_path / "out" / "lease")
    assert res["readback"]["ok"] and json.loads(Path(res["report"]).read_text("utf-8"))["positioning"]["kind"] == "user-world-file"
    proj.close()


def test_an_interrupted_export_leaves_no_file(tmp_path, striped, monkeypatch):
    proj = _project(tmp_path, striped)
    uid = proj.add_feature("point", [(5, 5)])
    proj.set_status(uid, "accepted")
    real = zipfile.ZipFile.writestr

    def fail(self, *a, **k):
        real(self, *a, **k)
        raise OSError("disk removed (simulated)")
    monkeypatch.setattr(zipfile.ZipFile, "writestr", fail)
    with pytest.raises(OSError):
        export_kml(proj, tmp_path / "out" / "site")
    assert list((tmp_path / "out").iterdir()) == []
    proj.close()
