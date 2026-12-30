"""The drone-survey steps inside the real App (guided shell): choosing an image, display overviews through the shared
worker and Cancel, the tiled map (tiles arrive, zoom/pan, stale results of a previous image ignored), drawing and
reviewing point/line/polygon features, export of accepted features with read-back, image-space mode for an
unpositioned image, the CAD steps untouched, and reachability of the primary action and Cancel at small sizes."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402


@pytest.fixture(scope="module")
def app(shared_app):
    from tk_start import reset_app
    reset_app(shared_app)
    yield shared_app
    shared_app.shell.shutdown()
    reset_app(shared_app)


@pytest.fixture
def shell(app, monkeypatch):
    import gc
    from tkinter import messagebox
    # Window variables left by earlier tests are freed here, on the Tk thread. If the collector meets them on a worker
    # thread instead, each one waits a second for a main loop these tests do not run (measured: 5 took 5.5 s; 0.1 s in
    # the app itself), and enough of them look like a hang.
    gc.collect()
    seen = {"info": [], "error": [], "ask": [], "answers": []}

    def ask(title, text, **k):
        seen["ask"].append((title, text))
        return seen["answers"].pop(0) if seen["answers"] else True
    monkeypatch.setattr(messagebox, "showinfo", lambda t, m, **k: seen["info"].append((t, m)))
    monkeypatch.setattr(messagebox, "showerror", lambda t, m, **k: seen["error"].append((t, m)))
    monkeypatch.setattr(messagebox, "askyesno", ask)
    sh = app.shell
    sh.boxes = seen
    yield sh
    _pump(app)
    sh.shutdown()
    sh.show("drawing")


def _pump(app, timeout=120, settle=0.3, until=None):
    t0 = time.monotonic()
    app.update()
    while time.monotonic() - t0 < timeout and (app.busy or (until is not None and not until())):
        app.update()
        time.sleep(0.02)
    t1 = time.monotonic()
    while time.monotonic() - t1 < settle:
        app.update()
        time.sleep(0.02)
    assert not app.busy


def _all_tiles(view):
    return lambda: bool(view.wanted) and all(k in view.items for k in view.wanted)


def _resize(app, w, h, timeout=3.0):
    """Resize and wait until the window manager has applied it (one update is not always enough on Windows)."""
    app.geometry(f"{w}x{h}")
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        app.update()
        if abs(app.winfo_width() - w) <= 2 and abs(app.winfo_height() - h) <= 2:
            break
        time.sleep(0.02)
    for _ in range(3):
        app.update()
        time.sleep(0.02)


def _show(app):
    app.attributes("-alpha", 0.0)
    app.deiconify()
    app.geometry("1320x678")
    app.update()


def test_the_window_offers_both_workflows(shell):
    nav = shell.nav_buttons
    assert all(k in nav for k in ("drawing", "checks", "review", "export", "results", "survey", "survey_map",
                                  "survey_export", "survey_score", "survey_terrain", "survey_setbacks",
                                  "survey_plan", "survey_compare", "survey_accuracy", "survey_register", "survey_books", "survey_folder", "advanced"))
    shell.show("survey")
    assert shell.primary_btn.cget("text") == "Add survey image…"
    assert shell.app.header_state.get() == "No survey image chosen"
    shell.show("survey_export")
    assert shell.primary_btn.cget("text") == "Add survey image…"
    shell.show("drawing")                       # the CAD steps keep their own state and header
    assert shell.app.header_state.get() == "No drawing chosen" and shell.primary_btn.cget("text") == "Choose drawing…"


def test_survey_image_overviews_map_review_and_export(shell, tmp_path):
    app = shell.app
    src = tmp_path / "images"
    src.mkdir()
    img = SS.geotiff(src / "site.tif", width=3000, height=2000, transparent_cols=200)
    before = SS.folder_state(src)
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "proj" / "site.mpsurvey"))
        ss = shell.survey
        assert ss.active and shell.current == "survey" and ss.needs_overviews
        assert shell.primary_btn.cget("text") == "Build display overviews"
        facts = {k: v.cget("text") for k, v in shell.pages["survey"].facts.items()}
        assert "EPSG:32643" in facts["CRS"] and "not survey accuracy" in facts["Pixel spacing"]
        assert "declared by site.tif" in facts["Positioning used"]
        shell._primary()                                         # confirmed (askyesno → True), runs via App._run
        _pump(app)
        assert ss.pyramid is not None and not ss.needs_overviews and "Display overviews ready" in app.status.get()
        assert shell.primary_btn.cget("text") == "Next: Map & review"
        shell._primary()
        page = shell.pages["survey_map"]
        view = page.view
        _pump(app, timeout=30, until=_all_tiles(view))
        from survey.tiles import fit_zoom
        vw, vh = view.view_size()
        assert vw > 300 and vh > 200                             # fitted to the real canvas, not 1 × 1
        assert shell.current == "survey_map" and view.z == fit_zoom(3000, 2000, vw, vh) <= -2 and _all_tiles(view)()
        assert f"display overview ×{2 ** -view.z}" in page.zoom_lbl.cget("text")
        z0 = view.z
        view.zoom_at(400, 300, +1)                               # the wheel: one step in, the point under it kept
        assert view.z == z0 + 1
        view.set_view(-1, 1500, 1000)                            # ×2 reduced: from the first cached level
        _pump(app, timeout=30, until=_all_tiles(view))
        assert view.z == -1 and "display overview ×2" in page.zoom_lbl.cget("text") and _all_tiles(view)()
        view.set_view(0, 1500, 1000)                             # native pixels of the original
        _pump(app, timeout=30, until=_all_tiles(view))
        assert "original, native pixels" in page.zoom_lbl.cget("text") and _all_tiles(view)()
        view.pan_by(-300, -200)
        _pump(app, timeout=30, until=_all_tiles(view))
        assert view.z == 0 and all(k[0] == 0 for k in view.items) and _all_tiles(view)()
        assert view.screen_to_px(0, 0) == (1500 - view.view_size()[0] / 2 + 300, 1000 - view.view_size()[1] / 2 + 200)
        page.tool.set("polygon")
        page._tool()
        for x, y in ((500, 500), (900, 520), (880, 900), (520, 880)):
            view.add_vertex(x, y)
        view.finish()
        page.tool.set("line")
        page._tool()
        view.add_vertex(300, 300)
        view.add_vertex(1500, 1200)
        view.finish()
        page.tool.set("point")
        page._tool()
        view.add_vertex(1234.5, 987.25)
        feats = ss.project.features()
        assert [f.kind for f in feats] == ["polygon", "line", "point"] and {f.status for f in feats} == {"draft"}
        assert "ha" in page.tree.item(feats[0].uid, "values")[3]  # measured: the image is positioned
        assert shell.nav_buttons["survey_map"].cget("text").endswith("✎ 3")
        for f in feats[:2]:
            page.select(f.uid)
            page.f_name.set(f"Reviewed {f.kind}")
            page.mark("accepted")
        page.select(feats[2].uid)
        page.mark("rejected")
        assert ss.project.counts() == {"draft": 0, "accepted": 2, "rejected": 1}
        assert ss.project.feature(feats[0].uid).name == "Reviewed polygon"
        assert shell.primary_btn.cget("text") == "Next: Survey export"
        shell._primary()
        assert shell.current == "survey_export" and shell.primary_btn.cget("text") == "Export KMZ"
        exp = shell.pages["survey_export"]
        exp.gpkg.set(True)
        shell._primary()
        _pump(app)
        res = ss.last_export
        assert res and res["exported"] == 2 and res["readback"]["ok"] and Path(res["path"]).is_file()
        assert Path(res["gpkg"]).is_file() and "Exported 2 feature(s)" in exp.result.cget("text")
        from survey.export import read_kml_features
        assert set(read_kml_features(res["path"])) == {feats[0].uid, feats[1].uid}
        assert SS.folder_state(src) == before                    # nothing written beside the original
        for name in ("survey", "survey_map", "survey_export", "survey_score", "survey_terrain",
                     "survey_setbacks", "survey_plan", "survey_compare", "survey_accuracy", "survey_register", "survey_books"):   # primary and Cancel visible at the small size
            shell.show(name)
            for w, h in (tuple(app.wm_minsize()), (1366, 728)):
                _resize(app, w, h)
                for btn in (shell.primary_btn, shell.cancel_button):
                    x = btn.winfo_rootx() - app.winfo_rootx()
                    y = btn.winfo_rooty() - app.winfo_rooty()
                    assert btn.winfo_ismapped() and 0 <= x and x + btn.winfo_width() <= app.winfo_width() + 1
                    assert 0 <= y and y + btn.winfo_height() <= app.winfo_height() + 1, (name, w, h)
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_cancel_during_overview_build_keeps_nothing(shell, tmp_path, monkeypatch):
    app = shell.app
    img = SS.geotiff(tmp_path / "slow.tif", width=2000, height=3000)
    shell.open_survey_image(str(img), project_path=str(tmp_path / "p" / "slow.mpsurvey"))
    from survey import pyramid
    real = pyramid.down2

    def slow(*a, **k):
        time.sleep(0.05)
        return real(*a, **k)
    monkeypatch.setattr(pyramid, "down2", slow)
    shell.build_overviews()
    t0 = time.monotonic()
    while not app.busy and time.monotonic() - t0 < 5:
        app.update()
    app.after(400, app._cancel)
    _pump(app)
    assert app.status.get().startswith("Display overviews cancelled") or "Cancelled" in app.status.get()
    assert shell.survey.pyramid is None and not any((tmp_path / "p" / "display_cache").glob("*"))


def test_unpositioned_image_stays_in_image_space_until_positioning_is_supplied(shell, tmp_path):
    app = shell.app
    img = SS.jpeg(tmp_path / "lease.jpg", width=1200, height=900)
    shell.open_survey_image(str(img), project_path=str(tmp_path / "lp" / "lease.mpsurvey"))
    ss = shell.survey
    assert ss.georef() is None and "image space" in shell.context.cget("text").lower() or "NONE" in shell.context.cget("text")
    shell.show("survey_map")
    page = shell.pages["survey_map"]
    assert page.f_name.get() == "" and page.f_cat.get() == ""          # nothing carried over from the last image
    _pump(app, timeout=30, until=_all_tiles(page.view))
    assert "IMAGE SPACE" in page.banner.cget("text") and _all_tiles(page.view)()
    page.set_status("status line")
    page.pointer(10, 20)
    _show(app)
    try:                                                              # banner shown: the review controls still fit
        for w, h in ((1366, 728), tuple(app.wm_minsize())):
            _resize(app, w, h)
            for wid in (page.btn_save, page.btn_accept, page.btn_reject, page.btn_draft, page.btn_delete, page.btn_zoom, page.btn_edit,
                        page.readout, page.status, page.banner, page.zoom_lbl, shell.primary_btn, shell.cancel_button):
                x, y = wid.winfo_rootx() - app.winfo_rootx(), wid.winfo_rooty() - app.winfo_rooty()
                assert wid.winfo_ismapped() and x >= 0 and y >= 0, (str(wid), w, h)
                assert x + wid.winfo_width() <= app.winfo_width() + 1 and y + wid.winfo_height() <= app.winfo_height() + 1, \
                    (str(wid), (w, h), (x, y, wid.winfo_width(), wid.winfo_height()), app.winfo_height())
            assert page.view.winfo_height() > 150                     # the map shrinks but stays usable
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)
    assert page.view.z == -1 and "reduced ×2" in page.zoom_lbl.cget("text")   # no overviews yet: closest showable fit
    page.view.zoom_at(100, 100, -1)
    assert "needs display overviews" in page.banner.cget("text")
    page.view.fit()
    page.pointer(10, 20)
    assert "no geographic coordinates" in page.readout.cget("text")
    page.tool.set("polygon")
    page._tool()
    view = page.view
    pts = [view.px_to_screen(x, y) for x, y in ((100, 100), (400, 100), (400, 300))]
    for i, (sx, sy) in enumerate(pts):                       # real mouse events; the last vertex is a double-click
        view.event_generate("<ButtonPress-1>", x=int(sx), y=int(sy))
        view.event_generate("<ButtonRelease-1>", x=int(sx), y=int(sy))
    sx, sy = pts[-1]
    view._double(None)                                       # Tk's <Double-Button-1> on the second press
    view.event_generate("<ButtonRelease-1>", x=int(sx), y=int(sy))
    app.update()
    assert len(ss.project.features()) == 1 and view.draft == []   # finished; no stray vertex starts a new shape
    uid = ss.project.features()[0].uid
    page.select(uid)
    page.mark("accepted")
    assert "not positioned" in page.measure.cget("text") and page.tree.item(uid, "values")[3] == "— (not positioned)"
    shell.show("survey_export")
    assert shell.primary_btn.cget("text") == "Supply positioning first"
    assert "NOT POSITIONED" in shell.pages["survey_export"].info.cget("text")
    import rasterio
    from survey import geo
    w = tmp_path / "lease_world.jgw"
    w.write_text(geo.world_file_text(rasterio.transform.from_origin(500000, 2000000, 0.03, 0.03)), encoding="ascii")
    ss.supply_world_file(str(w), "EPSG:32643")
    shell.refresh()
    assert shell.primary_btn.cget("text") == "Export KMZ"
    assert "USER-SUPPLIED" in shell.pages["survey_export"].info.cget("text")
    shell._primary()
    _pump(app)
    assert ss.last_export and ss.last_export["readback"]["ok"]


def test_results_of_a_previous_image_are_never_drawn(shell, tmp_path):
    app = shell.app
    a = SS.geotiff(tmp_path / "a.tif", width=800, height=600)
    b = SS.geotiff(tmp_path / "b.tif", width=900, height=700, transform=None)
    shell.open_survey_image(str(a), project_path=str(tmp_path / "pa" / "a.mpsurvey"))
    old_worker = shell.survey.worker
    old_sid = old_worker.session_id
    shell.show("survey_map")
    view = shell.pages["survey_map"].view
    _pump(app, timeout=30, until=_all_tiles(view))
    from survey.tiles import TileResult
    import numpy as np
    shell.open_survey_image(str(b), project_path=str(tmp_path / "pb" / "b.mpsurvey"))
    shell.show("survey_map")
    assert not old_worker.alive and SS.release(a)              # the previous image's handles are closed
    new = shell.survey.worker
    assert new.session_id != old_sid and view.session_id == new.session_id
    _pump(app, timeout=30, until=_all_tiles(view))
    new.stop()                                                  # from here on only injected results arrive
    while not new.results.empty():
        new.results.get_nowait()
    view.clear_tiles()
    key = (view.z, 0, 0)
    view.wanted = {key}
    new.results.put((old_sid, TileResult(key, np.zeros((256, 256, 3), np.uint8), "ok")))   # late, previous image
    for _ in range(6):
        app.update()
        time.sleep(0.04)
    assert key not in view.items                                # ignored
    new.results.put((new.session_id, TileResult(key, np.zeros((256, 256, 3), np.uint8), "ok")))
    for _ in range(6):
        app.update()
        time.sleep(0.04)
    assert key in view.items                                    # the current image's result is drawn
    shell.shutdown()
    assert not new.alive and SS.release(b)


def test_assisted_proposal_accept_reject_and_resume_in_the_app(shell, tmp_path):
    """M2: the Assist tool makes a proposal through the App's worker; Accept turns it into a draft polygon with its
    hole; a rejected proposal is not shown again for the same box and similarity, also after reopening; a pending
    proposal survives reopening the project."""
    app = shell.app
    img = SS.scene(tmp_path / "scene.tif")
    proj = tmp_path / "ap" / "scene.mpsurvey"
    shell.open_survey_image(str(img), project_path=str(proj))
    shell.show("survey_map")
    page = shell.pages["survey_map"]
    page.tool.set("assist")
    page._tool()
    box = (250, 150, 650, 450)
    page.assist(box, [(320, 220)])
    _pump(app)
    pr = page.proposal
    assert pr is not None and pr["status"] == "pending" and page.prop_bar.winfo_manager() == "pack"
    assert "colour-region v2" in page.prop_text.cget("text") and "not what the material is" in page.prop_text.cget("text")
    assert "m²" in page.prop_text.cget("text")                        # positioned: the area in square metres
    page.decide("accept")
    feats = shell.survey.project.features()
    assert len(feats) == 1 and feats[0].status == "draft" and len(feats[0].holes) == 1
    assert page.selected == feats[0].uid and page.proposal is None and not page.prop_bar.winfo_ismapped()
    page.tolerance.set("30")
    page.assist(box, [(320, 220)])
    _pump(app)
    page.decide("reject")
    page.assist(box, [(320, 220)])                                    # the same request again
    _pump(app)
    assert page.proposal is None and "was rejected on" in page.status.cget("text")
    page.tolerance.set("26")
    page.assist(box, [(320, 220)])                                    # a different request: proposed, left pending
    _pump(app)
    pending = page.proposal["uid"]
    shell.shutdown()
    shell.open_survey_project(str(proj))                              # resume
    shell.show("survey_map")
    assert page.proposal is not None and page.proposal["uid"] == pending
    page.tolerance.set("30")
    page.assist(box, [(320, 220)])                                    # still rejected after reopening
    _pump(app)
    assert "was rejected on" in page.status.cget("text") and page.proposal["uid"] == pending


def test_vertex_editing_with_the_mouse(shell, tmp_path):
    """Edit shape: drag a vertex, drag a midpoint to add one, delete a vertex with the Delete key, Esc cancels, a
    crossing shape is refused and the saved shape kept, saving an accepted feature returns it to draft."""
    app = shell.app
    img = SS.scene(tmp_path / "edit.tif")
    shell.open_survey_image(str(img), project_path=str(tmp_path / "ed" / "edit.mpsurvey"))
    shell.show("survey_map")
    page = shell.pages["survey_map"]
    view = page.view
    _show(app)                                                        # mouse events need a mapped canvas
    try:
        _resize(app, 1366, 728)
        _pump(app, timeout=30, until=_all_tiles(view))
        proj = shell.survey.project
        uid = proj.add_feature("polygon", [(100, 100), (200, 100), (200, 200), (100, 200)], name="block")
        proj.set_status(uid, "accepted")
        shell.refresh()
        view.set_view(0, 165, 150)                                    # native: 1 screen px = 1 image px
        _pump(app, settle=0.2)
        assert view.view_size()[1] > 200
        page.select(uid)
        app.update()
        tree_h, map_h = page.tree.winfo_height(), view.winfo_height()
        page.start_edit()
        app.update()
        assert view.editing and page.edit_bar.winfo_manager() == "pack" and str(page.btn_edit["state"]) == "disabled"
        # the edit bar sits above the map: the feature list keeps its height, the map gives up the room
        assert page.tree.winfo_height() == tree_h and tree_h >= 110, (tree_h, page.tree.winfo_height())   # 3+ rows
        assert 150 < view.winfo_height() < map_h
        for btn in page.edit_bar.winfo_children()[1].winfo_children():
            x = btn.winfo_rootx() - app.winfo_rootx()
            y = btn.winfo_rooty() - app.winfo_rooty()
            assert btn.winfo_ismapped() and 0 <= x and x + btn.winfo_width() <= app.winfo_width() + 1
            assert 0 <= y and y + btn.winfo_height() <= app.winfo_height() + 1

        def drag(x0, y0, x1, y1):
            a, b = view.px_to_screen(x0, y0)
            c, d = view.px_to_screen(x1, y1)
            view.event_generate("<ButtonPress-1>", x=round(a), y=round(b))
            view.event_generate("<B1-Motion>", x=round((a + c) / 2), y=round((b + d) / 2), state=0x0100)
            view.event_generate("<B1-Motion>", x=round(c), y=round(d), state=0x0100)
            view.event_generate("<ButtonRelease-1>", x=round(c), y=round(d))
            app.update()

        def near(p, q):
            return abs(p[0] - q[0]) <= 1 and abs(p[1] - q[1]) <= 1

        drag(200, 100, 230, 80)                                       # move a vertex
        assert near(view.edit["rings"][0][1], (230, 80)) and "unsaved changes" in page.edit_text.cget("text")
        drag(150, 200, 150, 230)                                      # the bottom edge's midpoint → a new vertex
        ring = view.edit["rings"][0]
        assert len(ring) == 5 and any(near(p, (150, 230)) for p in ring)
        a, b = view.px_to_screen(100, 100)                            # select a corner, Delete removes it
        view.event_generate("<ButtonPress-1>", x=round(a), y=round(b))
        view.event_generate("<ButtonRelease-1>", x=round(a), y=round(b))
        view.focus_force()
        app.update()
        view.event_generate("<Delete>")
        app.update()
        assert len(view.edit["rings"][0]) == 4 and not any(near(p, (100, 100)) for p in view.edit["rings"][0])
        page.save_edit()
        f = proj.feature(uid)
        assert not view.editing and f.status == "draft" and len(f.coords) == 4 and any(near(p, (230, 80)) for p in f.coords)
        assert "DRAFT again" in page.status.cget("text")
        page.start_edit()                                             # a crossing shape is refused, nothing saved
        view.edit["rings"][0] = [[100.0, 100.0], [200.0, 200.0], [200.0, 100.0], [100.0, 200.0]]
        page.save_edit()
        assert view.editing and shell.boxes["error"] and shell.boxes["error"][-1][0] == "Shape not saved"
        assert proj.feature(uid).coords == f.coords
        view.focus_force()
        view.event_generate("<Escape>")                               # Esc cancels: the saved shape stays
        app.update()
        assert not view.editing and "cancelled" in page.status.cget("text") and proj.feature(uid).coords == f.coords
        pt = proj.add_feature("point", [(250, 150)])                  # a point: drag it
        shell.refresh()
        page.select(pt)
        page.start_edit()
        drag(250, 150, 260, 170)
        page.save_edit()
        assert near(proj.feature(pt).coords[0], (260, 170))
        page.start_edit()
        page.select(uid)                                              # choosing another feature leaves the edit
        assert not view.editing and not page.edit_bar.winfo_ismapped()
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_include_and_exclude_clicks_refine_the_pending_proposal(shell, tmp_path):
    app = shell.app
    sys.path.insert(0, str(Path(__file__).parent))
    from test_survey_assist import LIGHT_RED, ORANGE, paint
    img = paint(tmp_path / "ref.tif", [((300, 200, 500, 400), SS.RED), ((500, 200, 600, 400), ORANGE),
                                       ((380, 260, 420, 300), LIGHT_RED)])
    shell.open_survey_image(str(img), project_path=str(tmp_path / "rf" / "ref.mpsurvey"))
    shell.show("survey_map")
    page = shell.pages["survey_map"]
    page.tool.set("assist")
    page._tool()
    page.tolerance.set("10")                                          # the default, not whatever an earlier test left
    page.click_mode.set("new")
    page.assist((250, 150, 650, 450), [(320, 220)])
    _pump(app)
    first = page.proposal
    assert first and first["prompt"]["seeds"] == [[320.0, 220.0]]
    page.assist_click(560, 300, state=0x0001)                         # Shift+click: include the orange square
    _pump(app)
    grown = page.proposal
    from shapely.geometry import Polygon
    assert grown["uid"] != first["uid"] and Polygon(grown["outer"]).bounds[2] == pytest.approx(600)
    assert shell.survey.project.proposal(first["uid"])["status"] == "discarded"   # replaced, not rejected
    page.click_mode.set("exclude")                                    # the bar's choice instead of Ctrl
    page.assist_click(400, 280)
    _pump(app)
    cut = page.proposal
    assert len(cut["prompt"]["seeds"]) == 2 and cut["prompt"]["exclude"] == [[400.0, 280.0]] and len(cut["holes"]) == 1
    assert "2 include / 1 exclude" in page.prop_text.cget("text") and page.view.find_withtag("seed")
    page.decide("accept")
    f = shell.survey.project.features()[-1]
    assert len(f.holes) == 1 and page.click_mode.get() == "new"       # the choice resets after a decision
    page.assist_click(330, 330)                                       # no proposal pending: a plain click starts one
    _pump(app)
    assert page.proposal and page.proposal["prompt"]["seeds"] == [[330.0, 330.0]]


def test_smooth_zoom_in_quarter_steps(shell, tmp_path):
    """Quarter-step zoom: the point under the pointer stays put, four steps make one doubling, tiles are drawn exactly
    as wide as the zoom says and meet without gaps, zooming within a level reads nothing new, Fit uses the largest
    quarter step that fits."""
    app = shell.app
    img = SS.geotiff(tmp_path / "z.tif", width=3000, height=2000, striped=False, overviews=[2, 4, 8, 16])
    shell.open_survey_image(str(img), project_path=str(tmp_path / "zp" / "z.mpsurvey"))
    shell.show("survey_map")
    page = shell.pages["survey_map"]
    view = page.view
    _show(app)
    try:
        _resize(app, 1366, 728)
        view.fit()                                                                 # Fit at this window size
        _pump(app, timeout=30, until=_all_tiles(view))
        vw, vh = view.view_size()
        k = 2.0 ** ((view.q + 1) / 4)
        assert 3000 * view.scale <= vw + 1 and 2000 * view.scale <= vh + 1          # Fit: the whole image …
        assert 3000 * k > vw or 2000 * k > vh                                      # … at the largest quarter step
        view.set_view(0, 1500, 1000)
        _pump(app, timeout=30, until=_all_tiles(view))
        reads = view.ss.worker.stats["reads"]
        before = view.screen_to_px(300, 200)
        view.zoom_q(300, 200, +1)                                                  # one wheel notch
        assert (view.z, view.tw) == (0, 304) and view.scale == pytest.approx(304 / 256)
        assert view.screen_to_px(300, 200) == pytest.approx(before, abs=1e-9)      # the point under the pointer
        _pump(app, timeout=30, until=_all_tiles(view))
        assert view.ss.worker.stats["reads"] == reads                              # same level: tiles reused, not read
        assert "1.19:1" in page.zoom_lbl.cget("text")
        items = {k_: view.coords(it)[:2] for k_, (it, ph) in view.items.items()}
        for (z, tx, ty), (x, y) in items.items():
            assert view.items[(z, tx, ty)][1].width() == 304
            if (z, tx + 1, ty) in items:
                assert items[(z, tx + 1, ty)][0] - x == pytest.approx(304)        # no seam between tiles
        view.zoom_q(300, 200, +3)                                                  # four steps: one doubling
        assert (view.z, view.tw) == (1, 256) and view.scale == 2.0
        page._zoom(-1)                                                             # the toolbar: half a doubling
        assert view.q == 2 and view.scale == pytest.approx(2 ** 0.5, rel=2e-3)
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_fast_copy_from_the_survey_page(shell, tmp_path, monkeypatch):
    """A striped image offers a fast copy; making it runs through the shared worker, is checked pixel by pixel, is
    then read by the map (overviews stored in the copy, no display overviews needed) and can be switched off."""
    from tkinter import messagebox
    from survey import fastcopy
    app = shell.app
    src = tmp_path / "images"
    src.mkdir()
    img = SS.geotiff(src / "slow.tif", width=3000, height=2000, transparent_cols=200)
    before = SS.folder_state(src)
    monkeypatch.setattr(messagebox, "askyesnocancel", lambda *a, **k: True)       # "Yes = this folder"
    monkeypatch.setattr(fastcopy, "suggest_folder", lambda info, proj: tmp_path / "fast")
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "proj" / "slow.mpsurvey"))
        ss = shell.survey
        page = shell.pages["survey"]
        assert ss.wants_fast_copy and "single-row strips" in page.fast_lbl.cget("text")
        assert str(page.fast_btn.cget("state")) == "normal" and str(page.fast_stop_btn.cget("state")) == "disabled"
        page.fast_btn.invoke()
        _pump(app)
        assert ss.fast is not None and ss.fast_state[0] == "ok" and "every pixel matched" in app.status.get()
        assert ss.fast.path.parent == tmp_path / "fast" and not ss.needs_overviews
        assert "Fast copy in use" in page.fast_lbl.cget("text") and str(page.fast_btn.cget("state")) == "disabled"
        assert "stored in the fast copy" in page.ovr.cget("text")
        assert SS.folder_state(src) == before                                     # the original's folder untouched
        shell.show("survey_map")
        mp = shell.pages["survey_map"]
        view = mp.view
        _pump(app, timeout=30, until=_all_tiles(view))
        assert "overview stored in the fast copy" in mp.zoom_lbl.cget("text") and _all_tiles(view)()
        view.set_view(0, 1500, 1000)
        _pump(app, timeout=30, until=_all_tiles(view))
        assert "fast copy, native pixels" in mp.zoom_lbl.cget("text")
        shell.show("survey")
        page.fast_stop_btn.invoke()
        _pump(app)
        assert ss.fast is None and ss.read_info is ss.info
        assert ss.project.settings.get("fast_copy") is None and Path(tmp_path / "fast" / "slow_fast.tif").is_file()
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_assist_scorecard_in_the_app(shell, tmp_path):
    """Mark a hand-drawn polygon as a reference on the map, accept it, run the scorecard through the shared worker,
    see its row and history, and show Assist's outline beside the reference on the map."""
    app = shell.app
    img = SS.scene(tmp_path / "scene.tif")
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "sp" / "scene.mpsurvey"))
        ss = shell.survey
        shell.show("survey_score")
        sc = shell.pages["survey_score"]
        assert shell.primary_btn.cget("text") == "Run scorecard" and "0 accepted" in sc.refs_lbl.cget("text")
        shell._primary()                                         # nothing to score yet: it says what to do
        assert not app.busy
        uid = ss.project.add_feature("polygon", [[300, 200], [500, 200], [500, 400], [300, 400]], name="pit",
                                     holes=[[[375, 275], [425, 275], [425, 325], [375, 325]]])
        made = ss.project.add_feature("polygon", [[10, 10], [60, 10], [60, 60]], origin="proposal:x colour-region v2")
        shell.show("survey_map")
        mp = shell.pages["survey_map"]
        mp.select(made)
        assert str(mp.ref_chk.cget("state")) == "disabled"         # an Assist outline cannot be a reference
        mp.select(uid)
        assert str(mp.ref_chk.cget("state")) == "normal"
        mp.ref_chk.invoke()
        mp.mark("accepted")
        assert ss.project.is_reference(uid) and "★" in mp.tree.item(uid, "values")[1]
        shell.show("survey_score")
        assert "1 accepted" in sc.refs_lbl.cget("text")
        shell._primary()
        _pump(app)
        assert "Scorecard:" in app.status.get() and "1 reference(s), 0 failed" in sc.headline.cget("text")
        vals = sc.rows.item(uid, "values")
        assert float(vals[2]) > 0.99 and len(ss.project.scorecards()) == 1
        run = ss.project.scorecards()[0]
        assert "outer" not in run["rows"][0] and Path(run["report"]).is_file()   # outlines only in the report
        assert sc.hist.get_children() == (run["id"],)
        sc.rows.selection_set(uid)
        sc.show_on_map()
        assert shell.current == "survey_map" and mp.selected == uid and mp.view.compare["uid"] == uid
        assert mp.view.find_withtag("compare")
        mp.select(made)                                          # another feature: the comparison is hidden
        assert mp.view.compare is None and not mp.view.find_withtag("compare")
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def ss_state(shell):
    """What Assist needs from the session, for a failure message."""
    ss = shell.survey
    return ss.active, ss.source_state, [p["status"] for p in ss.project.proposals()] if ss.active else None


