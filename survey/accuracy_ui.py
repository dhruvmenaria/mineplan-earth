"""The 'Accuracy check' step: the elevation file against points measured on the ground. The list, its coordinate system, whether the points are
independent and the limit are stated by the user; nothing is assumed. The levels are read on the app's worker; the figures are worked out from them."""
from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from guided_ui import Page, open_path
from survey import accuracy as A
from survey.setbacks import LEASE
from survey.terrain_ui import _write_csv
from survey.ui import SheetFields, _scroll_body
from survey.yearplan_ui import number

FILES = {"dem": "File of step 5", "other_dem": "Other survey of step 8"}


class SurveyAccuracyPage(Page):
    title = "Accuracy check"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "How good are the heights? Every m³ in steps 5, 7 and 8 rests on the elevation file. Here its heights are compared with points that a surveyor measured on the "
            "ground with DGPS or a total station. Use points that were NOT used to make the file, on open even ground, spread over the whole site, also down in the pit: 30 or "
            "more if you can. The list is a CSV, text or Excel (.xlsx) file with the columns point, east, north, height.")).pack(anchor="w", pady=(2, 8))
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Label(r, text="Check the").pack(side="left")
        self.which = tk.StringVar(value=FILES["dem"])
        box = ttk.Combobox(r, textvariable=self.which, values=list(FILES.values()), state="readonly", width=24)
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.file_lbl = ttk.Label(r, wraplength=520, justify="left")
        self.file_lbl.pack(side="left", padx=4)
        g = ttk.Frame(b)
        g.pack(anchor="w", pady=(8, 0))
        self.vars = {k: tk.StringVar() for k in ("crs", "datum", "own", "limit")}
        for i, (k, t, w) in enumerate((("crs", "Coordinate system of the list (blank = as the elevation file)", 14), ("datum", "Height reference of the points", 18),
                                       ("own", "How exact the points are (m)", 9), ("limit", "The file may be out by at most (RMSE, m; blank = no limit)", 9))):
            ttk.Label(g, text=t).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Entry(g, textvariable=self.vars[k], width=w).grid(row=i, column=1, sticky="w", padx=8)
        ttk.Label(g, text="The points were").grid(row=4, column=0, sticky="w", pady=2)
        self.role = tk.StringVar(value=A.ROLES[0])
        ttk.Combobox(g, textvariable=self.role, values=A.ROLES, state="readonly", width=28).grid(row=4, column=1, sticky="w", padx=8)
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(10, 0))
        ttk.Button(r, text="Choose the list of points…", command=self.choose).pack(side="left")
        ttk.Button(r, text="Work out again", command=self.apply).pack(side="left", padx=6)
        self.list_lbl = ttk.Label(b, wraplength=860, justify="left")
        self.list_lbl.pack(anchor="w", pady=(6, 0))
        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(8, 4))
        cols = (("name", "Point", 110), ("e", "E", 100), ("n", "N", 110), ("z", "Measured (m)", 100), ("file", "In the file (m)", 100), ("diff", "Difference", 90), ("why", "Remark", 230))
        self.table = self._tree(b, cols, 9, "browse")
        self.table.bind("<Double-1>", lambda _e: self.toggle())
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(4, 0))
        ttk.Button(r, text="Leave the chosen point out / take it back in…", command=self.toggle).pack(side="left")
        ttk.Button(r, text="Show the points on the map", command=self.show_map).pack(side="left", padx=6)
        ttk.Button(r, text="Save CSV", command=self.save_csv).pack(side="left")
        self.notes = ttk.Label(b, wraplength=860, justify="left")
        self.notes.pack(anchor="w", pady=(8, 0))
        ttk.Label(b, text="What it means for the volumes").pack(anchor="w", pady=(10, 2))
        self.volumes = self._tree(b, (("name", "Area", 200), ("m2", "Size (m²)", 100), ("mean", "If out by the mean (m³)", 160), ("rmse", "If out by the RMSE (m³)", 160),
                                      ("on", "Points on it", 90)), 5, "none")
        self.sheet_fields = SheetFields(b, self.ss)
        self.sheet_fields.pack(anchor="w", pady=(10, 0))
        ttk.Button(b, text="Make the accuracy report (PDF)", command=self.make_report).pack(anchor="w", pady=(6, 0))
        self._key, self._shown = None, None

    @staticmethod
    def _tree(master, cols, height, mode):
        f = ttk.Frame(master)
        f.pack(fill="x")
        t = ttk.Treeview(f, columns=[c for c, _t, _w in cols], show="headings", height=height, selectmode=mode)
        for c, text, w in cols:
            t.heading(c, text=text)
            t.column(c, width=w, anchor="w" if c in ("name", "why") else "e", stretch=c in ("name", "why"))
        bar = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        t.pack(side="left", fill="x", expand=True)
        return t

    # ------------------------------------------------------------------ helpers
    def _error(self, text):
        messagebox.showerror("Accuracy check", str(text), parent=self)

    def _stop(self, status, msg):
        self._error((msg or status).splitlines()[0])

    def _which(self):
        return next(k for k, t in FILES.items() if t == self.which.get())

    def _saved(self):
        """The chosen file as saved in the project, or None."""
        return self.ss.project.get(self._which()) if self.ss.active else None

    def _file(self):
        """The chosen file's DemInfo, after a look whether it is still the same."""
        info = self.ss.dem() if self._which() == "dem" else self.ss.other_dem()
        if info is None:
            raise ValueError("Choose the elevation file in step 5 first." if self._which() == "dem" else "Choose the other survey's file in step 8 first.")
        return info

    def _typed(self):
        own, limit = number(self.vars["own"], "How exact the points are"), number(self.vars["limit"], "Limit")
        for v, name in ((own, "How exact the points are"), (limit, "The limit")):
            if v is not None and not 0 < v <= 10:
                raise ValueError(f"{name} must be more than 0 and at most 10 m. 5 cm is 0.05.")
        return {"datum": self.vars["datum"].get().strip(), "role": self.role.get(), "own": own, "limit": limit, "crs": self.vars["crs"].get().strip()}

    def mark(self):
        """For the menu: the check of the file of step 5."""
        j = self.ss.accuracy(self.ss.project.get("dem"))[1] if self.ss.active else None
        return "" if j is None else "⚠" if j["stats"] is None or j["verdict"] == A.OUT or j["constant"] is not None or j["bad"] else "✓"

    # ------------------------------------------------------------------ actions
    def choose(self):
        if self.app.busy or not self.ss.active:
            return
        try:
            info, typed = self._file(), self._typed()
        except Exception as exc:
            self._error(exc)
            return
        path = filedialog.askopenfilename(parent=self, title="Choose the list of points measured on the ground",
                                          filetypes=[("Lists", "*.csv *.txt *.xlsx *.xyz *.asc *.tsv"), ("All files", "*.*")])
        if not path:
            return
        project = self.ss.project.path

        def work(token, log, progress):
            progress(0.05, "Accuracy check: reading the list…")
            got = A.read_points(path, info, typed["crs"])

            def tick(f):
                token.check()
                progress(0.1 + 0.9 * f, "Accuracy check: reading the heights at the points…")
            got["points"] = A.measure(info, got["points"], tick)
            return got

        def done(got):
            ss = self.ss
            if not (ss.active and ss.project.path == project):
                return
            ss.save_accuracy(info, {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "points": got["points"], "typed": typed,
                                    "list": {"name": Path(path).name, "crs": got["crs"], "how": got["how"], "notes": got["notes"]}})
            self.app.status.set(f"{Path(path).name}: {A.line(ss.accuracy(info)[1])}")
            self.shell.refresh()
        self.app._run(work, done, on_stop=self._stop)

    def _current(self):
        """(DemInfo, saved check, result) with what is typed now, or None after saying what is missing."""
        if self.app.busy or not self.ss.active:
            return None
        try:
            info, typed = self._file(), self._typed()
            rec, j = self.ss.accuracy(info)
            if rec is None:
                raise ValueError("Choose the list of points first.")
            if typed["crs"] != rec["typed"]["crs"]:
                raise ValueError("The coordinate system was changed. Choose the list of points again, so that it is read with it.")
            if typed != rec["typed"]:
                self.ss.save_accuracy(info, dict(rec, typed=typed, when=time.strftime("%Y-%m-%d %H:%M:%S")))
                rec, j = self.ss.accuracy(info)
            return info, rec, j
        except Exception as exc:
            self._error(exc)
            return None

    def apply(self):
        got = self._current()
        if got:
            self.app.status.set(A.line(got[2]))
            self.shell.refresh()

    def toggle(self):
        """Leave a point out, with a reason that is printed, or take it back in."""
        sel = self.table.selection()
        got = self._current() if sel else None
        if not got:
            return
        info, rec, j = got
        i = int(sel[0])
        p = rec["points"][i]
        if j["points"][i]["diff"] is None:
            messagebox.showinfo("Accuracy check", f"{p['name']} is not counted anyway: {p['why']}.", parent=self)
            return
        why = ""
        if p["use"]:
            why = (simpledialog.askstring("Accuracy check", f"Why is {p['name']} left out? The reason is printed in the report.\n"
                                          "That it is far out is not a reason: say what was wrong at that place.", parent=self) or "").strip()
            if not why:
                return
        points = [dict(q, use=not p["use"], reason=why) if k == i else q for k, q in enumerate(rec["points"])]
        self.ss.save_accuracy(info, dict(rec, points=points, when=time.strftime("%Y-%m-%d %H:%M:%S")))
        self.shell.refresh()

    def _shapes(self, info):
        """([(name, polygon)], lease polygon or None) of the accepted areas on this file."""
        ss = self.ss
        kinds = ss.setback_state()["kinds"]
        feats = [f for f in ss.project.features("accepted") if f.kind == "polygon" and kinds.get(f.uid, {}).get("kind") != LEASE]
        return sorted(((f.name, ss.on_dem(f.uid, info)) for f in feats), key=lambda q: -q[1].area)[:25], ss.lease_area(info)

    def show_map(self):
        got = self._current()
        if not got:
            return
        info, rec, j = got
        from survey.accuracysheet import layers
        try:
            self.ss.show_plan_layers(layers(j, info, rec["list"]["name"]), "POINTS")
        except Exception as exc:
            self._error(exc)
            return
        self.shell.refresh()
        self.shell.show("survey_map")
        self.shell.pages["survey_map"].set_status("Blue: the height file is too high there. Red: too low. Hide or show the layers under Survey image → Overlay layers.")

    def save_csv(self):
        got = self._current()
        if not got:
            return
        from survey.accuracysheet import csv_rows
        folder = self.ss.project.folder / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"accuracy_{time.strftime('%Y%m%d-%H%M%S')}.csv"
        try:
            _write_csv(out, *csv_rows(got[2]))
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"Saved {out}")
        open_path(folder, self)

    def make_report(self):
        got = self._current()
        if not got:
            return
        info, rec, j = got
        ss = self.ss
        try:
            self.sheet_fields.save()
            sheet = ss.sheet()
            shapes, lease = self._shapes(info)
        except Exception as exc:
            self._error(exc)
            return
        out = ss.project.folder / "reports" / f"accuracy_{time.strftime('%Y%m%d-%H%M%S')}"
        data = dict(result=j, list=rec["list"], typed=rec["typed"], when="-".join(reversed(rec["when"][:10].split("-"))), sheet=sheet, names=SheetFields.FIELDS, shapes=shapes,
                    lease=lease, lease_m2=lease.area if lease is not None else None)

        def work(token, log, progress):
            from survey.accuracysheet import write

            def tick(f):
                token.check()
                progress(0.1 + 0.9 * f, "Accuracy check: writing the report…")
            return write(out, data, tick)

        def done(res):
            self.app.status.set(f"Saved {res[0]}: {len(res[1])} pages. {SheetFields.missing(sheet)}")
            open_path(res[0], self)
        self.app._run(work, done, on_stop=self._stop)

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        self.sheet_fields.load()
        d = self._saved()
        rec, j = ss.accuracy(d) if d else (None, None)
        key = (ss.project.path if ss.active else None, self._which(), (d or {}).get("fingerprint"))
        if key != self._key:                            # another project or file: its own values, nothing carried over
            self._key = key
            typed = (rec or {}).get("typed", {})
            for k, v in self.vars.items():
                v.set("" if typed.get(k) is None else str(typed[k]))
            self.role.set(typed.get("role") or A.ROLES[0])
        self.file_lbl.configure(text=f"{d['name']}  ({d['kind']}, height reference {d['datum'] or 'NOT STATED'})" if d else
                                "no file chosen: choose it in step 5" if self._which() == "dem" else "no file chosen: choose it in step 8")
        rows = []
        if j is not None:
            try:
                from survey.terrain import DemInfo
                rows = A.areas(j, self._shapes(DemInfo.from_dict(d))[0])
            except Exception as exc:                    # the image lost its position: the check itself still holds
                rows, j = [], dict(j, notes=[*j["notes"], f"The areas are not worked out: {exc}"])
        sig = repr((key, rec, rows, j and j["notes"]))
        if sig == self._shown:
            return
        self._shown = sig
        for t in (self.table, self.volumes):
            t.delete(*t.get_children())
        if j is None:
            self.list_lbl.configure(text="")
            self.head.configure(text="Not checked yet: how good the heights of this file are is not known." if d else "No elevation file to check.", bg="#eef5f6", fg="#18333b")
            self.notes.configure(text="")
            return
        q = rec["list"]
        self.list_lbl.configure(text="\n".join([f"{q['name']}: {len(rec['points'])} points in {q['crs']}; {q['how']}.", *("⚠ " + t for t in q["notes"])]))
        from survey.accuracysheet import remark
        order = sorted(range(len(j["points"])), key=lambda i: (j["points"][i]["diff"] is None, not j["points"][i]["bad"], -abs(j["points"][i]["diff"] or 0)))
        for i in order:
            p = j["points"][i]
            self.table.insert("", "end", iid=str(i), values=(p["name"], f"{p['x']:.2f}", f"{p['y']:.2f}", f"{p['z']:.3f}", "—" if p["file"] is None else f"{p['file']:.3f}",
                                                             "—" if p["diff"] is None else A.cm(p["diff"], True), remark(p)))
        for r in rows:
            self.volumes.insert("", "end", values=(r["name"], f"{r['area_m2']:,.0f}", f"±{r['mean_m3']:,.0f}", f"±{r['rmse_m3']:,.0f}", r["inside"]))
        bad = self.mark() == "⚠" if self._which() == "dem" else j["verdict"] == A.OUT or bool(j["bad"])
        self.head.configure(text=A.line(j) + ".", bg="#fff4e5" if bad else "#eef5f6", fg="#7a3d00" if bad else "#18333b")
        far = A.beyond(rows)
        self.notes.configure(text="\n".join("• " + t for t in [*j["notes"], *([far] if far else [])]))

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        if not self._saved():
            return ("Choose elevation file…", lambda: self.shell.show("survey_terrain" if self._which() == "dem" else "survey_compare"))
        if self.ss.accuracy(self._saved())[0] is None:
            return "Choose the list of points…", self.choose
        return "Make the accuracy report", self.make_report
