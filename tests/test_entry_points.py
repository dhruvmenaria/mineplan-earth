"""The low-memory path through the real entry points: cli.py (ibm-export, ibm-large-probe) as a subprocess and the
app's IBM window (App + IBMDialog, withdrawn), including cancellation from the app. Tiled extraction is the default
in batched mode and switches the plate store on; --no-tiles / the app checkbox opt out; the effective settings are
logged and recorded; strict batches stay explicit about what they leave out."""
from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.checks import output_hashes  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402


def _cli(*args, timeout=600):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, str(ROOT / "cli.py"), *map(str, args)], cwd=ROOT, env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p


def _export(dxf, out, *flags):
    p = _cli("ibm-export", dxf, out, "--mode", "batched", "--batch-mb", "0.05", "--no-overlays", *flags)
    assert p.returncode in (0, 3), p.stdout[-2000:] + p.stderr[-4000:]
    res = json.loads(p.stdout[p.stdout.index("{"):])
    outp = Path(res["output"])
    return outp, json.loads((outp / "run_manifest.json").read_text(encoding="utf-8")), (outp / "QA_REPORT.md").read_text(encoding="utf-8")


def _deliverables(out):
    return {k: v for k, v in output_hashes(out).items() if not k.startswith("batches/")}


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    return SYN.make_plan(str(tmp_path_factory.mktemp("ep") / "plan.dxf"))


def test_cli_default_batched_uses_tiles_and_records_it(plan, tmp_path):
    out, man, qa = _export(plan, tmp_path / "default")
    assert man["params"]["tile_extraction"] is True and man["params"]["plate_store"] is True
    assert "Memory settings: batched" in qa and "tiled extraction ON" in qa and "plate store ON" in qa
    off, man2, qa2 = _export(plan, tmp_path / "notiles", "--no-tiles")
    assert man2["params"]["tile_extraction"] is False and man2["params"]["plate_store"] is False
    assert "tiled extraction OFF" in qa2
    assert _deliverables(out) == _deliverables(off)            # opting out changes memory use, not the deliverables


def test_cli_strict_batches_is_explicit(plan, tmp_path):
    out, man, qa = _export(plan, tmp_path / "strict", "--strict-batches")
    assert man["params"]["batched_combined"] is False
    files = man["statuses"]["files"]
    assert files["complete"] is False and files["omitted"] and "strict batches" in files["omitted"][0]
    assert "NO — job incomplete" in qa and "not produced (strict batches" in qa
    assert "strict batches ON" in qa
    assert not (out / "PROPOSED_ALL_YEAR_COMBINED").exists()


def test_cli_probe_pass_a(plan, tmp_path):
    for flags, tiled in (((), True), (("--no-tiles",), False)):
        d = tmp_path / ("t" if tiled else "n")
        p = _cli("ibm-large-probe", plan, d, "--until", "passA", "--batch-mb", "0.05", *flags)
        assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
        rep = (d / "PROBE_REPORT.md").read_text(encoding="utf-8")
        assert "completed" in rep
        assert ("bulk MB (read in tiles)" in rep) == tiled


def test_combined_grouping_and_overlays(plan, tmp_path):
    """Default (non-strict) grouping of reference + year plates, overlays on: tiled and whole-batch runs give the
    same deliverables and both write the overlay pictures."""
    kw = dict(batched_mode="batched", batch_mb=0.05, batched_combined=True)
    a = run(plan, tmp_path / "tiled", params=dataclasses.replace(DEFAULT, **kw), log=lambda s: None, overlays=True)
    b = run(plan, tmp_path / "whole", params=dataclasses.replace(DEFAULT, tile_extraction=False, **kw), log=lambda s: None, overlays=True)
    assert a.get("combined") and b.get("combined")
    assert _deliverables(a["out"]) == _deliverables(b["out"])
    pa = sorted(p.name for p in Path(a["out"]).rglob("*.png") if "batches" not in p.parts)
    pb = sorted(p.name for p in Path(b["out"]).rglob("*.png") if "batches" not in p.parts)
    assert pa and pa == pb


# ------------------------------------------------------------------ the app's IBM window
@pytest.fixture(scope="module")
def _app_instance():
    """One App for the module: Tk can fail to start a second interpreter in the same process ("invalid command name
    tcl_findLibrary"), which must not turn into a skipped app check. Only a missing display skips."""
    tk = pytest.importorskip("tkinter")
    import app as appmod
    try:
        a = appmod.App()
    except tk.TclError as exc:
        if "display" in str(exc).lower():                          # no display (headless CI)
            pytest.skip(f"no display for Tk: {exc}")
        raise
    a.withdraw()
    yield a
    try:
        a.destroy()
    except Exception:
        pass