def test_grabcut_from_the_map_toolbar(shell, tmp_path):
    """The toolbar's method choice reaches Assist: a GrabCut proposal is made through the worker and recorded as such."""
    pytest.importorskip("cv2")
    app = shell.app
    img = SS.scene(tmp_path / "scene.tif")
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "gp" / "scene.mpsurvey"))
        shell.show("survey_map")
        mp = shell.pages["survey_map"]
        mp.method.set("grabcut")
        was = (app.busy, ss_state(shell))
        mp.assist((250, 150, 650, 450), [(320, 220)])
        _pump(app)
        pr = mp.proposal
        assert pr, ("no proposal", was, mp.status.cget("text"), app.status.get(), shell.boxes["error"], ss_state(shell))
        assert pr["method"] == "grabcut" and pr["params"]["method"] == "grabcut"
        assert pr["metrics"]["grabcut"]["iterations"] >= 1 and "Assist proposal ready" in app.status.get()
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_control_points_in_the_app(shell, tmp_path, monkeypatch):
    """Georeference an unpositioned image in the app: state the CRS, click points with the Control point tool and type
    their coordinates, see the residuals and the wrong point named, switch it off, apply the fit (export becomes
    possible, marked user-supplied), see the marks on the map, save a world file away from the image."""
    from tkinter import filedialog
    import survey.ui as UI
    app = shell.app
    src = tmp_path / "images"
    src.mkdir()
    img = SS.jpeg(src / "lease.jpg", width=900, height=600)
    t = (0.5, 0.0, 600000.0, 0.0, -0.5, 2800000.0)
    wrong = {"P5": (4.0, -3.0)}

    def answer(parent, pixel, crs, initial=None):
        x, y = pixel
        lab = initial["label"]
        dx, dy = wrong.get(lab, (0.0, 0.0))
        return {"label": lab, "X": t[0] * x + t[2] + dx, "Y": t[4] * y + t[5] + dy}
    monkeypatch.setattr(UI, "ask_control_point", answer)
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "lp" / "lease.mpsurvey"))
        ss = shell.survey
        page = shell.pages["survey"]
        assert ss.georef() is None and page.pos_box.opened
        mp = shell.pages["survey_map"]
        page.gcp_pick()                                           # no CRS yet: refused, stays here
        assert shell.current == "survey" and shell.boxes["error"]
        page.crs.set("EPSG:32643")
        page.gcp_pick()
        assert shell.current == "survey_map" and mp.tool.get() == "gcp" and mp.view.tool == "gcp"
        for x, y in ((50, 50), (850, 60), (840, 560), (60, 550), (450, 300)):
            mp.gcp_click(x, y)
        _pump(app)
        pts = ss.gcp_state()[0]
        assert [p.label for p in pts] == ["P1", "P2", "P3", "P4", "P5"] and ss.gcp_state()[1] == "EPSG:32643"
        assert len(mp.view.find_withtag("gcp")) >= 5 * 4                # cross, ring, label and residual arrow each
        shell.show("survey")
        assert len(page.gcp_tree.get_children()) == 5 and "Point P5 disagrees" in page.gcp_fit_lbl.cget("text")
        page.gcp_tree.selection_set(pts[4].id)
        page.gcp_toggle()                                         # P5 becomes a check point
        assert not ss.gcp_state()[0][4].enabled and "disagrees" not in page.gcp_fit_lbl.cget("text")
        assert "(check)" in page.gcp_tree.item(pts[4].id, "values")[4]
        page.gcp_apply()
        assert ss.positioning.kind == "user-gcps" and ss.georef() is not None
        assert ss.georef().pixel_to_crs(0, 0) == pytest.approx((600000.0, 2800000.0), abs=1e-6)
        assert "In use: user-supplied control points: 4 point(s)" in page.gcp_fit_lbl.cget("text")
        shell.show("survey_export")
        assert "USER-SUPPLIED" in shell.pages["survey_export"].info.cget("text")
        out = tmp_path / "wf" / "lease.jgw"
        out.parent.mkdir()
        monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: str(out))
        shell.show("survey")
        page.gcp_world()
        assert out.is_file() and out.with_suffix(".prj").is_file()
        assert sorted(q.name for q in src.iterdir()) == ["lease.jpg"]        # nothing written beside the image
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_dxf_export_from_the_export_page(shell, tmp_path):
    """DXF is offered beside KMZ/KML: accepted features are exported through the worker, read back, and the page
    names the layers, the CRS and that Z is 0."""
    app = shell.app
    img = SS.geotiff(tmp_path / "d.tif", width=1200, height=900)
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "dp" / "d.mpsurvey"))
        ss = shell.survey
        u = ss.project.add_feature("polygon", [[100, 100], [500, 100], [500, 400]], name="Dump", category="stockpile (candidate)")
        ss.project.set_status(u, "accepted")
        shell.show("survey_export")
        exp = shell.pages["survey_export"]
        exp.fmt.set("dxf")
        shell.refresh()
        assert shell.primary_btn.cget("text") == "Export DXF"
        shell._primary()
        _pump(app)
        le = ss.last_export
        assert le and le["format"] == "dxf" and le["readback"]["ok"] and Path(le["path"]).suffix == ".dxf"
        text = exp.result.cget("text")
        assert "MP_STOCKPILE_(CANDIDATE)" in text and "Z = 0" in text and "EPSG:32643" in text
        assert exp.open_file.cget("text") == "Open the DXF"
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_overlay_layers_in_the_app(shell, tmp_path, monkeypatch):
    """Add a KML over a positioned image (read on the worker), see its coverage, see it on the map (and the toolbar
    switch hide it), import its shapes as drafts, hide and remove it. A large overlay (3,000 lines × 100 vertices)
    is drawn in well under a second."""
    import time as _t
    from tkinter import filedialog
    sys.path.insert(0, str(Path(__file__).parent))
    from test_survey_overlay import _demo_kml, kml_text
    from survey import geo
    app = shell.app
    img = SS.geotiff(tmp_path / "ov.tif", width=1000, height=700)
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "op" / "ov.mpsurvey"))
        ss = shell.survey
        g = ss.georef()
        k = _demo_kml(g, tmp_path / "demo.kml")
        monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(k))
        page = shell.pages["survey"]
        page.ov_add()
        _pump(app)
        assert len(ss.overlays()) == 1 and page.ov_box.opened
        oid = ss.overlays()[0]["id"]
        vals = page.ov_tree.item(oid, "values")
        assert vals[0] == "demo.kml" and vals[4] == "3 in, 1 partly, 1 out" and vals[5] == "yes"
        assert any("Track" in m for _t2, m in shell.boxes["info"]) is False and "Track" in page.ov_lbl.cget("text")
        shell.show("survey_map")
        mp = shell.pages["survey_map"]
        _pump(app, timeout=30, until=_all_tiles(mp.view))
        assert mp.view.find_withtag("overlay")
        mp.show_ov.set(False)
        mp._overlays_switch()
        assert not mp.view.find_withtag("overlay")
        mp.show_ov.set(True)
        mp._overlays_switch()
        assert mp.view.find_withtag("overlay")
        shell.show("survey")
        page.ov_tree.selection_set(oid)
        page.ov_import()
        assert len(ss.project.features()) == 4 and all(f.status == "draft" for f in ss.project.features())
        page.ov_toggle()
        shell.show("survey_map")
        assert not mp.view.find_withtag("overlay") and ss.overlays()[0]["shown"] is False
        # a large overlay: drawing stays fast (only the view, simplified to the zoom)
        lines = "".join(
            "<Placemark><LineString><coordinates>"
            + " ".join(f"{lon!r},{lat!r}" for lon, lat in (g.pixel_to_lonlat(5 + (i % 60) * 16 + j * 0.15, 5 + (i // 60) * 13 + (j % 7))
                                                         for j in range(100)))
            + "</coordinates></LineString></Placemark>" for i in range(3000))
        big = tmp_path / "big.kml"
        big.write_text(kml_text(lines), encoding="utf-8")
        ss.add_overlay(big)
        shell.refresh()
        mp.view.fit()
        t0 = _t.perf_counter()
        mp.view._redraw_overlay_layers()
        app.update()
        fit_s = _t.perf_counter() - t0
        mp.view.set_view(0, 500, 350)
        t0 = _t.perf_counter()
        mp.view._redraw_overlay_layers()
        app.update()
        near_s = _t.perf_counter() - t0
        assert mp.view.find_withtag("overlay") and fit_s < 1.5 and near_s < 1.5, (fit_s, near_s)
        print(f"overlay drawing: fit {fit_s:.3f} s, 1:1 {near_s:.3f} s")
        shell.show("survey")
        page.ov_tree.selection_set(oid)
        page.ov_remove()
        assert [o["name"] for o in ss.overlays()] == ["big.kml"] and len(ss.project.features()) == 4
        shell.survey_opened()                                     # the map re-attached (new worker): overlays redrawn
        shell.show("survey_map")
        _pump(app, timeout=30, until=_all_tiles(mp.view))
        assert mp.view.overlays and mp.view.find_withtag("overlay")
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_summary_report_from_the_export_page(shell, tmp_path):
    """Make summary report runs on the worker, writes the HTML/CSV/JSON/PNG into <project>/reports and says where."""
    app = shell.app
    img = SS.scene(tmp_path / "r.tif")
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "rp" / "r.mpsurvey"))
        ss = shell.survey
        u = ss.project.add_feature("polygon", [[300, 200], [500, 200], [500, 400], [300, 400]], name="Pit",
                                   category="disturbed / excavated ground")
        shell.show("survey_export")
        exp = shell.pages["survey_export"]
        exp.run_report()                                          # nothing accepted yet: said, not run
        assert not app.busy and shell.boxes["info"] and exp.last_report is None
        ss.project.set_status(u, "accepted")
        exp.run_report()
        _pump(app)
        r = exp.last_report
        assert r and Path(r["html"]).parent == tmp_path / "rp" / "reports" and Path(r["csv"]).is_file()
        assert "✓ Summary report" in exp.report_lbl.cget("text") and "0.0100 ha" in exp.report_lbl.cget("text")
        assert str(exp.open_report.cget("state")) == "normal"
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_google_earth_image_kmz_from_the_export_page(shell, tmp_path):
    """The image KMZ is offered with a detail choice and an estimate, runs on the worker, is read back, and its
    controls stay on screen at 1366 × 728 (with the result texts shown)."""
    import zipfile
    app = shell.app
    img = SS.geotiff(tmp_path / "ge.tif", width=3000, height=2000, striped=False, overviews=[2, 4, 8])
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "gp" / "ge.mpsurvey"))
        ss = shell.survey
        u = ss.project.add_feature("polygon", [[300, 200], [500, 200], [500, 400]], name="Pit")
        ss.project.set_status(u, "accepted")
        shell.show("survey_export")
        exp = shell.pages["survey_export"]
        exp.ge_detail.set("full resolution")
        n_ask = len(shell.boxes["ask"])
        exp.run_ge()
        assert "33 tiles in 4 levels" in shell.boxes["ask"][n_ask][1]
        _pump(app)
        r = exp.last_ge
        assert r and r["readback"]["ok"] and r["tiles"] == 33 and r["features"] == 1
        assert Path(r["path"]).parent == tmp_path / "gp" / "exports" and "✓ Image KMZ" in exp.ge_lbl.cget("text")
        with zipfile.ZipFile(r["path"]) as z:
            assert "doc.kml" in z.namelist() and "features.kml" in z.namelist()
        exp.run_report()
        _pump(app)
        exp.fmt.set("dxf")
        exp.gpkg.set(True)                                        # the tallest result text: DXF + GeoPackage
        shell.refresh()
        shell._primary()
        _pump(app)
        assert ss.last_export and ss.last_export["format"] == "dxf" and ss.last_export.get("gpkg")
        _resize(app, 1366, 728)
        exp._scroll_canvas.yview_moveto(1.0)                      # the page scrolls: its end can be reached
        app.update()
        for w in (exp.ge_btn, exp.ge_open, exp.report_btn, exp.ge_lbl):
            y = w.winfo_rooty() - app.winfo_rooty()
            assert w.winfo_ismapped() and y + w.winfo_height() <= app.winfo_height() + 1, (w, y, app.winfo_height())
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_measure_tool_and_undo_redo_on_the_map(shell, tmp_path):
    """Measure: points give geodesic distance and area in the status line, nothing is saved, Esc clears. Undo/redo:
    drawing, accepting, a shape edit, a delete and a whole import are undone and redone (buttons and Ctrl+Z/Y);
    the toolbar fits a 1366 px wide window."""
    app = shell.app
    img = SS.geotiff(tmp_path / "m.tif", width=2000, height=1500, striped=False, overviews=[2, 4])
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "mp" / "m.mpsurvey"))
        ss = shell.survey
        shell.show("survey_map")
        mp = shell.pages["survey_map"]
        view = mp.view
        _resize(app, 1366, 728)
        mp.toolbar.reflow()
        app.update()
        assert len(mp.toolbar.rows()) == 1, [[w.winfo_reqwidth() for w in r] for r in mp.toolbar.rows()]
        for b in (mp.undo_btn, mp.redo_btn):
            x = b.winfo_rootx() - app.winfo_rootx()
            assert b.winfo_ismapped() and x + b.winfo_width() <= app.winfo_width() + 1, (x, app.winfo_width())
        assert str(mp.undo_btn.cget("state")) == "disabled"
        # --- measure (0.05 m pixels)
        mp.tool.set("measure")
        mp._tool()
        view.set_view(-2, 1000, 750)
        app.update()
        view.measure_pts[:] = [(100.0, 100.0), (1100.0, 100.0)]          # 1000 px = 50 m
        mp.measure_changed()
        assert "50.0" in mp.status.cget("text") and "segment" in mp.status.cget("text")
        view.measure_pts.append((1100.0, 1100.0))                         # + 50 m: a closed triangle
        view.finish()
        t = mp.status.cget("text")
        assert "closed area" in t and "Finished" in t and view.find_withtag("measure")
        assert ss.project.features() == []                       # measuring saves nothing
        view.cancel_draft()
        assert view.measure_pts == [] and not view.find_withtag("measure")
        # --- undo / redo
        mp.tool.set("polygon")
        mp._tool()
        mp.add_feature("polygon", [(100, 100), (400, 100), (400, 300)])
        uid = ss.project.features()[0].uid
        mp.select(uid)
        mp.mark("accepted")
        ss.project.edit(uid, coords=[[100, 100], [500, 100], [400, 300]])   # shape edit: back to draft
        shell.refresh()
        assert ss.project.feature(uid).status == "draft" and str(mp.undo_btn.cget("state")) == "normal"
        mp.undo()
        assert ss.project.feature(uid).status == "accepted" and ss.project.feature(uid).coords[1] == [400.0, 100.0]
        view.focus_force()
        app.update()
        view.event_generate("<Control-y>")                       # redo by key
        app.update()
        assert ss.project.feature(uid).coords[1] == [500.0, 100.0]
        mp.select(uid)
        ss.project.delete(uid)
        shell.refresh()
        mp.undo()
        assert [f.uid for f in ss.project.features()] == [uid] and "Undone: delete" in mp.status.cget("text")
        view.focus_force()
        app.update()
        view.event_generate("<Control-z>")
        view.event_generate("<Control-z>")
        view.focus_force()
        app.update()
        view.event_generate("<Control-z>")
        view.event_generate("<Control-z>")
        app.update()
        assert ss.project.features() == [] and str(mp.undo_btn.cget("state")) == "disabled"
        mp.undo()
        assert "Nothing to undo" in mp.status.cget("text")
        for _ in range(3):                                       # draw, accept, shape edit; the delete stays to redo
            mp.redo()
        assert len(ss.project.features()) == 1 and str(mp.redo_btn.cget("state")) == "normal"
        assert ss.project.can_redo().startswith("delete")
        # --- a whole import is one step
        from test_survey_overlay import _demo_kml
        k = _demo_kml(ss.georef(), tmp_path / "demo.kml")
        light, _cov = ss.add_overlay(k)
        ss.import_overlay(light["id"])
        shell.refresh()
        n = len(ss.project.features())
        assert n == 1 + 4
        mp.undo()
        assert len(ss.project.features()) == 1 and "import from demo.kml" in mp.status.cget("text")
        mp.redo()
        assert len(ss.project.features()) == n
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_heights_and_volumes_in_the_app(shell, tmp_path, monkeypatch):
    """Choose a made-up DSM, measure a heap of known volume, work out a cut with the cover kept apart, save a profile and
    the CSV; an edited shape makes its result out of date; a photo and another site's file are refused."""
    from tkinter import filedialog
    from test_survey_terrain import HEAP_M3, dem, grid, heap
    app = shell.app
    src = tmp_path / "img"
    src.mkdir()
    img = SS.geotiff(src / "site.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])   # 120 × 120 m at 5 cm
    x, y = grid()
    good = dem(tmp_path / "site_dsm.tif", 300 + heap(x, y))
    pick = {"path": str(img)}
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: pick["path"])
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "tp" / "site.mpsurvey"))
        ss = shell.survey
        px = lambda *m: [v / 0.05 for v in m]
        toe = [px(29, 29), px(91, 29), px(91, 91), px(29, 91)]
        u = ss.project.add_feature("polygon", toe, name="Heap", category="stockpile (candidate)")
        ln = ss.project.add_feature("line", [px(20, 60), px(100, 60)], name="Section A")
        for f in (u, ln):
            ss.project.set_status(f, "accepted")
        shell.show("survey_terrain")
        page = shell.pages["survey_terrain"]
        assert shell.primary_btn.cget("text") == "Choose elevation file…"
        page.choose()                                              # the photo itself: refused
        assert "picture" in shell.boxes["error"][-1][1] and ss.dem() is None
        pick["path"] = str(good)
        page.choose()
        assert ss.dem().name == "site_dsm.tif" and "NOT STATED" in page.dem_lbl.cget("text")
        page.datum.set("EGM96")
        page.choose()
        assert "EGM96" in page.dem_lbl.cget("text") and shell.primary_btn.cget("text") == "Measure volume"
        choose = lambda n: page.feature.set(next(k for k in page._uids if k.startswith(n)))
        choose("Heap")
        shell._primary()
        _pump(app)
        r = ss.terrain_results()[0]
        assert r["what"] == "volume" and r["result"]["above_m3"] == pytest.approx(HEAP_M3, rel=5e-3) and not r["stale"]
        said = page.out.cget("text")                 # the only warning: ground made by a formula has no fine detail, and the page says so
        assert "10 cm" in said and said.count("\u26a0") == said.count("NO DETAIL FINER") == 1 and "NO DETAIL FINER" in page.dem_lbl.cget("text")
        for k, v in dict(floor_rl="298", density="2.5", recovery_pct="80", swell="1.25").items():
            page.cut_vars[k].set(v)
        page.run_cut()                                             # the cover thickness must be stated
        assert not app.busy and "cover" in shell.boxes["error"][-1][1]
        page.cut_vars["cover_m"].set("1.0")
        page.run_cut()
        _pump(app)
        c = ss.terrain_results()[0]["result"]
        assert c["cover_m3"] == pytest.approx(62 * 62, rel=5e-3) and "too much" in page.out.cget("text")
        choose("Section A")
        page.run_profile()
        _pump(app)
        p = ss.terrain_results()[0]["result"]
        assert p["max_rl"] == pytest.approx(306, abs=0.01) and Path(p["csv"]).read_text(encoding="utf-8-sig").startswith("chainage_m,rl_m")
        page.save_csv()
        saved = list((tmp_path / "tp" / "heights").glob("results_*.csv"))
        assert len(saved) == 1 and saved[0].read_text(encoding="utf-8-sig").count("\n") == 4
        ss.project.edit(u, coords=[px(35, 35), *toe[1:]])
        shell.refresh()
        assert [q["stale"] for q in ss.terrain_results()] == ["", "shape changed", "shape changed"]
        with open(good, "r+b") as fh:                              # the elevation file changed on disk
            fh.seek(good.stat().st_size - 8)
            fh.write(b"\x01" * 8)
        shell.refresh()
        assert "has changed" in page.dem_lbl.cget("text")
        import test_survey_terrain as TT
        monkeypatch.setattr(TT, "X0", 600000.0)                    # another site
        pick["path"] = str(dem(tmp_path / "other.tif", 300 + heap(x, y)))
        page.choose()
        assert "does not overlap" in shell.boxes["error"][-1][1]
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_distance_checks_in_the_app(shell, tmp_path, monkeypatch):
    """A pit near a road and a house: the kind left unstated is a question, stated it is a finding with its clause; the
    part too close is drawn on the map at the right place; a changed shape makes the check out of date."""
    import survey.setbacks_ui as SU
    monkeypatch.setattr(SU, "open_path", lambda *a: None)
    app = shell.app
    img = SS.geotiff(tmp_path / "d.tif", width=4000, height=3000, striped=False, overviews=[2, 4, 8])   # 200 × 150 m
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "cp" / "d.mpsurvey"))
        ss = shell.survey
        m = lambda *pts: [[x / 0.05, y / 0.05] for x, y in pts]
        add = lambda kind, pts, name, cat: ss.project.add_feature(kind, m(*pts), name=name, category=cat)
        pit = add("polygon", [(40, 50), (80, 50), (80, 90), (40, 90)], "Pit", "disturbed / excavated ground")
        road = add("line", [(100, 5), (100, 145)], "Road", "road / track")
        house = add("polygon", [(150, 60), (160, 60), (160, 70), (150, 70)], "House", "structure")
        for u in (pit, road, house):
            ss.project.set_status(u, "accepted")
        shell.show("survey_setbacks")
        page = shell.pages["survey_setbacks"]
        assert page.working.get().startswith("Pit") and "NOT STATED" in page.feats.item(road, "values")
        shell._primary()                                         # the rules must be chosen: never assumed
        assert not app.busy and "Choose which rules" in shell.boxes["error"][-1][1]
        page.rules.set(SU.S.RAJASTHAN)
        shell._primary()
        _pump(app)
        got = {r["name"]: r for r in page.run["rows"]}
        assert got["Road"]["status"] == SU.S.CONFIRM and "public road" in got["Road"]["why"]
        assert got["House"]["status"] == SU.S.OK and got["House"]["gap_m"] == pytest.approx(70, abs=0.01)
        assert "No lease boundary" in page.head.cget("text") and "Not an approval" in page.head.cget("text")
        page.feats.selection_set(road)
        page.kind.set("public road")
        page.width.set("6")
        page.set_kind()
        assert "OUT OF DATE" in page.head.cget("text")
        shell._primary()
        _pump(app)
        r = next(q for q in page.run["rows"] if q["name"] == "Road")
        assert r["status"] == SU.S.TOO_CLOSE and r["gap_m"] == pytest.approx(17, abs=0.01) and "28(1)(xvi)" in r["clause"]
        assert r["zone_m2"] == pytest.approx(28 * 40, rel=1e-3)     # the 28 m of the pit nearest the road
        x0, y0, x1, y1 = r["zone"].bounds
        assert (x0 * 0.05, y0 * 0.05, x1 * 0.05, y1 * 0.05) == pytest.approx((52, 50, 80, 90), abs=0.01)
        assert "⚠ 1" in shell.nav_buttons["survey_setbacks"].cget("text")
        page.rows.selection_set(road)
        page.show_on_map()
        view = shell.pages["survey_map"].view
        assert shell.current == "survey_map" and view.compare["uid"] == pit and view.find_withtag("compare")
        shell.show("survey_setbacks")
        page.save_csv()
        text = next((tmp_path / "cp" / "checks").glob("distances_*.csv")).read_text(encoding="utf-8-sig")
        assert "TOO CLOSE,Road,public road,17.0,45.0" in text and "Qualified Person" in text
        page.barrier.set("7.5")
        shell._primary()                                         # a barrier without its source is refused
        _pump(app)
        assert "where the figure comes from" in shell.boxes["error"][-1][1]
        page.barrier.set("")
        ss.project.edit(pit, coords=m((10, 50), (50, 50), (50, 90), (10, 90)))
        ss.project.set_status(pit, "accepted")
        shell._primary()
        _pump(app)
        assert page.run["counts"][SU.S.TOO_CLOSE] == 0           # moved away: 47 m from the road's edge
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_contours_and_sections_in_the_app(shell, tmp_path, monkeypatch):
    """Contours become an overlay layer over the image and files; a section shows a worked-out cut with soil apart, reads
    levels under the pointer, writes PDF and DXF, keeps the sheet's details, and goes out of date with its line."""
    from tkinter import filedialog
    from test_survey_terrain import dem, grid, heap
    app = shell.app
    img = SS.geotiff(tmp_path / "c.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])      # 120 × 120 m
    x, y = grid()
    dsm = dem(tmp_path / "c_dsm.tif", 300 + heap(x, y))
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(dsm))
    _show(app)
    try:
        shell.open_survey_image(str(img), project_path=str(tmp_path / "kp" / "c.mpsurvey"))
        ss = shell.survey
        m = lambda *pts: [[a / 0.05, b / 0.05] for a, b in pts]
        line = ss.project.add_feature("line", m((10, 60), (110, 60)), name="Section A", category="other")
        pit = ss.project.add_feature("polygon", m((40, 40), (80, 40), (80, 80), (40, 80)), name="Year 1", category="other")
        for u in (line, pit):
            ss.project.set_status(u, "accepted")
        shell.show("survey_terrain")
        page = shell.pages["survey_terrain"]
        page.datum.set("EGM96")
        page.choose()
        page.run_contours()
        _pump(app)
        o, = ss.overlays()
        assert o["format"] == "CONTOURS" and o["coverage"]["outside"] == 0 and "95 %" in page.con_lbl.cget("text")
        assert "tops, not the ground" in page.con_lbl.cget("text")                  # it is a DSM
        assert len(list((tmp_path / "kp" / "heights").glob("contours_1m_*"))) == 3   # dxf, prj, kmz
        three = next(q for q in ss.placed_overlays()[0]["items"] if q[1] and abs(q[1][0][0] * 0.05 - 60) < 45 and q[4] == 2)
        r = [max(abs(a * 0.05 - 60), abs(b * 0.05 - 60)) for a, b in three[1]]       # a square of the heap, in image pixels
        assert max(r) == pytest.approx(min(r), abs=1.0) and 18 < r[0] < 30
        page.run_contours()                                                          # the same again: said, not doubled
        _pump(app)
        assert len(ss.overlays()) == 1 and "already" in page.con_lbl.cget("text")
        pick = lambda n: page.feature.set(next(k for k in page._uids if k.startswith(n)))
        pick("Year 1")
        for k, v in dict(floor_rl="298", cover_m="2").items():
            page.cut_vars[k].set(v)
        page.run_cut()
        _pump(app)
        pick("Section A")
        page.sheet_vars["mine"].set("Test mine")
        page.run_section()
        _pump(app)
        rec = ss.terrain_results()[0]
        r = rec["result"]
        assert rec["what"] == "section" and Path(r["pdf"]).is_file() and Path(r["pdf"]).with_suffix(".dxf").is_file()
        assert r["cuts"][0]["cover_m2"] == pytest.approx(80, abs=0.5) and r["crossings"] == 1
        assert r["cuts"][0]["cover_m2"] + r["cuts"][0]["mineral_m2"] == pytest.approx(36 * 8 + 4 * 7.5, abs=0.5)
        assert ss.sheet()["mine"] == "Test mine" and "no benches" in page.out.cget("text")
        app.update()
        view = page.view
        assert view.sec and view.winfo_width() > 400
        d, z = view.read(62 + 50 * view.map[0])                                       # the middle of the line: the heap's top
        assert d == pytest.approx(50, abs=0.6) and z == pytest.approx(306)
        view._hover(type("E", (), {"x": 62 + 50 * view.map[0], "y": 80})())
        text = [view.itemcget(i, "text") for i in view.find_withtag("hover") if view.type(i) == "text"]
        assert len(text) == 1 and "RL 306.00" in text[0] and "dig 8.0 m" in text[0]
        ss.project.edit(line, coords=m((10, 50), (110, 50)))
        shell.refresh()
        assert ss.terrain_results()[0]["stale"] == "shape changed" and ss.terrain_results()[1]["stale"] == ""
        old = ss.project.add_feature("polygon", m((70, 40), (80, 40), (80, 80), (70, 80)), name="Old", category=ss.WORKED)
        ss.project.set_status(old, "accepted")                                       # soil is gone there: the cut must be redone
        assert ss.terrain_results()[1]["stale"] == "excavated ground changed"
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_year_wise_plan_in_the_app(shell, tmp_path, monkeypatch):
    """A pit limit on flat made-up ground: missing figures are asked for, the table matches the pit worked out by hand, the
    years become map layers that replace each other, CSV and DXF are saved, the distance checks speak, and a changed
    shape makes the plan out of date; it is kept, with what was typed, when the project is opened again."""
    from tkinter import filedialog
    import numpy as np
    import survey.yearplan_ui as YU
    from test_survey_terrain import dem, grid
    monkeypatch.setattr(YU, "open_path", lambda *a: None)
    app = shell.app
    img = SS.geotiff(tmp_path / "y.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    x, _y = grid()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(dem(tmp_path / "y_dtm.tif", np.full(x.shape, 300.0))))
    _show(app)
    try:
        proj = str(tmp_path / "yp" / "y.mpsurvey")
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        m = lambda *pts: [[a / 0.05, b / 0.05] for a, b in pts]
        pit = ss.project.add_feature("polygon", m((10, 10), (80, 10), (80, 80), (10, 80)), name="Final pit", category="other")
        dump = ss.project.add_feature("polygon", m((85, 10), (118, 10), (118, 118), (85, 118)), name="Dump", category="other")
        for u in (pit, dump):
            ss.project.set_status(u, "accepted")
        shell.show("survey_terrain")
        shell.pages["survey_terrain"].kind.set("DTM")
        shell.pages["survey_terrain"].choose()
        shell.show("survey_plan")
        page = shell.pages["survey_plan"]
        _resize(app, *app.wm_minsize())
        for name in ("survey_register", "survey_books", "advanced"):  # the longer menu still fits the smallest window
            b = shell.nav_buttons[name]
            assert b.winfo_ismapped() and b.winfo_rooty() + b.winfo_height() <= app.winfo_rooty() + app.winfo_height() + 1, name
        def inside(w):                                              # every field and button within the page's width
            right = page._scroll_canvas.winfo_rootx() + page._scroll_canvas.winfo_width()
            wide = [c for c in w.winfo_children() for c in ([c] + inside(c)) if c.winfo_ismapped()
                    and c.winfo_rootx() + c.winfo_width() > right + 1]
            return wide
        for size in (tuple(app.wm_minsize()), (1366, 728)):
            _resize(app, *size)
            for other in ("survey_terrain", "survey_setbacks", "survey_compare", "survey_accuracy", "survey_register", "survey_books", "survey_plan"):
                shell.show(other)
                app.update()
                page = shell.pages[other]
                assert [str(c).rsplit(".!", 2)[-2:] for c in inside(page._scroll_canvas)] == [], (other, size)
        pick = lambda n: next(k for k in page._uids if k.startswith(n))
        page.pit.set(pick("Final pit"))
        page.dump.set(pick("Dump"))
        page.start.set("north")
        shell._primary()
        assert not app.busy and "State the" in shell.boxes["error"][-1][1]
        typed = dict(floor_rl="291", bench_h="3", berm_w="5", face_deg="90", cover_m="3", topsoil_m="0.5", cover_bench_h="3", cover_berm_w="3",
                     cover_face_deg="90", ahead_m="5", density="2.5", recovery_pct="80", swell="1.25", years="2", first_year="2027-28",
                     max_t="100,000", dump_top="309", dump_slope="37", dump_lift="5")
        for k, v in typed.items():
            page.vars[k].set(v)
        page.vars["density"].set("2,5")
        shell._primary()
        assert not app.busy and "dot for decimals" in shell.boxes["error"][-1][1]
        page.vars["density"].set("2.5")
        shell._primary()
        assert not app.busy and "width of the dump's terraces" in shell.boxes["error"][-1][1]
        page.vars["dump_berm"].set("3")
        page.dump_from.set("north side")
        shell._primary()
        _pump(app)
        rec = ss.yearplan()
        assert rec and not rec["stale"] and [y["year"] for y in rec["years"]] == ["2027-28", "2028-29"]
        t = rec["total"]
        assert t["cover_m3"] == pytest.approx(3 * 70 * 70) and t["mineral_m3"] == pytest.approx(3 * (60 ** 2 + 50 ** 2))
        assert page.table.item(page.table.get_children()[-1], "values")[:2] == ("TOTAL", f"{t['mineral_m3'] * 2.5:,.0f}")
        assert rec["room"]["room_m3"] > 10_000 and "holds" in page.head.cget("text")
        assert rec["dump_spec"] == {"top_rl": 309, "slope_deg": 37, "lift_m": 5, "berm_m": 3, "start": "north"}
        assert t["dump_m3"] == pytest.approx(min(t["dump_room_m3"], rec["room"]["room_m3"]), rel=1e-3) and rec["years"][-1]["dump_rl"] == 309
        heap = list(page.table.cget("columns")).index("heap")
        assert page.table.item(page.table.get_children()[0], "values")[heap] == f"{rec['years'][0]['dump_rl']:.1f}"
        assert "do step 6" in page.notes.cget("text") and "No haul road ramp" in page.notes.cget("text")
        page.show_years()
        _pump(app)
        assert shell.current == "survey_map" and [o["name"] for o in ss.overlays()] == [
            "Plan 2027-28 (Final pit)", "Plan 2028-29 (Final pit)", "Plan dump (Final pit)"]
        assert {f["name"] for f in ss.overlay(ss.overlays()[-1]["id"])["features"]} == {"dump RL 305", "dump RL 309", "dump side"}
        assert shell.pages["survey_map"].view.find_withtag("overlay")
        shell.show("survey_plan")
        page.show_years()
        _pump(app)
        assert len(ss.overlays()) == 3                              # in place of the earlier ones
        page.save()
        _pump(app)
        folder = tmp_path / "yp" / "plans"
        text = next(folder.glob("*.csv")).read_text(encoding="utf-8-sig")
        assert "2028-29" in text and "TOTAL" in text and "NOT STATED" in text and "not a mine plan" in text
        assert "dump_ready_m2" in text and "Dumping starts at the: north" in text and "Height of the dump's terraces: 5" in text
        import ezdxf
        doc = ezdxf.readfile(str(next(folder.glob("*.dxf"))))
        rl = {round(e.dxf.elevation, 3) for e in doc.modelspace().query('LWPOLYLINE[layer=="MP_PLAN_2027-28"]')}
        assert rl == {291.0, 294.0} and len(doc.modelspace().query('LWPOLYLINE[layer=="MP_PIT_LIMIT"]')) == 1
        assert doc.modelspace().query('LWPOLYLINE[layer=="MP_DUMP_2028-29"]') and doc.modelspace().query('POLYLINE[layer=="MP_DUMP_2028-29_FOOT"]')
        ss.save_setbacks(rules="Rajasthan minor mineral (RMMCR 2017)")
        house = ss.project.add_feature("polygon", m((82, 100), (90, 100), (90, 110), (82, 110)), name="House", category="structure")
        ss.project.set_status(house, "accepted")
        ss.set_setback_kind(house, "inhabited site")
        lease = ss.project.add_feature("polygon", m((5, 5), (100, 5), (100, 119), (5, 119)), name="Lease", category="other")
        ss.project.set_status(lease, "accepted")
        ss.set_setback_kind(lease, "lease boundary")
        shell.show("survey_plan")
        page.pit.set(pick("Final pit"))
        page.dump.set(pick("Dump"))
        shell._primary()
        _pump(app)
        assert "TOO CLOSE to" in page.notes.cget("text") and "OUTSIDE the lease boundary" in page.notes.cget("text")
        ss.project.edit(pit, coords=m((10, 10), (75, 10), (75, 80), (10, 80)))
        shell.refresh()
        assert ss.yearplan()["stale"] and "OUT OF DATE" in page.head.cget("text")
        n = len(shell.boxes["info"])
        page.save()                                                 # nothing is drawn from a plan that no longer holds
        assert len(shell.boxes["info"]) == n + 1 and len(list(folder.glob("*.dxf"))) == 1
        shell.open_survey_image(str(img), project_path=proj)        # opened again: figures and typed values are there
        shell.show("survey_plan")
        assert page.vars["first_year"].get() == "2027-28" and len(page.table.get_children()) == 3
        assert page.vars["dump_berm"].get() == "3" and page.dump_from.get() == "north side"
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_haul_road_and_backfilling_in_the_app(shell, tmp_path, monkeypatch):
    """Both are off while their fields are blank and ask for the rest when half filled in; the road enters where a drawn line meets the
    pit limit, the figures reach the table, the map, the CSV, the DXF and a section, and everything comes back when the project is opened
    again. Moving that line makes the plan out of date."""
    from tkinter import filedialog
    import ezdxf
    import numpy as np
    import survey.yearplan_ui as YU
    from test_survey_terrain import dem, grid
    opened = []
    monkeypatch.setattr(YU, "open_path", lambda p, *a: opened.append(Path(p)))
    app = shell.app
    img = SS.geotiff(tmp_path / "h.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    x, _y = grid()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(dem(tmp_path / "h_dtm.tif", np.full(x.shape, 300.0))))
    _show(app)
    try:
        proj = str(tmp_path / "hr" / "h.mpsurvey")
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        m = lambda *pts: [[a / 0.05, b / 0.05] for a, b in pts]
        add = ss.project.add_feature
        pit = add("polygon", m((10, 10), (110, 10), (110, 110), (10, 110)), name="Final pit", category="other")
        way = add("line", m((118, 40), (104, 40)), name="Village track", category="road / track")          # crosses the east edge
        far = add("point", m((50, 50)), name="Middle", category="other")
        cut = add("line", m((2, 60), (118, 60)), name="Section A", category="other")
        for u in (pit, way, far, cut):
            ss.project.set_status(u, "accepted")
        shell.show("survey_terrain")
        ter = shell.pages["survey_terrain"]
        ter.kind.set("DTM")
        ter.choose()
        shell.show("survey_plan")
        page = shell.pages["survey_plan"]
        assert "north side" in page.entry_box.cget("values") and any("Village track" in v for v in page.entry_box.cget("values"))
        page.start.set("west")
        for k, v in dict(floor_rl="294", bench_h="3", berm_w="5", face_deg="90", cover_m="0", density="2.5", recovery_pct="40", swell="1.25",
                         years="3", first_year="2027-28", road_width="6").items():
            page.vars[k].set(v)

        def refused(text):
            n = len(shell.boxes["error"])
            page.run()
            assert not app.busy and len(shell.boxes["error"]) == n + 1 and text in shell.boxes["error"][-1][1], shell.boxes["error"][-1]
        refused("State the gradient of the haul road")
        page.vars["road_grade"].set("10")
        page.vars["road_radius"].set("6")
        page.entry.set(next(v for v in page._entries if v.startswith("Middle")))
        refused("comes to the edge of the pit")
        page.entry.set("east side")
        page.vars["fill_top"].set("300")
        refused("State the side slope of the fill")
        page.vars["fill_slope"].set("35")
        page.vars["fill_keep"].set("8")
        page.entry.set(next(v for v in page._entries if v.startswith("Village track")))
        page.run()
        _pump(app)
        rec = ss.yearplan()
        assert rec["road_from"] == way and rec["entry_name"] == "Village track" and rec["total"]["backfill_m3"] > 1000
        minx, miny = 500000.0 + 110, 2700000.0 - 40
        assert rec["road_spec"]["at"] == pytest.approx([minx, miny], abs=0.2)
        row = page.table.item(page.table.get_children()[-1], "values")
        back = list(page.table.cget("columns")).index("back")
        assert row[back] == f"{rec['total']['backfill_m3']:,.0f}"
        said = page.notes.cget("text")
        assert "Haul road 6 m wide at 1 in 10" in said and "goes back into the worked-out pit" in said
        page.show_years()
        _pump(app)
        names = [o["name"] for o in ss.overlays()]
        assert names[-2:] == ["Plan fill (Final pit)", "Plan haul road (Final pit)"] and len(names) == 5
        assert {f["kind"] for f in ss.overlay(ss.overlays()[-1]["id"])["features"]} == {"polygon", "line"}

        page.made = None                                            # as after a restart: worked out again from what was typed
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        shell.show("survey_plan")
        assert page.vars["road_width"].get() == "6" and page.vars["fill_keep"].get() == "8" and page.entry.get().startswith("Village track")
        page.save()
        _pump(app)
        folder = tmp_path / "hr" / "plans"
        text = next(folder.glob("*.csv")).read_text(encoding="utf-8-sig")
        assert "backfill_m3" in text and "Haul road width: 6" in text and "Haul road enters at: Village track" in text
        layers = {e.dxf.layer for e in ezdxf.readfile(str(next(folder.glob("*.dxf")))).modelspace()}
        assert {"MP_HAUL_ROAD", "MP_HAUL_ROAD_EDGE", "MP_FILL_2029-30"} <= layers
        page.make_sheets()
        _pump(app)
        assert opened[-1].read_bytes()[:5] == b"%PDF-" and "4 pages" in app.status.get()
        shell.show("survey_terrain")
        ter.feature.set(next(k for k in ter._uids if k.startswith("Section A")))
        ter.run_section()
        _pump(app)
        years = ss.terrain_results()[0]["result"]["years"]
        assert years[0]["fill_m2"] == 0 and years[-1]["fill_m2"] > 0 and "Filled back on this section" in ter.out.cget("text")
        assert any("waste filled back" in ter.view.itemcget(i, "text") for i in ter.view.find_all() if ter.view.type(i) == "text")

        shell.show("survey_plan")
        for size in (tuple(app.wm_minsize()), (1366, 728)):
            _resize(app, *size)
            app.update()
            right = page._scroll_canvas.winfo_rootx() + page._scroll_canvas.winfo_width()
            assert page.entry_box.winfo_rootx() + page.entry_box.winfo_width() <= right + 1
            assert page.table.winfo_rootx() + sum(page.table.column(c, "width") for c in page.table.cget("columns")) <= right + 1
        ss.project.edit(way, coords=m((118, 80), (104, 80)))
        shell.refresh()
        assert ss.yearplan()["stale"]
        for k in ("road_width", "road_grade", "road_radius", "fill_top", "fill_slope", "fill_keep"):       # blank again: both are off
            page.vars[k].set("")
        page.run()
        _pump(app)
        rec = ss.yearplan()
        assert not rec["stale"] and rec["road_spec"] is None and rec["fill_spec"] is None and "No haul road ramp" in page.notes.cget("text")
        assert page.table.item(page.table.get_children()[-1], "values")[back] == "—"
        page.show_years()
        _pump(app)
        assert len(ss.overlays()) == 3
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_years_on_sections_and_plan_sheets_in_the_app(shell, tmp_path, monkeypatch):
    """The plan's years appear on a section, also after the project is opened again (the plan is worked out anew from what was
    typed) and go out of date with the plan; the year sheets and the surface plan are made from the same project, share the names
    typed once, and say what is missing."""
    import re
    from tkinter import filedialog
    import numpy as np
    import survey.planreport as PR
    import survey.ui as SU
    import survey.yearplan_ui as YU
    from test_survey_terrain import dem, grid
    opened = []
    monkeypatch.setattr(YU, "open_path", lambda p, *a: opened.append(Path(p)))
    app = shell.app
    img = SS.geotiff(tmp_path / "s.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    x, _y = grid()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(dem(tmp_path / "s_dtm.tif", np.full(x.shape, 300.0))))
    _show(app)
    try:
        shell.pages["survey_terrain"].datum.set("EGM96")            # typed for another site
        proj = str(tmp_path / "sp" / "s.mpsurvey")
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        m = lambda *pts: [[a / 0.05, b / 0.05] for a, b in pts]
        add = ss.project.add_feature
        pit = add("polygon", m((10, 10), (80, 10), (80, 80), (10, 80)), name="Final pit", category="other")
        line = add("line", m((45, 2), (45, 118)), name="Section A", category="other")
        lease = add("polygon", m((3, 3), (117, 3), (117, 117), (3, 117)), name="Lease", category="other")
        mark = add("point", m((3, 3)), name="Pillar 1", category="marker / reference (unverified)")
        for u in (pit, line, lease, mark):
            ss.project.set_status(u, "accepted")
        shell.show("survey_export")                                 # a surface plan needs no heights
        exp = shell.pages["survey_export"]
        assert exp.plan_area.get() == SU.WHOLE_IMAGE
        exp.sheet_fields.vars["mine"].set("Test mine")
        exp.sheet_fields._typed()
        exp.run_plan()
        assert ss.sheet()["mine"] == "Test mine"
        _pump(app)
        text = exp.plan_lbl.cget("text")
        assert "A3 sheet at 1:1000" in text and "No lease boundary" in text and "lease holder, purpose, date of survey" in text
        assert Path(exp.last_plan["path"]).read_bytes()[:5] == b"%PDF-" and str(exp.plan_open.cget("state")) == "normal"
        ss.set_setback_kind(lease, "lease boundary")
        shell.refresh()
        assert exp.plan_area.get().startswith("Lease (lease boundary)")          # offered first once it is marked
        shell.show("survey_terrain")
        ter = shell.pages["survey_terrain"]
        assert ter.sheet_vars["mine"].get() == "Test mine"                       # typed once, there on both pages
        assert ter.datum.get() == "" and ter.kind.get() == "DSM"                 # nothing left from the project open before
        ter.kind.set("DTM")
        ter.choose()
        shell.show("survey_plan")
        page = shell.pages["survey_plan"]
        n = len(shell.boxes["info"])
        page.make_sheets()                                          # no plan yet: said, nothing made
        assert len(shell.boxes["info"]) == n + 1 and not app.busy
        pick = lambda q, name: next(k for k in q._uids if k.startswith(name))
        page.pit.set(pick(page, "Final pit"))
        page.start.set("north")
        for k, v in dict(floor_rl="291", bench_h="3", berm_w="5", face_deg="90", cover_m="3", cover_bench_h="3", cover_berm_w="3",
                         cover_face_deg="90", ahead_m="5", density="2.5", recovery_pct="80", swell="1.25", years="2",
                         first_year="2027-28").items():
            page.vars[k].set(v)
        page.run()
        _pump(app)
        assert len(ss.yearplan()["years"]) == 2

        def section():
            shell.show("survey_terrain")
            ter.feature.set(pick(ter, "Section A"))
            ter.run_section()
            _pump(app)
            return ss.terrain_results()[0]
        rec = section()
        years = rec["result"]["years"]
        assert [y["year"] for y in years] == ["2027-28", "2028-29"] and rec["stale"] == ""
        assert sum(y["cover_m2"] for y in years) == pytest.approx(3 * 70, abs=1.5)                    # down the middle: 3 m over 70 m
        assert sum(y["mineral_m2"] for y in years) == pytest.approx(3 * (60 + 50), abs=1.5)
        assert "2028-29" in ter.out.cget("text")
        texts = [ter.view.itemcget(i, "text") for i in ter.view.find_all() if ter.view.type(i) == "text"]
        assert any("2027-28" in q for q in texts)
        ter.with_plan.set(False)
        assert section()["result"]["years"] == []
        ter.with_plan.set(True)

        page.made = None                                            # as after a restart: the grids are gone, the plan is not
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        again = section()["result"]["years"]
        assert again == years and page.made is not None
        page.made = None
        shell.show("survey_plan")
        page.make_sheets()
        _pump(app)
        pdf = opened[-1]
        assert pdf.parent == tmp_path / "sp" / "plans" and len(re.findall(rb"/Type /Page\b", pdf.read_bytes())) == 3
        assert "3 pages, A3 at 1:500" in app.status.get() and "lease holder" in app.status.get()
        shell.show("survey_export")
        exp.plan_scale.set("1:2000")
        exp.run_plan()
        _pump(app)
        assert "1:2000" in exp.plan_lbl.cget("text") and "No contour falls" in exp.plan_lbl.cget("text")        # the ground is flat
        assert "No lease boundary" not in exp.plan_lbl.cget("text")
        _resize(app, *app.wm_minsize())
        app.update()
        right = exp._scroll_canvas.winfo_rootx() + exp._scroll_canvas.winfo_width()
        wide = [w for w in (exp.plan_area_box, exp.plan_btn, exp.plan_open, exp.sheet_fields, *exp.plan_area_box.master.winfo_children())
                if w.winfo_rootx() + w.winfo_width() > right + 1]
        assert wide == []

        shell.show("survey_plan")                                   # the report: the same names, the section made above, the checks of today
        assert page.sheet_fields.vars["mine"].get() == "Test mine"
        page.sheet_fields.vars["holder"].set("A holder")
        seen = {}
        write = PR.write
        monkeypatch.setattr(PR, "write", lambda out, data, drawings, tick: seen.update(data=data, drawings=drawings) or write(out, data, drawings, tick))
        page.made = None
        page.make_report()
        _pump(app)
        pdf, data = opened[-1], seen["data"]
        assert pdf.parent == tmp_path / "sp" / "reports" and pdf.name.startswith("plan_report_") and ss.sheet()["holder"] == "A holder"
        assert [t for t, _m in seen["drawings"]] == ["surface plan of the lease", "all years", "end of 2027-28", "end of 2028-29", "section A–A'"]
        sheets = len(re.findall(rb"/Type /Page\b", pdf.read_bytes()))
        assert f"{sheets} pages" in app.status.get() and "purpose, date of survey" in app.status.get() and "Not in it" not in app.status.get()
        assert data["checks"] is None and "have not been checked" in " ".join(PR.urgent(data))
        assert dict(data["stated"][0][1])["Deepest floor (RL, m)"] == "291" and data["photo"]["rgba"] is not None
        assert {w for w, _g in data["photo"]["shapes"]} == {"pit limit", "lease boundary"} and data["photo"]["m_per_px"] == pytest.approx(0.05, rel=0.01)
        assert dict(data["sources"])["Area of the pit limit"].startswith("4,900 m²") and "°" in data["place"]
        ss.save_setbacks(rules="Rajasthan minor mineral (RMMCR 2017)")      # chosen after the plan: the report checks now, the plan is not made again
        page.scale.set("1:2000")
        page.make_report()
        _pump(app)
        data = seen["data"]
        assert data["checks"]["counts"]["OK"] == 1 and PR.urgent(data) == [] and not any("not checked: do step 6" in q for q in PR.open_points(data))
        assert opened[-1].read_bytes()[:5] == b"%PDF-"
        for size in (tuple(app.wm_minsize()), (1366, 728)):
            _resize(app, *size)
            app.update()
            right = page._scroll_canvas.winfo_rootx() + page._scroll_canvas.winfo_width()
            assert page.sheet_fields.winfo_rootx() + page.sheet_fields.winfo_width() <= right + 1
            assert all(w.winfo_rootx() + w.winfo_width() <= right + 1 for q in page.sheet_fields.master.winfo_children() if q.winfo_class() == "TFrame"
                       for w in q.winfo_children())

        ss.project.edit(pit, coords=m((10, 10), (75, 10), (75, 80), (10, 80)))
        shell.refresh()
        assert [r["stale"] for r in ss.terrain_results()] == ["year-wise plan changed", "", "year-wise plan changed"]
        late = section()["result"]
        assert late["years"] == [] and late["plan_when"] is None    # nothing is drawn from a plan that no longer holds
        n = len(shell.boxes["info"])
        page.make_sheets()
        page.make_report()
        assert len(shell.boxes["info"]) == n + 2 and not app.busy
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_two_surveys_compared_in_the_app(shell, tmp_path, monkeypatch):
    """A year of the plan is dug and a heap is put down between two made-up surveys: what is missing is asked for, the figures are the ones
    that were made, layers replace each other and keep their colours, the PDF and the CSV are saved, a changed shape makes the comparison
    out of date, and everything typed is there when the project is opened again."""
    from tkinter import filedialog
    import numpy as np
    import survey.compare_ui as CU
    from survey import yearplan as Y
    from test_survey_terrain import X0, Y0, dem, grid
    monkeypatch.setattr(CU, "open_path", lambda *a: None)
    app = shell.app
    img = SS.geotiff(tmp_path / "t.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    x, y = grid()
    base = np.full(x.shape, 300.0)
    pick = {"path": str(dem(tmp_path / "old.tif", base))}
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: pick["path"])
    _show(app)
    try:
        proj = str(tmp_path / "tw" / "t.mpsurvey")
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        m = lambda *pts: [[a / 0.05, b / 0.05] for a, b in pts]
        rect = lambda a, b, c, d: m((a, b), (c, b), (c, d), (a, d))
        uid = {}
        for name, shape in (("Final pit", rect(10, 10, 80, 80)), ("Dump", rect(85, 10, 118, 80)), ("Road", rect(2, 100, 118, 118)), ("Lease", rect(1, 1, 119, 119))):
            uid[name] = ss.project.add_feature("polygon", shape, name=name, category="other")
            ss.project.set_status(uid[name], "accepted")
        ss.set_setback_kind(uid["Lease"], "lease boundary")
        shell.show("survey_compare")
        page = shell.pages["survey_compare"]
        assert shell.primary_btn.cget("text") == "Compare the two surveys" and "Nothing compared yet" in page.head.cget("text")
        page.choose()
        assert "step 5 first" in shell.boxes["error"][-1][1]
        heights = shell.pages["survey_terrain"]
        shell.show("survey_terrain")
        heights.kind.set("DTM")
        heights.datum.set("EGM96")
        heights.choose()
        shell.show("survey_plan")
        plan = shell.pages["survey_plan"]
        plan.pit.set(next(k for k in plan._uids if k.startswith("Final pit")))
        plan.start.set("north")
        for k, v in dict(floor_rl="291", bench_h="3", berm_w="5", face_deg="90", cover_m="3", topsoil_m="0.5", cover_bench_h="3", cover_berm_w="3", cover_face_deg="90",
                         ahead_m="5", density="2.5", recovery_pct="80", swell="1.25", years="2", first_year="2027-28").items():
            plan.vars[k].set(v)
        shell._primary()
        _pump(app)
        made = plan.made["plan"]
        first = made["years"][0]
        dug = first["mineral_m3"] + first["cover_m3"]
        g, z = made["grid"]["ground"], base.copy()
        X, Yy = g.surf.centres()
        r0, c0 = int(round((Y0 - Yy[0]) / 0.5 - 0.5)), int(round((X[0] - X0) / 0.5 - 0.5))
        z[r0:r0 + g.z.shape[0], c0:c0 + g.z.shape[1]][g.inside] = Y.surface(g, Y.Design(**made["design"]), *made["grid"]["ends"][0])[g.inside]
        z[(x > 90) & (x < 110) & (y > 20) & (y < 60)] += 2                          # 1,600 m³
        shell.show("survey_compare")
        page.kind.set("DTM")
        page.datum.set("EGM96")
        page.choose()                                                               # the same file again
        assert "file of step 5" in shell.boxes["error"][-1][1] and ss.other_dem() is None
        shell._primary()
        assert not app.busy and "day-month-year" in shell.boxes["error"][-1][1]
        page.vars["date"].set("01-01-2026")
        page.vars["other_date"].set("01-12-2026")
        shell._primary()
        assert not app.busy and "of the other survey first" in shell.boxes["error"][-1][1]
        pick["path"] = str(dem(tmp_path / "new.tif", z + 0.3))
        page.choose()
        assert ss.other_dem().name == "new.tif" and "new.tif" in page.other_lbl.cget("text") and ss.dem().name == "old.tif"
        page.save_csv()                                                             # nothing compared: nothing saved
        assert "Compare the two surveys' first" in shell.boxes["info"][-1][1] and not (tmp_path / "tw" / "reports").exists()
        shell._primary()
        _pump(app)
        assert "Mark some ground" in shell.boxes["error"][-1][1] and ss.comparison() is None
        lines = page.steady.get(0, "end")
        assert [q.split("  ")[0] for q in lines] == ["Final pit", "Dump", "Road"]   # the lease is not a piece of ground to choose
        page.steady.selection_set(2)
        page.year.set("2027-28")
        shell._primary()
        _pump(app)
        rec = ss.comparison()
        r = rec["record"]
        assert not rec["stale"] and r["shift_m"] == pytest.approx(0.3, abs=1e-3) and [q["name"] for q in r["rows"]] == ["Final pit", "Dump"]
        assert r["rows"][0]["dug_m3"] == pytest.approx(dug, rel=2e-3) and r["rows"][1]["put_m3"] == pytest.approx(1600, rel=2e-3)
        assert r["plan"]["behind_m3"] == r["plan"]["early_m3"] == r["plan"]["never_m3"] == 0 and "as the plan has it" in page.notes.cget("text")
        cells = [page.table.item(q, "values") for q in page.table.get_children()]
        assert [q[0] for q in cells] == ["Final pit", "Dump", "Outside these areas", "All the ground in both files"] and cells[1][2] == f"{r['rows'][1]['put_m3']:,.0f}"
        assert "shift of +0.30 m was taken out" in page.head.cget("text") and shell._survey_marks()["survey_compare"] == "✓"
        # the register sets what was dug beside the plan, also when next month's file stands in step 5
        own, reg = ss.dem(), shell.pages["survey_register"]
        planned = reg._planned()
        assert planned["years"]["2027-28"] == pytest.approx(dug) and planned["pit"] == "area:final pit"
        ss.set_dem(ss.other_dem())
        assert ss.yearplan()["stale"] and reg._planned() == planned
        ss.set_dem(own)
        assert not ss.yearplan()["stale"] and not ss.comparison()["stale"]
        for _ in range(2):                                                          # shown twice: in place of the earlier ones
            shell.show("survey_compare")
            page.show_map()
            _pump(app)
        from survey.comparesheet import ON_PHOTO
        assert shell.current == "survey_map" and [(o["name"].split(" 01")[0], o["colour"]) for o in ss.overlays()] == [("Dug", ON_PHOTO[1]), ("Put down", ON_PHOTO[2])]
        assert shell.pages["survey_map"].view.find_withtag("overlay")
        shell.show("survey_compare")
        page.sheet_fields.vars["mine"].set("Made-up mine")
        page.make_report()
        _pump(app)
        folder = tmp_path / "tw" / "reports"
        pdfs = list(folder.glob("two_surveys_*.pdf"))
        assert len(pdfs) == 1 and pdfs[0].read_bytes()[:5] == b"%PDF-" and "pages" in app.status.get() and ss.sheet()["mine"] == "Made-up mine"
        page.save_csv()
        text = next(folder.glob("two_surveys_*.csv")).read_text(encoding="utf-8-sig")
        assert "Final pit" in text and "Shift taken out: +0.300 m" in text and "2027-28" in text
        # opened again: the typed values, the ground chosen and the figures are there, and the grids are worked out again when needed
        page.made = plan.made = page._proj = None                                   # as after a restart of the app
        for v in (*page.vars.values(), page.year, page.kind, page.datum):
            v.set("")
        page.steady.selection_clear(0, "end")
        shell.open_survey_image(str(img), project_path=proj)
        shell.show("survey_compare")
        assert page.made is None and page.vars["other_date"].get() == "01-12-2026" and page.year.get() == "2027-28" and page.kind.get() == "DTM"
        assert [page.steady.get(i).split("  ")[0] for i in page.steady.curselection()] == ["Road"] and len(page.table.get_children()) == 4
        page.show_map()
        _pump(app)
        assert page.made and len(ss.overlays()) == 2
        ss.project.edit(uid["Dump"], coords=rect(85, 10, 100, 80))
        shell.show("survey_compare")
        assert ss.comparison()["stale"] and "OUT OF DATE" in page.head.cget("text")
        n = len(shell.boxes["info"])
        page.make_report()
        assert len(shell.boxes["info"]) == n + 1 and not app.busy and len(list(folder.glob("*.pdf"))) == 1
        assert uid["Dump"] not in page._uids                                        # an edited shape goes back to review first
        ss.project.set_status(uid["Dump"], "accepted")
        shell.refresh()
        page.steady.selection_clear(0, "end")
        page.steady.selection_set(page._uids.index(uid["Dump"]))                    # the dump did change: said, not hidden
        page.year.set(CU.NO_PLAN)
        page.vars["limit"].set("0,2")
        shell._primary()
        assert not app.busy and "dot for decimals" in shell.boxes["error"][-1][1]
        page.vars["limit"].set("0.2")
        shell._primary()
        _pump(app)
        assert not ss.comparison()["stale"] and ss.comparison()["record"]["typed_limit"] and "did change" in page.notes.cget("text")
        # water drawn on the map is left out, unless the box is cleared; giving a shape that category makes the comparison out of date
        assert page.leave.get() and "none drawn yet" in page.leave_box.cget("text") and ss.comparison()["leave"] and ss.comparison()["record"]["left_out"] is None
        pond = ss.project.add_feature("polygon", rect(85, 85, 118, 98), name="Pond", category="other")
        ss.project.set_status(pond, "accepted")
        for box, category, listed in ((True, "other", True), (True, "water (candidate)", False), (False, "water (candidate)", True)):
            ss.project.edit(pond, category=category)
            ss.project.set_status(pond, "accepted")
            shell.refresh()
            assert ss.comparison()["stale"] == (category != "other" and box or category == "other")
            page.leave.set(box)
            shell._primary()
            _pump(app)
            r = ss.comparison()["record"]
            assert ("Pond" in [q["name"] for q in r["rows"]]) == listed and (r["left_out"] is None) == listed and not ss.comparison()["stale"]
        assert "1 accepted area with" in page.leave_box.cget("text")
        page._proj = None                                                           # the box is as it was when the project is opened again
        page.leave.set(True)
        page.refresh()
        assert not page.leave.get()
        ss.project.edit(uid["Final pit"], coords=rect(10, 10, 70, 80))              # another pit: the plan was not made for it
        assert ss.yearplan()["stale"] and reg._planned() is None
        ss.project.edit(uid["Final pit"], coords=rect(10, 10, 80, 80))
        ss.project.set_status(uid["Final pit"], "accepted")
        shell.pages["survey_compare"].refresh()
        assert [page.steady.get(i).split("  ")[0] for i in page.steady.curselection()] == ["Dump"]
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_accuracy_check_in_the_app(shell, tmp_path, monkeypatch):
    """A made-up elevation file that is 4 cm too high, with one wrong point: the list is read, the wrong point is named and only left out with a reason,
    the other pages and the two-survey file are kept apart, layers, PDF and CSV are saved, and everything is there when the project is opened again."""
    from tkinter import filedialog, simpledialog
    import numpy as np
    import survey.accuracy_ui as AU
    from test_survey_terrain import X0, Y0, dem, grid
    monkeypatch.setattr(AU, "open_path", lambda *a: None)
    app = shell.app
    img = SS.geotiff(tmp_path / "a.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    x, y = grid()
    ground = lambda a, b: 300 + 0.03 * a + 0.01 * b
    pick, said = {"path": ""}, {"why": ""}
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: pick["path"])
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: said["why"])
    rng = np.random.default_rng(6)
    px, py = rng.uniform(5, 115, 31), rng.uniform(5, 115, 31)
    e = 0.04 + rng.normal(0, 0.01, 31)
    e[4] = 0.9
    lst = tmp_path / "points.csv"
    lst.write_text("Point,Easting,Northing,RL\n" + "\n".join(f"CP{i},{X0 + a:.3f},{Y0 - b:.3f},{ground(a, b) - v:.3f}" for i, (a, b, v) in enumerate(zip(px, py, e))), encoding="utf-8")
    _show(app)
    try:
        proj = str(tmp_path / "ac" / "a.mpsurvey")
        shell.open_survey_image(str(img), project_path=proj)
        ss = shell.survey
        pit = ss.project.add_feature("polygon", [[v / 0.05 for v in q] for q in ((10, 10), (110, 10), (110, 110), (10, 110))], name="Final pit", category="other")
        ss.project.set_status(pit, "accepted")
        shell.show("survey_accuracy")
        page = shell.pages["survey_accuracy"]
        assert shell.primary_btn.cget("text") == "Choose elevation file…" and "No elevation file" in page.head.cget("text")
        page.choose()
        assert "in step 5 first" in shell.boxes["error"][-1][1]
        pick["path"] = str(dem(tmp_path / "a_dtm.tif", ground(x, y)))
        heights = shell.pages["survey_terrain"]
        shell.show("survey_terrain")
        heights.kind.set("DTM")
        heights.datum.set("EGM96")
        heights.choose()
        assert "NOT CHECKED against points" in heights.dem_lbl.cget("text")
        shell.show("survey_accuracy")
        assert shell.primary_btn.cget("text") == "Choose the list of points…" and "Not checked yet" in page.head.cget("text")
        page.make_report()
        assert "Choose the list of points first" in shell.boxes["error"][-1][1]
        page.vars["limit"].set("5")                                                  # 5 cm typed as 5 m is still possible, 50 is not
        page.vars["own"].set("50")
        page.choose()
        assert not app.busy and "5 cm is 0.05" in shell.boxes["error"][-1][1]
        page.vars["own"].set("0.015")
        page.vars["limit"].set("0.10")
        page.vars["datum"].set("EGM96")
        page.role.set(AU.A.INDEPENDENT)
        pick["path"] = str(lst)
        shell._primary()
        _pump(app)
        rec, j = ss.accuracy(ss.dem())
        assert j["n"] == 31 and j["bad"] == ["CP4"] and j["verdict"] == AU.A.OUT and rec["list"]["name"] == "points.csv"
        first = page.table.item(page.table.get_children()[0], "values")
        assert first[0] == "CP4" and first[5] == "+90 cm" and first[6] == "DOES NOT FIT" and len(page.table.get_children()) == 31
        assert "OUTSIDE the limit of 10 cm" in page.head.cget("text") and "CP4" in page.notes.cget("text") and shell._survey_marks()["survey_accuracy"] == "⚠"
        page.table.selection_set("4")
        page.toggle()                                                                # no reason given: it stays in
        assert ss.accuracy(ss.dem())[1]["n"] == 31
        said["why"] = "stood on a parked dumper"
        page.toggle()
        j = ss.accuracy(ss.dem())[1]
        assert j["n"] == 30 and j["verdict"] == AU.A.OK and j["stats"]["mean"] == pytest.approx(0.04, abs=0.006) and shell._survey_marks()["survey_accuracy"] == "✓"
        assert "stood on a parked dumper" in page.notes.cget("text") and "4." in page.head.cget("text") and "too high: not chance" in page.notes.cget("text")
        v = page.volumes.item(page.volumes.get_children()[0], "values")
        assert v[0] == "Final pit" and v[1] == "10,000" and v[2] == f"±{j['stats']['mean'] * 1e4:,.0f}"
        for _ in range(2):
            shell.show("survey_accuracy")
            page.show_map()
            app.update()
        assert shell.current == "survey_map" and [o["name"].split(" (")[0] for o in ss.overlays()] == ["Height file too high", "Points not counted"]
        assert shell.pages["survey_map"].view.find_withtag("overlay")
        shell.show("survey_accuracy")
        page.make_report()
        _pump(app)
        page.save_csv()
        folder = tmp_path / "ac" / "reports"
        assert next(folder.glob("accuracy_*.pdf")).read_bytes()[:5] == b"%PDF-" and "stood on a parked dumper" in next(folder.glob("accuracy_*.csv")).read_text(encoding="utf-8-sig")
        shell.show("survey_terrain")
        assert "at 30 independent points" in heights.dem_lbl.cget("text")
        # the limit is changed: worked out again from the saved levels, without the list
        lst.unlink()
        shell.show("survey_accuracy")
        page.vars["limit"].set("0.02")
        page.apply()
        assert ss.accuracy(ss.dem())[1]["verdict"] == AU.A.OUT and "OUTSIDE the limit of 2.0 cm" in page.head.cget("text")
        page.vars["crs"].set("4326")
        page.apply()
        assert "Choose the list of points again" in shell.boxes["error"][-1][1]
        # the other survey's file has its own check
        page.which.set(AU.FILES["other_dem"])
        page.refresh()
        assert "choose it in step 8" in page.file_lbl.cget("text") and not page.table.get_children() and page.vars["limit"].get() == ""
        page.which.set(AU.FILES["dem"])
        page._key = None                                                             # as after a restart
        shell.open_survey_image(str(img), project_path=proj)
        shell.show("survey_accuracy")
        assert page.vars["limit"].get() == "0.02" and page.role.get() == AU.A.INDEPENDENT and len(page.table.get_children()) == 31 and page.vars["crs"].get() == ""
        page.table.selection_set("4")
        page.toggle()                                                                # taken back in: no reason is asked for
        assert ss.accuracy(ss.dem())[1]["n"] == 31
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_quantity_register_in_the_app(shell, tmp_path, monkeypatch):
    """Three made-up surveys: two periods are kept and added up, the direct comparison becomes their check, the same period is only replaced after asking,
    a line is left out with a reason, and the register survives a restart and is taken in by another project of the site, whose own file is only read."""
    from tkinter import filedialog, simpledialog
    import survey.register_ui as RU
    from survey import register as G
    from survey.terrain import inspect_dem
    from test_survey_terrain import dem, grid
    monkeypatch.setattr(RU, "open_path", lambda *a: None)
    app = shell.app
    img = SS.geotiff(tmp_path / "q.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    x, y = grid()
    files, z = {}, 300 + 0 * x
    for i, name in enumerate(("jan", "feb", "mar")):                                # each month 1,600 m³ out of the pit; the dump gets 400 m³ in the second
        z = z - (i > 0) * 1.0 * ((x > 20) & (x < 60) & (y > 20) & (y < 60)) + (i == 2) * 1.0 * ((x > 90) & (x < 110) & (y > 20) & (y < 40))
        files[name] = inspect_dem(dem(tmp_path / f"{name}.tif", z), "DTM", "EGM96")
    said, asked, warned = {"why": ""}, [], []
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: said["why"])
    monkeypatch.setattr(RU.messagebox, "askyesno", lambda t, text, **k: asked.append(text) or said.get("yes", True))
    monkeypatch.setattr(RU.messagebox, "showwarning", lambda t, text, **k: warned.append(text))
    _show(app)
    try:
        proj = tmp_path / "qr" / "q.mpsurvey"
        shell.open_survey_image(str(img), project_path=str(proj))
        ss = shell.survey
        rect = lambda a, b, c, d: [[p / 0.05, q / 0.05] for p, q in ((a, b), (c, b), (c, d), (a, d))]
        uid = {}
        for name, shape in (("Final pit", rect(10, 10, 80, 80)), ("Dump", rect(85, 10, 118, 80)), ("Road", rect(2, 90, 118, 118))):
            uid[name] = ss.project.add_feature("polygon", shape, name=name, category="other")
            ss.project.set_status(uid[name], "accepted")
        shell.show("survey_register")
        page, two = shell.pages["survey_register"], shell.pages["survey_compare"]
        assert shell.primary_btn.cget("text") == "Go to Two surveys" and "The register is empty" in page.head.cget("text") and shell._survey_marks()["survey_register"] == ""
        page.add()
        assert "Compare two surveys in step 8 first" in shell.boxes["error"][-1][1]
        page.make_report()
        assert "The register is empty" in shell.boxes["info"][-1][1]

        def compare(a, b, da, db):
            ss.set_dem(files[a])
            ss.set_other_dem(files[b])
            shell.show("survey_compare")
            two.vars["date"].set(da)
            two.vars["other_date"].set(db)
            two.steady.selection_clear(0, "end")
            two.steady.selection_set(two._uids.index(uid["Road"]))
            two.run()
            _pump(app)
        compare("jan", "feb", "31-01-2026", "28-02-2026")
        shell.show("survey_register")
        assert shell.primary_btn.cget("text") == "Add the comparison of step 8" and "is not in the register yet" in page.waiting.cget("text")
        shell._primary()
        assert [q["whole"]["dug_m3"] for q in ss.register()["lines"]] == [pytest.approx(1600, rel=2e-3)] and "is in the register" in page.waiting.cget("text")
        page.add()
        assert "is in the register already" in shell.boxes["error"][-1][1] and len(ss.register()["lines"]) == 1
        # an outline is changed: the old comparison cannot be added, the line that is kept does not change
        ss.project.edit(uid["Dump"], coords=rect(85, 10, 118, 82))
        ss.project.set_status(uid["Dump"], "accepted")
        ss.changed("features")
        page.add()
        assert "out of date" in shell.boxes["error"][-1][1] and "out of date" in page.waiting.cget("text") and shell._survey_marks()["survey_register"] == "✓ 1"
        # the later file may be the one of step 5
        compare("mar", "feb", "31-03-2026", "28-02-2026")
        page.add()                                                                  # the button on the page of step 8
        assert shell.current == "survey_register"
        q = ss.register()["lines"][1]
        assert (q["earlier"]["name"], q["later"]["name"], q["later"]["file"]) == ("feb.tif", "mar.tif", files["mar"].fingerprint) and q["earlier"]["checked"].startswith("NOT CHECKED")
        compare("jan", "mar", "31-01-2026", "31-03-2026")
        page.add()
        assert "3,2" in page.head.cget("text") and "in 2 periods" in page.head.cget("text") and "was also compared directly" in page.notes.cget("text")
        cells = [page.table.item(i, "values") for i in page.table.get_children()]
        assert [c[8].split(":")[0] for c in cells] == ["yes", "no", "yes"] and cells[1][2] == "59"
        assert [page.sums.item(i, "values")[0] for i in page.sums.get_children()] == ["February 2026", "March 2026"]
        # by area, with tonnes
        page.area.set("Final pit")
        page._other_area()
        page.weight.set("25")
        page.set_weight()
        assert "between 0.5 and 8" in shell.boxes["error"][-1][1] and not ss.register()["weights"]
        page.weight.set("2.5")
        page.set_weight()
        page.unit.set("year (April to March)")
        page.refresh()
        row = page.sums.item(page.sums.get_children()[0], "values")
        assert row[0] == "2025-26" and float(row[5].replace(",", "")) == pytest.approx(8000, rel=3e-3) and row[6] == "2 periods; 59 of 365 days"
        page.area.set(RU.ALL)
        page._other_area()
        assert page.weight.get() == ""                                              # each area has its own
        # the same period again: only after asking, and not when the answer is no
        first = ss.register()["lines"][0]["id"]
        compare("jan", "feb", "31-01-2026", "28-02-2026")
        said["yes"] = False
        page.add()
        assert "already has 31-01-2026 to 28-02-2026" in asked[-1] and first in [q["id"] for q in ss.register()["lines"]]
        said["yes"] = True
        page.add()
        assert first not in [q["id"] for q in ss.register()["lines"]] and len(ss.register()["lines"]) == 3
        # left out: only with a reason; the direct comparison then takes its place
        feb = next(q["id"] for q in ss.register()["lines"] if q["later"]["date"] == "28-02-2026")
        page.table.selection_set(feb)
        page.toggle()
        assert all(q["use"] for q in ss.register()["lines"])
        said["why"] = "wrong date typed"
        page.toggle()
        why = G.counted(ss.register()["lines"])
        assert why[feb] == "wrong date typed" and sum(not v for v in why.values()) == 1 and "wrong date typed" in page.notes.cget("text")
        page.table.selection_set(feb)
        page.toggle()
        assert sum(not v for v in G.counted(ss.register()["lines"]).values()) == 2
        page.make_report()
        _pump(app)
        page.save_csv()
        folder = proj.parent / "reports"
        assert next(folder.glob("quantity_register_*.pdf")).read_bytes()[:5] == b"%PDF-"
        assert "PERIOD,Final pit" in next(folder.glob("quantity_register_*.csv")).read_text(encoding="utf-8-sig")
        assert "register-replace" in repr(ss.project.history())
        # another project of the same site takes the lines in; this one is only read
        lines = ss.register()["lines"]
        img2 = tmp_path / "q2.tif"
        img2.write_bytes(img.read_bytes())
        shell.open_survey_image(str(img2), project_path=str(tmp_path / "q2" / "q2.mpsurvey"))
        shell.show("survey_register")
        assert "The register is empty" in page.head.cget("text") and not page.table.get_children()
        before = proj.read_bytes()
        monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(proj))
        page.take_in()
        assert len(shell.survey.register()["lines"]) == 3 and proj.read_bytes() == before and "3 lines taken in from q" in app.status.get()
        page.take_in()
        assert "Nothing new" in app.status.get() and not warned
        state = shell.survey.register()
        state["lines"][0]["whole"]["dug_m3"] += 100                                 # other figures for the same period: this project's own are kept, and it is said
        shell.survey.save_register(state, "test", {})
        page.take_in()
        assert "Those of this project were kept" in warned[-1] and shell.survey.register()["lines"] == state["lines"]
        page.table.selection_set(feb)
        said["yes"] = False
        page.remove()
        assert len(shell.survey.register()["lines"]) == 3
        said["yes"] = True
        page.remove()
        assert len(shell.survey.register()["lines"]) == 2 and "Remove 31-01-2026 to 28-02-2026" in asked[-1]
        shell.open_survey_image(str(img), project_path=str(proj))                   # the first project again: as it was left
        shell.show("survey_register")
        assert shell.survey.register()["lines"] == lines and len(page.table.get_children()) == 3 and shell.survey.register()["weights"] == {"area:final pit": 2.5}
        page.take_in()
        assert "This is the project that is open" in shell.boxes["error"][-1][1]
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)


