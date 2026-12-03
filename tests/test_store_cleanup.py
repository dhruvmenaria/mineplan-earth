"""Plate-store lifetime on failure and cancellation (independent review 2 December 2026, cancel_tiled_probe.py).

A store opened before an error or a cancellation must still be closed and its SQLite file, the store folder and
batch_work removed: during tile loading, classification, the two-way checks and output writing, in batched tiled
mode and in single-pass store mode. Every PlateStore the engine opens is tracked."""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine import pipeline  # noqa: E402
from ibm_engine import plate_store as PS  # noqa: E402
from ibm_engine.classify import Classifier  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.source import Cancelled  # noqa: E402

TILED = dict(batched_mode="batched", batched_combined=False, batch_mb=0.05, plate_store=True, tile_extraction=True, tile_mb=0.001)
SINGLE = dict(batched_mode="single", plate_store=True)


class Boom(RuntimeError):
    pass


@pytest.fixture
def tracked(monkeypatch):
    """Every PlateStore opened by the engine, and every mineplan-plates-* temporary folder."""
    stores, dirs = [], []
    real_init = PS.PlateStore.__init__

    def init(self, *a, **k):
        real_init(self, *a, **k)
        stores.append(self)
    monkeypatch.setattr(PS.PlateStore, "__init__", init)
    real_mkdtemp = tempfile.mkdtemp

    def mkdtemp(*a, **k):
        d = real_mkdtemp(*a, **k)
        if "mineplan-plates-" in d:
            dirs.append(d)
        return d
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    return stores, dirs


def _assert_released(stores, dirs, out):
    assert stores, "the injected failure must come after a plate store was opened"
    for S in stores:
        assert S.db is None, f"connection still open: {S.path}"
        assert not Path(S.path).exists(), f"store file left behind: {S.path}"
    for d in dirs:
        assert not Path(d).exists(), f"store folder left behind: {d}"
    jobs = list((Path(out) / "jobs").iterdir())
    assert len(jobs) == 1
    assert not (jobs[0] / "batch_work").exists(), "batch_work left behind"
    return json.loads((jobs[0] / "job.json").read_text(encoding="utf-8"))


def _inject(monkeypatch, where, exc):
    """Raise exc at one stage, after a store exists."""
    if where == "tile":
        real = Classifier.add_prebuilt

        def add_prebuilt(self, *a, **k):
            real(self, *a, **k)
            raise exc
        monkeypatch.setattr(Classifier, "add_prebuilt", add_prebuilt)
    elif where == "classify":
        def classify_labels(self, *a, **k):
            raise exc
        monkeypatch.setattr(Classifier, "classify_labels", classify_labels)
    elif where == "checks":
        def roundtrip(*a, **k):
            raise exc
        monkeypatch.setattr(pipeline, "roundtrip", roundtrip)
    elif where == "writing":
        def write_traceability(*a, **k):
            raise exc
        monkeypatch.setattr(pipeline, "write_traceability", write_traceability)


@pytest.mark.parametrize("where", ["tile", "classify", "checks", "writing"])
@pytest.mark.parametrize("kind", ["cancel", "error"])
def test_tiled_store_released(tmp_path, monkeypatch, tracked, where, kind):
    dxf = SYN.make_large_plan(str(tmp_path / "s.dxf"), contours_per_plate=10)
    exc = Cancelled("cancelled by the test") if kind == "cancel" else Boom("injected failure")
    _inject(monkeypatch, where, exc)
    with pytest.raises((Cancelled, Boom)):
        pipeline.run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **TILED), overlays=False, log=lambda s: None)
    meta = _assert_released(*tracked, tmp_path / "out")
    assert meta["status"] == ("cancelled" if kind == "cancel" else "failed")
    assert "cleanup_left" not in meta


def test_tiled_cancel_through_the_cancel_callback(tmp_path, monkeypatch, tracked):
    """The real cancellation path: the job's cancel callable raises at the next check (between tiles)."""
    dxf = SYN.make_large_plan(str(tmp_path / "c.dxf"), contours_per_plate=10)
    flag = {"stop": False}
    real = Classifier.add_prebuilt

    def add_prebuilt(self, *a, **k):
        real(self, *a, **k)
        flag["stop"] = True
    monkeypatch.setattr(Classifier, "add_prebuilt", add_prebuilt)

    def cancel():
        if flag["stop"]:
            raise Cancelled("cancelled by the user")
    with pytest.raises(Cancelled):
        pipeline.run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **TILED), overlays=False, log=lambda s: None,
                     cancel=cancel)
    assert _assert_released(*tracked, tmp_path / "out")["status"] == "cancelled"


@pytest.mark.parametrize("where", ["classify", "checks", "writing"])
def test_single_pass_store_released(tmp_path, monkeypatch, tracked, where):
    """Single pass: analyse() opens the stores inside classification; a failure there must not leak them."""
    dxf = SYN.make_plan(str(tmp_path / "p.dxf"))
    _inject(monkeypatch, where, Boom("injected failure"))
    with pytest.raises(Boom):
        pipeline.run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **SINGLE), overlays=False, log=lambda s: None)
    _assert_released(*tracked, tmp_path / "out")


def test_analyse_failure_releases_store(tmp_path, monkeypatch, tracked):
    """analyse() is also called directly (preflight, GUI preview)."""
    dxf = SYN.make_plan(str(tmp_path / "a.dxf"))
    _inject(monkeypatch, "classify", Boom("injected failure"))
    with pytest.raises(Boom):
        pipeline.analyse(dxf, params=dataclasses.replace(DEFAULT, plate_store=True), log=lambda s: None)
    stores, dirs = tracked
    assert stores and all(S.db is None and not Path(S.path).exists() for S in stores)
    assert not any(Path(d).exists() for d in dirs)


def test_close_is_idempotent_and_reports_locked_files(tmp_path, monkeypatch):
    """A file that cannot be removed is returned (and reported by the caller), never silently ignored."""
    import os
    C = Classifier.__new__(Classifier)
    C.stores, C._own_dir, C.store_dir = {}, None, str(tmp_path)
    C.P = dataclasses.replace(DEFAULT, plate_store=True)
    S = C.stores["p"] = PS.PlateStore(tmp_path / "x.sqlite")
    S.freeze()
    real_remove = os.remove

    def locked(path):
        if str(path).endswith("x.sqlite"):
            raise PermissionError("in use")
        return real_remove(path)
    monkeypatch.setattr(os, "remove", locked)
    assert C.close() == [S.path]                     # connection closed, locked file reported
    assert S.db is None
    monkeypatch.setattr(os, "remove", real_remove)
    assert C.close() == [] and not Path(S.path).exists()   # a second close finishes the cleanup
