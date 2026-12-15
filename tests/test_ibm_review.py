"""The IBM review loop as a service (ibm_review.py): prepare a job's review in single-pass and batched mode, save
decisions with a complete summary into the user's own decision store (never a shipped rule library), say when a job's
result is out of date, and rebuild it with the same request so the saved decisions change the corresponding output."""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
import ibm_review as IR  # noqa: E402
from ibm_engine import pipeline  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402


@pytest.fixture(autouse=True)
def user_store(tmp_path, monkeypatch):
    d = tmp_path / "user_data"
    monkeypatch.setenv(IR.USER_DATA_ENV, str(d))
    return d


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("rev") / "plan.dxf")
    return SYN.add_unknown_signatures(SYN.make_plan(path))


def _request(dxf, out, mode="single", rules=None):
    params = dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.05).as_dict()
    return IR.RunRequest(source=str(dxf), out_root=str(out), rules_base=str(rules or IR.default_base_rules()),
                         params=params, overlays=False)


def _convert(req):
    rules, mapping, params, record = IR.prepare_run(req)
    R = pipeline.run(req.source, req.out_root, mapping=mapping, rules=rules, params=params, overlays=req.overlays,
                     log=lambda s: None, request=record)
    return Path(R["job_dir"])


def _shipped_bytes():
    return IR.default_base_rules().read_bytes()


@pytest.mark.parametrize("contents", ["{invalid JSON", "null", "[]"])
def test_existing_invalid_decision_store_is_not_treated_as_missing(user_store, contents):
    rules = json.loads(IR.default_base_rules().read_text(encoding="utf-8"))
    path = IR.decisions_path(rules)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="decision"):
        IR.effective_rules()
    with pytest.raises(ValueError, match="decision"):
        IR.save_decisions(IR.default_base_rules(), [], by="Reviewer")
    assert path.read_bytes() == before


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_review_is_available_in_both_modes(drawing, tmp_path, mode):
    job = _convert(_request(drawing, tmp_path / "out", mode))
    review = IR.load_review(job)
    assert review.mode == ("batched" if mode == "batched" else "single-pass")
    rows = {(r["type"], r["layer"], r["aci"]): r for r in review.rows}
    assert rows[("LWPOLYLINE", "MYSTERY", 33)]["count"] == 6 and rows[("CIRCLE", "ODDITY", 150)]["count"] == 3
    assert sorted(rows[("LWPOLYLINE", "MYSTERY", 33)]["plates"]) == ["1", "2", "3"]
    assert all(r["source_sha256"] == IR.file_sha256(drawing) for r in review.rows)
    assert review.unresolved_items == 9 == IR.job_summary(job)["unresolved_items"]
    assert json.loads((job / "job.json").read_text(encoding="utf-8"))["request"]["source"] == str(drawing)


def test_single_and_batched_reviews_list_the_same_signatures(drawing, tmp_path):
    a = IR.load_review(_convert(_request(drawing, tmp_path / "s", "single")))
    b = IR.load_review(_convert(_request(drawing, tmp_path / "b", "batched")))
    key = lambda r: (IR.signature_of(r), r["count"], {p: sorted(h) for p, h in r["plates"].items()})  # noqa: E731
    assert sorted(map(key, a.rows), key=str) == sorted(map(key, b.rows), key=str)


def test_selected_rows_without_a_category_save_nothing_and_say_why(drawing, tmp_path, user_store):
    """The owner's journey: select every row, press Save. Selecting is not deciding."""
    review = IR.load_review(_convert(_request(drawing, tmp_path / "out")))
    before = _shipped_bytes()
    s = IR.save_decisions(IR.default_base_rules(), review.rows, by="Dhruv")
    assert not s.saved and not s.written and len(s.skipped) == len(review.rows)
    text = "\n".join(s.lines())
    assert "No decision was saved." in text and "Selecting rows does not decide them" in text
    assert not (user_store / "ibm_rules").exists()
    assert _shipped_bytes() == before


def test_saved_decisions_go_to_the_user_store_never_the_shipped_library(drawing, tmp_path, user_store):
    review = IR.load_review(_convert(_request(drawing, tmp_path / "out")))
    rows = [dict(r, feature="FENCE" if r["layer"] == "MYSTERY" else "") for r in review.rows]
    before = _shipped_bytes()
    s = IR.save_decisions(IR.default_base_rules(), rows, by="Dhruv", date="2026-12-04")
    assert len(s.saved) == 1 and s.objects_saved == 6 and len(s.skipped) == 1 and s.written
    assert (s.revision_before, s.revision_after) == (0, 1)
    assert _shipped_bytes() == before
    store = json.loads(Path(s.store_path).read_text(encoding="utf-8"))
    assert Path(s.store_path).parent == user_store / "ibm_rules"
    (d,) = store["decisions"]
    assert d["feature"] == "FENCE" and d["by"] == "Dhruv" and d["date"] == "2026-12-04" and d["scope"] == "drawing"
    assert d["source_sha256"] == IR.file_sha256(drawing) and d["signature"]["layer"] == "MYSTERY"
    # the same decision again is "unchanged", a different category for it is rejected, the other row still saves
    again = IR.save_decisions(IR.default_base_rules(), rows, by="Dhruv")
    assert not again.saved and len(again.unchanged) == 1 and not again.written
    clash = [dict(r, feature="ROAD" if r["layer"] == "MYSTERY" else "WALL") for r in review.rows]
    s3 = IR.save_decisions(IR.default_base_rules(), clash, by="Dhruv")
    assert [r["layer"] for r in s3.saved] == ["ODDITY"] and [r["layer"] for r, _ in s3.rejected] == ["MYSTERY"]
    assert "already decided as FENCE" in s3.rejected[0][1] and s3.revision_after == 2