@pytest.fixture
def app(_app_instance, monkeypatch):
    import app as appmod
    import ibm_dialog
    errors = []
    monkeypatch.setattr(appmod.messagebox, "showerror", lambda *x, **k: errors.append(x))
    monkeypatch.setattr(ibm_dialog.messagebox, "showerror", lambda *x, **k: errors.append(x))
    _app_instance._test_errors = errors
    assert not _app_instance.busy
    yield _app_instance
    # free closed windows' Tk variables here, on the main thread: left to the cycle collector they can be freed in a later
    # test's worker thread, where Tk refuses the call because these tests pump update() instead of running mainloop()
    import gc
    gc.collect()


def _dialog(app, dxf, out):
    from ibm_dialog import MODES, IBMDialog
    app.file.set(str(dxf))
    d = IBMDialog(app)
    d.withdraw()
    d.output.set(str(out))
    d.mode.set(next(m for m, v in MODES if v == "batched"))
    d.overlays.set(False)
    return d


def _pump(app, timeout=600):
    t0 = time.monotonic()
    app.update()
    while app.busy and time.monotonic() - t0 < timeout:
        app.update()
        time.sleep(0.05)
    app.update()
    assert not app.busy, "the app did not finish"


def test_app_converts_with_tiles(app, plan, tmp_path):
    d = _dialog(app, plan, tmp_path / "app_out")
    assert d.params().tile_extraction is True
    d._convert()
    _pump(app)
    assert not app._test_errors, app._test_errors
    man = json.loads((Path(d.last_out) / "run_manifest.json").read_text(encoding="utf-8"))
    assert man["params"]["tile_extraction"] is True and man["params"]["plate_store"] is True
    assert "tiled extraction ON" in (Path(d.last_out) / "QA_REPORT.md").read_text(encoding="utf-8")


def test_app_opt_out_and_strict(app, plan):
    from ibm_dialog import IBMDialog
    app.file.set(str(plan))
    d = IBMDialog(app)
    d.withdraw()
    d.tiles.set(False)
    d.strict.set(True)
    p = d.params()
    assert p.tile_extraction is False and p.batched_combined is False


def test_app_cancel_during_tiles_releases_everything(app, plan, tmp_path, monkeypatch):
    from ibm_engine import plate_store as PS
    from ibm_engine.classify import Classifier
    stores = []
    real_init = PS.PlateStore.__init__

    def init(self, *a, **k):
        real_init(self, *a, **k)
        stores.append(self)
    monkeypatch.setattr(PS.PlateStore, "__init__", init)
    real = Classifier.add_prebuilt

    def add_prebuilt(self, *a, **k):
        real(self, *a, **k)
        app.token.cancel()          # what the Cancel button does (on the main thread; the status text is set there too)
    monkeypatch.setattr(Classifier, "add_prebuilt", add_prebuilt)
    d = _dialog(app, plan, tmp_path / "cancel_out")
    d._convert()
    assert str(d.cancel_btn["state"]) == "normal"
    _pump(app)
    assert app.status.get() == "Cancelled."
    assert stores and all(S.db is None and not Path(S.path).exists() for S in stores)
    jobs = list((tmp_path / "cancel_out" / "jobs").iterdir())
    meta = json.loads((jobs[0] / "job.json").read_text(encoding="utf-8"))
    assert meta["status"] == "cancelled" and not (jobs[0] / "batch_work").exists()
    assert meta["stopped_while"].startswith("batch 1 pass B: reading the bulk in tiles")
    _settle(app)
    shown = d.text.get("1.0", "end")                    # the window says what happened, not the previous result
    assert "CANCELLED — nothing from this run was published" in shown and meta["stopped_while"] in shown
    assert "no published result in this output folder yet" in shown and str(jobs[0]) in shown
    assert str(d.cancel_btn["state"]) == "disabled"


