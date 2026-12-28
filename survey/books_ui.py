"""The 'Weighbridge check' step: the tonnes in the mine's books, typed for each month, beside the tonnes that follow from the quantity register of
step 10. Everything the figures rest on is stated here by the user; values from the year-wise plan are only offered."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk

from guided_ui import Page, open_path
from survey import books as B
from survey import register as G
from survey.register_ui import SurveyRegisterPage
from survey.terrain_ui import _write_csv
from survey.ui import SheetFields, _scroll_body
from survey.yearplan_ui import number

NO_STOCK = "(there is no stockpile)"


class SurveyBooksPage(Page):
    title = "Weighbridge check"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "Do the books agree with the survey? Type the tonnes of the weighbridge for each month. The survey's tonnes come from the quantity register (step 10): what was dug in the "
            "pit, less the waste, times the t/m³. Only whole months with a survey at both ends are compared. A difference does not say who is wrong; it says where to look.")).pack(
                anchor="w", pady=(2, 8))
        self.vars = {k: tk.StringVar() for k in ("pit", "density", "basis", "waste", "dump", "swell", "stock", "stock_density", "limit")}
        f = ttk.LabelFrame(b, text="What the figures rest on", padding=8)
        f.pack(fill="x")
        self.boxes = {}

        def box(row, col, key, values=(), width=32):
            c = ttk.Combobox(f, textvariable=self.vars[key], values=values, state="readonly", width=width)
            c.grid(row=row, column=col, sticky="w", padx=6, pady=2)
            self.boxes[key] = c

        def typed(row, text, key):
            ttk.Label(f, text=text).grid(row=row, column=2, sticky="e", padx=(12, 0))
            ttk.Entry(f, textvariable=self.vars[key], width=7).grid(row=row, column=3, sticky="w", padx=6)
        for i, t in enumerate(("The pit", "The books hold", "Waste to take off", "The dump", "The stockpile (for despatches)")):
            ttk.Label(f, text=t).grid(row=i, column=0, sticky="w")
        box(0, 1, "pit")
        typed(0, "mineral in the ground, t/m³", "density")
        box(1, 1, "basis", tuple(B.WHAT.values()))
        typed(1, "difference still in order, % (blank = none)", "limit")
        box(2, 1, "waste", tuple(B.WASTE.values()))
        box(3, 1, "dump")
        typed(3, "swell factor", "swell")
        box(4, 1, "stock")
        typed(4, "stockpile, loose, t/m³", "stock_density")
        r = ttk.Frame(f)
        r.grid(row=5, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Button(r, text="Use these values", command=self.apply).pack(side="left")
        self.offer = ttk.Label(r, style="Muted.TLabel", wraplength=640, justify="left")
        self.offer.pack(side="left", padx=8)

        f = ttk.LabelFrame(b, text="The books: choose a month, type its tonnes, press Enter", padding=8)
        f.pack(fill="x", pady=(10, 0))
        self.months = SurveyRegisterPage._tree(f, (("label", "Month", 150), ("t", "Tonnes in the books", 140), ("waste", "Waste (m³ in the ground)", 160), ("why", "What the register holds", 220)), 7, "browse")
        self.months.bind("<<TreeviewSelect>>", lambda _e: self._chosen_month())
        r = ttk.Frame(f)
        r.pack(anchor="w", pady=(6, 0))
        self.t, self.waste = tk.StringVar(), tk.StringVar()
        ttk.Label(r, text="Tonnes").pack(side="left")
        self.t_entry = ttk.Entry(r, textvariable=self.t, width=12)
        self.t_entry.pack(side="left", padx=(4, 12))
        ttk.Label(r, text="Waste, m³ in the ground").pack(side="left")
        self.waste_entry = ttk.Entry(r, textvariable=self.waste, width=12)
        self.waste_entry.pack(side="left", padx=(4, 12))
        for e in (self.t_entry, self.waste_entry):
            e.bind("<Return>", lambda _e: self.set_month())
        ttk.Button(r, text="Set for the chosen month", command=self.set_month).pack(side="left")

        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(10, 0))
        self.table = SurveyRegisterPage._tree(b, (("label", "Months", 160), ("dug", "Dug (m³)", 80), ("waste", "Waste (m³)", 80), ("stock", "Stock grew by (t)", 105), ("due", "Survey (t)", 85),
                                                  ("sure", "± (t)", 65), ("books", "Books (t)", 85), ("diff", "Difference (t)", 95), ("why", "Difference, %", 170)), 8, "none")
        self.notes = ttk.Label(b, wraplength=860, justify="left")
        self.notes.pack(anchor="w", pady=(8, 0))
        self.sheet_fields = SheetFields(b, self.ss)
        self.sheet_fields.pack(anchor="w", pady=(10, 0))
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Make the report (PDF)", command=self.make_report).pack(side="left")
        ttk.Button(r, text="Save CSV", command=self.save_csv).pack(side="left", padx=6)
        self._from, self._shown, self._names = None, None, {}

    # ------------------------------------------------------------------ helpers
    def _error(self, text):
        messagebox.showerror(self.title, str(text), parent=self)

    def _stop(self, status, msg):
        self._error((msg or status).splitlines()[0])

    def _free(self):
        return self.ss.active and not self.app.busy

    def _offered(self):
        """Values stated for the year-wise plan, to begin with; nothing else is known."""
        plan = self.ss.yearplan() if self.ss.active else None
        if not plan:
            return {}
        names = {f.uid: G.key(f.name) for f in self.ss.project.features()}
        d = plan["design"]
        got = {"pit": names.get(plan["pit"]), "density": d.get("density"), "dump": names.get(plan.get("dump")), "swell": d.get("swell")}
        return {k: v for k, v in got.items() if v is not None and (k in ("density", "swell") or v in self._names.values())}

    def _typed(self):
        """The stated values as they stand in the boxes, checked."""
        name, back = lambda k: self._names.get(self.vars[k].get()), lambda of, k: next((c for c, t in of.items() if t == self.vars[k].get()), None)
        s = {"pit": name("pit"), "density": number(self.vars["density"], "Weight of the mineral in the ground"), "basis": back(B.WHAT, "basis"), "waste": back(B.WASTE, "waste"),
             "dump": name("dump"), "swell": number(self.vars["swell"], "Swell factor"), "stock": "" if self.vars["stock"].get() == NO_STOCK else name("stock"),
             "stock_density": number(self.vars["stock_density"], "Weight of the stockpile"), "limit": number(self.vars["limit"], "Difference still in order")}
        return B.check(s)

    def _overlaps(self, s):
        """Sentences about areas that lie on one another now."""
        shapes = {}
        for f in self.ss.project.features("accepted"):
            if f.kind == "polygon":
                k = G.key(f.name)
                shapes[k] = shapes[k].union(f.geometry()) if k in shapes else f.geometry()
        use = [k for k in B.used(s).values() if k in shapes]
        names = {v: k for k, v in self._names.items()}
        return [f"{names.get(p, p)} and {names.get(q, q)} lie partly on one another: what is dug or put down there counts in both. Draw them apart and compare the surveys again."
                for i, p in enumerate(use) for q in use[i + 1:] if shapes[p].intersection(shapes[q]).area > 0.02 * min(shapes[p].area, shapes[q].area)]

    def _data(self):
        """What the engine, the report and the CSV work with, or None when nothing is stated or registered yet."""
        if not self.ss.active:
            return None
        lines, state = self.ss.register()["lines"], self.ss.books()
        return dict(lines=lines, state=state, extra=self._overlaps(state["set"])) if lines and state["set"] else None

    def mark(self):
        data = self._data()
        if data is None:
            return ""
        res = B.compare(data["lines"], data["state"])
        return "" if res["total"] is None else "⚠" if B.over(res["total"], res["set"].get("limit")) else "✓"

    # ------------------------------------------------------------------ actions
    def apply(self):
        """Take the stated values; False when something is missing."""
        if not self._free():
            return False
        try:
            if not self.ss.register()["lines"]:
                raise ValueError("The quantity register is empty. Compare two surveys in step 8 and keep the comparison in step 10 first.")
            s = self._typed()
        except Exception as exc:
            self._error(exc)
            return False
        state = self.ss.books()
        if s != state["set"]:
            self.ss.save_books(dict(state, set=s), "values", s)
        self.shell.refresh()
        return True

    def _chosen_month(self):
        sel = self.months.selection()
        v = self.ss.books()["months"].get(sel[0], {}) if sel and self.ss.active else {}
        for var, k in ((self.t, "t"), (self.waste, "waste_m3")):
            var.set("" if v.get(k) is None else f"{v[k]:.10g}")

    def set_month(self):
        """Keep the tonnes (and the waste) of the chosen month and go on to the next one. Blank takes a figure away."""
        sel = self.months.selection()
        if not self._free():
            return
        try:
            if not sel:
                raise ValueError("Choose a month in the list first.")
            t, waste = number(self.t, "Tonnes"), number(self.waste, "Waste")
            B.check_month(t, waste)
        except Exception as exc:
            self._error(exc)
            return
        k, state = sel[0], self.ss.books()
        now = {} if t is None and waste is None else {"t": t, "waste_m3": waste}
        if now != state["months"].get(k, {}):
            before = state["months"].pop(k, None)
            if now:
                state["months"][k] = now
            self.ss.save_books(state, "month", {"month": k, "before": before, "after": now or None})
        self.shell.refresh()
        after = self.months.next(k)
        self.months.selection_set(after or k)
        self.months.see(after or k)
        self._chosen_month()
        self.t_entry.focus_set()

    def _ready(self):
        """The data for a report, after taking what stands in the boxes."""
        if not self._free() or not self.apply():
            return None
        return self._data()

    def save_csv(self):
        data = self._ready()
        if not data:
            return
        from survey.booksheet import csv_rows
        folder = self.ss.project.folder / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"survey_and_books_{time.strftime('%Y%m%d-%H%M%S')}.csv"
        try:
            _write_csv(out, *csv_rows(data))
        except Exception as exc:
            self._error(exc)
            return
        self.app.status.set(f"Saved {out}")
        open_path(folder, self)

    def make_report(self):
        data = self._ready()
        if not data:
            return
        ss = self.ss
        self.sheet_fields.save()
        sheet = ss.sheet()
        data.update(when=time.strftime("%d-%m-%Y"), sheet=sheet, names=SheetFields.FIELDS)
        out = ss.project.folder / "reports" / f"survey_and_books_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey.booksheet import write

            def tick(f):
                token.check()
                progress(0.1 + 0.9 * f, "Weighbridge check: writing the report…")
            return write(out, data, tick)

        def done(res):
            self.app.status.set(f"Saved {res[0]}: {len(res[1])} pages. {SheetFields.missing(dict(sheet, survey_date='x'))}")
            open_path(res[0], self)
        self.app._run(work, done, on_stop=self._stop)

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        self.sheet_fields.load()
        lines = ss.register()["lines"] if ss.active else []
        state = ss.books()
        self._names = {t: k for k, t in G.names(lines)}
        for k in ("pit", "dump"):
            self.boxes[k].configure(values=tuple(self._names))
        self.boxes["stock"].configure(values=(NO_STOCK, *self._names))
        offered = {} if state["set"] else self._offered()
        now = repr((ss.project.path if ss.active else None, state["set"], offered, sorted(self._names)))
        if now != self._from:                           # another project, or other stated values: nothing carried over
            self._from = now
            s, back = state["set"] or offered, {k: t for t, k in self._names.items()}
            for k in ("density", "swell", "stock_density", "limit"):
                self.vars[k].set("" if s.get(k) is None else f"{s[k]:g}")
            for k in ("pit", "dump", "stock"):
                self.vars[k].set(back.get(s.get(k), NO_STOCK if k == "stock" and s.get(k) == "" else ""))
            self.vars["basis"].set(B.WHAT.get(s.get("basis"), ""))
            self.vars["waste"].set(B.WASTE.get(s.get("waste"), ""))
        self.offer.configure(text="Taken from the plan of step 7, to begin with: check them." if offered else "")
        data = self._data()
        sig = repr((ss.project.path if ss.active else None, lines, state, data and data["extra"]))
        if sig == self._shown:
            return
        self._shown = sig
        from survey.registersheet import _signed, _sure
        n = lambda v: "—" if v is None else f"{v:,.0f}"
        keep = self.months.selection()
        for t in (self.months, self.table):
            t.delete(*t.get_children())
        for k, what in B.months(lines):
            v = state["months"].get(k, {})
            self.months.insert("", "end", iid=k, values=(B.month_name(k), n(v.get("t")), n(v.get("waste_m3")), what))
        if keep and self.months.exists(keep[0]):
            self.months.selection_set(keep[0])
        self._chosen_month()
        if data is None:
            self.head.configure(text="The quantity register is empty: compare two surveys in step 8 and keep the comparison in step 10." if not lines else
                                "State what the figures rest on, then type the tonnes of the books.", bg="#eef5f6", fg="#18333b")
            self.notes.configure(text="")
            return
        res = B.compare(lines, state)
        limit = res["set"].get("limit")
        for r in [*res["rows"], *([res["total"]] if res["total"] and len(res["rows"]) > 1 else [])]:
            far = B.over(r, limit)
            self.table.insert("", "end", values=(r["label"], n(r["dug_m3"]), n(r["waste_m3"]), _signed(r["stock_t"]), n(r["due_t"]), _sure(r["sure_t"]), n(r["books_t"]), _signed(r["diff_t"]),
                                                 f"not compared: {r['why']}" if r["why"] else B.pct(r["pct"]) + ("" if far is None else "  MORE than the limit" if far else "  within the limit")))
        bad = res["total"] is None or bool(B.over(res["total"], limit))
        self.head.configure(text=B.headline(res), bg="#fff4e5" if bad else "#eef5f6", fg="#7a3d00" if bad else "#18333b")
        self.notes.configure(text="\n".join("• " + t for t in B.findings(res, lines, data["extra"])))

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        if not self.ss.register()["lines"]:
            return "Go to the quantity register", lambda: self.shell.show("survey_register")
        if self.ss.books()["set"]:
            return "Make the report", self.make_report
        return "Use these values", self.apply
