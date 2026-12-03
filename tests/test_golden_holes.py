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


# Independent review of 3 December 2026, follow-up 1: the comparison pooled every boundary of a placemark, so
# parts that swapped roles (which ring is a polygon's hole and which is a separate line or polygon) scored 100 %
# although the filled area changed. Parts are now compared one for one, each polygon with its own holes.
def _square(lo, hi):
    a, b = 0.001 * lo, 0.001 * hi
    return [(73 + a, 25 + a), (73 + b, 25 + a), (73 + b, 25 + b), (73 + a, 25 + b), (73 + a, 25 + a)]


MEDIUM, MIDDLE, SMALL = _square(0.2, 0.8), _square(0.3, 0.7), _square(0.4, 0.6)


def _line(points):
    return "<LineString><coordinates>" + " ".join(f"{x},{y},0" for x, y in points) + "</coordinates></LineString>"


def test_hole_and_separate_line_swapped_is_a_geometry_error(tmp_path):
    """The review's probe: same kinds, part count, hole count and pooled boundary; 50 % more filled area."""
    from shapely.geometry import Polygon
    assert Polygon(OUTER, [SMALL]).area == pytest.approx(1.5 * Polygon(OUTER, [MEDIUM]).area)
    approved = _placemark("Mixed", _multi(_polygon(OUTER, MEDIUM), _line(SMALL)))
    output = _placemark("Mixed", _multi(_polygon(OUTER, SMALL), _line(MEDIUM)))
    res = _compare(tmp_path, [approved], [output])
    assert res["score_pct"] == 0.0 and res["found"] == 0 and res["geometry_error"] == 1
    assert res["geometry_error_kinds"] == {"changed hole": 1}, res
    folder, name, distance, reason = res["errors"][0]
    assert reason == "changed hole; line" and distance > res["tolerance_m"]


def test_hole_moved_to_another_part_is_a_geometry_error(tmp_path):
    approved = _placemark("Pits", _multi(_polygon(OUTER, SMALL), _polygon(MIDDLE)))
    output = _placemark("Pits", _multi(_polygon(OUTER), _polygon(MIDDLE, SMALL)))
    res = _compare(tmp_path, [approved], [output])
    assert res["score_pct"] == 0.0 and res["geometry_error_kinds"] == {"missing hole": 1}, res


@pytest.mark.parametrize("output, kind, reason", [
    # a polygon written as a closed line: same pooled boundary, one polygon fewer
    (_multi(_polygon(OUTER), _line(FAR_OUTER), _line(SMALL)), "parts",
     "parts: approved LineString 1, Polygon 2; output LineString 2, Polygon 1"),
    # a polygon and a closed line swapped roles: same counts, same pooled boundary
    (_multi(_polygon(OUTER), _line(FAR_OUTER), _polygon(SMALL)), "outline", "outline; line"),
])
def test_parts_that_change_kind_or_role_are_geometry_errors(tmp_path, output, kind, reason):
    approved = _placemark("Mixed", _multi(_polygon(OUTER), _polygon(FAR_OUTER), _line(SMALL)))
    res = _compare(tmp_path, [approved], [_placemark("Mixed", output)])
    assert res["score_pct"] == 0.0 and res["geometry_error_kinds"] == {kind: 1}, res
    assert res["errors"][0][3] == reason


def test_parts_listed_in_another_order_still_match(tmp_path):
    approved = _placemark("Mixed", _multi(_polygon(OUTER, MEDIUM), _polygon(FAR_OUTER), _line(SMALL)))
    output = _placemark("Mixed", _multi(_line(SMALL), _polygon(FAR_OUTER), _polygon(OUTER, MEDIUM)))
    res = _compare(tmp_path, [approved], [output])
    assert res["score_pct"] == 100.0 and res["geometry_error"] == 0, res


def test_a_matching_placemark_is_preferred_over_one_with_swapped_parts(tmp_path):
    """Both outputs have the same pooled boundary as the approved one; the one whose parts match is the match."""
    approved = _placemark("Mixed", _multi(_polygon(OUTER, MEDIUM), _line(SMALL)))
    swapped = _placemark("Mixed", _multi(_polygon(OUTER, SMALL), _line(MEDIUM)))
    res = _compare(tmp_path, [approved], [swapped, approved])
    assert res["found"] == 1 and res["extra"] == 1 and res["geometry_error"] == 0, res


def test_a_polygon_drawn_as_one_repeated_point_matches_itself(tmp_path):
    """Seen in a real export: an outline of five copies of one point. A zero-length line is not a valid geometry."""
    dot = [(73.0005, 25.0005)] * 5
    both = _placemark("Mixed", _multi(_polygon(dot), _polygon(OUTER, HOLE)))
    res = _compare(tmp_path, [both], [both])
    assert res["score_pct"] == 100.0, res


def test_near_duplicate_parts_pair_one_for_one_within_tolerance(tmp_path):
    """Nearest-first pairing would pair the first approved part with the output part nearest both, leaving the
    second 0.8 m from what is left; a pairing with every part within 0.5 m exists and is found."""
    def shifted(metres):
        return [(x + metres * 0.00001 / 1.009, y) for x, y in OUTER]          # 0.00001° of longitude ≈ 1.009 m here
    approved = _placemark("Pits", _multi(_polygon(shifted(0.0)), _polygon(shifted(0.4))))
    output = _placemark("Pits", _multi(_polygon(shifted(-0.4)), _polygon(shifted(0.2))))
    res = _compare(tmp_path, [approved], [output])
    assert res["score_pct"] == 100.0, res
