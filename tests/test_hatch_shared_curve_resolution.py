"""A shared boundary must satisfy the finer of its incident loops' resolutions."""
import math

import ezdxf
import pytest
from shapely.geometry import Polygon

from ibm_engine.params import DEFAULT
from ibm_engine.util import entity_geoms


def _outside_and_inner_strip(width):
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    # A large region above/right of a right-facing semicircle.
    path = hatch.paths.add_edge_path(flags=1)
    path.add_arc((5, 5), 5, 270, 450, ccw=True)
    path.add_line((5, 10), (20, 10))
    path.add_line((20, 10), (20, 0))
    path.add_line((20, 0), (5, 0))
    # A mathematically simple half-annular strip immediately inside that arc.
    path = hatch.paths.add_edge_path(flags=1)
    path.add_arc((5, 5), 5, 270, 450, ccw=True)
    path.add_line((5, 10), (5, 10 - width))
    path.add_arc((5, 5), 5 - width, 270, 450, ccw=False)
    path.add_line((5, width), (5, 0))
    return hatch


def _strip(width):
    geometry = entity_geoms(_outside_and_inner_strip(width), DEFAULT, 1.0)[0][1]
    return Polygon(geometry['rings'][1])


def test_shared_curve_preserves_the_narrow_loops_area_resolution():
    width = 0.01
    expected = math.pi / 2 * (5 ** 2 - (5 - width) ** 2)
    # The original adaptive sampling meets this bound. Taking the earlier large
    # loop's coarser vertices changes this strip's area by about six percent.
    assert _strip(width).area == pytest.approx(expected, rel=DEFAULT.roundtrip_area_pct / 100)


def test_shared_curve_does_not_split_a_simple_narrow_loop():
    # buffer(0) removes negligible endpoint roundoff in the original reading.
    # Replacing the finer outer arc with a coarser chord crosses the inner arc
    # repeatedly: the incoming implementation produces 33 disconnected pieces.
    repaired = _strip(0.001).buffer(0)
    assert repaired.geom_type == 'Polygon'
