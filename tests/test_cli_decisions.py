"""GUI / CLI rule parity. `ibm-export --decisions user|PATH` builds the rules with the same code as the app
(ibm_review.effective_rules) and records the request; with the same drawing, settings and effective rules the app's
path and the CLI give the same deliverables. Without the option nothing changes. A missing, damaged or conflicting
decision store is refused with a reason (never treated as empty), and no file is changed."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
import ibm_review as IR  # noqa: E402
from ibm_engine import pipeline  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402

DELIVERABLE = (".kmz", ".zip", ".csv")
EXTRA = ("new_signatures.json", "decisions.json", "DWG_CORRECTIONS.md")


@pytest.fixture
def user(tmp_path, monkeypatch):
    d = tmp_path / "user_data"
    monkeypatch.setenv(IR.USER_DATA_ENV, str(d))
    return d


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path_factory.mktemp("cli") / "plan.dxf")))


def _cli(*args, env_user=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if env_user is not None:
        env[IR.USER_DATA_ENV] = str(env_user)
    return subprocess.run([sys.executable, str(ROOT / "cli.py"), *map(str, args)], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)


def _json(stdout):
    return json.loads(stdout[stdout.index("{"):])


def _deliverables(out):
    out = Path(out)
    return {str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.rglob("*"))
            if p.is_file() and (p.suffix.lower() in DELIVERABLE or p.name in EXTRA)}


def _decide(drawing, tmp_path, by="Dhruv"):
    """Save one decision (MYSTERY = FENCE, this drawing) in the user store, as the app's review does."""
    check = pipeline.preflight(drawing, tmp_path / "chk", log=lambda s: None, evidence=False)
    rows = [dict(r, feature="FENCE" if r["layer"] == "MYSTERY" else "") for r in IR.load_review(check["dir"]).rows]
    s = IR.save_decisions(IR.default_base_rules(), rows, by=by)
    assert len(s.saved) == 1
    return Path(s.store_path)


def _gui_export(drawing, out, overlays=False):
    """What the guided Export step runs: RunRequest → prepare_run → pipeline.run with the request."""
    req = IR.RunRequest(source=str(drawing), out_root=str(out), rules_base=str(IR.default_base_rules()),
                        params=dataclasses.replace(DEFAULT, batched_mode="single").as_dict(), overlays=overlays)
    rules, mapping, params, record = IR.prepare_run(req)
    R = pipeline.run(req.source, req.out_root, mapping=mapping, rules=rules, params=params, overlays=overlays,
                     log=lambda s: None, request=record)
    return Path(R["out"]), Path(R["job_dir"])


def test_without_the_option_the_cli_is_unchanged(drawing, tmp_path, user):
    store = _decide(drawing, tmp_path)                          # a store exists but is not asked for
    p = _cli("ibm-export", drawing, tmp_path / "cli", "--mode", "single", "--no-overlays", env_user=user)
    assert p.returncode in (0, 3), p.stderr[-2000:]
    res = _json(p.stdout)
    assert res["rules"]["decision_store"] is None and "not used" in res["rules"]["note"]
    R = pipeline.run(drawing, tmp_path / "lib", overlays=False, log=lambda s: None,
                     params=dataclasses.replace(DEFAULT, batched_mode="single"))
    assert _deliverables(res["output"]) == _deliverables(R["out"])          # the library alone, as before
    job = json.loads((Path(res["output"]).parent / "job.json").read_text(encoding="utf-8"))
    assert "request" not in job
    assert any(r["layer"] == "MYSTERY" for r in json.loads((Path(res["output"]) / "new_signatures.json").read_text("utf-8")))
    assert store.is_file()


