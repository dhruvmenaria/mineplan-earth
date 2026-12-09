"""Two ways a hatch's topology changes below a millimetre, reproduced in small synthetic cases before any conversion
change (Mitra handles 1142A and 13CA7, Windows reviews of 7 December 2026: tiny holes that differ between the export
and the reference reading, or that are missing from the written polygon).

1. The writer merges consecutive positions closer than vertex_dedup_m (2 mm). A hole whose positions all lie within
   that distance leaves no ring and is left out. It used to be left out silently; it is now recorded with its handle
   and size, and still reported red. The geometry written is unchanged.
2. hatch_polygon repairs each boundary path and snaps it to a 0.5 mm grid before nesting. Where an island path touches
   itself, or narrows below the grid, the snap cuts it into fragments, and each fragment becomes a hole. The fragments
   depend on how the curves were sampled, so the export (coarse) and the reference (fine) hold different tiny holes.
   Nothing here changes that: the tests require it to be reported, not cleared.

These are synthetic geometry, not survey data. They say which mechanism to look for in the real paths; they do not
say that Mitra's holes are artefacts, nor that its findings may be cleared."""
from __future__ import annotations

import json
import math
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import ezdxf
import pytest
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import ibm_synth as SYN  # noqa: E402
import trace_hatch_topology as T  # noqa: E402
from ibm_engine import checks  # noqa: E402
from ibm_engine.kml import KMLWriter  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import analyse, run  # noqa: E402
from ibm_engine.util import entity_geoms, hatch_polygon, polygons_of  # noqa: E402

PLATE = "PROPOSED_FIRST_YEAR_WORKING_PLAN"
OX = 900.0
TINY = (OX + 190.0, 180.0)                   # corner of the 1.5 mm island (map region, outside the lease)
NECK = (OX + 20.0, 165.0 + 10.0)             # where the crescent island touches itself
HALF_CELL = 0.0005 ** 2 / 2                  # area quantum of a polygon on the 0.5 mm grid (Pick's theorem)


# ------------------------------------------------------------------ 1. the writer's vertex merge
def _writer():
    D = SimpleNamespace(params=DEFAULT, unit_to_m=1.0, unit_to_m_inv=1.0,
                        to_lonlat=lambda pk, pts: [(77.0 + x / 111320.0, 25.0 + y / 110574.0) for x, y in pts],
                        decide=lambda *a, **k: None)
    return KMLWriter(D, DEFAULT)


def _square(x, y, side):
    return [(x, y), (x + side, y), (x + side, y + side), (x, y + side), (x, y)]


@pytest.mark.parametrize("side, written", [(0.001, False), (0.0019, False), (0.0021, True), (0.01, True)])
def test_a_hole_within_the_vertex_merge_is_left_out_and_recorded(side, written):
    W = _writer()
    pm = {"geom": ("Polygon", _square(0, 0, 20), [_square(10, 10, side)]), "plate": "p", "handles": ["AB12"],
          "name": "t", "style": ("poly", (1, 2, 3))}
    xml, _ = W.geom_xml(pm)
    assert ("innerBoundaryIs" in xml) is written                      # the written geometry is unchanged
    if written:
        assert W.holes_merged == []
    else:
        assert len(W.holes_merged) == 1
        handles, name, n, area = W.holes_merged[0]
        assert handles == ["AB12"] and n == 1 and area == pytest.approx(side * side)


# ------------------------------------------------------------------ a real export with both cases
def _crescent(h, cx, cy, R=10.0, r=9.7):
    """An island traced along an outer arc and back along an inner arc that touches it at (cx, cy + R)."""
    a0, a1 = 20.0, 160.0
    ci = cy + (R - r)
    ep = h.paths.add_edge_path(flags=16)
    ep.add_arc((cx, cy), R, a0, a1, ccw=True)
    ep.add_line((cx + R * math.cos(math.radians(a1)), cy + R * math.sin(math.radians(a1))),
                (cx + r * math.cos(math.radians(a1)), ci + r * math.sin(math.radians(a1))))
    ep.add_arc((cx, ci), r, a0, a1, ccw=False)
    ep.add_line((cx + r * math.cos(math.radians(a0)), ci + r * math.sin(math.radians(a0))),
                (cx + R * math.cos(math.radians(a0)), cy + R * math.sin(math.radians(a0))))


