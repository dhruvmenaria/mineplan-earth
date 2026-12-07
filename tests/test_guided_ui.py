"""The guided workflow in the main window (guided_ui.GuidedShell), through the real App on a virtual display:
fresh launch, choosing a drawing (automatic check, reused check), export → review → save → out of date → rebuild,
strict batches disclosed before a run, cancel keeping the shown result, DWG without a converter, and the step's primary
action and Cancel reachable at the default and minimum window sizes on every step."""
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


@pytest.fixture
def shell(app, tmp_path, monkeypatch):
    """A fresh session (as at launch), a private decision store, and recorded message boxes."""
    from tkinter import messagebox
    monkeypatch.setenv(IR.USER_DATA_ENV, str(tmp_path / "user_data"))
    seen = {"info": [], "warning": [], "error": [], "ask": [], "answers": []}

    def ask(title, text, **k):
        seen["ask"].append((title, text))
        return seen["answers"].pop(0) if seen["answers"] else True
    monkeypatch.setattr(messagebox, "showinfo", lambda t, m, **k: seen["info"].append((t, m)))
    monkeypatch.setattr(messagebox, "showwarning", lambda t, m, **k: seen["warning"].append((t, m)))
    monkeypatch.setattr(messagebox, "showerror", lambda t, m, **k: seen["error"].append((t, m)))
    monkeypatch.setattr(messagebox, "askyesno", ask)
    sh = app.shell
    sh.new_session()
    sh.boxes = seen
    yield sh
    _pump(app)
    import gc
    gc.collect()


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path_factory.mktemp("guided") / "plan.dxf")))


def _pump(app, timeout=600, settle=0.6):
    t0 = time.monotonic()
    app.update()
    while app.busy and time.monotonic() - t0 < timeout:
        app.update()
        time.sleep(0.05)
    t1 = time.monotonic()
    while time.monotonic() - t1 < settle:
        app.update()
        time.sleep(0.05)
    assert not app.busy


def _start(shell, drawing, tmp_path, **settings):
    shell.set_source(drawing)
    shell.session.update_settings(out_root=str(tmp_path / "out"), overlays=False, **settings)
    _pump(shell.app)


