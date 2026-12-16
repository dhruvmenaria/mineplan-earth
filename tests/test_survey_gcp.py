"""Georeferencing from control points (survey.gcp): exact recovery of known transforms (similarity, affine, rotated,
longitude/latitude input fitted in UTM), residuals and leave-one-out distances, the warnings that catch typical
mistakes (a wrong point, swapped axes, no redundancy, clustered points, stretch/shear), refusals (too few, duplicate,
collinear), coordinate typing (decimal, DMS, thousands commas), the user-supplied positioning it produces, its use for
export and measurement, world files, and the file's own GCPs. Synthetic data only."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import gcp, geo, raster  # noqa: E402
from survey.raster import SurveyError  # noqa: E402

UTM = "EPSG:32643"
T = (0.05, 0.0, 500000.0, 0.0, -0.05, 2700000.0)
CORNERS = [(100, 100), (9000, 200), (8800, 7000), (300, 6800), (4500, 3500)]


def mk(x, y, t=T, err=(0.0, 0.0), label=""):
    a, b, c, d, e, f = t
    return gcp.ControlPoint(x, y, a * x + b * y + c + err[0], d * x + e * y + f + err[1], label=label)


def pts(t=T, where=CORNERS):
    return [mk(x, y, t, label=f"P{i + 1}") for i, (x, y) in enumerate(where)]


@pytest.mark.parametrize("model", ["similarity", "affine"])
def test_a_known_transform_is_recovered_exactly(model):
    th = math.radians(12)
    rot = (0.05 * math.cos(th), 0.05 * math.sin(th), 500000.0, 0.05 * math.sin(th), -0.05 * math.cos(th), 2700000.0)
    for t in (T, rot):
        f = gcp.fit(pts(t), UTM, model, 10000, 8000)
        assert np.allclose(f.affine, t, rtol=0, atol=1e-6) and f.rmse < 1e-6 and f.warnings == []
        assert f.units == "m" and f.fit_crs_label.startswith("EPSG:32643") and len(f.loo) == 5
        assert f.pixel_size == pytest.approx((0.05, 0.05))


def test_longitude_latitude_points_are_fitted_in_their_utm_zone():
    from pyproj import Transformer
    tr = Transformer.from_crs(UTM, "EPSG:4326", always_xy=True)
    ll = [gcp.ControlPoint(p.x, p.y, *tr.transform(p.X, p.Y), label=p.label) for p in pts()]
    f = gcp.fit(ll, "EPSG:4326", "similarity", 10000, 8000)
    assert f.fit_crs_label.startswith("EPSG:32643") and f.input_crs_label.startswith("EPSG:4326")
    assert np.allclose(f.affine, T, atol=1e-4) and f.rmse < 1e-3
    pos = gcp.positioning(f, ll, "EPSG:4326")
    assert "from EPSG:4326" in pos.origin and "UTM zone 43N" in pos.origin
    a, b, c, d, e, f0 = T
    want = tr.transform(a * 4500 + b * 3500 + c, d * 4500 + e * 3500 + f0)
    assert geo.georef(pos).pixel_to_lonlat(4500, 3500) == pytest.approx(want, abs=1e-8)


def test_a_wrong_point_is_named_and_noise_is_not():
    bad = pts()[:4] + [mk(4500, 3500, err=(3.0, -2.0), label="E")]
    for model in ("similarity", "affine"):
        f = gcp.fit(bad, UTM, model, 10000, 8000)
        assert any(w.startswith("Point E disagrees") for w in f.warnings)
        e = bad[-1].id
        assert f.residuals[e][2] > 2 and f.loo[e] > f.residuals[e][2]          # leave-one-out shows it more clearly
    rng = np.random.default_rng(2)
    noisy = [mk(x, y, err=tuple(rng.normal(0, 0.05, 2)), label=str(i)) for i, (x, y) in
             enumerate(CORNERS + [(2000, 5000), (7000, 3000)])]
    f = gcp.fit(noisy, UTM, "affine", 10000, 8000)
    assert f.warnings == [] and 0.01 < f.rmse < 0.1
    off = pts()[:4] + [mk(4500, 3500, err=(3.0, -2.0), label="E")]
    off[-1].enabled = False                                                     # switched off: a check point
    f = gcp.fit(off, UTM, "affine", 10000, 8000)
    assert off[-1].id not in f.used and f.residuals[off[-1].id][2] == pytest.approx(math.hypot(3, 2), abs=1e-6)


def test_warnings_for_typical_mistakes():
    f = gcp.fit(pts()[:3], UTM, "affine", 10000, 8000)
    assert any("no redundancy" in w for w in f.warnings) and f.redundancy == 0 and "no residuals" in f.summary()
    swapped = [gcp.ControlPoint(p.x, p.y, p.Y, p.X, p.label) for p in pts()]
    assert any("mirrors the image" in w for w in gcp.fit(swapped, UTM, "affine", 10000, 8000).warnings)
    small = pts(where=[(100, 100), (600, 120), (580, 500), (120, 480), (300, 300)])
    assert any("cover only" in w for w in gcp.fit(small, UTM, "affine", 10000, 8000).warnings)
    sheared = (0.05, 0.01, 500000.0, 0.0, -0.05, 2700000.0)
    ws = gcp.fit(pts(sheared), UTM, "affine", 10000, 8000).warnings
    assert any("shears" in w for w in ws)
    stretched = (0.05, 0.0, 500000.0, 0.0, -0.06, 2700000.0)
    assert any("stretches" in w for w in gcp.fit(pts(stretched), UTM, "affine", 10000, 8000).warnings)
    assert any("Two points" in w for w in gcp.fit(pts()[:2], UTM, "similarity", 10000, 8000).warnings)


def test_impossible_fits_are_refused():
    with pytest.raises(SurveyError, match="at least 3"):
        gcp.fit(pts()[:2], UTM, "affine")
    with pytest.raises(SurveyError, match="one line"):
        gcp.fit(pts(where=[(0, 0), (100, 100), (200, 200.5), (300, 300)]), UTM, "affine")
    with pytest.raises(SurveyError, match="same image spot"):
        gcp.fit(pts(where=[(10, 10), (10.5, 10), (500, 900)]), UTM, "affine")
    with pytest.raises(SurveyError, match="CRS|coordinate reference"):
        gcp.fit(pts(), "", "affine")
    with pytest.raises(SurveyError, match="not longitude/latitude"):
        gcp.fit(pts(), "EPSG:4326", "affine")                                  # metres typed as degrees


def test_coordinates_typed_by_hand():
    p = gcp.parse_coordinate
    assert p("2,700,000.5", False, "y") == 2700000.5 and p(" 512 345.2 ", False, "x") == 512345.2
    assert p("26°55'30.5\"N", True, "y") == pytest.approx(26 + 55 / 60 + 30.5 / 3600)
    assert p("74 0 21 W", True, "x") == pytest.approx(-(74 + 21 / 3600)) and p("-74d0m21s", True, "x") < 0
    for bad, geog, axis, why in (("512345,25", False, "x", "dot for decimals"), ("26 30 N", True, "x", "latitude"),
                                 ("95", True, "y", "out of range"), ("26 61 0 N", True, "y", "under 60"),
                                 ("abc", False, "x", "not a number"), ("", False, "x", "both")):
        with pytest.raises(SurveyError, match=why):
            p(bad, geog, axis)


def test_positioning_store_session_export_and_world_file(tmp_path):
    from survey.session import SurveySession
    img = SS.jpeg(tmp_path / "plain.jpg", width=900, height=600)
    ss = SurveySession()
    ss.open_image(img, tmp_path / "p" / "plain.mpsurvey")
    try:
        assert ss.georef() is None
        t = (0.5, 0.0, 600000.0, 0.0, -0.5, 2800000.0)
        cps = pts(t, [(50, 50), (850, 60), (840, 560), (60, 550), (450, 300)])
        ss.save_gcps(cps, UTM, "similarity")
        back, crs, model = ss.gcp_state()
        assert [p.to_dict() for p in back] == [p.to_dict() for p in cps] and crs == UTM and model == "similarity"
        pos, f = ss.apply_gcps()
        assert pos.kind == "user-gcps" and pos.usable and pos.user_supplied and "not verified" in pos.origin
        assert len(pos.supplied["points"]) == 5 and pos.supplied["model"] == "similarity"
        g = ss.georef()
        assert g.pixel_to_crs(0, 0) == pytest.approx((600000.0, 2800000.0), abs=1e-6)
        from shapely.geometry import box
        assert g.measure(box(0, 0, 100, 100))["planar_area_m2"] == pytest.approx(2500.0, rel=1e-9)
        ss.close()
        ss.open_image(img, tmp_path / "p" / "plain.mpsurvey")                 # kept in the project
        assert ss.positioning.kind == "user-gcps" and len(ss.gcp_state()[0]) == 5
        out = tmp_path / "out"
        out.mkdir()
        w, prj = gcp.write_world_file(f.affine, f.fit_crs_wkt, out / "plain.jgw")
        assert tuple(geo.parse_world_file(w))[:6] == pytest.approx(t) and "UTM" in prj.read_text()
        assert gcp.world_file_extension("a.JPG") == ".jgw" and gcp.world_file_extension("a.tif") == ".tfw"
        assert sorted(q.name for q in img.parent.iterdir()) == ["out", "p", "plain.jpg"]   # nothing beside the image
    finally:
        ss.close()


def test_the_files_own_control_points_are_loaded(tmp_path):
    import rasterio
    from rasterio.control import GroundControlPoint
    from rasterio.crs import CRS
    p = tmp_path / "gcps.tif"
    cps = pts(where=[(10, 10), (590, 20), (580, 390), (20, 380)])
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(p, "w", driver="GTiff", width=600, height=400, count=3, dtype="uint8") as ds:
            ds.write(SS.pattern(600, 400))
            ds.gcps = ([GroundControlPoint(row=c.y, col=c.x, x=c.X, y=c.Y, id=c.label) for c in cps],
                       CRS.from_user_input(UTM))
    info = raster.inspect(p)
    assert info.positioning == "gcps-only" and info.gcps == 4
    got, wkt = gcp.file_gcps(info)
    assert [(q.x, q.y, q.X, q.Y) for q in got] == [(c.x, c.y, c.X, c.Y) for c in cps]   # GeoTIFF keeps no GCP names
    assert [q.label for q in got] == ["1", "2", "3", "4"]
    from pyproj import CRS as PCRS
    assert PCRS.from_wkt(wkt).to_epsg() == 32643
    f = gcp.fit(got, wkt, "similarity", info.width, info.height)
    assert np.allclose(f.affine, T, atol=1e-6)