@pytest.fixture(scope="module")
def export(tmp_path_factory):
    d = tmp_path_factory.mktemp("slivers")
    dxf = SYN.make_plan(str(d / "plan.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    tiny = msp.add_hatch(color=5)
    tiny.set_pattern_fill("AR-B88", color=5, scale=0.02)
    tiny.paths.add_polyline_path(_square(OX + 180, 170, 20)[:-1], is_closed=True, flags=1)
    tiny.paths.add_polyline_path(_square(TINY[0], TINY[1], 0.0015)[:-1], is_closed=True, flags=16)
    neck = msp.add_hatch(color=5)
    neck.set_pattern_fill("AR-B88", color=5, scale=0.02)
    neck.paths.add_polyline_path(_square(OX + 5, 155, 30)[:-1], is_closed=True, flags=1)
    _crescent(neck, OX + 20.0, 165.0)
    doc.saveas(dxf)
    R = run(dxf, d / "out", overlays=False, log=lambda s: None)
    kmz = next(Path(R["out"]).rglob(f"*{PLATE}.kmz"))
    D, C = analyse(dxf, log=lambda s: None)
    return {"dxf": Path(dxf), "R": R, "kmz": kmz, "D": D, "C": C, "tiny": tiny.dxf.handle, "neck": neck.dxf.handle,
            "doc": doc}


def _placemarks(kmz, handle):
    with zipfile.ZipFile(kmz) as z:
        text = z.read("doc.kml").decode("utf-8")
    return [m.group(0) for m in re.finditer(r"<Placemark>.*?</Placemark>", text, flags=re.S)
            if f"DXF handle {handle}," in m.group(0) and "<Polygon>" in m.group(0)]


def _roundtrip(ex, handle):
    res = checks.roundtrip(ex["D"], ex["C"], str(ex["kmz"]), PLATE, DEFAULT)
    return [w for h, _n, w in res["fails"] if h == handle]


def _issues(ex, handle):
    return [i for i in ex["R"]["issues"] if handle in i.get("detail", "")]


def test_the_tiny_island_is_read_as_a_hole_but_left_out_by_the_writer(export):
    ex = export
    item = next(it for it in ex["C"].items[PLATE] if it["h"] == ex["tiny"])
    assert [len(q.interiors) for q in polygons_of(item["hpoly"])] == [1]       # classification keeps the island
    pms = _placemarks(ex["kmz"], ex["tiny"])
    assert len(pms) == 1 and "innerBoundaryIs" not in pms[0]                  # the writer leaves it out (unchanged)
    merged = ex["R"]["kmz"][PLATE]["holes_merged"]
    assert [(h, n) for h, _name, n, _a in merged if ex["tiny"] in h] == [([ex["tiny"]], 1)]


def test_the_left_out_hole_is_reported_red_and_not_cleared(export):
    ex = export
    assert _roundtrip(ex, ex["tiny"]) == ["1 hole(s) of the source not written"]
    issues = _issues(ex, ex["tiny"])
    kinds = {(i["flag"], i["what"]) for i in issues}
    assert ("🔴", "Hole smaller than the writer's vertex-merge tolerance not written (no ring left to write)") in kinds
    assert ("🔴", "Round-trip check failed (KMZ geometry differs from the DXF)") in kinds
    assert ex["R"]["verdict"] == "RED"


def test_a_self_touching_island_is_cut_into_fragments_that_depend_on_sampling(export):
    e = export["doc"].entitydb[export["neck"]]
    holes = {}
    for name, p in (("coarse", DEFAULT), ("fine", T.fine_params())):
        g = hatch_polygon(entity_geoms(e, p, 1.0)[0][1]["rings"])
        tiny = [Polygon(r) for q in polygons_of(g) for r in q.interiors if Polygon(r).area < 1e-3]
        assert tiny, name
        for h in tiny:                                   # grid fragments, at the place the island touches itself
            assert h.area / HALF_CELL == pytest.approx(round(h.area / HALF_CELL), abs=1e-6)
            assert math.dist(h.centroid.coords[0], NECK) < 2.0
        holes[name] = sorted(round(h.area, 9) for h in tiny)
    assert holes["coarse"] != holes["fine"]              # different fragments from the two readings


def test_the_fragments_are_reported_by_the_round_trip_not_cleared(export):
    """Here the coarse fragments are thinner than the 8-decimal output grid, so the written polygon is rewritten on that
    grid (decision 26, disclosed) and, by the existing policy, its read-back findings are shown for review. Mitra's two
    findings are red, so their polygons were not rewritten that way: the same mechanism with fragments that survive
    rounding, or the writer's vertex merge (case 1). Either way the difference is reported, never passed."""
    ex = export
    fails = _roundtrip(ex, ex["neck"])
    assert any(re.match(r"\d+ hole\(s\) of the source not written", f) for f in fails), fails
    assert any(re.match(r"\d+ hole\(s\) moved or changed", f) for f in fails), fails
    rewritten = [d for d in ex["D"].decisions if d["case"] == 26 and d.get("handle") == ex["neck"]] or \
        [i for i in ex["R"]["issues"] if i["what"].startswith("Written polygon differs") and ex["neck"] in i["detail"]]
    assert rewritten
    shown = [i for i in _issues(ex, ex["neck"]) if "hole(s)" in i["detail"]]
    assert shown and all(i["flag"] in ("🔴", "🟡") for i in shown)


def test_the_trace_names_the_fragmenting_path_and_the_left_out_hole(export, tmp_path):
    ex = export
    assert T.main([str(ex["dxf"]), ex["tiny"], ex["neck"], "--out", str(tmp_path / "t"), "--analyse",
                   "--kmz", str(ex["kmz"])]) == 0
    tiny, neck = json.loads((tmp_path / "t" / "hatch_topology.json").read_text(encoding="utf-8"))["hatches"]
    w = tiny["written"]
    assert [h["left_out_by_writer"] for p in w["classified_parts"] for h in p["holes"]] == [True]
    assert sum(pm["holes_left_out_by_vertex_merge"] for pm in w["placemarks"]) == 1
    assert tiny["roundtrip_findings"] == ["1 hole(s) of the source not written"]
    for stage in ("coarse", "fine"):
        island = neck[stage]["rings"][1]
        assert island["grid_split_pieces"] > 0                           # the grid cut the island path
        small = [h for p in neck[stage]["parts"] for h in p["holes"] if h["area_m2"] < 1e-3]
        assert small and all(h["from_path"] == 1 for h in small)         # every tiny hole is a piece of path 1
