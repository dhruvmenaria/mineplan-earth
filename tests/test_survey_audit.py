"""Regression tests for the findings of the 16 December 2026 audit of the survey image reader and KML/KMZ export
(each confirmed by an independent reproduction). Synthetic files only."""
from __future__ import annotations

import json
import os
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import export as EX  # noqa: E402
from survey import geo, pixels, pyramid, raster, tiles  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402
from rasterio.transform import from_origin  # noqa: E402

T = from_origin(500000, 2700000, 0.05, 0.05)


def _write(path, data, **kw):
    prof = dict(driver="GTiff", width=data.shape[2], height=data.shape[1], count=data.shape[0], dtype=data.dtype.name,
                crs="EPSG:32643", transform=T)
    prof.update(kw)
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path, "w", **prof) as ds:
            ds.write(data)
    return Path(path)


def _project(tmp_path, img):
    info = raster.inspect(img)
    return Project.create(tmp_path / "p" / "s.mpsurvey", info, geo.from_source(info))


# ---------------------------------------------------------------------------------------------- image reader
def test_r1_nodata_rgb_keeps_pixels_whose_first_band_equals_nodata(tmp_path):
    d = np.full((3, 64, 64), 90, np.uint8)
    d[:, 50, 50] = (0, 40, 60)                     # red is the no-data value, green and blue are not: real pixel
    d[:, 10, 10] = (0, 0, 0)                       # all bands no-data: really empty
    info = raster.inspect(_write(tmp_path / "n.tif", d, nodata=0, photometric="RGB"))
    assert info.mask_kind == "nodata"
    with rasterio.open(info.path) as ds:
        rgb, a = pixels.read_rgba(ds, info, None)
    assert a[50, 50] == 255 and tuple(rgb[:, 50, 50]) == (0, 40, 60) and a[10, 10] == 0


def test_r2_stored_overviews_that_stop_early_are_not_stretched(tmp_path):
    img = SS.geotiff(tmp_path / "o.tif", width=4096, height=4096, striped=False, overviews=[2])
    info = raster.inspect(img)
    assert tiles.stored_reach(info) == 4 and pyramid.needs_overviews(info)
    assert tiles.plan_for(info, None, -2) == ("stored", 4)
    assert tiles.plan_for(info, None, -3)[0] == "needs-overviews"      # no unbounded read of the x2 overview
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads=1)
    assert tiles.plan_for(info, pyr, -3)[0] == "level"
    full = raster.inspect(SS.geotiff(tmp_path / "f.tif", width=1000, height=700, striped=False, overviews=[2, 4]))
    assert not pyramid.needs_overviews(full)                          # its overviews reach one tile


def test_r4_palette_images_show_their_colours_and_transparent_entries(tmp_path):
    idx = np.zeros((1, 32, 32), np.uint8)
    idx[0, :, 16:] = 1
    idx[0, :4, :4] = 3
    p = _write(tmp_path / "pal.tif", idx, photometric="PALETTE")
    with rasterio.open(p, "r+") as ds:                # a GeoTIFF colour map holds colours (no transparency)
        ds.write_colormap(1, {0: (255, 0, 0, 255), 1: (0, 255, 0, 255), 2: (0, 0, 255, 255), 3: (9, 9, 9, 255)})
    info = raster.inspect(p)
    assert info.palette and info.rgb_bands == [1, 1, 1]
    with rasterio.open(p) as ds:
        rgb, a = pixels.read_rgba(ds, info, None)
    assert tuple(rgb[:, 10, 5]) == (255, 0, 0) and tuple(rgb[:, 10, 20]) == (0, 255, 0) and a.min() == 255
    from PIL import Image                             # a palette PNG with a transparent entry (tRNS)
    im = Image.fromarray(idx[0], "P")
    im.putpalette([255, 0, 0, 0, 255, 0, 0, 0, 255, 9, 9, 9] + [0] * (256 * 3 - 12))
    im.save(tmp_path / "pal.png", transparency=3)
    info2 = raster.inspect(tmp_path / "pal.png")
    assert info2.palette and info2.mask_kind in ("palette", "nodata")     # GDAL reports a single tRNS entry as no-data
    with raster.open_read(tmp_path / "pal.png") as ds:
        rgb2, a2 = pixels.read_rgba(ds, info2, None)
    assert a2[1, 1] == 0 and a2[10, 5] == 255 and tuple(rgb2[:, 10, 20]) == (0, 255, 0)
    assert "colour-map" in dict(info2.summary_rows())["Transparency"]


