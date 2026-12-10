"""Hatch boundary paths whose spline edges run past their loop's corners (Mitra 1142A and 13CA7, 10 December 2026).

What the investigation established on the real hatches:
* Each hatch has four adjacent boundary paths, all external, that tile the hatched area. Paths 0 and 1 store their
  spline edge whole (path 1's reversed) although their corners lie on it, 7.6 cm and 84 cm inside its ends; path 2 uses
  the trimmed pieces. Joined as drawn, the loop runs out along the extra curve and straight back, crosses itself and
  adds or removes thin lenses beside the curve (path 1: 62 cm²).
* The sub-curves agree with the whole spline within 5e-10 m: in the drawing the loops share their boundary exactly, and
  the four loops rebuilt from the trimmed curves join into one polygon without a hole.
* The disputed holes appear only when the separately sampled and snapped paths are joined: slivers 0.1-0.2 mm wide
  between two copies of the shared curve, moving with the sampling and with the 0.5 mm grid phase.
The engine now trims such a spline edge to its loop's corners, and samples a curve that two loops are proven to share
(densely sampled, within 1 micrometre along a stretch) once for both: from the curve, at the finer of the two loops'
tolerances, between each loop's own end vertices (review of 10 December 2026, F1:
tests/test_hatch_shared_curve_resolution.py; F2: tests/test_hatch_mitra_four_positions.py). No hole is closed or filled: a gap between
boundaries that are not the same curve, however narrow, keeps its result (review of 10 December 2026, which showed
that closing every join hole narrower than the grid also filled real courtyards: tests/test_hatch_legitimate_join_gap.py).

The repository keeps no drawings (*.dxf is ignored), so the real hatches are not committed. The tests marked "real"
run when MINEPLAN_MITRA_SAMPLE names mitra_original_cad_positions.dxf, or the copy moved by whole metres (-5000,
-1000) delivered with it: a move by whole grid steps keeps the grid phase, and both give the same results (tested). The
other tests use a synthetic hatch with the same structure, built here: six adjacent external loops around one
S-shaped spline, the middle two storing it whole (one reversed) past their corners, the outer four using the trimmed
pieces, at Mitra's scale (5 x 2.5 m)."""
from __future__ import annotations

import math
import os
import re
import sys
import zipfile
from pathlib import Path

import ezdxf
import pytest
from ezdxf import path as ezpath
from ezdxf.math import Matrix44
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import ibm_synth as SYN  # noqa: E402
import trace_hatch_topology as T  # noqa: E402
from ibm_engine import checks  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.util import entity_geoms, hatch_polygon, polygons_of  # noqa: E402

SAMPLE = os.environ.get("MINEPLAN_MITRA_SAMPLE")
real = pytest.mark.skipif(not SAMPLE, reason="set MINEPLAN_MITRA_SAMPLE to the Mitra two-hatch sample (not in the repository)")
FINE = T.fine_params()
# Before 10 December 2026 (every edge as stored, every path sampled on its own): the holes of each reading, m².
AS_DRAWN = {"2F": ([4.5875e-05], [3.125e-06]), "30": ([1e-06], [1.1625e-05])}
INTENDED_AREA = 26.011415      # the four loops rebuilt from their trimmed curves, densely sampled, not snapped


def _hatches(shift=None):
    doc = ezdxf.readfile(SAMPLE)
    out = {}
    for e in doc.modelspace().query("HATCH"):
        if shift:
            e.transform(Matrix44.translate(shift[0], shift[1], 0))
        out[e.dxf.handle] = e
    return out


def _holes(g):
    return sorted(round(Polygon(r).area, 9) for q in polygons_of(g) for r in q.interiors)


def _as_drawn(e):
    """Holes of both readings with every edge as stored and every path sampled on its own."""
    res = []
    for p in (DEFAULT, FINE):
        _, joined = T.nesting(T.sample(e, p, 1.0, as_drawn=True), T.Frame(0, 0, 1.0))
        res.append(_holes(joined))
    return tuple(res)


