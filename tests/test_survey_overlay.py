"""Overlay layers (survey.overlay): KML/KMZ (nested folders, MultiGeometry, holes, unsupported elements counted), DXF
(with .prj or a stated CRS; the app's own DXF with holes and categories), GeoPackage; the app's own exports land back
on the same pixels; coverage against the image; placement follows a change of positioning; import as draft
features (clipped, outside counted, origin recorded, category rules, usable as a scorecard reference); limits and
refusals. Synthetic data only."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import geo, overlay, raster  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402


def kml_text(placemarks):
    return ('<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2" '
            'xmlns:gx="http://www.google.com/kml/ext/2.2"><Document><name>d</name>' + placemarks + "</Document></kml>")


def ll(g, x, y):
    lon, lat = g.pixel_to_lonlat(x, y)
    return f"{lon!r},{lat!r},0"


@pytest.fixture
def site(tmp_path):
    img = SS.geotiff(tmp_path / "site.tif", width=1000, height=700)
    info = raster.inspect(img)
    p = Project.create(tmp_path / "site.mpsurvey", info, geo.from_source(info))
    yield p, info, geo.georef(p.positioning), tmp_path
    p.close()


def _demo_kml(g, path):
    ring = lambda pts: " ".join(ll(g, x, y) for x, y in pts)
    body = (
        "<Folder><name>Lease</name><Folder><name>Pillars</name>"
        f"<Placemark><name>P1</name><Point><coordinates>{ll(g, 100, 100)}</coordinates></Point></Placemark></Folder>"
        "<Placemark><name>Boundary</name><description><![CDATA[<b>lease</b> line<br/>two]]></description>"
        f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{ring([(200, 200), (600, 200), (600, 500), (200, 500), (200, 200)])}"
        f"</coordinates></LinearRing></outerBoundaryIs><innerBoundaryIs><LinearRing><coordinates>"
        f"{ring([(300, 300), (400, 300), (400, 400), (300, 400), (300, 300)])}</coordinates></LinearRing></innerBoundaryIs>"
        "</Polygon></Placemark></Folder>"
        "<Placemark><name>Roads</name><MultiGeometry>"
        f"<LineString><coordinates>{ring([(10, 10), (300, 50)])}</coordinates></LineString>"
        f"<LineString><coordinates>{ring([(900, 600), (1200, 650)])}</coordinates></LineString>"     # crosses the edge
        "</MultiGeometry></Placemark>"
        f"<Placemark><name>Far</name><Point><coordinates>{ll(g, 5000, 5000)}</coordinates></Point></Placemark>"
        "<Placemark><name>T</name><gx:Track><when>2020</when></gx:Track></Placemark>"
        "<NetworkLink><name>n</name></NetworkLink>")
    path.write_text(kml_text(body), encoding="utf-8")
    return path


def test_kml_and_kmz_are_read_with_folders_parts_holes_and_counts(site):
    p, info, g, tmp = site
    k = _demo_kml(g, tmp / "demo.kml")
    feats, rep = overlay.read_kml(k)
    assert [f["kind"] for f in feats] == ["point", "polygon", "line", "line", "point"]
    assert feats[0]["layer"] == "Lease / Pillars" and feats[1]["layer"] == "Lease" and len(feats[1]["holes"]) == 1
    assert feats[1]["description"] == "lease line\ntwo" and feats[2]["name"] == feats[3]["name"] == "Roads"
    assert rep["not read"] == {"Track": 1, "NetworkLink": 1}
    z = tmp / "demo.kmz"
    with zipfile.ZipFile(z, "w") as zz:
        zz.writestr("files/icon.png", b"\x89PNG")
        zz.writestr("doc.kml", k.read_text(encoding="utf-8"))
    rec = overlay.read_file(z)
    assert rec["format"] == "KMZ" and rec["crs_label"].startswith("EPSG:4326") and rec["report"]["features"] == 5
    assert rec["report"]["kinds"] == {"point": 2, "line": 2, "polygon": 1} and len(rec["sha256"]) == 64
    placed = overlay.place(rec, g)
    assert placed[0][1][0] == pytest.approx([100, 100], abs=1e-6)            # lands on the pixel it came from
    assert overlay.coverage(rec, g, info.width, info.height) == {"inside": 3, "partly": 1, "outside": 1}


def test_the_apps_own_exports_land_back_on_the_same_pixels(site):
    from survey.export import export_gpkg, export_kml
    from survey.export_dxf import export_dxf
    p, info, g, tmp = site
    pit = p.add_feature("polygon", [[100, 100], [400, 120], [380, 420], [90, 400]], name="Pit",
                        category="disturbed / excavated ground", holes=[[[200, 200], [300, 200], [300, 300], [200, 300]]])
    road = p.add_feature("line", [[10, 10], [500, 600]], name="Road", category="road / track")
    for u in (pit, road):
        p.set_status(u, "accepted")
    out = tmp / "exp"
    paths = [export_kml(p, out / "a", kmz=True)["path"], export_dxf(p, out / "b")["path"], export_gpkg(p, out / "c")["path"]]
    for path in paths:
        rec = overlay.read_file(path)
        got = {f["name"]: (f, c, h) for f, c, h in overlay.place(rec, g)}
        assert set(got) == {"Pit", "Road"}, path
        f, c, h = got["Pit"]
        assert f["kind"] == "polygon" and len(h) == 1, path
        tol = 0.01 if path.endswith(".kmz") else 1e-6                      # KML keeps 9 decimals of a degree
        want = p.feature(pit).coords
        cc = c[:-1] if c[0] == c[-1] else c
        assert sorted(map(tuple, [[round(v, 2) for v in q] for q in cc])) == \
            sorted(map(tuple, [[round(v, 2) for v in q] for q in want])), path
        assert all(abs(a - b) <= tol for q, r in zip(sorted(cc), sorted(want)) for a, b in zip(q, r)), path
        if path.endswith((".dxf", ".gpkg")):
            assert f["category"] == "disturbed / excavated ground", path


def test_a_dxf_needs_a_crs(site):
    import ezdxf
    p, info, g, tmp = site
    doc = ezdxf.new("R2010")
    X0, Y0 = g.pixel_to_crs(100, 100)
    X1, Y1 = g.pixel_to_crs(500, 300)
    doc.modelspace().add_lwpolyline([(X0, Y0), (X1, Y0), (X1, Y1), (X0, Y1)], close=True, dxfattribs={"layer": "PIT"})
    doc.modelspace().add_line((X0, Y0), (X1, Y1), dxfattribs={"layer": "HAUL"})
    doc.modelspace().add_circle((X0, Y0), 3)
    d = tmp / "plain.dxf"
    doc.saveas(d)
    with pytest.raises(SurveyError, match="coordinate system"):
        overlay.read_file(d)
    rec = overlay.read_file(d, "EPSG:32643")
    assert rec["report"]["crs stated by the user"] == "EPSG:32643" and rec["report"]["not read"] == {"CIRCLE": 1}
    assert {f["layer"] for f in rec["features"]} == {"PIT", "HAUL"}
    c = overlay.place(rec, g)[0][1]
    assert c[0] == pytest.approx([100, 100], abs=1e-6) and c[2] == pytest.approx([500, 300], abs=1e-6)
    from pyproj import CRS
    d.with_suffix(".prj").write_text(CRS.from_epsg(32643).to_wkt("WKT1_ESRI"), encoding="ascii")
    assert overlay.read_file(d)["report"]["crs from"] == "plain.prj"


def test_session_overlays_follow_the_positioning_and_import_as_drafts(tmp_path):
    from survey.session import SurveySession
    from survey import gcp
    img = SS.jpeg(tmp_path / "plain.jpg", width=1000, height=700)
    ss = SurveySession()
    ss.open_image(img, tmp_path / "pp" / "plain.mpsurvey")
    try:
        k = tmp_path / "demo.kml"
        with pytest.raises(SurveyError, match="position"):
            ss.add_overlay(k)
        t = (0.05, 0.0, 500000.0, 0.0, -0.05, 2700000.0)
        pts = [gcp.ControlPoint(x, y, t[0] * x + t[2], t[4] * y + t[5]) for x, y in ((0, 0), (1000, 0), (1000, 700))]
        ss.save_gcps(pts, "EPSG:32643", "similarity")
        ss.apply_gcps()
        _demo_kml(ss.georef(), k)
        light, cov = ss.add_overlay(k)
        assert cov == {"inside": 3, "partly": 1, "outside": 1} and "features" not in light
        with pytest.raises(SurveyError, match="already"):
            ss.add_overlay(k)
        L, = ss.placed_overlays()
        assert L["items"][0][1][0] == pytest.approx([100, 100], abs=1e-6)
        shifted = [gcp.ControlPoint(p.x, p.y, p.X + 5.0, p.Y) for p in pts]        # positioning moved 5 m east
        ss.save_gcps(shifted, "EPSG:32643", "similarity")
        ss.apply_gcps()
        L, = ss.placed_overlays()
        assert L["items"][0][1][0] == pytest.approx([0, 100], abs=1e-6)          # the overlay moves 100 px west
        ss.save_gcps(pts, "EPSG:32643", "similarity")
        ss.apply_gcps()
        oid = light["id"]
        res = ss.import_overlay(oid)
        assert res == {"imported": 4, "clipped": 1, "outside": 1, "invalid": 0}
        feats = ss.project.features()
        assert all(f.status == "draft" and f.origin.startswith("import:demo.kml ") for f in feats)
        poly = next(f for f in feats if f.kind == "polygon")
        assert len(poly.holes) == 1 and "layer Lease" in poly.note and "lease line" in poly.note
        cut = [f for f in feats if f.kind == "line" and max(x for x, _ in f.coords) == pytest.approx(1000)]
        assert len(cut) == 1                                                       # clipped at the image edge
        ss.project.set_status(poly.uid, "accepted")
        ss.project.set_reference(poly.uid, True)                                   # an imported outline can be a reference
        res2 = ss.import_overlay(oid, category="road / track")
        assert res2["imported"] == 4 and {f.category for f in ss.project.features()[4:]} == {"road / track"}
        ss.set_overlay_shown(oid, False)
        assert ss.placed_overlays() == []
        ss.close()
        ss.open_image(img, tmp_path / "pp" / "plain.mpsurvey")                    # kept in the project
        assert len(ss.overlays()) == 1 and ss.overlays()[0]["shown"] is False
        ss.remove_overlay(oid)
        assert ss.overlays() == [] and ss.project.get(f"overlay:{oid}") is None and len(ss.project.features()) == 8
    finally:
        ss.close()


def test_limits_and_refusals(site, monkeypatch):
    p, info, g, tmp = site
    k = _demo_kml(g, tmp / "demo.kml")
    monkeypatch.setattr(overlay, "MAX_VERTICES", 5)
    with pytest.raises(SurveyError, match="vertices"):
        overlay.read_file(k)
    monkeypatch.setattr(overlay, "MAX_FILE_MB", 0)
    with pytest.raises(SurveyError, match="limited"):
        overlay.read_file(k)
    bad = tmp / "bad.kml"
    bad.write_text("<kml><Document><Placemark>", encoding="utf-8")
    monkeypatch.setattr(overlay, "MAX_FILE_MB", 300)
    with pytest.raises(SurveyError, match="not readable KML"):
        overlay.read_file(bad)
    empty = tmp / "empty.kml"
    empty.write_text(kml_text("<Placemark><name>x</name></Placemark>"), encoding="utf-8")
    with pytest.raises(SurveyError, match="no points"):
        overlay.read_file(empty)
    with pytest.raises(SurveyError, match="No file"):
        overlay.read_file(tmp / "missing.kml")
