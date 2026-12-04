"""A job shows a check's review evidence only when the check fits it: the same drawing content (SHA-256), engine and
evidence version, and the same configuration hash (rule library and saved decisions as content, mapping as content,
processing settings). Correct handles are not enough: pictures, plate kinds, variants and the 'Applies on' choices
come from the check's own plates and classification. Otherwise the evidence is withheld, the reason is given and
'Run check again' is offered. A check's own review always shows its own evidence."""
from __future__ import annotations

import dataclasses
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
import ibm_review as IR  # noqa: E402
from ibm_engine import pipeline, review_evidence as RE  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402


@pytest.fixture(autouse=True)
def own_store(tmp_path, monkeypatch):
    monkeypatch.setenv(IR.USER_DATA_ENV, str(tmp_path / "user_data"))


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path_factory.mktemp("prov") / "plan.dxf")))


def _req(dxf, out, mode="single", mapping=None, rules=None):
    return IR.RunRequest(source=str(dxf), out_root=str(out), rules_base=str(rules or IR.default_base_rules()),
                         mapping=str(mapping) if mapping else None,
                         params=dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.05).as_dict(), overlays=False)


def _check(req):
    rules, mapping, params, record = IR.prepare_run(req)
    return Path(pipeline.preflight(req.source, req.out_root, mapping=mapping, rules=rules, params=params,
                                   log=lambda s: None, request=record)["dir"])


def _export(req):
    rules, mapping, params, record = IR.prepare_run(req)
    return Path(pipeline.run(req.source, req.out_root, mapping=mapping, rules=rules, params=params, overlays=False,
                             log=lambda s: None, request=record)["job_dir"])


def _decide(check):
    rows = [dict(r, feature="FENCE" if r["layer"] == "MYSTERY" else "") for r in IR.load_review(check).rows]
    assert IR.save_decisions(IR.default_base_rules(), rows, by="Dhruv").saved


def test_same_drawing_and_configuration_reuse_the_evidence(drawing, tmp_path):
    req = _req(drawing, tmp_path / "out")
    check = _check(req)
    review = IR.load_review(_export(req))
    assert review.evidence_dir == str(check) and not review.evidence_refused
    assert "same drawing and configuration" in review.evidence_note and all(r.get("evidence") for r in review.rows)
    prov = json.loads((check / RE.FILE).read_text("utf-8"))["provenance"]
    assert prov["evidence_schema"] == IR.REUSABLE_EVIDENCE and prov["request"]["source"] == str(drawing)


def _refused(review, *phrases):
    assert review.evidence_dir is None and review.evidence_refused
    assert not any(r.get("evidence") for r in review.rows)
    assert "withheld" in review.evidence_note and IR.RECHECK in review.evidence_note
    for ph in phrases:
        assert ph in review.evidence_note, (ph, review.evidence_note)


def test_a_changed_mapping_refuses_the_evidence_by_content_not_by_path(drawing, tmp_path):
    m = tmp_path / "mapping.json"
    m.write_text(json.dumps({"_about": "first version"}), encoding="utf-8")
    _check(_req(drawing, tmp_path / "out", mapping=m))
    m.write_text(json.dumps({"_about": "second version"}), encoding="utf-8")      # same path, other content
    _refused(IR.load_review(_export(_req(drawing, tmp_path / "out", mapping=m))), "the mapping differs")
    other = tmp_path / "elsewhere" / "copy.json"                                 # same content, other path: fits
    other.parent.mkdir()
    shutil.copyfile(m, other)
    _check(_req(drawing, tmp_path / "out2", mapping=m))
    review = IR.load_review(_export(_req(drawing, tmp_path / "out2", mapping=other)))
    assert review.evidence_dir and not review.evidence_refused


def test_a_changed_rule_library_refuses_the_evidence(drawing, tmp_path):
    lib = tmp_path / "library.json"
    lib.write_text(IR.default_base_rules().read_text("utf-8"), encoding="utf-8")
    _check(_req(drawing, tmp_path / "out", rules=lib))
    rules = json.loads(lib.read_text("utf-8"))
    rules["description"] = "edited after the check"
    lib.write_text(json.dumps(rules), encoding="utf-8")
    _refused(IR.load_review(_export(_req(drawing, tmp_path / "out", rules=lib))),
             "the rule library or the saved decisions differ")


def test_saved_decisions_after_the_check_refuse_the_evidence(drawing, tmp_path):
    check = _check(_req(drawing, tmp_path / "out"))
    _decide(check)
    _refused(IR.load_review(_export(_req(drawing, tmp_path / "out"))),
             "the rule library or the saved decisions differ", "decision store revision 0 at the check, 1 for the job")


def test_changed_processing_settings_refuse_the_evidence(drawing, tmp_path):
    _check(_req(drawing, tmp_path / "out", mode="single"))
    _refused(IR.load_review(_export(_req(drawing, tmp_path / "out", mode="batched"))),
             "processing settings differ (batched_mode")


