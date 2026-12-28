"""The 'Quantity register' step: the comparisons of step 8 that were kept, added up by survey, month and year. What is added, left out, replaced or
removed is the user's choice and goes into the project's history; the register can take in the lines of another project of the same site."""
from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from guided_ui import Page, open_path
from survey import register as G
from survey.terrain_ui import _write_csv
from survey.ui import SheetFields, _scroll_body
from survey.yearplan_ui import number

UNITS = {"month": G.MONTH, "year (April to March)": G.YEAR}
ALL, OUTSIDE = "All the ground in both files", "Outside the areas"


class SurveyRegisterPage(Page):
    title = "Quantity register"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "How much was dug and dumped, month after month. Compare two surveys in step 8 and keep the result here; do that after every survey. No day is counted twice, "
            "days without a survey are named, and a month that lies between two surveys is divided by days and called an estimate. Use one project for one site, or take in the "
            "register of the other project.")).pack(anchor="w", pady=(2, 8))
        self.waiting = ttk.Label(b, wraplength=860, justify="left")
        self.waiting.pack(anchor="w")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(4, 0))
        ttk.Button(r, text="Add the comparison of step 8", command=self.add).pack(side="left")
        ttk.Button(r, text="Take in the register of another project…", command=self.take_in).pack(side="left", padx=6)
        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(10, 6))
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Label(r, text="Show").pack(side="left")
        self.area = tk.StringVar(value=ALL)
        self.area_box = ttk.Combobox(r, textvariable=self.area, values=(ALL,), state="readonly", width=34)
        self.area_box.pack(side="left", padx=6)
        self.area_box.bind("<<ComboboxSelected>>", lambda _e: self._other_area())
        ttk.Label(r, text="Weight of what is dug there (t/m³; blank = no tonnes)").pack(side="left", padx=(10, 4))
        self.weight = tk.StringVar()
        e = ttk.Entry(r, textvariable=self.weight, width=7)
        e.pack(side="left")
        e.bind("<Return>", lambda _e: self.set_weight())
        ttk.Button(r, text="Set", command=self.set_weight).pack(side="left", padx=4)
        self.table = self._tree(b, (("from", "From", 80), ("to", "To", 80), ("days", "Days", 50), ("dug", "Dug (m³)", 90), ("put", "Put down (m³)", 95), ("net", "Net (m³)", 90),
                                    ("sure", "± (m³)", 75), ("t", "Dug (t)", 90), ("why", "Added up?", 170)), 9, "browse")
        self.table.bind("<Double-1>", lambda _e: self.toggle())
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(4, 0))
        ttk.Button(r, text="Leave the chosen line out / take it back in…", command=self.toggle).pack(side="left")
        ttk.Button(r, text="Remove the chosen line…", command=self.remove).pack(side="left", padx=6)
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(12, 2))
        ttk.Label(r, text="Added up by").pack(side="left")
        self.unit = tk.StringVar(value="month")
        box = ttk.Combobox(r, textvariable=self.unit, values=tuple(UNITS), state="readonly", width=20)
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.sums = self._tree(b, (("label", "Month or year", 130), ("dug", "Dug (m³)", 95), ("put", "Put down (m³)", 100), ("net", "Net (m³)", 95), ("sure", "± (m³)", 80),
                                   ("t", "Dug (t)", 95), ("why", "Based on", 210)), 8, "none")
        self.notes = ttk.Label(b, wraplength=860, justify="left")
        self.notes.pack(anchor="w", pady=(8, 0))
        self.sheet_fields = SheetFields(b, self.ss)
        self.sheet_fields.pack(anchor="w", pady=(10, 0))
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Make the register report (PDF)", command=self.make_report).pack(side="left")
        ttk.Button(r, text="Save CSV", command=self.save_csv).pack(side="left", padx=6)
        self._proj, self._shown, self._keys = None, None, {ALL: G.SITE}

    @staticmethod
    def _tree(master, cols, height, mode):
        f = ttk.Frame(master)
        f.pack(fill="x", pady=(6, 0))
        t = ttk.Treeview(f, columns=[c for c, _t, _w in cols], show="headings", height=height, selectmode=mode)
        for c, text, w in cols:
            t.heading(c, text=text)
            t.column(c, width=w, anchor="w" if c in ("label", "why", "from", "to") else "e", stretch=c == "why")
        bar = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        t.pack(side="left", fill="x", expand=True)
        return t

    # ------------------------------------------------------------------ helpers
    def _error(self, text):
        messagebox.showerror(self.title, str(text), parent=self)

    def _stop(self, status, msg):
        self._error((msg or status).splitlines()[0])

    def _free(self):
        return self.ss.active and not self.app.busy

    def _state(self):
        """The register, or None after saying that it is empty."""
        if not self._free():
            return None
        state = self.ss.register()
        if not state["lines"]:
            messagebox.showinfo(self.title, "The register is empty. Compare two surveys in step 8, then add the comparison here.", parent=self)
            return None
        return state

    def _chosen(self, state):
        sel = self.table.selection()
        return next((q for q in state["lines"] if sel and q["id"] == sel[0]), None)

    def _figures(self, q):
        return {"period": G.period(q), "dug_m3": q["whole"]["dug_m3"], "put_m3": q["whole"]["put_m3"], "compared": q["compared"]}

    def mark(self):
        n = len(self.ss.register()["lines"]) if self.ss.active else 0
        return f"✓ {n}" if n else ""

    def _open_comparison(self):
        """The comparison of step 8 when it holds and is not in the register yet, else None."""
        rec = self.ss.comparison() if self.ss.active else None
        if rec is None or rec["stale"] or any(q["compared"] == rec["when"] and q["project"] == self.ss.project.name for q in self.ss.register()["lines"]):
            return None
        return rec

    # ------------------------------------------------------------------ actions
    def add(self):
        """Keep the comparison of step 8. A line with the same two dates is replaced only after asking."""
        if not self._free():
            return
        ss = self.ss
        try:
            q, state = ss.register_line(), ss.register()
            old = G.same_period(state["lines"], q)
            if old is not None:
                if old["compared"] == q["compared"] and old["project"] == q["project"]:
                    raise ValueError(f"This comparison ({G.period(q)}) is in the register already.")
                say = lambda v: f"{v['whole']['dug_m3']:,.0f} m³ dug, {v['whole']['put_m3']:,.0f} m³ put down"
                if not messagebox.askyesno(self.title, f"The register already has {G.period(q)}:\n{say(old)}.\n\nReplace it by the comparison of step 8?\n{say(q)}.\n\n"
                                                       "The old figures stay in the project's history.", parent=self):
                    return
            state["lines"] = G.put_in(state["lines"], q, replace=old is not None)
            ss.save_register(state, "add" if old is None else "replace", dict(self._figures(q), **({"before": self._figures(old)} if old else {})))
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"{G.period(q)} is in the quantity register: {q['whole']['dug_m3']:,.0f} m³ dug, {q['whole']['put_m3']:,.0f} m³ put down.")
        self.shell.show("survey_register")

    def take_in(self):
        """The lines of another project of the same site. The other project is only read."""
        if not self._free():
            return
        path = filedialog.askopenfilename(parent=self, title="Choose the other survey project of this site", filetypes=[("Survey project", "*.mpsurvey"), ("All files", "*.*")])
        if not path:
            return
        try:
            if Path(path).resolve() == Path(self.ss.project.path).resolve():
                raise ValueError("This is the project that is open. Choose the other one.")
            state, theirs = self.ss.register(), G.read_project(path)
            state["lines"], new, other = G.merge(state["lines"], theirs["lines"])
            weights = {k: v for k, v in theirs["weights"].items() if k not in state["weights"]}
            state["weights"].update(weights)
            if new or weights:
                self.ss.save_register(state, "take-in", {"project": Path(path).stem, "new": new, "kept_own": other, "weights": weights})
            typed = self.ss.take_in_books(theirs["books"], Path(path).stem)
        except Exception as exc:
            self._error(exc)
            return
        text = f"{new} line{'s' * (new != 1)} taken in from {Path(path).stem}." if new else f"Nothing new in {Path(path).stem}: every period is here already."
        if typed:
            text += f" The books of {typed} month{'s' * (typed != 1)} came with them (step 11)."
        if other:
            messagebox.showwarning(self.title, f"{text}\n\nThese periods are in both registers with other figures. Those of this project were kept:\n" + "\n".join(other[:12]), parent=self)
        self.app.status.set(text)
        self.shell.refresh()

    def toggle(self):
        """Leave a line out of the sums, with a reason that is printed, or take it back in."""
        state = self._state() if self.table.selection() else None
        q = self._chosen(state) if state else None
        if q is None:
            return
        why = ""
        if q["use"]:
            why = (simpledialog.askstring(self.title, f"Why is {G.period(q)} left out of the sums? The reason is printed in the report.", parent=self) or "").strip()
            if not why:
                return
        state["lines"] = [dict(v, use=not v["use"], reason=why) if v["id"] == q["id"] else v for v in state["lines"]]
        self.ss.save_register(state, "leave-out" if why else "take-back", dict(self._figures(q), reason=why))
        self.shell.refresh()

    def remove(self):
        state = self._state() if self.table.selection() else None
        q = self._chosen(state) if state else None
        if q is None or not messagebox.askyesno(self.title, f"Remove {G.period(q)} ({q['whole']['dug_m3']:,.0f} m³ dug, {q['whole']['put_m3']:,.0f} m³ put down) from the register?\n\n"
                                                            "To keep it but not count it, leave it out instead. The figures stay in the project's history.", parent=self):
            return
        state["lines"] = [v for v in state["lines"] if v["id"] != q["id"]]
        self.ss.save_register(state, "remove", self._figures(q))
        self.shell.refresh()

    def set_weight(self):
        """The t/m³ of the area shown; False when it cannot be read."""
        if not self._free():
            return False
        k, state = self._keys.get(self.area.get(), G.SITE), self.ss.register()
        try:
            v = number(self.weight, "Weight of what is dug")
            if v is not None and not 0.5 <= v <= 8:
                raise ValueError("The weight must lie between 0.5 and 8 t/m³. Limestone in the ground is about 2.4 to 2.7.")
        except Exception as exc:
            self._error(exc)
            return False
        if v != state["weights"].get(k):
            state["weights"].pop(k, None)
            if v is not None:
                state["weights"][k] = v
            self.ss.save_register(state, "weight", {"area": self.area.get(), "t_per_m3": v})
        self.shell.refresh()
        return True

    def _other_area(self):
        self._load_weight()
        self.refresh()

    def _load_weight(self):
        w = self.ss.register()["weights"].get(self._keys.get(self.area.get(), G.SITE)) if self.ss.active else None
        self.weight.set("" if w is None else f"{w:g}")

    def _planned(self):
        """What the plan of step 7 digs by year (survey.register.planned), or None."""
        plan = self.ss.yearplan()
        pit = next((f.name for f in self.ss.project.features() if plan and f.uid == plan["pit"]), None)
        return G.planned(plan, pit)

    def save_csv(self):
        state = self._state()
        if not state or not self.set_weight():
            return
        from survey.registersheet import csv_rows
        folder = self.ss.project.folder / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"quantity_register_{time.strftime('%Y%m%d-%H%M%S')}.csv"
        try:
            _write_csv(out, *csv_rows(self.ss.register()))
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"Saved {out}")
        open_path(folder, self)

    def make_report(self):
        state = self._state()
        if not state or not self.set_weight():
            return
        ss = self.ss
        try:
            self.sheet_fields.save()
            sheet = ss.sheet()
            data = dict(state=ss.register(), when=time.strftime("%d-%m-%Y"), sheet=sheet, names=SheetFields.FIELDS, planned=self._planned())
        except Exception as exc:
            self._error(exc)
            return
        out = ss.project.folder / "reports" / f"quantity_register_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey.registersheet import write

            def tick(f):
                token.check()
                progress(0.1 + 0.9 * f, "Quantity register: writing the report…")
            return write(out, data, tick)

        def done(res):
            self.app.status.set(f"Saved {res[0]}: {len(res[1])} pages. {SheetFields.missing(dict(sheet, survey_date='x'))}")
            open_path(res[0], self)
        self.app._run(work, done, on_stop=self._stop)

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        self.sheet_fields.load()
        state = ss.register() if ss.active else {"lines": [], "weights": {}}
        lines, path = state["lines"], ss.project.path if ss.active else None
        self._keys, names = {ALL: G.SITE}, G.names(lines)
        for k, t in names:
            self._keys[t] = k
        if any(q["rest"] for q in lines):
            self._keys[OUTSIDE] = G.REST
        self.area_box.configure(values=tuple(self._keys))
        if path != self._proj or self.area.get() not in self._keys:             # another project: nothing carried over
            self._proj = path
            self.area.set(ALL)
            self._load_weight()
        rec = ss.comparison() if ss.active else None
        new = self._open_comparison()
        self.waiting.configure(text=(
            "" if not ss.active else "Nothing is compared in step 8 yet." if rec is None else
            f"The comparison of step 8 ({new['record']['earlier']['date']} to {new['record']['later']['date']}: {new['record']['whole']['dug_m3']:,.0f} m³ dug, "
            f"{new['record']['whole']['put_m3']:,.0f} m³ put down) is not in the register yet." if new else
            "The comparison of step 8 is out of date: compare again before adding it." if rec["stale"] else "The comparison of step 8 is in the register."))
        sig = repr((path, state, self.area.get(), self.unit.get()))
        if sig == self._shown:
            return
        self._shown = sig
        from survey.registersheet import _net, _signed, _sure, _tonnes
        n = lambda v: "—" if v is None else f"{v:,.0f}"
        k = self._keys[self.area.get()]
        w, keep = state["weights"].get(k), self.table.selection()
        for t in (self.table, self.sums):
            t.delete(*t.get_children())
        for i, r in enumerate(G.rows(lines, k)):
            a, b, d = G.says(r["from"]), G.says(r["to"]), f"{r['days']:,}"
            q = r.get("figures")
            if r["gap"]:
                self.table.insert("", "end", iid=f"gap{i}", values=(a, b, d, "", "", "", "", "", "NOT SURVEYED"))
            elif q is None:
                self.table.insert("", "end", iid=r["id"], values=(a, b, d, "—", "—", "—", "—", "—", "this area was not in it"))
            else:
                self.table.insert("", "end", iid=r["id"], values=(a, b, d, n(q["dug_m3"]), n(q["put_m3"]), _signed(_net(q)), _sure(q["sure_m3"]), _tonnes(q, w),
                                                                  "yes" if r["counted"] else f"no: {r['why']}"))
        if keep and self.table.exists(keep[0]):
            self.table.selection_set(keep[0])
        for r in G.by(lines, k, UNITS[self.unit.get()]):
            self.sums.insert("", "end", values=(r["label"], n(r["dug_m3"]), n(r["put_m3"]), _signed(_net(r)), _sure(r["sure_m3"]), _tonnes(r, w), G.basis(r)))
        notes = G.findings(lines)
        bad = any("NOT SURVEYED" in t or "MORE than" in t for t in notes)
        self.head.configure(text=G.headline(lines), bg="#fff4e5" if bad else "#eef5f6", fg="#7a3d00" if bad else "#18333b")
        self.notes.configure(text="\n".join("• " + t for t in notes))

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        if self._open_comparison() is not None:
            return "Add the comparison of step 8", self.add
        if self.ss.register()["lines"]:
            return "Make the register report", self.make_report
        return "Go to Two surveys", lambda: self.shell.show("survey_compare")