def _engine(e, p):
    g = entity_geoms(e, p, 1.0)[0][1]
    return g, hatch_polygon(g["rings"]), g.get("shared_curves", [])


# ------------------------------------------------------------------ the real pattern
@real
@pytest.mark.parametrize("handle", ["2F", "30"])
def test_the_sample_reproduces_the_original_holes_as_drawn(handle):
    assert _as_drawn(_hatches()[handle]) == AS_DRAWN[handle]


@real
@pytest.mark.parametrize("handle", ["2F", "30"])
def test_the_spline_edges_are_trimmed_to_their_corners(handle):
    e = _hatches()[handle]
    for p in (DEFAULT, FINE):
        g = entity_geoms(e, p, 1.0)[0][1]
        trims = [(i, j, round(o, 4)) for i, j, o in g["trimmed_edges"]]
        assert trims == [(0, 2, 0.8445), (1, 0, 0.0757)]         # path 0's whole spline; path 1's reversed one
        # the curve they share: about 3.78 m, measured to within the dense sampling step near its ends
        assert [(i, j) for i, j, _ in g["shared_curves"]] == [(0, 1)]
        assert g["shared_curves"][0][2] == pytest.approx(3.78, abs=0.02)


@real
@pytest.mark.parametrize("handle", ["2F", "30"])
def test_both_readings_now_give_one_part_without_a_hole_and_agree(handle):
    e = _hatches()[handle]
    _, coarse, _ = _engine(e, DEFAULT)
    _, fine, _ = _engine(e, FINE)
    for g in (coarse, fine):
        assert len(polygons_of(g)) == 1 and _holes(g) == []
        assert g.area == pytest.approx(INTENDED_AREA, abs=0.002)   # within the 0.5 mm grid of the drawn region
    a, b = polygons_of(coarse)[0], polygons_of(fine)[0]
    assert checks.hausdorff(a, b) <= DEFAULT.roundtrip_hausdorff_m
    assert checks.hole_differences(a, b, DEFAULT.roundtrip_hausdorff_m)[:3] == (0, 0, 0)


@real
@pytest.mark.parametrize("shift, same_as_drawn", [((0, 0), True), ((-600, -400), True), ((1000, 2000), True),
                                                   ((0.0005, 0), True), ((-0.00013, -0.00007), False),
                                                   ((-604.123456, -438.654321), False)])
def test_grid_phase_decides_the_old_result_and_not_the_new_one(shift, same_as_drawn):
    """Moves by whole grid steps keep the old (as drawn) result; other moves change it, which is why the sample moved by
    its exact corner showed no holes. The new result has no hole at any of these positions."""
    for h, e in _hatches(shift).items():
        assert (_as_drawn(e) == AS_DRAWN[h]) is same_as_drawn
        for p in (DEFAULT, FINE):
            assert _holes(_engine(e, p)[1]) == []


@real
def test_the_hole_once_kept_at_this_move_was_the_shared_curve_and_is_gone():
    """Correction (F2, review of 10 December 2026). 85c668b kept a 2.0125e-05 m² hole in 13CA7's reference reading at
    this sub-grid move (the move of 85c668b's own test, not a new one) and described it as lying between distinct
    boundaries. It did not: it lay between paths 0 and 1, the two copies of the one shared curve, beside the corner where
    paths 0, 1 and 2 meet - path 1 kept its own last vertex of the stretch inside path 0's last chord (5.34e-07 m²
    unsnapped, grown by the snap). It is the hole the review found at BA68 and F5F1 in their original positions
    (tests/test_hatch_mitra_four_positions.py). Both loops now use one sampling of the stretch, and no hole is left."""
    e = _hatches((-0.00031, 0.00011))["30"]
    assert _holes(_engine(e, DEFAULT)[1]) == []
    assert _holes(_engine(e, FINE)[1]) == []


