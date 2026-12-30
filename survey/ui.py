"""The drone-survey pages of the guided shell: Survey image → Map & review → Survey export.

Only the Tk thread touches widgets. Tiles are read by the session's TileWorker on its own thread; MapView polls its
result queue and ignores results whose session id is not the current one (a newly opened image never shows tiles of
the previous one). Long work (building display overviews, exporting) runs through App._run, with the shared Cancel.
"""
from __future__ import annotations

import json
import math
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from guided_ui import Collapsible, Page, _fields, open_path
from survey import available

TOOLS = (("pan", "Pan"), ("point", "Point"), ("line", "Line"), ("polygon", "Polygon"), ("assist", "Assist"),
         ("measure", "Measure"), ("gcp", "Control pt"))
MEASURE_COLOUR = "#ff3d00"
GCP_COLOUR = "#6a1b9a"
GE_DETAILS = ("overview (16 Mpx)", "standard (64 Mpx)", "high (256 Mpx)", "full resolution")
PROPOSAL_COLOUR = "#1565c0"
COMPARE_COLOUR = "#00b8d4"          # an outline Assist made in a scorecard run (cyan, dotted)
EDIT_COLOUR = "#7b1fa2"
COLOURS = {"draft": "#f28c28", "accepted": "#1f9d55", "rejected": "#8a8a8a"}


def _len_text(m):
    return f"{m:,.2f} m" if m < 1000 else f"{m / 1000:,.3f} km"


def _scroll_body(page):
    """A vertically scrolling body filling `page` (scrollbar and mouse wheel). Returns the frame to pack into."""
    holder = ttk.Frame(page)
    holder.pack(fill="both", expand=True)
    canvas = tk.Canvas(holder, highlightthickness=0, bg="#ffffff")
    ys = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=ys.set)
    ys.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    body = ttk.Frame(canvas)
    win = canvas.create_window((0, 0), window=body, anchor="nw")
    body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))

    def wheel(e):
        if canvas.yview() != (0.0, 1.0):
            canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
    holder.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", wheel))
    holder.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))
    page._scroll_canvas = canvas
    return body


