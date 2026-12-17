"""Google Earth image KMZ (survey.ge_kmz): level plan and detail budgets, refusal when a level would need the whole
original decoded (allowed once display overviews exist), a flat archive whose links all resolve, tile corners equal
to the positioning, native tiles with the original's pixels, transparent tiles left out, features included, and no
file left by a failed check, a cancel or an unpositioned image. Synthetic data only."""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import ge_kmz, geo, pyramid, raster  # noqa: E402
from survey.geo import PositioningRequired  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402


@pytest.fixture
def proj(tmp_path):
    img = SS.geotiff(tmp_path / "s.tif", width=3000, height=2000, striped=False, overviews=[2, 4, 8],
                     transparent_cols=600)
    info = raster.inspect(img)
    p = Project.create(tmp_path / "s.mpsurvey", info, geo.from_source(info))
    yield p, info
    p.close()


def test_levels_and_detail_budgets():
    assert ge_kmz.levels(3000, 2000, "full") == [8, 4, 2, 1]
    assert ge_kmz.levels(500, 400, "full") == [1]
    big = ge_kmz.levels(86_316, 76_377, "overview")                # a 6.6 Gpx orthomosaic
    assert big[-1] == 32 and (86_316 / 32) * (76_377 / 32) <= 16e6 and big[0] == 256
    assert ge_kmz.levels(86_316, 76_377, "standard")[-1] == 16 and ge_kmz.levels(86_316, 76_377, "full")[-1] == 1


def test_a_level_that_needs_the_whole_original_is_refused_until_overviews_exist(tmp_path):
    img = SS.geotiff(tmp_path / "st.tif", width=3000, height=2000)          # striped, no overviews
    info = raster.inspect(img)
    p = Project.create(tmp_path / "st.mpsurvey", info, geo.from_source(info))
    try:
        assert ge_kmz.plan(info, None, "full")["refused"] == [8, 4]
        with pytest.raises(SurveyError, match="display overviews"):
            ge_kmz.build(p, info, None, geo.georef(p.positioning), tmp_path / "o" / "x")
        assert not (tmp_path / "o").exists() or list((tmp_path / "o").iterdir()) == []
        pyr = pyramid.build(info, tmp_path / "cache", gdal_cache_mb=64, threads="1")
        pl = ge_kmz.plan(info, pyr, "full")
        assert pl["refused"] == [] and pl["sources"][8] == "display overview ×8"
        res = ge_kmz.build(p, info, pyr, geo.georef(p.positioning), tmp_path / "o" / "x", detail="full", features=False)
        assert res["readback"]["ok"] and res["tiles"] == 33
    finally:
        p.close()


def test_archive_links_corners_pixels_and_features(proj, tmp_path):
    p, info = proj
    u = p.add_feature("polygon", [[700, 200], [900, 200], [900, 400]], name="Pit")
    p.set_status(u, "accepted")
    g = geo.georef(p.positioning)
    steps = []
    res = ge_kmz.build(p, info, None, g, tmp_path / "out" / "img", detail="full",
                       progress=lambda f, t: steps.append(f))
    assert res["readback"]["ok"] and res["readback"]["max_corner_error_deg"] == 0.0 and res["features"] == 1
    assert res["levels"] == [8, 4, 2, 1] and res["finest_pixel_m"] == pytest.approx(0.05)
    # native level: 6 × 4 tiles, the first column (0–511 px) is wholly transparent and left out
    assert res["skipped_transparent"] == 4 and res["tiles"] == 33 - 4
    with zipfile.ZipFile(res["path"]) as z:
        names = set(z.namelist())
        assert not any("/" in n for n in names) and "features.kml" in names
        doc = z.read("doc.kml").decode("utf-8")
        assert "<href>t0_0_0.kml</href>" in doc and "<href>features.kml</href>" in doc
        assert "t3_0_0.png" not in names and "t3_1_0.png" in names           # transparent left / partly transparent
        from PIL import Image
        im = np.array(Image.open(io.BytesIO(z.read("t3_1_0.png"))))
        exp = SS.pattern(512, 512, 512, 0)
        a = im[..., 3] == 255
        assert a[:, 88:].all() and not a[:, :88].any()                        # cols 512–599 transparent
        assert (np.moveaxis(im[..., :3], -1, 0)[:, a] == exp[:, a]).all()     # PNG tiles are the original's pixels
        assert Image.open(io.BytesIO(z.read("t3_2_0.jpg"))).size == (512, 512)
        edge = Image.open(io.BytesIO(z.read("t3_5_3.jpg")))
        assert edge.size == (3000 - 5 * 512, 2000 - 3 * 512)                 # the last tiles are cut at the image edge
        kml = z.read("t0_0_0.kml").decode("utf-8")
        assert kml.count("<NetworkLink>") == 2 and "<minLodPixels>0</minLodPixels>" in kml   # level 1 is 2 × 1 tiles
    rep = json.loads(Path(res["report"]).read_text(encoding="utf-8"))
    assert rep["sources"]["1"] == "native" and rep["sources"]["8"] == "stored" and "not survey data" in rep["note"]
    assert steps and steps[-1] == pytest.approx(0.95)


def test_failures_leave_no_file(proj, tmp_path, monkeypatch):
    p, info = proj
    g = geo.georef(p.positioning)
    out = tmp_path / "out"

    class Stop(Exception):
        pass
    n = {"k": 0}

    def cancel():
        n["k"] += 1
        if n["k"] > 5:
            raise Stop()
    with pytest.raises(Stop):
        ge_kmz.build(p, info, None, g, out / "a", detail="full", cancel=cancel)
    assert list(out.iterdir()) == []
    monkeypatch.setattr(ge_kmz, "_readback", lambda *a: {"ok": False, "problems": ["simulated"]})
    with pytest.raises(SurveyError, match="Read-back"):
        ge_kmz.build(p, info, None, g, out / "b", detail="full")
    assert list(out.iterdir()) == []
    with pytest.raises(PositioningRequired):
        ge_kmz.build(p, info, None, None, out / "c")
    assert list(out.iterdir()) == []
