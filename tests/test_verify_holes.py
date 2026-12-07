"""Cross-tool verification compares polygon holes one for one (validation of 4-7 December 2026). The outline distance
could not see a missing or added hole whose rim lies within the tolerance of the outer ring, and never named a hole:
such a placemark was reported as matched."""
from __future__ import annotations

import pytest
from shapely.affinity import scale, translate
from shapely.geometry import Polygon, MultiPolygon, GeometryCollection

from verify_geometry import Feature, _judge, compare_kml

OUTER = [(0, 0), (100, 0), (100, 100), (0, 100), (0, 0)]
HOLE = [(40, 40), (60, 40), (60, 60), (40, 60), (40, 40)]
MOVED = [(10, 10), (30, 10), (30, 30), (10, 30), (10, 10)]
NEAR_EDGE = [(99.7, 50), (99.9, 50), (99.9, 50.2), (99.7, 50.2), (99.7, 50)]     # 0.1-0.3 m inside the outer ring
SHIFTED = [(40.2, 40), (60.2, 40), (60.2, 60), (40.2, 60), (40.2, 40)]            # 0.2 m: within the tolerance


def _degrees(p):
    """A polygon given in metres, placed near 24.58 N 73.7 E (1e-5 degrees is about a metre)."""
    return translate(scale(p, 1e-5, 1e-5, origin=(0, 0)), 73.7, 24.58)


def _f(p):
    if p.geom_type == 'MultiPolygon':
        p=GeometryCollection(list(p.geoms))   # the representation produced by the KML MultiGeometry reader
    return Feature(name="pit", folder=("plan", "PIT"), fields={}, geometry=_degrees(p))


EXPECTED = Polygon(OUTER, [HOLE])


def test_close_holes_can_reassign_partners_within_tolerance():
    def ring(x):return [(x-.05,40),(x+.05,40),(x+.05,40.1),(x-.05,40.1)]
    expected=Polygon(OUTER,[ring(40),ring(40.8)])
    found=Polygon(OUTER,[ring(39.59),ring(40.39)])
    assert expected.is_valid and found.is_valid
    status,detail,*_=_judge(_f(expected),_f(found),.5)
    assert status=='matched',detail


def test_close_polygon_parts_can_reassign_partners_within_tolerance():
    def part(x):
        return Polygon([(x-.1,40),(x+.1,40),(x+.1,40.2),(x-.1,40.2)],
                       [[(x-.02,40.08),(x+.02,40.08),(x+.02,40.12),(x-.02,40.12)]])
    expected=MultiPolygon([part(40),part(40.8)])
    found=translate(expected,-.41,0)
    assert expected.is_valid and found.is_valid
    status,detail,*_=_judge(_f(expected),_f(found),.5)
    assert status=='matched',detail


def test_a_missing_polygon_part_is_changed_even_near_its_neighbour():
    def part(x):
        return Polygon([(x-.1,40),(x+.1,40),(x+.1,40.2),(x-.1,40.2)],
                       [[(x-.02,40.08),(x+.02,40.08),(x+.02,40.12),(x-.02,40.12)]])
    expected=MultiPolygon([part(40),part(40.3)])
    found=MultiPolygon([part(40)])
    assert expected.is_valid and found.is_valid
    status,detail,*_=_judge(_f(expected),_f(found),.5)
    assert status=='changed' and 'component' in detail.lower(),detail


@pytest.mark.parametrize("found,want", [
    (Polygon(OUTER), "1 expected hole(s) missing"),
    (Polygon(OUTER, [MOVED]), "1 hole(s) moved or changed"),
    (Polygon(OUTER, [HOLE, MOVED]), "1 hole(s) added"),
    (Polygon(OUTER, [HOLE, NEAR_EDGE]), "1 hole(s) added"),          # within the tolerance of the outline: was "matched"
])
def test_hole_differences_are_changes_with_the_reason(found, want):
    status, detail, *_ = _judge(_f(EXPECTED), _f(found), 0.5)
    assert status == "changed" and want in detail, detail


def test_the_same_holes_within_the_tolerance_match():
    assert _judge(_f(EXPECTED), _f(Polygon(OUTER, [HOLE])), 0.5)[0] == "matched"
    status, detail, *_ = _judge(_f(EXPECTED), _f(Polygon(OUTER, [SHIFTED])), 0.5)
    assert status == "matched", detail


def test_compare_kml_reports_a_missing_hole_near_the_outline(tmp_path):
    def kml(poly):
        def ring(r):
            return " ".join(f"{x:.9f},{y:.9f}" for x, y in r.coords)
        inner = "".join(f"<innerBoundaryIs><LinearRing><coordinates>{ring(h)}</coordinates></LinearRing></innerBoundaryIs>"
                        for h in poly.interiors)
        return (f'<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>plan</name><Folder><name>PIT</name>'
                f'<Placemark><name>pit</name><Polygon><outerBoundaryIs><LinearRing><coordinates>{ring(poly.exterior)}'
                f'</coordinates></LinearRing></outerBoundaryIs>{inner}</Polygon></Placemark></Folder></Document></kml>')
    expected = kml(_degrees(Polygon(OUTER, [NEAR_EDGE])))
    found = tmp_path / "found.kml"
    found.write_text(kml(_degrees(Polygon(OUTER))), encoding="utf-8")
    result = compare_kml(expected.encode(), found, 0.5)
    (finding,) = [f for f in result["findings"] if f["name"] == "pit"]
    assert finding["status"] == "changed" and "1 expected hole(s) missing" in finding["detail"]
