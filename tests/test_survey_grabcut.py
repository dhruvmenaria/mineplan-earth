"""Assist method `grabcut` v1 (colour-region start refined by OpenCV GrabCut): exact on sharp synthetic outlines,
much better than one colour range on a textured object (a two-tone speckled crown), include/exclude points honoured,
transparency, fill, painted lines and unreadable rows handled like the colour-region method, deterministic, its own
identity (colour-region identities unchanged), a clear message without OpenCV, and usable from the scorecard.
Synthetic images only."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import assist, raster, scorecard  # noqa: E402
from test_survey_assist import BUND, FIELD, SAND, _bounds, canvas, png  # noqa: E402

GC = {"method": "grabcut"}


def crown(path, w=400, h=400, cx=200, cy=200, r=70):
    """A round 'tree crown' of two very different greens (speckled half and half) on noisy brown ground."""
    from rasterio.transform import from_origin
    rng = np.random.default_rng(7)
    rgb = np.empty((3, h, w), np.int16)
    rgb[:] = np.array((150, 115, 80))[:, None, None]
    rgb += rng.integers(-12, 13, (3, h, w))
    yy, xx = np.mgrid[0:h, 0:w]
    inside = (xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= r * r
    pick = rng.random((h, w)) < 0.5
    for sel, col in ((inside & pick, (35, 80, 35)), (inside & ~pick, (95, 150, 70))):
        for i in range(3):
            rgb[i][sel] = col[i] + rng.integers(-8, 9, sel.sum())
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=3, dtype="uint8", crs="EPSG:32643",
                           transform=from_origin(500000, 2700000, 0.05, 0.05), photometric="RGB") as ds:
            ds.write(np.clip(rgb, 0, 255).astype(np.uint8))
    return path


@pytest.fixture(autouse=True)
def _fresh_patch_cache():
    assist._PATCH_CACHE.update(key=None, val=None)
    yield


def test_a_textured_crown_is_outlined_where_one_colour_range_fails(tmp_path):
    from shapely.geometry import Point
    info = raster.inspect(crown(tmp_path / "crown.tif"))
    truth = Point(200, 200).buffer(70, 256)
    box, seed = (110, 110, 290, 290), [(200, 200)]
    colour = scorecard.compare(truth, _bounds(assist.propose(info, None, box, seeds=seed)))
    rec = assist.propose(info, None, box, seeds=seed, params=GC)
    gc = scorecard.compare(truth, _bounds(rec))
    assert colour["iou"] < 0.2                               # one colour range catches a speck of one green
    assert gc["iou"] > 0.95 and gc["boundary_p95_px"] < 3     # GrabCut follows the whole crown
    assert rec["method"] == "grabcut" and rec["method_version"] == assist.GRABCUT_VERSION
    m = rec["metrics"]["grabcut"]
    assert m["iterations"] == assist.GRABCUT_ITERATIONS and m["added_px"] > 0
    assert any("GrabCut refined" in n for n in rec["metrics"]["notes"])
    again = assist.propose(info, None, box, seeds=seed, params=GC)
    assert again["outer"] == rec["outer"] and again["key"] == rec["key"]     # deterministic


def test_sharp_outline_hole_and_transparency_stay_exact(tmp_path):
    from shapely.geometry import Polygon
    info = raster.inspect(SS.scene(tmp_path / "s.tif"))
    rec = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)], params=GC)
    want = Polygon([(300, 200), (500, 200), (500, 400), (300, 400)], [[(375, 275), (425, 275), (425, 325), (375, 325)]])
    assert _bounds(rec).symmetric_difference(want).area < 1e-6    # the same-red transparent strip is never joined
    with pytest.raises(assist.AssistError, match="transparent"):
        assist.propose(info, None, (480, 150, 650, 450), seeds=[(530, 300)], params=GC)


def test_exclude_and_include_points_are_honoured(tmp_path):
    rgb = canvas(600, 400, (120, 120, 120))
    rgb[:, 50:350, 100:500] = np.array(FIELD, np.uint8)[:, None, None]
    rgb[:, 50:350, 299:301] = np.array(BUND, np.uint8)[:, None, None]
    rgb[:, 240:246, 299:301] = np.array(FIELD, np.uint8)[:, None, None]       # a gap: the parcels touch
    info = raster.inspect(png(tmp_path / "gap.png", rgb))
    whole = assist.propose(info, None, (60, 30, 560, 370), seeds=[(200, 200)], params=GC)
    assert _bounds(whole).bounds[2] == pytest.approx(500, abs=1)
    cut = assist.propose(info, None, (60, 30, 560, 370), seeds=[(200, 200)], exclude=[(420, 200)], params=GC)
    from shapely.geometry import Point
    assert _bounds(cut).bounds[2] < 305 and not _bounds(cut).contains(Point(420, 200))


def test_fill_painted_lines_and_unreadable_rows(tmp_path):
    rgb = canvas(600, 400, (255, 255, 255))
    rgb[:, 50:350, 50:550] = np.array(SAND, np.uint8)[:, None, None]
    rgb[:, 50:350, 299:301] = np.array((213, 60, 45), np.uint8)[:, None, None]   # a painted red line
    info = raster.inspect(png(tmp_path / "photo.png", rgb))
    rec = assist.propose(info, None, (20, 20, 580, 380), seeds=[(150, 200)], params=dict(GC, tolerance=25))
    assert _bounds(rec).bounds == pytest.approx((50, 50, 550, 350), abs=1.5)    # across the line, not into the fill
    with pytest.raises(assist.AssistError, match="fill"):
        assist.propose(info, None, (0, 0, 200, 200), seeds=[(20, 20)], params=GC)
    from rasterio.transform import from_origin
    img = canvas(400, 300, (120, 120, 120))
    img[:, 50:250, 100:300] = np.array(FIELD, np.uint8)[:, None, None]
    p = tmp_path / "striped.tif"
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(p, "w", driver="GTiff", width=400, height=300, count=4, dtype="uint8", crs="EPSG:32643",
                           transform=from_origin(500000, 2700000, 0.05, 0.05), photometric="RGB", alpha="YES",
                           tiled=False, blockysize=1, compress="lzw") as ds:
            ds.write(np.concatenate([img, np.full((1, 300, 400), 255, np.uint8)]))
    SS.corrupt_strip(p, 150)
    row = assist.propose(raster.inspect(p), None, (60, 20, 340, 280), seeds=[(150, 100)], params=GC)
    assert _bounds(row).bounds == pytest.approx((100, 50, 300, 250), abs=1.5) and row["holes"] == []


def test_identity_colour_region_unchanged_grabcut_separate(tmp_path):
    info = raster.inspect(SS.scene(tmp_path / "s.tif"))
    box, seeds = (250, 150, 650, 450), [(320, 220)]
    cr = assist.propose(info, None, box, seeds=seeds)
    old = {"m": "colour-region", "v": "2", "p": cr["params"], "src": info.fingerprint,
           "box": [250, 150, 650, 450], "seeds": [[320, 220]]}
    assert cr["key"] == hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()   # as before GrabCut
    assert "method" not in cr["params"] and cr["method"] == "colour-region"
    gc = assist.propose(info, None, box, seeds=seeds, params=GC)
    assert gc["key"] != cr["key"] and gc["params"]["method"] == "grabcut"
    with pytest.raises(assist.AssistError, match="Unknown"):
        assist.propose(info, None, box, seeds=seeds, params={"method": "magic"})


def test_without_opencv_the_message_says_what_to_install(tmp_path, monkeypatch):
    info = raster.inspect(SS.scene(tmp_path / "s.tif"))
    monkeypatch.setitem(sys.modules, "cv2", None)
    with pytest.raises(assist.AssistError, match="opencv-python-headless"):
        assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)], params=GC)
    assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)])        # colour-region still works


def test_the_scorecard_compares_the_methods(tmp_path):
    from survey import geo
    from survey.store import Project
    info = raster.inspect(crown(tmp_path / "crown.tif"))
    p = Project.create(tmp_path / "c.mpsurvey", info, geo.from_source(info))
    try:
        from shapely.geometry import Point
        ring = [list(c) for c in list(Point(200, 200).buffer(70, 64).exterior.coords)[:-1]]
        uid = p.add_feature("polygon", ring, category="vegetation")
        p.set_reference(uid, True)
        p.set_status(uid, "accepted")
        a = scorecard.run(info, None, p.references(), None, {"tolerance": 10})
        b = scorecard.run(info, None, p.references(), None, dict(GC, tolerance=10))
        assert a["method"] == "colour-region v2" and b["method"] == "grabcut v1" and b["params"]["method"] == "grabcut"
        assert b["summary"]["overall"]["iou_mean"] > a["summary"]["overall"]["iou_mean"] + 0.5
        assert "grabcut v1" in scorecard.headline(b)
    finally:
        p.close()
