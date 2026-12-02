"""A closed polyline whose closed form has fewer than 4 positions (2 vertices: A -> B -> A) encloses no area. Seen on
the real 1.75 GB drawing (handle 34CE73F): it was extracted as a 3-point "ring", silently dropped by the placemark
builder (conservation: lost) and would make Polygon() raise in the in-memory classifier. It must be drawn as the line
CAD shows, reach its plate KMZ and keep conservation intact, in single-pass and in tiled batched mode."""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import ezdxf
import pytest
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402
from ibm_engine.util import entity_geoms  # noqa: E402


def test_closed_two_vertex_polyline_is_a_line():
    d = ezdxf.new("R2013")
    m = d.modelspace()
    two = m.add_lwpolyline([(0, 0), (10, 2)], close=True)
    three = m.add_lwpolyline([(0, 0), (10, 2), (5, 8)], close=True)
    assert entity_geoms(two) == [("line", [(0.0, 0.0), (10.0, 2.0), (0.0, 0.0)])]
    kinds = [k for k, _ in entity_geoms(three)]
    assert kinds == ["ring"]


def _plan_with_degenerate(tmp_path):
    dxf = SYN.make_plan(str(tmp_path / "deg.dxf"))
    doc = ezdxf.readfile(dxf)
    cx, cy = Polygon(SYN.LEASE).centroid.coords[0]
    hs = []
    for i in range(3):
        e = doc.modelspace().add_lwpolyline([(i * 900.0 + cx + 12, cy + 7), (i * 900.0 + cx + 26, cy + 10)], close=True,
                                            dxfattribs={"color": 108})
        hs.append(e.dxf.handle)
    doc.saveas(dxf)
    return dxf, hs


@pytest.mark.parametrize("mode", ["single", "tiled"])
def test_degenerate_ring_reaches_kmz(tmp_path, mode):
    dxf, hs = _plan_with_degenerate(tmp_path)
    kw = {"batched_mode": "single"} if mode == "single" else {"batched_mode": "batched", "batch_mb": 0.05, "plate_store": True,
                                                                "tile_extraction": True, "tile_mb": 0.0001}
    R = run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **kw), log=lambda s: None, overlays=False)
    trace = (Path(R["out"]) / "traceability.csv").read_text(encoding="utf-8")
    lost = R.get("checks8", {}).get("conservation", {})
    for h in hs:
        assert f",{h}," in trace
        for pk, c in lost.items():
            if pk != "_ledger":
                assert h not in c["lost"], (pk, c["lost"])
    assert not any("Conservation check failed" in i["what"] for i in R.get("issues", [])), \
        [i["what"] for i in R.get("issues", []) if i["flag"] == "🔴"]


def test_batched_mine_name_falls_back_to_the_input_file(tmp_path):
    """Without an M.L. number the KMZ names use the input file's name, also in batched mode (where the global
    analysis reads a subset called skeleton.dxf) — the 1.75 GB drawing's KMZs were named skeleton_*.kmz."""
    dxf = SYN.make_plan(str(tmp_path / "My Mine Plan.dxf"), ml="")
    doc = ezdxf.readfile(dxf)
    for t in doc.modelspace().query("TEXT MTEXT"):
        s = t.dxf.text if t.dxftype() == "TEXT" else t.text
        if "M.L" in s.upper():
            t.destroy() if hasattr(t, "destroy") else doc.modelspace().delete_entity(t)
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.05),
            log=lambda s: None, overlays=False)
    names = [p.name for p in Path(R["out"]).rglob("*.kmz") if "batches" not in p.parts]
    assert names and all(n.startswith("My_Mine_Plan_") for n in names), names
