"""The golden comparison compares whole geometries: holes and parts count (validation report, F4).

Comparing outer rings only scored an approved pit with a hole against an output without the hole as a 100 % match.
"""
from __future__ import annotations

import zipfile

import pytest

from ibm_engine import golden

OUTER = [(73.0, 25.0), (73.001, 25.0), (73.001, 25.001), (73.0, 25.001), (73.0, 25.0)]
HOLE = [(73.0002, 25.0002), (73.0002, 25.0008), (73.0008, 25.0008), (73.0008, 25.0002), (73.0002, 25.0002)]
MOVED_HOLE = [(73.0003, 25.0002), (73.0003, 25.0008), (73.0009, 25.0008), (73.0009, 25.0002), (73.0003, 25.0002)]
SECOND_HOLE = [(73.00085, 25.00085), (73.00085, 25.00095), (73.00095, 25.00095), (73.00095, 25.00085),
               (73.00085, 25.00085)]
FAR_OUTER = [(x + 0.002, y) for x, y in OUTER]


def _ring(points):
    return "<LinearRing><coordinates>" + " ".join(f"{x},{y},0" for x, y in points) + "</coordinates></LinearRing>"


def _polygon(outer, *holes):
    return ("<Polygon><outerBoundaryIs>" + _ring(outer) + "</outerBoundaryIs>"
            + "".join("<innerBoundaryIs>" + _ring(h) + "</innerBoundaryIs>" for h in holes) + "</Polygon>")


def _placemark(name, geometry):
    return f"<Placemark><name>{name}</name>{geometry}</Placemark>"


def _kmz(path, *placemarks, folder="PIT"):
    kml = ('<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Folder><name>' + folder + "</name>"
           + "".join(placemarks) + "</Folder></Document></kml>")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("doc.kml", kml)
    return path


def _compare(tmp_path, approved, output):
    return golden.compare(_kmz(tmp_path / "output.kmz", *output), _kmz(tmp_path / "approved.kmz", *approved))


def test_identical_polygon_with_hole_is_found(tmp_path):
    pit = _placemark("Pit", _polygon(OUTER, HOLE))
    res = _compare(tmp_path, [pit], [pit])
    assert res["score_pct"] == 100.0 and res["geometry_error"] == 0


def test_missing_hole_is_a_geometry_error(tmp_path):
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER, HOLE))], [_placemark("Pit", _polygon(OUTER))])
    assert res["score_pct"] == 0.0 and res["found"] == 0 and res["geometry_error"] == 1
    assert res["geometry_error_kinds"] == {"missing hole": 1}
    assert res["errors"][0][3] == "missing hole: approved 1, output 0"


def test_added_hole_is_a_geometry_error(tmp_path):
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER))], [_placemark("Pit", _polygon(OUTER, HOLE))])
    assert res["score_pct"] == 0.0 and res["geometry_error_kinds"] == {"added hole": 1}


def test_a_second_hole_missing_is_reported(tmp_path):
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER, HOLE, SECOND_HOLE))],
                   [_placemark("Pit", _polygon(OUTER, HOLE))])
    assert res["geometry_error_kinds"] == {"missing hole": 1}
    assert res["errors"][0][3] == "missing hole: approved 2, output 1"


def test_changed_hole_with_the_same_outline_is_named(tmp_path):
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER, HOLE))], [_placemark("Pit", _polygon(OUTER, MOVED_HOLE))])
    assert res["score_pct"] == 0.0 and res["geometry_error_kinds"] == {"changed hole": 1}
    folder, name, distance, reason = res["errors"][0]
    assert reason == "changed hole" and distance > res["tolerance_m"]


def test_changed_outline_is_named_outline(tmp_path):
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER))], [_placemark("Pit", _polygon(FAR_OUTER))])
    assert res["geometry_error_kinds"] == {"outline": 1}


def test_hole_moved_within_tolerance_is_still_found(tmp_path):
    nudged = [(x + 0.000001, y) for x, y in HOLE]                 # about 0.1 m
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER, HOLE))], [_placemark("Pit", _polygon(OUTER, nudged))])
    assert res["score_pct"] == 100.0


def test_duplicates_are_counted_one_for_one(tmp_path):
    pit = _placemark("Pit", _polygon(OUTER, HOLE))
    extra = _compare(tmp_path, [pit], [pit, pit])
    assert extra["found"] == 1 and extra["extra"] == 1 and extra["score_pct"] == 100.0
    missing = _compare(tmp_path, [pit, pit], [pit])
    assert missing["found"] == 1 and missing["missing"] == 1 and missing["score_pct"] == 50.0
    # A duplicate never stands in for a missing hole: the copy without the hole is still an error.
    mixed = _compare(tmp_path, [pit, pit], [pit, _placemark("Pit", _polygon(OUTER))])
    assert mixed["found"] == 1 and mixed["geometry_error_kinds"] == {"missing hole": 1}


def _multi(*polygons):
    return "<MultiGeometry>" + "".join(polygons) + "</MultiGeometry>"


def test_multipart_placemark_is_one_geometry(tmp_path):
    both = _placemark("Pits", _multi(_polygon(OUTER, HOLE), _polygon(FAR_OUTER)))
    res = _compare(tmp_path, [both], [both])
    assert res["approved"] == 1 and res["output"] == 1 and res["score_pct"] == 100.0


@pytest.mark.parametrize("output, kind", [
    (_placemark("Pits", _multi(_polygon(OUTER, HOLE))), "parts"),                          # a part missing
    (_placemark("Pits", _multi(_polygon(OUTER), _polygon(FAR_OUTER))), "missing hole"),     # hole lost in one part
    (_placemark("Pits", _multi(_polygon(OUTER, HOLE), _polygon(FAR_OUTER, HOLE))), "added hole"),
])
def test_multipart_differences_are_geometry_errors(tmp_path, output, kind):
    approved = _placemark("Pits", _multi(_polygon(OUTER, HOLE), _polygon(FAR_OUTER)))
    res = _compare(tmp_path, [approved], [output])
    assert res["score_pct"] == 0.0 and res["geometry_error_kinds"] == {kind: 1}, res


def test_points_and_lines_still_match_as_before(tmp_path):
    line = _placemark("Road", "<LineString><coordinates>73,25,0 73.001,25.001,0</coordinates></LineString>")
    point = _placemark("BM", "<Point><coordinates>73.0005,25.0005,0</coordinates></Point>")
    res = _compare(tmp_path, [line, point], [point, line])
    assert res["score_pct"] == 100.0 and res["extra"] == 0


def test_report_names_the_kinds_of_geometry_error(tmp_path):
    res = _compare(tmp_path, [_placemark("Pit", _polygon(OUTER, HOLE))], [_placemark("Pit", _polygon(OUTER))])
    text = golden.format_report(res)
    assert "Geometry errors by kind: missing hole 1" in text and "different number of holes or parts" in text
