"""The 'Heights & volumes' step: choose a measured elevation file (DSM or DTM), measure heaps and pits, work out a cut
with the cover kept apart from the mineral, and save height profiles. The reading runs on the app's worker."""
from __future__ import annotations

import csv
import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from guided_ui import Page, open_path
from survey.accuracy import line as accuracy_line
from survey.drawings import SCALES
from survey.section_view import SectionView
from survey.terrain import BASES
from survey.ui import SheetFields, _scroll_body


def _m3(v):
    return "—" if v is None else f"{v:,.0f} m³"


def _t(v):
    return "—" if v is None else f"{v:,.0f} t"


def headline(rec):
    r = rec["result"]
    if rec["what"] == "volume":
        base = f"RL {r['level']:g}" if r["base"] == "level" else r["base"]
        return f"{_m3(r['above_m3'])} above, {_m3(r['below_m3'])} below ({base})"
    if rec["what"] == "cut":
        return f"mineral {_m3(r['mineral_ground_m3'])}, cover {_m3(r['cover_m3'])} to RL {r['floor_rl']:g}"
    return f"{r['length_m']:,.1f} m long, RL {r['min_rl']:.2f} to {r['max_rl']:.2f}"


def details(rec):
    """The whole result in plain lines."""
    r = rec["result"]
    out = [f"{rec['name']}: {headline(rec)}"]
    if rec["what"] == "volume":
        out.append(f"Area {r['area_m2']:,.0f} m²; levels RL {r['min_rl']:.2f} to {r['max_rl']:.2f}; net {r['net_m3']:,.0f} m³.")
        if r["other_base"]:
            o = r["other_base"]
            out.append(f"With the {o['base']} instead: {_m3(o['above_m3'])} above, {_m3(o['below_m3'])} below.")
    elif rec["what"] == "cut":
        out.append(f"Dug in all {_m3(r['total_m3'])}: cover {_m3(r['cover_m3'])} ({r['cover_m']:g} m thick) and mineral ground "
                   f"{_m3(r['mineral_ground_m3'])}; deepest {r['max_depth_m']:.1f} m.")
        out.append(f"ROM {_t(r['rom_t'])}; saleable {_t(r['saleable_t'])}; dump room needed {_m3(r['dump_room_m3'])}.")
        if r["if_cover_ignored_t"] is not None and r["cover_m3"] > 0:
            out.append(f"Counting the cover as mineral would have claimed {_t(r['if_cover_ignored_t'])} saleable: "
                       f"{r['if_cover_ignored_t'] - r['saleable_t']:,.0f} t too much.")
    elif rec["what"] == "section":
        out.append(f"Sheet {r['sheet']} at 1:{r['scale']}. Crosses {r['crossings']} accepted feature(s).")
        out += [f"{c['name']}: on this section, cover {c['cover_m2']:,.1f} m² and mineral ground {c['mineral_m2']:,.1f} m² to RL "
                f"{c['floor_rl']:g}." for c in r["cuts"]]
        if r.get("years"):
            out.append("Dug on this section (m² cover / m² mineral): " + ", ".join(
                f"{y['year']} {y['cover_m2']:,.0f} / {y['mineral_m2']:,.0f}" for y in r["years"]) + ".")
            back = [y for y in r["years"] if y.get("fill_m2")]
            if back:
                out.append("Filled back on this section (m²): " + ", ".join(f"{y['year']} {y['fill_m2']:,.0f}" for y in back) + ".")
            back = [y for y in r["years"] if y.get("dump_m2")]
            if back:
                out.append("Put on the dump on this section (m²): " + ", ".join(f"{y['year']} {y['dump_m2']:,.0f}" for y in back) + ".")
        out.append(f"Saved: {r['pdf']} and .dxf")
    if "m3_per_10cm" in r:
        out.append(f"If the ground surface is 10 cm out against the {'floor' if rec['what'] == 'cut' else 'base'}, this moves "
                   f"by about {r['m3_per_10cm']:,.0f} m³.")
    if r.get("csv"):
        out.append(f"Saved: {r['csv']}")
    if r.get("missing_points"):
        out.append(f"No height data at {r['missing_points']} point(s) along the line.")
    out += ["⚠ " + w for w in r.get("warnings", [])]
    if not rec["datum"]:
        out.append("⚠ The height reference of this file was not stated: do not mix these levels with levels from elsewhere.")
    if rec.get("stale"):
        out.append(f"⚠ OUT OF DATE ({rec['stale']}): measure it again.")
    return out


