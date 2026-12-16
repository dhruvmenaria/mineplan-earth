"""DXF export of accepted survey features (survey.export_dxf): only accepted features, one layer per category (+
labels), polygons with their holes as closed rings, the review record in XDATA (long notes intact), planar
coordinates equal to the positioning's (or the UTM zone's for a degree-positioned image), metres in the header, a .prj
and a report, read back before the rename; refusals leave nothing. Synthetic data only."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
ezdxf = pytest.importorskip("ezdxf")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import export_dxf as X  # noqa: E402
from survey import geo, raster  # noqa: E402
from survey.geo import PositioningRequired  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402


@pytest.fixture
def proj(tmp_path):
    info = raster.inspect(SS.geotiff(tmp_path / "s.tif"))
    p = Project.create(tmp_path / "s.mpsurvey", info, geo.from_source(info))
    yield p
    p.close()


def _fill(p):
    pit = p.add_feature("polygon", [[100, 100], [400, 100], [400, 400], [100, 400]], name="Pit A",
                        category="disturbed / excavated ground", note="long note " * 60,
                        holes=[[[200, 200], [300, 200], [300, 300], [200, 300]]])
    road = p.add_feature("line", [[10, 10], [500, 600], [900, 650]], name="Haul road", category="road / track")
    pil = p.add_feature("point", [[50, 60]], name="Pillar 7")
    p.add_feature("point", [[70, 60]], name="a draft")
    rej = p.add_feature("point", [[80, 60]], name="rejected")
    for u in (pit, road, pil):
        p.set_status(u, "accepted")
    p.set_status(rej, "rejected")
    return pit, road, pil


def _by_uid(path):
    doc = ezdxf.readfile(str(path))
    out = {}
    for e in doc.modelspace():
        d = X._parse_xdata(e)
        if d:
            out.setdefault(d["uid"], []).append((e, d))
    return doc, out


def test_accepted_features_layers_rings_xdata_and_coordinates(proj, tmp_path):
    pit, road, pil = _fill(proj)
    res = X.export_dxf(proj, tmp_path / "out" / "site")
    assert res["format"] == "dxf" and res["exported"] == 3 and res["skipped"] == {"draft": 1, "rejected": 1}
    assert res["readback"]["ok"] and res["readback"]["max_error_crs_units"] == 0.0 and res["readback"]["entities"] == 4
    assert res["crs"].startswith("EPSG:32643") and res["crs_note"] == ""
    assert res["layers"] == ["MP_DISTURBED_EXCAVATED_GROUND", "MP_ROAD_TRACK", "MP_UNCATEGORISED"]
    out = Path(res["path"])
    assert out.name == "site.dxf" and Path(res["prj"]).is_file() and Path(res["report"]).is_file()
    assert sorted(q.name for q in out.parent.iterdir()) == ["site.dxf", "site.dxf.report.json", "site.prj"]
    doc, got = _by_uid(out)
    assert doc.header["$INSUNITS"] == 6 and doc.header.custom_vars.get("MINEPLAN_CRS").startswith("EPSG:32643")
    assert not doc.audit().has_errors
    g = geo.georef(proj.positioning)
    rings = {d["ring"]: e for e, d in got[pit]}
    assert set(rings) == {"outer", "hole 1"} and all(e.closed for e in rings.values())
    want = list(g.to_crs(proj.feature(pit).geometry()).exterior.coords)[:-1]
    assert [tuple(p) for p in rings["outer"].get_points("xy")] == [tuple(p) for p in want]
    d = got[pit][0][1]
    assert d["name"] == "Pit A" and d["note"] == ("long note " * 60).strip() and d["status"] == "accepted"
    assert d["category"] == "disturbed / excavated ground" and d["origin"] == "drawn by the reviewer"
    (line, ld), = got[road]
    assert line.dxftype() == "LWPOLYLINE" and not line.closed and ld["ring"] == "line"
    (pt, _), = got[pil]
    assert pt.dxftype() == "POINT" and pt.dxf.layer == "MP_UNCATEGORISED"
    assert (pt.dxf.location.x, pt.dxf.location.y) == pytest.approx(g.pixel_to_crs(50, 60), abs=1e-9)
    assert pt.dxf.location.z == 0.0
    labels = [e.dxf.text for e in doc.modelspace() if e.dxftype() == "TEXT"]
    assert sorted(labels) == ["Haul road", "Pillar 7", "Pit A"]
    assert all(e.dxf.layer.endswith("_LABEL") for e in doc.modelspace() if e.dxftype() == "TEXT")


def test_a_degree_positioned_image_is_written_in_its_utm_zone(tmp_path):
    from rasterio.transform import from_origin
    img = SS.geotiff(tmp_path / "ll.tif", crs="EPSG:4326", transform=from_origin(74.5, 26.9, 1e-6, 1e-6))
    info = raster.inspect(img)
    p = Project.create(tmp_path / "ll.mpsurvey", info, geo.from_source(info))
    try:
        uid = p.add_feature("polygon", [[100, 100], [400, 100], [400, 400]], name="t", category="other")
        p.set_status(uid, "accepted")
        res = X.export_dxf(p, tmp_path / "o" / "ll")
        assert res["crs"].startswith("EPSG:32643") and "degrees" in res["crs_note"]
        from pyproj import Transformer
        tr = Transformer.from_crs("EPSG:4326", "EPSG:32643", always_xy=True)
        lon, lat = geo.georef(p.positioning).pixel_to_lonlat(100, 100)
        _doc, got = _by_uid(res["path"])
        (e, _d), = got[uid]
        assert tuple(e.get_points("xy")[0]) == pytest.approx(tr.transform(lon, lat), abs=1e-6)
    finally:
        p.close()


def test_refusals_leave_nothing(proj, tmp_path, monkeypatch):
    out = tmp_path / "out"
    with pytest.raises(SurveyError, match="No accepted"):
        X.export_dxf(proj, out / "a")
    _fill(proj)
    monkeypatch.setattr(X, "_readback", lambda *a: {"ok": False, "problems": ["simulated"]})
    with pytest.raises(SurveyError, match="Read-back"):
        X.export_dxf(proj, out / "b")
    assert list(out.iterdir()) == []
    img = SS.jpeg(tmp_path / "plain.jpg")
    info = raster.inspect(img)
    q = Project.create(tmp_path / "plain.mpsurvey", info, geo.from_source(info))
    try:
        u = q.add_feature("point", [[5, 5]])
        q.set_status(u, "accepted")
        with pytest.raises(PositioningRequired):
            X.export_dxf(q, out / "c")
        assert list(out.iterdir()) == []
    finally:
        q.close()


def test_layer_names_are_valid_for_any_category(tmp_path):
    for cat, want in (("", "MP_UNCATEGORISED"), ("Pit / dump: N*?", "MP_PIT_DUMP_N"), ("  ", "MP_UNCATEGORISED"),
                      ("stockpile (candidate)", "MP_STOCKPILE_(CANDIDATE)")):
        assert X.layer_name(cat) == want
    doc = ezdxf.new("R2010")
    for cat in ("a<b>c", 'x"y|z', "tab\there", "x" * 400):
        name = X.layer_name(cat)
        doc.layers.add(name)                                    # ezdxf refuses invalid layer names
        assert len(name) <= 200
