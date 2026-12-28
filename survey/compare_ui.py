"""The 'Two surveys' step: the project's elevation file against that of another date. The dates, the ground that did not change and the year of
the plan are stated by the user; the comparison runs on the app's worker and goes to the map, a PDF and a CSV."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from guided_ui import Page, open_path
from survey.drawings import SCALES
from survey.plansheet import SMALL
from survey.setbacks import LEASE
from survey.terrain_ui import _write_csv
from survey.ui import SheetFields, _scroll_body
from survey.yearplan_ui import number

NO_PLAN = "(do not compare with the plan)"
MOST_AREAS = 60


class SurveyComparePage(Page):
    title = "Two surveys"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        self.made = None                      # this session's comparison with its grids: {'when', 'result', 'plan'}
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "What was really dug and dumped between two dates. The elevation file of step 5 is compared with the file of another survey of the same site, "
            "for every accepted area. Two surveys never agree exactly in height: mark some ground that did not change, and the difference found "
            "there is taken out. To check the digging against the year-wise plan, keep the file the plan was made from in step 5 and choose the newer "
            "survey here.")).pack(anchor="w", pady=(2, 8))
        self.vars = {k: tk.StringVar() for k in ("date", "other_date", "limit")}
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Label(r, text="File of step 5").grid(row=0, column=0, sticky="w")
        self.own_lbl = ttk.Label(r, wraplength=470, justify="left")
        self.own_lbl.grid(row=0, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(r, text="surveyed on").grid(row=0, column=2, padx=(8, 4))
        ttk.Entry(r, textvariable=self.vars["date"], width=12).grid(row=0, column=3)
        ttk.Label(r, text="Other survey").grid(row=1, column=0, sticky="w")
        self.other_lbl = ttk.Label(r, wraplength=470, justify="left")
        self.other_lbl.grid(row=1, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(r, text="surveyed on").grid(row=1, column=2, padx=(8, 4))
        ttk.Entry(r, textvariable=self.vars["other_date"], width=12).grid(row=1, column=3)
        ttk.Label(r, text="day-month-year", style="Muted.TLabel").grid(row=2, column=2, columnspan=2, sticky="e")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(2, 0))
        ttk.Button(r, text="Choose the other survey's elevation file…", command=self.choose).pack(side="left")
        ttk.Label(r, text="It is a").pack(side="left", padx=(10, 4))
        self.kind = tk.StringVar(value="DSM")
        ttk.Combobox(r, textvariable=self.kind, values=("DSM", "DTM", "unknown"), state="readonly", width=9).pack(side="left")
        ttk.Label(r, text="Height reference").pack(side="left", padx=(10, 4))
        self.datum = tk.StringVar()
        ttk.Entry(r, textvariable=self.datum, width=20).pack(side="left")

        f = ttk.LabelFrame(b, text="Ground that did NOT change between the two dates (a road, a yard, bare rock): click one or more", padding=8)
        f.pack(fill="x", pady=(10, 0))
        self.steady = tk.Listbox(f, selectmode="multiple", exportselection=False, height=4, activestyle="none")
        bar = ttk.Scrollbar(f, orient="vertical", command=self.steady.yview)
        self.steady.configure(yscrollcommand=bar.set)
        self.steady.pack(side="left", fill="x", expand=True)
        bar.pack(side="left", fill="y")
        self._uids = []                       # of the lines of the list
        self.leave = tk.BooleanVar(value=True)
        self.leave_box = ttk.Checkbutton(b, variable=self.leave)
        self.leave_box.pack(anchor="w", pady=(6, 0))
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(8, 0))
        ttk.Label(r, text="Smallest change that counts (m; blank = from the unchanged ground)").pack(side="left")
        ttk.Entry(r, textvariable=self.vars["limit"], width=7).pack(side="left", padx=6)
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Label(r, text="Compare with the plan of step 7 at the end of").pack(side="left")
        self.year = tk.StringVar(value=NO_PLAN)
        self.year_box = ttk.Combobox(r, textvariable=self.year, state="readonly", width=30)
        self.year_box.pack(side="left", padx=6)
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(10, 0))
        ttk.Button(r, text="Compare the two surveys", command=self.run).pack(side="left")
        ttk.Button(r, text="Show the changes on the map", command=self.show_map).pack(side="left", padx=6)
        ttk.Button(r, text="Save CSV", command=self.save_csv).pack(side="left")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Make the report with the coloured map (PDF)", command=self.make_report).pack(side="left")
        ttk.Label(r, text="scale of the map").pack(side="left", padx=(8, 4))
        self.scale = tk.StringVar(value="automatic")
        ttk.Combobox(r, textvariable=self.scale, values=("automatic", *(f"1:{v}" for v in SCALES + SMALL)), state="readonly", width=10).pack(side="left")
        ttk.Button(r, text="Keep it in the quantity register", command=lambda: shell.pages["survey_register"].add()).pack(side="left", padx=(10, 0))
        self.sheet_fields = SheetFields(b, self.ss)
        self.sheet_fields.pack(anchor="w", pady=(6, 0))
        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(8, 4))
        cols = (("name", "Area", 210), ("dug", "Dug (m³)", 100), ("put", "Put down (m³)", 110), ("sure", "± (m³)", 80), ("m2", "Changed (m²)", 100),
                ("down", "Deepest cut (m)", 110), ("up", "Highest rise (m)", 110))
        self.table = ttk.Treeview(b, columns=[c for c, _t, _w in cols], show="headings", height=7, selectmode="none")
        for c, t, w in cols:
            self.table.heading(c, text=t)
            self.table.column(c, width=w, anchor="w" if c == "name" else "e", stretch=c == "name")
        self.table.pack(fill="x")
        self.notes = ttk.Label(b, wraplength=860, justify="left")
        self.notes.pack(anchor="w", pady=(6, 0))
        self._proj, self._shown = None, None

    # ------------------------------------------------------------------ helpers
    def _error(self, text):
        messagebox.showerror("Two surveys", str(text), parent=self)

    def _stop(self, status, msg):
        self._error((msg or status).splitlines()[0])

    def choose(self):
        if self.app.busy or not self.ss.active:
            return
        path = filedialog.askopenfilename(parent=self, title="Choose the other survey's DSM or DTM GeoTIFF",
                                          filetypes=[("GeoTIFF", "*.tif *.tiff"), ("All files", "*.*")])
        if not path:
            return
        from survey.compare import _overlap
        from survey.terrain import inspect_dem
        try:
            own = self.ss.dem()
            if own is None:
                raise ValueError("Choose the elevation file of this project in step 5 first.")
            info = inspect_dem(path, self.kind.get(), self.datum.get())
            if info.fingerprint == own.fingerprint and info.size == own.size:
                raise ValueError("This is the file of step 5. Choose the elevation file of the other survey.")
            _overlap(own, info)
            self.ss.set_other_dem(info)
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"{info.name}: chosen as the other survey.")
        self.shell.refresh()

    def _job(self, unchanged, year, date, other_date, limit, leave):
        """A function running the comparison on the worker, with its inputs read now. unchanged: uids; year: index of a plan year or None; leave:
        whether water and vegetation are left out."""
        from survey.compare import LEAVE
        ss = self.ss
        own, other = ss.dem(), ss.other_dem()
        if own is None:
            raise ValueError("Choose the elevation file of this project in step 5 first.")
        if other is None:
            raise ValueError("Choose the elevation file of the other survey first.")
        kinds, lease = ss.setback_state()["kinds"], ss.lease_area(own)
        polygons = [f for f in ss.project.features("accepted") if f.kind == "polygon"]
        geoms = {f.uid: ss.on_dem(f.uid, own) for f in polygons}
        out = {f.uid: f for f in polygons if leave and f.category in LEAVE and f.uid not in unchanged}
        areas = sorted((dict(uid=f.uid, name=f.name, category=f.category or "", geom=geoms[f.uid]) for f in polygons
                        if f.uid not in unchanged and f.uid not in out and kinds.get(f.uid, {}).get("kind") != LEASE), key=lambda q: -q["geom"].area)
        steady, names = [geoms[u] for u in unchanged if u in geoms], {f.uid: f.name for f in polygons}
        names, leave_out = [names[u] for u in unchanged if u in geoms], [dict(name=f.name, geom=geoms[f.uid]) for f in out.values()]
        plan = None
        if year is not None:
            plan = self.shell.pages["survey_plan"].source()
            if plan is None:
                raise ValueError("The plan of step 7 is out of date or not worked out. Work it out again, or do not compare with it.")

        def job(token, progress):
            from survey.compare import compare
            made = None
            if plan is not None:
                progress(0.05, "Two surveys: reading the plan…")
                made = plan()

            def tick(f):
                token.check()
                progress(0.1 + 0.85 * f, "Two surveys: comparing the heights…")
            res = compare(own, other, date, other_date, areas[:MOST_AREAS], steady, limit, lease, made["plan"] if made else None, year, tick=tick,
                          names=names, leave_out=leave_out)
            if len(areas) > MOST_AREAS:
                res["record"]["notes"].append(f"Only the {MOST_AREAS} largest of {len(areas)} drawn areas are listed; the rest count as outside.")
            return res, made
        job.areas = [q["geom"] for q in areas[:MOST_AREAS]]
        return job

    def run(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        try:
            unchanged = [self._uids[i] for i in self.steady.curselection()]
            limit = number(self.vars["limit"], "Smallest change that counts")
            year = self.year_box.current() - 1 if self.year.get() != NO_PLAN else None
            date, other_date = self.vars["date"].get(), self.vars["other_date"].get()
            from survey.compare import parse_date
            parse_date(date, "date of the survey in step 5")
            parse_date(other_date, "date of the other survey")
            leave = bool(self.leave.get())
            job = self._job(unchanged, year, date, other_date, limit, leave)
        except Exception as exc:
            self._error(exc)
            return
        path, when = ss.project.path, time.strftime("%Y-%m-%d %H:%M:%S")
        typed = {k: v.get().strip() for k, v in self.vars.items()}

        def done(res):
            if not (ss.active and ss.project.path == path):
                return
            result, plan = res
            r = result["record"]
            ss.save_comparison({"when": when, "record": r, "typed": typed, "unchanged": unchanged, "year": year, "limit": limit, "leave": leave})
            self.made = {"when": when, "result": result, "plan": plan}
            self.app.status.set(f"{r['whole']['dug_m3']:,.0f} m³ dug and {r['whole']['put_m3']:,.0f} m³ put down between {r['earlier']['date']} and "
                                f"{r['later']['date']}.")
            self.shell.refresh()
        self.app._run(lambda token, log, progress: job(token, progress), done, on_stop=self._stop)

    def _current(self):
        """(saved record, a function giving {'result', 'plan'} on the worker, the areas' shapes), or None after saying what is missing."""
        ss = self.ss
        if self.app.busy or not ss.active:
            return None
        rec = ss.comparison()
        if rec is None or rec["stale"]:
            messagebox.showinfo("Two surveys", "Press 'Compare the two surveys' first: maps and reports are made from a comparison that still holds.", parent=self)
            return None
        try:
            job = self._job(rec["unchanged"], rec["year"], rec["typed"]["date"], rec["typed"]["other_date"], rec["limit"], rec.get("leave", False))
        except Exception as exc:
            self._error(exc)
            return None

        def give(token, progress):
            if not (self.made and self.made["when"] == rec["when"]):                   # after a restart: worked out again, and it must agree
                from survey.raster import SurveyError
                result, plan = job(token, progress)
                a, b = result["record"]["whole"], rec["record"]["whole"]
                if any(abs(a[k] - b[k]) > 1 + 1e-6 * b[k] for k in ("dug_m3", "put_m3")):
                    raise SurveyError("The saved comparison does not come out the same now. Compare the two surveys again.")
                self.made = {"when": rec["when"], "result": result, "plan": plan}
            return self.made
        return rec, give, job.areas

    def show_map(self):
        got = self._current()
        if not got:
            return
        rec, give, _areas = got
        own = self.ss.dem()

        def work(token, log, progress):
            from survey.comparesheet import layers
            return layers(give(token, progress)["result"], own)

        def done(records):
            self.ss.show_plan_layers(records, "CHANGE")
            self.shell.refresh()
            self.shell.show("survey_map")
            mp = self.shell.pages["survey_map"]
            if rec["record"]["rows"]:
                mp.select(rec["record"]["rows"][0]["uid"])
                mp.zoom_to()
            mp.set_status("Red: dug. Blue: put down. Hide or show the layers under Survey image → Overlay layers." if records else
                          "No place changed by more than the smallest change that counts.")
        self.app._run(work, done, on_stop=self._stop)

    def save_csv(self):
        got = self._current()
        if not got:
            return
        from survey.comparesheet import csv_rows
        folder = self.ss.project.folder / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"two_surveys_{time.strftime('%Y%m%d-%H%M%S')}.csv"
        try:
            _write_csv(out, *csv_rows(got[0]["record"]))
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"Saved {out}")
        open_path(folder, self)

    def make_report(self):
        got = self._current()
        if not got:
            return
        from survey.compare import parse_date
        ss, (rec, give, areas) = self.ss, got
        try:
            self.sheet_fields.save()
            sheet, ctx = ss.sheet(), ss.sheet_inputs(ss.dem())
            plan = ss.yearplan() if rec["year"] is not None else None
        except Exception as exc:
            self._error(exc)
            return
        scale = None if self.scale.get() == "automatic" else int(self.scale.get()[2:])
        out = ss.project.folder / "reports" / f"two_surveys_{time.strftime('%Y%m%d-%H%M%S')}"
        r = rec["record"]
        dump = next((q["put_m3"] for q in r["rows"] if plan and q["uid"] == plan.get("dump")), None)
        first = parse_date(rec["typed"]["date"]) < parse_date(rec["typed"]["other_date"])                 # the file of step 5 is the earlier one
        checked = [ss.accuracy(ss.project.get(k))[1] for k in (("dem", "other_dem") if first else ("other_dem", "dem"))]
        data = dict(record=r, accuracy=checked, sheet=sheet, names=SheetFields.FIELDS, dump_m3=dump, plan_when="-".join(reversed(plan["when"][:10].split("-"))) if plan else "")

        def work(token, log, progress):
            from survey import comparesheet as R
            made = give(token, progress)
            if made["plan"]:
                ctx["limit"] = made["plan"]["limit"]
            maps, data["left_out"] = R.drawings(ctx, sheet, made["result"], areas, scale)

            def tick(f):
                token.check()
                progress(0.5 + 0.5 * f, "Two surveys: drawing the pages…")
            return (*R.write(out, data, maps, tick), data["left_out"])

        def done(res):
            pdf, pages, left = res
            self.app.status.set(f"Saved {pdf}: {len(pages)} pages. {SheetFields.missing(dict(sheet, survey_date='x'))}" + (f" Not in it: {' '.join(left)}" if left else ""))
            open_path(pdf, self)
        self.app._run(work, done, on_stop=self._stop)

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        self.sheet_fields.load()
        path = ss.project.path if ss.active else None
        rec = ss.comparison() if ss.active else None
        feats = [f for f in ss.project.features("accepted") if f.kind == "polygon"] if ss.active else []
        kinds = ss.setback_state()["kinds"] if ss.active else {}
        feats = [f for f in feats if kinds.get(f.uid, {}).get("kind") != LEASE]
        chosen = {self._uids[i] for i in self.steady.curselection()}
        plan = ss.yearplan() if ss.active else None
        years = [y["year"] for y in plan["years"]] if plan else []
        self.year_box.configure(values=[NO_PLAN, *years])
        if path != self._proj:                          # another project: its own values, nothing carried over
            self._proj, self.made, self._shown = path, None, None
            for k, v in self.vars.items():
                v.set((rec or {}).get("typed", {}).get(k, ""))
            chosen = set((rec or {}).get("unchanged", []))
            self.leave.set((rec or {}).get("leave", True))
            self.year.set(years[rec["year"]] if rec and rec["year"] is not None and rec["year"] < len(years) else NO_PLAN)
            other = (ss.project.get("other_dem") if ss.active else None) or {}
            self.kind.set(other.get("kind", "DSM"))
            self.datum.set(other.get("datum", ""))
        if self.year.get() not in (NO_PLAN, *years):
            self.year.set(NO_PLAN)
        from survey.compare import LEAVE, doubt
        soft = sum(f.category in LEAVE for f in feats)
        self.leave_box.configure(text="Leave out water and vegetation: their heights are not ground (" + (
            f"{soft} accepted area{'s' * (soft != 1)} with these categories)" if soft else "none drawn yet: give an accepted area the category water or vegetation)"))
        uids = [f.uid for f in feats]
        lines = [f"{f.name}  ({f.category or 'no category'})" for f in feats]
        if uids != self._uids or lines != list(self.steady.get(0, "end")) or chosen != {self._uids[i] for i in self.steady.curselection()}:
            self._uids = uids
            self.steady.delete(0, "end")
            self.steady.insert("end", *lines)
            for i, u in enumerate(uids):
                if u in chosen:
                    self.steady.selection_set(i)
        from survey.terrain import DemInfo, coarse
        say = lambda d: (f"{d['name']}  ({d['kind']}, height reference {d['datum'] or 'NOT STATED'})" + ("  ⚠ too coarse for a close survey: the points to check say why"
                         if coarse(DemInfo.from_dict(d)) else "")) if d else "none chosen"
        self.own_lbl.configure(text=say(ss.project.get("dem") if ss.active else None))
        self.other_lbl.configure(text=say(ss.project.get("other_dem") if ss.active else None))
        sig = (rec["when"], rec["stale"]) if rec else None
        if sig == self._shown and self.head.cget("text"):
            return
        self._shown = sig
        self.table.delete(*self.table.get_children())
        if not rec:
            self.head.configure(text="Nothing compared yet.", bg="#eef5f6", fg="#18333b")
            self.notes.configure(text="")
            return
        n = lambda v, f="{:,.0f}": "—" if v is None else f.format(v)
        r = rec["record"]
        for q in [*r["rows"], *([dict(r["rest"], name="Outside these areas")] if r["rest"] else []), dict(r["whole"], name="All the ground in both files")]:
            self.table.insert("", "end", values=(q["name"], n(q["dug_m3"]), n(q["put_m3"]), n(q["sure_m3"]), n(q["changed_m2"]),
                                                 n(q["deepest_m"] or None, "{:.1f}"), n(q["highest_m"] or None, "{:.1f}")))
        shift = "no shift could be found" if r["shift_m"] is None else f"a height shift of {r['shift_m']:+.2f} m was taken out"
        self.head.configure(bg="#fff4e5" if rec["stale"] else "#eef5f6", fg="#7a3d00" if rec["stale"] else "#18333b", text=(
            ("⚠ OUT OF DATE: a shape, a file, the plan or the positioning changed. Compare again.\n" if rec["stale"] else "")
            + f"{r['earlier']['date']} to {r['later']['date']} ({r['days']:,} days): {r['whole']['dug_m3']:,.0f} m³ dug, {r['whole']['put_m3']:,.0f} m³ put down; {shift}; "
            f"changes of {r['limit_m']:.2f} m and more count." + (f"\n⚠ {doubt(r)}" if doubt(r) else "")))
        self.notes.configure(text="\n".join("• " + t for t in [*([f"Against the plan, end of {r['plan']['year']}: " + r["plan_words"][0], *r["plan_words"][1:]]
                                                                 if r["plan"] else []), *r["notes"]]))

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        return "Compare the two surveys", self.run