def _files(folder):
    return {p.relative_to(folder): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


def test_fresh_launch_shows_one_starting_action_and_no_result(shell):
    assert shell.current == "drawing" and shell.session.state == "empty"
    assert shell.primary_btn.cget("text") == "Choose drawing…"
    assert shell.app.header_state.get() == "No drawing chosen"
    assert str(shell.cancel_button["state"]) == "disabled"
    shell.show("results")
    assert "Choose a drawing first" in shell.pages["results"].banner.cget("text")
    assert all(str(b["state"]) == "disabled" for b in (shell.pages["results"].btn_folder, shell.pages["results"].btn_earth))
    assert not shell._marks()["results"] and not shell._marks()["checks"]
    shell.show("drawing")


def test_a_small_dxf_is_checked_automatically_and_the_check_is_reused(shell, drawing, tmp_path):
    shell.set_source(drawing)                   # the check starts by itself for a drawing below the batched threshold
    shell.session.update_settings(out_root=str(tmp_path / "out"))
    _pump(shell.app)
    if not shell.session.check_valid:           # the automatic start raced the output-folder change: start it here
        shell.run_check()
        _pump(shell.app)
    s = shell.session
    assert s.check_valid and s.state == "checks_ready" and shell.current == "checks"
    page = shell.pages["checks"]
    assert "Plates found: 3" in page.tiles.cget("text") and len(page.plates.get_children()) == 3
    assert page.issues.get_children() and "not clearance for export" in page.scope.cget("text")
    runs = sorted((tmp_path / "out" / "preflight").iterdir())
    shell.new_session()
    shell.set_source(drawing)                   # the same drawing and settings again: the check is reused, not rerun
    shell.session.update_settings(out_root=str(tmp_path / "out"))
    shell.load_cached_check()
    _pump(shell.app)
    assert shell.session.check_valid and sorted((tmp_path / "out" / "preflight").iterdir()) == runs
    shell.session.update_settings(strict=True)  # another setting: the check no longer applies
    assert not shell.session.check_valid and shell.primary_btn.cget("text") == "Check drawing"


def test_an_old_cached_review_is_regenerated_after_the_schema_upgrade(shell,drawing,tmp_path):
    from ibm_engine import pipeline
    import mineplan_job
    s=shell.session
    s.set_source(drawing)
    s.update_settings(out_root=str(tmp_path/'out'),overlays=False)
    req=s.request()
    rules,mapping,params,record=IR.prepare_run(req)
    old=pipeline.preflight(req.source,req.out_root,rules=rules,mapping=mapping,params=params,
                           request=record,log=lambda _:None)
    folder=Path(old['dir'])
    IR._atomic_json(folder/mineplan_job.CHECK_RESULT,{k:old.get(k) for k in ('dir','issues','path','plates','mode')})
    evidence=json.loads((folder/IR.EVIDENCE_FILE).read_text(encoding='utf-8'))
    evidence['schema']='mineplan-review-evidence/2'
    evidence['provenance']['evidence_schema']=evidence['schema']
    IR._atomic_json(folder/IR.EVIDENCE_FILE,evidence)
    shell.load_cached_check()
    assert s.check is None
    shell.run_check()
    _pump(shell.app)
    assert s.check_valid and s.check['dir']!=str(folder)
    fresh=json.loads((Path(s.check['dir'])/IR.EVIDENCE_FILE).read_text(encoding='utf-8'))
    assert fresh['schema']==IR.REUSABLE_EVIDENCE


def test_export_review_save_rebuild_through_the_steps(shell, drawing, tmp_path):
    _start(shell, drawing, tmp_path)
    shell.run_export("export")
    _pump(shell.app)
    s = shell.session
    first = s.job
    assert s.state == "completed" and shell.current == "results" and first is not None
    assert shell.app.last_output == str(IR.output_dir_of(first))
    fields = dict(IR.result_overview(first))
    assert "9 map item(s) kept unresolved" in fields["Unresolved items"]
    assert fields["Independent accuracy"].startswith("Not measured") and "Not computed" in fields["Classification coverage"]
    shell.show("review")
    panel = shell.pages["review"].panel
    assert panel is not None and len(panel.rows) == 2
    mystery = next(i for i, r in enumerate(panel.rows) if r["layer"] == "MYSTERY")
    panel.tree.selection_set(str(mystery))
    panel.feat.set("FENCE")
    panel._set()
    shell.app.update()
    assert s.state == "review_pending" and shell.primary_btn.cget("text") == "Save decisions and rebuild export"
    panel.by.insert(0, "Dhruv")
    before = _files(first)
    panel._save(False)                           # save only
    _pump(shell.app)
    assert s.state == "out_of_date" and "review decisions were saved" in s.job_reasons()[0]
    shell.show("results")
    assert "RESULTS NEED REBUILDING" in shell.pages["results"].banner.cget("text")
    assert shell.primary_btn.cget("text") == "Rebuild export"
    shell._primary()
    _pump(shell.app)
    second = s.job
    assert second != first and s.state == "completed" and IR.current_job(tmp_path / "out") == second
    assert _files(first) == before
    shown = {k: v.cget("text") for k, v in shell.pages["results"].values.items()}
    assert shown["After rebuild"].startswith("unresolved items 9 → 3")
    assert "3 map item(s) kept unresolved" in shown["Unresolved items"]


def test_strict_batches_are_disclosed_before_the_run(shell, drawing, tmp_path):
    _start(shell, drawing, tmp_path, strict=True)
    shell.show("export")
    assert "will NOT include" in shell.pages["export"].strict_note.cget("text")
    shell.boxes["answers"].append(False)
    shell.run_export("export")
    _pump(shell.app)
    (title, text), = shell.boxes["ask"]
    assert "combined all-year KMZ" in text and "Working_YearN" in text
    assert not (tmp_path / "out" / "jobs").exists() and shell.session.operation is None


def test_cancel_keeps_the_shown_result(shell, drawing, tmp_path, monkeypatch):
    _start(shell, drawing, tmp_path)
    shell.run_export("export")
    _pump(shell.app)
    first = shell.session.job
    cur = (tmp_path / "out" / "CURRENT.json").read_text(encoding="utf-8")
    from ibm_engine import kml as K
    real = K.KMLWriter.write_kmz_stream

    def write(self, *a, **k):
        shell.app.token.cancel()
        return real(self, *a, **k)
    monkeypatch.setattr(K.KMLWriter, "CHECK_EVERY", 1)
    monkeypatch.setattr(K.KMLWriter, "write_kmz_stream", write)
    shell.run_export("export")
    assert str(shell.cancel_button["state"]) == "normal"
    _pump(shell.app)
    s = shell.session
    assert s.state == "cancelled" and s.job == first
    assert (tmp_path / "out" / "CURRENT.json").read_text(encoding="utf-8") == cur
    assert "writing the KMZ of plate" in s.outcome["message"] and "The shown result is unchanged" in s.outcome["message"]
    assert "cancelled" in shell.activity.cget("text")


def test_dwg_without_a_converter_says_what_to_do(shell, tmp_path):
    dwg = tmp_path / "plan.dwg"
    dwg.write_bytes(b"AC1032 not a real drawing")
    shell.app.dwg.set("")
    ok, text = shell.pages["drawing"].dwg_status()
    if ok:
        pytest.skip("a DWG converter is installed on this machine")
    assert "No DWG converter is set up" in text and "Locate DWG converter" in text
    shell.set_source(dwg)
    shell.show("drawing")
    assert "NOT set up" in shell.pages["drawing"].facts["Type"].cget("text")
    shell.run_check()
    _pump(shell.app)
    assert shell.session.state == "failed" and shell.boxes["error"]
    assert "DWG" in shell.boxes["error"][-1][1] or "dwg2dxf" in shell.boxes["error"][-1][1]


def _clipped(top, widgets):
    top.update()
    out = []
    for w in widgets:
        x, y = w.winfo_rootx() - top.winfo_rootx(), w.winfo_rooty() - top.winfo_rooty()
        if not (w.winfo_ismapped() and x >= 0 and y >= 0 and x + w.winfo_width() <= top.winfo_width() + 1
                and y + w.winfo_height() <= top.winfo_height() + 1):
            out.append((str(w), w.cget("text") if "text" in w.keys() else "", x, y, w.winfo_width(), w.winfo_height()))
    return out


def test_primary_action_and_cancel_are_reachable_on_every_step(shell, drawing, tmp_path):
    _start(shell, drawing, tmp_path)
    shell.run_export("export")
    _pump(shell.app)
    app = shell.app
    app.attributes("-alpha", 0.0)
    app.deiconify()
    app.update()
    try:
        default_size, minimum = app.default_size, tuple(app.wm_minsize())
        for name in ("drawing", "checks", "review", "export", "results"):
            shell.show(name)
            for w, h in (default_size, minimum, (1366, 728)):
                app.geometry(f"{w}x{h}")
                bad = _clipped(app, [shell.primary_btn, shell.cancel_button])
                assert not bad, (name, (w, h), bad)
        shell.show("review")
        panel = shell.pages["review"].panel
        for w, h in (minimum, (1366, 728)):
            app.geometry(f"{w}x{h}")
            bad = _clipped(app, [panel.save_btn, panel.save_only_btn, panel.assign_btn, panel.by, panel.kinds,
                                 panel.enlarge_btn, panel.picture, panel.evidence, panel.clear_btn, panel.caption])
            assert not bad, ((w, h), bad)
        panel._panes_set = False                                     # the allocation made for 1366 x 728
        panel._allocate_panes()
        app.update()
        widths = [panel.split.sashpos(0), panel.split.sashpos(1) - panel.split.sashpos(0),
                  panel.split.winfo_width() - panel.split.sashpos(1)]
        assert widths[2] > widths[1] and widths[2] >= 380, widths    # the evidence text gets the most room
        app.geometry(f"{default_size[0]}x{default_size[1]}")
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)
        shell.show("drawing")


