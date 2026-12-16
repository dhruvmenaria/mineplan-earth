"""Drone-survey M2, first step: box/click-assisted proposals (weight-free colour-region method), their store
(provenance, accept/reject/discard, rejections that never return), polygons with holes, export of holes, and the
migration of M1 project files. Synthetic images only: a red square with a grey hole on a grey background, whose exact
outline is known, next to a TRANSPARENT strip of the same red."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import assist, geo, pyramid, raster  # noqa: E402
from survey.export import export_gpkg, export_kml, read_kml_features  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import SCHEMA_VERSION, Project  # noqa: E402

scene = SS.scene


def _bounds(rec):
    from shapely.geometry import Polygon
    return Polygon(rec["outer"], rec["holes"] or None)


def test_native_proposal_follows_the_outline_exactly_and_keeps_the_hole(tmp_path):
    info = raster.inspect(scene(tmp_path / "s.tif"))
    rec = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)])
    from shapely.geometry import Polygon, box
    want = Polygon(box(300, 200, 500, 400).exterior.coords, [box(375, 275, 425, 325).exterior.coords])
    got = _bounds(rec)
    assert got.symmetric_difference(want).area < 1e-6                      # exact at native scale
    assert rec["metrics"]["holes"] == 1 and len(rec["holes"]) == 1
    assert rec["patch"]["level_factor"] == 1 and rec["patch"]["col_off"] == 250 and rec["patch"]["out_width"] == 400
    assert rec["method"] == "colour-region" and rec["source_fingerprint"] == info.fingerprint
    assert rec["metrics"]["pixels_from"] == "original, native pixels" and rec["metrics"]["notes"] == []


def test_transparent_pixels_of_the_same_colour_are_never_included(tmp_path):
    info = raster.inspect(scene(tmp_path / "s.tif"))
    rec = assist.propose(info, None, (250, 150, 650, 450), seeds=[(450, 380)])
    assert _bounds(rec).bounds[2] == pytest.approx(500)                     # stops where the alpha says "no image"
    with pytest.raises(assist.AssistError):
        assist.propose(info, None, (480, 150, 650, 450), seeds=[(530, 300)])   # a seed on transparency


def test_reduced_working_scale_is_recorded_and_bounded(tmp_path):
    info = raster.inspect(scene(tmp_path / "big.tif", 4000, 3000, sq=(1000, 1000, 2000, 2000),
                                hole=(1400, 1400, 1600, 1600), clear=(2000, 1000, 2300, 2000)))
    rec = assist.propose(info, None, (500, 500, 2500, 2500), seeds=[(1100, 1100)])
    p = rec["patch"]
    assert p["level_factor"] == 4 and (p["out_width"], p["out_height"]) == (500, 500)
    g = _bounds(rec)
    assert g.bounds == pytest.approx((1000, 1000, 2000, 2000), abs=4) and len(rec["holes"]) == 1
    assert any("1:4" in n for n in rec["metrics"]["notes"])                 # the precision is stated
    ref = (1000 * 1000 - 200 * 200)
    assert abs(g.area - ref) / ref < 0.02
    # with display overviews the same box is read from the cached level, not the original
    pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1", compress="DEFLATE")
    rec2 = assist.propose(info, pyr, (500, 500, 2500, 2500), seeds=[(1100, 1100)])
    assert rec2["metrics"]["pixels_from"] == "display overview ×4" and _bounds(rec2).bounds == pytest.approx(g.bounds, abs=8)


def test_a_region_touching_the_box_is_flagged_and_noise_is_tolerated(tmp_path):
    info = raster.inspect(scene(tmp_path / "n.tif", noise=6))
    rec = assist.propose(info, None, (320, 220, 480, 380), seeds=[(330, 230)])   # box inside the square
    assert rec["metrics"]["touches_box_edge_pct"] > 50 and "continues beyond the box" in rec["metrics"]["notes"][0]
    full = assist.propose(info, None, (250, 150, 650, 450), seeds=[(330, 230)])
    assert len(full["holes"]) == 1 and full["metrics"]["touches_box_edge_pct"] == 0.0


def test_same_request_same_key_and_a_rejection_never_returns(tmp_path):
    img = scene(tmp_path / "s.tif")
    info = raster.inspect(img)
    proj = Project.create(tmp_path / "p" / "s.mpsurvey", info, geo.from_source(info))
    r1 = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)])
    r2 = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)])
    assert r1["key"] == r2["key"] and r1["outer"] == r2["outer"]            # deterministic
    pr = proj.add_proposal(r1)
    assert pr["status"] == "pending" and proj.pending_proposal()["uid"] == pr["uid"]
    proj.decide_proposal(pr["uid"], "reject")
    proj.close()
    proj = Project.open(tmp_path / "p" / "s.mpsurvey")                      # resume: the rejection is remembered
    again = proj.add_proposal(r2)
    assert again["status"] == "rejected" and again["uid"] == pr["uid"] and proj.pending_proposal() is None
    other = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)], params={"tolerance": 30})
    assert other["key"] != r1["key"] and proj.add_proposal(other)["status"] == "pending"
    with pytest.raises(SurveyError):
        proj.decide_proposal(pr["uid"], "accept")                            # a decided proposal stays decided
    proj.close()


def test_accepted_proposal_becomes_a_draft_polygon_with_its_hole_and_exports_it(tmp_path):
    img = scene(tmp_path / "s.tif")
    info = raster.inspect(img)
    proj = Project.create(tmp_path / "p" / "s.mpsurvey", info, geo.from_source(info))
    pr = proj.add_proposal(assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)]))
    fid = proj.decide_proposal(pr["uid"], "accept", category="disturbed / excavated ground")
    f = proj.feature(fid)
    assert f.status == "draft" and len(f.holes) == 1 and f.origin.startswith(f"proposal:{pr['uid']} colour-region v2")
    assert proj.proposal(pr["uid"])["feature_uid"] == fid and proj.proposal(pr["uid"])["status"] == "accepted"
    assert f.geometry().area == pytest.approx(40000 - 2500)
    with pytest.raises(SurveyError):
        export_kml(proj, tmp_path / "out" / "x")                             # still a draft: nothing to export
    proj.set_status(fid, "accepted")
    res = export_kml(proj, tmp_path / "out" / "x")
    kind, outer, inner = read_kml_features(res["path"])[fid]
    assert kind == "polygon" and len(inner) == 1 and res["readback"]["ok"]
    area2 = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(inner[0], inner[0][1:]))
    assert area2 < 0                                                         # the hole runs clockwise
    import zipfile
    doc = zipfile.ZipFile(res["path"]).read("doc.kml").decode()
    assert "innerBoundaryIs" in doc and f"proposal:{pr['uid']}" in doc
    import geopandas as gpd
    gp = gpd.read_file(export_gpkg(proj, tmp_path / "out" / "x")["path"], layer="accepted_polygons")
    assert len(gp.geometry.iloc[0].interiors) == 1 and gp["origin"].iloc[0].startswith("proposal:")
    acts = [h["action"] for h in proj.history()]
    assert {"proposal", "proposal-accepted", "add", "status"} <= set(acts)
    proj.close()


def test_holes_are_validated(tmp_path):
    info = raster.inspect(scene(tmp_path / "s.tif"))
    proj = Project.create(tmp_path / "p" / "s.mpsurvey", info, geo.from_source(info))
    outer = [(100, 100), (300, 100), (300, 300), (100, 300)]
    with pytest.raises(SurveyError):
        proj.add_feature("polygon", outer, holes=[[(350, 350), (380, 350), (380, 380)]])     # hole outside
    with pytest.raises(SurveyError):
        proj.add_feature("line", [(1, 1), (5, 5)], holes=[[(2, 2), (3, 2), (3, 3)]])
    uid = proj.add_feature("polygon", outer, holes=[[(150, 150), (200, 150), (200, 200), (150, 200)]])
    assert proj.feature(uid).geometry().area == pytest.approx(40000 - 2500)
    proj.close()


def test_an_m1_project_file_is_migrated_once_and_keeps_its_work(tmp_path):
    info = raster.inspect(scene(tmp_path / "s.tif"))
    path = tmp_path / "p" / "old.mpsurvey"
    proj = Project.create(path, info, geo.from_source(info))
    uid = proj.add_feature("polygon", [(10, 10), (60, 10), (60, 60)], name="hand drawn")
    proj.set_status(uid, "accepted")
    proj.close()
    con = sqlite3.connect(str(path))                                         # turn it into a version-1 file
    con.executescript("DROP TABLE proposals; ALTER TABLE features DROP COLUMN holes; "
                      "ALTER TABLE features DROP COLUMN origin;")
    con.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
    con.commit()
    con.close()
    p = Project.open(path)
    assert p.get("schema_version") == SCHEMA_VERSION == 2
    f = p.feature(uid)
    assert f.name == "hand drawn" and f.status == "accepted" and f.holes == [] and f.origin == ""
    assert p.proposals() == [] and [h for h in p.history() if h["action"] == "migrate"][0]["detail"] == {"from": 1, "to": 2}
    p.close()
    p = Project.open(path)                                                   # opening again does not migrate again
    assert len([h for h in p.history() if h["action"] == "migrate"]) == 1
    p.close()


def test_editing_words_keeps_acceptance_editing_geometry_returns_to_draft(tmp_path):
    info = raster.inspect(scene(tmp_path / "s.tif"))
    proj = Project.create(tmp_path / "p" / "s.mpsurvey", info, geo.from_source(info))
    outer = [(100, 100), (300, 100), (300, 300), (100, 300)]
    hole = [(150, 150), (200, 150), (200, 200), (150, 200)]
    uid = proj.add_feature("polygon", outer, holes=[hole], name="pit")
    proj.set_status(uid, "accepted")
    assert proj.edit(uid, name="pit A", note="checked") == "accepted"        # words only: still accepted
    moved_hole = [(160, 160), (210, 160), (210, 210), (160, 210)]
    assert proj.edit(uid, holes=[moved_hole]) == "draft"                     # a moved hole is a new shape
    f = proj.feature(uid)
    assert f.holes == [[list(p) for p in moved_hole]] and f.name == "pit A"
    with pytest.raises(SurveyError):
        proj.edit(uid, coords=[(100, 100), (300, 300), (300, 100), (100, 300)])   # crossing edges refused
    with pytest.raises(SurveyError):
        proj.edit(uid, coords=[(100, 100), (140, 100), (140, 140), (100, 140)])   # the hole would fall outside
    assert proj.feature(uid).coords == [list(p) for p in outer]              # unchanged after refusals
    assert proj.edit(uid, holes=[]) == "draft" and proj.feature(uid).holes == []
    edits = [h["detail"] for h in proj.history(uid) if h["action"] == "edit"]
    assert [e["geometry_changed"] for e in edits] == [False, True, True]
    line = proj.add_feature("line", [(10, 10), (50, 50)])
    with pytest.raises(SurveyError):
        proj.edit(line, holes=[hole])
    proj.close()


def paint(path, rects, width=800, height=600):
    """RGBA GeoTIFF: grey, then each (x0, y0, x1, y1), colour painted in order; all opaque."""
    from rasterio.transform import from_origin
    rgb = np.empty((3, height, width), np.uint8)
    rgb[:] = np.array(SS.GREY, np.uint8)[:, None, None]
    for (x0, y0, x1, y1), col in rects:
        rgb[:, y0:y1, x0:x1] = np.array(col, np.uint8)[:, None, None]
    a = np.full((1, height, width), 255, np.uint8)
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=4, dtype="uint8",
                           crs="EPSG:32643", transform=from_origin(500000, 2700000, 0.05, 0.05), photometric="RGB",
                           alpha="YES") as ds:
            ds.write(np.concatenate([rgb, a]))
    return Path(path)


ORANGE, LIGHT_RED = (210, 120, 40), (215, 40, 40)          # 81 and 15 colour units from RED


def test_include_points_extend_the_region_into_another_colour(tmp_path):
    info = raster.inspect(paint(tmp_path / "i.tif", [((300, 200, 500, 400), SS.RED), ((500, 200, 600, 400), ORANGE)]))
    box = (250, 150, 650, 450)
    red = assist.propose(info, None, box, seeds=[(320, 220)])
    assert _bounds(red).bounds == pytest.approx((300, 200, 500, 400))       # orange is too different
    both = assist.propose(info, None, box, seeds=[(320, 220), (560, 300)])
    g = _bounds(both)
    assert g.geom_type == "Polygon" and g.bounds == pytest.approx((300, 200, 600, 400)) and g.area == pytest.approx(60000)
    assert both["prompt"]["seeds"] == [[320.0, 220.0], [560.0, 300.0]] and both["key"] != red["key"]


def test_exclude_points_cut_out_a_similar_colour_and_report_what_they_cannot(tmp_path):
    info = raster.inspect(paint(tmp_path / "e.tif", [((300, 200, 500, 400), SS.RED), ((380, 260, 420, 300), LIGHT_RED)]))
    box = (250, 150, 650, 450)
    whole = assist.propose(info, None, box, seeds=[(320, 220)])
    assert whole["holes"] == [] and _bounds(whole).area == pytest.approx(40000)   # within tolerance: included
    cut = assist.propose(info, None, box, seeds=[(320, 220)], exclude=[(400, 280)])
    g = _bounds(cut)
    assert len(cut["holes"]) == 1 and g.area == pytest.approx(40000 - 1600)       # the lighter patch is now a hole
    assert cut["prompt"]["exclude"] == [[400.0, 280.0]] and cut["key"] != whole["key"]
    assert cut["metrics"]["exclude_colours_lab"] and cut["metrics"]["notes"] == []
    same = assist.propose(info, None, box, seeds=[(320, 220)], exclude=[(460, 360)])   # the object's own colour
    assert _bounds(same).area == pytest.approx(40000)                         # not wiped out …
    assert any("nearly the object's colour" in n for n in same["metrics"]["notes"])   # … and the reason is stated
    with pytest.raises(assist.AssistError):
        assist.propose(info, None, box, seeds=[(320, 220)], exclude=[(700, 500)])    # outside the box


def test_an_include_point_on_a_separate_patch_is_reported(tmp_path):
    info = raster.inspect(paint(tmp_path / "s.tif", [((300, 200, 400, 300), SS.RED), ((450, 200, 550, 300), SS.RED)]))
    rec = assist.propose(info, None, (250, 150, 600, 350), seeds=[(320, 220), (500, 250)])
    assert _bounds(rec).bounds == pytest.approx((300, 200, 400, 300))         # one part: the first point's
    assert any("separate part" in n for n in rec["metrics"]["notes"])


# ---------------------------------------------------------------------------------------------- method version 2
def png(path, rgb):
    """An RGB PNG without any mask or georeferencing (like the owner's JPEG, but lossless)."""
    from PIL import Image
    Image.fromarray(np.moveaxis(rgb, 0, -1), "RGB").save(path)
    return Path(path)


def canvas(width, height, colour):
    out = np.empty((3, height, width), np.uint8)
    out[:] = np.array(colour, np.uint8)[:, None, None]
    return out


SAND, FIELD, BUND = (205, 175, 130), (150, 170, 90), (110, 125, 70)


def test_a1_unreadable_rows_are_transparent_not_a_crash(tmp_path):
    img = SS.geotiff(tmp_path / "bad.tif", width=600, height=400)
    SS.corrupt_strip(img, 200)
    info = raster.inspect(img)
    rec = assist.propose(info, None, (100, 150, 400, 260), seeds=[(150, 170)], params={"tolerance": 60})
    assert rec["metrics"]["unreadable_rows"] == 1 and "could not be read here (from row 200)" in rec["metrics"]["notes"][0]


def test_a2_a3_fill_is_not_image_and_painted_lines_do_not_cut(tmp_path):
    rgb = canvas(600, 400, (255, 255, 255))                 # white fill around the photo
    rgb[:, 50:350, 50:550] = np.array(SAND, np.uint8)[:, None, None]
    rgb[:, 50:350, 299:301] = np.array((213, 60, 45), np.uint8)[:, None, None]   # a painted red line across the sand
    info = raster.inspect(png(tmp_path / "photo.png", rgb))
    assert info.mask_kind == "none"
    rec = assist.propose(info, None, (20, 20, 580, 380), seeds=[(150, 200)], params={"tolerance": 25})
    g = _bounds(rec)
    assert g.bounds == pytest.approx((50, 50, 550, 350), abs=1.5)     # crosses the line, stops at the fill
    assert any("painted (red) line" in n for n in rec["metrics"]["notes"]) and rec["metrics"]["fill_pct_of_box"] > 1
    with pytest.raises(assist.AssistError, match="fill"):
        assist.propose(info, None, (0, 0, 200, 200), seeds=[(20, 20)])
    big_red = canvas(400, 300, SAND)                        # a red ROOF (wide) is real ground, not an annotation
    big_red[:, 100:200, 100:200] = np.array((213, 60, 45), np.uint8)[:, None, None]
    roof = assist.propose(raster.inspect(png(tmp_path / "roof.png", big_red)), None, (50, 50, 250, 250),
                          seeds=[(150, 150)])
    assert _bounds(roof).bounds == pytest.approx((100, 100, 200, 200), abs=1)


def test_a6_a_thin_bund_separates_parcels_and_an_exclude_click_cuts_a_gap(tmp_path):
    rgb = canvas(600, 400, (120, 120, 120))
    rgb[:, 50:350, 100:500] = np.array(FIELD, np.uint8)[:, None, None]
    rgb[:, 50:350, 299:301] = np.array(BUND, np.uint8)[:, None, None]       # 2 px darker bund
    info = raster.inspect(png(tmp_path / "parcels.png", rgb))
    rec = assist.propose(info, None, (60, 30, 560, 370), seeds=[(200, 200)])
    assert _bounds(rec).bounds[2] == pytest.approx(299, abs=1)               # stays in the left parcel
    gap = rgb.copy()
    gap[:, 240:246, 299:301] = np.array(FIELD, np.uint8)[:, None, None]     # a 6 px gap in the bund
    info2 = raster.inspect(png(tmp_path / "gap.png", gap))
    leak = assist.propose(info2, None, (60, 30, 560, 370), seeds=[(200, 200)])
    assert _bounds(leak).bounds[2] == pytest.approx(500, abs=1)              # through the gap
    cut = assist.propose(info2, None, (60, 30, 560, 370), seeds=[(200, 200)], exclude=[(420, 200)])
    assert _bounds(cut).bounds[2] < 305 and cut["metrics"]["neck_cut_px"]
    assert any("narrow connection" in n for n in cut["metrics"]["notes"])


def test_a5_colour_not_brightness_separates_canopy_from_a_grey_shadow(tmp_path):
    rgb = canvas(400, 300, SAND)
    rgb[:, 100:200, 60:160] = np.array((40, 70, 30), np.uint8)[:, None, None]     # canopy
    rgb[:, 100:200, 160:260] = np.array((55, 55, 55), np.uint8)[:, None, None]    # neutral shadow, similar brightness
    info = raster.inspect(png(tmp_path / "tree.png", rgb))
    rec = assist.propose(info, None, (20, 50, 380, 250), seeds=[(100, 150)], params={"tolerance": 15})
    assert _bounds(rec).bounds == pytest.approx((60, 100, 160, 200), abs=1)


def test_a4_speckled_ground_gives_a_clean_outline(tmp_path):
    rgb = canvas(500, 400, (120, 120, 120))
    rgb[:, 50:350, 50:450] = np.array(FIELD, np.uint8)[:, None, None]
    rng = np.random.default_rng(3)
    for _ in range(250):                                     # dark specks of 3 × 3 px all over the field
        y, x = rng.integers(55, 345), rng.integers(55, 445)
        rgb[:, y:y + 3, x:x + 3] = np.array((70, 90, 50), np.uint8)[:, None, None]
    info = raster.inspect(png(tmp_path / "speck.png", rgb))
    rec = assist.propose(info, None, (20, 20, 480, 380), seeds=[(200, 200)])
    m = rec["metrics"]
    assert m["holes"] == 0 and m["vertices"] < 40 and _bounds(rec).bounds == pytest.approx((50, 50, 450, 350), abs=1)


def test_a9_a_small_object_keeps_its_colour_and_a_tiny_region_is_flagged(tmp_path):
    rgb = canvas(400, 400, SAND)
    rgb[:, 200:206, 200:206] = np.array((40, 40, 160), np.uint8)[:, None, None]   # a 6 × 6 px blue post
    info = raster.inspect(png(tmp_path / "post.png", rgb))
    rec = assist.propose(info, None, (0, 0, 400, 400), seeds=[(203, 203)], params={"min_region_px": 4})
    assert _bounds(rec).area == pytest.approx(36, abs=1) and any("tiny" in n for n in rec["metrics"]["notes"])


def test_a8_the_last_patch_is_reused_by_refinements(tmp_path, monkeypatch):
    info = raster.inspect(scene(tmp_path / "s.tif"))
    from survey import pixels
    calls = {"n": 0}
    real = pixels.read_rows_tolerant

    def count(*a, **k):
        calls["n"] += 1
        return real(*a, **k)
    monkeypatch.setattr(pixels, "read_rows_tolerant", count)
    box = (250, 150, 650, 450)
    assist.propose(info, None, box, seeds=[(320, 220)])
    assist.propose(info, None, box, seeds=[(320, 220), (330, 230)], params={"tolerance": 14})
    assist.propose(info, None, box, seeds=[(320, 220)], exclude=[(400, 300)])
    assert calls["n"] == 1                                   # one read for three proposals over the same box


def test_a1_an_unreadable_row_inside_an_object_does_not_split_it(tmp_path):
    rgb = canvas(400, 300, (120, 120, 120))
    rgb[:, 50:250, 100:300] = np.array(FIELD, np.uint8)[:, None, None]
    a = np.full((1, 300, 400), 255, np.uint8)
    from rasterio.transform import from_origin
    p = tmp_path / "striped.tif"
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(p, "w", driver="GTiff", width=400, height=300, count=4, dtype="uint8", crs="EPSG:32643",
                           transform=from_origin(500000, 2700000, 0.05, 0.05), photometric="RGB", alpha="YES",
                           tiled=False, blockysize=1, compress="lzw") as ds:
            ds.write(np.concatenate([rgb, a]))
    SS.corrupt_strip(p, 150)
    info = raster.inspect(p)
    rec = assist.propose(info, None, (60, 20, 340, 280), seeds=[(150, 100)])
    g = _bounds(rec)
    assert g.bounds == pytest.approx((100, 50, 300, 250), abs=1.5) and rec["holes"] == []   # not cut at row 150
    assert any("unreadable row" in n for n in rec["metrics"]["notes"])
