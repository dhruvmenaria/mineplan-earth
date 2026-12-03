"""A cancel is noticed while a drawing is being read, not only after it (handoff of 3 December 2026: cancellable reads).

ezdxf reads a whole drawing without returning, so a cancel waited for the read to finish: about 5 s for a 28 MB
drawing, about 30 s for a 150 MB one, several seconds per tile of a large drawing. dxf_read checks the cancel before
each chunk of the file and while entities are built. These tests request the cancel the moment a read starts and
check that ezdxf never finishes it, in the engine (single pass and batched), the converter and the reader itself.
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import ezdxf
import ezdxf.filemanagement
import pytest
from ezdxf.document import Drawing as EzDrawing

import converter
import dxf_read

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import preflight  # noqa: E402
from ibm_engine.source import EngineError  # noqa: E402


class CancelledError(Exception):
    pass


@pytest.fixture
def reads(monkeypatch):
    """Records when a read starts (ezdxf's file info is the first thing read) and when ezdxf finishes one."""
    state = {"started": 0, "finished": 0, "on_start": None}
    info = ezdxf.filemanagement.dxf_file_info

    def started(path):
        state["started"] += 1
        if state["on_start"]:
            state["on_start"]()
        return info(path)
    finish = EzDrawing._2nd_loading_stage

    def finished(self):
        state["finished"] += 1
        return finish(self)
    monkeypatch.setattr(ezdxf.filemanagement, "dxf_file_info", started)
    monkeypatch.setattr(EzDrawing, "_2nd_loading_stage", finished)
    monkeypatch.setattr(dxf_read, "CHUNK", 4096)           # small test drawings: several chunks
    monkeypatch.setattr(dxf_read, "EVERY", 50)
    return state


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    return SYN.make_plan(str(tmp_path_factory.mktemp("cr") / "plan.dxf"))


def _drawing(path, n=3000):
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for i in range(n):
        msp.add_line((i, 0), (i, 10), dxfattribs={"layer": f"L{i % 7}"})
        msp.add_text(f"T{i}", dxfattribs={"insert": (i, 5)})
    doc.saveas(path)
    return str(path)


def _cancel_when_reading(reads):
    def cancel():
        if reads["started"]:
            raise CancelledError("cancelled by the user")
    return cancel


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_engine_preflight_stops_while_the_drawing_is_read(plan, tmp_path, reads, mode):
    prm = dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.001)
    with pytest.raises(CancelledError) as ei:                 # the cancel itself, not "the file cannot be read"
        preflight(plan, tmp_path / "o", params=prm, cancel=_cancel_when_reading(reads), log=lambda s: None)
    assert reads["started"] >= 1 and reads["finished"] == 0, reads
    meta = json.loads((Path(ei.value.preflight_dir) / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "cancelled"


def test_engine_cancel_is_not_taken_for_a_damaged_file(plan, reads, monkeypatch):
    """The engine falls back to ezdxf's recovery when a read fails; a cancel must not start a recovery read."""
    from ibm_engine.source import Drawing
    from ezdxf import recover
    monkeypatch.setattr(recover, "read", lambda *a, **k: pytest.fail("recovery started after a cancel"))
    D = Drawing(plan, {}, None, DEFAULT, log=lambda s: None)
    D.cancel_cb = _cancel_when_reading(reads)
    with pytest.raises(CancelledError):
        D.read()
    assert reads["finished"] == 0


def test_converter_stops_while_the_drawing_is_read(tmp_path, reads):
    demo = converter.create_demo(tmp_path / "inputs")
    token = converter.cad.CancellationToken()
    reads["on_start"] = token.cancel
    opts = converter.Options(str(demo), source_crs="EPSG:32643", location_confirmed=True)
    with pytest.raises(converter.cad.CancelledError):         # not ConversionError("Failed to read DXF")
        converter.convert(opts, tmp_path / "out.kml", cancel=token)
    assert reads["started"] >= 1 and reads["finished"] == 0, reads
    assert not (tmp_path / "out.kml").exists()


def test_reader_reads_what_ezdxf_reads(tmp_path):
    path = _drawing(tmp_path / "d.dxf")
    a, b = ezdxf.readfile(path), dxf_read.readfile(path, cancel=lambda: None)
    assert [(e.dxf.handle, e.dxftype(), e.dxf.layer) for e in a.modelspace()] == \
           [(e.dxf.handle, e.dxftype(), e.dxf.layer) for e in b.modelspace()]
    assert a.encoding == b.encoding and a.dxfversion == b.dxfversion and b.filename == path
    rb, auditor = dxf_read.recover_readfile(path, cancel=lambda: None)
    assert len(rb.modelspace()) == len(a.modelspace()) and auditor is not None


@pytest.mark.parametrize("stage, after", [("reading the text", 2), ("building entities", None)])
def test_reader_stops_in_either_stage(tmp_path, reads, monkeypatch, stage, after):
    path = _drawing(tmp_path / "d.dxf")
    built = {"n": 0}
    original = dxf_read._ezdxf_load_entities

    def counting(entities, doc=None):
        for e in original(entities, doc):
            built["n"] += 1
            yield e
    monkeypatch.setattr(dxf_read, "_ezdxf_load_entities", counting)
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        if (after is not None and calls["n"] > after) or (after is None and built["n"] > 100):
            raise CancelledError(stage)
    with pytest.raises(CancelledError) as ei:
        dxf_read.readfile(path, cancel=cancel)
    assert dxf_read.is_cancel(ei.value) and reads["finished"] == 0
    assert (built["n"] == 0) if after is not None else (100 < built["n"] < 6000)


def test_reader_reports_progress_and_leaves_other_reads_alone(tmp_path, monkeypatch):
    path = _drawing(tmp_path / "d.dxf")
    monkeypatch.setattr(dxf_read, "PROGRESS_S", 0.0)
    monkeypatch.setattr(dxf_read, "CHUNK", 4096)
    seen = []
    dxf_read.readfile(path, progress=seen.append)
    assert any("MB" in s and "%" in s for s in seen) and any("building entities" in s for s in seen)
    assert len(ezdxf.readfile(path).modelspace()) == 6000        # ezdxf's own reader: no hook, nothing raised


def test_a_damaged_file_still_goes_to_recovery(tmp_path):
    """Non-cancel failures are unchanged: the engine still falls back to ezdxf's recovery, and says so."""
    from ibm_engine.source import Drawing
    bad = tmp_path / "bad.dxf"
    bad.write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\nnot a number\n", encoding="ascii")
    D = Drawing(str(bad), {}, None, DEFAULT, log=lambda s: None)
    D.cancel_cb = lambda: None
    try:
        D.read()
    except EngineError:
        return                                                 # recovery could not read it either: a clear message
    assert any(d["case"] == 22 for d in D.decisions), D.decisions      # recovered, and the decision log says so
