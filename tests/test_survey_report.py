"""Survey summary report (survey.report): exact quantities (holes excluded, geodesic and planar), totals by category,
how each feature was made, the HTML/CSV/JSON/PNG files, pixel units with a warning for an unpositioned image, the
plain-background fallback when the image cannot be read within bounds, and refusal with nothing written when there
is nothing accepted. Synthetic data only."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import geo, raster, report  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402

SQ = [[300, 200], [500, 200], [500, 400], [300, 400]]
HOLE = [[375, 275], [425, 275], [425, 325], [375, 325]]


@pytest.fixture
def proj(tmp_path):
    info = raster.inspect(SS.scene(tmp_path / "s.tif"))
    p = Project.create(tmp_path / "s.mpsurvey", info, geo.from_source(info))
    yield p, info
    p.close()


def _fill(p):
    a = p.add_feature("polygon", SQ, name="Pit A", category="disturbed / excavated ground", holes=[HOLE])
    b = p.add_feature("line", [[10, 10], [610, 10]], name="Haul road", category="road / track")
    c = p.add_feature("point", [[50, 60]], name="Pillar 7")
    d = p.add_feature("polygon", [[600, 500], [700, 500], [700, 560]], name="Imp", category="road / track",
                      origin="import:lease.kmz 0123456789ab")
    e = p.add_feature("polygon", [[50, 450], [150, 450], [150, 550]], name="Asst", category="vegetation",
                      origin="proposal:abc grabcut v1")
    for u in (a, b, c, d, e):
        p.set_status(u, "accepted")
    p.add_feature("point", [[70, 60]], name="draft")
    r = p.add_feature("point", [[80, 60]], name="rej")
    p.set_status(r, "rejected")
    return a, b, c, d, e


def test_quantities_are_exact_and_say_how_each_feature_was_made(proj):
    p, info = proj
    a, b, c, d, e = _fill(p)
    q = report.quantities(p, geo.georef(p.positioning))
    rows = {r["uid"]: r for r in q["features"]}
    assert rows[a]["planar_area_m2"] == pytest.approx((200 * 200 - 50 * 50) * 0.05 ** 2)       # hole excluded
    assert rows[a]["area_m2"] == pytest.approx(rows[a]["planar_area_m2"], rel=2e-3)          # geodesic ≈ grid
    assert rows[a]["perimeter_m"] == pytest.approx(800 * 0.05, rel=2e-3) and rows[a]["holes"] == 1
    assert rows[b]["planar_length_m"] == pytest.approx(600 * 0.05) and "area_m2" not in rows[b]
    assert "area_m2" not in rows[c] and "lat" in rows[c]
    assert rows[a]["made_by"] == "drawn by the reviewer" and rows[d]["made_by"] == "imported from lease.kmz, reviewed"
    assert rows[e]["made_by"] == "Assist (grabcut v1), reviewed"
    cat = q["categories"]["road / track"]
    assert cat["features"] == 2 and cat["lines"] == 1 and cat["polygons"] == 1
    assert cat["planar_area_m2"] == pytest.approx(100 * 60 / 2 * 0.0025)
    assert q["overall"]["features"] == 5 and q["counts"] == {"draft": 1, "accepted": 5, "rejected": 1}


def test_files_are_written_and_complete(proj, tmp_path):
    p, info = proj
    _fill(p)
    res = report.build(p, info, None, geo.georef(p.positioning), tmp_path / "rep")
    for k in ("html", "csv", "json", "png"):
        assert Path(res[k]).is_file()
    assert not list((tmp_path / "rep").glob("*.partial"))
    html_text = Path(res["html"]).read_text(encoding="utf-8")
    assert "data:image/png;base64," in html_text and "disturbed / excavated ground" in html_text
    assert "NOT POSITIONED" not in html_text and "1 draft, 1 rejected" in html_text and "not legal or lease" in html_text
    csv_text = Path(res["csv"]).read_text(encoding="utf-8")
    assert csv_text.startswith("﻿name,kind,category,made_by,reviewed,area_m2,area_ha") and csv_text.count("\n") == 6
    rec = json.loads(Path(res["json"]).read_text(encoding="utf-8"))
    assert rec["positioning"]["crs"].startswith("EPSG:32643") and len(rec["features"]) == 5
    from PIL import Image
    im = Image.open(res["png"])
    assert max(im.size) <= report.MAP_MAX_SIDE and res["map_note"].startswith("Image:")


def test_unpositioned_image_reports_pixels_and_says_so(tmp_path):
    img = SS.jpeg(tmp_path / "plain.jpg", width=900, height=600)
    info = raster.inspect(img)
    p = Project.create(tmp_path / "plain.mpsurvey", info, geo.from_source(info))
    try:
        u = p.add_feature("polygon", [[100, 100], [300, 100], [300, 200], [100, 200]], name="Box")
        p.set_status(u, "accepted")
        res = report.build(p, info, None, None, tmp_path / "rep")
        rec = json.loads(Path(res["json"]).read_text(encoding="utf-8"))
        assert rec["units"] == "image pixels" and rec["features"][0]["area_px"] == pytest.approx(20000)
        assert "NOT POSITIONED" in Path(res["html"]).read_text(encoding="utf-8")
        assert "area_px" in Path(res["csv"]).read_text(encoding="utf-8").splitlines()[0]
    finally:
        p.close()


def test_without_a_bounded_read_the_map_has_a_plain_background(proj, tmp_path, monkeypatch):
    p, info = proj
    _fill(p)
    from survey import assist

    def refuse(*a, **k):
        raise assist.AssistError("This box is too large to read without display overviews.")
    monkeypatch.setattr(assist, "read_patch", refuse)
    res = report.build(p, info, None, geo.georef(p.positioning), tmp_path / "rep")
    assert res["map_note"].startswith("Image not shown (This box is too large")
    assert "Image not shown" in Path(res["html"]).read_text(encoding="utf-8")


def test_nothing_accepted_is_refused_and_writes_nothing(proj, tmp_path):
    p, info = proj
    p.add_feature("point", [[5, 5]])
    with pytest.raises(SurveyError, match="No accepted"):
        report.build(p, info, None, geo.georef(p.positioning), tmp_path / "rep")
    assert not (tmp_path / "rep").exists()
