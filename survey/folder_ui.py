"""The 'Folder → plans + KML' step: choose the folder of one lease, see what it gives, draw on its photo what stands there today, and
get the plan drawings, the Google Earth files and a summary. The lease line comes from the pillar list; pits, dumps and roads are suggested from the heights
(survey/suggest.py, survey/roads.py), all as drafts to accept. The plans are made by the separate program MinePlan Generator (survey/folderplan.py)."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from guided_ui import Page, open_path
from ui_layout import FlowRow
from survey import barrier as B
from survey import folderplan as F
from survey import roads as R
from survey import suggest as G
from survey.raster import SurveyError
from survey.ui import _scroll_body
from survey.yearplan_ui import number

STATUS = {"OK": "✓ found", "CHECK": "⚠ check", "MADE": "made by the tool", "NEEDED": "✗ missing", "OPTIONAL": "usual value"}
CLASSES = ("", "MAJOR", "MINOR")
YEARS = 5


class SurveyFolderPage(Page):
    title = "Folder → plans + KML"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        self.folder, self.found, self.result = "", None, None
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "Put everything of one lease in one folder: the drone height map (a .tif with DTM in its name), the photo (.tif with ORTHO in its name), the pillar list "
            "(Excel or CSV with PILLAR in its name and the columns Pillar, Latitude, Longitude), and, if you have them, the mining scheme as PDF and the old plan as DXF. "
            "From it come the surface plan, the year plans and their Google Earth files. All of them are drafts for a Qualified Person to check.")).pack(anchor="w", pady=(2, 8))
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Button(r, text="1  Choose the survey folder…", command=self.choose).pack(side="left")
        self.photo_btn = ttk.Button(r, text="2  Open its photo and suggest", command=self.open_photo, state="disabled")
        self.photo_btn.pack(side="left", padx=6)
        ttk.Button(r, text="Look again", command=self.look_again).pack(side="left")
        ttk.Button(r, text="Where is the plan maker…", command=self.locate).pack(side="left", padx=6)
        self.folder_lbl = ttk.Label(b, wraplength=860, justify="left")
        self.folder_lbl.pack(anchor="w", pady=(6, 4))
        self.needs = self._tree(b, (("item", "What", 220), ("status", "", 120), ("text", "In short", 500)), 7)

        k = ttk.LabelFrame(b, text="What is drawn on the photo", padding=8)
        k.pack(fill="x", pady=(10, 0))
        ttk.Label(k, wraplength=840, style="Muted.TLabel", text=(
            "Button 2 draws the lease line from the pillar list, and suggests pits, dumps and roads from the height map. They are drafts: look at each one on the photo, "
            "correct or delete what is wrong, and accept the rest. A road that is level with the ground beside it is not found: draw it yourself in Map & review, and the "
            "buildings too, and name them (Road 1, Office …). Only accepted shapes are used.")).pack(anchor="w")
        self.drafts = self._tree(k, (("name", "From the folder", 170), ("state", "", 90), ("text", "How it was found", 570)), 6, "extended")
        self.drafts.bind("<Double-1>", lambda _e: self.show_shape())
        self.drafts.bind("<<TreeviewSelect>>", lambda _e: self._draft_buttons())
        r = FlowRow(k)
        r.pack(fill="x", pady=(4, 0))
        self.draft_btns = [ttk.Button(r, text=t, command=c, state="disabled") for t, c in (
            ("Show it on the photo", self.show_shape), ("Accept the chosen", lambda: self.judge("accepted")), ("Reject the chosen", lambda: self.judge("rejected")))]
        self.again_btn = ttk.Button(r, text="Suggest again", command=self.suggest, state="disabled")
        self.small = tk.BooleanVar(value=False)
        for w in (*self.draft_btns, self.again_btn, ttk.Checkbutton(r, text="also the small and less clear ones", variable=self.small)):
            r.add(w)
        self.drawn_lbl = ttk.Label(k, wraplength=840, justify="left")
        self.drawn_lbl.pack(anchor="w", pady=(6, 0))
        r = ttk.Frame(k)
        r.pack(anchor="w", pady=(6, 0))
        self.use = tk.BooleanVar(value=True)
        ttk.Checkbutton(r, text="Use my pits and dumps instead of the guessed ones", variable=self.use).pack(side="left")
        ttk.Label(r, text="Width of roads drawn as a line (m)").pack(side="left", padx=(16, 4))
        self.width = tk.StringVar(value="6")
        ttk.Entry(r, textvariable=self.width, width=6).pack(side="left")

        k = ttk.LabelFrame(b, text="Figures of the mining scheme (only what the papers in the folder do not give)", padding=8)
        k.pack(fill="x", pady=(10, 0))
        g = ttk.Frame(k)
        g.pack(anchor="w")
        self.vars = {}
        for i, (key, label) in enumerate((*F.LEASE_FIELDS, *F.DESIGN_FIELDS)):
            v = self.vars[key] = tk.StringVar()
            ttk.Label(g, text=label).grid(row=i // 3, column=2 * (i % 3), sticky="w", padx=(0 if i % 3 == 0 else 12, 4), pady=2)
            w = ttk.Combobox(g, textvariable=v, values=CLASSES, state="readonly", width=14) if key == "mineral_class" else ttk.Entry(g, textvariable=v, width=17)
            w.grid(row=i // 3, column=2 * (i % 3) + 1, sticky="w")
        g = ttk.Frame(k)
        g.pack(anchor="w", pady=(8, 0))
        for j, t in enumerate(("Year", *(label for _k, label in F.YEAR_FIELDS))):
            ttk.Label(g, text=t).grid(row=0, column=j, sticky="w", padx=(0, 8))
        self.years = []
        for i in range(YEARS):
            ttk.Label(g, text=str(i + 1)).grid(row=i + 1, column=0, sticky="w")
            row = {key: tk.StringVar() for key, _label in F.YEAR_FIELDS}
            for j, v in enumerate(row.values()):
                ttk.Entry(g, textvariable=v, width=14).grid(row=i + 1, column=j + 1, sticky="w", padx=(0, 8), pady=1)
            self.years.append(row)
        ttk.Label(k, style="Muted.TLabel", wraplength=840, text=(
            "No yearly production, no year plans: nothing is made up. Then only the surface plan is made. Geology, financial rates and other figures are typed in the plan "
            "maker's own window; afterwards press Look again.")).pack(anchor="w", pady=(4, 4))
        ttk.Button(k, text="Open the plan maker's own window", command=self.open_maker).pack(anchor="w")

        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(12, 4))
        self.plans = self._tree(b, (("title", "Plan", 330), ("legends", "Legends drawn", 110), ("state", "Google Earth file", 400)), 8)
        r = FlowRow(b)
        r.pack(fill="x", pady=(4, 0))
        self.after = [ttk.Button(r, text=t, command=c, state="disabled") for t, c in (
            ("Show the chosen plan on the photo", self.show_on_photo), ("Open it in Google Earth", self.open_kml), ("Open its DXF", self.open_dxf),
            ("All plans in one file", self.open_together), ("Summary (Word)", self.open_summary), ("Open the folder", self.open_out))]
        for w in self.after:
            r.add(w)
        self.todo = ttk.Label(b, wraplength=860, justify="left")
        self.todo.pack(anchor="w", pady=(8, 0))

        k = ttk.LabelFrame(b, text="7.5 m barrier for Google Earth files you already have", padding=8)
        k.pack(fill="x", pady=(12, 0))
        ttk.Label(k, wraplength=840, style="Muted.TLabel", text=(
            "Files made above get it by themselves. For older ones choose the KML or KMZ files: where a plan has no barrier, the line is worked out 7.5 m inside its lease "
            "boundary. Your files stay as they are; those that needed it are written as copies into a new folder beside them.")).pack(anchor="w")
        r = FlowRow(k)
        r.pack(fill="x", pady=(4, 0))
        self.barrier_out = ""
        r.add(ttk.Button(r, text="Choose KML or KMZ files…", command=self.add_barrier))
        self.barrier_btn = ttk.Button(r, text="Open the folder with the copies", command=lambda: open_path(self.barrier_out, self), state="disabled")
        r.add(self.barrier_btn)
        self.barrier_lbl = ttk.Label(k, wraplength=840, justify="left")
        self.barrier_lbl.pack(anchor="w", pady=(6, 0))

    @staticmethod
    def _tree(master, cols, height, mode="browse"):
        t = ttk.Treeview(master, columns=[c for c, _t, _w in cols], show="headings", height=height, selectmode=mode)
        for c, text, w in cols:
            t.heading(c, text=text)
            t.column(c, width=w, stretch=c in ("text", "state"))
        t.pack(fill="x")
        return t

    def _error(self, text):
        messagebox.showerror(self.title, str(text), parent=self)

    def _stop(self, _status, _msg):
        self.refresh()                                              # the app itself has said why

    def _idle(self):
        return not self.app.busy

    # ------------------------------------------------------------------ the folder
    def locate(self):
        if not self._idle():
            return
        path = filedialog.askdirectory(parent=self, title="The folder of MinePlan Generator (it holds app.py and the folder core)")
        if not path:
            return
        try:
            F.remember(path)
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set("The plan maker was found.")
        self.refresh()

    def open_maker(self):
        try:
            F.open_window()
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set("The plan maker's own window is starting. Choose the same folder there.")

    def look_again(self):
        if not self.folder:
            self.choose()
        elif self._idle() and self._keep():
            self.look(self.folder)

    def choose(self):
        if not self._idle():
            return
        try:
            F.engine()
        except Exception as exc:
            self._error(exc)
            return
        path = filedialog.askdirectory(parent=self, title="Choose the folder of one lease")
        if path:
            self.look(path)

    def look(self, path):
        """See what the folder gives (nothing is made yet)."""
        def done(found):
            if str(path) != self.folder:
                self.result = None
            self.folder, self.found = str(path), found
            self._fill(F.typed_values(path))
            self.app.status.set(f"{Path(path).name}: " + ("the lease and the heights are there." if self._ready() else "something is still missing, see the list."))
            self.shell.refresh()
        self.app._run(lambda token, log, progress: F.check(path, token, progress, log), done, on_stop=self._stop)

    def _ready(self):
        return bool(self.found and self.found["dtm"] and (self.found["pillars"] >= 3 or self.found["drawing"]))

    def _fill(self, d):
        for part, fields in (("lease", F.LEASE_FIELDS), ("design", F.DESIGN_FIELDS)):
            for k, _label in fields:
                self.vars[k].set(str((d.get(part) or {}).get(k, "")))
        years = d.get("years") or []
        for i, row in enumerate(self.years):
            for k, v in row.items():
                v.set(str(years[i].get(k, "")) if i < len(years) and isinstance(years[i], dict) else "")
        self.kept = self._typed()

    def _typed(self):
        return {k: v.get() for k, v in self.vars.items()}, [{k: v.get() for k, v in row.items()} for row in self.years]

    def _keep(self):
        """Save the figures that were changed here; False (and the reason on the screen) when one of them cannot be used."""
        fields, years = self._typed()
        new = {k: v for k, v in fields.items() if v != self.kept[0][k]}
        try:
            if new or years != self.kept[1]:
                self._fill(F.save_values(self.folder, new, new, years if years != self.kept[1] else None))
        except Exception as exc:
            self._error(exc)
            return False
        return True

    def open_photo(self):
        """Open the folder's photo, draw the lease line, and the first time suggest the pits, dumps and roads."""
        if not (self._idle() and self.found and self.found["ortho"]):
            return
        self.shell.open_survey_image(self.found["ortho"])
        ss = self.ss
        if not ss.active or Path(ss.info.path) != Path(self.found["ortho"]).resolve():
            return
        if ss.georef() is None:
            self.app.status.set("The photo has no position of its own: give it one here, then come back for the lease line and the suggestions.")
            return
        said = ""
        if self.found["pillar_rows"]:
            try:
                said = G.add_lease(ss, self.found["pillar_rows"], self.found["pillar_file"] or "of the folder's papers")
            except Exception as exc:
                self._error(exc)
        if self.found["dtm"] and not ss.project.get("suggested"):
            self.suggest(said)
        else:
            self.app.status.set(said or "The photo is open.")
            self.shell.refresh()

    # ------------------------------------------------------------------ suggestions
    def _lease(self):
        """The lease in longitude and latitude, or None when the folder gives no line."""
        try:
            return G.lease_polygon(self.found["pillar_rows"])
        except Exception:
            return None

    def suggest(self, said=""):
        """Outline pits, dumps and roads from the folder's height map and keep them as drafts on the open photo."""
        ss = self.ss
        if not (self._idle() and self.found and self.found["dtm"] and ss.active and ss.georef() is not None):
            return
        path, lease, small, project = self.found["dtm"], self._lease(), self.small.get(), ss.project.path

        def work(token, log, progress):
            import numpy as np
            import shapely
            from pyproj import Transformer
            from survey import terrain
            progress(0.1, "Reading the height map…")
            dem = terrain.inspect_dem(path, "DSM" if "dsm" in Path(path).name.lower() else "DTM")
            token.check()
            area = None
            if lease is not None:
                t = Transformer.from_crs(4326, dem.crs_wkt, always_xy=True)
                area = shapely.transform(lease, lambda c: np.column_stack(t.transform(c[:, 0], c[:, 1])))
            progress(0.3, "Looking for pits and dumps…")
            found, info = G.find(dem, area, small=small, check=token.check)
            progress(0.5, "Looking for roads…")
            try:
                roads, more = R.find(dem, area, pits=[q.geom for q in found if q.kind == "pit"], small=small, check=token.check)
                return dem, found, info, roads, f"{more['left_out']} lines were not clear enough for a road." if more["left_out"] and not roads else ""
            except SurveyError as exc:                                              # the pits and dumps are good without them
                return dem, found, info, None, str(exc)

        def done(res):
            dem, found, info, roads, more = res
            if not (ss.active and ss.project.path == project):
                return
            n = G.add_found(ss, found, dem, roads)
            got = [f"{n[k]} {k}{'' if n[k] == 1 else 's'}" for k in ("pit", "dump", "road") if n.get(k)]
            got = " and ".join(t for t in (", ".join(got[:-1]), *got[-1:]) if t)
            text = " ".join(t for t in (
                said, f"{got} suggested as drafts: check them on the photo." if got else "Nothing new was found in the heights.",
                f"{n['there']} already drawn." if n["there"] else "", f"{n['outside']} not on this photo." if n["outside"] else "",
                f"{info['left_out']} small ones left out." if info["left_out"] else "", more) if t)
            self.shell.show("survey" if ss.pixels_available and ss.needs_overviews else "survey_map")
            self.app.status.set(text)
        self.app._run(work, done, on_stop=self._stop)

    def _from_folder(self):
        return [f for f in self.ss.project.features() if f.origin.startswith((G.ORIGIN, G.PILLARS))] if self.ss.active else []

    def show_shape(self):
        s = self.drafts.selection()
        if s and self.ss.active:
            self.shell.show("survey_map")
            mp = self.shell.pages["survey_map"]
            mp.select(s[0])
            mp.zoom_to()

    def judge(self, status):
        """Accept or reject every chosen shape, as one step that can be undone."""
        if not (self._idle() and self.ss.active):
            return
        p = self.ss.project
        try:
            with p.group(f"mark {len(self.drafts.selection())} shapes {status}"):
                for uid in self.drafts.selection():
                    if p.feature(uid).status != status:
                        p.set_status(uid, status)
        except Exception as exc:
            self._error(exc)
        self.shell.refresh()

    def _draft_buttons(self):
        for w in self.draft_btns:
            w.configure(state="normal" if self.drafts.selection() else "disabled")

    # ------------------------------------------------------------------ making
    def _shapes(self):
        w = number(self.width, "Width of roads")
        if w is not None and not 0 < w <= 100:
            raise ValueError("The width of roads must be more than 0 and at most 100 m.")
        return F.drawn(self.ss, w)

    def make(self):
        if not self._idle() or not self.folder:
            return
        try:
            shapes, _left = self._shapes()
        except Exception as exc:
            self._error(exc)
            return
        if not self._keep():
            return
        folder, use = self.folder, self.use.get()

        def done(res):
            self.result = dict(res, folder=folder)
            made = sum(1 for p in res["plans"] if p["kml"])
            self.app.status.set(f"{len(res['plans'])} plans and {made} Google Earth files are in {res['out']}")
            self.shell.refresh()
        self.app._run(lambda token, log, progress: F.make(folder, shapes, use, token, progress, log), done, on_stop=self._stop)

    def add_barrier(self):
        """The 7.5 m barrier for files that were made before: copies, never the files themselves."""
        if not self._idle():
            return
        paths = filedialog.askopenfilenames(parent=self, title="Google Earth files that may lack the 7.5 m barrier", filetypes=[("Google Earth files", "*.kml *.kmz")])
        if not paths:
            return
        out = B.new_folder(paths)

        def done(rows):
            self.barrier_out = str(out) if any(r["out"] for r in rows) else ""
            self.barrier_btn.configure(state="normal" if self.barrier_out else "disabled")
            self.barrier_lbl.configure(text="\n".join([*B.in_words(rows), *([f"The copies are in {out}. DRAFT: a Qualified Person must check the line."] if self.barrier_out else [])]))
            self.app.status.set("The barrier was added to the copies." if self.barrier_out else "No file was written, see below the buttons.")
        self.app._run(lambda token, log, progress: B.add_to_files(paths, out, token, progress), done, on_stop=self._stop)

    # ------------------------------------------------------------------ what was made
    def _chosen(self):
        plans = (self.result or {}).get("plans") or []
        s = self.plans.selection()
        return plans[int(s[0])] if s and int(s[0]) < len(plans) else plans[0] if plans else None

    def open_kml(self):
        p = self._chosen()
        if p and p["kml"]:
            open_path(p["kml"], self)

    def open_dxf(self):
        p = self._chosen()
        if p:
            open_path(p["dxf"], self)

    def open_together(self):
        if self.result and self.result["together"]:
            open_path(self.result["together"], self)

    def open_summary(self):
        if self.result and self.result["summary"]:
            open_path(self.result["summary"], self)

    def open_out(self):
        if self.result:
            open_path(self.result["out"], self)

    def show_on_photo(self):
        """The chosen plan as a layer over the photo that is open in Map & review."""
        p = self._chosen()
        if not self._idle() or not (p and p["kml"]):
            return
        if not self.ss.active or self.ss.georef() is None:
            self._error("Open the photo of this folder first (button 2).")
            return
        ss, project = self.ss, self.ss.project.path

        def work(token, log, progress):
            from survey import overlay
            return overlay.read_file(p["kml"])

        def done(rec):
            if not (ss.active and ss.project.path == project):
                return
            try:
                ss.add_overlay_record(rec)
            except Exception as exc:
                self._error(exc)
                return
            self.app.status.set(f"{p['title'].title()} lies on the photo as a layer.")
            self.shell.show("survey_map")
        self.app._run(work, done, on_stop=self._stop)

    # ------------------------------------------------------------------ display
    def mark(self):
        return "" if not self.result else "✓"

    def refresh(self):
        f = self.found
        self.photo_btn.configure(state="normal" if f and f["ortho"] else "disabled")
        self.needs.delete(*self.needs.get_children())
        if f is None:
            try:
                F.engine()
                self.folder_lbl.configure(text="No folder chosen yet.")
            except Exception as exc:
                self.folder_lbl.configure(text=f"⚠ {exc}")
        else:
            self.folder_lbl.configure(text="\n".join([self.folder, *("⚠ " + t for t in f["notes"])]))
            for q in f["needs"]:
                self.needs.insert("", "end", values=(q["item"], STATUS.get(q["status"], q["status"]), q["short"] or q["detail"]))
        try:
            shapes, left = self._shapes()
        except Exception:
            shapes, left = F.drawn(self.ss)
        rows = {}
        for q in shapes:
            rows.setdefault(q["row"], []).append(q["name"] or "no name")
        few = lambda names: ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        mine = self._from_folder()
        chosen = self.drafts.selection()
        self.drafts.delete(*self.drafts.get_children())
        for q in mine:
            self.drafts.insert("", "end", iid=q.uid, values=(q.name, q.status, q.note))
        self.drafts.selection_set([u for u in chosen if self.drafts.exists(u)])
        self._draft_buttons()
        self.again_btn.configure(state="normal" if f and f["dtm"] and self.ss.active and self.ss.georef() is not None else "disabled")
        wait = [q.name for q in mine if q.status == "draft" and q.origin.startswith(G.ORIGIN)]
        self.drawn_lbl.configure(text="\n".join(
            ([f"⚠ Still drafts, so not used: {few(wait)}"] if wait else [])
            + [f"{row}: {len(names)} ({few(names)})" for row, names in sorted(rows.items())]
            + ([f"Not used, because the name or category does not say what it is today: {few(left)}"] if left else [])
            or ["Nothing is drawn and accepted on an open photo yet."]))
        self._refresh_result()

    def _refresh_result(self):
        r = self.result
        self.plans.delete(*self.plans.get_children())
        for i, w in enumerate(self.after):
            ok = bool(r) and (i not in (3, 4) or bool(r[("together", "summary")[i - 3]]))
            w.configure(state="normal" if ok else "disabled")
        if r is None:
            self.head.configure(text="Nothing made yet.", bg="#eef5f6", fg="#18333b")
            self.todo.configure(text="")
            return
        for i, p in enumerate(r["plans"]):
            state = (f"✗ {p['error'] or 'not made'}" if not p["kml"] else
                     "✓ made" + ("; 7.5 m barrier added" if p.get("barrier") == "added" else "") + (f"; nothing drawn for: {', '.join(p['missing'])}" if p["missing"] else ""))
            self.plans.insert("", "end", iid=str(i), values=(p["title"].title(), p["legends"], state))
        bad = [p for p in r["plans"] if not p["kml"]]
        self.head.configure(bg="#fff4e5" if bad or r["notes"] else "#eef5f6", fg="#7a3d00" if bad or r["notes"] else "#18333b", text="\n".join([
            f"DRAFT: {len(r['plans'])} plans, {len(r['plans']) - len(bad)} Google Earth files. A Qualified Person must check them.",
            "From the photo: " + ", ".join(r["used"]) if r["used"] else "The pits and dumps were guessed from the heights or taken from the old plan: compare them with the photo.",
            *(["Drawn too far from this lease, not used: " + ", ".join(r["away"])] if r["away"] else []), *r["notes"]]))
        self.todo.configure(text="\n".join(["Left to do:", *("• " + t for t in r["todo"])]) if r["todo"] else "")

    def primary(self):
        if not self.found:
            return "Choose the survey folder…", self.choose
        if not self._ready():
            return "Look at the folder again", self.look_again
        return "Make the plans and KML files", self.make
