"""Review before the first export, with the check's evidence: rows carry examples, pictures and facts; a job's review
uses the evidence of the same drawing's check; the panel shows pictures (fitted, enlargeable) and the evidence text;
decisions can be limited to one plate kind ('Applies on'); without evidence the review says why and what to do."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
import ibm_review as IR  # noqa: E402
from ibm_engine import pipeline, review_evidence as RE  # noqa: E402


@pytest.fixture(autouse=True)
def own_store(tmp_path, monkeypatch):
    monkeypatch.setenv(IR.USER_DATA_ENV, str(tmp_path / "user_data"))


def _drawing(path):
    dxf = SYN.add_unknown_signatures(SYN.make_plan(str(path)))
    doc = ezdxf.readfile(dxf)
    doc.modelspace().add_lwpolyline([(60, 150), (90, 150), (90, 175), (60, 175)], close=True,
                                    dxfattribs={"layer": "MYSTERY", "color": 33})
    t = doc.modelspace().add_text("FENCE?", height=2.5, dxfattribs={"layer": "TEXT"})
    t.set_placement((150, 40))
    doc.saveas(dxf)
    return dxf


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return _drawing(tmp_path_factory.mktemp("rbe") / "plan.dxf")


def _check(dxf, out, **kw):
    return Path(pipeline.preflight(dxf, out, log=lambda s: None, **kw)["dir"])


def test_a_check_review_carries_its_evidence(drawing, tmp_path):
    review = IR.load_review(_check(drawing, tmp_path / "out"))
    assert review.evidence_note == "made by this check" and all(r.get("evidence") for r in review.rows)
    mystery = next(r for r in review.rows if r["layer"] == "MYSTERY")
    pics = IR.evidence_pictures(mystery)
    assert pics and all(p.is_file() for _c, p, _n in pics if p is not None)
    assert pics[0][0].startswith("Plate ") and any(c.startswith("Example A") for c, _p, _n in pics)
    assert IR.evidence_status(mystery) == "⚠ mixed" and IR.row_plate_kinds(mystery) == ["surface", "year"]
    text = "\n".join(IR.describe_evidence(mystery, review.evidence_note))
    assert "This row is 7 objects of one style" in text and "applies it to all 7 objects" in text
    assert "⚠ Possible ambiguity: its objects have different shapes (closed outline, open line)" in text
    assert '"FENCE?"' in text                                         # a text written next to an example
    assert "Leave unresolved keeps these objects in the export" in text and "Handles: plate 1:" in text
    assert "suggest" not in text.lower().replace("not a suggestion", "")


def test_one_object_and_rows_without_evidence_are_explained(drawing, tmp_path):
    one = {"type": "CIRCLE", "layer": "X", "aci": 1, "lt_class": "CONT", "count": 1, "plates": {"2": ["1AF"]}}
    text = "\n".join(IR.describe_evidence(one, "this check has no review evidence (it was made by an earlier version)"))
    assert "This row is ONE object" in text and "No examples or pictures for this row: this check has no review evidence" in text
    assert "an export with overlay pictures on draws each plate with them in red" in text and "Handles: plate 2: 1AF" in text
    old = _check(drawing, tmp_path / "old", evidence=False)            # a check made without evidence
    review = IR.load_review(old)
    assert not any(r.get("evidence") for r in review.rows) and "has no review evidence" in review.evidence_note


def test_a_job_review_uses_the_evidence_of_the_same_drawings_check(drawing, tmp_path):
    out = tmp_path / "out"
    check = _check(drawing, out)
    R = pipeline.run(drawing, out, overlays=False, log=lambda s: None)
    review = IR.load_review(R["job_dir"])
    assert review.evidence_dir == str(check) and "same drawing and configuration" in review.evidence_note
    assert all(r.get("evidence") for r in review.rows)
    other = tmp_path / "other.dxf"
    other.write_bytes(Path(drawing).read_bytes() + b"\n999\nchanged\n")    # another drawing (other bytes) in that folder
    R2 = pipeline.run(other, out, overlays=False, log=lambda s: None)
    review2 = IR.load_review(R2["job_dir"])
    assert review2.evidence_dir is None and "no check of this drawing" in review2.evidence_note


# ------------------------------------------------------------------ the panel and the guided steps (Tk)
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
    seen = {"info": [], "warning": [], "error": [], "ask": []}
    monkeypatch.setattr(messagebox, "showinfo", lambda t, m, **k: seen["info"].append((t, m)))
    monkeypatch.setattr(messagebox, "showwarning", lambda t, m, **k: seen["warning"].append((t, m)))
    monkeypatch.setattr(messagebox, "showerror", lambda t, m, **k: seen["error"].append((t, m)))
    monkeypatch.setattr(messagebox, "askyesno", lambda t, m, **k: seen["ask"].append((t, m)) or True)
    yield seen
    import gc
    gc.collect()                      # free closed windows' Tk objects here, on the Tk thread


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


def _panel(app, rows_source, rules=None):
    from review_panel import SignatureReviewPanel
    import tkinter as tk
    top = tk.Toplevel(app)
    top.geometry("1200x620")
    p = SignatureReviewPanel(top, rows_source, rules or str(IR.default_base_rules()))
    p.pack(fill="both", expand=True)
    top.update()
    return top, p


def test_the_panel_shows_pictures_evidence_and_limits_decisions_to_a_plate_kind(app, boxes, drawing, tmp_path):
    review = IR.load_review(_check(drawing, tmp_path / "out"))
    top, p = _panel(app, review)
    try:
        i = next(n for n, r in enumerate(p.rows) if r["layer"] == "MYSTERY")
        p.tree.selection_set(str(i))
        top.update()
        assert p._image is not None and p.caption.cget("text").startswith("Plate ")
        assert "This row is 7 objects" in p.evidence.get("1.0", "end")
        p._step(1)
        p._step(1)
        assert p.caption.cget("text").startswith("Example A") and p._image is not None
        big = p._enlarge()
        assert big is not None and big.winfo_exists()
        big.destroy()
        assert p.kinds.cget("values") == ("all plate kinds", "surface plates only", "year plates only")
        p.feat.set("FENCE")
        p.kinds.set("year plates only")
        p._set()
        assert p.rows[i]["plate_kinds"] == ["year"] and p.tree.item(str(i), "values")[-1] == "drawing · year only"
        p._clear()
        assert p.rows[i]["feature"] == "" and p.rows[i]["plate_kinds"] is None
        odd = next(n for n, r in enumerate(p.rows) if r["layer"] == "ODDITY")
        p.rows[odd]["evidence"]["plate_kinds"] = ["surface"]                # a row with no year plates
        p.tree.selection_set(str(odd))
        p.kinds.configure(values=("all plate kinds", "year plates only"))
        p.kinds.set("year plates only")
        p._set()
        assert boxes["info"] and "would never apply" in boxes["info"][-1][1] and not p.rows[odd]["feature"]
    finally:
        top.destroy()


def test_a_row_without_evidence_says_why_in_the_panel(app, boxes, drawing, tmp_path):
    review = IR.load_review(_check(drawing, tmp_path / "noev", evidence=False))
    top, p = _panel(app, review)
    try:
        p.tree.selection_set("0")
        top.update()
        assert p._image is None and str(p.enlarge_btn["state"]) == "disabled"
        assert "No picture is available" in p.picture.cget("text")
        text = p.evidence.get("1.0", "end")
        assert "No examples or pictures for this row: this check has no review evidence" in text
    finally:
        top.destroy()


def test_review_before_the_first_export_with_plate_kind_decisions(app, boxes, tmp_path):
    """Checks → Review: FENCE on year plates, saved; WALL on the surface plate, saved and exported. The first export
    already uses both decisions; the closed outline of the same style is decided with the surface plate's objects."""
    dxf = _drawing(tmp_path / "plan.dxf")
    sh = app.shell
    sh.new_session()
    sh.set_source(dxf)
    sh.session.update_settings(out_root=str(tmp_path / "out"), overlays=False)
    _pump(app)
    if not sh.session.check_valid:
        sh.run_check()
        _pump(app)
    sh.show("review")
    page = sh.pages["review"]
    for kind, feat, last in (("year", "FENCE", False), ("surface", "WALL", True)):
        p = page.panel
        i = next(n for n, r in enumerate(p.rows) if r["layer"] == "MYSTERY")
        p.tree.selection_set(str(i))
        app.update()
        p.feat.set(feat)
        p.kinds.set(f"{kind} plates only")
        p._set()
        p.by.insert(0, "Dhruv")
        p._save(last)
        _pump(app)
    s = sh.session
    assert s.job is not None and sh.current == "results"
    store = json.loads(Path(IR.decisions_path(IR.effective_rules(s.settings.rules_base)[0])).read_text(encoding="utf-8"))
    assert [(d["feature"], d["plate_kinds"]) for d in store["decisions"]] == [("FENCE", ["year"]), ("WALL", ["surface"])]
    review = IR.load_review(s.job)
    assert [r["layer"] for r in review.rows] == ["ODDITY"]                 # every MYSTERY object is decided
    # the check was made before these decisions, so its pictures do not fit the job: withheld, with the reason
    assert review.evidence_dir is None and review.evidence_refused
    assert "the rule library or the saved decisions differ" in review.evidence_note and IR.RECHECK in review.evidence_note