class SurveyTerrainPage(Page):
    title = "Heights & volumes"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "Heights come only from a measured elevation file made from the same drone survey: a DSM (top of everything) or a "
            "DTM (bare ground) GeoTIFF. They are never guessed from the photo. A DSM includes trees, vehicles and "
            "sheds. Only accepted features are measured.")).pack(anchor="w", pady=(2, 8))
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Button(r, text="Choose elevation file…", command=self.choose).pack(side="left")
        ttk.Label(r, text="It is a").pack(side="left", padx=(10, 4))
        self.kind = tk.StringVar(value="DSM")
        ttk.Combobox(r, textvariable=self.kind, values=("DSM", "DTM", "unknown"), state="readonly", width=9).pack(side="left")
        ttk.Label(r, text="Height reference").pack(side="left", padx=(10, 4))
        self.datum = tk.StringVar()
        ttk.Entry(r, textvariable=self.datum, width=24).pack(side="left")
        self.dem_lbl = ttk.Label(b, wraplength=860, justify="left")
        self.dem_lbl.pack(anchor="w", pady=(6, 8))

        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(2, 0))
        ttk.Label(r, text="Feature").pack(side="left")
        self.feature = tk.StringVar()
        self.feature_box = ttk.Combobox(r, textvariable=self.feature, state="readonly", width=52)
        self.feature_box.pack(side="left", padx=6)
        self._uids = {}

        v = ttk.LabelFrame(b, text="Volume of a heap or a pit", padding=8)
        v.pack(fill="x", pady=(10, 0))
        ttk.Label(v, text="Measured from").pack(side="left")
        self.base = tk.StringVar(value="edge surface")
        ttk.Combobox(v, textvariable=self.base, values=BASES, state="readonly", width=13).pack(side="left", padx=6)
        ttk.Label(v, text="Base RL (for 'level')").pack(side="left", padx=(8, 4))
        self.level = tk.StringVar()
        ttk.Entry(v, textvariable=self.level, width=9).pack(side="left")
        ttk.Button(v, text="Measure volume", command=self.run_volume).pack(side="left", padx=10)
        ttk.Button(v, text="Save height profile (line)", command=self.run_profile).pack(side="left")

        c = ttk.LabelFrame(b, text="Dig down to a floor, with soil and mineral kept apart", padding=8)
        c.pack(fill="x", pady=(10, 0))
        self.cut_vars = {}
        g = ttk.Frame(c)
        g.pack(anchor="w")
        for i, (k, t) in enumerate((("floor_rl", "Floor RL (m)"), ("cover_m", "Cover thickness (m, 0 = none)"),
                                    ("density", "Density (t/m³)"), ("recovery_pct", "Recovery (%)"),
                                    ("swell", "Swell factor"))):
            self.cut_vars[k] = tk.StringVar()
            ttk.Label(g, text=t).grid(row=i // 3, column=2 * (i % 3), sticky="w", padx=(0, 4), pady=2)
            ttk.Entry(g, textvariable=self.cut_vars[k], width=9).grid(row=i // 3, column=2 * (i % 3) + 1, padx=(0, 14))
        self.use_worked = tk.BooleanVar(value=True)
        ttk.Checkbutton(c, variable=self.use_worked, text=(
            "The cover is already gone inside other accepted 'disturbed / excavated ground' polygons")).pack(anchor="w", pady=(4, 0))
        ttk.Button(c, text="Work out the cut", command=self.run_cut).pack(anchor="w", pady=(6, 0))

        k = ttk.LabelFrame(b, text="Contours", padding=8)
        k.pack(fill="x", pady=(10, 0))
        r = ttk.Frame(k)
        r.pack(anchor="w")
        ttk.Label(r, text="One line every (m)").pack(side="left")
        self.interval = tk.StringVar(value="1")
        ttk.Combobox(r, textvariable=self.interval, values=("0.5", "1", "2", "5", "10"), width=6).pack(side="left", padx=6)
        ttk.Label(r, text="smooth the ground by (m)").pack(side="left", padx=(8, 4))
        self.smooth = tk.StringVar(value="0.5")
        ttk.Entry(r, textvariable=self.smooth, width=6).pack(side="left")
        self.where = tk.StringVar(value="image")
        ttk.Radiobutton(r, text="whole image", value="image", variable=self.where).pack(side="left", padx=(14, 4))
        ttk.Radiobutton(r, text="inside the chosen polygon", value="polygon", variable=self.where).pack(side="left")
        r = ttk.Frame(k)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Draw contours on the map", command=self.run_contours).pack(side="left")
        self.con_files = tk.BooleanVar(value=True)
        ttk.Checkbutton(r, text="also save DXF and KMZ", variable=self.con_files).pack(side="left", padx=10)
        self.con_lbl = ttk.Label(k, wraplength=830, justify="left", style="Muted.TLabel", text=(
            "They appear as an overlay layer; hide or remove them under Survey image → Overlay layers."))
        self.con_lbl.pack(anchor="w", pady=(4, 0))

        k = ttk.LabelFrame(b, text="Section drawing (along the chosen line)", padding=8)
        k.pack(fill="x", pady=(10, 0))
        self.view = SectionView(k)
        self.view.pack(fill="x")
        self.view.show(None)
        self.sheet_fields = SheetFields(k, self.ss)
        self.sheet_fields.pack(anchor="w", pady=(6, 0))
        self.sheet_vars = self.sheet_fields.vars
        r = ttk.Frame(k)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Label(r, text="Scale").pack(side="left")
        self.scale = tk.StringVar(value="automatic")
        ttk.Combobox(r, textvariable=self.scale, values=("automatic", *(f"1:{v}" for v in SCALES)), state="readonly",
                     width=11).pack(side="left", padx=6)
        ttk.Button(r, text="Draw section (PDF and DXF)", command=self.run_section).pack(side="left", padx=6)
        self.with_plan = tk.BooleanVar(value=True)
        ttk.Checkbutton(r, text="with the years of step 7", variable=self.with_plan).pack(side="left", padx=6)
        self.sections, self._proj = {}, None        # drawn in this session: result id → section

        self.tree = ttk.Treeview(b, columns=("when", "name", "result", "state"), show="headings", height=6, selectmode="browse")
        for k, t, w in (("when", "When", 120), ("name", "Feature", 160), ("result", "Result", 430), ("state", "State", 140)):
            self.tree.heading(k, text=t)
            self.tree.column(k, width=w, stretch=k == "result")
        self.tree.pack(fill="x", pady=(12, 4))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show())
        self.out = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.out.pack(fill="x")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Save results as CSV", command=self.save_csv).pack(side="left")
        ttk.Button(r, text="Open folder", command=lambda: self.ss.active and open_path(self._folder(), self)).pack(side="left", padx=6)
        self._sig = None

    # ------------------------------------------------------------------ helpers
    def _folder(self):
        p = self.ss.project.folder / "heights"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _error(self, text):
        messagebox.showerror("Heights & volumes", str(text), parent=self)

    def _number(self, var, name, needed=False):
        t = var.get().strip().replace(" ", "")
        if not t:
            if needed:
                raise ValueError(f"Enter the {name}.")
            return None
        try:
            return float(t)
        except ValueError:
            raise ValueError(f"{name}: '{var.get()}' is not a number (use a dot for decimals).") from None

    def _ready(self, kind):
        """(uid, DemInfo, geometry) of the chosen feature, or None after saying what is missing."""
        if self.app.busy or not self.ss.active:
            return None
        try:
            info = self.ss.dem()
            if info is None:
                raise ValueError("Choose the elevation file (DSM or DTM) first.")
            uid = self._uids.get(self.feature.get())
            if uid is None or self.ss.project.feature(uid).kind != kind:
                raise ValueError(f"Choose an accepted {kind} in the Feature list. Draw and accept one in Map & review if there "
                                 "is none.")
            return uid, info, self.ss.on_dem(uid, info)
        except Exception as exc:
            self._error(exc)
            return None

    def _run(self, uid, what, info, fn, text, after=None):
        ss, path = self.ss, self.ss.project.path

        def work(token, log, progress):
            progress(0.2, text)
            return fn()

        def done(result):
            if ss.active and ss.project.path == path:
                rec = ss.add_terrain_result(uid, what, result, info)
                if after:
                    after(rec)
                self.shell.refresh()
                self.tree.selection_set(rec["id"])
                self._show()
                self.app.status.set(f"{rec['name']}: {headline(rec)}")
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    # ------------------------------------------------------------------ actions
    def choose(self):
        if self.app.busy or not self.ss.active:
            return
        path = filedialog.askopenfilename(parent=self, title="Choose the DSM or DTM GeoTIFF",
                                          filetypes=[("GeoTIFF", "*.tif *.tiff"), ("All files", "*.*")])
        if not path:
            return
        from survey.terrain import inspect_dem
        try:
            info = inspect_dem(path, self.kind.get(), self.datum.get())
            share = self.ss.set_dem(info)
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"{info.name}: covers {share * 100:.0f} % of the image.")
        self.shell.refresh()

    def run_volume(self):
        got = self._ready("polygon")
        if not got:
            return
        uid, info, geom = got
        base = self.base.get()
        try:
            level = self._number(self.level, "base RL", needed=True) if base == "level" else None
        except ValueError as exc:
            self._error(exc)
            return
        from survey import terrain
        self._run(uid, "volume", info, lambda: terrain.volume(info, geom, base, level), "Heights: measuring the volume…")

    def run_cut(self):
        got = self._ready("polygon")
        if not got:
            return
        uid, info, geom = got
        try:
            v = {k: self._number(var, k.replace("_", " "), needed=k in ("floor_rl", "cover_m"))
                 for k, var in self.cut_vars.items()}
            skip_cover = self.use_worked.get()
            worked = self.ss.worked_ground(uid, info) if skip_cover else []
        except Exception as exc:
            self._error(exc)
            return
        from survey import terrain
        self._run(uid, "cut", info, lambda: dict(
            terrain.cut(info, geom, worked=worked, **v), worked_used=bool(skip_cover)), "Heights: working out the cut…")

    def run_profile(self):
        got = self._ready("line")
        if not got:
            return
        uid, info, geom = got
        out = self._folder() / f"profile_{uid}_{time.strftime('%Y%m%d-%H%M%S')}.csv"

        def fn():
            from survey import terrain
            p = terrain.profile(info, geom)
            _write_csv(out, ["chainage_m", "rl_m"], zip(p.pop("chainage_m"), p.pop("rl")))
            return dict(p, csv=str(out))
        self._run(uid, "profile", info, fn, "Heights: reading the profile…")

    def run_contours(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        try:
            interval, smooth = self._number(self.interval, "distance between contours", needed=True), self._number(self.smooth, "Smoothing")
            if self.where.get() == "polygon":
                got = self._ready("polygon")
                if not got:
                    return
                _uid, info, area = got
            else:
                info = ss.dem()
                if info is None:
                    raise ValueError("Choose the elevation file (DSM or DTM) first.")
                from shapely.geometry import box
                area = ss._to_dem(box(0, 0, ss.info.width, ss.info.height), info)
        except Exception as exc:
            self._error(exc)
            return
        files, path = self.con_files.get(), ss.project.path
        out = self._folder() / f"contours_{interval:g}m_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey import contours, drawings
            size = area.area / (info.cell[0] * info.cell[1])
            progress(0.2, "Contours: reading the ground…" + (" This is a large area: it can take some minutes." if size > 2e8 else ""))
            c = contours.contours(info, area, interval, smooth_m=smooth or 0.0)
            rec = contours.overlay_record(c, info, area)
            token.check()
            saved = []
            if files:
                progress(0.7, "Contours: writing DXF and KMZ…")
                saved = [drawings.contours_dxf(c, info, out), drawings.contours_kmz(c, info, out)]
            return c, rec, saved

        def done(res):
            c, rec, saved = res
            if not (ss.active and ss.project.path == path):
                return
            note = ""
            try:
                ss.add_overlay_record(rec)
            except Exception as exc:                       # the same contours are already a layer
                note = f" {exc}"
            fit = f" 95 % of the drawn line lies within {c['fit_p95_m']:.2f} m of the measured ground." if c["fit_p95_m"] is not None else ""
            self.con_lbl.configure(text="\n".join(
                [f"✓ {len(c['lines']):,} contour lines every {interval:g} m, RL {c['min_rl']:.1f} to {c['max_rl']:.1f}.{fit}{note}"]
                + ([f"{c['left_out']:,} loop(s) smaller than 10 m² left out."] if c["left_out"] else [])
                + ["⚠ " + w for w in c["warnings"]]
                + (["⚠ This is a DSM: over trees, sheds and vehicles the lines follow their tops, not the ground."]
                   if info.kind != "DTM" else [])
                + ([f"Saved: {saved[0]} and .kmz"] if saved else [])))
            self.app.status.set(f"Contours drawn: {len(c['lines']):,} lines. See Map & review.")
            self.shell.refresh()
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def run_section(self):
        got = self._ready("line")
        if not got:
            return
        uid, info, _line = got
        ss = self.ss
        try:
            sheet = self.sheet_fields.save()
            years = self.shell.pages["survey_plan"].source() if self.with_plan.get() else None
            line, feats, cuts, plan = ss.section_inputs(uid, info, without=(years.rec["pit"],) if years else ())
        except Exception as exc:
            self._error(exc)
            return
        name = ss.project.feature(uid).name
        scale = None if self.scale.get() == "automatic" else int(self.scale.get()[2:])
        out = self._folder() / f"section_{uid}_{time.strftime('%Y%m%d-%H%M%S')}"
        drawn = {}

        def fn():
            from survey import contours, drawings, yearplan
            made = years() if years else None
            s = contours.section(info, line, name, feats, cuts,
                                 (lambda *a: yearplan.section_years(made["plan"], *a)) if made else None)
            pdf, sheets = drawings.sections_pdf([s], info, out, sheet, plan, scale)
            drawings.sections_dxf([s], info, out)
            drawn["s"] = s
            return dict(sheets[0], length_m=s["length_m"], min_rl=s["min_rl"], max_rl=s["max_rl"], pdf=str(pdf),
                        crossings=len(s["crossings"]), warnings=s["warnings"],
                        plan_when=years.rec["when"] if s["years"] else None,
                        years=[{k: y[k] for k in ("year", "cover_m2", "mineral_m2", "fill_m2", "dump_m2")} for y in s["years"]],
                        cuts=[{k: c[k] for k in ("name", "cover_m2", "mineral_m2", "floor_rl")} for c in s["cuts"]])
        self._run(uid, "section", info, fn, "Section: reading the ground and drawing the sheet…",
                  after=lambda rec: self.sections.__setitem__(rec["id"], drawn["s"]))

    def save_csv(self):
        rows = self.ss.terrain_results()
        if not rows:
            messagebox.showinfo("Heights & volumes", "There are no results to save yet.", parent=self)
            return
        out = self._folder() / f"results_{time.strftime('%Y%m%d-%H%M%S')}.csv"
        keys = ["base", "level", "above_m3", "below_m3", "net_m3", "floor_rl", "cover_m", "total_m3", "cover_m3",
                "mineral_ground_m3", "rom_t", "saleable_t", "reject_m3", "dump_room_m3", "area_m2", "missing_m2", "min_rl",
                "max_rl", "length_m", "m3_per_10cm"]
        _write_csv(out, ["when", "feature", "what", *keys, "elevation_file", "height_reference", "out_of_date", "warnings"],
                   ([r["when"], r["name"], r["what"], *(r["result"].get(k) for k in keys), r["dem_name"],
                     r["datum"] or "not stated", r["stale"], " | ".join(r["result"].get("warnings", []))] for r in rows))
        self.app.status.set(f"Saved {out}")

    # ------------------------------------------------------------------ display
    def _show(self):
        sel = self.tree.selection()
        rec = next((r for r in self.ss.terrain_results() if sel and r["id"] == sel[0]), None)
        if rec and rec["what"] == "section":
            self.view.show(self.sections.get(rec["id"]), "This section was drawn earlier: open its PDF, or draw it again to see it here.")
        bad = rec and (rec["stale"] or rec["result"].get("warnings") or not rec["datum"])
        self.out.configure(text="\n".join(details(rec)) if rec else "Choose a feature and measure it.",
                           bg="#fff4e5" if bad else "#eef5f6", fg="#7a3d00" if bad else "#18333b")

    def refresh(self):
        ss = self.ss
        path = ss.project.path if ss.active else None
        if path != self._proj:                          # another project: nothing carried over
            self._proj, self.sections = path, {}
            self.view.show(None)
            own = (ss.project.get("dem") if path else None) or {}     # above all not the height reference of another site
            self.kind.set(own.get("kind", "DSM"))
            self.datum.set(own.get("datum", ""))
            for v in (self.level, *self.cut_vars.values()):
                v.set("")
        self.sheet_fields.load()
        names = {}
        if ss.active:
            for f in ss.project.features("accepted"):
                if f.kind != "point":
                    names[f"{f.name}  ({f.kind}, {f.category or 'no category'})  {f.uid[:4]}"] = f.uid
        self._uids = names
        self.feature_box.configure(values=list(names))
        if self.feature.get() not in names:
            self.feature.set(next(iter(names), ""))
        if not ss.active:
            text = "Add a survey image first."
        else:
            try:
                from survey.terrain import coarse, filled_note
                d = ss.dem()
                text = ("No elevation file chosen yet. Your drone software usually saves it as …_dsm.tif or …_dtm.tif." if d is None
                        else f"✓ {d.name}: {d.kind}, cells {d.cell[0]:.3g} m, {d.crs_label}"
                        + (f" (the file itself is in degrees, {d.degrees})" if d.degrees else "") + ". Height reference: "
                        + (d.datum or "NOT STATED — ask the survey team (for example EGM96 or ellipsoidal)") + "."
                        + "".join(f"\n⚠ {t}" for t in (coarse(d), filled_note(d, what="this file")) if t)
                        + (f"\nAccuracy (step 9): {accuracy_line(ss.accuracy(d)[1])}." if d is not None else ""))
            except Exception as exc:
                text = f"⚠ {exc}"
        self.dem_lbl.configure(text=text)
        rows = ss.terrain_results()
        sig = (ss.project.path if ss.active else None, [(r["id"], r["stale"], r["name"]) for r in rows])
        if sig != self._sig:
            self._sig = sig
            keep = self.tree.selection()
            self.tree.delete(*self.tree.get_children())
            for r in rows:
                self.tree.insert("", "end", iid=r["id"], values=(r["when"], r["name"], headline(r),
                                                                 f"OUT OF DATE: {r['stale']}" if r["stale"] else "current"))
            if keep and self.tree.exists(keep[0]):
                self.tree.selection_set(keep[0])
            self._show()

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        if not self.ss.project.get("dem"):
            return "Choose elevation file…", self.choose
        return "Measure volume", self.run_volume


def _write_csv(path, head, rows):
    tmp = Path(path).with_name(Path(path).name + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        for r in rows:
            w.writerow(["" if v is None else round(v, 3) if isinstance(v, float) else v for v in r])
    os.replace(tmp, path)
