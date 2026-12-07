"""The guided workflow's widget-free session (mineplan_job.Session): states derived from facts, results bound to the
request that produced them, invalidation when the drawing, settings or saved decisions change, one operation at a
time, and the shown result never replaced by a failed or cancelled run."""
from __future__ import annotations

import sys
import json
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
import ibm_review as IR  # noqa: E402
from ibm_engine import pipeline  # noqa: E402
from mineplan_job import BusyError, Session, default_out_root, find_check, key_of_record, CHECK_RESULT  # noqa: E402


@pytest.mark.parametrize('schema',[None,'mineplan-review-evidence/1','mineplan-review-evidence/2','mineplan-review-evidence/3'])
def test_old_evidence_is_not_reused_as_a_current_cached_check(tmp_path,schema):
    folder=tmp_path/'preflight'/'20261207-check'
    folder.mkdir(parents=True)
    request={'source':'drawing.dxf','params':{},'rules':{'rules_sha256':'fixed-rules'}}
    (folder/'PREFLIGHT.json').write_text(json.dumps({'status':'completed','request':request}))
    result={'dir':str(folder),'issues':[]}
    (folder/CHECK_RESULT).write_text(json.dumps(result))
    if schema:
        (folder/IR.EVIDENCE_FILE).write_text(json.dumps({'schema':schema,'rows':{},
            'provenance':{'evidence_schema':schema}}))
    assert find_check(tmp_path,key_of_record(request))==(result if schema==IR.REUSABLE_EVIDENCE else None)


@pytest.fixture(autouse=True)
def own_store(tmp_path, monkeypatch):
    monkeypatch.setenv(IR.USER_DATA_ENV, str(tmp_path / "user_data"))


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path_factory.mktemp("sess") / "plan.dxf")))


def _export(session):
    op = session.begin("export")
    rules, mapping, params, record = IR.prepare_run(op["request"])
    R = pipeline.run(op["request"].source, op["request"].out_root, mapping=mapping, rules=rules, params=params,
                     overlays=op["request"].overlays, log=lambda s: None, request=record)
    session.finish_export(op, R["job_dir"], published=R["published"])
    return Path(R["job_dir"])


def test_fresh_session_is_empty_and_a_drawing_starts_unchecked(drawing):
    s = Session()
    assert s.state == "empty" and s.request() is None and s.job is None
    s.set_source(drawing)
    assert s.state == "drawing_selected" and s.settings.out_root == default_out_root(drawing)
    assert s.request().source == str(Path(drawing).resolve())


def test_external_source_edit_invalidates_cached_current_result(drawing, tmp_path):
    source = tmp_path / "copy.dxf"
    source.write_bytes(Path(drawing).read_bytes())
    s = Session()
    s.set_source(source)
    s.update_settings(out_root=str(tmp_path / "out"), overlays=False)
    _export(s)
    assert s.state == "completed" and not s.job_reasons()
    source.write_bytes(source.read_bytes() + b"\n")
    assert s.state == "out_of_date"
    assert "modified" in " ".join(s.job_reasons())


def test_one_operation_at_a_time_and_its_request_is_frozen(drawing, tmp_path):
    s = Session()
    s.set_source(drawing)
    s.update_settings(out_root=str(tmp_path / "out"))
    op = s.begin("check")
    assert s.state == "analysing"
    with pytest.raises(BusyError):
        s.begin("export")
    with pytest.raises(BusyError):
        s.update_settings(strict=True)
    with pytest.raises(BusyError):
        s.set_source(drawing)
    assert op["request"].params["batched_combined"] is True
    s.finish_check(op, {"dir": str(tmp_path / "pf"), "issues": []})
    assert s.state == "checks_ready" and s.check_valid


def test_a_check_is_valid_only_for_its_drawing_and_settings(drawing, tmp_path):
    s = Session()
    s.set_source(drawing)
    s.update_settings(out_root=str(tmp_path / "out"))
    s.finish_check(s.begin("check"), {"issues": []})
    s.update_settings(strict=True)                       # geometry-relevant setting: the check no longer applies
    assert not s.check_valid and s.state == "drawing_selected"
    s.update_settings(strict=False)                      # back to the checked settings: valid again, not re-run
    assert s.check_valid
    s.update_settings(overlays=False)                    # pictures and the output folder do not change a check
    s.update_settings(out_root=str(tmp_path / "elsewhere"))
    assert s.check_valid
    other = tmp_path / "other.dxf"
    other.write_bytes(Path(drawing).read_bytes())
    s.set_source(other)                                  # a new drawing forgets the check
    assert s.check is None and s.state == "drawing_selected"


def test_saved_decisions_make_the_shown_result_out_of_date(drawing, tmp_path):
    s = Session()
    s.set_source(drawing)
    s.update_settings(out_root=str(tmp_path / "out"), overlays=False)
    job = _export(s)
    assert s.state == "completed" and s.job == job and s.job_reasons() == []
    rows = [dict(r, feature="FENCE" if r["layer"] == "MYSTERY" else "") for r in IR.load_review(job).rows]
    s.set_pending(1)
    assert s.state == "review_pending"
    IR.save_decisions(s.settings.rules_base, rows, by="Dhruv")
    s.decisions_changed()
    assert s.state == "out_of_date" and "review decisions were saved" in s.job_reasons()[0]
    s.update_settings(overlays=True)
    assert "the overlay-pictures option changed" in s.job_reasons()
    s.update_settings(overlays=False)
    second = _export(s)
    assert s.state == "completed" and s.job == second != job


def test_a_cancelled_or_failed_run_never_replaces_the_shown_result(drawing, tmp_path):
    s = Session()
    s.set_source(drawing)
    s.update_settings(out_root=str(tmp_path / "out"), overlays=False)
    job = _export(s)
    op = s.begin("rebuild")
    s.stopped(op, "cancelled", "Cancelled while writing")
    assert s.state == "cancelled" and s.job == job
    op = s.begin("export")
    s.stopped(op, "failed", "boom")
    assert s.state == "failed" and s.job == job
    s.set_source(drawing)                                # choosing the drawing again shows its current result
    assert s.state == "completed" and s.job == job


def test_the_output_folder_shows_only_a_result_of_this_drawing(drawing, tmp_path):
    out = tmp_path / "shared_out"
    a = Session()
    a.set_source(drawing)
    a.update_settings(out_root=str(out), overlays=False)
    _export(a)
    other = tmp_path / "other.dxf"
    other.write_bytes(Path(drawing).read_bytes())
    b = Session()
    b.set_source(other)
    b.update_settings(out_root=str(out))
    assert b.job is None and b.state == "drawing_selected"