@real
@pytest.mark.parametrize("style", [0, 1, 2])
def test_the_result_does_not_depend_on_the_hatch_style(style):
    """The engine nests by containment and does not read the hatch style (normal, outer, ignore); with four adjacent
    external paths every style hatches all four. The fix does not change that."""
    for h, e in _hatches().items():
        e.dxf.hatch_style = style
        assert _holes(_engine(e, DEFAULT)[1]) == [] and len(polygons_of(_engine(e, DEFAULT)[1])) == 1


# ------------------------------------------------------------------ the same structure, synthetic (always run)
K = 0.25                                       # a 20 x 10 block times K: 5 x 2.5 m, Mitra's scale
MITRA_PHASE = (100.0, 200.0)                   # whole metres: the grid phase of Mitra's own positions
WIDER = (100.0016434, 200.0006678)             # a phase where the former width rule left a sliver


def analogue(ox, oy):
    """Six adjacent external loops tiling a 5 x 2.5 m block around one S-shaped spline from its west to its east edge.
    The south middle loop stores the spline whole, past both its corners (as Mitra's path 0); the north middle loop
    stores it from the west end to its east corner, reversed against the loop and past its west corner (as path 1); the
    four outer loops use the trimmed pieces (as path 2)."""
    from ezdxf.math import BSpline
    C = BSpline([(0, 5 * K), (6 * K, 6.4 * K), (13 * K, 3.6 * K), (20 * K, 5 * K)], order=4)
    W, H, ta, te = 20 * K, 10 * K, 0.27, 0.71
    doc = ezdxf.new("R2010")
    h = doc.modelspace().add_hatch(color=5)

    def at(x, y):
        return (x + ox, y + oy)
    whole = BSpline([at(c[0], c[1]) for c in C.control_points], order=4)
    A, E = whole.point(ta), whole.point(te)
    A, E = (A.x, A.y), (E.x, E.y)
    west, east = whole.split(ta)[0], whole.split(te)[1]

    def spline(ep, sp):
        ep.add_spline(control_points=[tuple(c)[:2] for c in sp.control_points], knot_values=list(sp.knots()), degree=3)
    ep = h.paths.add_edge_path(flags=5)
    ep.add_line(at(A[0] - ox, 0), A)
    spline(ep, whole)
    ep.add_line(E, at(E[0] - ox, 0))
    ep.add_line(at(E[0] - ox, 0), at(A[0] - ox, 0))
    ep = h.paths.add_edge_path(flags=21)
    spline(ep, whole.split(te)[0])
    ep.add_line(A, at(A[0] - ox, H))
    ep.add_line(at(A[0] - ox, H), at(E[0] - ox, H))
    ep.add_line(at(E[0] - ox, H), E)
    for piece, corner, edge_x, y in ((west, A, 0, H), (west, A, 0, 0), (east, E, W, H), (east, E, W, 0)):
        ep = h.paths.add_edge_path(flags=5)
        a, b = piece.point(0), piece.point(piece.max_t)
        spline(ep, piece)
        if piece is west:
            ep.add_line((b.x, b.y), at(corner[0] - ox, y))
            ep.add_line(at(corner[0] - ox, y), at(edge_x, y))
            ep.add_line(at(edge_x, y), (a.x, a.y))
        else:
            ep.add_line((b.x, b.y), at(edge_x, y))
            ep.add_line(at(edge_x, y), at(corner[0] - ox, y))
            ep.add_line(at(corner[0] - ox, y), (a.x, a.y))
    return h


@pytest.mark.parametrize("place", [MITRA_PHASE, WIDER, (100.00031, 200.00017)])
def test_the_analogue_reproduces_the_defect_as_drawn(place):
    coarse, fine = _as_drawn(analogue(*place))
    assert coarse and fine
    assert max(coarse) > 1e-3 and max(fine) > 1e-3          # the lens beside the overshooting curve


