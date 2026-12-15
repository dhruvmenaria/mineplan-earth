"""Mitra's four hatches at their original CAD positions (Windows review of 10 December 2026, F2).

The sample holds four copies of one hatch shape (the same four boundary paths, the same 26.011415 m²) drawn on four
plans at four positions: BA68 (Surface plan), F5F1 (Fourth year), 1142A and 13CA7. Its handles are the sample's own:
2F, 30, 31 and 32 in that order. The sample is not anonymised: it keeps the drawing's coordinates, which is why it is
not in the repository (*.dxf is ignored). The tests run when MINEPLAN_MITRA_FOUR names
mitra_four_hatches_original_positions.dxf.

What was found:
* As drawn (every edge as stored, every path sampled on its own, as before 10 December), BA68 and F5F1 have no hole in
  either reading; 1142A and 13CA7 have the holes that were reported first.
* With 85c668b, 1142A and 13CA7 had no hole but BA68 and F5F1 had a new hole of 2.0125e-05 m² (perimeter 0.245 m) in
  the reference (fine) reading only: a round-trip failure that the change itself introduced. It lay between paths 0
  and 1 - the two copies of the one shared curve - next to the corner where paths 0, 1 and 2 meet. Path 1 took path
  0's vertices along the shared stretch but kept its own last vertex there; that vertex is on the curve, inside path
  0's last chord, 8.7 micrometres from it. Joined without snapping, the two loops left a 5.34e-07 m² sliver; snapping
  each loop to the 0.5 mm grid on its own moved the three nearly collinear vertices apart and grew it to 2.0125e-05 m².
  The same sliver was there at all four positions; the grid phase decided whether it survived the snap (at 1142A and
  13CA7 it collapsed).
* Now both loops take one sampling of the shared stretch, from the curve, at the finer of their two tolerances, between
  their own end vertices (F1). No vertex of either loop is left inside a chord of the other along the stretch; the
  unsnapped join leaves no sliver above 4e-09 m² (each loop still ends at its own drawn corner, and the drawn corners
  differ by 0.03 to 0.4 mm), and no position, reading or export has a hole.
Nothing is filled, welded or excused: the drawn region has no hole there (the four loops rebuilt from their trimmed
curves join into one polygon), and the checks run unchanged.

Only the original positions and moves by whole metres (which keep the 0.5 mm grid phase) are used here."""
from __future__ import annotations

import dataclasses
import math
import os
import sys
from pathlib import Path

import ezdxf
import pytest
from ezdxf import bbox
from ezdxf.math import Matrix44
from shapely.geometry import Polygon
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import ibm_synth as SYN  # noqa: E402
import trace_hatch_topology as T  # noqa: E402
from ibm_engine import checks  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.util import entity_geoms, hatch_polygon, polygons_of  # noqa: E402

SAMPLE = os.environ.get("MINEPLAN_MITRA_FOUR")
pytestmark = pytest.mark.skipif(not SAMPLE, reason="set MINEPLAN_MITRA_FOUR to the Mitra four-hatch sample "
                                                    "(original positions, not in the repository)")
FINE = T.fine_params()
NAMES = {"2F": "BA68", "30": "F5F1", "31": "1142A", "32": "13CA7"}
HANDLES = list(NAMES)
# As drawn (before 10 December 2026): the holes of the coarse and the reference reading at the original positions, m².
AS_DRAWN = {"2F": ([], []), "30": ([], []), "31": ([4.5875e-05], [3.125e-06]), "32": ([1e-06], [1.1625e-05])}
INTENDED_AREA = 26.011415      # the four loops rebuilt from their trimmed curves, densely sampled, not snapped
WHOLE_METRES = [(0, 0), (-1000, 0), (7, -3), (2000, 500)]


def _hatches(shift=(0, 0)):
    doc = ezdxf.readfile(SAMPLE)
    out = {}
    for e in doc.modelspace().query("HATCH"):
        if shift != (0, 0):
            e.transform(Matrix44.translate(shift[0], shift[1], 0))
        out[e.dxf.handle] = e
    return out


def _holes(g):
    return sorted(round(Polygon(r).area, 9) for q in polygons_of(g) for r in q.interiors)


def _as_drawn(e):
    res = []
    for p in (DEFAULT, FINE):
        _, joined = T.nesting(T.sample(e, p, 1.0, as_drawn=True), T.Frame(0, 0, 1.0))
        res.append(_holes(joined))
    return tuple(res)


def _rings(e, p):
    return entity_geoms(e, p, 1.0)[0][1]


def test_the_sample_holds_the_four_hatches():
    assert sorted(_hatches()) == HANDLES


