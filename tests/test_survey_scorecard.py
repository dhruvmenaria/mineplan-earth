"""Assist scorecard (survey.scorecard): reference outlines are hand-drawn polygons only; accepted ones are scored, the
others listed as skipped; the overlap and boundary figures are exact on known shapes; a failure counts as IoU 0 with
its reason; metres come from the project's positioning; nothing is added to the features; reports and run history
are written. All images are small synthetic files made here."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import geo, raster, scorecard  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import MAX_SCORECARDS, Project  # noqa: E402

SQUARE = [[300, 200], [500, 200], [500, 400], [300, 400]]
HOLE = [[375, 275], [425, 275], [425, 325], [375, 325]]


@pytest.fixture
def proj(tmp_path):
    info = raster.inspect(SS.scene(tmp_path / "scene.tif"))
    p = Project.create(tmp_path / "scene.mpsurvey", info, geo.from_source(info))
    yield p, info
    p.close()


def _ref(p, coords, holes=None, cat="disturbed / excavated ground", accept=True, name=""):
    uid = p.add_feature("polygon", coords, name=name, category=cat, holes=holes)
    p.set_reference(uid, True)
    if accept:
        p.set_status(uid, "accepted")
    return uid


def test_compare_is_exact_on_known_shapes():
    from shapely.geometry import box
    same = scorecard.compare(box(0, 0, 100, 100), box(0, 0, 100, 100))
    assert same["iou"] == pytest.approx(1) and same["boundary_max_px"] == pytest.approx(0, abs=1e-9)
    moved = scorecard.compare(box(0, 0, 100, 100), box(10, 0, 110, 100))
    assert moved["iou"] == pytest.approx(9000 / 11000) and moved["precision"] == pytest.approx(0.9)
    assert moved["recall"] == pytest.approx(0.9) and moved["boundary_max_px"] == pytest.approx(10)
    assert 0 < moved["boundary_mean_px"] <= 10 and moved["boundary_p95_px"] == pytest.approx(10)


def test_only_hand_drawn_polygons_can_be_references(proj):
    p, info = proj
    line = p.add_feature("line", [[10, 10], [50, 50]])
    with pytest.raises(SurveyError, match="polygon"):
        p.set_reference(line, True)
    made = p.add_feature("polygon", SQUARE, origin="proposal:abc colour-region v2")
    with pytest.raises(SurveyError, match="own output"):
        p.set_reference(made, True)
    hand = _ref(p, SQUARE, [HOLE], accept=False)
    assert [r.uid for r in p.references()] == [hand] and p.is_reference(hand)
    p.set_reference(hand, False)
    assert p.references() == [] and not p.is_reference(hand)
    p.set_reference(hand, True)
    p.delete(hand)                                                   # a deleted reference drops out
    assert p.references() == []


def test_scorecard_scores_counts_fails_and_skips(proj, tmp_path):
    p, info = proj
    exact = _ref(p, SQUARE, [HOLE], name="pit")
    shifted = _ref(p, [[360, 200], [560, 200], [560, 400], [360, 400]], name="off", cat="road / track")
    on_clear = _ref(p, [[505, 210], [555, 210], [555, 390], [505, 390]], name="clear")      # transparent pixels
    draft = _ref(p, SQUARE, accept=False, name="draft")
    before = [f.uid for f in p.features()]
    g = geo.georef(p.positioning)
    steps = []
    run = scorecard.run(info, None, p.references(), g, {"tolerance": 10}, progress=lambda f, t: steps.append(f))
    assert [f.uid for f in p.features()] == before and p.proposals() == []    # nothing added to the project
    rows = {r["uid"]: r for r in run["rows"]}
    assert rows[draft]["status"] == "skipped" and "draft" in rows[draft]["reason"]
    e = rows[exact]
    assert e["status"] == "ok" and e["iou"] > 0.999 and e["boundary_max_px"] < 0.01
    assert Polygon_contains(SQUARE, [HOLE], e["seed"])                # the click is inside the reference
    assert e["m_per_px"] == pytest.approx(0.05, abs=0.002) and e["boundary_p95_m"] < 0.01
    s = rows[shifted]          # Assist finds the true square (with its hole), cut at the box edge x = 310, not the shift
    assert s["status"] == "ok" and s["iou"] == pytest.approx(25500 / 50000, abs=0.005)
    assert s["recall"] == pytest.approx(25500 / 40000, abs=0.005) and s["precision"] == pytest.approx(25500 / 35500, abs=0.005)
    c = rows[on_clear]
    assert c["status"] == "failed" and c["iou"] == 0.0 and c["reason"]
    o = run["summary"]["overall"]
    assert o["n"] == 3 and o["failed"] == 1 and run["summary"]["skipped"] == 1
    assert o["iou_mean"] == pytest.approx((e["iou"] + s["iou"]) / 3, abs=0.001) and o["good_share"] == pytest.approx(1 / 3, abs=0.001)
    assert run["summary"]["road / track"]["n"] == 1 and "boundary_p95_m_median" in o
    assert steps[-1] == 1.0 and "3 reference(s), 1 failed" in scorecard.headline(run)
    jp, cp = scorecard.write_report(run, tmp_path / "reports")
    back = json.loads(jp.read_text(encoding="utf-8"))
    assert back["id"] == run["id"] and back["rows"][1]["outer"]
    assert cp.read_text(encoding="utf-8").splitlines()[0].startswith("name,category,status,iou")
    assert not list((tmp_path / "reports").glob("*.partial"))


def Polygon_contains(outer, holes, pt):
    from shapely.geometry import Point, Polygon
    return Polygon(outer, holes).contains(Point(pt))


def test_unpositioned_image_scores_in_pixels_only(tmp_path):
    img = SS.geotiff(tmp_path / "plain.tif", crs=None, transform=False, alpha=False)
    info = raster.inspect(img)
    p = Project.create(tmp_path / "plain.mpsurvey", info, geo.from_source(info))
    try:
        uid = _ref(p, [[100, 100], [300, 100], [300, 300], [100, 300]])
        run = scorecard.run(info, None, p.references(), None, {"tolerance": 10})
        r = run["rows"][0]
        assert r["uid"] == uid and "m_per_px" not in r and "boundary_p95_m" not in r
        assert "boundary_p95_m_median" not in run["summary"]["overall"]
    finally:
        p.close()


def test_run_history_is_kept_and_bounded(proj):
    p, info = proj
    for i in range(MAX_SCORECARDS + 2):
        p.add_scorecard({"id": f"r{i}", "method": "colour-region v2", "summary": {"overall": {"n": 0}}})
    runs = p.scorecards()
    assert len(runs) == MAX_SCORECARDS and runs[-1]["id"] == f"r{MAX_SCORECARDS + 1}" and runs[0]["id"] == "r2"
