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
import threading
import types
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


# ------------------------------------------------------------------ what the checks do not cover (review, 3 December)
def test_the_entity_hook_is_used_only_with_a_compatible_ezdxf():
    """The per-entity checks rely on ezdxf internals: they must be active on the installed ezdxf, and refused for a
    loader that no longer looks load_dxf_entities up by name or has another signature."""
    from ezdxf.lldxf import loader
    assert dxf_read.ENTITY_CHECKS and loader.load_dxf_entities is dxf_read._load_dxf_entities
    assert dxf_read._load_dxf_entities.__wrapped__ is dxf_read._ezdxf_load_entities

    def load(entities, doc=None):
        return iter(entities)

    def bind_by_name(sections, doc):
        return list(load_dxf_entities(sections, doc))           # noqa: F821 — looked up by name, as in ezdxf 1.4

    def bind_bound_early(sections, doc, _load=load):
        return list(_load(sections, doc))
    assert dxf_read._entity_hook_supported(types.SimpleNamespace(load_dxf_entities=load,
                                                                 load_and_bind_dxf_content=bind_by_name))
    assert not dxf_read._entity_hook_supported(types.SimpleNamespace(load_dxf_entities=load,
                                                                     load_and_bind_dxf_content=bind_bound_early))
    assert not dxf_read._entity_hook_supported(types.SimpleNamespace(load_dxf_entities=lambda tags: tags,
                                                                     load_and_bind_dxf_content=bind_by_name))
    assert not dxf_read._entity_hook_supported(types.SimpleNamespace(load_and_bind_dxf_content=bind_by_name))


def test_a_cancel_during_ezdxfs_final_set_up_is_raised_after_it(tmp_path, monkeypatch):
    """Not covered by a check: ezdxf's set-up after the entities are built. A cancel requested there is raised by
    the check after the read, and the drawing is not returned."""
    path = _drawing(tmp_path / "d.dxf", n=200)
    state = {"requested": False, "set_up": False}
    finish = EzDrawing._2nd_loading_stage

    def set_up(self):
        state["requested"] = True                     # the user cancels while ezdxf finishes the drawing
        finish(self)
        state["set_up"] = True
    monkeypatch.setattr(EzDrawing, "_2nd_loading_stage", set_up)

    def cancel():
        if state["requested"]:
            raise CancelledError("during the set-up")
    with pytest.raises(CancelledError) as ei:
        dxf_read.readfile(path, cancel=cancel)
    assert dxf_read.is_cancel(ei.value) and state["set_up"]          # the set-up ran to its end first


def test_one_large_entity_is_built_whole_before_a_cancel_is_noticed(tmp_path, monkeypatch):
    """Not covered by a check: the build of one entity. A cancel requested while a polyline of 50,000 vertices is
    built is noticed at the first check after it, never inside it."""
    from ezdxf.entities.lwpolyline import LWPolyline
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for i in range(20):
        msp.add_line((i, 0), (i, 1))
    msp.add_lwpolyline([(i, i % 7) for i in range(50_000)])
    for i in range(20):
        msp.add_line((i, 2), (i, 3))
    path = str(tmp_path / "big.dxf")
    doc.saveas(path)
    monkeypatch.setattr(dxf_read, "EVERY", 1)                         # a check after every entity
    state = {"requested": False, "vertices": None, "built_after": 0}
    load = LWPolyline.load_dxf_attribs

    def loading(self, processor=None):
        state["requested"] = True                     # the user cancels as this entity starts to be built
        attribs = load(self, processor)
        state["vertices"] = len(self.lwpoints)
        return attribs
    monkeypatch.setattr(LWPolyline, "load_dxf_attribs", loading)
    original = dxf_read._ezdxf_load_entities

    def counting(entities, doc=None):
        for e in original(entities, doc):
            state["built_after"] += state["vertices"] is not None
            yield e
    monkeypatch.setattr(dxf_read, "_ezdxf_load_entities", counting)

    def cancel():
        if state["requested"]:
            raise CancelledError("during one entity")
    with pytest.raises(CancelledError):
        dxf_read.readfile(path, cancel=cancel)
    assert state["vertices"] == 50_000 and state["built_after"] == 1  # built whole; stopped before the next one


def test_concurrent_reads_are_unaffected(tmp_path, monkeypatch):
    """The hook belongs to one thread: while one read is held in a cancel check during entity building and then
    cancelled, reads in another thread (ezdxf's own, and this module's with and without a cancel) are unchanged."""
    path = _drawing(tmp_path / "d.dxf", n=500)
    key = lambda d: [(e.dxf.handle, e.dxftype(), e.dxf.layer) for e in d.modelspace()]      # noqa: E731
    expected = key(ezdxf.readfile(path))
    monkeypatch.setattr(dxf_read, "EVERY", 50)
    building = set()
    original = dxf_read._ezdxf_load_entities

    def marking(entities, doc=None):
        building.add(threading.get_ident())
        yield from original(entities, doc)
    monkeypatch.setattr(dxf_read, "_ezdxf_load_entities", marking)
    held, other_done, out = threading.Event(), threading.Event(), {}

    def cancel():
        if threading.get_ident() in building:
            held.set()
            other_done.wait(60)
            raise CancelledError("held, then cancelled")

    def first():
        try:
            dxf_read.readfile(path, cancel=cancel)
        except CancelledError as exc:
            out["first"] = exc

    def second():
        try:
            held.wait(60)
            out["ezdxf"] = key(ezdxf.readfile(path))
            out["plain"] = key(dxf_read.readfile(path))
            out["checked"] = key(dxf_read.readfile(path, cancel=lambda: None))
            out["held_meanwhile"] = not other_done.is_set() and "first" not in out
        finally:
            other_done.set()
    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(120)
    assert held.is_set() and out["held_meanwhile"] and dxf_read.is_cancel(out["first"])
    assert out["ezdxf"] == out["plain"] == out["checked"] == expected
    assert getattr(dxf_read._local, "hook", None) is None             # nothing left behind in this thread
