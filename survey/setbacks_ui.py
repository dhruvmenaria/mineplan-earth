"""The 'Distance checks' step: say what each road, building and water feature is, then check a working against the
published distances and the lease boundary. Nothing here is an approval; the Qualified Person decides."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk

from guided_ui import Page, open_path
from survey import setbacks as S
from survey.ui import _scroll_body

UNSTATED = "(not stated)"
COLOURS = {S.TOO_CLOSE: "#b71c1c", S.CONFIRM: "#8a4b00", S.NO_RULE: "#8a4b00", S.OK: "#1b5e20"}


class SurveySetbacksPage(Page):
    title = "Distance checks"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        self.run = None                       # {'uid', 'name', 'sig', 'rows', …}: of this session, never carried over
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "Is a pit too close to a road, a building, water or the lease boundary? The distances are those written in the "
            "rules named on each line. Draw and accept those features in Map & review first: roads along their outer edge (as "
            "polygons), or as lines with a width; buildings round their base. What is not drawn is not checked. A permission "
            "can allow less, and a Qualified Person must confirm every line.")).pack(anchor="w", pady=(2, 8))
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Label(r, text="Rules").pack(side="left")
        self.rules = tk.StringVar()
        w = ttk.Combobox(r, textvariable=self.rules, values=list(S.RULES), state="readonly", width=40)
        w.pack(side="left", padx=6)
        ttk.Label(r, text="Doubt margin (m)").pack(side="left", padx=(10, 4))
        self.margin = tk.StringVar(value="1")
        ttk.Entry(r, textvariable=self.margin, width=6).pack(side="left")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Label(r, text="Lease barrier (m, optional)").pack(side="left")
        self.barrier = tk.StringVar()
        ttk.Entry(r, textvariable=self.barrier, width=6).pack(side="left", padx=6)
        ttk.Label(r, text="where this figure comes from").pack(side="left", padx=(4, 4))
        self.source = tk.StringVar()
        ttk.Entry(r, textvariable=self.source, width=38).pack(side="left")

        k = ttk.LabelFrame(b, text="What each feature is", padding=8)
        k.pack(fill="x", pady=(10, 0))
        self.feats = ttk.Treeview(k, columns=("name", "category", "kind", "width"), show="headings", height=5, selectmode="browse")
        for c, t, n in (("name", "Feature", 220), ("category", "Category", 200), ("kind", "It is a", 220), ("width", "Width", 80)):
            self.feats.heading(c, text=t)
            self.feats.column(c, width=n, stretch=c == "name")
        self.feats.pack(fill="x")
        self.feats.bind("<<TreeviewSelect>>", lambda e: self._pick())
        r = ttk.Frame(k)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Label(r, text="The selected feature is a").pack(side="left")
        self.kind = tk.StringVar(value=UNSTATED)
        ttk.Combobox(r, textvariable=self.kind, values=(UNSTATED, *S.KINDS), state="readonly", width=26).pack(side="left", padx=6)
        ttk.Label(r, text="full width (m, for a line)").pack(side="left", padx=(6, 4))
        self.width = tk.StringVar()
        ttk.Entry(r, textvariable=self.width, width=7).pack(side="left")
        ttk.Button(r, text="Set", command=self.set_kind).pack(side="left", padx=8)

        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(12, 0))
        ttk.Label(r, text="Working (pit) to check").pack(side="left")
        self.working = tk.StringVar()
        self.working_box = ttk.Combobox(r, textvariable=self.working, state="readonly", width=48)
        self.working_box.pack(side="left", padx=6)
        ttk.Button(r, text="Check distances", command=self.check).pack(side="left")
        self._workings = {}
        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(8, 4))
        self.rows = ttk.Treeview(b, columns=("status", "name", "kind", "gap", "need", "why"), show="headings", height=7,
                                 selectmode="browse")
        for c, t, n in (("status", "Result", 110), ("name", "Feature", 130), ("kind", "It is a", 140), ("gap", "Measured", 75),
                        ("need", "Rule asks", 75), ("why", "Why", 330)):
            self.rows.heading(c, text=t)
            self.rows.column(c, width=n, stretch=c == "why")
        for s, c in COLOURS.items():
            self.rows.tag_configure(s, foreground=c)
        self.rows.pack(fill="x")
        self.rows.bind("<<TreeviewSelect>>", lambda e: self._explain())
        self.rows.bind("<Double-1>", lambda e: self.show_on_map())
        self.line = ttk.Label(b, wraplength=860, justify="left")
        self.line.pack(anchor="w", pady=(4, 0))
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Show the part that is too close on the map", command=self.show_on_map).pack(side="left")
        ttk.Button(r, text="Save as CSV", command=self.save_csv).pack(side="left", padx=6)
        self._shown, self._proj = None, None

    # ------------------------------------------------------------------ helpers
    def _error(self, text):
        messagebox.showerror("Distance checks", str(text), parent=self)

    @staticmethod
    def _number(var, name):
        t = var.get().strip()
        try:
            return float(t) if t else None
        except ValueError:
            raise ValueError(f"{name}: '{t}' is not a number (use a dot for decimals).") from None

    def _sig(self):
        """What a check depends on: when any of it changes, the shown result no longer holds."""
        ss = self.ss
        if not ss.active:
            return None
        return (str(ss.project.path), str(ss.positioning_key()), str(ss.project.get("setbacks")),
                tuple((f.uid, f.status, f.category, str(f.coords), str(f.holes)) for f in ss.project.features()))

    def mark(self):
        if not self.run or self.run["sig"] != self._sig():
            return ""
        c = self.run["counts"]
        return f"⚠ {c[S.TOO_CLOSE]}" if c[S.TOO_CLOSE] else "?" if c[S.CONFIRM] or c[S.NO_RULE] else ""

    # ------------------------------------------------------------------ actions
    def set_kind(self):
        sel = self.feats.selection()
        if self.app.busy or not (sel and self.ss.active):
            return
        try:
            kind = self.kind.get()
            self.ss.set_setback_kind(sel[0], "" if kind == UNSTATED else kind, self._number(self.width, "Width"))
        except Exception as exc:
            self._error(exc)
            return
        self.shell.refresh()

    def check(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        try:
            if self.rules.get() not in S.RULES:
                raise ValueError("Choose which rules apply: the lease's mineral (minor or major) decides it.")
            uid = self._workings.get(self.working.get())
            if uid is None:
                raise ValueError("Draw the pit as a polygon and accept it in Map & review, then choose it here.")
            margin, barrier = self._number(self.margin, "Doubt margin"), self._number(self.barrier, "Lease barrier")
            margin = 0.0 if margin is None else margin
            ss.save_setbacks(rules=self.rules.get(), margin=margin, barrier=barrier, barrier_source=self.source.get().strip())
            working, near, frame, to_pixels = ss.setback_inputs(uid)
            args = dict(frame=frame, margin=margin, barrier=barrier, barrier_source=self.source.get())
        except Exception as exc:
            self._error(exc)
            return
        rules, sig, name = self.rules.get(), self._sig(), ss.project.feature(uid).name

        def work(token, log, progress):
            progress(0.3, "Distance checks: measuring…")
            res = S.check(working, near, rules, **args)
            for r in res["rows"]:
                r["zone_m2"] = r["zone"].area if r["zone"] is not None else 0.0
                r["zone"] = to_pixels(r["zone"]) if r["zone"] is not None else None
            return res

        def done(res):
            self.run = dict(res, uid=uid, name=name, sig=sig)
            c = res["counts"]
            self.app.status.set(f"{name}: {c[S.TOO_CLOSE]} too close, {c[S.CONFIRM] + c[S.NO_RULE]} to confirm, {c[S.OK]} OK")
            self.shell.refresh()
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def _row(self):
        sel = self.rows.selection()
        return next((r for r in self.run["rows"] if sel and r["uid"] == sel[0]), None) if self.run else None

    def show_on_map(self):
        r = self._row()
        if r is None or not self.ss.active:
            return
        if self.run["sig"] != self._sig():
            self._error("Something changed since this check: check again first.")
            return
        mp = self.shell.pages["survey_map"]
        self.shell.show("survey_map")
        mp.select(self.run["uid"])
        mp.zoom_to()
        parts = [p for p in getattr(r["zone"], "geoms", [r["zone"]]) if p is not None and p.geom_type == "Polygon"]
        rings = [[list(c) for c in ring.coords[:-1]] for p in parts for ring in (p.exterior, *p.interiors)]
        if rings:
            mp.view.set_compare({"uid": self.run["uid"], "outer": rings[0], "holes": rings[1:]})
            mp.set_status(f"Cyan dotted: the part of {self.run['name']} that is too close to {r['name']} "
                          f"({r['zone_m2']:,.0f} m²). Selecting another feature hides it.")
        else:
            mp.set_status(f"{r['name']}: {r['status']}; no part of {self.run['name']} is inside the distance.")

    def save_csv(self):
        if not self.run or self.run["sig"] != self._sig():
            messagebox.showinfo("Distance checks", "Check the distances first.", parent=self)
            return
        from survey.terrain_ui import _write_csv
        folder = self.ss.project.folder / "checks"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"distances_{self.run['uid']}_{time.strftime('%Y%m%d-%H%M%S')}.csv"
        rows = [[r["status"], r["name"], r["kind"], r["gap_m"], r["need_m"], r["clause"], r["why"], r["zone_m2"]]
                for r in self.run["rows"]]
        _write_csv(out, ["result", "feature", "kind", "measured_m", "rule_asks_m", "rule", "why", "area_too_close_m2"],
                   rows + [["NOTE", w] for w in (f"Working: {self.run['name']}. Rules: {self.run['rules']}.",
                                                 *self.run["warnings"], "Not an approval: a Qualified Person must confirm.")])
        self.app.status.set(f"Saved {out}")
        open_path(folder, self)

    # ------------------------------------------------------------------ display
    def _pick(self):
        sel = self.feats.selection()
        if sel and self.ss.active:
            k = self.ss.setback_state()["kinds"].get(sel[0], {})
            self.kind.set(k.get("kind") or UNSTATED)
            self.width.set(f"{k['width_m']:g}" if k.get("width_m") else "")

    def _explain(self):
        r = self._row()
        self.line.configure(text="" if r is None else f"{r['name']}: {r['status']}. {r['clause'] or 'No rule read'}. {r['why']}")

    def refresh(self):
        ss = self.ss
        path = ss.project.path if ss.active else None
        if path != self._proj:                          # another project: nothing carried over
            self._proj, self.run, self._shown = path, None, None
            st = ss.setback_state()
            self.rules.set(st["rules"])
            self.margin.set(f"{st['margin']:g}")
            self.barrier.set("" if st["barrier"] is None else f"{st['barrier']:g}")
            self.source.set(st["barrier_source"])
            self.kind.set(UNSTATED)
            self.width.set("")
        sig = self._sig()
        fresh = bool(self.run) and self.run["sig"] == sig
        state = (sig, id(self.run), fresh)
        if state == self._shown:
            return
        self._shown = state
        feats = ss.project.features("accepted") if ss.active else []
        kinds = ss.setback_state()["kinds"]
        keep = self.feats.selection()
        self.feats.delete(*self.feats.get_children())
        for f in feats:
            k = kinds.get(f.uid, {})
            if f.category in S.UNSTATED or k.get("kind") or f.kind == "polygon":
                shown = k.get("kind") or ("NOT STATED" if f.category in S.UNSTATED else "—")
                self.feats.insert("", "end", iid=f.uid, values=(f.name, f.category, shown,
                                                                f"{k['width_m']:g} m" if k.get("width_m") else ""))
        if keep and self.feats.exists(keep[0]):
            self.feats.selection_set(keep[0])
        self._workings = {f"{f.name}  ({f.category or 'no category'})  {f.uid[:4]}": f.uid for f in feats if f.kind == "polygon"
                          and kinds.get(f.uid, {}).get("kind") != S.LEASE}
        self.working_box.configure(values=list(self._workings))
        if self.working.get() not in self._workings:
            pits = [k for k in self._workings if ss.WORKED in k]
            self.working.set((pits or list(self._workings) or [""])[0])
        self.rows.delete(*self.rows.get_children())
        self.line.configure(text="")
        if not self.run:
            self.head.configure(text="Not checked yet.", bg="#eef5f6", fg="#18333b")
            return
        c = self.run["counts"]
        for r in self.run["rows"]:
            self.rows.insert("", "end", iid=r["uid"], tags=(r["status"],), values=(
                r["status"], r["name"], r["kind"], f"{r['gap_m']:.1f} m", "—" if r["need_m"] is None else f"{r['need_m']:g} m",
                r["why"]))
        bad = c[S.TOO_CLOSE] or c[S.CONFIRM] or c[S.NO_RULE] or not fresh
        self.head.configure(bg="#fff4e5" if bad else "#eef5f6", fg="#7a3d00" if bad else "#18333b", text="\n".join(
            (["⚠ OUT OF DATE: something changed since this check. Check again."] if not fresh else [])
            + [f"{self.run['name']}, {self.run['rules']}: {c[S.TOO_CLOSE]} too close, {c[S.CONFIRM]} to confirm, "
               f"{c[S.NO_RULE]} without a rule, {c[S.OK]} OK. Not an approval."] + ["• " + w for w in self.run["warnings"]]))

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        return "Check distances", self.check