@pytest.mark.parametrize("handle", HANDLES, ids=[NAMES[h] for h in HANDLES])
def test_the_sample_reproduces_each_hatch_as_drawn(handle):
    assert _as_drawn(_hatches()[handle]) == AS_DRAWN[handle]


@pytest.mark.parametrize("shift", WHOLE_METRES)
@pytest.mark.parametrize("handle", HANDLES, ids=[NAMES[h] for h in HANDLES])
def test_each_reading_is_one_part_without_a_hole(handle, shift):
    e = _hatches(shift)[handle]
    parts = {}
    for name, p in (("coarse", DEFAULT), ("fine", FINE)):
        g = _rings(e, p)
        assert [(i, j) for i, j, _ in g["trimmed_edges"]] == [(0, 2), (1, 0)]
        assert [(i, j) for i, j, _ in g["shared_curves"]] == [(0, 1)]
        joined = hatch_polygon(g["rings"])
        assert len(polygons_of(joined)) == 1 and _holes(joined) == [], name
        assert joined.area == pytest.approx(INTENDED_AREA, abs=0.002)   # within the 0.5 mm grid of the drawn region
        parts[name] = polygons_of(joined)[0]
    assert checks.hausdorff(parts["coarse"], parts["fine"]) <= DEFAULT.roundtrip_hausdorff_m
    assert checks.hole_differences(parts["coarse"], parts["fine"], DEFAULT.roundtrip_hausdorff_m)[:3] == (0, 0, 0)


@pytest.mark.parametrize("handle", HANDLES, ids=[NAMES[h] for h in HANDLES])
def test_the_two_copies_of_the_shared_curve_leave_no_sliver_before_snapping(handle):
    """The sampling itself, before the grid: 85c668b's reference reading left a 5.34e-07 m² sliver between paths 0 and
    1 at every position (the F2 hole once snapped). Now the largest is 3.6e-09 m² (coarse; 5e-11 m² fine), where each
    loop keeps its own drawn corner at the end of the shared stretch."""
    e = _hatches()[handle]
    for p in (DEFAULT, FINE):
        raw = unary_union([Polygon(r).buffer(0) for r in _rings(e, p)["rings"]])
        assert len(polygons_of(raw)) == 1
        assert max([Polygon(r).area for q in polygons_of(raw) for r in q.interiors] + [0.0]) < 1e-8


# ------------------------------------------------------------------ the four hatches exported, single and batched
PLATE = "PROPOSED_FIRST_YEAR_WORKING_PLAN"


@pytest.fixture(scope="module", params=["single", "batched"])
def export(request, tmp_path_factory):
    """The four hatches, each moved by whole metres (keeping its grid phase) onto plate 2 of the synthetic plan, and
    exported."""
    from ibm_engine.pipeline import analyse, run
    d = tmp_path_factory.mktemp(f"mitra_four_{request.param}")
    dxf = SYN.make_plan(str(d / "plan.dxf"))
    doc = ezdxf.readfile(dxf)
    placed = {}
    for k, (h, e) in enumerate(sorted(_hatches().items())):
        b = bbox.extents([e])
        copy = e.copy()
        copy.transform(Matrix44.translate(1050 + 12 * k - math.floor(b.extmin.x), 150 - math.floor(b.extmin.y), 0))
        doc.modelspace().add_entity(copy)
        placed[h] = copy.dxf.handle
    doc.saveas(dxf)
    params = dataclasses.replace(DEFAULT, batched_mode=request.param, batch_mb=0.01, batched_combined=False)
    R = run(dxf, d / "out", overlays=False, log=lambda s: None, params=params)
    kmz = next(Path(R["out"]).rglob(f"*{PLATE}.kmz"))
    D, C = analyse(dxf, log=lambda s: None)
    return {"R": R, "kmz": kmz, "D": D, "C": C, "placed": placed, "out": Path(R["out"])}


@pytest.mark.parametrize("handle", HANDLES, ids=[NAMES[h] for h in HANDLES])
def test_each_exported_hatch_passes_the_round_trip_and_discloses_both_changes(export, handle):
    h = export["placed"][handle]
    res = checks.roundtrip(export["D"], export["C"], str(export["kmz"]), PLATE, DEFAULT)
    assert [w for hh, _n, w in res["fails"] if hh == h] == []
    decisions = (export["out"] / "decisions.json").read_text(encoding="utf-8")
    assert f"{h} HATCH: 2 spline boundary edge(s) do not end at their loop" in decisions
    assert f"{h} HATCH: 1 boundary curve(s) drawn identically by two adjacent boundary paths (paths 1+2;" in decisions
    item = next(it for it in export["C"].items[PLATE] if it["h"] == h)
    assert len(polygons_of(item["hpoly"])) == 1 and _holes(item["hpoly"]) == []