@pytest.mark.parametrize("how", ["user", "path"])
def test_gui_and_cli_give_the_same_deliverables_with_the_same_effective_rules(drawing, tmp_path, user, how):
    store = _decide(drawing, tmp_path)
    before = store.read_bytes()
    gui_out, gui_job = _gui_export(drawing, tmp_path / "gui")
    arg = "user" if how == "user" else str(store)
    p = _cli("ibm-export", drawing, tmp_path / "cli", "--mode", "single", "--no-overlays", "--decisions", arg, env_user=user)
    assert p.returncode in (0, 3), p.stderr[-2000:]
    res = _json(p.stdout)
    assert _deliverables(res["output"]) == _deliverables(gui_out)
    assert not [r for r in json.loads((gui_out / "new_signatures.json").read_text("utf-8")) if r["layer"] == "MYSTERY"]
    rules = res["rules"]
    assert rules["decision_store"] == str(store) and rules["store_revision"] == 1 and rules["store_decisions_applied"] == 1
    gm = json.loads((gui_out / "run_manifest.json").read_text("utf-8"))
    cm = json.loads((Path(res["output"]) / "run_manifest.json").read_text("utf-8"))
    assert (gm["rules_sha256"], gm["config_sha256"]) == (cm["rules_sha256"], cm["config_sha256"]) == \
           (rules["rules_sha256"], cm["config_sha256"])
    cjob = json.loads((Path(res["output"]).parent / "job.json").read_text("utf-8"))
    gjob = json.loads((gui_job / "job.json").read_text("utf-8"))
    assert cjob["request"]["rules"]["store_revision"] == gjob["request"]["rules"]["store_revision"] == 1
    assert cjob["request"].get("decisions_store") == (None if how == "user" else str(store))
    assert store.read_bytes() == before                         # the store is only read


def test_the_preflight_names_its_rule_sources(drawing, tmp_path, user):
    _decide(drawing, tmp_path)
    p = _cli("ibm-preflight", drawing, "--out", tmp_path / "pf", "--mode", "single", "--decisions", "user", env_user=user)
    assert p.returncode in (0, 3), p.stderr[-2000:]
    assert "+ 1 from the decision store" in p.stdout and "(revision 1)" in p.stdout
    p2 = _cli("ibm-preflight", drawing, "--out", tmp_path / "pf2", "--mode", "single", env_user=user)
    assert "saved review decisions are not used (no --decisions)" in p2.stdout


def test_a_missing_store_is_refused_not_treated_as_empty(drawing, tmp_path, user):
    p = _cli("ibm-export", drawing, tmp_path / "o1", "--decisions", "user", env_user=user)
    assert p.returncode == 1 and "No decision store at" in p.stderr and "Nothing was converted" in p.stderr
    assert not (tmp_path / "o1").exists()
    p = _cli("ibm-export", drawing, tmp_path / "o2", "--decisions", tmp_path / "nope.json", env_user=user)
    assert p.returncode == 1 and "No decision store at" in p.stderr and not (tmp_path / "o2").exists()


@pytest.mark.parametrize("content", ["{not json", "null", '["a list"]', '{"schema": "something else", "decisions": []}'])
def test_a_damaged_store_is_refused_and_left_unchanged(drawing, tmp_path, user, content):
    bad = tmp_path / "bad.decisions.json"
    bad.write_text(content, encoding="utf-8")
    p = _cli("ibm-export", drawing, tmp_path / "o", "--decisions", bad, env_user=user)
    assert p.returncode == 1 and "decision store" in p.stderr and "left unchanged" in p.stderr
    assert bad.read_text(encoding="utf-8") == content and not (tmp_path / "o").exists()


def test_a_conflicting_store_is_refused_in_the_cli_and_the_app(drawing, tmp_path, user):
    store = _decide(drawing, tmp_path)
    doc = json.loads(store.read_text("utf-8"))
    clash = dict(doc["decisions"][-1], feature="WALL", by="Someone else", date="2026-12-05")
    doc["decisions"].append(clash)                              # same signature, scope and drawing: FENCE vs WALL
    store.write_text(json.dumps(doc), encoding="utf-8")
    before = store.read_bytes()
    p = _cli("ibm-export", drawing, tmp_path / "o", "--decisions", "user", env_user=user)
    assert p.returncode == 1 and "conflicting decisions" in p.stderr
    assert "decided as FENCE (by Dhruv" in p.stderr and "as WALL (by Someone else" in p.stderr
    with pytest.raises(ValueError, match="conflicting decisions"):
        IR.effective_rules(IR.default_base_rules())
    assert store.read_bytes() == before and not (tmp_path / "o").exists()


def test_decisions_for_different_plate_kinds_are_not_a_conflict(drawing, tmp_path, user):
    store = _decide(drawing, tmp_path)
    doc = json.loads(store.read_text("utf-8"))
    d = doc["decisions"][-1]
    doc["decisions"] = [dict(d, plate_kinds=["year"]), dict(d, feature="WALL", plate_kinds=["surface"])]
    store.write_text(json.dumps(doc), encoding="utf-8")
    rules, src = IR.effective_rules(IR.default_base_rules())
    assert src.user_decisions_applied == 2 and not IR.decision_conflicts(rules["decisions"])