class SheetFields(ttk.Frame):
    """The names and dates printed on every drawing sheet. One set per project, shown on more than one page: what is typed is saved a
    moment later, and load() (from a page's refresh) brings in what was typed elsewhere."""
    FIELDS = (("mine", "Name of mine"), ("holder", "Lease holder"), ("purpose", "Purpose"), ("survey_date", "Date of survey"))

    def __init__(self, master, ss):
        super().__init__(master)
        self.ss, self.vars, self._path, self._seen, self._later = ss, {}, None, None, None
        for i, (key, t) in enumerate(self.FIELDS):
            self.vars[key] = tk.StringVar()
            ttk.Label(self, text=t).grid(row=i // 2, column=2 * (i % 2), sticky="w", padx=(0, 4), pady=2)
            e = ttk.Entry(self, textvariable=self.vars[key], width=34)
            e.grid(row=i // 2, column=2 * (i % 2) + 1, padx=(0, 14))
            e.bind("<KeyRelease>", self._typed)
            e.bind("<FocusOut>", lambda _e: self.save())
        self.bind("<Destroy>", lambda _e: self._cancel())

    def _cancel(self):
        if self._later:
            self.after_cancel(self._later)
            self._later = None

    def _typed(self, _e=None):
        self._cancel()
        self._later = self.after(400, self.save)

    def values(self):
        return {k: v.get().strip() for k, v in self.vars.items()}

    def save(self):
        """Save and return the values; nothing is saved into a project the fields were not loaded from."""
        self._cancel()
        now = self.values()
        if self.ss.active and self.ss.project.path == self._path and now != self._seen:
            self.ss.save_sheet(**now)
            self._seen = now
        return now

    def load(self):
        path = self.ss.project.path if self.ss.active else None
        stored = {k: v for k, v in self.ss.sheet().items() if k in self.vars} if path else {k: "" for k in self.vars}
        if path != self._path or stored != self._seen:
            self._cancel()
            self._path, self._seen = path, stored
            for k, v in self.vars.items():
                v.set(stored[k])

    @classmethod
    def missing(cls, sheet):
        """A line naming what a sheet printed as NOT STATED ('' when all is there)."""
        gone = [t.lower() for k, t in cls.FIELDS if not (sheet.get(k) or "").strip()]
        return f"Printed as NOT STATED: {', '.join(gone)}." if gone else ""


def P_needs(info):
    from survey import pyramid
    return pyramid.needs_overviews(info)


def _size(n):
    return f"{n / 2 ** 30:.2f} GB" if n >= 2 ** 30 else f"{n / 2 ** 20:.1f} MB" if n >= 2 ** 20 else f"{n / 1024:.0f} KB"


def survey_context(ss):
    """Two context lines for the survey steps."""
    if not ss.active:
        return "No survey image chosen", "Drone survey workflow (M1): view, digitise and review; export accepted features."
    info, proj = ss.info, ss.project
    c = proj.counts()
    pos = ss.positioning
    g = ss.georef()
    first = (f"Survey image: {info.name}  ·  Project: {proj.path.name}  ·  Features: {c['accepted']} accepted, "
             f"{c['draft']} draft, {c['rejected']} rejected")
    state = ss.source_state
    if state[0] != "ok":
        first += f"  ·  ⚠ {state[1][:120]}"
    second = (f"Positioning: {pos.origin} — {g.crs_label}" if g else "Positioning: NONE — image space; geographic export "
              "and metric measurements unavailable")
    return first, second


# ---------------------------------------------------------------------------------------------- the map view
class MapView(tk.Canvas):
    """Tiled pan/zoom view of the session's image with the feature overlay and the drawing tools."""

    POLL_MS = 30

    def __init__(self, master, page):
        super().__init__(master, bg="#dce2e5", highlightthickness=0, cursor="fleur", takefocus=1)
        self.page = page
        self.ss = None
        self.z, self.ox, self.oy = 0, 0.0, 0.0
        self.q, self.tw = 0, 256                # zoom in quarter steps (4 per doubling) and tile size on screen
        self.items = {}                     # (z, tx, ty) -> (canvas item, PhotoImage)
        self.wanted = set()
        self.session_id = None
        self.tool = "pan"
        self.draft = []
        self.features = []
        self.selected = None
        self._drag = None
        self._pending = False
        self.last_status = ""
        self.tile_errors = {}
        self.needs_overviews = False
        self._fit_pending = False
        self.proposal = None
        self.compare = None
        self.gcps = []
        self.overlays = []                      # shown overlay layers, placed in image pixels (survey.overlay)
        self.show_overlays = True
        self._ov_index = None
        self._ov_simpl = {}
        self._ov_job = None
        self.overlay_note = ""
        self.measure_pts = []                   # the Measure tool's points (image pixels); never saved
        self.measure_done = False
        self.bind("<Configure>", lambda e: self._configured())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion_drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._double)
        self.bind("<ButtonPress-3>", lambda e: self._start_pan(e))
        self.bind("<B3-Motion>", self._motion_drag)
        self.bind("<ButtonPress-2>", lambda e: self._start_pan(e))
        self.bind("<B2-Motion>", self._motion_drag)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", lambda e: self.zoom_q(e.x, e.y, +1))
        self.bind("<Button-5>", lambda e: self.zoom_q(e.x, e.y, -1))
        self.bind("<Motion>", self._hover)
        self.bind("<Escape>", lambda e: self.page.cancel_edit() if self.editing else self.cancel_draft())
        self.bind("<BackSpace>", lambda e: self.delete_vertex() if self.editing else self.undo_vertex())
        self.bind("<Delete>", lambda e: self.delete_vertex() if self.editing else None)
        self.bind("<Return>", lambda e: self.page.save_edit() if self.editing else self.finish())
        self.edit = None
        self.bind("<KeyPress-plus>", lambda e: self.zoom_q(self.winfo_width() / 2, self.winfo_height() / 2, +1))
        self.bind("<KeyPress-minus>", lambda e: self.zoom_q(self.winfo_width() / 2, self.winfo_height() / 2, -1))
        self.after(self.POLL_MS, self._poll)

    # ------------------------------------------------------------------ source
    def attach(self, ss):
        """Show the session's current image (or nothing). Clears tiles of any previous image."""
        self.ss = ss
        self.clear_tiles()
        self.draft = []
        self.selected = None
        self.proposal = None                     # never show another image's proposal
        self.compare = None
        self.gcps = []                          # another image: no marks or overlays of the previous one …
        self.overlays = []
        self._ov_index = None
        self._ov_simpl = {}
        self.edit = None
        worker = ss.worker if ss else None
        self.session_id = worker.session_id if worker else None
        if ss and ss.info and worker:
            self._fit_pending = True             # fit once the canvas has its real size (not 1 × 1 before mapping)
            self._configured()
        else:
            self._fit_pending = False
            self.redraw_overlay()

    def _configured(self):
        if self._fit_pending and self.winfo_width() > 50 and self.winfo_height() > 50:
            self._fit_pending = False
            self.fit()
        else:
            self.request()

    def clear_tiles(self):
        for item, _ph in self.items.values():
            self.delete(item)
        self.items.clear()
        self.wanted = set()
        self.tile_errors = {}

    @property
    def scale(self):
        """Screen pixels per source pixel: tiles of zoom level z (2^z) drawn at tw instead of 256 screen pixels. tw is a
        whole number, so tiles meet without seams and clicks map exactly to this scale."""
        return self.tw * 2.0 ** self.z / 256.0

    def _set_q(self, q):
        """Zoom in quarter steps: level z = q // 4 (tiles read there), drawn 2^((q mod 4) / 4) times larger. Returns
        True when the zoom changed."""
        from survey.tiles import MAX_ZOOM, min_zoom
        info = self.ss.info
        q = max(4 * (min_zoom(info.width, info.height) - 1), min(4 * MAX_ZOOM, int(q)))
        z = q // 4
        tw = int(round(256 * 2.0 ** ((q - 4 * z) / 4.0)))
        changed = (q, z, tw) != (self.q, self.z, self.tw)
        self.q, self.z, self.tw = q, z, tw
        return changed

    def view_size(self):
        return max(1, self.winfo_width()), max(1, self.winfo_height())

    def screen_to_px(self, sx, sy):
        return self.ox + sx / self.scale, self.oy + sy / self.scale

    def px_to_screen(self, x, y):
        return (x - self.ox) * self.scale, (y - self.oy) * self.scale

    # ------------------------------------------------------------------ navigation
    def fit(self):
        """The whole image; without display overviews, the coarsest zoom that can be shown without them (the
        banner says how to see the rest)."""
        from survey.tiles import fit_zoom, plan_for
        if not (self.ss and self.ss.info):
            return
        from survey.tiles import MAX_ZOOM
        info = self.ss.info
        w, h = self.view_size()
        q = 4 * fit_zoom(info.width, info.height, w, h)
        while q < 4 * MAX_ZOOM:                     # the largest quarter step that still shows the whole image
            k = 2.0 ** ((q + 1) / 4.0)
            if info.width * k > w or info.height * k > h:
                break
            q += 1
        while q < 0 and plan_for(info, self.ss.pyramid, q // 4)[0] == "needs-overviews":
            q = (q // 4 + 1) * 4
        self.set_q_view(q, info.width / 2, info.height / 2)

    def one_to_one(self):
        w, h = self.view_size()
        cx, cy = self.screen_to_px(w / 2, h / 2)
        self.set_view(0, cx, cy)

    def set_view(self, z, cx, cy):
        """Whole zoom level z (2^z screen px per source px) centred on source pixel (cx, cy)."""
        self.set_q_view(4 * int(z), cx, cy)

    def set_q_view(self, q, cx, cy):
        """Zoom q (quarter steps) centred on source pixel (cx, cy)."""
        if not (self.ss and self.ss.info):
            return
        w, h = self.view_size()
        if self._set_q(q):
            self.clear_tiles()
        self.ox, self.oy = cx - w / 2 / self.scale, cy - h / 2 / self.scale
        self.request()

    def zoom_at(self, sx, sy, dz):
        """dz whole doublings about screen point (sx, sy)."""
        self.zoom_q(sx, sy, 4 * dz)

    def zoom_q(self, sx, sy, dq):
        """dq quarter steps (×1.19 each) about screen point (sx, sy); the point under the pointer stays put. Zooming
        within one level reuses its tiles (only drawn larger or smaller)."""
        if not (self.ss and self.ss.info):
            return
        x, y = self.screen_to_px(sx, sy)
        if not self._set_q(self.q + dq):
            return
        self.clear_tiles()
        self.ox, self.oy = x - sx / self.scale, y - sy / self.scale
        self.request()

    def pan_by(self, dx, dy):
        self.ox -= dx / self.scale
        self.oy -= dy / self.scale
        self.move("tile", dx, dy)
        self.move("feat", dx, dy)
        self.move("draft", dx, dy)
        self.move("proposal", dx, dy)
        self.move("compare", dx, dy)
        self.move("gcp", dx, dy)
        self.move("overlay", dx, dy)
        self.move("measure", dx, dy)
        self.move("edit", dx, dy)
        self.move("assistbox", dx, dy)
        self.request(overlay=False)

    def _wheel(self, e):
        self.zoom_q(e.x, e.y, +1 if e.delta > 0 else -1)

    # ------------------------------------------------------------------ tiles
    def request(self, overlay=True):
        """Place the tiles the view needs, ask the worker for missing ones, and redraw the overlay."""
        from survey.tiles import plan_for, span, visible_tiles
        ss = self.ss
        if overlay:
            self.redraw_overlay()
        elif self.overlays:                           # a pan: redraw the overlay layers for the new view, once settled
            if self._ov_job is not None:
                self.after_cancel(self._ov_job)
            self._ov_job = self.after(150, self._redraw_overlay_layers)
        if not (ss and ss.info and ss.worker):
            return
        w, h = self.view_size()
        info = ss.info
        k = 256.0 / self.tw                         # the view in level-z screen units (tiles are drawn tw wide)
        keys = [(self.z,) + t for t in visible_tiles(self.z, self.ox, self.oy, w * k, h * k, info.width, info.height,
                                                      margin=1)]
        self.wanted = set(keys)
        for k in [k for k in self.items if k not in self.wanted]:
            self.delete(self.items.pop(k)[0])
        s = span(self.z)
        for k, (item, _ph) in self.items.items():
            self.coords(item, (k[1] * s - self.ox) * self.scale, (k[2] * s - self.oy) * self.scale)
        self.needs_overviews = plan_for(ss.read_info, ss.pyramid, self.z)[0] == "needs-overviews"
        missing = [k for k in keys if k not in self.items]
        if missing:
            ss.worker.want(missing)
        self.page.view_changed()

    def _poll(self):
        try:
            ss = self.ss
            worker = ss.worker if ss else None
            if worker is not None:
                from survey.tiles import span
                n = 0
                while n < 64:
                    try:
                        sid, res = worker.results.get_nowait()
                    except Exception:
                        break
                    n += 1
                    if sid != self.session_id or res.key not in self.wanted or res.rgb is None:
                        if res.status == "error" and res.key == ("worker",):
                            self.page.set_status(f"⚠ The image cannot be read: {res.message}")
                        continue
                    if res.status in ("error", "partial"):
                        self.tile_errors[res.key] = res.message
                        self.page.set_status("⚠ " + res.message)
                    old = self.items.pop(res.key, None)
                    if old:
                        self.delete(old[0])
                    ph = _photo(self, res.rgb, self.tw, nearest=res.key[0] >= 0)
                    s = span(res.key[0])
                    item = self.create_image((res.key[1] * s - self.ox) * self.scale, (res.key[2] * s - self.oy) * self.scale,
                                             image=ph, anchor="nw", tags=("tile",))
                    self.tag_lower(item)
                    self.items[res.key] = (item, ph)
        finally:
            try:
                self.after(self.POLL_MS, self._poll)
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ overlay
    def set_features(self, features, selected=None):
        self.features = features
        self.selected = selected
        self.redraw_overlay()

    def redraw_overlay(self):
        self.delete("feat")
        self.delete("draft")
        self.delete("proposal")
        self.delete("compare")
        self.delete("gcp")
        self.delete("measure")
        self.delete("overlay")
        self._draw_overlays()
        for f in self.features:
            if self.editing and f.uid == self.edit["uid"]:
                continue                         # shown by the edit overlay instead
            self._draw_feature(f)
        self._draw_proposal()
        self._draw_compare()
        self._draw_gcps()
        self._draw_measure()
        self._draw_draft()
        self._draw_edit()

    def set_proposal(self, proposal):
        self.proposal = proposal
        self.delete("proposal")
        self._draw_proposal()

    # ------------------------------------------------------------------ overlay layers
    MAX_OVERLAY_ITEMS = 6000
    MAX_OVERLAY_LABELS = 150

    def set_overlays(self, layers):
        """Show overlay layers: [{'id', 'name', 'colour', 'items': [(kind, coords, holes, name, index)]}] in image
        pixels. Drawn under the features: only what is in view, simplified to the zoom (0.7 screen px)."""
        self.overlays = layers or []
        self._ov_index = None
        self._ov_simpl = {}
        self._redraw_overlay_layers()

    def _redraw_overlay_layers(self):
        self._ov_job = None
        self.delete("overlay")
        self._draw_overlays()
        self.tag_lower("overlay")
        self.tag_lower("tile")

    def _ov_build(self):
        from shapely import STRtree
        from survey.overlay import _geom
        idx = []
        for L in self.overlays:
            geoms, meta = [], []
            for kind, c, h, name, _i in L["items"]:
                g = _geom(kind, c, h)
                if g is not None and not g.is_empty:
                    geoms.append(g)
                    meta.append((kind, name))
            idx.append((L, STRtree(geoms) if geoms else None, geoms, meta))
        self._ov_index = idx

    def _draw_overlays(self):
        self.overlay_note = ""
        if not (self.overlays and self.show_overlays):
            return
        import numpy as np
        from shapely.geometry import box
        if self._ov_index is None:
            self._ov_build()
        w, h = self.view_size()
        x0, y0 = self.screen_to_px(0, 0)
        x1, y1 = self.screen_to_px(w, h)
        view = box(x0, y0, x1, y1)
        sc, ox, oy = self.scale, self.ox, self.oy
        tol = 0.7 / sc
        if len(self._ov_simpl) > 60000:
            self._ov_simpl.clear()
        drawn = labels = skipped = 0

        def line(coords, col, width=2, closed=False):
            a = np.asarray(coords, float)
            if closed:
                a = np.vstack([a, a[:1]])
            if len(a) < 2:
                return
            pts = np.column_stack([(a[:, 0] - ox) * sc, (a[:, 1] - oy) * sc]).ravel().tolist()
            self.create_line(*pts, fill=col, width=width, tags=("overlay",))
        for L, tree, geoms, meta in self._ov_index:
            if tree is None:
                continue
            col = L["colour"]
            for k in tree.query(view):
                if drawn >= self.MAX_OVERLAY_ITEMS:
                    skipped += 1
                    continue
                kind, name = meta[k]
                g = geoms[k]
                bx0, by0, bx1, by1 = g.bounds
                if kind != "point" and max(bx1 - bx0, by1 - by0) * sc < 1.0:
                    continue                                    # smaller than a screen pixel at this zoom
                key = (L["id"], int(k), self.q)
                sg = self._ov_simpl.get(key)
                if sg is None:
                    sg = g if kind == "point" else g.simplify(tol, preserve_topology=kind == "polygon")
                    self._ov_simpl[key] = sg
                drawn += 1
                if kind == "point":
                    sx, sy = (g.x - ox) * sc, (g.y - oy) * sc
                    self.create_rectangle(sx - 4, sy - 4, sx + 4, sy + 4, outline=col, width=2, tags=("overlay",))
                elif kind == "line":
                    for part in getattr(sg, "geoms", [sg]):
                        line(part.coords, col, 1 if L.get("thin") and not name else 2)      # index contours stand out
                else:
                    for part in getattr(sg, "geoms", [sg]):
                        if part.geom_type != "Polygon" or part.is_empty:
                            continue
                        line(part.exterior.coords, col, 2, closed=False)
                        for r in part.interiors:
                            line(r.coords, col, 1, closed=False)
                if name and labels < self.MAX_OVERLAY_LABELS and (kind == "point" or max(bx1 - bx0, by1 - by0) * sc > 60):
                    at = g if kind == "point" else g.representative_point() if kind == "polygon" else g.interpolate(0.5, normalized=True)
                    if view.contains(at):
                        self.create_text((at.x - ox) * sc + 6, (at.y - oy) * sc - 6, text=name[:40], anchor="sw",
                                         fill=col, font=("Segoe UI", 8), tags=("overlay",))
                        labels += 1
        if skipped:
            self.overlay_note = (f"Overlay: {drawn:,} shapes drawn here, {skipped:,} more not drawn at this zoom "
                                 "(zoom in to see them all).")

    def set_gcps(self, marks):
        """Control-point marks: [{'x', 'y', 'label', 'enabled', 'to': (x, y) or None, 'bad': bool}]; 'to' is where the
        fit puts the stated coordinates (the residual, drawn to scale). Shown while the Control point tool is on."""
        self.gcps = marks or []
        self.delete("gcp")
        self._draw_gcps()

    def _draw_gcps(self):
        if self.tool != "gcp":
            return
        for m in self.gcps:
            sx, sy = self.px_to_screen(m["x"], m["y"])
            col = "#c62828" if m.get("bad") else GCP_COLOUR if m.get("enabled", True) else "#8a8a8a"
            if m.get("to"):
                tx, ty = self.px_to_screen(*m["to"])
                self.create_line(sx, sy, tx, ty, fill=col, width=2, arrow="last", tags=("gcp",))
            self.create_line(sx - 9, sy, sx + 9, sy, fill=col, width=2, tags=("gcp",))
            self.create_line(sx, sy - 9, sx, sy + 9, fill=col, width=2, tags=("gcp",))
            self.create_oval(sx - 5, sy - 5, sx + 5, sy + 5, outline=col, width=2, tags=("gcp",))
            self.create_text(sx + 8, sy - 8, text=m.get("label") or "", anchor="sw", fill=col,
                             font=("Segoe UI", 9, "bold"), tags=("gcp",))

    def set_compare(self, compare):
        """Show (or clear, None) an outline Assist made in a scorecard run: {'uid', 'outer', 'holes', 'seed'}."""
        self.compare = compare
        self.delete("compare")
        self._draw_compare()

    def _draw_compare(self):
        cp = getattr(self, "compare", None)
        if not cp:
            return
        for ring in [cp["outer"]] + list(cp.get("holes") or []):
            pts = [v for x, y in ring for v in self.px_to_screen(x, y)]
            if len(pts) >= 6:
                self.create_polygon(*pts, outline=COMPARE_COLOUR, fill="", width=2, dash=(4, 3), tags=("compare",))
        if cp.get("seed"):
            sx, sy = self.px_to_screen(*cp["seed"])
            self.create_oval(sx - 6, sy - 6, sx + 6, sy + 6, fill=COMPARE_COLOUR, outline="white", width=2,
                             tags=("compare",))

    def _draw_proposal(self):
        pr = getattr(self, "proposal", None)
        if not pr:
            return
        for i, ring in enumerate([pr["outer"]] + list(pr["holes"])):
            pts = [v for x, y in ring for v in self.px_to_screen(x, y)]
            self.create_polygon(*pts, outline=PROPOSAL_COLOUR, fill="" if i else PROPOSAL_COLOUR,
                                stipple="" if i else "gray12", width=3 if i == 0 else 2, dash=(8, 4), tags=("proposal",))
        prompt = pr.get("prompt") or {}
        for (x, y), col, sym in ([(p, "#2e7d32", "+") for p in prompt.get("seeds", [])]
                                 + [(p, "#c62828", "x") for p in prompt.get("exclude", [])]):
            sx, sy = self.px_to_screen(x, y)
            self.create_oval(sx - 8, sy - 8, sx + 8, sy + 8, fill="white", outline=col, width=2, tags=("proposal", "seed"))
            if sym == "+":
                self.create_line(sx - 5, sy, sx + 5, sy, fill=col, width=3, tags=("proposal", "seed"))
                self.create_line(sx, sy - 5, sx, sy + 5, fill=col, width=3, tags=("proposal", "seed"))
            else:
                self.create_line(sx - 4, sy - 4, sx + 4, sy + 4, fill=col, width=3, tags=("proposal", "seed"))
                self.create_line(sx - 4, sy + 4, sx + 4, sy - 4, fill=col, width=3, tags=("proposal", "seed"))

    def _draw_feature(self, f, ghost=None):
        col = COLOURS[f.status]
        sel = f.uid == self.selected
        width = 4 if sel else 2
        tags = ("feat", f"uid:{f.uid}")
        pts = [self.px_to_screen(x, y) for x, y in f.coords]
        dash = (6, 3) if f.status != "accepted" else None
        if f.kind == "point":
            x, y = pts[0]
            r = 7 if sel else 5
            self.create_oval(x - r, y - r, x + r, y + r, outline="white", width=2, fill=col, tags=tags)
        elif f.kind == "line":
            self.create_line(*[v for p in pts for v in p], fill=col, width=width, dash=dash, tags=tags)
        else:
            self.create_polygon(*[v for p in pts for v in p], outline=col, fill=col, stipple="gray25", width=width,
                                dash=dash, tags=tags)
            for hole in f.holes:                     # holes: outlined (a canvas polygon cannot be cut)
                hp = [v for x, y in hole for v in self.px_to_screen(x, y)]
                self.create_polygon(*hp, outline=col, fill="", width=max(1, width - 1), dash=(3, 3), tags=tags)
        if sel:
            for x, y in pts:
                self.create_rectangle(x - 3, y - 3, x + 3, y + 3, outline="white", fill=col, tags=tags)

    def _draw_draft(self, pointer=None):
        self.delete("draft")
        if not self.draft:
            return
        pts = [self.px_to_screen(x, y) for x, y in self.draft]
        if pointer is not None:
            pts.append(pointer)
        if self.tool == "polygon" and len(pts) >= 3:
            self.create_polygon(*[v for p in pts for v in p], outline="#0a63c9", fill="", width=2, dash=(4, 2), tags=("draft",))
        elif len(pts) >= 2:
            self.create_line(*[v for p in pts for v in p], fill="#0a63c9", width=2, dash=(4, 2), tags=("draft",))
        for x, y in pts[:len(self.draft)]:
            self.create_rectangle(x - 3, y - 3, x + 3, y + 3, outline="#0a63c9", fill="white", tags=("draft",))

    # ------------------------------------------------------------------ mouse
    def _start_pan(self, e):
        self.focus_set()
        self._drag = (e.x, e.y, e.x, e.y)

    def _press(self, e):
        self.focus_set()
        self._drag = (e.x, e.y, e.x, e.y)
        if self.editing:
            ed = self.edit
            hit = self._edit_hit(e.x, e.y)
            ed["drag"] = None
            if hit and hit[0] == "v":                  # grab a vertex
                ed["sel"] = ed["drag"] = (hit[1], hit[2])
            elif hit and hit[0] == "m":                # grab a midpoint: a new vertex there
                r, i = hit[1], hit[2]
                ring = ed["rings"][r]
                a, b = ring[i], ring[(i + 1) % len(ring)]
                ring.insert(i + 1, [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0])
                ed["sel"] = ed["drag"] = (r, i + 1)
            self._draw_edit()
            self.page.edit_changed()

    def _motion_drag(self, e):
        if self._drag is None:
            return
        left_only = e.state & 0x0100 and not (e.state & 0x0400 or e.state & 0x0200)
        if self.editing and left_only and self.edit["drag"] is not None:
            r, i = self.edit["drag"]
            x, y = self.screen_to_px(e.x, e.y)
            info = self.ss.info
            self.edit["rings"][r][i] = [min(max(x, 0.0), float(info.width)), min(max(y, 0.0), float(info.height))]
            self._draw_edit()
            return
        if self.editing and left_only:                 # left drag on empty space pans while editing
            x0, y0, lx, ly = self._drag
            self.pan_by(e.x - lx, e.y - ly)
            self._drag = (x0, y0, e.x, e.y)
            return
        if self.tool == "assist" and left_only:        # left drag with Assist: the box to look in
            x0, y0, _lx, _ly = self._drag
            self.delete("assistbox")
            self.create_rectangle(x0, y0, e.x, e.y, outline=PROPOSAL_COLOUR, width=2, dash=(4, 3), tags=("assistbox",))
            return
        if self.tool != "pan" and left_only:
            return                                     # left drag while drawing: no pan
        x0, y0, lx, ly = self._drag
        self.pan_by(e.x - lx, e.y - ly)
        self._drag = (x0, y0, e.x, e.y)

    def _double(self, e):
        """Double-click finishes a line/polygon (or a measurement). Its second button release must not start a new
        drawing."""
        self._skip_release = True
        self.finish()

    def _release(self, e):
        if getattr(self, "_skip_release", False):
            self._skip_release = False
            self._drag = None
            return
        if self._drag is None:
            return
        x0, y0, _lx, _ly = self._drag
        self._drag = None
        if self.editing:
            was_drag = self.edit["drag"] is not None
            self.edit["drag"] = None
            if was_drag:
                self.page.edit_changed()
            elif abs(e.x - x0) > 3 or abs(e.y - y0) > 3:
                self.request()
            return
        if self.tool == "assist":
            self.delete("assistbox")
            if abs(e.x - x0) > 6 and abs(e.y - y0) > 6:
                a, b = self.screen_to_px(x0, y0)
                c, d = self.screen_to_px(e.x, e.y)
                self.page.assist((a, b, c, d), None)
            else:                                    # a click: new proposal, or include / exclude point
                x, y = self.screen_to_px(e.x, e.y)
                self.page.assist_click(x, y, e.state, half=max(48.0, 160.0 / self.scale))
            return
        if abs(e.x - x0) > 3 or abs(e.y - y0) > 3:
            self.request()
            return
        if self.tool == "gcp":
            self.page.gcp_click(*self.screen_to_px(e.x, e.y))
            return
        if self.tool == "measure":
            if self.measure_done:                    # a new measurement starts with the next click
                self.measure_pts, self.measure_done = [], False
            self.measure_pts.append(self.screen_to_px(e.x, e.y))
            self._draw_measure()
            self.page.measure_changed()
            return
        if self.tool == "pan":
            self._select_at(e.x, e.y)
        else:
            self.add_vertex(*self.screen_to_px(e.x, e.y))

    def _select_at(self, sx, sy):
        uid = None
        for item in reversed(self.find_overlapping(sx - 4, sy - 4, sx + 4, sy + 4)):
            for t in self.gettags(item):
                if t.startswith("uid:"):
                    uid = t[4:]
                    break
            if uid:
                break
        self.page.select(uid)

    def _hover(self, e):
        if self.ss and self.ss.info:
            x, y = self.screen_to_px(e.x, e.y)
            self.page.pointer(x, y)
            if self.draft and self.tool in ("line", "polygon"):
                self._draw_draft(pointer=(e.x, e.y))
            elif self.tool == "measure" and self.measure_pts and not self.measure_done:
                self._draw_measure(pointer=(e.x, e.y))
                self.page.measure_changed(pointer=(x, y))

    # ------------------------------------------------------------------ vertex editing
    @property
    def editing(self):
        return getattr(self, "edit", None) is not None

    def start_edit(self, feature):
        """Edit the geometry of `feature` on the map (nothing is saved until the page saves it)."""
        import copy
        self.cancel_draft()
        rings = [[list(map(float, p)) for p in feature.coords]] + [[list(map(float, p)) for p in r] for r in feature.holes]
        self.edit = {"uid": feature.uid, "kind": feature.kind, "rings": rings, "orig": copy.deepcopy(rings),
                     "sel": None, "drag": None}
        self.redraw_overlay()

    def stop_edit(self):
        self.edit = None
        self.delete("edit")
        self.redraw_overlay()

    def edit_dirty(self):
        return self.editing and self.edit["rings"] != self.edit["orig"]

    def _draw_edit(self):
        self.delete("edit")
        ed = getattr(self, "edit", None)
        if not ed:
            return
        for r, ring in enumerate(ed["rings"]):
            pts = [self.px_to_screen(x, y) for x, y in ring]
            flat = [v for p in pts for v in p]
            if ed["kind"] == "polygon" and len(pts) >= 3:
                self.create_polygon(*flat, outline=EDIT_COLOUR, fill="", width=2, dash=() if r == 0 else (4, 3),
                                    tags=("edit",))
            elif ed["kind"] == "line" and len(pts) >= 2:
                self.create_line(*flat, fill=EDIT_COLOUR, width=2, tags=("edit",))
            if ed["kind"] != "point":                  # small circles between vertices: drag one to add a vertex
                n = len(pts)
                for i in range(n if ed["kind"] == "polygon" else n - 1):
                    (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
                    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
                    self.create_oval(mx - 4, my - 4, mx + 4, my + 4, outline=EDIT_COLOUR, fill="white",
                                     tags=("edit", f"em:{r}:{i}"))
            for i, (x, y) in enumerate(pts):
                k = 6 if ed["sel"] == (r, i) else 5
                self.create_rectangle(x - k, y - k, x + k, y + k, outline="white",
                                      fill="#ffb300" if ed["sel"] == (r, i) else EDIT_COLOUR, tags=("edit", f"ev:{r}:{i}"))

    def _edit_hit(self, sx, sy):
        """('v', ring, index) for a vertex handle under the pointer, ('m', ring, index) for a midpoint, or None."""
        mid = None
        for item in reversed(self.find_overlapping(sx - 6, sy - 6, sx + 6, sy + 6)):
            for t in self.gettags(item):
                if t.startswith("ev:"):
                    return ("v",) + tuple(int(v) for v in t[3:].split(":"))
                if t.startswith("em:") and mid is None:
                    mid = ("m",) + tuple(int(v) for v in t[3:].split(":"))
        return mid

    def delete_vertex(self):
        """Remove the selected vertex; a hole that would keep fewer than three vertices is removed instead."""
        ed = self.edit
        if not ed or ed["sel"] is None:
            self.page.set_status("Select a vertex first (click its square).")
            return
        r, i = ed["sel"]
        ring = ed["rings"][r]
        need = {"point": 1, "line": 2, "polygon": 3}[ed["kind"]]
        if len(ring) <= need:
            if ed["kind"] == "polygon" and r > 0:
                del ed["rings"][r]
                self.page.set_status("The hole had three vertices: the hole was removed.")
            else:
                self.page.set_status(f"A {ed['kind']} needs at least {need} vertices; this one cannot be removed.")
                return
        else:
            del ring[i]
        ed["sel"] = None
        self._draw_edit()
        self.page.edit_changed()

    # ------------------------------------------------------------------ drawing
    def set_tool(self, tool):
        self.cancel_draft()
        self.measure_pts, self.measure_done = [], False
        self.tool = tool
        self.configure(cursor="fleur" if tool == "pan" else "tcross" if tool == "assist" else "crosshair")
        self.delete("gcp")
        self._draw_gcps()

    def add_vertex(self, x, y):
        info = self.ss.info if self.ss else None
        if info is None:
            return
        if not (0 <= x <= info.width and 0 <= y <= info.height):
            self.page.set_status("That point is outside the image.")
            return
        self.draft.append((x, y))
        if self.tool == "point":
            self.finish()
        else:
            self._draw_draft()
            need = 2 if self.tool == "line" else 3
            self.page.set_status(f"{self.tool.capitalize()}: {len(self.draft)} vertex(es). Double-click or Enter to finish "
                                 f"(at least {need}); Backspace removes the last; Esc cancels.")

    def undo_vertex(self):
        if self.tool == "measure" and self.measure_pts:
            self.measure_pts.pop()
            self.measure_done = False
            self._draw_measure()
            self.page.measure_changed()
            return
        if self.draft:
            self.draft.pop()
            self._draw_draft()

    def cancel_draft(self):
        self.draft = []
        self.delete("draft")
        if self.measure_pts:
            self.measure_pts, self.measure_done = [], False
            self._draw_measure()
            self.page.measure_changed()

    def _draw_measure(self, pointer=None):
        self.delete("measure")
        if self.tool != "measure" or not self.measure_pts:
            return
        pts = [self.px_to_screen(x, y) for x, y in self.measure_pts]
        if pointer is not None and not self.measure_done:
            pts.append(pointer)
        if len(pts) >= 3:
            self.create_polygon(*[v for p in pts for v in p], outline="", fill=MEASURE_COLOUR, stipple="gray12",
                                tags=("measure",))
        if len(pts) >= 2:
            self.create_line(*[v for p in pts for v in p], fill=MEASURE_COLOUR, width=2, dash=(6, 3), tags=("measure",))
        for x, y in pts[:len(self.measure_pts)]:
            self.create_oval(x - 4, y - 4, x + 4, y + 4, outline=MEASURE_COLOUR, fill="white", width=2, tags=("measure",))

    def finish(self):
        if self.tool == "measure":
            if self.measure_pts:
                self.measure_done = True
                self._draw_measure()
                self.page.measure_changed()
            return
        if not self.draft or self.tool == "pan":
            return
        pts, self.draft = list(self.draft), []
        self.delete("draft")
        self.page.add_feature(self.tool, pts)


def ask_control_point(parent, pixel, crs_text, initial=None):
    """Ask for a control point's label and coordinates in `crs_text` (a modal dialog). Returns {'label', 'X', 'Y'} or
    None. Longitude/latitude may be typed in decimal degrees or degrees-minutes-seconds."""
    from survey.gcp import parse_coordinate
    from survey.geo import parse_crs
    try:
        crs = parse_crs(crs_text)
    except Exception as exc:
        messagebox.showerror("Control point", str(exc), parent=parent)
        return None
    geog = crs.is_geographic
    labels = (("Longitude (east +)", "Latitude (north +)") if geog else ("Easting / X", "Northing / Y"))
    init = initial or {}
    top = tk.Toplevel(parent)
    top.title("Control point")
    top.transient(parent.winfo_toplevel())
    frm = ttk.Frame(top, padding=10)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=f"Image position: pixel {pixel[0]:.1f}, {pixel[1]:.1f}\nCoordinates in {crs.name}"
                        + (" — decimal degrees or 26°55'30.5\"N" if geog else ""), justify="left").grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
    v_label, v_x, v_y = (tk.StringVar(value=str(init.get(k, ""))) for k in ("label", "X", "Y"))
    for i, (t, v) in enumerate((("Name", v_label), (labels[0], v_x), (labels[1], v_y))):
        ttk.Label(frm, text=t).grid(row=i + 1, column=0, sticky="w", padx=(0, 6), pady=2)
        e = ttk.Entry(frm, textvariable=v, width=28)
        e.grid(row=i + 1, column=1, sticky="ew", pady=2)
        if i == 1:
            e.focus_set()
    out = {}

    def ok(_e=None):
        try:
            X = parse_coordinate(v_x.get(), geog, "x")
            Y = parse_coordinate(v_y.get(), geog, "y")
        except Exception as exc:
            messagebox.showerror("Control point", str(exc), parent=top)
            return
        out.update(label=v_label.get().strip(), X=X, Y=Y)
        top.destroy()
    bb = ttk.Frame(frm)
    bb.grid(row=4, column=0, columnspan=2, sticky="e", pady=(8, 0))
    ttk.Button(bb, text="OK", command=ok, style="Soft.TButton").pack(side="left", padx=4)
    ttk.Button(bb, text="Cancel", command=top.destroy).pack(side="left")
    top.bind("<Return>", ok)
    top.bind("<Escape>", lambda e: top.destroy())
    top.grab_set()
    top.wait_window()
    return out or None


def _photo(master, rgb, size=256, nearest=False):
    """A Tk image of a tile, drawn `size` screen pixels wide: native pixels stay crisp (nearest), reduced levels are
    smoothed (bilinear)."""
    from PIL import Image, ImageTk
    im = Image.fromarray(rgb, "RGB")
    if size != im.width:
        im = im.resize((size, size), Image.NEAREST if nearest else Image.BILINEAR)
    return ImageTk.PhotoImage(im, master=master)


# ---------------------------------------------------------------------------------------------- pages
class SurveyPage(Page):
    title = "Survey image"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        ttk.Label(self, wraplength=860, style="Muted.TLabel", text=(
            "Add a drone survey image (GeoTIFF orthomosaic, JPEG…). The image is only read; it is never changed or "
            "uploaded. Your review work is kept in a survey project file beside it (or where you choose). Nothing here "
            "calls an AI model.")).pack(anchor="w", pady=(2, 8))
        row = ttk.Frame(self)
        row.pack(fill="x")
        ttk.Button(row, text="Add survey image…", command=self.choose).pack(side="left")
        ttk.Button(row, text="Open survey project…", command=self.choose_project).pack(side="left", padx=6)
        self.relocate_btn = ttk.Button(row, text="Locate the image…", command=self.locate)
        self.state = ttk.Label(self, text="", wraplength=860)
        self.state.pack(anchor="w", pady=(8, 4))
        holder = ttk.Frame(self)
        holder.pack(fill="both", expand=True)
        canvas = tk.Canvas(holder, highlightthickness=0, bg="#ffffff")
        ys = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(canvas)
        win = canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        self.facts_frame = ttk.Frame(self.body)
        self.facts_frame.pack(fill="x")
        self.facts = {}
        self._shown = None
        # positioning
        self.pos_box = Collapsible(self.body, "Supply positioning (for an image without georeferencing)")
        self.pos_box.pack(fill="x", pady=(10, 0))
        b = self.pos_box.body
        ttk.Label(b, wraplength=760, style="Warn.TLabel", text=(
            "Positioning is never taken from another image or the previous drawing. Choose the world file made for THIS "
            "image and state its CRS. It is recorded as user-supplied and is not verified by the app.")).pack(anchor="w")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(4, 0))
        ttk.Label(r, text="CRS (e.g. EPSG:32643)").pack(side="left")
        self.crs = tk.StringVar()
        ttk.Entry(r, textvariable=self.crs, width=22).pack(side="left", padx=6)
        ttk.Button(r, text="World file + this CRS…", command=self.world_file).pack(side="left")
        self.crs_only = ttk.Button(r, text="Use the file's transform with this CRS", command=self.crs_for_transform)
        self.crs_only.pack(side="left", padx=6)
        self.accept_declared = ttk.Button(b, text="Use the georeferencing the file declares now",
                                          command=self.use_declared)
        # control points: click known places on the map, state their coordinates (in the CRS above), fit
        g = ttk.LabelFrame(b, text="Control points", padding=6)
        g.pack(fill="x", pady=(8, 0))
        self.gcp_frame = g
        ttk.Label(g, wraplength=760, style="Muted.TLabel", text=(
            "Click places whose coordinates you know (pillars, corners, survey marks) with the Control point tool on "
            "the map and type their coordinates in the CRS above (easting/northing, or EPSG:4326 longitude/latitude). "
            "Similarity (2+ points: scale, rotation, shift — right for an orthophoto) or affine (3+ points, also "
            "stretch and shear). Use several points spread over the image: the residuals and leave-one-out "
            "distances then show a wrong point. The result is user-supplied and not verified.")).pack(anchor="w")
        gr = ttk.Frame(g)
        gr.pack(anchor="w", pady=(4, 0))
        self.gcp_model = tk.StringVar(value="similarity")
        for v, t in (("similarity", "Similarity"), ("affine", "Affine")):
            ttk.Radiobutton(gr, text=t, value=v, variable=self.gcp_model, command=self.gcp_settings).pack(side="left")
        ttk.Button(gr, text="Pick points on the map", command=self.gcp_pick).pack(side="left", padx=(10, 4))
        self.gcp_file_btn = ttk.Button(gr, text="Load the file's control points", command=self.gcp_load_file)
        self.gcp_file_btn.pack(side="left", padx=4)
        cols = ("label", "pixel", "coords", "use", "res", "loo")
        self.gcp_tree = ttk.Treeview(g, columns=cols, show="headings", height=5, selectmode="browse")
        for c, t, w in zip(cols, ("Point", "Image pixel", "Stated coordinates", "Used", "Residual", "Leave-one-out"),
                           (80, 130, 220, 50, 90, 100)):
            self.gcp_tree.heading(c, text=t)
            self.gcp_tree.column(c, width=w, stretch=c == "coords")
        self.gcp_tree.pack(fill="x", pady=(4, 0))
        self.gcp_tree.bind("<Double-1>", lambda e: self.gcp_edit())
        gb = ttk.Frame(g)
        gb.pack(anchor="w", pady=(4, 0))
        for t, cmd in (("Edit…", self.gcp_edit), ("Use / don't use", self.gcp_toggle), ("Remove", self.gcp_remove)):
            ttk.Button(gb, text=t, command=cmd).pack(side="left", padx=(0, 4))
        self.gcp_fit_lbl = ttk.Label(g, wraplength=760, justify="left")
        self.gcp_fit_lbl.pack(anchor="w", pady=(4, 0))
        ga = ttk.Frame(g)
        ga.pack(anchor="w", pady=(4, 0))
        self.gcp_apply_btn = ttk.Button(ga, text="Apply as positioning", command=self.gcp_apply, style="Soft.TButton")
        self.gcp_apply_btn.pack(side="left")
        self.gcp_world_btn = ttk.Button(ga, text="Save world file…", command=self.gcp_world)
        self.gcp_world_btn.pack(side="left", padx=6)
        self._gcp_shown = None
        # overlay layers: existing KML/KMZ/DXF/GIS files drawn over the image; import as draft features on request
        self.ov_box = Collapsible(self.body, "Overlay layers (KML / KMZ / DXF / GeoPackage over the image)")
        self.ov_box.pack(fill="x", pady=(10, 0))
        o = self.ov_box.body
        ttk.Label(o, wraplength=760, style="Muted.TLabel", text=(
            "Draw an existing file over the image — a lease or pillar layout, the KMZ made from a CAD drawing, a "
            "surveyor's GeoPackage — to check the image's position and to trace against. The file is only read. KML/KMZ "
            "are longitude/latitude; a DXF uses the .prj beside it or the CRS stated under Supply positioning. A "
            "shifted overlay means the image's positioning, the file's coordinates or the stated CRS is wrong. Import "
            "adds the file's shapes that fall on the image as DRAFT features to review (clipped at the image edge).")
                  ).pack(anchor="w")
        orow = ttk.Frame(o)
        orow.pack(anchor="w", pady=(4, 0))
        ttk.Button(orow, text="Add file…", command=self.ov_add).pack(side="left")
        for t, cmd in (("Show / hide", self.ov_toggle), ("Remove", self.ov_remove), ("Zoom to", self.ov_zoom)):
            ttk.Button(orow, text=t, command=cmd).pack(side="left", padx=(6, 0))
        ocols = ("name", "fmt", "crs", "shapes", "on", "shown")
        self.ov_tree = ttk.Treeview(o, columns=ocols, show="headings", height=4, selectmode="browse")
        for c, t, w in zip(ocols, ("File", "Format", "CRS", "Shapes (points / lines / polygons)", "On the image",
                                   "Shown"), (220, 60, 150, 200, 170, 55)):
            self.ov_tree.heading(c, text=t)
            self.ov_tree.column(c, width=w, stretch=c == "name")
        self.ov_tree.pack(fill="x", pady=(4, 0))
        irow = ttk.Frame(o)
        irow.pack(anchor="w", pady=(4, 0))
        ttk.Label(irow, text="Category for imported shapes").pack(side="left")
        from survey.store import CATEGORIES
        self.ov_cat = tk.StringVar(value="(the file's own, if it has one)")
        ttk.Combobox(irow, textvariable=self.ov_cat, values=["(the file's own, if it has one)", *CATEGORIES],
                     width=30).pack(side="left", padx=6)
        ttk.Button(irow, text="Import as draft features…", command=self.ov_import).pack(side="left")
        self.ov_lbl = ttk.Label(o, wraplength=760, justify="left")
        self.ov_lbl.pack(anchor="w", pady=(4, 0))
        self._ov_shown = None
        # display overviews
        self.ovr = ttk.Label(self.body, text="", wraplength=840)
        self.ovr.pack(anchor="w", pady=(10, 0))
        # fast copy
        self.fast_lbl = ttk.Label(self.body, text="", wraplength=840)
        self.fast_lbl.pack(anchor="w", pady=(8, 0))
        fr = ttk.Frame(self.body)
        fr.pack(anchor="w", pady=(4, 0))
        self.fast_btn = ttk.Button(fr, text="Make fast copy (lossless)…", command=lambda: self.shell.make_fast_copy())
        self.fast_btn.pack(side="left")
        self.fast_use_btn = ttk.Button(fr, text="Use a fast copy made earlier…", command=self.use_existing_fast_copy)
        self.fast_use_btn.pack(side="left", padx=6)
        self.fast_stop_btn = ttk.Button(fr, text="Read from the original again", command=self.stop_fast_copy)
        self.fast_stop_btn.pack(side="left")
        self.adv = Collapsible(self.body, "Memory and display settings")
        self.adv.pack(fill="x", pady=(8, 0))
        a = self.adv.body
        self.gdal_mb, self.tile_mb = tk.StringVar(), tk.StringVar()
        for text, var in (("GDAL block cache (MB)", self.gdal_mb), ("Decoded tile cache (MB)", self.tile_mb)):
            rr = ttk.Frame(a)
            rr.pack(anchor="w", pady=1)
            ttk.Label(rr, text=text, width=26).pack(side="left")
            ttk.Entry(rr, textvariable=var, width=8).pack(side="left")
        ttk.Button(a, text="Apply settings", command=self.apply_settings).pack(anchor="w", pady=(4, 0))
        ttk.Label(a, wraplength=760, style="Muted.TLabel", text=(
            "A striped image decodes whole rows: the block cache should hold one band of rows of the widest image "
            "(the default is 6 % of this PC's memory, at most 1 GB). These are budgets, not a capacity guarantee.")
                  ).pack(anchor="w", pady=(4, 0))

    # actions
    def choose(self):
        if self.app.busy:
            return
        ok, why = available()
        if not ok:
            messagebox.showerror("Survey imagery", why, parent=self)
            return
        path = filedialog.askopenfilename(parent=self, title="Choose a drone survey image", filetypes=[
            ("Survey images", "*.tif *.tiff *.jpg *.jpeg *.png *.jp2 *.img *.vrt"), ("All files", "*.*")])
        if path:
            self.shell.open_survey_image(path)

    def choose_project(self):
        if self.app.busy:
            return
        path = filedialog.askopenfilename(parent=self, title="Open a survey project",
                                          filetypes=[("Survey project", "*.mpsurvey")])
        if path:
            self.shell.open_survey_project(path)

    def locate(self):
        path = filedialog.askopenfilename(parent=self, title="Locate the image of this project")
        if path:
            try:
                self.ss.relocate(path)
                self.shell.survey_opened()
            except Exception as exc:
                messagebox.showerror("Locate image", str(exc), parent=self)

    def world_file(self):
        if not self.ss.active:
            return
        path = filedialog.askopenfilename(parent=self, title="Choose the world file of this image",
                                          filetypes=[("World files", "*.jgw *.jpgw *.tfw *.tifw *.pgw *.wld"), ("All files", "*.*")])
        if not path:
            return
        try:
            pos = self.ss.supply_world_file(path, self.crs.get())
        except Exception as exc:
            messagebox.showerror("Positioning", str(exc), parent=self)
            return
        messagebox.showinfo("Positioning", f"Recorded: {pos.origin}.\nCheck the position on the map (for example "
                                           "against known features) before relying on it.", parent=self)
        self.shell.refresh()

    def crs_for_transform(self):
        try:
            self.ss.supply_crs(self.crs.get())
        except Exception as exc:
            messagebox.showerror("Positioning", str(exc), parent=self)
        self.shell.refresh()

    def use_declared(self):
        self.ss.use_declared_positioning()
        self.shell.refresh()

    # ------------------------------------------------------------------ control points
    def _gcp_save(self, pts):
        """Save the points with the CRS in the entry and the chosen model. Changing the CRS of existing points
        reinterprets all their coordinates: asked, never silent."""
        _old_pts, old_crs, _m = self.ss.gcp_state()
        new_crs = self.crs.get().strip()
        if pts and old_crs and new_crs != old_crs:
            if not messagebox.askyesno("Control points", (
                    f"The {len(pts)} control point(s) were entered in {old_crs}. Read ALL their coordinates as {new_crs} "
                    "instead? (No keeps them in the old CRS.)"), parent=self):
                self.crs.set(old_crs)
                new_crs = old_crs
        self.ss.save_gcps(pts, new_crs, self.gcp_model.get())
        self.shell.refresh()

    def gcp_settings(self):
        if self.ss.active:
            pts, _crs, _m = self.ss.gcp_state()
            self._gcp_save(pts)

    def _gcp_selected(self):
        sel = self.gcp_tree.selection()
        if not (sel and self.ss.active):
            return None, None
        pts = self.ss.gcp_state()[0]
        return pts, next((p for p in pts if p.id == sel[0]), None)

    def gcp_pick(self):
        if not self.ss.active:
            return
        try:
            from survey.geo import parse_crs
            parse_crs(self.crs.get())
        except Exception as exc:
            messagebox.showerror("Control points", f"State the CRS of the coordinates first. {exc}", parent=self)
            return
        self.gcp_settings()
        mp = self.shell.pages["survey_map"]
        self.shell.show("survey_map")
        mp.tool.set("gcp")
        mp._tool()

    def gcp_load_file(self):
        if not self.ss.active:
            return
        from survey import gcp
        try:
            new, wkt = gcp.file_gcps(self.ss.info)
        except Exception as exc:
            messagebox.showerror("Control points", f"The file's control points could not be read: {exc}", parent=self)
            return
        if not new:
            messagebox.showinfo("Control points", "This file carries no control points.", parent=self)
            return
        if wkt and not self.crs.get().strip():
            from pyproj import CRS
            c = CRS.from_wkt(wkt)
            self.crs.set(f"EPSG:{c.to_epsg()}" if c.to_epsg() else wkt)
        pts = self.ss.gcp_state()[0]
        have = {(round(p.x, 3), round(p.y, 3)) for p in pts}
        added = [p for p in new if (round(p.x, 3), round(p.y, 3)) not in have]
        self._gcp_save(pts + added)
        messagebox.showinfo("Control points", f"{len(added)} control point(s) loaded from the file"
                            + (f" ({len(new) - len(added)} already listed)" if len(new) != len(added) else "")
                            + ". Check them before applying: they are what the file states, not verified.", parent=self)

    def gcp_edit(self):
        pts, p = self._gcp_selected()
        if p is None:
            return
        ans = ask_control_point(self, (p.x, p.y), self.crs.get(), {"label": p.label, "X": p.X, "Y": p.Y})
        if ans:
            p.label, p.X, p.Y = ans["label"], ans["X"], ans["Y"]
            self._gcp_save(pts)

    def gcp_toggle(self):
        pts, p = self._gcp_selected()
        if p is not None:
            p.enabled = not p.enabled
            self._gcp_save(pts)

    def gcp_remove(self):
        pts, p = self._gcp_selected()
        if p is not None and messagebox.askyesno("Control points", f"Remove control point {p.label or p.id}?",
                                                 parent=self):
            self._gcp_save([q for q in pts if q.id != p.id])

    def gcp_apply(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        self.gcp_settings()
        try:
            f = ss.fit_gcps()
        except Exception as exc:
            messagebox.showerror("Control points", str(exc), parent=self)
            return
        cur = ss.positioning
        if cur.kind == "declared" and not messagebox.askyesno("Control points", (
                "This image declares its own georeferencing. Applying the control-point fit REPLACES it for this "
                "project (the file is not changed). Continue?"), parent=self):
            return
        if f.warnings and not messagebox.askyesno("Control points", "The fit has warnings:\n\n• "
                                                  + "\n• ".join(f.warnings) + "\n\nApply it anyway?", parent=self):
            return
        try:
            pos, f = ss.apply_gcps()
        except Exception as exc:
            messagebox.showerror("Control points", str(exc), parent=self)
            return
        messagebox.showinfo("Control points", f"Positioning applied: {pos.origin}.\n\n{f.summary()}\n\nCheck the "
                            "position against known features before relying on it.", parent=self)
        self.shell.refresh()

    def gcp_world(self):
        ss = self.ss
        if not ss.active:
            return
        from survey import gcp
        try:
            f = ss.fit_gcps()
        except Exception as exc:
            messagebox.showerror("Control points", str(exc), parent=self)
            return
        info = ss.info
        stem = info.name.rsplit(".", 1)[0]
        path = filedialog.asksaveasfilename(parent=self, title="Save the world file", initialdir=str(ss.project.folder),
                                            initialfile=stem + gcp.world_file_extension(info.name),
                                            filetypes=[("World file", "*" + gcp.world_file_extension(info.name)),
                                                       ("All files", "*.*")])
        if not path:
            return
        if Path(path).resolve().parent == Path(info.path).resolve().parent and not messagebox.askyesno(
                "Save world file", "This writes beside the original image (GIS programs then read it as the image's "
                "georeferencing, and this app will report the georeferencing as changed). Continue?", parent=self):
            return
        try:
            w, prj = gcp.write_world_file(f.affine, f.fit_crs_wkt, path)
        except Exception as exc:
            messagebox.showerror("Save world file", str(exc), parent=self)
            return
        messagebox.showinfo("Save world file", f"Written: {w}\nand {prj.name} (the CRS, {f.fit_crs_label}).\n\nQGIS or "
                            "GDAL use it when it sits beside the image with the same name.", parent=self)

    def _gcp_refresh(self):
        ss = self.ss
        pts, crs, model = ss.gcp_state()
        if crs and not self.crs.get().strip():
            self.crs.set(crs)
        if model != self.gcp_model.get() and self._gcp_shown is None:
            self.gcp_model.set(model)
        sig = (json.dumps([p.to_dict() for p in pts]), crs, model, ss.positioning_key())
        if sig == self._gcp_shown:
            return
        self._gcp_shown = sig
        self.gcp_tree.delete(*self.gcp_tree.get_children())
        f, err = None, ""
        if pts:
            try:
                f = ss.fit_gcps()
            except Exception as exc:
                err = str(exc)
        u = f.units if f else ""
        for p in pts:
            r = f.residuals.get(p.id) if f else None
            lo = f.loo.get(p.id) if f else None
            self.gcp_tree.insert("", "end", iid=p.id, values=(
                p.label or p.id, f"{p.x:.1f}, {p.y:.1f}", f"{p.X:.8g}, {p.Y:.8g}", "yes" if p.enabled else "no",
                (f"{r[2]:.3g} {u}" + ("" if p.enabled else " (check)")) if r else "—",
                f"{lo:.3g} {u}" if lo is not None else "—"))
        on_gcps = ss.positioning.kind == "user-gcps"
        if not pts:
            text = "No control points yet."
        elif f is None:
            text = f"⚠ No fit: {err}"
        else:
            text = ("✓ " if not f.warnings else "⚠ ") + f.summary() + "".join("\n• " + w for w in f.warnings)
        if on_gcps:
            text += "\nIn use: " + ss.positioning.origin
        self.gcp_fit_lbl.configure(text=text)
        self.gcp_apply_btn.configure(state="normal" if f is not None else "disabled")
        self.gcp_world_btn.configure(state="normal" if f is not None else "disabled")
        self.gcp_file_btn.configure(state="normal" if ss.info.gcps else "disabled")

    # ------------------------------------------------------------------ overlay layers
    def _ov_selected(self):
        sel = self.ov_tree.selection()
        return sel[0] if (sel and self.ss.active) else None

    def ov_add(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        if ss.georef() is None:
            messagebox.showerror("Overlay", "Overlays are placed through the image's positioning: position the image "
                                 "first (Supply positioning above).", parent=self)
            return
        path = filedialog.askopenfilename(parent=self, title="Choose a file to draw over the image", filetypes=[
            ("Vector files", "*.kml *.kmz *.dxf *.gpkg *.shp *.geojson *.json"), ("All files", "*.*")])
        if not path:
            return
        crs = self.crs.get()
        proj_path = ss.project.path

        def work(token, log, progress):
            from survey import overlay
            progress(0.2, "Overlay: reading the file…")
            return overlay.read_file(path, crs)

        def done(rec):
            if not ss.active or ss.project.path != proj_path:
                return
            try:
                light, cov = ss.add_overlay_record(rec)
            except Exception as exc:
                messagebox.showerror("Overlay", str(exc), parent=self)
                return
            msg = (f"{light['name']}: {light['report']['features']:,} shapes; on this image {cov['inside']:,} inside, "
                   f"{cov['partly']:,} partly, {cov['outside']:,} outside.")
            if cov["inside"] + cov["partly"] == 0:
                msg += ("\n\nNOTHING of it falls on the image: the image's positioning, the file's coordinates or the "
                        "stated CRS is wrong (or the file is for another site).")
            messagebox.showinfo("Overlay", msg, parent=self)
            self.shell.refresh()

        self.app._run(work, done, on_stop=lambda status, msg: messagebox.showerror(
            "Overlay", f"The file was not added ({status}): {(msg or '').splitlines()[0][:300] if msg else ''}", parent=self))

    def ov_toggle(self):
        oid = self._ov_selected()
        if oid:
            o = next(x for x in self.ss.overlays() if x["id"] == oid)
            self.ss.set_overlay_shown(oid, not o.get("shown", True))
            self.shell.refresh()

    def ov_remove(self):
        oid = self._ov_selected()
        if oid and messagebox.askyesno("Overlay", "Remove this overlay from the project? (The file is not touched; "
                                       "features imported from it stay.)", parent=self):
            self.ss.remove_overlay(oid)
            self.shell.refresh()

    def ov_zoom(self):
        oid = self._ov_selected()
        if not oid:
            return
        L = next((x for x in self.ss.placed_overlays() if x["id"] == oid), None)
        if not L or not L["items"]:
            messagebox.showinfo("Overlay", "Show the overlay first (Show / hide).", parent=self)
            return
        xs = [x for _k, c, _h, _n, _i in L["items"] for x, _y in c]
        ys = [y for _k, c, _h, _n, _i in L["items"] for _x, y in c]
        mp = self.shell.pages["survey_map"]
        self.shell.show("survey_map")
        from survey.tiles import MAX_ZOOM
        w, h = mp.view.view_size()
        ext = max(max(xs) - min(xs), max(ys) - min(ys), 64)
        z = min(MAX_ZOOM - 1, math.floor(math.log2(min(w, h) * 0.9 / ext)))
        mp.view.set_view(z, (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)

    def ov_import(self):
        ss = self.ss
        oid = self._ov_selected()
        if self.app.busy or not oid:
            return
        o = next(x for x in ss.overlays() if x["id"] == oid)
        cov = o.get("coverage", {})
        n = cov.get("inside", 0) + cov.get("partly", 0)
        if not n:
            messagebox.showinfo("Import", "None of this overlay's shapes fall on the image.", parent=self)
            return
        cat = self.ov_cat.get()
        from survey.store import CATEGORIES
        category = cat if cat in CATEGORIES else None
        if not messagebox.askyesno("Import", (
                f"Add {n:,} shape(s) of {o['name']} that fall on the image as DRAFT features ({cov.get('partly', 0):,} "
                "cut at the image edge)? They must be reviewed and accepted like any other feature; their coordinates "
                "are the file's, not verified."), parent=self):
            return
        try:
            res = ss.import_overlay(oid, category=category)
        except Exception as exc:
            messagebox.showerror("Import", str(exc), parent=self)
            return
        messagebox.showinfo("Import", (f"Imported {res['imported']:,} draft feature(s) ({res['clipped']:,} cut at the "
                                       f"image edge). Not imported: {res['outside']:,} outside the image, "
                                       f"{res['invalid']:,} not valid as features."), parent=self)
        self.shell.refresh()

    def _ov_refresh(self):
        ss = self.ss
        idx = ss.overlays()
        sig = json.dumps(idx, sort_keys=True)
        if sig == self._ov_shown:
            return
        self._ov_shown = sig
        self.ov_tree.delete(*self.ov_tree.get_children())
        for o in idx:
            k = o["report"].get("kinds", {})
            c = o.get("coverage", {})
            self.ov_tree.insert("", "end", iid=o["id"], values=(
                o["name"], o["format"], o["crs_label"][:40],
                f"{k.get('point', 0):,} / {k.get('line', 0):,} / {k.get('polygon', 0):,}",
                f"{c.get('inside', 0):,} in, {c.get('partly', 0):,} partly, {c.get('outside', 0):,} out",
                "yes" if o.get("shown", True) else "no"))
        notes = [f"{o['name']}: not read {o['report']['not read']}" for o in idx if o["report"].get("not read")]
        self.ov_lbl.configure(text=("No overlays." if not idx else "\n".join(notes)))
        if idx and not self.ov_box.opened:
            self.ov_box.flip()

    def use_existing_fast_copy(self):
        if self.app.busy or not self.ss.active:
            return
        path = filedialog.askopenfilename(parent=self, title="Choose the fast copy of this image",
                                          filetypes=[("Fast copy", "*_fast.tif"), ("GeoTIFF", "*.tif *.tiff")])
        if not path:
            return
        try:
            self.ss.use_fast_copy(path)
        except Exception as exc:
            messagebox.showerror("Fast copy", str(exc), parent=self)
            return
        self.shell.survey_opened()

    def stop_fast_copy(self):
        if self.app.busy or not self.ss.active:
            return
        self.ss.stop_fast_copy()
        self.shell.survey_opened()

    def apply_settings(self):
        try:
            g, t = int(self.gdal_mb.get()), int(self.tile_mb.get())
            if not (64 <= g <= 8192 and 16 <= t <= 4096):
                raise ValueError("block cache 64–8192 MB, tile cache 16–4096 MB")
        except ValueError as exc:
            messagebox.showerror("Settings", f"Not applied: {exc}", parent=self)
            return
        self.ss.project.update_settings(gdal_cache_mb=g, tile_cache_mb=t)
        self.shell.survey_opened()

    def refresh(self):
        ss = self.ss
        if not ss.active:
            self.state.configure(text="No survey image chosen yet.")
            self._render([])
            self.ovr.configure(text="")
            self.relocate_btn.pack_forget()
            return
        info, st = ss.info, ss.source_state
        if getattr(self, "_proj_shown", None) != ss.project.path:     # another project: nothing carried over
            self._proj_shown = ss.project.path
            self.crs.set("")
            self._gcp_shown = None
        if st[0] == "ok":
            self.state.configure(text=f"✓ Read-only. Project: {ss.project.path}")
            self.relocate_btn.pack_forget()
        else:
            self.state.configure(text=f"⚠ {st[1]}  Project: {ss.project.path}")
            if st[0] in ("moved", "changed") and not self.relocate_btn.winfo_ismapped():
                self.relocate_btn.pack(side="left", padx=6)
        key = (info.path, info.fingerprint, ss.project.path, str(ss.positioning.to_dict()), st[0])
        if key != self._shown:
            self._shown = key
            pos = ss.positioning
            g = ss.georef()
            rows = info.summary_rows()
            rows.insert(6, ("Positioning used", (pos.origin + (" — USER-SUPPLIED, not verified" if pos.user_supplied else ""))
                            if g else "none — " + pos.reason()))
            self._render(rows)
            self.crs_only.configure(state="normal" if info.has_transform and not info.crs_wkt else "disabled")
            if st[0] == "georef-changed":
                self.accept_declared.pack(anchor="w", pady=(6, 0))
                if not self.pos_box.opened:
                    self.pos_box.flip()
            else:
                self.accept_declared.pack_forget()
            if not g and not self.pos_box.opened:
                self.pos_box.flip()
        self._gcp_refresh()
        self._ov_refresh()
        s = ss.settings()
        if not self.gdal_mb.get():
            self.gdal_mb.set(str(s["gdal_cache_mb"]))
            self.tile_mb.set(str(s["tile_cache_mb"]))
        self.ovr.configure(text=self._overview_text())
        self.fast_lbl.configure(text=self._fast_text())
        on = ss.fast is not None
        self.fast_btn.configure(state="disabled" if (on or not ss.pixels_available) else "normal")
        self.fast_use_btn.configure(state="disabled" if (on or not ss.pixels_available) else "normal")
        self.fast_stop_btn.configure(state="normal" if on else "disabled")

    def _fast_text(self):
        from survey import fastcopy
        ss = self.ss
        if ss.fast is not None:
            m = ss.fast.manifest
            bad = m.get("unreadable_rows") or []
            return ("✓ Fast copy in use for reading pixels: " + ss.fast.describe()
                    + (f" Rows {bad} could not be read from the original; they stay hatched." if bad else "")
                    + " Positioning and features stay tied to the original.")
        pre = (ss.fast_state[1] + "\n") if ss.fast_state[0] == "problem" else ""
        if not ss.pixels_available:
            return pre
        info = ss.info
        e = fastcopy.estimate(info)
        why = ("it is stored in single-row strips (every view decodes whole rows)" if info.striped else
               "it stores no overviews" if P_needs(info) else "")
        lossy = (" Its pixels are JPEG-compressed, so a lossless copy is much larger than it; the display overviews "
                 "are usually enough." if e["lossy_source"] else "")
        if why:
            return (pre + f"Fast copy: this image is slow to read because {why}. A fast copy holds the SAME pixels "
                    f"(lossless ZSTD, tiled, overviews inside): about {_size(e['disk_bytes_estimate'])}, written to a "
                    "folder you choose and checked pixel by pixel against the original before it is used. The "
                    "original is only read." + lossy)
        return pre + "Fast copy: not needed — this image is already tiled with overviews."

    def _overview_text(self):
        from survey import pyramid as P
        ss = self.ss
        info = ss.read_info
        if info.stored_overviews and not P.needs_overviews(info):
            where = "the fast copy" if info.pixel_source == "fast copy" else "the file"
            return f"Display: overviews stored in {where} ({', '.join(map(str, info.stored_overviews))}) are used directly."
        if ss.pyramid is not None:
            m = ss.pyramid.manifest
            bad = m.get("unreadable_rows") or []
            return (f"Display overviews: built ({len(m['levels'])} levels, {_size(ss.pyramid.disk_bytes())}) in "
                    f"{ss.pyramid.folder}." + (f" ⚠ Unreadable rows in the original: {bad} (hatched at full resolution)."
                                               if bad else "")
                    + (f" {m.get('transient_read_failures')} read(s) failed once and succeeded on retry."
                       if m.get("transient_read_failures") else ""))
        e = P.estimate(info)
        return (f"Display overviews: NOT BUILT. This image stores none, so zooming out further than ×{2} would decode the "
                f"whole file every time. Build them once: reads {_size(e['read_bytes'])} ({e['decoded_bytes'] / 1e9:.1f} GB "
                f"decoded), writes about {_size(e['disk_bytes_estimate'])} of reduced-resolution levels to {ss.cache_root}. "
                "Native-resolution views always read the original.")

    def _render(self, rows):
        for w in self.facts_frame.winfo_children():
            w.destroy()
        self.facts = _fields(self.facts_frame, rows, width=640)

    def primary(self):
        ss = self.ss
        if not ss.active:
            return "Add survey image…", self.choose
        if ss.pixels_available and ss.needs_overviews:
            return "Build display overviews", self.shell.build_overviews
        return "Next: Map & review", lambda: self.shell.show("survey_map")


class SurveyMapPage(Page):
    title = "Map & review"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        from ui_layout import FlowRow
        bar = FlowRow(self, gap=4)                         # wraps onto a second row rather than hide tools off-screen
        bar.pack(fill="x", pady=(2, 4))
        self.toolbar = bar
        self.tool = tk.StringVar(value="pan")
        for key, text in TOOLS:
            bar.add(ttk.Radiobutton(bar, text=text, value=key, variable=self.tool, command=self._tool), 3)
        for text, cmd in (("Fit", lambda: self.view.fit()), ("1:1", lambda: self.view.one_to_one()),
                          ("−", lambda: self._zoom(-1)), ("+", lambda: self._zoom(+1))):
            bar.add(ttk.Button(bar, text=text, width=4, command=cmd), 2)
        self.undo_btn = bar.add(ttk.Button(bar, text="↶", width=3, command=self.undo), 8)
        self.redo_btn = bar.add(ttk.Button(bar, text="↷", width=3, command=self.redo), 2)
        for b, back in ((self.undo_btn, True), (self.redo_btn, False)):   # what it would undo/redo, on hover
            b.bind("<Enter>", lambda e, back=back: self._undo_hint(back))
        bar.add(ttk.Label(bar, text="Similarity"), 10)
        self.tolerance = tk.StringVar(value="10")          # colour distance in CIELAB, brightness counting half
        bar.add(ttk.Spinbox(bar, from_=2, to=60, increment=1, width=4, textvariable=self.tolerance), 4)
        self.shadow = tk.BooleanVar(value=False)
        bar.add(ttk.Checkbutton(bar, text="Shadows", variable=self.shadow), 6)
        from survey import assist as _a
        self.method = tk.StringVar(value=_a.METHOD)        # colour-region, or GrabCut refinement (scorecard decides)
        bar.add(ttk.Combobox(bar, textvariable=self.method, values=list(_a.METHODS), state="readonly", width=10), 6)
        zrow = ttk.Frame(self)                             # the zoom/source line, with the overlay switch at its end
        zrow.pack(fill="x", anchor="w")
        self.show_ov = tk.BooleanVar(value=True)
        ttk.Checkbutton(zrow, text="Overlays", variable=self.show_ov, command=self._overlays_switch).pack(side="right")
        self.zoom_lbl = ttk.Label(zrow, text="", style="Muted.TLabel", wraplength=900, justify="left")
        self.zoom_lbl.pack(side="left", fill="x", anchor="w")
        self.banner = tk.Label(self, anchor="w", justify="left", wraplength=1000, padx=8, pady=4, bg="#fff4e5", fg="#7a3d00")
        # fixed-height lines first, from the bottom: on a small screen the map shrinks, never these
        self.readout = ttk.Label(self, text="", style="Muted.TLabel")
        self.readout.pack(side="bottom", anchor="w", pady=(2, 0))
        self.status = ttk.Label(self, text="", wraplength=1000)
        self.status.pack(side="bottom", anchor="w")
        split = ttk.Panedwindow(self, orient="horizontal")
        split.pack(fill="both", expand=True, pady=(2, 0))
        left = ttk.Frame(split)
        split.add(left, weight=4)
        self.view = MapView(left, self)
        self.view.pack(fill="both", expand=True)
        # The proposal and edit bars live in the MAP column, above the map: the map gets shorter while one is shown,
        # the feature panel beside it keeps its full height (it used to be squeezed to its header).
        # A pending assisted proposal: what it is (first row), the click choice and the three decisions (second row).
        self.prop_bar = tk.Frame(left, bg="#e8f0fb", padx=8, pady=4)
        self.prop_text = tk.Label(self.prop_bar, anchor="w", justify="left", wraplength=560, bg="#e8f0fb", fg="#0d3c78")
        self.prop_text.pack(side="top", fill="x")
        prow = tk.Frame(self.prop_bar, bg="#e8f0fb")
        prow.pack(side="top", fill="x", pady=(4, 0))
        self.click_mode = tk.StringVar(value="new")
        tk.Label(prow, text="Next click:", bg="#e8f0fb", fg="#0d3c78").pack(side="left")
        for val, text in (("new", "New"), ("include", "+ Include"), ("exclude", "− Exclude")):
            tk.Radiobutton(prow, text=text, value=val, variable=self.click_mode, bg="#e8f0fb",
                           activebackground="#e8f0fb").pack(side="left")
        self.prop_reject = ttk.Button(prow, text="Reject", command=lambda: self.decide("reject"))
        self.prop_reject.pack(side="right", padx=2)
        self.prop_discard = ttk.Button(prow, text="Discard", command=lambda: self.decide("discard"))
        self.prop_discard.pack(side="right", padx=2)
        self.prop_accept = ttk.Button(prow, text="Accept as draft", style="Soft.TButton",
                                      command=lambda: self.decide("accept"))
        self.prop_accept.pack(side="right", padx=2)
        # editing a feature's vertices: what to do (first row), Save shape / Delete vertex / Cancel (second row)
        self.edit_bar = tk.Frame(left, bg="#f3e8f8", padx=8, pady=4)
        self.edit_text = tk.Label(self.edit_bar, anchor="w", justify="left", wraplength=560, bg="#f3e8f8", fg="#4a148c")
        self.edit_text.pack(side="top", fill="x")
        erow = tk.Frame(self.edit_bar, bg="#f3e8f8")
        erow.pack(side="top", fill="x", pady=(4, 0))
        ttk.Button(erow, text="Cancel", command=self.cancel_edit).pack(side="right", padx=2)
        ttk.Button(erow, text="Delete vertex", command=lambda: self.view.delete_vertex()).pack(side="right", padx=2)
        ttk.Button(erow, text="Save shape", style="Soft.TButton", command=self.save_edit).pack(side="right", padx=2)
        for bar, label in ((self.prop_bar, self.prop_text), (self.edit_bar, self.edit_text)):   # wrap to the column
            bar.bind("<Configure>", lambda e, lab=label: lab.configure(wraplength=max(200, e.width - 20)))
        right = ttk.Frame(split, padding=(8, 0, 0, 0))
        split.add(right, weight=2)
        cols = ("name", "kind", "status", "measure")
        self.tree = ttk.Treeview(right, columns=cols, show="headings", height=4, selectmode="browse")
        for c, w in zip(cols, (130, 60, 70, 120)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, stretch=c in ("name", "measure"))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._tree_select())
        for w in (self.view, self.tree):                    # Ctrl+Z / Ctrl+Y (and Ctrl+Shift+Z) on the map and list
            w.bind("<Control-z>", lambda e: (self.undo(), "break")[1])
            w.bind("<Control-y>", lambda e: (self.redo(), "break")[1])
            w.bind("<Control-Z>", lambda e: (self.redo(), "break")[1])
        # the panel's fixed parts are packed from the bottom first; the list takes what is left
        self.measure = ttk.Label(right, text="", wraplength=360, style="Muted.TLabel", justify="left")
        self.measure.pack(side="bottom", anchor="w", pady=(4, 0))
        btns = ttk.Frame(right)
        btns.pack(side="bottom", fill="x", pady=(4, 0))
        form = ttk.Frame(right)
        form.pack(side="bottom", fill="x", pady=(6, 0))
        self.tree.pack(side="top", fill="both", expand=True)
        self.f_name, self.f_cat, self.f_note = tk.StringVar(), tk.StringVar(), tk.StringVar()
        from survey.store import CATEGORIES
        for i, (lab, var) in enumerate((("Name", self.f_name), ("Category", self.f_cat), ("Note", self.f_note))):
            ttk.Label(form, text=lab).grid(row=i, column=0, sticky="w")
            w = (ttk.Combobox(form, textvariable=var, values=CATEGORIES) if lab == "Category"
                 else ttk.Entry(form, textvariable=var))
            w.grid(row=i, column=1, sticky="ew", pady=1)
        form.columnconfigure(1, weight=1)
        self.btn_save = ttk.Button(btns, text="Save details", command=self.save_details)
        self.btn_accept = ttk.Button(btns, text="Accept", command=lambda: self.mark("accepted"), style="Soft.TButton")
        self.btn_reject = ttk.Button(btns, text="Reject", command=lambda: self.mark("rejected"))
        self.btn_draft = ttk.Button(btns, text="Back to draft", command=lambda: self.mark("draft"))
        self.btn_delete = ttk.Button(btns, text="Delete", command=self.delete, style="Danger.TButton")
        self.btn_zoom = ttk.Button(btns, text="Zoom to", command=self.zoom_to)
        self.btn_edit = ttk.Button(btns, text="Edit shape", command=self.start_edit)
        # the eighth cell of the button grid (no extra row: the list keeps its height on small screens)
        self.f_ref = tk.BooleanVar(value=False)
        self.ref_chk = ttk.Checkbutton(btns, text="Reference ★", variable=self.f_ref, command=self.toggle_reference)
        for i, b in enumerate((self.btn_save, self.btn_accept, self.btn_reject, self.btn_edit, self.btn_draft,
                               self.btn_delete, self.btn_zoom, self.ref_chk)):
            b.grid(row=i // 4, column=i % 4, sticky="ew", padx=1, pady=1)
        for c in range(4):
            btns.columnconfigure(c, weight=1)
        self.selected = None
        self._attached = None
        self._rows = {}
        self.proposal = None

    # view callbacks
    def view_changed(self):
        from survey.tiles import plan_for
        ss = self.ss
        if not (ss.active and ss.info):
            self.zoom_lbl.configure(text="")
            return
        ri = ss.read_info
        how, arg = plan_for(ri, ss.pyramid, self.view.z)
        who = "fast copy" if ri.pixel_source == "fast copy" else "original"
        src = {"native": f"{who}, native pixels", "stored": f"overview stored in the {'fast copy' if who != 'original' else 'file'}",
               "direct": f"{who}, reduced ×2",
               "needs-overviews": "needs display overviews"}.get(how) or f"display overview ×{arg['factor']}"
        sc = self.view.scale
        g = ss.georef()
        sp = ss.info.pixel_spacing_m()
        ground = f" ≈ {sp[0] / sc:.3g} m" if (g and sp) else ""
        ratio = f"1:{1 / sc:.3g}" if sc < 1 else f"{sc:.3g}:1"
        self.zoom_lbl.configure(text=f"Zoom {ratio} · 1 screen px = {1 / sc:.3g} image px{ground} · pixels from: {src}"
                                     + (f" · {self.view.overlay_note}" if self.view.overlay_note else ""))
        self._banner()

    def _banner(self):
        ss = self.ss
        msgs = []
        if ss.active and not ss.georef():
            msgs.append("IMAGE SPACE: this image is not positioned. Features keep pixel coordinates; geographic export "
                        "and measurements in metres stay unavailable until positioning is supplied (Survey image step).")
        if ss.active and self.view.needs_overviews:
            msgs.append("Zoomed out this far, this image needs display overviews (Survey image step → Build display "
                        "overviews). Zoom in to see the original.")
        if ss.active and not ss.pixels_available:
            msgs.append(ss.source_state[1])
        if msgs:
            self.banner.configure(text="\n".join(msgs))
            if not self.banner.winfo_ismapped():
                self.banner.pack(fill="x", after=self.zoom_lbl, pady=(2, 2))
        else:
            self.banner.pack_forget()

    def set_status(self, text):
        self.status.configure(text=text)

    def pointer(self, x, y):
        g = self.ss.georef()
        txt = f"pixel x {x:,.1f}  y {y:,.1f}"
        if g:
            X, Y = g.pixel_to_crs(x, y)
            lon, lat = g.pixel_to_lonlat(x, y)
            txt += f"   |   {g.crs_label.split(' (')[0]}: {X:,.2f}, {Y:,.2f}   |   {lat:.7f}°, {lon:.7f}° (WGS84)"
        else:
            txt += "   |   image space — no geographic coordinates"
        self.readout.configure(text=txt)

    # features
    def _tool(self):
        if self.view.editing:
            self.cancel_edit()
        self.view.set_tool(self.tool.get())
        tips = {"assist": "Assist: drag a box around an object, or click inside it. A proposal (blue dashed) is grown from "
                          "similar colours — check it, then Accept as draft, Reject or Discard. Right-drag pans.",
                "pan": "Drag to pan, wheel to zoom, click a feature to select it. Right-drag pans in every tool.",
                "point": "Click to place a point.", "line": "Click vertices; double-click or Enter finishes.",
                "polygon": "Click vertices; double-click or Enter closes the polygon.",
                "measure": "Measure: click points; the distance (and the area once there are three) is shown here. "
                           "Double-click or Enter finishes, Backspace removes the last point, Esc clears. Nothing is "
                           "saved.",
                "gcp": "Control point: zoom in, click a place whose coordinates you know (a pillar, a corner, a survey "
                       "mark) and type them. Arrows show where the fit puts each point. Manage them under Survey image → "
                       "Supply positioning."}
        self.set_status(tips[self.tool.get()])

    def measure_changed(self, pointer=None):
        """Show the measurement (geodesic metres when positioned, else image pixels) in the status line."""
        from shapely.geometry import LineString, Polygon
        pts = list(self.view.measure_pts) + ([tuple(pointer)] if pointer is not None else [])
        if not pts:
            self.set_status("Measure: click the first point.")
            return
        if len(pts) < 2:
            self.set_status("Measure: click the next point.")
            return
        g = self.ss.georef()
        line = LineString(pts)
        last = LineString(pts[-2:])
        if g is not None:
            tot, seg = g.measure(line)["length_m"], g.measure(last)["length_m"]
            text = f"Measure: {_len_text(tot)} over {len(pts) - 1} segment(s) (last {_len_text(seg)})"
            if len(pts) >= 3:
                poly = Polygon(pts)
                if poly.is_valid and poly.area > 0:
                    m = g.measure(poly)
                    text += f"; closed area {m['area_m2']:,.1f} m² ({m['area_m2'] / 1e4:,.4f} ha), perimeter {_len_text(m['perimeter_m'])}"
                else:
                    text += "; the closed shape crosses itself (no area)"
            text += ". Geodesic, from the image's positioning (not survey accuracy)."
        else:
            text = (f"Measure: {line.length:,.1f} image px (last {last.length:,.1f} px)"
                    + (f"; closed area {Polygon(pts).area:,.0f} px²" if len(pts) >= 3 else "")
                    + ". NOT POSITIONED: pixels only.")
        self.set_status(text + (" Finished — click to start a new one." if self.view.measure_done else ""))

    def _undo_hint(self, back):
        proj = self.ss.project if self.ss.active else None
        label = (proj.can_undo() if back else proj.can_redo()) if proj else None
        self.set_status((f"Undo: {label} (Ctrl+Z)" if back else f"Redo: {label} (Ctrl+Y)") if label else
                        ("Nothing to undo." if back else "Nothing to redo."))

    def undo(self):
        self._undo_redo(True)

    def redo(self):
        self._undo_redo(False)

    def _undo_redo(self, back):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        if self.view.editing:
            self.set_status("Finish or cancel the shape edit first (Enter or Esc).")
            return
        try:
            label = ss.undo() if back else ss.redo()
        except Exception as exc:
            messagebox.showerror("Undo" if back else "Redo", str(exc), parent=self)
            self.shell.refresh()
            return
        if label is None:
            self.set_status("Nothing to undo." if back else "Nothing to redo.")
            return
        if self.selected:
            try:
                ss.project.feature(self.selected)
            except Exception:
                self.selected = None
        pending = ss.project.pending_proposal()
        if (pending or None) != (self.proposal or None):
            self.show_proposal(pending)
        self._rows = None
        self.shell.refresh()
        self._load_selection()
        self.set_status(f"{'Undone' if back else 'Redone'}: {label}.")

    def _overlays_switch(self):
        self.view.show_overlays = bool(self.show_ov.get())
        self.view._redraw_overlay_layers()

    def gcp_click(self, x, y):
        """Add a control point at image position (x, y): its coordinates are asked for in the stated CRS."""
        ss = self.ss
        if not ss.active:
            return
        pts, crs, model = ss.gcp_state()
        if not pts or not crs:                    # the CRS of existing points stays theirs (changed only on that page)
            crs = self.shell.pages["survey"].crs.get().strip() or crs
        if not crs:
            self.set_status("First state the CRS the coordinates are in (Survey image → Supply positioning → CRS), "
                            "then click the points.")
            return
        info = ss.info
        if not (0 <= x <= info.width and 0 <= y <= info.height):
            self.set_status("That is outside the image.")
            return
        ans = ask_control_point(self, (x, y), crs, {"label": f"P{len(pts) + 1}"})
        if not ans:
            return
        from survey.gcp import ControlPoint
        pts.append(ControlPoint(x, y, ans["X"], ans["Y"], label=ans["label"]))
        ss.save_gcps(pts, crs, model)
        self.set_status(f"Control point {ans['label']} added at pixel {x:.1f}, {y:.1f}. "
                        + ("Add more, spread over the image." if len(pts) < 4 else
                           "Check the residuals under Survey image → Supply positioning, then apply."))
        self.shell.refresh()

    def gcp_marks(self):
        """Marks for the map: each point, and (when a fit can be made) where the fit puts its stated coordinates."""
        ss = self.ss
        if not ss.active:
            return []
        pts, _crs, _model = ss.gcp_state()
        to, bad = {}, set()
        try:
            f = ss.fit_gcps()
            a, b, _c, d, e, _f = f.affine
            det = a * e - b * d
            for p in pts:
                dX, dY, _dist = f.residuals[p.id]
                to[p.id] = (p.x + (e * dX - b * dY) / det, p.y + (-d * dX + a * dY) / det)
            for w in f.warnings:
                for p in pts:
                    if w.startswith(f"Point {p.label or p.id} disagrees"):
                        bad.add(p.id)
        except Exception:
            pass
        return [{"x": p.x, "y": p.y, "label": p.label, "enabled": p.enabled, "to": to.get(p.id), "bad": p.id in bad}
                for p in pts]

    def _zoom(self, dz):                            # the toolbar's − / +: half a doubling
        w, h = self.view.view_size()
        self.view.zoom_q(w / 2, h / 2, 2 * dz)

    def add_feature(self, kind, pts):
        try:
            uid = self.ss.project.add_feature(kind, pts, category=self.f_cat.get() if self.selected is None else "")
        except Exception as exc:
            self.set_status(f"Not added: {exc}")
            return
        self.set_status(f"Added {kind} as a DRAFT. Review it, then Accept (only accepted features are exported).")
        self.selected = uid
        self.shell.refresh()
        self._load_selection()

    # vertex editing
    def start_edit(self):
        if not self.selected or self.app.busy:
            return
        f = self.ss.project.feature(self.selected)
        if self.tool.get() != "pan":
            self.tool.set("pan")
            self.view.set_tool("pan")
        self.view.start_edit(f)
        if not self.edit_bar.winfo_ismapped():
            self.edit_bar.pack(fill="x", before=self.view, pady=(0, 2))
        self.edit_changed()
        self._buttons()
        self.view.focus_set()

    def edit_changed(self):
        ed = self.view.edit
        if not ed:
            return
        n = sum(len(r) for r in ed["rings"])
        what = {"point": "Drag the point.", "line": "Drag a vertex; drag a small circle to add one.",
                "polygon": "Drag a vertex; drag a small circle to add one."}[ed["kind"]]
        f = self.ss.project.feature(ed["uid"])
        self.edit_text.configure(text=(
            f"Editing {f.kind} '{f.name}' ({n} vertices{', ' + str(len(ed['rings']) - 1) + ' hole(s)' if len(ed['rings']) > 1 else ''}"
            f"{', unsaved changes' if self.view.edit_dirty() else ''}). {what} Select a vertex and press Delete to remove "
            "it. Enter saves, Esc cancels."
            + (" Saving a new shape returns this ACCEPTED feature to draft for review." if f.status == "accepted" else "")))

    def save_edit(self):
        ed = self.view.edit
        if not ed:
            return
        uid, kind, rings = ed["uid"], ed["kind"], ed["rings"]
        try:
            before = self.ss.project.feature(uid).status
            status = self.ss.project.edit(uid, coords=rings[0], **({"holes": rings[1:]} if kind == "polygon" else {}))
        except Exception as exc:                     # SurveyError: crossing edges, a hole outside, …
            messagebox.showerror("Shape not saved", f"{exc}\n\nKeep editing, or Cancel to return to the saved shape.",
                                 parent=self)
            return
        self.view.stop_edit()
        self.edit_bar.pack_forget()
        self.set_status("Shape saved." + (" It was accepted, so it is a DRAFT again: review and Accept it."
                                           if before == "accepted" and status == "draft" else ""))
        self.shell.refresh()
        self._load_selection()

    def cancel_edit(self):
        if not self.view.editing:
            return
        self.view.stop_edit()
        self.edit_bar.pack_forget()
        self.set_status("Edit cancelled: the saved shape is unchanged.")
        self._buttons()

    # assisted proposals (M2)
    def assist_click(self, x, y, state=0, half=64.0):
        """A click with Assist: Shift → include point, Ctrl → exclude point (or the 'Next click' choice) on the pending
        proposal; otherwise a new proposal grown from the click inside a box around it."""
        mode = "include" if state & 0x0001 else "exclude" if state & 0x0004 else self.click_mode.get()
        if mode in ("include", "exclude") and self.proposal:
            self.refine(mode, (x, y))
        else:
            self.assist((x - half, y - half, x + half, y + half), [(x, y)])

    def refine(self, mode, pt):
        """Re-run the pending proposal with one more include or exclude point (the box grows to hold it)."""
        pr = self.proposal
        if not pr:
            return
        prompt = pr["prompt"]
        seeds = [tuple(p) for p in prompt["seeds"]]
        excl = [tuple(p) for p in prompt.get("exclude", [])]
        (seeds if mode == "include" else excl).append((float(pt[0]), float(pt[1])))
        x0, y0, x1, y1 = prompt["box"]
        m = max(16.0, 0.1 * max(x1 - x0, y1 - y0))
        box = (min(x0, pt[0] - m), min(y0, pt[1] - m), max(x1, pt[0] + m), max(y1, pt[1] + m))
        self.assist(box, seeds, excl)

    def assist(self, box, seeds, exclude=None):
        """Make a proposal for `box` (source pixels) through the App's worker and Cancel; show it when done."""
        ss = self.ss
        if self.app.busy or not (ss.active and ss.pixels_available):
            return
        try:
            tol = float(self.tolerance.get())
        except ValueError:
            self.set_status("Assist similarity must be a number (2–60).")
            return
        info, pyr, proj_path = ss.read_info, ss.pyramid, ss.project.path
        params = {"tolerance": max(1.0, min(200.0, tol))}
        if self.shadow.get():                       # brightness counts half: lit and shaded parts of one material
            from survey.assist import SHADOW_TOLERANT
            params["lightness_weight"] = SHADOW_TOLERANT
        from survey.assist import METHOD
        if self.method.get() != METHOD:
            params["method"] = self.method.get()

        def work(token, log, progress):
            from survey import assist
            progress(0.1, "Assist: reading the box…")
            rec = assist.propose(info, pyr, box, seeds, params, exclude=exclude)
            token.check()
            return rec

        def done(rec):
            if not ss.active or ss.project.path != proj_path:
                return                              # another project was opened meanwhile
            stored = ss.project.add_proposal(rec)
            if stored["status"] == "rejected":
                self.set_status(f"This exact proposal (same box, point and similarity) was rejected on "
                                f"{stored['decided']}; it is not shown again. Change the box or the similarity.")
                self.app.status.set("Assist: previously rejected proposal not shown.")
                return
            self.show_proposal(stored)
            self.app.status.set(f"Assist proposal ready ({stored['metrics']['pixels_from']}).")

        def stopped(status, msg):
            self.set_status(f"Assist {status}: {(msg or '').splitlines()[0][:200] if msg else ''}")
        self.set_status("Assist: working…")
        self.app._run(work, done, on_stop=stopped)

    def show_proposal(self, pr):
        self.proposal = pr
        self.view.set_proposal(pr)
        if pr is None:
            self.prop_bar.pack_forget()
            return
        m = pr["metrics"]
        g = self.ss.georef()
        size = f"{m['area_px']:,.0f} px²"
        if g:
            from shapely.geometry import Polygon
            size = f"{g.measure(Polygon(pr['outer'], pr['holes'] or None))['area_m2']:,.1f} m²"
        self.prop_text.configure(text=(
            f"Proposal ({pr['method']} v{pr['method_version']}, similarity {pr['params']['tolerance']:g}"
            f"{', shadow-tolerant' if pr['params'].get('lightness_weight', 1.0) < 1.0 else ''}): {size}, "
            f"{m['holes']} hole(s), {m.get('vertices', 0):,} vertices, {len(pr['prompt']['seeds'])} include / "
            f"{len(pr['prompt'].get('exclude', []))} "
            f"exclude point(s), from {m['pixels_from']}. A shape from colour similarity — not what the material is. "
            "Shift+click adds an include point, Ctrl+click an exclude point."
            + ("\n" + " ".join(m["notes"]) if m.get("notes") else "")))
        if not self.prop_bar.winfo_ismapped():
            self.prop_bar.pack(fill="x", before=self.view, pady=(0, 2))

    def decide(self, decision):
        pr = getattr(self, "proposal", None)
        if not pr or self.app.busy:
            return
        nv = pr["metrics"].get("vertices", 0)
        if decision == "accept" and nv > 2000 and not messagebox.askyesno(
                "Many vertices", f"This proposal has {nv:,} vertices, which is hard to edit and slow to review. Accept it "
                "anyway? (A lower similarity or a tighter box usually gives a simpler outline.)", parent=self):
            return
        try:
            fid = self.ss.project.decide_proposal(pr["uid"], decision, category=self.f_cat.get() if decision == "accept" else "")
        except Exception as exc:
            messagebox.showerror("Proposal", str(exc), parent=self)
            return
        self.show_proposal(None)
        self.click_mode.set("new")
        if decision == "accept":
            self.selected = fid
            self.set_status("Proposal added as a DRAFT polygon. Name it, choose its category and Accept it to export it.")
        else:
            self.set_status("Proposal rejected: the same prompt and settings will not propose it again."
                            if decision == "reject" else "Proposal discarded.")
        self.shell.refresh()
        self._load_selection()

    def select(self, uid):
        if self.view.editing and uid != self.view.edit["uid"]:
            self.cancel_edit()                      # another feature chosen: leave the edit without saving
        self.selected = uid
        if uid and self.tree.exists(uid):
            self.tree.selection_set(uid)
            self.tree.see(uid)
        else:
            self.tree.selection_remove(self.tree.selection())
        self._load_selection()

    def _tree_select(self):
        sel = self.tree.selection()
        uid = sel[0] if sel else None
        if uid != self.selected:
            self.selected = uid
            self._load_selection()

    def _load_selection(self):
        f = None
        if self.selected:
            try:
                f = self.ss.project.feature(self.selected)
            except Exception:
                self.selected = None
        if f:
            self.f_name.set(f.name)
            self.f_cat.set(f.category)
            self.f_note.set(f.note)
            self.f_ref.set(self.ss.project.is_reference(f.uid))
            self.measure.configure(text=self._measure_text(f, long=True))
        else:
            self.f_name.set("")
            self.f_note.set("")
            self.f_ref.set(False)
            self.measure.configure(text="")
        if self.view.compare and self.view.compare.get("uid") != self.selected:
            self.view.set_compare(None)             # a scorecard outline belongs to its reference only
        self.view.set_features(self.view.features, self.selected)
        self._buttons()

    def _measure_text(self, f, long=False):
        g = self.ss.georef()
        if f.kind == "point":
            if g:
                lon, lat = g.pixel_to_lonlat(*f.coords[0])
                return f"{lat:.7f}°, {lon:.7f}°"
            return f"px {f.coords[0][0]:.1f}, {f.coords[0][1]:.1f}"
        if not g:
            geom = f.geometry()
            return ("— (not positioned)" if not long else
                    f"Not measured: the image is not positioned. In image pixels: "
                    + (f"length {geom.length:,.1f} px" if f.kind == "line" else f"area {geom.area:,.0f} px²"))
        m = g.measure(f.geometry())
        crs = m.get("planar_crs", "").split(" (")[0]
        if "length_m" in m:
            short = f"{m['length_m']:,.2f} m"
            first = f"Length {short} (geodesic)"
            planar = f"planar {crs} {m['planar_length_m']:,.2f} m · " if "planar_length_m" in m else ""
        else:
            short = f"{m['area_m2'] / 1e4:,.4f} ha"
            first = (f"{m['area_m2']:,.1f} m² ({m['area_m2'] / 1e4:,.4f} ha), perimeter {m['perimeter_m']:,.2f} m "
                     "(geodesic)")
            planar = f"planar {crs} {m['planar_area_m2']:,.1f} m² · " if "planar_area_m2" in m else ""
        # two short lines: the panel's height belongs to the feature list
        return short if not long else f"{first}\n{planar}from the image's positioning, not survey accuracy"

    def _buttons(self):
        f = None
        if self.selected:
            try:
                f = self.ss.project.feature(self.selected)
            except Exception:
                f = None
        st = lambda ok: "normal" if ok else "disabled"
        self.btn_save.configure(state=st(f))
        self.btn_accept.configure(state=st(f and f.status != "accepted"))
        self.btn_reject.configure(state=st(f and f.status != "rejected"))
        self.btn_draft.configure(state=st(f and f.status != "draft"))
        self.btn_delete.configure(state=st(f))
        self.btn_zoom.configure(state=st(f))
        self.btn_edit.configure(state=st(f and not self.view.editing))
        self.ref_chk.configure(state=st(f and f.kind == "polygon" and not f.origin.startswith(("proposal:", "suggest:"))))
        proj = self.ss.project if self.ss.active else None
        u, r = (proj.can_undo(), proj.can_redo()) if proj else (None, None)
        self.undo_btn.configure(state=st(u and not self.view.editing))
        self.redo_btn.configure(state=st(r and not self.view.editing))

    def toggle_reference(self):
        if not self.selected:
            return
        try:
            self.ss.project.set_reference(self.selected, bool(self.f_ref.get()))
        except Exception as exc:
            self.f_ref.set(False)
            messagebox.showerror("Reference outline", str(exc), parent=self)
            return
        self.set_status("Marked as a reference outline: the Assist scorecard compares Assist with it (once accepted)."
                        if self.f_ref.get() else "No longer a reference outline.")
        self._rows = None
        self.shell.refresh()

    def save_details(self):
        if not self.selected:
            return
        try:
            self.ss.project.edit(self.selected, name=self.f_name.get(), category=self.f_cat.get(), note=self.f_note.get())
        except Exception as exc:
            messagebox.showerror("Feature", str(exc), parent=self)
            return
        self.set_status("Details saved.")
        self.shell.refresh()

    def mark(self, status):
        """Review decision on the selected feature (unsaved detail edits are saved with it)."""
        if not self.selected:
            return
        try:
            if (self.f_name.get(), self.f_cat.get(), self.f_note.get()) != self._current_details():
                self.ss.project.edit(self.selected, name=self.f_name.get(), category=self.f_cat.get(), note=self.f_note.get())
            self.ss.project.set_status(self.selected, status)
        except Exception as exc:
            messagebox.showerror("Review", str(exc), parent=self)
            return
        self.status.configure(text=f"Feature marked {status.upper()}.")
        self.shell.refresh()
        self._load_selection()

    def _current_details(self):
        f = self.ss.project.feature(self.selected)
        return f.name, f.category, f.note

    def delete(self):
        if not self.selected:
            return
        if self.view.editing:
            self.cancel_edit()
        f = self.ss.project.feature(self.selected)
        if not messagebox.askyesno("Delete feature", f"Delete {f.kind} '{f.name}'? It stays in the project history.",
                                   parent=self):
            return
        self.ss.project.delete(self.selected)
        self.selected = None
        self.shell.refresh()
        self._load_selection()

    def zoom_to(self):
        if not self.selected:
            return
        from survey.tiles import MAX_ZOOM
        f = self.ss.project.feature(self.selected)
        minx, miny, maxx, maxy = f.geometry().bounds
        w, h = self.view.view_size()
        ext = max(maxx - minx, maxy - miny, 64)
        z = min(MAX_ZOOM - 1, math.floor(math.log2(min(w, h) * 0.7 / ext)))
        self.view.set_view(z, (minx + maxx) / 2, (miny + maxy) / 2)

    def refresh(self):
        ss = self.ss
        sid = ss.worker.session_id if ss.worker else None
        if self._attached != (id(ss.project), sid):
            self._attached = (id(ss.project), sid)
            self.view.attach(ss)
            self._ov_sig = self._gcp_sig = None     # re-apply this image's overlays and control-point marks
            self.edit_bar.pack_forget()
            self.selected = None
            self.f_cat.set("")                      # nothing carried over from a previous image
            self._load_selection()
            self.show_proposal(ss.project.pending_proposal() if ss.active else None)   # a pending one survives reopening
        feats = ss.project.features() if ss.active else []
        refs = set(ss.project.get("reference_uids", []) or []) if ss.active else set()
        sig = (tuple((f.uid, f.revision, f.status, f.name, f.uid in refs) for f in feats), ss.positioning_key())
        if sig != self._rows:                       # rebuild only when a feature or the positioning changed
            self._rows = sig
            self.tree.delete(*self.tree.get_children())
            for f in feats:
                self.tree.insert("", "end", iid=f.uid, values=(f.name, f.kind + (" ★" if f.uid in refs else ""),
                                                               f.status, self._measure_text(f)))
            if self.selected and self.tree.exists(self.selected):
                self.tree.selection_set(self.selected)
            self.view.set_features(feats, self.selected)
        osig = (json.dumps(ss.overlays(), sort_keys=True) if ss.active else None, ss.positioning_key(),
                str(ss.project.path) if ss.active else None)
        if osig != getattr(self, "_ov_sig", None):
            self._ov_sig = osig
            try:
                self.view.set_overlays(ss.placed_overlays() if ss.active else [])
            except Exception as exc:
                self.view.set_overlays([])
                self.set_status(f"Overlays not shown: {exc}")
        gsig = (json.dumps(ss.project.control_points(), sort_keys=True) if ss.active else None, ss.positioning_key())
        if gsig != getattr(self, "_gcp_sig", None):
            self._gcp_sig = gsig
            self.view.set_gcps(self.gcp_marks())
        self._buttons()
        self._banner()
        if not ss.active:
            self.set_status("Add a survey image first (Survey image step).")

    def primary(self):
        ss = self.ss
        if not ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        return "Next: Survey export", lambda: self.shell.show("survey_export")   # it says what is still missing


class SurveyScorePage(Page):
    title = "Assist scorecard"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        self.current_run = None
        ttk.Label(self, wraplength=900, style="Muted.TLabel", text=(
            "How closely does Assist reproduce outlines you drew by hand? Draw a few typical objects with the Polygon "
            "tool (pit edges, roads, dumps, trees…), give each a category, tick 'Reference outline' and Accept them. "
            "The scorecard asks Assist for each one (a box around it and one click at its most interior point) and "
            "compares: IoU (overlap, 1 = identical), how much of the proposal lies inside the reference (precision), how "
            "much of the reference it covers (recall), and the distance between the two outlines. This is agreement "
            "with YOUR outlines in this project — not accuracy against ground truth, and a few references are a small "
            "sample. Nothing is added to your features.")).pack(anchor="w", pady=(2, 6))
        self.refs_lbl = ttk.Label(self, wraplength=900)
        self.refs_lbl.pack(anchor="w")
        r = ttk.Frame(self)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Label(r, text="Method").pack(side="left")
        from survey import assist
        self.method = tk.StringVar(value=assist.METHOD)
        self.method_box = ttk.Combobox(r, textvariable=self.method, state="readonly", width=16,
                                       values=list(getattr(assist, "METHODS", (assist.METHOD,))))
        self.method_box.pack(side="left", padx=(4, 12))
        ttk.Label(r, text="Similarity").pack(side="left")
        self.tolerance = tk.StringVar(value="10")
        ttk.Spinbox(r, from_=2, to=60, increment=1, width=4, textvariable=self.tolerance).pack(side="left", padx=4)
        self.shadow = tk.BooleanVar(value=False)
        ttk.Checkbutton(r, text="Shadow-tolerant", variable=self.shadow).pack(side="left", padx=(8, 0))
        self.headline = tk.Label(self, anchor="w", justify="left", wraplength=900, padx=8, pady=6, bg="#eef5f6",
                                 fg="#18333b")
        self.headline.pack(fill="x", pady=(8, 4))
        split = ttk.PanedWindow(self, orient="vertical")
        split.pack(fill="both", expand=True)
        top = ttk.Frame(split)
        split.add(top, weight=3)
        cols = ("name", "category", "iou", "precision", "recall", "boundary", "status")
        self.rows = ttk.Treeview(top, columns=cols, show="headings", height=6, selectmode="browse")
        for c, t, w in zip(cols, ("Reference", "Category", "IoU", "Precision", "Recall", "Boundary p95", "Result"),
                           (150, 150, 60, 70, 60, 100, 300)):
            self.rows.heading(c, text=t)
            self.rows.column(c, width=w, stretch=c in ("name", "status"))
        self.rows.pack(side="left", fill="both", expand=True)
        self.rows.bind("<Double-1>", lambda e: self.show_on_map())
        side = ttk.Frame(top, padding=(6, 0, 0, 0))
        side.pack(side="left", fill="y")
        self.map_btn = ttk.Button(side, text="Show on map", command=self.show_on_map)
        self.map_btn.pack(fill="x")
        self.folder_btn = ttk.Button(side, text="Open reports folder", command=self.open_reports)
        self.folder_btn.pack(fill="x", pady=(4, 0))
        bottom = ttk.Frame(split)
        split.add(bottom, weight=2)
        ttk.Label(bottom, text="Earlier runs on this project (select one to see its rows):", style="Muted.TLabel").pack(anchor="w")
        hcols = ("when", "method", "n", "failed", "iou", "good", "boundary")
        self.hist = ttk.Treeview(bottom, columns=hcols, show="headings", height=4, selectmode="browse")
        for c, t, w in zip(hcols, ("When", "Method and settings", "Counted", "Failed", "Mean IoU", "IoU ≥ 0.8",
                                   "Median boundary p95"), (140, 260, 60, 55, 70, 70, 130)):
            self.hist.heading(c, text=t)
            self.hist.column(c, width=w, stretch=c == "method")
        self.hist.pack(fill="both", expand=True)
        self.hist.bind("<<TreeviewSelect>>", lambda e: self._pick_history())
        self._hist_sig = None

    # ------------------------------------------------------------------ data
    def reports_folder(self):
        return self.ss.project.folder / "scorecards" if self.ss.active else None

    def _references(self):
        refs = self.ss.project.references() if self.ss.active else []
        return refs, [r for r in refs if r.status == "accepted"]

    def run_scorecard(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        refs, counted = self._references()
        if not counted:
            messagebox.showinfo("Assist scorecard", "There is no ACCEPTED reference outline yet. On Map & review, draw "
                                "a polygon by hand, tick 'Reference outline' and Accept it.", parent=self)
            return
        if not ss.pixels_available:
            messagebox.showerror("Assist scorecard", ss.source_state[1], parent=self)
            return
        try:
            tol = max(1.0, min(200.0, float(self.tolerance.get())))
        except ValueError:
            messagebox.showerror("Assist scorecard", "Similarity must be a number (2–60).", parent=self)
            return
        from survey import assist
        params = {"tolerance": tol}
        if self.shadow.get():
            params["lightness_weight"] = assist.SHADOW_TOLERANT
        if self.method.get() != assist.METHOD:
            params["method"] = self.method.get()
        info, pyr, georef, proj_path, folder = ss.read_info, ss.pyramid, ss.georef(), ss.project.path, self.reports_folder()

        def work(token, log, progress):
            from survey import scorecard
            rec = scorecard.run(info, pyr, refs, georef, params, cancel=token.check if token is not None else None,
                                progress=progress)
            paths = scorecard.write_report(rec, folder)
            log(f"Scorecard written: {paths[0]}")
            return rec, paths

        def done(res):
            from survey import scorecard
            rec, (jp, cp) = res
            rec["report"] = str(jp)
            if ss.active and ss.project.path == proj_path:
                light = dict(rec, rows=[{k: v for k, v in r.items() if k not in ("outer", "holes", "notes")}
                                        for r in rec["rows"]])
                ss.project.add_scorecard(light)
            self.current_run = rec
            self.app.status.set("Scorecard: " + scorecard.headline(rec))
            self.shell.refresh()

        self.app._run(work, done, on_stop=lambda status, msg: self.app.status.set(
            f"Scorecard {status}: {(msg or '').splitlines()[0][:200] if msg else ''}"))

    def _pick_history(self):
        sel = self.hist.selection()
        if not sel:
            return
        run = next((r for r in self.ss.project.scorecards() if r["id"] == sel[0]), None)
        if run is None:
            return
        try:                                     # the full record (with the outlines) is in its report
            full = json.loads(Path(run["report"]).read_text(encoding="utf-8"))
            if full.get("id") == run["id"]:
                run = dict(full, report=run["report"])
        except Exception:
            pass
        self.current_run = run
        self._show_run()

    def show_on_map(self):
        sel = self.rows.selection()
        run = self.current_run
        if not (sel and run and self.ss.active):
            return
        row = next((r for r in run["rows"] if r["uid"] == sel[0]), None)
        try:
            self.ss.project.feature(sel[0])
        except Exception:
            messagebox.showinfo("Assist scorecard", "This reference has been deleted since the run.", parent=self)
            return
        mp = self.shell.pages["survey_map"]
        self.shell.show("survey_map")
        mp.select(sel[0])
        mp.zoom_to()
        if row and row.get("outer"):
            mp.view.set_compare({"uid": sel[0], "outer": row["outer"], "holes": row.get("holes") or [],
                                 "seed": row.get("seed")})
            mp.set_status(f"Cyan dotted: Assist's outline in the scorecard run (IoU {row.get('iou', 0):.2f}); "
                          "the reference is the selected feature. Selecting another feature hides it.")
        elif row:
            mp.set_status(f"Assist made no outline here in that run: {row.get('reason', '')}")

    def open_reports(self):
        f = self.reports_folder()
        if f is not None:
            f.mkdir(parents=True, exist_ok=True)
            open_path(f, self)

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        if not ss.active:
            self.refs_lbl.configure(text="Add a survey image first.")
            self.headline.configure(text="")
            self.rows.delete(*self.rows.get_children())
            self.hist.delete(*self.hist.get_children())
            self.current_run = None
            return
        if self.current_run and self.current_run.get("source_fingerprint") != ss.info.fingerprint:
            self.current_run = None
        refs, counted = self._references()
        cats = {}
        for r in counted:
            cats[r.category or "(none)"] = cats.get(r.category or "(none)", 0) + 1
        other = len(refs) - len(counted)
        self.refs_lbl.configure(text=(
            f"Reference outlines: {len(counted)} accepted (counted)" + (f", {other} draft/rejected (not counted)" if other else "")
            + (": " + ", ".join(f"{c} {n}" for c, n in sorted(cats.items())) if cats else "")
            + ("" if counted else ". On Map & review: draw a polygon by hand, tick 'Reference outline', Accept it.")))
        runs = ss.project.scorecards()
        sig = tuple(r["id"] for r in runs)
        if sig != self._hist_sig:
            self._hist_sig = sig
            self.hist.delete(*self.hist.get_children())
            for r in reversed(runs):
                o = r["summary"]["overall"]
                p95 = (f"{o['boundary_p95_m_median']:.2f} m" if "boundary_p95_m_median" in o
                       else f"{o['boundary_p95_px_median']:.1f} px" if "boundary_p95_px_median" in o else "—")
                from survey.scorecard import _params_text
                self.hist.insert("", "end", iid=r["id"], values=(
                    r["created"].replace("T", " "), f"{r['method']} {_params_text(r['params'])}", o.get("n", 0),
                    o.get("failed", 0), f"{o['iou_mean']:.2f}" if o.get("n") else "—",
                    f"{o['good_share'] * 100:.0f} %" if o.get("n") else "—", p95))
            if self.current_run is None and runs:
                self.current_run = runs[-1]
                try:
                    full = json.loads(Path(runs[-1]["report"]).read_text(encoding="utf-8"))
                    if full.get("id") == runs[-1]["id"]:
                        self.current_run = dict(full, report=runs[-1]["report"])
                except Exception:
                    pass
        self._show_run()

    def _show_run(self):
        from survey import scorecard
        run = self.current_run
        self.rows.delete(*self.rows.get_children())
        if not run:
            self.headline.configure(text="No scorecard run yet.", bg="#eef5f6", fg="#18333b")
            self.map_btn.configure(state="disabled")
            return
        lines = [scorecard.headline(run)]
        for c, a in run["summary"].items():
            if c in ("overall", "skipped") or not a.get("n"):
                continue
            lines.append(f"  {c}: {a['n']} counted, {a['failed']} failed, mean IoU {a['iou_mean']:.2f}"
                         + (f", median boundary p95 {a['boundary_p95_m_median']:.2f} m" if "boundary_p95_m_median" in a
                            else f", median boundary p95 {a['boundary_p95_px_median']:.1f} px"
                            if "boundary_p95_px_median" in a else ""))
        lines.append(f"Run {run['created'].replace('T', ' ')}, pixels from the {run.get('pixels_from', 'original')}"
                     + (f"; report {run['report']}" if run.get("report") else ""))
        self.headline.configure(text="\n".join(lines), bg="#eaf7f3", fg="#0b5f57")
        for r in run["rows"]:
            if r["status"] == "ok":
                b = (f"{r['boundary_p95_m']:.2f} m" if "boundary_p95_m" in r else f"{r['boundary_p95_px']:.1f} px")
                vals = (f"{r['iou']:.2f}", f"{r['precision']:.2f}", f"{r['recall']:.2f}", b,
                        "; ".join(r.get("notes") or [])[:200] or "ok")
            else:
                vals = ("0.00" if r["status"] == "failed" else "—", "—", "—", "—",
                        f"{r['status'].upper()}: {r.get('reason', '')}"[:300])
            if not self.rows.exists(r["uid"]):
                self.rows.insert("", "end", iid=r["uid"], values=(r["name"] or "(unnamed)", r["category"], *vals))
        self.map_btn.configure(state="normal")

    def primary(self):
        ss = self.ss
        if not ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        return "Run scorecard", self.run_scorecard


WHOLE_IMAGE = "the whole image"
PLAN_HINT = ("A3 to A0 PDF at 1:500, 1:1000 or 1:2000 with the accepted features, grid, true north, legend, marks with latitude and "
             "longitude, and contours when an elevation file is chosen in step 5. A draft for the Qualified Person. In <project>/plans.")


class SurveyExportPage(Page):
    title = "Survey export"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        b = _scroll_body(self)                      # the page scrolls: nothing is cut off on a small screen
        self._body = b
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "Exports only ACCEPTED features of this survey project, read from the same project the review saves to. "
            "Coordinates come from the image's positioning (WGS84 longitude/latitude in KML). No heights: RGB imagery "
            "gives none. Features digitised on imagery are not surveyed, legal or lease boundaries. Each file is read "
            "back after writing.")).pack(anchor="w", pady=(2, 8))
        self.info = ttk.Label(b, wraplength=860)
        self.info.pack(anchor="w")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(8, 0))
        self.fmt = tk.StringVar(value="kmz")
        for v, t in (("kmz", "KMZ (Google Earth)"), ("kml", "KML (plain text)"), ("dxf", "DXF (CAD, planar)")):
            ttk.Radiobutton(r, text=t, value=v, variable=self.fmt).pack(side="left", padx=(0, 12))
        self.gpkg = tk.BooleanVar(value=False)
        ttk.Checkbutton(r, text="Also a GeoPackage in the source CRS", variable=self.gpkg).pack(side="left")
        self.where = ttk.Label(b, wraplength=860)
        self.where.pack(anchor="w", pady=(8, 0))
        ttk.Button(b, text="Change output folder…", command=self.choose_folder).pack(anchor="w", pady=(4, 0))
        self.result = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.result.pack(fill="x", pady=(12, 4))
        acts = ttk.Frame(b)
        acts.pack(anchor="w")
        self.open_folder = ttk.Button(acts, text="Open output folder", command=self._open_folder, state="disabled")
        self.open_folder.pack(side="left")
        self.open_file = ttk.Button(acts, text="Open in Google Earth", command=self._open_file, state="disabled")
        self.open_file.pack(side="left", padx=6)
        # summary report: quantities by category, a map picture, how each feature was made
        rep_row = ttk.Frame(b)
        rep_row.pack(anchor="w", pady=(12, 0))
        self.report_btn = ttk.Button(rep_row, text="Make summary report", command=self.run_report)
        self.report_btn.pack(side="left")
        self.open_report = ttk.Button(rep_row, text="Open report", command=self._open_report, state="disabled")
        self.open_report.pack(side="left", padx=6)
        self.report_lbl = ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "A printable page (HTML — print it to PDF from the browser) with areas and lengths by category, a map "
            "picture and how each accepted feature was made, plus a CSV for spreadsheets. In <project>/reports."))
        self.report_lbl.pack(anchor="w", pady=(4, 0))
        self.last_report = None
        # the surface plan: a printable sheet at a true scale
        k = ttk.LabelFrame(b, text="Surface plan (printable sheet at a true scale)", padding=8)
        k.pack(fill="x", pady=(12, 0))
        self.sheet_fields = SheetFields(k, self.ss)
        self.sheet_fields.pack(anchor="w")
        r = ttk.Frame(k)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Label(r, text="Area").pack(side="left")
        self.plan_area = tk.StringVar(value=WHOLE_IMAGE)
        self.plan_area_box = ttk.Combobox(r, textvariable=self.plan_area, values=(WHOLE_IMAGE,), state="readonly", width=34)
        self.plan_area_box.pack(side="left", padx=(6, 12))
        self.plan_area_box.bind("<<ComboboxSelected>>", lambda e: setattr(self, "_area_chosen", True))
        ttk.Label(r, text="Contours every (m)").pack(side="left")
        self.plan_interval = tk.StringVar(value="automatic")
        ttk.Combobox(r, textvariable=self.plan_interval, values=("automatic", "none", "0.5", "1", "2", "5", "10"), state="readonly",
                     width=10).pack(side="left", padx=(6, 12))
        ttk.Label(r, text="Scale").pack(side="left")
        self.plan_scale = tk.StringVar(value="automatic")
        ttk.Combobox(r, textvariable=self.plan_scale, values=("automatic", "1:500", "1:1000", "1:2000"), state="readonly",
                     width=10).pack(side="left", padx=6)
        r = ttk.Frame(k)
        r.pack(anchor="w", pady=(6, 0))
        self.plan_btn = ttk.Button(r, text="Make surface plan (PDF)", command=self.run_plan)
        self.plan_btn.pack(side="left")
        self.plan_open = ttk.Button(r, text="Open surface plan", command=lambda: self.last_plan and open_path(self.last_plan["path"], self),
                                    state="disabled")
        self.plan_open.pack(side="left", padx=6)
        self.plan_lbl = ttk.Label(k, wraplength=830, justify="left", style="Muted.TLabel", text=PLAN_HINT)
        self.plan_lbl.pack(anchor="w", pady=(4, 0))
        self.last_plan, self._areas, self._area_chosen, self._plan_proj = None, {}, False, None
        # the image itself for Google Earth: a tiled, zoom-dependent KMZ with the accepted features on top
        ge_row = ttk.Frame(b)
        ge_row.pack(anchor="w", pady=(12, 0))
        ttk.Label(ge_row, text="Google Earth image, detail").pack(side="left")
        self.ge_detail = tk.StringVar(value=GE_DETAILS[1])
        ttk.Combobox(ge_row, textvariable=self.ge_detail, values=GE_DETAILS, state="readonly", width=24
                     ).pack(side="left", padx=6)
        self.ge_btn = ttk.Button(ge_row, text="Make image KMZ…", command=self.run_ge)
        self.ge_btn.pack(side="left")
        self.ge_open = ttk.Button(ge_row, text="Open image KMZ", command=self._open_ge, state="disabled")
        self.ge_open.pack(side="left", padx=6)
        self.ge_lbl = ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "The survey image as zoomable tiles for Google Earth, placed through the image's positioning, with the "
            "accepted features on top — for viewing and sharing, not survey data."))
        self.ge_lbl.pack(anchor="w", pady=(4, 0))
        self.last_ge = None

    def out_folder(self):
        ss = self.ss
        custom = ss.project.settings.get("export_folder") if ss.active else None
        return Path(custom) if custom else (ss.project.folder / "exports" if ss.active else None)

    def choose_folder(self):
        if not self.ss.active:
            return
        p = filedialog.askdirectory(parent=self, title="Choose the export folder")
        if p:
            self.ss.project.update_settings(export_folder=p)
            self.refresh()

    def _open_folder(self):
        if self.out_folder():
            open_path(self.out_folder(), self)

    def run_report(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        if not ss.project.counts()["accepted"]:
            messagebox.showinfo("Summary report", "There are no accepted features to report yet.", parent=self)
            return
        info, pyr, g, proj_path = ss.read_info, ss.pyramid, ss.georef(), ss.project.path
        folder = ss.project.folder / "reports"

        def work(token, log, progress):
            from survey import report
            from survey.store import Project
            proj = Project.open(proj_path)          # a connection owned by this worker thread
            try:
                progress(0.2, "Summary report: measuring and drawing the map…")
                return report.build(proj, info, pyr, g, folder, cancel=token.check if token is not None else None)
            finally:
                proj.close()

        def done(res):
            self.last_report = res
            o = res["overall"]
            area = f", {o['area_m2'] / 1e4:,.4f} ha of polygons" if o.get("area_m2") else ""
            self.report_lbl.configure(text=f"✓ Summary report: {res['html']}\n{o['features']} accepted feature(s){area}. "
                                           f"CSV {Path(res['csv']).name}. {res['map_note']}")
            self.open_report.configure(state="normal")
            self.app.status.set(f"Summary report written: {res['html']}")

        self.app._run(work, done, on_stop=lambda status, msg: self.report_lbl.configure(
            text=f"Summary report {status}: {(msg or '').splitlines()[0][:200] if msg else ''}"))

    def _refresh_plan(self):
        """The areas a surface plan can cover; the lease boundary is offered first until the user chooses."""
        ss = self.ss
        path = ss.project.path if ss.active else None
        if path != self._plan_proj:                     # another project's plan is not offered here
            self._plan_proj, self.last_plan, self._area_chosen = path, None, False
            self.plan_open.configure(state="disabled")
            self.plan_lbl.configure(text=PLAN_HINT)
        self.sheet_fields.load()
        kinds = ss.setback_state()["kinds"] if ss.active else {}
        polys = [f for f in (ss.project.features("accepted") if ss.active else []) if f.kind == "polygon"]
        is_lease = lambda f: kinds.get(f.uid, {}).get("kind") == "lease boundary"
        self._areas = {f"{f.name}{' (lease boundary)' if is_lease(f) else ''}  {f.uid[:4]}": f.uid for f in sorted(polys, key=lambda f: not is_lease(f))}
        self.plan_area_box.configure(values=(WHOLE_IMAGE, *self._areas))
        if self.plan_area.get() not in (WHOLE_IMAGE, *self._areas):
            self._area_chosen = False
        if not self._area_chosen:
            self.plan_area.set(next((t for t in self._areas if "(lease boundary)" in t), WHOLE_IMAGE))

    def run_plan(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        try:
            sheet, every = self.sheet_fields.save(), self.plan_interval.get()
            info = ss.dem() if every != "none" else None
            ctx = ss.sheet_inputs(info, self._areas.get(self.plan_area.get()))
        except Exception as exc:
            messagebox.showerror("Surface plan", str(exc), parent=self)
            return
        scale = None if self.plan_scale.get() == "automatic" else int(self.plan_scale.get()[2:])
        interval = None if every in ("automatic", "none") else float(every)
        path = ss.project.path
        out = ss.project.folder / "plans" / f"surface_plan_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey import plansheet
            plansheet.choose(ctx["area"], scale)        # an area no sheet can hold is refused before the ground is read
            ctx["contours"], ctx["contour_note"] = None, "No contours: none were asked for." if every == "none" else ""
            if info is not None:
                progress(0.2, "Surface plan: reading the ground for the contours…")
                ctx["contours"], ctx["contour_note"] = plansheet.ground_lines(info, ctx["area"], interval, scale)
            token.check()
            progress(0.6, "Surface plan: drawing the sheet…")
            pdf, (page,) = plansheet.surface_plan_pdf(ctx, out, sheet, scale)
            return dict(page, path=str(pdf))

        def done(res):
            if not (ss.active and ss.project.path == path):
                return
            self.last_plan = res
            self.plan_lbl.configure(text="\n".join(q for q in (
                f"✓ Surface plan: {res['path']}", f"{res['sheet']} sheet at 1:{res['scale']}: print it at 100 % ('actual size'), then check the "
                "scale bar with a ruler: it is 25 cm long.", ctx["contour_note"],
                "" if any(f["kind"] == "lease boundary" for f in ctx["features"]) else
                "⚠ No lease boundary is on it: mark the lease polygon as 'lease boundary' in step 6.",
                f"⚠ {res['names_left_out']} name(s) left out for space." if res["names_left_out"] else "", SheetFields.missing(sheet)) if q))
            self.plan_open.configure(state="normal")
            self.app.status.set(f"Surface plan written: {res['path']}")

        self.app._run(work, done, on_stop=lambda status, msg: self.plan_lbl.configure(
            text=f"Surface plan {status}: {(msg or '').splitlines()[0][:300] if msg else ''} — no file was left."))

    def run_ge(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        g = ss.georef()
        if g is None:
            messagebox.showerror("Image KMZ", "The image is not positioned: Google Earth needs its position (Survey "
                                 "image → Supply positioning).", parent=self)
            return
        from survey import ge_kmz
        detail = self.ge_detail.get().split()[0]
        info, pyr, proj_path = ss.read_info, ss.pyramid, ss.project.path
        pl = ge_kmz.plan(info, pyr, detail)
        if pl["refused"]:
            messagebox.showerror("Image KMZ", (
                f"At this detail, levels reduced ×{', ×'.join(map(str, pl['refused']))} would need the whole original "
                "decoded. Build the display overviews or make a fast copy (Survey image step) first."), parent=self)
            return
        sp = info.pixel_spacing_m()
        fin = f", finest pixel about {sp[0] * pl['finest_factor']:.3g} m" if sp else ""
        if not messagebox.askyesno("Image KMZ", (
                f"{pl['tiles']:,} tiles in {len(pl['levels'])} levels (finest: the image reduced ×{pl['finest_factor']}"
                f"{fin}), about {pl['bytes_estimate'] / 2 ** 20:,.0f} MB. Reads the image through "
                f"{', '.join(sorted(set(pl['sources'].values())))}. Continue?"), parent=self):
            return
        out = self.out_folder() / f"{ss.project.name}_image_{detail}_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey.store import Project
            proj = Project.open(proj_path)          # a connection owned by this worker thread
            try:
                return ge_kmz.build(proj, info, pyr, g, out, detail=detail,
                                    cancel=token.check if token is not None else None, progress=progress)
            finally:
                proj.close()

        def done(res):
            self.last_ge = dict(res, project=str(proj_path))
            self.ge_lbl.configure(text=(f"✓ Image KMZ: {res['path']}\n{res['tiles']:,} tiles, {res['bytes'] / 2 ** 20:,.1f} MB, "
                                        f"{res['features']} feature(s), {res['seconds']} s; read back OK."
                                        + (f" ⚠ {res['unreadable']} unreadable part(s) left transparent."
                                           if res["unreadable"] else "")))
            self.ge_open.configure(state="normal")
            self.app.status.set(f"Image KMZ written: {res['path']}")

        self.app._run(work, done, on_stop=lambda status, msg: self.ge_lbl.configure(
            text=f"Image KMZ {status}: {(msg or '').splitlines()[0][:200] if msg else ''} — no file was left."))

    def _open_ge(self):
        if self.last_ge:
            open_path(self.last_ge["path"], self)

    def _open_report(self):
        if self.last_report:
            open_path(self.last_report["html"], self)

    def _open_file(self):
        if self.ss.last_export:
            open_path(self.ss.last_export["path"], self)

    def refresh(self):
        ss = self.ss
        if not ss.active:
            self.info.configure(text="Add a survey image first.")
            self.where.configure(text="")
            self._refresh_plan()
            return
        self._refresh_plan()
        c = ss.project.counts()
        g = ss.georef()
        pos = (f"Positioning: {ss.positioning.origin} ({g.crs_label})" + (" — USER-SUPPLIED, not verified"
                                                                          if ss.positioning.user_supplied else "")
               if g else "⚠ NOT POSITIONED: " + (ss.source_state[1] if ss.source_state[0] == "georef-changed"
                                                 else ss.positioning.reason()))
        self.info.configure(text=f"To export: {c['accepted']} accepted feature(s). Not exported: {c['draft']} draft, "
                                 f"{c['rejected']} rejected.\n{pos}")
        self.where.configure(text=f"Output folder: {self.out_folder()}")
        if self.last_ge and self.last_ge.get("project") != str(ss.project.path):
            self.last_ge = None
            self.ge_open.configure(state="disabled")
        if self.last_report and self.last_report.get("project") != str(ss.project.path):
            self.last_report = None                 # another project's report is not offered here
            self.open_report.configure(state="disabled")
            self.report_lbl.configure(text="A printable summary report of this project's accepted features.")
        le = ss.last_export
        if le:
            rb = le["readback"]
            dxf = le["format"] == "dxf"
            diff = (f"{rb.get('max_error_crs_units', 0):.1e} units of {le.get('crs', 'the CRS')}" if dxf
                    else f"{rb.get('max_error_deg', 0):.1e}°")
            lines = [f"✓ Exported {le['exported']} feature(s): {le['path']}",
                     f"Read back from disk: {rb['checked']} checked, largest difference {diff}."]
            if dxf:
                lines.append(f"Layers: {', '.join(le.get('layers', []))}. Z = 0 (no heights). CRS {le.get('crs')} "
                             f"(also in {Path(le['prj']).name})." + (f" {le['crs_note']}" if le.get("crs_note") else ""))
            lines.append(f"Report: {le.get('report', '—')}")
            if le.get("gpkg"):
                lines.append(f"GeoPackage: {le['gpkg']}")
            if le.get("source_state") not in (None, "ok"):
                lines.append(f"⚠ Source image: {le.get('source_note')}")
            self.result.configure(text="\n".join(lines),
                                  bg="#eaf7f3", fg="#0b5f57")
        else:
            self.result.configure(text="No export in this session yet.", bg="#eef5f6", fg="#18333b")
        self.open_folder.configure(state="normal" if le else "disabled")
        self.open_file.configure(state="normal" if le else "disabled",
                                 text="Open the DXF" if (le and le["format"] == "dxf") else "Open in Google Earth")

    def primary(self):
        ss = self.ss
        if not ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        if not ss.georef():
            return "Supply positioning first", lambda: self.shell.show("survey")
        if not ss.project.counts()["accepted"]:
            return "Review features first", lambda: self.shell.show("survey_map")
        return f"Export {self.fmt.get().upper()}", self.run_export

    def run_export(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        proj_path = ss.project.path
        fmt, gpkg = self.fmt.get(), bool(self.gpkg.get())
        out = self.out_folder() / f"{ss.project.name}_reviewed_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey.export import export_gpkg, export_kml
            from survey.export_dxf import export_dxf
            from survey.store import Project
            proj = Project.open(proj_path)          # a connection owned by this worker thread
            try:
                token.check()
                if fmt == "dxf":
                    res = export_dxf(proj, out, cancel=token.check)
                else:
                    res = export_kml(proj, out, kmz=fmt == "kmz", cancel=token.check)
                if gpkg:
                    token.check()
                    res["gpkg"] = export_gpkg(proj, out)["path"]
                return dict(res)
            finally:
                proj.close()

        def done(res):
            ss.last_export = res
            self.app.last_output = res["path"]
            self.app.status.set(f"Survey export: {res['exported']} feature(s) → {res['path']} (read back OK)")
            self.shell.refresh()

        def stopped(status, msg):
            self.result.configure(text=f"Export {status}: {msg}. No file was left under the final name.",
                                  bg="#fff4e5", fg="#7a3d00")

        self.app._run(work, done, on_stop=stopped)
