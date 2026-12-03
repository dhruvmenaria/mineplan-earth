"""Job / publication sequences: every run has its own directory; CURRENT.json moves only after a fully
checked, published success; nothing the user owns is deleted."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ibm_synth as S  # noqa: E402
from ibm_engine import pipeline  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402

QUIET = dict(log=lambda s: None, overlays=False)


def _cur(root):
    p = root / "CURRENT.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _job(root, job_id):
    return json.loads((root / "jobs" / job_id / "job.json").read_text(encoding="utf-8"))


def _latest(root):
    return json.loads((root / "LATEST_ATTEMPT.json").read_text(encoding="utf-8"))


@pytest.fixture
def plan(tmp_path):
    return S.make_plan(str(tmp_path / "plan.dxf"))


def test_fresh_success(tmp_path, plan):
    root = tmp_path / "out"
    (root).mkdir()
    (root / "my_notes.txt").write_text("user file", encoding="utf-8")          # never touched
    R = run(plan, root, **QUIET)
    cur = _cur(root)
    assert cur["job_id"] == R["job_id"] and (root / cur["path"] / "QA_REPORT.md").exists()
    j = _job(root, R["job_id"])
    assert j["status"] == "succeeded" and j["source_sha256"] and j["config_sha256"]
    assert _latest(root)["status"] == "succeeded"
    assert not (root / "jobs" / R["job_id"] / "staging").exists()
    assert (root / "my_notes.txt").read_text(encoding="utf-8") == "user file"
    m = json.loads((Path(R["out"]) / "run_manifest.json").read_text(encoding="utf-8"))
    assert m["statuses"]["files"]["complete"] and m["config_sha256"] == j["config_sha256"]


def test_fresh_failure(tmp_path, plan, monkeypatch):
    root = tmp_path / "out"
    monkeypatch.setattr(pipeline, "finalize", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated crash in the reports")))
    with pytest.raises(RuntimeError) as ei:
        run(plan, root, **QUIET)
    job = Path(ei.value.job_dir)
    assert _cur(root) is None                                                   # nothing published
    assert _job(root, job.name)["status"] == "failed" and _latest(root)["status"] == "failed"
    assert "simulated crash" in (job / "RUN_FAILED.md").read_text(encoding="utf-8")
    assert not (job / "output").exists() and (job / "partial_output_DO_NOT_USE").is_dir()


def test_success_then_failure_keeps_the_previous_result_current(tmp_path, plan, monkeypatch):
    root = tmp_path / "out"
    R1 = run(plan, root, **QUIET)
    monkeypatch.setattr(pipeline, "finalize", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated crash")))
    with pytest.raises(RuntimeError) as ei:
        run(plan, root, **QUIET)
    assert _cur(root)["job_id"] == R1["job_id"]                                # still the good one
    assert (Path(R1["out"]) / "QA_REPORT.md").exists()                         # untouched
    failed = Path(ei.value.job_dir)
    assert failed.name != R1["job_id"] and _job(root, failed.name)["status"] == "failed"
    assert _latest(root)["job_id"] == failed.name                              # the attempt is visible, not hidden
    assert not list(failed.rglob("QA_REPORT.md"))                              # the failed job never looks complete


def test_success_then_fewer_plate_success_leaves_no_obsolete_plate_in_the_new_result(tmp_path):
    root = tmp_path / "out"
    R1 = run(S.make_plan(str(tmp_path / "a.dxf")), root, **QUIET)
    R2 = run(S.make_plan(str(tmp_path / "b.dxf"), plates=("SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN")), root, **QUIET)
    assert _cur(root)["job_id"] == R2["job_id"]
    new = sorted(p.name for p in Path(R2["out"]).iterdir() if p.is_dir())
    old = sorted(p.name for p in Path(R1["out"]).iterdir() if p.is_dir())
    assert len(R2["kmz"]) == 2 and len(R1["kmz"]) == 3
    assert "PROPOSED_SECOND_YEAR_WORKING_PLAN" in old and "PROPOSED_SECOND_YEAR_WORKING_PLAN" not in new
    assert _job(root, R1["job_id"])["status"] == "succeeded"                   # previous job kept deliberately, not current


def test_cancellation(tmp_path, plan):
    root = tmp_path / "out"

    class Stop(Exception):
        pass
    Stop.__name__ = "CancelledError"
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        if calls["n"] > 3:
            raise Stop("cancelled by the user")
    with pytest.raises(Stop) as ei:
        run(plan, root, cancel=cancel, **QUIET)
    job = Path(ei.value.job_dir)
    assert _job(root, job.name)["status"] == "cancelled" and _cur(root) is None
    assert "cancelled" in (job / "RUN_FAILED.md").read_text(encoding="utf-8").lower()


def test_publication_failure_does_not_move_current(tmp_path, plan, monkeypatch):
    root = tmp_path / "out"
    R1 = run(plan, root, **QUIET)

    def broken(job, stage, R):
        raise OSError("disk full while publishing")
    monkeypatch.setattr(pipeline, "_publish", broken)
    with pytest.raises(pipeline.JobFailed) as ei:
        run(plan, root, **QUIET)
    j = Path(ei.value.job_dir)
    assert _job(root, j.name)["status"] == "publication_failed"
    assert _cur(root)["job_id"] == R1["job_id"] and _latest(root)["status"] == "publication_failed"


def test_retry_after_failure_publishes_and_keeps_the_failed_job(tmp_path, plan, monkeypatch):
    root = tmp_path / "out"
    monkeypatch.setattr(pipeline, "finalize", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated crash")))
    with pytest.raises(RuntimeError) as ei:
        run(plan, root, **QUIET)
    monkeypatch.undo()
    R = run(plan, root, **QUIET)
    assert _cur(root)["job_id"] == R["job_id"]
    assert _job(root, Path(ei.value.job_dir).name)["status"] == "failed"      # history kept, clearly marked
    assert sorted(_job(root, p.name)["status"] for p in (root / "jobs").iterdir()) == ["failed", "succeeded"]


def test_current_marker_is_replaced_atomically(tmp_path, plan, monkeypatch):
    """CURRENT.json is written to a temporary file and moved with os.replace."""
    root = tmp_path / "out"
    seen = []
    real = os.replace

    def spy(a, b):
        seen.append((Path(a).name, Path(b).name))
        return real(a, b)
    monkeypatch.setattr(pipeline.os, "replace", spy)
    run(plan, root, **QUIET)
    assert any(b == "CURRENT.json" and a.startswith(".CURRENT.json") for a, b in seen)


# ---------------------------------------------------------------- incomplete runs (tool / output failures)
def _files(root):
    import hashlib
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(root).rglob("*") if p.is_file()}


def _fail_one_plate_write(monkeypatch):
    """The second KMZ written in the run fails (a tool / output failure, not a finding about the drawing)."""
    from ibm_engine import kml as K
    real = K.KMLWriter.write_kmz_stream
    n = {"i": 0}

    def write(self, *a, **k):
        n["i"] += 1
        if n["i"] == 2:
            raise RuntimeError("injected KMZ write failure")
        return real(self, *a, **k)
    monkeypatch.setattr(K.KMLWriter, "write_kmz_stream", write)


@pytest.mark.parametrize("mode", ["single", "tiled"])
def test_plate_write_failure_never_replaces_the_last_complete_output(tmp_path, monkeypatch, mode):
    import dataclasses
    from ibm_engine.params import DEFAULT
    prm = dataclasses.replace(DEFAULT, **({"batched_mode": "single"} if mode == "single"
                                          else {"batched_mode": "batched", "batch_mb": 0.05, "tile_mb": 0.01}))
    dxf = S.make_large_plan(str(tmp_path / "l.dxf"), contours_per_plate=40)
    root = tmp_path / "out"
    good = run(dxf, root, params=prm, **QUIET)
    assert good["published"] and _cur(root)["job_id"] == good["job_id"]
    before = _files(good["out"])
    _fail_one_plate_write(monkeypatch)
    bad = run(dxf, root, params=prm, **QUIET)
    # not published: CURRENT and the last complete output are untouched
    assert bad["published"] is False and bad["job_status"] == "incomplete" and len(bad["tool_failures"]) == 1
    assert _cur(root)["job_id"] == good["job_id"] and _files(good["out"]) == before
    # the attempt is recorded, with its partial files kept and marked
    assert _job(root, bad["job_id"])["status"] == "incomplete"
    assert _latest(root)["job_id"] == bad["job_id"] and _latest(root)["status"] == "incomplete"
    out = Path(bad["out"])
    assert out.name == pipeline.INCOMPLETE_DIR and (out / "INCOMPLETE.md").exists()
    assert not (root / "jobs" / bad["job_id"] / "output").exists()
    assert len(list(out.rglob("*.kmz"))) >= 1                             # the plates that were written are kept
    man = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
    assert man["complete"] is False and man["plate_export_failures"]


@pytest.mark.parametrize("mode", ["single", "tiled"])
@pytest.mark.parametrize("when", ["extraction", "writing"])
def test_cancel_names_the_stage_and_keeps_the_last_complete_output(tmp_path, monkeypatch, mode, when):
    """What the app's Cancel button does while the drawing is being read / classified and while a plate's KMZ is
    being streamed: the job says which stage stopped, no temporary file is left, no half-written KMZ remains, and
    the last complete output stays current and byte-for-byte unchanged."""
    import dataclasses
    import tempfile
    import zipfile
    from ibm_engine import kml as K
    from ibm_engine import large
    from ibm_engine.params import DEFAULT
    prm = dataclasses.replace(DEFAULT, **({"batched_mode": "single"} if mode == "single"
                                          else {"batched_mode": "batched", "batch_mb": 0.05, "tile_mb": 0.01}))
    dxf = S.make_large_plan(str(tmp_path / "l.dxf"), contours_per_plate=40)
    root = tmp_path / "out"
    good = run(dxf, root, params=prm, **QUIET)
    before, cur = _files(good["out"]), _cur(root)
    temp_before = set(Path(tempfile.gettempdir()).glob("mineplan-*"))

    class Stop(Exception):
        pass
    Stop.__name__ = "CancelledError"
    armed = {"on": False}

    def cancel():                                     # the app's cancel callback: raises once the user has pressed Cancel
        if armed["on"]:
            raise Stop("cancelled by the user")

    def log(msg):
        if mode == "single" and when == "extraction" and msg.startswith("Steps 7"):
            armed["on"] = True                        # Cancel pressed while the plates are being classified
    if mode == "tiled" and when == "extraction":
        real_tiles = large.extract_tiles

        def tiles(*a, **k):
            armed["on"] = True                        # Cancel pressed while the bulk is read in tiles
            return real_tiles(*a, **k)
        monkeypatch.setattr(large, "extract_tiles", tiles)
    if when == "writing":
        monkeypatch.setattr(K.KMLWriter, "CHECK_EVERY", 1)                 # the stream itself sees the cancel
        real_write = K.KMLWriter.write_kmz_stream

        def write(self, *a, **k):
            armed["on"] = True                        # Cancel pressed while the first plate KMZ is being written
            return real_write(self, *a, **k)
        monkeypatch.setattr(K.KMLWriter, "write_kmz_stream", write)
    with pytest.raises(Stop) as ei:
        run(dxf, root, params=prm, cancel=cancel, log=log, overlays=False)
    job = Path(ei.value.job_dir)
    meta = _job(root, job.name)
    expect = {("single", "extraction"): "Steps 7", ("tiled", "extraction"): "batch 1 pass B: reading the bulk in tiles",
              ("single", "writing"): "writing the KMZ of plate",
              ("tiled", "writing"): "batch 1 pass B: writing the KMZ of plate"}[(mode, when)]
    assert meta["status"] == "cancelled" and meta["stopped_while"].startswith(expect), meta["stopped_while"]
    assert expect.split(":")[0] in (job / "RUN_FAILED.md").read_text(encoding="utf-8")
    assert _latest(root)["job_id"] == job.name and _latest(root)["status"] == "cancelled"
    assert _cur(root) == cur and _files(good["out"]) == before                 # the last complete output is untouched
    assert not (job / "output").exists() and not (job / "batch_work").exists() and not (job / "staging").exists()
    left = [p.name for p in job.rglob("*") if p.name.endswith((".tmp", ".sqlite", ".sqlite-wal", ".sqlite-shm", ".dxf"))]
    assert left == []
    for p in job.rglob("*.kmz"):                                               # no half-written KMZ
        with zipfile.ZipFile(p) as z:
            assert z.testzip() is None
    assert set(Path(tempfile.gettempdir()).glob("mineplan-*")) <= temp_before


def test_source_red_still_publishes(tmp_path):
    """A plate the drawing cannot support (here: its lease does not match) is a source finding: the run is RED and
    incomplete in its report, but it is not an output-generation failure, so it is published."""
    root = tmp_path / "out"
    R = run(S.make_plan(str(tmp_path / "bad.dxf"), bad_plate=2), root, **QUIET)
    assert R["verdict"] == "RED" and R["published"] and not R["tool_failures"]
    assert _cur(root)["job_id"] == R["job_id"] and _job(root, R["job_id"])["status"] == "succeeded"