def test_invalid_rows_are_rejected_with_a_reason(drawing, tmp_path):
    review = IR.load_review(_convert(_request(drawing, tmp_path / "out")))
    rows = [dict(review.rows[0], feature="NOT_A_CATEGORY"), dict(review.rows[1], feature="FENCE", source_sha256=None)]
    s = IR.save_decisions(IR.default_base_rules(), rows, by="Dhruv")
    assert not s.saved and len(s.rejected) == 2 and not s.written
    assert "not a feature key" in s.rejected[0][1] and "SHA-256" in s.rejected[1][1]
    with pytest.raises(ValueError, match="Decided by"):
        IR.save_decisions(IR.default_base_rules(), [dict(review.rows[0], feature="FENCE")], by="  ")


def test_decisions_already_inside_a_rule_library_are_copied_not_duplicated(drawing, tmp_path):
    """A library edited by the old window keeps its decisions; the first save copies them into the store, the library
    file is not changed, and the effective rules hold each decision once."""
    review = IR.load_review(_convert(_request(drawing, tmp_path / "out")))
    lib = tmp_path / "old_library.json"
    rules = json.loads(IR.default_base_rules().read_text(encoding="utf-8"))
    from ibm_engine import rulebook
    odd = next(r for r in review.rows if r["layer"] == "ODDITY")
    rulebook.add_decision(rules, odd, "WALL", "Earlier reviewer", date="2026-11-30", source_sha256=odd["source_sha256"])
    lib.write_text(json.dumps(rules), encoding="utf-8")
    before = lib.read_bytes()
    rows = [dict(r, feature="FENCE" if r["layer"] == "MYSTERY" else "") for r in review.rows]
    s = IR.save_decisions(lib, rows, by="Dhruv")
    assert s.migrated == 1 and len(s.saved) == 1 and lib.read_bytes() == before
    eff, src = IR.effective_rules(lib)
    assert [d["feature"] for d in eff["decisions"]] == ["WALL", "FENCE"]
    assert src.base_decisions == 1 and src.user_decisions_applied == 1


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_saved_decisions_mark_the_result_out_of_date_and_a_rebuild_applies_them(drawing, tmp_path, mode):
    out = tmp_path / "out"
    first = _convert(_request(drawing, out, mode))
    assert IR.job_staleness(first) == []
    assert IR.current_job(out) == first
    review = IR.load_review(first)
    rows = [dict(r, feature="FENCE" if r["layer"] == "MYSTERY" else "") for r in review.rows]
    IR.save_decisions(IR.request_of_job(first).rules_base, rows, by="Dhruv")
    stale = IR.job_staleness(first)
    assert stale and "review decisions were saved" in stale[0]
    old_files = {p.relative_to(first): p.read_bytes() for p in first.rglob("*") if p.is_file()}
    second = _convert(IR.request_of_job(first))                 # the same request: same drawing, rules base, options
    assert second != first and IR.current_job(out) == second and IR.job_staleness(second) == []
    assert {p.relative_to(first): p.read_bytes() for p in first.rglob("*") if p.is_file()} == old_files
    cmp = IR.compare_jobs(IR.job_summary(first), IR.job_summary(second))
    assert cmp["comparable"], cmp["why_not"]
    assert (cmp["unresolved_before"], cmp["unresolved_after"]) == (9, 3)
    assert cmp["decisions_after"] == cmp["decisions_before"] + 1
    assert [r["layer"] for r in IR.load_review(second).rows] == ["ODDITY"]


def test_jobs_of_different_settings_are_not_compared(drawing, tmp_path):
    a = IR.job_summary(_convert(_request(drawing, tmp_path / "a", "single")))
    b = IR.job_summary(_convert(_request(drawing, tmp_path / "b", "batched")))
    cmp = IR.compare_jobs(a, b)
    assert not cmp["comparable"] and "different processing settings" in cmp["why_not"]


def test_a_changed_drawing_marks_the_result_out_of_date(drawing, tmp_path):
    copy = tmp_path / "copy.dxf"
    copy.write_bytes(Path(drawing).read_bytes())
    job = _convert(_request(copy, tmp_path / "out"))
    assert IR.job_staleness(job) == []
    with open(copy, "a", encoding="utf-8") as fh:
        fh.write("\n")
    assert "the drawing file changed" in IR.job_staleness(job)


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_the_check_lists_the_same_unknown_signatures_as_the_export(drawing, tmp_path, mode):
    """The pre-flight classifies like an export, so its signature list can be reviewed before the first export (one
    export saved on a large drawing). Previews exist only after an export with overlay pictures."""
    req = _request(drawing, tmp_path / "out", mode)
    rules, mapping, params, record = IR.prepare_run(req)
    res = pipeline.preflight(req.source, req.out_root, mapping=mapping, rules=rules, params=params, log=lambda s: None,
                             request=record)
    checked = IR.load_review(res["dir"])
    exported = IR.load_review(_convert(req))
    strip = lambda rows: sorted(({k: v for k, v in r.items() if k not in ("preview", "batches")} for r in rows), key=str)  # noqa: E731
    assert checked.unresolved_items == exported.unresolved_items == 9
    assert strip(checked.rows) == strip(exported.rows)
    meta = json.loads((Path(res["dir"]) / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["signatures"] == {"rows": 2, "items": 9} and meta["request"]["source"] == str(drawing)