def test_the_analogue_spline_edges_are_trimmed_and_the_loops_no_longer_cross():
    e = analogue(*MITRA_PHASE)
    g = entity_geoms(e, DEFAULT, 1.0)[0][1]
    assert [(i, j) for i, j, _ in g["trimmed_edges"]] == [(0, 1), (1, 0)]
    drawn = [pts for _, pts, _ in T.sample(e, DEFAULT, 1.0, as_drawn=True)]
    assert not Polygon(drawn[0]).is_valid and Polygon(g["rings"][0]).is_valid


def test_the_analogue_at_mitras_grid_phase_is_the_block_without_a_hole():
    e = analogue(*MITRA_PHASE)
    for p in (DEFAULT, FINE):
        g = _engine(e, p)[1]
        assert len(polygons_of(g)) == 1 and _holes(g) == []
        assert g.area == pytest.approx(20 * K * 10 * K, abs=0.001)    # the six loops tile the block exactly


def test_the_analogue_has_no_hole_at_any_of_many_grid_phases():
    """The width rule this replaces left a sliver at 11 of 80 phases (WIDER is one); sampling the shared curves once
    leaves none, in either reading, and three shared stretches are found each time (middle, west and east pairs)."""
    for i in range(0, 80, 8):
        e = analogue(100 + i * 0.0000913, 200 + i * 0.0000371)
        for p in (DEFAULT, FINE):
            g, joined, shared = _engine(e, p)
            assert _holes(joined) == [] and len(shared) == 3
    for p in (DEFAULT, FINE):
        assert _holes(_engine(analogue(*WIDER), p)[1]) == []


# ------------------------------------------------------------------ controls that must keep their result
def _hatch(paths):
    doc = ezdxf.new("R2010")
    h = doc.modelspace().add_hatch(color=5)
    for kind, data, flags in paths:
        if kind == "poly":
            h.paths.add_polyline_path(data, is_closed=True, flags=flags)
        else:
            ep = h.paths.add_edge_path(flags=flags)
            data(ep)
    return h


def _sq(x, y, w, h=None):
    h = w if h is None else h
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _unchanged(e):
    """The engine's rings equal the rings of the edges as stored, and no edge was trimmed."""
    g = entity_geoms(e, DEFAULT, 1.0)[0][1]
    drawn = [pts for _, pts, _ in T.sample(e, DEFAULT, 1.0, as_drawn=True)]
    return g["rings"] == drawn and "trimmed_edges" not in g


def _curve_loop(ep, reverse=False):
    """A loop of three lines and a spline whose ends are the loop's corners (as Mitra's path 2)."""
    from ezdxf.math import BSpline
    s = BSpline([(10, 0), (13, 2), (17, -2), (20, 0)], order=4)
    ep.add_line((0, 0), (10, 0))
    ep.add_spline(control_points=[tuple(c)[:2] for c in s.control_points], knot_values=list(s.knots()), degree=3)
    ep.add_line((20, 0), (20, 10))
    ep.add_line((20, 10), (0, 10))
    ep.add_line((0, 10), (0, 0))


def test_a_loop_whose_spline_meets_its_corners_is_used_as_drawn():
    e = _hatch([("edge", _curve_loop, 1)])
    assert _unchanged(e)


def test_a_spline_whose_corner_is_off_its_curve_is_left_as_drawn():
    def loop(ep):
        from ezdxf.math import BSpline
        s = BSpline([(8, 0), (13, 2), (17, -2), (22, 0)], order=4)       # runs past the corners at x = 8 and 22
        ep.add_line((0, 0), (10, 0.5))                                    # but the corner is 0.5 m off the curve
        ep.add_spline(control_points=[tuple(c)[:2] for c in s.control_points], knot_values=list(s.knots()), degree=3)
        ep.add_line((20, 0), (20, 10))
        ep.add_line((20, 10), (0, 10))
        ep.add_line((0, 10), (0, 0))
    assert _unchanged(_hatch([("edge", loop, 1)]))