def test_r5_float_rgba_reads_instead_of_failing(tmp_path):
    d = np.ones((4, 16, 16), np.float32) * 0.5
    d[3] = 1.0
    d[3, :, :4] = 0.0
    p = _write(tmp_path / "f.tif", d, photometric="RGB", alpha="YES")
    info = raster.inspect(p)
    with rasterio.open(p) as ds:
        rgb, a = pixels.read_rgba(ds, info, None, stretch=pixels.Stretch.for_dataset(ds, info))
    assert a[0, 0] == 0 and a[0, 10] == 255 and rgb.dtype == np.uint8


def test_r6_r7_cache_rejects_a_newer_file_and_survives_a_damaged_manifest(tmp_path):
    img = SS.geotiff(tmp_path / "s.tif", width=600, height=400)
    info = raster.inspect(img)
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads=1)
    os.utime(img, ns=(info.mtime_ns + 10 ** 9, info.mtime_ns + 10 ** 9))     # touched in place, same size
    assert pyramid.Pyramid.find(tmp_path / "cache", raster.inspect(img)) is None
    man = pyr.folder / pyramid.MANIFEST
    for bad in ("[1, 2]", '{"format": "x"}', json.dumps({**pyr.manifest, "levels": [{"factor": "2"}]}),
                json.dumps({**pyr.manifest, "source": "text"})):
        man.write_text(bad, encoding="utf-8")
        assert pyramid.Pyramid.find(tmp_path / "cache", info) is None          # ignored, never an error
    assert pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads=1).levels   # and rebuilt


def test_r8_a_finished_build_is_kept_and_adopted_when_the_rename_is_blocked(tmp_path, monkeypatch):
    info = raster.inspect(SS.geotiff(tmp_path / "s.tif", width=600, height=400))
    real = os.replace

    def locked(a, b):
        if ".building-" in str(a):
            raise PermissionError(5, "Access is denied")
        return real(a, b)
    monkeypatch.setattr(pyramid.os, "replace", locked)
    monkeypatch.setattr(pyramid.time, "sleep", lambda s: None)
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads=1)
    assert ".building-" in pyr.folder.name and pyr.levels                  # kept, usable
    monkeypatch.setattr(pyramid.os, "replace", real)
    again = pyramid.Pyramid.find(tmp_path / "cache", info)                # adopted and renamed later
    assert again is not None and again.folder.name == pyramid.cache_key(info)


# ---------------------------------------------------------------------------------------------- KML / KMZ
def test_kml1_area_is_right_whatever_the_hole_winding(tmp_path):
    proj = _project(tmp_path, SS.geotiff(tmp_path / "s.tif", width=400, height=300))
    g = geo.georef(proj.positioning)
    from shapely.geometry import Polygon
    outer = [(0, 0), (200, 0), (200, 200), (0, 200)]                      # 10 m × 10 m at 0.05 m
    hole = [(50, 50), (150, 50), (150, 150), (50, 150)]                   # 5 m × 5 m, same winding as the outer
    for h in (hole, hole[::-1]):
        m = g.measure(Polygon(outer, [h]))
        assert m["area_m2"] == pytest.approx(75.0, rel=2e-3) and m["planar_area_m2"] == pytest.approx(75.0)
    proj.close()


