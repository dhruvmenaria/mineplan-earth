"""Pre-flight: large drawings in bounded memory, results under the output root (validation report, F5 and F8).

F5: ibm-preflight and the app's pre-flight always used the single-pass path, so a drawing above the single-pass limit
was rejected with advice (--mode batched) that the pre-flight command did not accept. They now follow the same mode
rule as conversion, and a batched pre-flight reads the drawing through the export's batched path.
F8: the app wrote <drawing>_DWG_CORRECTIONS.md beside the source drawing. Every pre-flight now gets its own folder
<output root>/preflight/<id>/; earlier reports stay, and the drawing's folder is never written to.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import preflight  # noqa: E402
from ibm_engine.source import EngineError  # noqa: E402

Q = dict(log=lambda s: None)


def _key(i):
    return (i["flag"], i["what"], i["where"], i["detail"])


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pf_src")
    return SYN.make_plan(str(folder / "plan.dxf"))


@pytest.mark.parametrize("combined", [True, False])
def test_batched_preflight_lists_what_the_single_pass_lists(plan, tmp_path, combined):
    single = preflight(plan, tmp_path / "s", params=dataclasses.replace(DEFAULT, batched_mode="single"), **Q)
    batched = preflight(plan, tmp_path / "b", params=dataclasses.replace(
        DEFAULT, batched_mode="batched", batch_mb=0.001, batched_combined=combined), **Q)
    assert single["mode"] == "single-pass" and batched["mode"] == "batched"
    assert len(batched["batches"]) == (1 if combined else 3)        # combined: reference and year plates together
    assert single["issues"], "the synthetic plan has drafting notes"
    # whole-drawing items (layer use, blocks, years) come from every batch's facts and are listed once
    split = [i for i in batched["issues"] if i["what"] == "Year plates checked in separate batches"]
    assert len(split) == (0 if combined else 1)
    assert sorted(_key(i) for i in batched["issues"] if i not in split) == sorted(map(_key, single["issues"]))
    assert sorted(r["title"] for r in batched["plates"]) == sorted(r["title"] for r in single["plates"])
    text = Path(batched["path"]).read_text(encoding="utf-8")
    assert "batched pre-flight" in text and "<!-- batch 1:" in text
    layer0 = next(i for i in single["issues"] if i["what"] == "Drafting standard: features are not on named layers")
    assert text.count(layer0["detail"]) == 1 and text.index("whole drawing") < text.index("<!-- batch 1:")
    meta = json.loads((Path(batched["dir"]) / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "completed" and meta["mode"] == "batched" and meta["stages"]
    assert not (Path(batched["dir"]) / "batch_work").exists()                # temporary index and subsets removed
    assert not any(p.suffix.lower() in (".kmz", ".zip", ".png") for p in Path(batched["dir"]).rglob("*"))


def test_a_drawing_above_the_single_pass_limit_is_checked_in_batched_mode(plan, tmp_path):
    """The 1,670 MiB case in miniature: a file over max_file_mb. auto picks batched (as conversion does) and completes;
    forcing single still refuses, and the advice it gives now works for ibm-preflight too."""
    size_mb = os.path.getsize(plan) / 2 ** 20
    small = dict(max_file_mb=size_mb / 2, batched_above_mb=size_mb / 4, batch_mb=0.001)
    res = preflight(plan, tmp_path / "auto", params=dataclasses.replace(DEFAULT, **small), **Q)
    assert res["mode"] == "batched" and res["issues"]
    with pytest.raises(EngineError, match="--mode batched") as ei:
        preflight(plan, tmp_path / "single", params=dataclasses.replace(DEFAULT, batched_mode="single", **small), **Q)
    meta = json.loads((Path(ei.value.preflight_dir) / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "failed" and meta["mode"] == "single-pass" and "limit" in meta["message"]


def test_each_preflight_has_its_own_folder_and_the_source_is_untouched(plan, tmp_path):
    src = tmp_path / "survey" / "plan.dxf"
    src.parent.mkdir()
    src.write_bytes(Path(plan).read_bytes())
    os.chmod(src, stat.S_IREAD)                                   # a read-only survey drawing
    before, listing = _sha(src), sorted(os.listdir(src.parent))
    try:
        out = tmp_path / "chosen_output"
        first = preflight(str(src), out, **Q)
        second = preflight(str(src), out, **Q)
    finally:
        os.chmod(src, stat.S_IREAD | stat.S_IWRITE)
    assert _sha(src) == before and sorted(os.listdir(src.parent)) == listing      # nothing written beside the drawing
    assert first["dir"] != second["dir"]
    for res in (first, second):
        p = Path(res["path"])
        assert p.is_file() and p.name == "plan_DWG_CORRECTIONS.md" and p.parent.parent == out / "preflight"
    assert len(list((out / "preflight").iterdir())) == 2                          # the earlier report is kept
    meta = json.loads((Path(first["dir"]) / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["source"] == os.path.abspath(src) and meta["items"] == len(first["issues"])


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_a_cancelled_preflight_says_where_it_stopped_and_keeps_earlier_reports(plan, tmp_path, mode):
    out = tmp_path / "out"
    prm = dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.001)
    earlier = preflight(plan, out, params=prm, **Q)

    class CancelledError(Exception):
        pass
    n = {"i": 0}

    def cancel():
        n["i"] += 1
        if n["i"] > 3:
            raise CancelledError("cancelled")
    with pytest.raises(CancelledError) as ei:
        preflight(plan, out, params=prm, cancel=cancel, **Q)
    job = Path(ei.value.preflight_dir)
    meta = json.loads((job / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "cancelled" and meta["stopped_while"] and meta["finished"]
    assert not (job / "batch_work").exists() and not list(job.glob("*_DWG_CORRECTIONS.md"))
    assert Path(earlier["path"]).is_file()


def test_cli_preflight_accepts_the_mode_it_recommends(plan, tmp_path):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, str(ROOT / "cli.py"), "ibm-preflight", plan, "--out", str(tmp_path / "o"),
                        "--mode", "batched", "--batch-mb", "0.001"], cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert p.returncode in (0, 3), p.stdout[-2000:] + p.stderr[-3000:]
    assert "Mode: batched" in p.stdout and "process peak memory" in p.stdout
    assert "not clearance for export" in p.stdout and "Checked only by a conversion" in p.stdout
    listed = Path(p.stdout.rsplit("List: ", 1)[1].strip())
    assert listed.is_file() and listed.parent.parent == tmp_path / "o" / "preflight"


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_preflight_says_which_checks_it_ran_and_which_only_a_conversion_runs(plan, tmp_path, mode):
    """Independent review of 3 December 2026: the 1.75 GB pre-flight listed no 🔴 item while the export listed 12 invalid
    outlines, because output checks run only during a conversion. A pre-flight now says so in its result, its record,
    its corrections list, the CLI and the window, so no 🔴 in a pre-flight cannot be read as clearance for export."""
    res = preflight(plan, tmp_path / "o", params=dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.001), **Q)
    checks = res["checks"]
    assert checks["run"] and checks["deferred_to_export"] and "not clearance for export" in checks["note"]
    deferred = " ".join(checks["deferred_to_export"]).lower()
    for word in ("self-intersect", "read-back", "conservation", "round-trip", "projection", "area", "shapefile", "year working"):
        assert word in deferred, word
    meta = json.loads((Path(res["dir"]) / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["checks"] == checks
    text = Path(res["path"]).read_text(encoding="utf-8")
    assert "not clearance for export" in text and text.index("not clearance for export") < text.index("| Flag |")
    assert all(item in text for item in checks["deferred_to_export"])