def test_a_spline_running_past_corners_on_its_curve_is_trimmed():
    from ezdxf.math import BSpline
    whole = BSpline([(6, 0), (12, 3), (18, -3), (24, 0)], order=4)
    a, b = whole.point(0.1), whole.point(0.8)

    def loop(ep):
        ep.add_line((0, 0), (a.x, a.y))
        ep.add_spline(control_points=[tuple(c)[:2] for c in whole.control_points], knot_values=list(whole.knots()), degree=3)
        ep.add_line((b.x, b.y), (b.x, 10))
        ep.add_line((b.x, 10), (0, 10))
        ep.add_line((0, 10), (0, 0))
    e = _hatch([("edge", loop, 1)])
    g = entity_geoms(e, DEFAULT, 1.0)[0][1]
    assert [(i, j) for i, j, _ in g["trimmed_edges"]] == [(0, 1)]
    assert Polygon(g["rings"][0]).is_valid                               # no longer crosses itself
    drawn = T.sample(e, DEFAULT, 1.0, as_drawn=True)[0][1]
    assert not Polygon(drawn).is_valid


def test_a_single_loop_with_islands_keeps_its_result():
    paths = [("poly", _sq(0, 0, 40), 1), ("poly", _sq(10, 10, 0.003), 16), ("poly", _sq(20, 20, 0.0006, 0.05), 16),
             ("poly", _sq(30, 5, 5), 16)]
    e = _hatch(paths)
    assert _unchanged(e)
    g = hatch_polygon(entity_geoms(e, DEFAULT, 1.0)[0][1]["rings"])
    # a 3 mm island, a 0.6 mm x 50 mm thin island and a 5 m island are all cut out and kept
    assert len(_holes(g)) == 3


def test_adjacent_loops_sharing_straight_edges_keep_a_real_courtyard():
    """Nine 10 m loops around an empty centre: the 10 m courtyard is kept; no curve is shared."""
    loops = [("poly", _sq(10 * i, 10 * j, 10), 1) for i in range(3) for j in range(3) if (i, j) != (1, 1)]
    g, joined, shared = _engine(_hatch(loops), DEFAULT)
    assert _holes(joined) == [100.0] and shared == []


def _courtyards(gaps, w=10.0):
    """Loops in a row separated by gaps; above and below each gap a short bridge loop closes it into a courtyard."""
    loops, x = [], 0.0
    for gap in gaps + [None]:
        loops.append(("poly", [(x, 0), (x + w, 0), (x + w, 10), (x, 10)], 1))
        if gap is not None:
            loops.append(("poly", [(x + w, 0), (x + w + gap, 0), (x + w + gap, 2), (x + w, 2)], 1))
            loops.append(("poly", [(x + w, 8), (x + w + gap, 8), (x + w + gap, 10), (x + w, 10)], 1))
            x += w + gap
    return loops


def test_multiple_narrow_courtyards_between_valid_loops_are_all_kept():
    """Courtyards 0.3 mm to 1 m wide: all kept, exactly as drawn. (Each path is snapped to the 0.5 mm grid as before,
    so a 0.3 mm courtyard is written 0.5 mm wide and a 1.2 mm one 1.0 mm wide; that is unchanged here.)"""
    gaps = [0.0003, 0.0005, 0.0012, 0.005, 1.0]
    e = _hatch(_courtyards(gaps))
    g, joined, shared = _engine(e, DEFAULT)
    assert len(_holes(joined)) == len(gaps) and shared == [] and _unchanged(e)
    assert _holes(joined) == _as_drawn(e)[0]