def test_weighbridge_check_in_the_app(shell, tmp_path, monkeypatch):
    """The books typed for two months beside a register of made-up surveys: what is not stated is asked for, the plan's values are only offered, figures are
    kept month by month, a blank takes one away, areas that overlap are named, and the books go with the register into another project."""
    from tkinter import filedialog
    import survey.books_ui as BU
    from survey import books as B
    from survey import register as G
    from test_survey_books import month
    monkeypatch.setattr(BU, "open_path", lambda *a: None)
    app = shell.app
    img = SS.geotiff(tmp_path / "b.tif", width=2400, height=2400, striped=False, overviews=[2, 4, 8])       # 120 × 120 m
    _show(app)
    try:
        proj = tmp_path / "bk" / "b.mpsurvey"
        shell.open_survey_image(str(img), project_path=str(proj))
        ss = shell.survey
        rect = lambda a, b, c, d: [[p / 0.05, q / 0.05] for p, q in ((a, b), (c, b), (c, d), (a, d))]
        uid = {}
        for name, shape in (("Pit", rect(10, 10, 60, 60)), ("Dump", rect(65, 10, 100, 60)), ("Stock", rect(10, 70, 60, 100))):
            uid[name] = ss.project.add_feature("polygon", shape, name=name, category="other")
            ss.project.set_status(uid[name], "accepted")
        shell.show("survey_books")
        page = shell.pages["survey_books"]
        assert shell.primary_btn.cget("text") == "Go to the quantity register" and "register is empty" in page.head.cget("text") and page.mark() == ""
        page.apply()
        assert "keep the comparison in step 10 first" in shell.boxes["error"][-1][1]
        lines = []
        for q in (month("31-03-2026", "30-04-2026", 10000, 2600, 500), month("30-04-2026", "31-05-2026", 8000, 1300, -200), month("31-05-2026", "12-06-2026", 100)):
            lines = G.put_in(lines, q)
        ss.save_register({"lines": lines, "weights": {}}, "test", {})
        # the values of a year-wise plan are offered, not taken
        plan = dict(pit=uid["Pit"], dump=uid["Dump"], design=dict(density=2.5, swell=1.3), stale=True, years=[], when="2026-01-01 10:00:00")
        monkeypatch.setattr(ss, "yearplan", lambda: plan)
        shell.show("survey_books")
        assert (page.vars["pit"].get(), page.vars["density"].get(), page.vars["dump"].get(), page.vars["swell"].get()) == ("Pit", "2.5", "Dump", "1.3")
        assert "plan of step 7" in page.offer.cget("text") and ss.books()["set"] == {} and shell.primary_btn.cget("text") == "Use these values"
        shell._primary()
        assert "production or despatches" in shell.boxes["error"][-1][1] and ss.books()["set"] == {}
        page.vars["basis"].set(B.WHAT[B.DESPATCHES])
        page.vars["waste"].set(B.WASTE[B.DUMP])
        page.apply()
        assert "say that there is none" in shell.boxes["error"][-1][1]
        page.vars["stock"].set("Stock")
        page.vars["stock_density"].set("1.6")
        page.vars["limit"].set("5")
        assert page.apply() and ss.books()["set"]["stock"] == "area:stock" and page.offer.cget("text") == ""
        assert "no tonnes typed for April 2026" in page.head.cget("text") and "30-04" not in page.head.cget("text")
        # the months are typed one after the other
        assert list(page.months.get_children()) == ["2026-04", "2026-05", "2026-06"]
        page.months.selection_remove(*page.months.selection())
        page.set_month()
        assert "Choose a month" in shell.boxes["error"][-1][1]
        page.months.selection_set("2026-04")
        page._chosen_month()
        page.t.set("19,200")
        page.set_month()
        assert page.months.selection() == ("2026-05",) and page.t.get() == "" and ss.books()["months"] == {"2026-04": {"t": 19200.0, "waste_m3": None}}
        page.t.set("-5")
        page.set_month()
        assert "0 or more" in shell.boxes["error"][-1][1] and "2026-05" not in ss.books()["months"]
        due = (8000 - 1300 / 1.3) * 2.5 + 200 * 1.6
        page.t.set("14000")
        page.set_month()
        cells = [page.table.item(i, "values") for i in page.table.get_children()]
        assert [c[0] for c in cells] == ["April 2026", "May 2026", "Together"] and cells[0][7] == "0" and cells[1][4] == f"{due:,.0f}" and cells[1][8].endswith("MORE than the limit")
        assert "MORE than the 5 %" in page.head.cget("text") and shell._survey_marks()["survey_books"] == "⚠" and "31-05-2026 to 12-06-2026 is not compared" in page.notes.cget("text")
        page.vars["limit"].set("12")
        page.apply()
        assert shell._survey_marks()["survey_books"] == "✓" and "within the 12 %" in page.head.cget("text")
        ss.project.edit(uid["Stock"], coords=rect(10, 40, 60, 100))
        ss.project.set_status(uid["Stock"], "accepted")
        ss.changed("features")
        assert "Pit and Stock lie partly on one another" in page.notes.cget("text")
        page.make_report()
        _pump(app)
        page.save_csv()
        folder = proj.parent / "reports"
        assert next(folder.glob("survey_and_books_*.pdf")).read_bytes()[:5] == b"%PDF-" and "SPAN,May 2026" in next(folder.glob("survey_and_books_*.csv")).read_text(encoding="utf-8-sig")
        # typed waste; a blank takes the figure away
        page.vars["waste"].set(B.WASTE[B.TYPED])
        page.apply()
        assert "no waste typed for April 2026" in page.head.cget("text")
        page.vars["waste"].set(B.WASTE[B.DUMP])
        page.apply()
        kept = ss.books()
        page.months.selection_set("2026-05")
        page._chosen_month()
        assert page.t.get() == "14000"
        page.t.set("")
        page.set_month()
        assert list(ss.books()["months"]) == ["2026-04"] and "no tonnes typed for May 2026" in page.notes.cget("text")
        ss.save_books(kept, "test", {})
        # another project of the site: the register and the books come together, and what is typed there stays
        img2 = tmp_path / "b2.tif"
        img2.write_bytes(img.read_bytes())
        shell.open_survey_image(str(img2), project_path=str(tmp_path / "b2" / "b2.mpsurvey"))
        shell.show("survey_books")
        assert not page.months.get_children() and page.vars["limit"].get() == "" and page.t.get() == ""
        two = shell.survey
        two.save_books({"set": {}, "months": {"2026-04": {"t": 1.0, "waste_m3": None}}}, "test", {})
        monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(proj))
        shell.show("survey_register")
        shell.pages["survey_register"].take_in()
        assert "The books of 1 month came with them" in app.status.get() and two.books()["months"]["2026-04"]["t"] == 1.0 and two.books()["months"]["2026-05"]["t"] == 14000.0
        assert two.books()["set"] == kept["set"]
        shell.open_survey_image(str(img), project_path=str(proj))                   # the first project again: as it was left
        shell.show("survey_books")
        assert ss.books() == kept and page.vars["limit"].get() == "12" and page.vars["stock"].get() == "Stock" and page.vars["basis"].get() == B.WHAT[B.DESPATCHES]
    finally:
        app.withdraw()
        app.attributes("-alpha", 1.0)
