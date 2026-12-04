"""Regression for the owner's reported journey (4 December 2026): add drawing → IBM window → convert all plates → review
signatures → select all → save → … and the coverage figure did not change.

Through the real App and IBM window (withdrawn), this checks that:
* selecting rows and saving saves nothing and says why — never a "saved" message for a save of nothing;
* one category for several selected rows needs a confirmation naming what they cover;
* a save marks the shown IBM result "needs rebuilding", and the rule-library file is not written;
* Rebuild runs the same job request again (same drawing, rules, settings) and the corresponding IBM output and its
  unresolved count change; the previous job is kept and CURRENT.json moves to the new one;
* the main converter's summary says that IBM decisions are not part of its coverage figure."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
import ibm_review as IR  # noqa: E402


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


@pytest.fixture(autouse=True)
def own_decision_store(tmp_path, monkeypatch):
    """Saved decisions persist for the same drawing; each journey starts with an empty store of its own."""
    monkeypatch.setenv(IR.USER_DATA_ENV, str(tmp_path / "user_data"))


@pytest.fixture
def boxes(monkeypatch):
    """Record every message box the IBM window and its review show; askyesno answers from the queue (default yes)."""
    import ibm_dialog
    seen = {"info": [], "warning": [], "error": [], "ask": [], "answers": []}

    def ask(title, text, **k):
        seen["ask"].append((title, text))
        return seen["answers"].pop(0) if seen["answers"] else True
    monkeypatch.setattr(ibm_dialog.messagebox, "showinfo", lambda t, m, **k: seen["info"].append((t, m)))
    monkeypatch.setattr(ibm_dialog.messagebox, "showwarning", lambda t, m, **k: seen["warning"].append((t, m)))
    monkeypatch.setattr(ibm_dialog.messagebox, "showerror", lambda t, m, **k: seen["error"].append((t, m)))
    monkeypatch.setattr(ibm_dialog.messagebox, "askyesno", ask)
    return seen


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path_factory.mktemp("journey") / "plan.dxf")))


def _pump(app, timeout=600):
    t0 = time.monotonic()
    app.update()
    while app.busy and time.monotonic() - t0 < timeout:
        app.update()
        time.sleep(0.05)
    t1 = time.monotonic()
    while time.monotonic() - t1 < 0.6:                     # let the window's own watcher run once more
        app.update()
        time.sleep(0.05)
    assert not app.busy


def _window(app, dxf, out, mode):
    from ibm_dialog import MODES, IBMDialog
    app.file.set(str(dxf))
    d = IBMDialog(app)
    d.withdraw()
    d.output.set(str(out))
    d.mode.set(next(m for m, v in MODES if v == mode))
    d.overlays.set(False)
    return d


def _files(folder):
    return {p.relative_to(folder): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_owner_journey_review_save_rebuild(app, boxes, drawing, tmp_path, mode):
    shipped = IR.default_base_rules().read_bytes()
    out = tmp_path / "out"
    d = _window(app, drawing, out, mode)
    try:
        d._convert()
        _pump(app)
        first = d.job_dir
        assert first is not None and "✓ Current result" in d.state_info.get() and "9 unresolved item(s)" in d.state_info.get()
        assert str(d.sig_btn["state"]) == "normal" and str(d.rebuild_btn["state"]) == "disabled"   # current: nothing to rebuild

        # review signatures → select all → save (no category chosen)
        r = d._review()
        assert r is not None and len(r.rows) == 2         # batched jobs are reviewable too
        r.tree.selection_set(r.tree.get_children())
        r.by.insert(0, "Dhruv")
        r._save(True)
        app.update()
        (title, text), = boxes["warning"]
        assert title == "Nothing saved" and "No decision was saved." in text and "Selecting rows does not decide them" in text
        assert r.winfo_exists() and not app.busy and d.job_dir == first          # nothing rebuilt, nothing stale
        assert "✓ Current result" in d.state_info.get()
        assert not (Path(IR.user_data_dir()) / "ibm_rules").exists()

        # one category for both selected rows: the confirmation names the scope; answering No changes nothing
        r.feat.set("FENCE")
        boxes["answers"].append(False)
        r._set()
        (title, text), = boxes["ask"]
        assert "2 signature row(s), 9 item(s)" in text and "MYSTERY" in text and "ODDITY" in text
        assert all(not row["feature"] for row in r.rows)

        # decide only the row the reviewer is sure about
        mystery = next(i for i, row in enumerate(r.rows) if row["layer"] == "MYSTERY")
        r.tree.selection_set(str(mystery))
        r._set()
        assert "1 row(s) assigned (6 item(s))" in r.pending.get() and "1 row(s) will stay unresolved" in r.pending.get()
        r._save(False)                                    # save only: the result is marked, not rebuilt
        app.update()
        assert not r.winfo_exists()
        shown = d.text.get("1.0", "end")
        assert "Saved 1 decision(s) covering 6 item(s)" in shown and "Skipped: 1 row(s)" in shown
        assert "RESULTS NEED REBUILDING" in d.state_info.get() and "review decisions were saved" in d.state_info.get()
        assert str(d.rebuild_btn["state"]) == "normal"
        assert IR.default_base_rules().read_bytes() == shipped          # the shipped library is only read
        before = _files(first)

        # rebuild the same job: its request, now with the saved decision
        d.rebuild()
        _pump(app)
        second = d.job_dir
        assert second != first and IR.current_job(out) == second
        assert _files(first) == before                     # the previous job is kept as it was
        assert "✓ Current result" in d.state_info.get() and "3 unresolved item(s)" in d.state_info.get()
        assert str(d.rebuild_btn["state"]) == "disabled"
        shown = d.text.get("1.0", "end")
        assert f"Rebuilt job {first.name} as job {second.name}" in shown and ": 9 → 3." in shown
        assert app.last_output == str(IR.output_dir_of(second))       # Open last export follows the rebuilt job
        req1, req2 = IR.request_of_job(first), IR.request_of_job(second)
        assert (req1.source, req1.params, req1.rules_base, req1.overlays) == (req2.source, req2.params, req2.rules_base, req2.overlays)
        assert [row["layer"] for row in IR.load_review(second).rows] == ["ODDITY"]
        assert not boxes["error"], boxes["error"]
    finally:
        d.destroy()


def test_main_converter_summary_says_ibm_decisions_are_not_in_its_coverage(app):
    result = {"output": "x.kmz", "report_path": "x.report.json", "report": {
        "mineplan_earth": {"features_exported": 3, "altitude_mode": "clampToGround", "layer_counts": {},
                           "wgs84_bounds": [0, 0, 0, 0], "notes": []},
        "quality_metrics": {"classification_coverage_out_of_100": 87.49}}}
    text = app._summary(result)
    assert "Classification coverage: 87.49/100" in text
    assert "IBM signature decisions are not used by this converter" in text