def _arc_pair(offset):
    """Two loops on either side of one arc: the right loop's arc is the left loop's, moved by `offset` (0 = the same)."""
    def left(ep):
        ep.add_line((0, 0), (5, 0))
        ep.add_arc((5, 5), 5, 270, 450, ccw=True)
        ep.add_line((5, 10), (0, 10))
        ep.add_line((0, 10), (0, 0))

    def right(ep):
        ep.add_arc((5 + offset, 5), 5, 270, 450, ccw=True)
        ep.add_line((5 + offset, 10), (20, 10))
        ep.add_line((20, 10), (20, 0))
        ep.add_line((20, 0), (5 + offset, 0))
    return _hatch([("edge", left, 1), ("edge", right, 1)])


def test_an_identical_curve_of_two_loops_is_sampled_once():
    e = _arc_pair(0.0)
    for p in (DEFAULT, FINE):
        g, joined, shared = _engine(e, p)
        assert [(i, j) for i, j, _ in shared] == [(0, 1)] and shared[0][2] == pytest.approx(math.pi * 5, rel=1e-3)
        a, b = (Polygon(r) for r in g["rings"])
        assert a.intersection(b).area == pytest.approx(0, abs=1e-9)          # one boundary: no overlap, no gap
        assert _holes(joined) == [] and len(polygons_of(joined)) == 1


@pytest.mark.parametrize("offset", [0.0002, 0.002])
def test_a_distinct_nearby_curve_is_left_as_drawn(offset):
    e = _arc_pair(offset)
    g, joined, shared = _engine(e, DEFAULT)
    assert shared == [] and _unchanged(e)


def test_a_shared_curve_is_found_in_world_coordinates_under_a_mirrored_ocs():
    """Edge coordinates are in the hatch's OCS; the proof and the rings use world coordinates (extrusion 0, 0, -1)."""
    e = _arc_pair(0.0)
    e.dxf.extrusion = (0, 0, -1)
    g, joined, shared = _engine(e, DEFAULT)
    assert [(i, j) for i, j, _ in shared] == [(0, 1)]
    assert _holes(joined) == [] and len(polygons_of(joined)) == 1
    assert min(x for r in g["rings"] for x, _ in r) < -19                # mirrored: x runs negative


def test_many_loops_sharing_arcs_are_paired_in_bounded_work():
    """120 strips in a row; each boundary between neighbours is one semicircular arc, drawn by both: 119 shared curves
    found, one part, no hole, in bounded time."""
    import time
    n = 120

    def strip(i):
        def build(ep):
            x0, x1 = 10.0 * i, 10.0 * (i + 1)
            ep.add_line((x0, 0), (x1, 0))
            if i < n - 1:
                ep.add_arc((x1, 5), 5, 270, 450, ccw=True)              # right boundary, bulging right
            else:
                ep.add_line((x1, 0), (x1, 10))
            ep.add_line((x1, 10), (x0, 10))
            if i:
                ep.add_arc((x0, 5), 5, 270, 450, ccw=False)             # left boundary: the previous strip's arc
            else:
                ep.add_line((x0, 10), (x0, 0))
        return build
    e = _hatch([("edge", strip(i), 1) for i in range(n)])
    t = time.perf_counter()
    g, joined, shared = _engine(e, DEFAULT)
    took = time.perf_counter() - t
    assert len(shared) == n - 1 and len(polygons_of(joined)) == 1 and _holes(joined) == []
    assert took < 60, took


def test_a_real_gap_next_to_a_corrected_spline_join_is_kept():
    """The analogue (trimmed splines, shared curves) beside a separate pair of loops enclosing a 0.4 mm courtyard, in
    one hatch: the spline joins are corrected and the courtyard is kept."""
    e = analogue(*MITRA_PHASE)
    for kind, pts, flags in _courtyards([0.0004]):
        e.paths.add_polyline_path([(x + 120, y + 200) for x, y in pts], is_closed=True, flags=flags)
    alone = _hatch(_courtyards([0.0004]))
    for loop in alone.paths:
        loop.vertices = [(x + 120, y + 200, b) for x, y, b in loop.vertices]
    kept = _as_drawn(alone)[0]
    assert len(kept) == 1
    for p in (DEFAULT, FINE):
        g, joined, shared = _engine(e, p)
        assert len(g["trimmed_edges"]) == 2 and len(shared) == 3
        assert _holes(joined) == kept                                   # the courtyard, exactly as drawn