@pytest.mark.parametrize("damage", ["no provenance", "old schema", "incomplete", "other engine"])
def test_missing_or_foreign_provenance_refuses_the_evidence(drawing, tmp_path, damage):
    req = _req(drawing, tmp_path / "out")
    check = _check(req)
    doc = json.loads((check / RE.FILE).read_text("utf-8"))
    if damage == "no provenance":
        del doc["provenance"]
    elif damage == "old schema":                       # a file written by the first evidence version
        doc["schema"] = "mineplan-review-evidence/1"
        del doc["provenance"]
    elif damage == "incomplete":
        doc["provenance"]["config_sha256"] = None
    else:
        doc["provenance"]["engine"] = "0.0.0"
    (check / RE.FILE).write_text(json.dumps(doc), encoding="utf-8")
    review = IR.load_review(_export(req))
    if damage == "other engine":
        _refused(review, "made by engine 0.0.0")
    else:
        _refused(review, "does not record the configuration")
    own = IR.load_review(check)                        # the check itself still shows its own evidence
    assert own.evidence_dir == str(check) and all(r.get("evidence") for r in own.rows)


def test_the_newest_fitting_check_is_used(drawing, tmp_path):
    fits = _check(_req(drawing, tmp_path / "out", mode="single"))
    time.sleep(1.1)                                    # check folders are named by time
    _check(_req(drawing, tmp_path / "out", mode="batched"))                       # newer, other settings
    review = IR.load_review(_export(_req(drawing, tmp_path / "out", mode="single")))
    assert review.evidence_dir == str(fits)


def test_a_check_reviewing_its_own_evidence_still_works(drawing, tmp_path):
    check = _check(_req(drawing, tmp_path / "out"))
    _decide(check)                                     # later decisions do not touch the check's own view
    review = IR.load_review(check)
    assert review.evidence_dir == str(check) and review.evidence_note == "made by this check"
    assert not review.evidence_refused and all(r.get("evidence") for r in review.rows)


# ------------------------------------------------------------------ in the windows
@pytest.fixture(scope="module")
def app():
    tk = pytest.importorskip("tkinter")
    import app as appmod
    try:
        a = appmod.App()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(f"no display for Tk: {exc}")
        raise
    a.withdraw()
    yield a
    try:
        a.destroy()
    except Exception:
        pass


@pytest.fixture
def boxes(monkeypatch):
    from tkinter import messagebox
    seen = []
    for name in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda t, m, **k: seen.append((t, m)))
    monkeypatch.setattr(messagebox, "askyesno", lambda t, m, **k: True)
    yield seen
    import gc
    gc.collect()


def _pump(app, timeout=600):
    t0 = time.monotonic()
    app.update()
    while app.busy and time.monotonic() - t0 < timeout:
        app.update()
        time.sleep(0.05)
    for _ in range(12):
        app.update()
        time.sleep(0.05)
    assert not app.busy


def test_the_panel_withholds_pictures_and_kinds_and_offers_a_new_check(app, boxes, drawing, tmp_path):
    from review_panel import SignatureReviewPanel
    import tkinter as tk
    req = _req(drawing, tmp_path / "out")
    _check(req)
    job = _export(_req(drawing, tmp_path / "out", mode="batched"))
    review = IR.load_review(job)
    called = []
    top = tk.Toplevel(app)
    top.geometry("1200x620")
    p = SignatureReviewPanel(top, review, str(IR.default_base_rules()), on_recheck=lambda: called.append(1))
    p.pack(fill="both", expand=True)
    try:
        p.tree.selection_set("0")
        top.update()
        assert p.recheck_btn.winfo_ismapped() and p._image is None
        assert "withheld" in p.picture.cget("text") and "processing settings differ" in p.picture.cget("text")
        assert p.kinds.cget("values") in ("all plate kinds", ("all plate kinds",))
        assert "No examples or pictures for this row: pictures and evidence are withheld" in p.evidence.get("1.0", "end")
        p.recheck_btn.invoke()
        assert called == [1]
    finally:
        top.destroy()


def test_run_check_again_in_the_guided_review_restores_fitting_evidence(app, boxes, drawing, tmp_path):
    """Check → save a decision → export: the job's configuration now includes the decision, so the earlier check's
    pictures are withheld. Run check again makes a check with the job's configuration; its evidence is then shown."""
    dxf = tmp_path / "plan.dxf"
    dxf.write_bytes(Path(drawing).read_bytes())
    sh = app.shell
    sh.new_session()
    sh.set_source(dxf)
    sh.session.update_settings(out_root=str(tmp_path / "out"), overlays=False)
    _pump(app)
    if not sh.session.check_valid:
        sh.run_check()
        _pump(app)
    _decide(Path(sh.session.check["dir"]))
    sh.session.decisions_changed()
    sh.run_export("export")
    _pump(app)
    sh.show("review")
    panel = sh.pages["review"].panel
    assert panel is not None and panel.evidence_refused and panel.recheck_btn.winfo_manager() == "pack"   # (window hidden)
    assert "decision store revision 0 at the check, 1 for the job" in panel.evidence_note
    panel.recheck_btn.invoke()
    _pump(app)
    sh.show("review")
    panel = sh.pages["review"].panel
    assert panel is not None and not panel.evidence_refused and panel.recheck_btn.winfo_manager() == ""
    assert all(r.get("evidence") for r in panel.rows)