def test_a_closed_panel_frees_its_tk_objects_on_the_tk_thread(app, boxes, drawing, tmp_path):
    """Tk variables and images of a closed review panel are freed at once (reference counting, on the Tk thread), not
    later by the garbage collector in a worker thread, where Tk refuses the call (Windows validation, 4 Dec 2026)."""
    import gc
    import weakref
    review = IR.load_review(_check(drawing, tmp_path / "out"))
    gc.disable()
    try:
        top, p = _panel(app, review)
        p.tree.selection_set("0")
        top.update()
        big = p._enlarge()
        refs = [weakref.ref(p.pending), weakref.ref(p._full), weakref.ref(big.source), weakref.ref(big.shown)]
        assert all(r() is not None for r in refs)
        p.destroy()
        top.destroy()
        assert [r() is None for r in refs] == [True, True, True, True]
        assert not big.winfo_exists()
    finally:
        gc.enable()



def test_enlarge_opens_a_zoomable_view_of_the_detailed_picture(app, boxes, drawing, tmp_path):
    review = IR.load_review(_check(drawing, tmp_path / "out"))
    top, p = _panel(app, review)
    try:
        i = next(n for n, r in enumerate(p.rows) if r["layer"] == "MYSTERY")
        p.tree.selection_set(str(i))
        top.update()
        caption, path, _note = p._pictures[p._pic]
        large = Path(path).with_name(Path(path).stem + "_large.png")
        assert large.is_file()
        v = p._enlarge()
        top.update()
        assert v is not None, p.picture_note.cget("text")
        assert v.source.width() > p._full.width()                     # the detailed copy, not the panel's picture
        initial_level = v.level
        v.fit()
        assert v._initial_fit_done and v.level == initial_level       # already fitted after the viewport maps
        v.set_level(3)
        assert v.zoom_label.cget("text") == "100 %" and v.shown.width() == v.source.width()
        v.zoom(1)
        assert v.zoom_label.cget("text") == "200 %" and v.shown.width() == 2 * v.source.width()
        v.zoom(-1)
        v.zoom(-1)
        assert v.zoom_label.cget("text") == "50 %"
        v.fit()
        cw, ch = v.canvas.winfo_width(), v.canvas.winfo_height()
        assert v.shown.width() <= max(cw, v.source.width() // 4) and v.shown.height() <= max(ch, v.source.height() // 4)
        again = p._enlarge()                                             # one viewer at a time
        assert not v.winfo_exists() and again.winfo_exists()
        again.close()
        assert not again.winfo_exists() and again.source is None
    finally:
        top.destroy()


def test_zoom_images_use_the_supplied_master_without_an_implicit_root(app, tmp_path, monkeypatch):
    import tkinter as tk
    from PIL import Image
    from review_panel import PictureViewer
    path=tmp_path/'picture.png'
    Image.new('RGB',(16,16),'blue').save(path)
    monkeypatch.setattr(tk,'_support_default_root',False)
    viewer=PictureViewer(app,path,'explicit image owner')
    try:
        assert viewer.source.tk is app.tk
    finally:
        viewer.close()