def test_kml2_3_5_names_with_dots_control_characters_and_html(tmp_path):
    proj = _project(tmp_path, SS.geotiff(tmp_path / "s.tif", width=400, height=300))
    uid = proj.add_feature("point", [(10, 10)], name="Gate\x0b A & <B>", category="pit & dump <x>")
    proj.edit(uid, note="line 1\x0cline 2 <b>bold</b>")
    proj.set_status(uid, "accepted")
    a = EX.export_kml(proj, tmp_path / "out" / "Pit 1.5_reviewed_1")
    b = EX.export_kml(proj, tmp_path / "out" / "Pit 1.5_reviewed_2")
    assert Path(a["path"]).name == "Pit 1.5_reviewed_1.kmz" and Path(b["path"]).name == "Pit 1.5_reviewed_2.kmz"
    assert a["readback"]["ok"] and len(list((tmp_path / "out").glob("*.kmz"))) == 2   # nothing overwritten
    doc = zipfile.ZipFile(a["path"]).read("doc.kml").decode()
    assert "\x0b" not in doc and "\x0c" not in doc
    got = EX.read_kml_features(a["path"], details=True)[uid]
    assert got[3]["name"] == "Gate A & <B>"
    import xml.etree.ElementTree as ET
    desc = [d.text for d in ET.fromstring(doc.encode()).iter(EX.NS + "description")][-1]
    assert "pit &amp; dump &lt;x&gt;" in desc and "&lt;b&gt;bold&lt;/b&gt;" in desc and "<br/>" in desc
    gp = EX.export_gpkg(proj, tmp_path / "out" / "Pit 1.5_reviewed_1")
    assert Path(gp["path"]).name == "Pit 1.5_reviewed_1.gpkg"
    proj.close()


def test_kml4_readback_checks_names_and_attributes(tmp_path, monkeypatch):
    proj = _project(tmp_path, SS.geotiff(tmp_path / "s.tif", width=400, height=300))
    uid = proj.add_feature("point", [(10, 10)], name="right")
    proj.set_status(uid, "accepted")
    real = EX.build_kml
    monkeypatch.setattr(EX, "build_kml", lambda *a: real(*a).replace("<name>right</name>", "<name>WRONG</name>")
                        .replace("<value>accepted</value>", "<value>draft</value>"))
    with pytest.raises(SurveyError, match="name|status"):
        EX.export_kml(proj, tmp_path / "out" / "x")
    assert not list((tmp_path / "out").glob("*.kmz"))
    proj.close()


def test_kml6_a_locked_output_gives_a_clear_message(tmp_path, monkeypatch):
    proj = _project(tmp_path, SS.geotiff(tmp_path / "s.tif", width=400, height=300))
    uid = proj.add_feature("point", [(10, 10)])
    proj.set_status(uid, "accepted")

    def locked(a, b):
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(EX.os, "replace", locked)
    with pytest.raises(SurveyError, match="open in another program"):
        EX.export_kml(proj, tmp_path / "out" / "x")
    assert not list((tmp_path / "out").glob("partial-*"))
    proj.close()


def test_kml7_source_state_is_checked_reported_and_new_georeferencing_refused(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    img = SS.jpeg(src / "photo.jpg")
    proj = _project(tmp_path, img)
    w = tmp_path / "w.jgw"
    w.write_text(geo.world_file_text(from_origin(600000, 3000000, 0.04, 0.04)), encoding="ascii")
    proj.set_positioning(geo.from_world_file(proj.source, w, "EPSG:32643"))
    uid = proj.add_feature("point", [(10, 10)])
    proj.set_status(uid, "accepted")
    assert EX.export_kml(proj, tmp_path / "out" / "a")["source_state"] == "ok"
    (src / "photo.jgw").write_text(geo.world_file_text(from_origin(700000, 3000000, 0.04, 0.04)), encoding="ascii")
    with pytest.raises(SurveyError, match="refused"):
        EX.export_kml(proj, tmp_path / "out" / "b")                          # the image now declares other positions
    (src / "photo.jgw").unlink()
    img.rename(tmp_path / "moved.jpg")
    res = EX.export_kml(proj, tmp_path / "out" / "c")
    assert res["source_state"] == "moved" and "not at" in res["source_note"]
    assert json.loads(Path(res["report"]).read_text("utf-8"))["source"]["check"] == "moved"
    proj.close()


def test_kml8_shapes_that_would_collapse_are_refused(tmp_path):
    proj = _project(tmp_path, SS.geotiff(tmp_path / "s.tif", width=400, height=300))
    with pytest.raises(SurveyError):
        proj.add_feature("polygon", [(100, 100), (100.001, 100), (100, 100.001)])
    with pytest.raises(SurveyError):
        proj.add_feature("line", [(100, 100), (100.0001, 100)])
    proj.add_feature("polygon", [(100, 100), (101, 100), (100, 101)])        # half a pixel² is fine
    proj.close()