def test_review_before_the_first_export_applies_to_that_export(shell, drawing, tmp_path):
    """Checks → Review → Save decisions and export: the first export already uses the decisions (one export saved)."""
    _start(shell, drawing, tmp_path)
    if not shell.session.check_valid:
        shell.run_check()
        _pump(shell.app)
    assert shell.session.check_valid and shell.primary_btn.cget("text") == "Next: Review"
    shell._primary()
    panel = shell.pages["review"].panel
    assert panel is not None and panel.save_btn.cget("text") == "Save decisions and export"
    assert "Found by the check (no export yet)" in shell.pages["review"].state.cget("text")
    mystery = next(i for i, r in enumerate(panel.rows) if r["layer"] == "MYSTERY")
    panel.tree.selection_set(str(mystery))
    panel.feat.set("FENCE")
    panel._set()
    panel.by.insert(0, "Dhruv")
    shell.app.update()
    assert shell.primary_btn.cget("text") == "Save decisions and export"
    shell._primary()
    _pump(shell.app)
    s = shell.session
    assert s.state == "completed" and s.job is not None and shell.current == "results"
    assert IR.job_summary(s.job)["unresolved_items"] == 3
    assert (json.loads((s.job / "job.json").read_text(encoding="utf-8"))["request"]["rules"]["user_decisions_applied"] == 1)