def _settle(app, seconds=1.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        app.update()
        time.sleep(0.05)


def test_app_cancel_after_a_success_keeps_and_names_the_current_result(app, plan, tmp_path, monkeypatch):
    from ibm_engine import kml as K
    d = _dialog(app, plan, tmp_path / "keep_out")
    d._convert()
    _pump(app)
    cur = json.loads((tmp_path / "keep_out" / "CURRENT.json").read_text(encoding="utf-8"))
    real = K.KMLWriter.write_kmz_stream

    def write(self, *a, **k):
        app.token.cancel()                                # Cancel pressed while a plate KMZ is being written
        return real(self, *a, **k)
    monkeypatch.setattr(K.KMLWriter, "CHECK_EVERY", 1)
    monkeypatch.setattr(K.KMLWriter, "write_kmz_stream", write)
    d._convert()
    _pump(app)
    _settle(app)
    assert app.status.get() == "Cancelled."
    assert json.loads((tmp_path / "keep_out" / "CURRENT.json").read_text(encoding="utf-8")) == cur
    shown = d.text.get("1.0", "end")
    assert "CANCELLED" in shown and "writing the KMZ of plate" in shown and f"The current result is unchanged: job {cur['job_id']}" in shown


def test_closing_the_ibm_window_during_a_run_keeps_the_app_working(app, plan, tmp_path):
    """The run goes on after its window is closed; when it finishes the main window shows the result, and the app's
    event loop keeps working (a callback on a destroyed window used to stop it: the app then hung on 'Working...')."""
    d = _dialog(app, plan, tmp_path / "closed_out")
    d._convert()
    d.destroy()
    _pump(app)
    _settle(app, 0.5)
    assert app.status.get().startswith("IBM export"), app.status.get()
    assert json.loads((tmp_path / "closed_out" / "CURRENT.json").read_text(encoding="utf-8"))["job_id"]
    seen = []
    app._run(lambda token, log, progress: 42, seen.append)        # the next operation still completes
    _pump(app, timeout=30)
    _settle(app, 0.3)
    assert seen == [42]


def test_ibm_window_says_why_a_year_file_is_missing(app, tmp_path):
    """The window lists only the first 30 issues (🔴 first), which on a big drawing cut the Year II review item. A year
    shapefile that was not produced is now named on its own line as a review item, not as absent working or a failure."""
    import ezdxf
    from test_year_status import PLATES, _year2_ring
    dxf = SYN.make_plan(str(tmp_path / "y.dxf"), plates=PLATES)
    doc = ezdxf.readfile(dxf)
    doc.modelspace().delete_entity(_year2_ring(doc))
    doc.saveas(dxf)
    d = _dialog(app, dxf, tmp_path / "y_out")
    try:
        d._convert()
        _pump(app)
        _settle(app, 0.3)
        assert not app._test_errors, app._test_errors
        shown = d.text.get("1.0", "end")
        assert "Year shapefiles not produced" in shown and "not evidence of no working" in shown
        line = next(ln.strip() for ln in shown.splitlines() if ln.strip().startswith("🟡 Working_Year2"))
        assert "year working not recognised: review required" in line, line
        issues = [ln.strip() for ln in shown.splitlines() if ln.startswith("  🔴") or ln.startswith("  🟡 ") and "—" in ln
                  and not ln.strip().startswith("🟡 Working_Year")]
        first_yellow = next(ln for ln in issues if ln.startswith("🟡"))
        assert first_yellow.startswith("🟡 Year working not recognised"), first_yellow   # right after the 🔴 items
        assert "no mining activity" not in shown
    finally:
        d.destroy()


def test_ibm_window_is_reused_and_its_options_fit(app):
    d1 = app._ibm_plan()
    d2 = app._ibm_plan()
    try:
        assert d1 is d2                                   # a second click brings the window back, never a second window
        d1.update_idletasks()
        width = 860 - 2 * 14                              # default geometry minus the body padding
        assert all(r.winfo_reqwidth() <= width for r in d1.option_rows), [r.winfo_reqwidth() for r in d1.option_rows]
    finally:
        d1.destroy()
    d3 = app._ibm_plan()                                  # closed: the next click opens a fresh one
    assert d3 is not d1
    d3.destroy()


def test_app_preflight_writes_under_the_output_folder_in_the_chosen_mode(app, plan, tmp_path):
    """Validation F5/F8: the window's pre-flight uses the same mode options as Convert (batched here) and writes into
    <output folder>/preflight/<id>/, never beside the drawing; a second check keeps the first report."""
    src_dir = Path(plan).parent
    listing = sorted(os.listdir(src_dir))
    d = _dialog(app, plan, tmp_path / "pf_out")
    for _ in range(2):
        d._preflight()
        _pump(app)
        _settle(app, 0.5)
    assert not app._test_errors, app._test_errors
    runs = sorted((tmp_path / "pf_out" / "preflight").iterdir())
    assert len(runs) == 2 and all(list(r.glob("plan_DWG_CORRECTIONS.md")) for r in runs)
    meta = json.loads((runs[-1] / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "completed" and meta["mode"] == "batched"
    assert sorted(os.listdir(src_dir)) == listing                    # nothing written beside the drawing
    shown = d.text.get("1.0", "end")
    assert "Mode: batched" in shown and str(runs[-1]) in shown
    assert "not clearance for export" in shown and "Checked only by a conversion" in shown      # review: scope visible
    assert meta["checks"]["deferred_to_export"]
    d.destroy()


def test_app_preflight_cancel_says_where_it_stopped(app, plan, tmp_path, monkeypatch):
    from ibm_engine.classify import Classifier
    real = Classifier.add_prebuilt

    def add_prebuilt(self, *a, **k):
        real(self, *a, **k)
        app.token.cancel()
    monkeypatch.setattr(Classifier, "add_prebuilt", add_prebuilt)
    d = _dialog(app, plan, tmp_path / "pf_cancel")
    d._preflight()
    _pump(app)
    _settle(app)
    runs = list((tmp_path / "pf_cancel" / "preflight").iterdir())
    meta = json.loads((runs[0] / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "cancelled" and meta["stopped_while"].startswith("batch 1 checks: reading the bulk in tiles")
    assert not (runs[0] / "batch_work").exists()
    shown = d.text.get("1.0", "end")
    assert "Pre-flight check CANCELLED while: " + meta["stopped_while"] in shown and str(runs[0]) in shown
    d.destroy()


# ------------------------------------------------------------------ window layouts (validation F6, F7)
def _shown(top):
    """Map top invisibly (alpha 0) so the window manager lays it out; returns a function that restores it."""
    top.attributes("-alpha", 0.0)
    top.deiconify()
    top.update()

    def restore():
        top.withdraw()
        top.attributes("-alpha", 1.0)
    return restore


def _clipped(top, widgets):
    """Widgets that are not mapped or not wholly inside top's client area."""
    top.update()
    out = []
    for w in widgets:
        x, y = w.winfo_rootx() - top.winfo_rootx(), w.winfo_rooty() - top.winfo_rooty()
        if not (w.winfo_ismapped() and x >= 0 and y >= 0 and x + w.winfo_width() <= top.winfo_width() + 1
                and y + w.winfo_height() <= top.winfo_height() + 1):
            out.append((str(w), w.cget("text") if "text" in w.keys() else "", x, y, w.winfo_width(), w.winfo_height()))
    return out


def _sizes(top):
    """The size the window opens at (fit_window) and its minimum size."""
    return top.default_size, tuple(top.wm_minsize())


def test_main_window_actions_and_status_are_visible_at_default_and_minimum_size(app):
    restore = _shown(app)
    app.shell.show("advanced")                  # the main converter's actions are on the Advanced page of the shell
    try:
        default_size, minimum = _sizes(app)
        actions = [w for w, _ in app.action_row.items] + [app.cancel_button]
        for w, h in (default_size, minimum):
            app.geometry(f"{w}x{h}")
            assert not _clipped(app, actions), ((w, h), _clipped(app, actions))
        assert len(app.action_row.rows()) >= 2                  # at the minimum width the actions wrap, none is hidden
        app.geometry(f"{default_size[0]}x{default_size[1]}")
    finally:
        app.shell.show("drawing")
        restore()


def test_ibm_window_actions_are_visible_at_default_and_minimum_size(app):
    restore_app = _shown(app)                  # the IBM window is transient to the main window: mapped only with it
    d = app._ibm_plan()
    try:
        restore = _shown(d)
        default_size, minimum = _sizes(d)
        for w, h in (default_size, minimum):
            d.geometry(f"{w}x{h}")
            bad = _clipped(d, [w_ for w_, _ in d.action_row.items])
            assert not bad, ((w, h), bad)
        assert len(d.action_row.rows()) >= 2 or minimum[0] >= sum(w_.winfo_reqwidth() for w_, _ in d.action_row.items)
        restore()
    finally:
        d.destroy()
        restore_app()


def test_signature_review_form_is_visible_at_default_and_minimum_size(app, tmp_path):
    from ibm_dialog import SignatureReview
    from ibm_engine.pipeline import RULES_DIR
    rows = [{"count": 30 - i, "type": "LWPOLYLINE", "layer": "0", "aci": i, "lt_class": "CONT", "plates": {"5A": ["1A"]}}
            for i in range(40)]                                  # more rows than fit: the table scrolls
    rules = tmp_path / "rules.json"
    rules.write_text((RULES_DIR / "default_template.json").read_text(encoding="utf-8"), encoding="utf-8")
    r = SignatureReview(app, rows, str(rules))
    try:
        restore = _shown(r)
        default_size, minimum = _sizes(r)
        form = [w_ for w_, _ in r.form_row.items] + [r.by, r.save_btn]
        for w, h in (default_size, minimum):
            r.geometry(f"{w}x{h}")
            assert not _clipped(r, form), ((w, h), _clipped(r, form))
            assert r.tree.winfo_height() > 60                   # the table keeps some rows
        restore()
    finally:
        r.destroy()
