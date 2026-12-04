"""The signature review workspace: one panel used by the guided Review step and by the IBM window.

Left: the unresolved signatures of one job (kind of object, items, plates, the category assigned so far). Right: the
selected row's preview picture and its evidence (type, layer, colour, line type, pattern / block, plates and handles).
Below: Category, Scope, Assign to selected, Leave unresolved, Decided by, the pending count and the two save actions.

Selecting rows decides nothing. A row is decided only when a category is assigned to it; one category for several
rows asks for a confirmation that names what the rows cover. Saving goes through ibm_review.save_decisions (the user's
decision store; rule-library files are only read) and returns its SaveSummary to the owner of the panel.
"""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import ibm_review
from ui_layout import FlowRow

PREVIEW_PX = 300


class SignatureReviewPanel(ttk.Frame):
    COLUMNS = ("items", "type", "layer", "colour", "linetype", "pattern/block", "plates", "category", "scope")

    def __init__(self, master, rows, rules_path, out_dir=None, on_saved=None, on_pending=None, messages=None,
                 rebuild_label="Save decisions and rebuild export"):
        super().__init__(master)
        if isinstance(rows, ibm_review.Review):
            out_dir = out_dir or rows.output_dir
            rows = rows.rows
        self.rules_path = rules_path
        rules, self.sources = ibm_review.effective_rules(rules_path)
        self.rows = [dict(r, feature=r.get("feature") or "", scope=r.get("scope") or "drawing") for r in rows]
        self.out_dir = Path(out_dir) if out_dir else None
        self.on_saved = on_saved
        self.on_pending = on_pending
        self.box = messages or messagebox          # the owner's message-box module (tests replace it)
        self.last_summary = None
        self._image = None
        keys = [""] + sorted(rules["features"])

        intro = ttk.Label(self, text="Each row is a kind of object (type, layer, colour, line type) that neither the plate index "
                                     "nor the rule library explains. Selecting rows decides nothing. Look at the preview and "
                                     "evidence, choose a category, press Assign to selected, and leave rows you are not sure "
                                     "about unresolved. Saved decisions change the export when it is rebuilt.", wraplength=900)
        intro.pack(side="top", anchor="w")
        self.bind("<Configure>", lambda e: intro.configure(wraplength=max(200, e.width - 24)), add="+")
        # the form is packed at the bottom before the table, so the table gives up space first and every control
        # stays visible at the default and minimum window sizes (validation F6); both rows wrap
        form = ttk.Frame(self)
        form.pack(side="bottom", fill="x", pady=(6, 0))
        self.form_row = row1 = FlowRow(form, gap=6)
        row1.pack(side="top", fill="x")
        row1.add(ttk.Button(row1, text="Preview", command=self._preview))
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Category:").pack(side="left")
        self.feat = ttk.Combobox(pair, values=keys, state="readonly", width=16)
        self.feat.pack(side="left", padx=4)
        row1.add(pair, gap_before=12)
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Scope:").pack(side="left")
        self.scope = ttk.Combobox(pair, values=["drawing", "template"], state="readonly", width=9)
        self.scope.set("drawing")
        self.scope.pack(side="left", padx=4)
        row1.add(pair, gap_before=12)
        self.assign_btn = row1.add(ttk.Button(row1, text="Assign to selected", command=self._set))
        self.clear_btn = row1.add(ttk.Button(row1, text="Leave unresolved", command=self._clear))
        self.pending = tk.StringVar()
        self.save_row = row2 = FlowRow(form, gap=6)
        row2.pack(side="top", fill="x", pady=(6, 0))
        pair = ttk.Frame(row2)
        ttk.Label(pair, text="Decided by:").pack(side="left")
        self.by = ttk.Entry(pair, width=18)
        self.by.pack(side="left", padx=4)
        row2.add(pair)
        self.save_only_btn = row2.add(ttk.Button(row2, text="Save decisions only", command=lambda: self._save(False)),
                                      gap_before=12)
        self.save_btn = row2.add(ttk.Button(row2, text=rebuild_label, style="Accent.TButton",
                                            command=lambda: self._save(True)))
        ttk.Label(form, textvariable=self.pending, foreground="#667b83").pack(side="top", anchor="w", pady=(4, 0))

        split = ttk.Panedwindow(self, orient="horizontal")
        split.pack(side="top", fill="both", expand=True, pady=(6, 0))
        table = ttk.Frame(split)
        split.add(table, weight=3)
        self.tree = ttk.Treeview(table, columns=self.COLUMNS, show="headings", height=6)
        for c in self.COLUMNS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width={"layer": 110, "category": 120, "plates": 110, "items": 55}.get(c, 75), minwidth=45)
        for i, r in enumerate(self.rows):
            self.tree.insert("", "end", iid=str(i), values=self._values(r))
        ys = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        side = ttk.Frame(split, padding=(8, 0, 0, 0))
        split.add(side, weight=2)
        self.picture = tk.Label(side, text="Select a row to see its preview.", bg="#181d22", fg="#cfe5e5",
                                width=40, height=12)
        self.picture.pack(side="top", fill="x")
        self.evidence = tk.Text(side, wrap="word", height=8, relief="flat", bg="#f8fbfc", font=("Consolas", 9))
        self.evidence.pack(side="top", fill="both", expand=True, pady=(6, 0))
        self.evidence.configure(state="disabled")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_selected())
        self._update_pending()

    # ------------------------------------------------------------------ rows
    @staticmethod
    def _values(r):
        return (r.get("count", ""), r.get("type", ""), r.get("layer", ""), r.get("aci", ""), r.get("lt_class", ""),
                r.get("pattern") or r.get("block") or "", ", ".join(r.get("plates") or {}),
                r.get("feature") or "— unresolved", r.get("scope", "drawing"))

    def _selected_rows(self):
        return [int(i) for i in self.tree.selection()]

    def assigned(self):
        return [r for r in self.rows if r.get("feature")]

    def _update_pending(self):
        chosen = self.assigned()
        items = sum(int(r.get("count") or 0) for r in chosen)
        left = len(self.rows) - len(chosen)
        self.pending.set((f"{len(chosen)} row(s) assigned ({items} item(s)) — not saved yet. " if chosen
                          else "No category assigned yet. ") + f"{left} row(s) will stay unresolved.")
        if self.on_pending is not None:
            self.on_pending(len(chosen))

    def _preview_path(self, r):
        p = (self.out_dir / r["preview"]) if (self.out_dir and r.get("preview")) else None
        return p if p is not None and p.exists() else None

    def _show_selected(self):
        sel = self._selected_rows()
        if not sel:
            return
        r = self.rows[sel[0]]
        handles = "; ".join(f"plate {k}: {', '.join(v[:8])}{' …' if len(v) > 8 else ''}" for k, v in (r.get("plates") or {}).items())
        text = [f"{len(sel)} row(s) selected." if len(sel) > 1 else "",
                f"Type: {r.get('type')}   Layer: {r.get('layer')}   Colour (ACI): {r.get('aci')}"
                + (f"   True colour: {r.get('true_color')}" if r.get("true_color") is not None else ""),
                f"Line type class: {r.get('lt_class')}   Pattern / block: {r.get('pattern') or r.get('block') or '—'}",
                f"Items: {r.get('count')} (counted per plate)   Plates: {', '.join(r.get('plates') or {}) or '—'}",
                f"Handles: {handles or '—'}",
                f"Decision so far: {r.get('feature') or 'unresolved'} (scope {r.get('scope', 'drawing')})"]
        self.evidence.configure(state="normal")
        self.evidence.delete("1.0", "end")
        self.evidence.insert("1.0", "\n".join(t for t in text if t))
        self.evidence.configure(state="disabled")
        p = self._preview_path(r)
        self._image = None
        if p is not None:
            try:
                img = tk.PhotoImage(file=str(p))
                factor = max(1, -(-max(img.width(), img.height()) // PREVIEW_PX))
                self._image = img.subsample(factor, factor) if factor > 1 else img
            except tk.TclError:
                self._image = None
        if self._image is not None:
            self.picture.configure(image=self._image, text="", width=0, height=0)
        else:
            self.picture.configure(image="", text="No preview picture for this row.\n(Convert with overlay pictures on.)",
                                   width=40, height=12)

    def _preview(self):
        sel = self.tree.selection()
        if not sel:
            return
        r = self.rows[int(sel[0])]
        p = self._preview_path(r)
        if p is None:
            self.box.showinfo("Preview", "No preview picture (run the conversion with overlay pictures switched on).\n\nHandles: "
                              + "; ".join(f"plate {k}: {', '.join(v[:12])}" for k, v in (r.get("plates") or {}).items()),
                              parent=self)
            return
        try:
            os.startfile(str(p))
        except (OSError, AttributeError):
            self.box.showinfo("Preview", str(p), parent=self)

    def _set(self):
        sel = self._selected_rows()
        if not sel:
            self.box.showinfo("Assign category", "Select one or more rows first.", parent=self)
            return
        feature, scope = self.feat.get(), self.scope.get() or "drawing"
        if not feature:
            self.box.showinfo("Assign category", "Choose a category first. Rows you are not sure about can stay unresolved.",
                              parent=self)
            return
        if len(sel) > 1:
            head, kinds = ibm_review.describe_assignment([self.rows[i] for i in sel])
            if not self.box.askyesno(
                    "Assign one category to several rows?",
                    f"Assign {feature} (scope: {scope}) to {head}?\n\n" + "\n".join(kinds) +
                    "\n\nCheck each row's preview first: different kinds of object rarely share one category.", parent=self):
                return
        for i in sel:
            self.rows[i]["feature"], self.rows[i]["scope"] = feature, scope
            self.tree.item(str(i), values=self._values(self.rows[i]))
        self._update_pending()
        self._show_selected()

    def _clear(self):
        for i in self._selected_rows():
            self.rows[i]["feature"] = ""
            self.tree.item(str(i), values=self._values(self.rows[i]))
        self._update_pending()
        self._show_selected()

    def _save(self, rebuild=True):
        if any(r.get("feature") and r.get("scope") == "template" for r in self.rows):
            if not self.box.askyesno("Template scope", "Some decisions are set to 'template': they will apply to EVERY drawing "
                                                       "converted with this rule library. Continue?", parent=self):
                return None
        try:
            summary = ibm_review.save_decisions(self.rules_path, self.rows, self.by.get())
        except (OSError, ValueError) as exc:
            self.box.showerror("Save decisions", str(exc), parent=self)
            return None
        self.last_summary = summary
        if not summary.saved:                    # never a "Saved" message for a save of nothing; the review stays open
            self.box.showwarning("Nothing saved", "\n".join(summary.lines()), parent=self)
            return summary
        if self.on_saved is not None:
            self.on_saved(summary, rebuild)
        return summary
