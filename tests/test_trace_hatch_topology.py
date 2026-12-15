"""tools/trace_hatch_topology.py records a hatch's paths, sampling, repair, nesting and output stage by stage, without
changing the drawing (Mitra handles 1142A and 13CA7, validation of 7 December 2026). Its stages must agree with the
engine's own extraction and hatch_polygon, or the record would describe something the engine never did."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import ibm_synth as SYN  # noqa: E402
import trace_hatch_topology as T  # noqa: E402


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    """A mineral-reject hatch with an outer path, a valid island, an island with an arc, and a self-crossing path."""
    d = tmp_path_factory.mktemp("trace")
    dxf = SYN.make_plan(str(d / "plan.dxf"))
    doc = ezdxf.readfile(dxf)
    ox = 900.0
    h = doc.modelspace().add_hatch(color=5)
    h.set_pattern_fill("AR-B88", color=5, scale=0.02)
    h.paths.add_polyline_path([(ox + 130, 20), (ox + 190, 20), (ox + 190, 60), (ox + 130, 60)], is_closed=True, flags=1)
    h.paths.add_polyline_path([(ox + 135, 25), (ox + 145, 25), (ox + 145, 35), (ox + 135, 35)], is_closed=True, flags=16)
    ep = h.paths.add_edge_path(flags=16)
    ep.add_line((ox + 150, 25), (ox + 160, 25))
    ep.add_arc((ox + 160, 30), 5, 270, 450)
    ep.add_line((ox + 160, 35), (ox + 150, 35))
    ep.add_line((ox + 150, 35), (ox + 150, 25))
    h.paths.add_polyline_path([(ox + 170, 40), (ox + 180, 50), (ox + 180, 40), (ox + 170, 50)], is_closed=True, flags=16)
    doc.saveas(dxf)
    return Path(dxf), h.dxf.handle


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def export(drawing, tmp_path_factory):
    from ibm_engine.pipeline import run
    dxf, _ = drawing
    copy = tmp_path_factory.mktemp("trace_export") / "plan.dxf"
    copy.write_bytes(dxf.read_bytes())
    return Path(run(str(copy), copy.parent / "out", overlays=False, log=lambda s: None)["out"])


def test_the_record_follows_the_engine_and_leaves_the_drawing_unchanged(drawing, export, tmp_path):
    dxf, handle = drawing
    before = _sha(dxf)
    assert T.main([str(dxf), handle, "--out", str(tmp_path / "t"), "--analyse", "--sample-dxf", "--kmz", str(export)]) == 0
    assert _sha(dxf) == before
    rec = json.loads((tmp_path / "t" / "hatch_topology.json").read_text(encoding="utf-8"))["hatches"][0]
    assert [p["kind"] for p in rec["paths"]] == ["PolylinePath", "PolylinePath", "EdgePath", "PolylinePath"]
    assert rec["paths"][2]["edge_kinds"] == {"ArcEdge": 1, "LineEdge": 3}
    for stage in ("coarse", "fine"):
        s = rec[stage]
        assert s["matches_engine_extraction"] and s["matches_hatch_polygon"], stage
        crossing = s["rings"][3]
        assert crossing["valid"] is False and "Self-intersection" in crossing["why"]
        assert crossing["at"] == pytest.approx([45.0, 25.0], abs=1e-6)          # relative to the hatch, in metres
        assert [x["action"] for x in s["nesting"]][0] == "started a part"
        assert len(s["parts"]) == 1 and len(s["parts"][0]["holes"]) == 3
    assert rec["coarse_vs_fine"]["parts_coarse"] == rec["coarse_vs_fine"]["parts_fine"] == 1
    w = rec["written"]
    assert w["feature"] and w["degenerate_parts"] == 0
    assert len(w["placemarks"]) == 1 and w["placemarks"][0]["written_parts"][0]["holes_missing"] == 0
    assert rec["roundtrip_kmz"].endswith("PROPOSED_FIRST_YEAR_WORKING_PLAN.kmz") and rec["roundtrip_findings"] == []
    positions = []

    def walk(x):
        if isinstance(x, dict):
            positions.extend(v for k, v in x.items() if k == "at" and v is not None)
            [walk(v) for v in x.values()]
        elif isinstance(x, list):
            [walk(v) for v in x]
    walk(rec)
    assert positions and all(-1 <= c <= 61 for p in positions for c in p)     # relative to the hatch: no drawing position


def test_the_sample_drawing_reproduces_the_same_topology_at_the_origin(drawing, tmp_path):
    dxf, handle = drawing
    T.main([str(dxf), handle, "--out", str(tmp_path / "a"), "--sample-dxf"])
    sample = tmp_path / "a" / "hatch_topology_sample.dxf"
    doc = ezdxf.readfile(str(sample))
    hatches = list(doc.modelspace().query("HATCH"))
    assert len(hatches) == 1
    T.main([str(sample), hatches[0].dxf.handle, "--out", str(tmp_path / "b")])
    a = json.loads((tmp_path / "a" / "hatch_topology.json").read_text(encoding="utf-8"))["hatches"][0]
    b = json.loads((tmp_path / "b" / "hatch_topology.json").read_text(encoding="utf-8"))["hatches"][0]
    for stage in ("coarse", "fine"):
        assert [len(p["holes"]) for p in a[stage]["parts"]] == [len(p["holes"]) for p in b[stage]["parts"]]
        assert [p["area_m2"] for p in a[stage]["parts"]] == pytest.approx([p["area_m2"] for p in b[stage]["parts"]])
        assert sorted(h["area_m2"] for p in a[stage]["parts"] for h in p["holes"]) == \
               pytest.approx(sorted(h["area_m2"] for p in b[stage]["parts"] for h in p["holes"]))
        assert [r.get("valid") for r in a[stage]["rings"]] == [r.get("valid") for r in b[stage]["rings"]]


def test_kmz_files_come_from_files_folders_and_patterns(export):
    kmzs = sorted(export.rglob("*.kmz"))
    assert len(kmzs) >= 2
    assert T.kmz_files([str(export)]) == kmzs
    assert T.kmz_files([str(export / "**" / "*.kmz")]) == kmzs
    assert T.kmz_files([str(kmzs[0])]) == [kmzs[0]]


def test_an_unknown_handle_is_reported_not_guessed(drawing, tmp_path):
    dxf, _ = drawing
    T.main([str(dxf), "FFFFFF", "--out", str(tmp_path / "x")])
    rec = json.loads((tmp_path / "x" / "hatch_topology.json").read_text(encoding="utf-8"))["hatches"][0]
    assert rec == {"handle": "FFFFFF", "error": "no HATCH with this handle in the drawing"}


def test_the_output_folder_is_never_the_drawing_folder(drawing):
    dxf, handle = drawing
    with pytest.raises(SystemExit):
        T.main([str(dxf), handle, "--out", str(dxf.parent)])
