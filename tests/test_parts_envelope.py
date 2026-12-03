"""checks.parts_envelope equals envelope(union_all(parts)) and never runs an overlay (a union can raise a GEOS
TopologyException on nearly coincident segments; the round-trip check of a symbol INSERT only needs the extent)."""
from __future__ import annotations

import random
import sys
from pathlib import Path

import shapely
from shapely.geometry import LineString, Point, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ibm_engine.checks import parts_envelope  # noqa: E402


def test_same_as_envelope_of_union():
    rnd = random.Random(5)
    for _ in range(200):
        parts = []
        for _ in range(rnd.randint(1, 6)):
            x, y = 525_000 + rnd.uniform(0, 900), 2_662_000 + rnd.uniform(0, 900)
            k = rnd.random()
            if k < 0.3:
                parts.append(Point(x, y))
            elif k < 0.7:
                parts.append(LineString([(x, y), (x + rnd.uniform(-5, 5), y + rnd.uniform(-5, 5))]))
            else:
                r = rnd.uniform(0.5, 4)
                parts.append(Polygon([(x, y), (x + r, y), (x + r, y + r), (x, y + r)]))
        a, b = parts_envelope(parts), shapely.envelope(shapely.union_all(parts))
        assert a.geom_type == b.geom_type and a.equals_exact(b, 0.0)


def test_degenerate_extents():
    assert parts_envelope([Point(1, 2)]).equals_exact(Point(1, 2), 0.0)
    e = parts_envelope([LineString([(0, 0), (0, 5)]), Point(0, 2)])
    assert e.geom_type == shapely.envelope(shapely.union_all([LineString([(0, 0), (0, 5)]), Point(0, 2)])).geom_type


def test_no_overlay(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("union_all must not be called")
    monkeypatch.setattr(shapely, "union_all", boom)
    near = [LineString([(525679.6022687, 2662871.2088668), (525679.6022688, 2662871.2088669)]),
            LineString([(525679.6022687, 2662871.2088669), (525679.6022688, 2662871.2088668)])]
    assert parts_envelope(near).bounds == (525679.6022687, 2662871.2088668, 525679.6022688, 2662871.2088669)