def test_export_with_unsaved_review_decisions_asks_first(shell, drawing, tmp_path):
    _start(shell, drawing, tmp_path)
    if not shell.session.check_valid:
        shell.run_check()
        _pump(shell.app)
    shell.show("review")
    panel = shell.pages["review"].panel
    panel.tree.selection_set("0")
    panel.feat.set("FENCE")
    panel._set()
    assert shell.session.pending_decisions == 1
    shell.boxes["answers"].append(False)
    shell.run_export("export")
    _pump(shell.app)
    (title, text), = shell.boxes["ask"]
    assert title == "Unsaved review decisions" and "will not use them" in text
    assert shell.current == "review" and not (tmp_path / "out" / "jobs").exists()


def test_every_step_says_what_is_active_and_results_say_what_opens(shell, drawing, tmp_path):
    from guided_ui import context_lines
    first, second = context_lines(shell.session)
    assert first == "No drawing chosen" and "IBM mining-plan engine" in second and "(experimental)" in second
    private = tmp_path / "plan.dxf"                                # its modification time is changed below
    private.write_bytes(Path(drawing).read_bytes())
    _start(shell, private, tmp_path)
    if not shell.session.check_valid:
        shell.run_check()
        _pump(shell.app)
    first, second = context_lines(shell.session)
    assert "Drawing: plan.dxf" in first and "Job: none yet" in first and "Unresolved in the check: 9" in first
    assert "Rules: default_template.json + no saved decisions yet" in second and str(tmp_path / "out") in second
    shell.show("review")
    panel = shell.pages["review"].panel
    panel.tree.selection_set("0")
    panel.feat.set("FENCE")
    panel._set()
    assert "1 review assignment(s) NOT SAVED" in shell.context.cget("text")
    panel._clear()
    shell.run_export("export")
    _pump(shell.app)
    text = shell.context.cget("text")
    assert f"Job: {shell.session.job.name} (current)" in text and "Unresolved: 9" in text
    res = shell.pages["results"]
    out = IR.output_dir_of(shell.session.job)
    assert f"Open output folder opens: {out}" in res.opens.cget("text")
    assert "PROPOSED_ALL_YEAR_COMBINED" in res.opens.cget("text")
    (Path(shell.session.source)).touch()                           # the drawing changes outside the app
    shell.session._changed("external")
    assert "(NEEDS REBUILDING)" in shell.context.cget("text")
    shell.show("advanced")
    assert "rules and decisions of the guided steps are not used here" in shell.context.cget("text")
    shell.show("drawing")