def test_many_adjacent_loops_join_in_bounded_work():
    """400 adjacent loops sharing straight edges: joined into one part; no curve to share."""
    import time
    loops = [("poly", _sq(i, j, 1), 1) for i in range(20) for j in range(20)]
    e = _hatch(loops)
    t = time.perf_counter()
    g, joined, shared = _engine(e, DEFAULT)
    assert len(polygons_of(joined)) == 1 and _holes(joined) == [] and shared == []
    assert time.perf_counter() - t < 30


# ------------------------------------------------------------------ a real export, single and batched
PLATE = "PROPOSED_FIRST_YEAR_WORKING_PLAN"


def _export(tmp_path_factory, name, mode, place):
    """The analogue placed on plate 2 of the synthetic plan (outside the lease, inside the map region) by a whole-metre
    move from `place`, exported."""
    import dataclasses
    from ibm_engine.pipeline import analyse, run
    d = tmp_path_factory.mktemp(name)
    dxf = SYN.make_plan(str(d / "plan.dxf"))
    doc = ezdxf.readfile(dxf)
    h = analogue(place[0] + 950, place[1] - 50)
    copy = h.copy()
    doc.modelspace().add_entity(copy)
    doc.saveas(dxf)
    params = dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.01, batched_combined=False)
    R = run(dxf, d / "out", overlays=False, log=lambda s: None, params=params)
    kmz = next(Path(R["out"]).rglob(f"*{PLATE}.kmz"))
    D, C = analyse(dxf, log=lambda s: None)
    return {"R": R, "kmz": kmz, "D": D, "C": C, "h": copy.dxf.handle, "out": Path(R["out"])}


@pytest.fixture(scope="module", params=["single", "batched"])
def export(request, tmp_path_factory):
    return _export(tmp_path_factory, f"trim_{request.param}", request.param, MITRA_PHASE)


def _rt(ex, kmz=None):
    res = checks.roundtrip(ex["D"], ex["C"], str(kmz or ex["kmz"]), PLATE, DEFAULT)
    return [w for h, _n, w in res["fails"] if h == ex["h"]]


def test_the_exported_hatch_passes_the_round_trip_and_discloses_the_trim(export):
    assert _rt(export) == []
    decisions = (export["out"] / "decisions.json").read_text(encoding="utf-8")
    assert f'{export["h"]} HATCH: 2 spline boundary edge(s) do not end at their loop' in decisions
    item = next(it for it in export["C"].items[PLATE] if it["h"] == export["h"])
    assert len(polygons_of(item["hpoly"])) == 1 and _holes(item["hpoly"]) == []


def _polygon_placemarks(kmz, handle):
    with zipfile.ZipFile(kmz) as z:
        text = z.read("doc.kml").decode("utf-8")
    spans = [m.span() for m in re.finditer(r"<Placemark>.*?</Placemark>", text, flags=re.S)
             if f"DXF handle {handle}," in m.group(0) and "<Polygon>" in m.group(0)]
    return text, spans


def test_corrupted_output_of_the_fixed_hatch_is_still_rejected(export, tmp_path):
    text, spans = _polygon_placemarks(export["kmz"], export["h"])
    assert len(spans) == 1
    a, b = spans[0]
    for name, body in (("missing", text[:a] + text[b:]), ("duplicated", text[:b] + text[a:b] + text[b:])):
        path = tmp_path / f"{name}.kmz"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", body)
        assert _rt(export, path), name


def test_where_the_width_rule_left_a_sliver_the_export_now_passes(tmp_path_factory):
    ex = _export(tmp_path_factory, "trim_wider", "single", WIDER)
    assert _rt(ex) == []
