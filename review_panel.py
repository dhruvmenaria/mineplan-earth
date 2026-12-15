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

PREVIEW_PX = 380
ALL_KINDS = "all plate kinds"


class SignatureReviewPanel(ttk.Frame):
    COLUMNS = ("items", "type", "layer", "colour", "linetype", "pattern/block", "plates", "evidence", "category", "scope")

    def __init__(self, master, rows, rules_path, out_dir=None, on_saved=None, on_pending=None, messages=None,
                 rebuild_label="Save decisions and rebuild export", on_recheck=None):
        super().__init__(master)
        self.evidence_note = ""
        self.evidence_refused = False
        no_evidence = False
        if isinstance(rows, ibm_review.Review):
            out_dir = out_dir or rows.output_dir
            self.evidence_note = rows.evidence_note
            self.evidence_refused = rows.evidence_refused
            no_evidence = rows.evidence_dir is None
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
        self._pictures, self._pic = [], 0
        keys = [""] + sorted(rules["features"])

        intro = ttk.Label(self, text="Each row is one style of object nothing explains. Selecting it decides nothing: assign a "
                                     "category only when the pictures and evidence make you sure; leave the rest unresolved.",
                          wraplength=900)
        intro.pack(side="top", anchor="w")
        self.bind("<Configure>", lambda e: intro.configure(wraplength=max(200, e.width - 24)), add="+")
        # the form is packed at the bottom before the table, so the table gives up space first and every control
        # stays visible at the default and minimum window sizes (validation F6); both rows wrap
        form = ttk.Frame(self)
        form.pack(side="bottom", fill="x", pady=(6, 0))
        self.form_row = row1 = FlowRow(form, gap=6)
        row1.pack(side="top", fill="x")
        # (the export's whole-plate preview, when there is one, is shown in the picture area; _preview opens its file)
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Category:").pack(side="left")
        self.feat = ttk.Combobox(pair, values=keys, state="readonly", width=13)
        self.feat.pack(side="left", padx=4)
        row1.add(pair)
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Scope:").pack(side="left")
        self.scope = ttk.Combobox(pair, values=["drawing", "template"], state="readonly", width=8)
        self.scope.set("drawing")
        self.scope.pack(side="left", padx=4)
        row1.add(pair, gap_before=12)
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Applies on:").pack(side="left")
        self.kinds = ttk.Combobox(pair, values=[ALL_KINDS], state="readonly", width=17)
        self.kinds.set(ALL_KINDS)
        self.kinds.pack(side="left", padx=4)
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

        # three columns, so the rows, the picture and the evidence are all visible at 1366 × 768
        split = ttk.Panedwindow(self, orient="horizontal")
        split.pack(side="top", fill="both", expand=True, pady=(6, 0))
        self.split = split
        self._panes_set = False
        split.bind("<Configure>", lambda _e: self._allocate_panes(), add="+")
        table = ttk.Frame(split)
        split.add(table, weight=3)
        self.tree = ttk.Treeview(table, columns=self.COLUMNS, show="headings", height=6)
        for c in self.COLUMNS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width={"layer": 100, "category": 110, "plates": 70, "items": 45, "evidence": 85,
                                       "type": 85}.get(c, 60), minwidth=40)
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
        side = ttk.Frame(split, padding=(8, 0, 0, 0), width=PREVIEW_PX + 20)
        split.add(side, weight=0)
        self.side = side
        self.nav = nav = ttk.Frame(side)
        nav.pack(side="top", fill="x")
        self.prev_btn = ttk.Button(nav, text="◀", width=3, command=lambda: self._step(-1))
        self.prev_btn.pack(side="left")
        self.next_btn = ttk.Button(nav, text="▶", width=3, command=lambda: self._step(1))
        self.next_btn.pack(side="right")
        self.enlarge_btn = ttk.Button(nav, text="Enlarge", command=self._enlarge, state="disabled")
        self.enlarge_btn.pack(side="top", padx=4)
        # the caption has a line of its own, so a narrow picture pane never squeezes it between the buttons
        self.caption = ttk.Label(side, text="Select a row to see its pictures and evidence.", wraplength=PREVIEW_PX - 20)
        self.caption.pack(side="top", fill="x", pady=(2, 0))
        self.picture = tk.Label(side, text="", bg="#ffffff", fg="#3d5961", width=40, height=6, justify="left",
                                wraplength=PREVIEW_PX - 20, cursor="hand2")
        self.picture.pack(side="top", fill="both", expand=True, pady=(4, 0))
        self.picture_note = ttk.Label(side, text="", foreground="#667b83", wraplength=PREVIEW_PX)
        self.picture_note.pack(side="bottom", anchor="w")
        # without usable evidence (none, or a check that does not fit this job): say why and offer a new check
        self.recheck_btn = ttk.Button(side, text="Run check again", command=on_recheck or (lambda: None))
        if on_recheck is not None and no_evidence:
            self.recheck_btn.pack(side="bottom", anchor="w", pady=(4, 0))
        self.picture.bind("<Button-1>", lambda _e: self._enlarge())
        self._full = None
        self._fitted_for = None
        side.bind("<Configure>", lambda _e: self._refit(), add="+")
        side.bind("<Configure>", lambda e: (self.caption.configure(wraplength=max(120, e.width - 16)),
                                            self.picture_note.configure(wraplength=max(120, e.width - 10))), add="+")
        facts = ttk.Frame(split, padding=(8, 0, 0, 0))
        split.add(facts, weight=3)
        ys2 = ttk.Scrollbar(facts, orient="vertical")
        self.evidence = tk.Text(facts, wrap="word", height=8, relief="flat", bg="#f8fbfc", font=("Segoe UI", 9),
                                yscrollcommand=ys2.set)
        ys2.configure(command=self.evidence.yview)
        ys2.pack(side="right", fill="y")
        self.evidence.pack(side="left", fill="both", expand=True)
        self.evidence.insert("1.0", "Select a row to see what is known about it.")
        self.evidence.configure(state="disabled")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_selected())
        self._update_pending()

    # ------------------------------------------------------------------ rows
    @staticmethod
    def _values(r):
        scope = r.get("scope", "drawing") + (f" · {', '.join(r['plate_kinds'])} only" if r.get("plate_kinds") else "")
        return (r.get("count", ""), r.get("type", ""), r.get("layer", ""), r.get("aci", ""), r.get("lt_class", ""),
                r.get("pattern") or r.get("block") or "", ", ".join(r.get("plates") or {}),
                ibm_review.evidence_status(r), r.get("feature") or "— unresolved", scope)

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
        lines = ibm_review.describe_evidence(r, self.evidence_note)
        if len(sel) > 1:
            lines.insert(0, f"{len(sel)} rows selected; the evidence below is of the first.")
        self.evidence.configure(state="normal")
        self.evidence.delete("1.0", "end")
        self.evidence.insert("1.0", "\n".join(lines))
        self.evidence.configure(state="disabled")
        kinds = [ALL_KINDS] + [f"{k} plates only" for k in sorted({k for i in sel for k in ibm_review.row_plate_kinds(self.rows[i])})
                               if len(ibm_review.row_plate_kinds(self.rows[sel[0]])) > 1 or len(sel) > 1]
        self.kinds.configure(values=kinds)
        if self.kinds.get() not in kinds:
            self.kinds.set(ALL_KINDS)
        self._pictures = ibm_review.evidence_pictures(r)
        if not self._pictures and self._preview_path(r) is not None:     # an export's whole-plate preview, if any
            self._pictures = [("Export preview: the plates with these objects in red", self._preview_path(r), None)]
        self._pic = 0
        self._show_picture()

    def _step(self, d):
        if self._pictures:
            self._pic = (self._pic + d) % len(self._pictures)
            self._show_picture()

    def destroy(self):
        """Release the Tk objects this panel owns here, on the Tk thread: its pictures, its variables and an open
        Enlarge window. The panel and its callbacks form reference cycles, so these objects would otherwise be freed
        later by the garbage collector, possibly in a worker thread, where Tk refuses the call (Windows validation of
        4 December 2026: 'Variable.__del__ … main thread is not in main loop')."""
        self._close_enlarged()
        try:
            self.picture.configure(image="")
        except Exception:
            pass
        self._image = self._full = None
        self._pictures = []
        super().destroy()
        for name, value in list(vars(self).items()):
            if isinstance(value, tk.Variable):
                setattr(self, name, None)                # the last reference: freed now, on this thread

    def _close_enlarged(self):
        win = getattr(self, "_enlarged", None)
        self._enlarged = None
        if win is None:
            return
        try:
            if win.winfo_exists():
                win.close()
        except tk.TclError:
            pass

    def _allocate_panes(self):
        """Once, when the panel first has its size: the pictures are square, so the picture pane gets about the
        width the pane is high (at most 45 % of the width); of the rest, the rows get 45 % and the evidence text
        55 %. The dividers can still be dragged."""
        if self._panes_set:
            return
        w, h = self.split.winfo_width(), self.split.winfo_height()
        if w < 300 or h < 100:
            return
        pic = max(240, min(int(w * 0.45), h + 40))
        table = int((w - pic) * 0.45)
        try:
            self.split.sashpos(0, table)
            self.split.sashpos(1, table + pic)
        except tk.TclError:
            return
        self._panes_set = True

    def _fit(self, img):
        """The picture scaled down by a whole factor so all of it fits the space the panel has now."""
        aw = max(150, self.side.winfo_width() - 16)
        ah = max(120, self.side.winfo_height() - self.nav.winfo_height() - self.caption.winfo_reqheight()
                 - self.picture_note.winfo_reqheight() - 12)
        factor = max(1, -(-img.width() // aw), -(-img.height() // ah), -(-max(img.width(), img.height()) // PREVIEW_PX))
        self._fitted_for = (aw, ah)
        return img.subsample(factor, factor) if factor > 1 else img

    def _refit(self):
        if self._full is None:
            return
        aw = max(150, self.side.winfo_width() - 16)
        ah = max(120, self.side.winfo_height() - self.nav.winfo_height() - self.caption.winfo_reqheight()
                 - self.picture_note.winfo_reqheight() - 12)
        if self._fitted_for != (aw, ah):
            self._image = self._fit(self._full)
            self.picture.configure(image=self._image)

    def _enlarge(self):
        """The current picture in a zoomable window of its own (no other program needed); the detailed copy when the
        check made one."""
        if self._full is None or not self._pictures:
            return None
        caption, path, note = self._pictures[self._pic]
        large = Path(path).with_name(Path(path).stem + "_large.png")
        self._close_enlarged()                           # one Enlarge window at a time
        self._enlarged = PictureViewer(self, large if large.is_file() else path, caption, note)
        return self._enlarged

    def _show_picture(self):
        self._image = None
        self._full = None
        many = len(self._pictures) > 1
        for b in (self.prev_btn, self.next_btn):
            b.configure(state="normal" if many else "disabled")
        if not self._pictures:
            self.caption.configure(text="No pictures for this row.")
            why = (self.evidence_note[:1].upper() + self.evidence_note[1:] + "." if self.evidence_refused and self.evidence_note
                   else "No picture is available for this row (the evidence beside it says why and what to do instead).")
            self.picture.configure(image="", text=why, width=40, height=6)
            self.picture_note.configure(text="")
            return
        caption, path, note = self._pictures[self._pic]
        self.caption.configure(text=f"{caption}  ({self._pic + 1}/{len(self._pictures)})")
        if path is not None and Path(path).is_file():
            try:
                self._full = tk.PhotoImage(master=self, file=str(path))
                self.update_idletasks()
                self._image = self._fit(self._full)
            except tk.TclError:
                self._image = self._full = None
        self.enlarge_btn.configure(state="normal" if self._full is not None else "disabled")
        if self._image is not None:
            self.picture.configure(image=self._image, text="", width=0, height=0)
        else:
            why = note or ("the picture file is missing" if path is not None else "no picture was made")
            self.picture.configure(image="", text=f"No picture: {why}.", width=40, height=6)
        self.picture_note.configure(text=note or "")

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
        kind = None if self.kinds.get() in ("", ALL_KINDS) else self.kinds.get().rsplit(" plates only", 1)[0]
        if kind is not None:
            missing = [self.rows[i] for i in sel if kind not in ibm_review.row_plate_kinds(self.rows[i])]
            if missing:
                self.box.showinfo("Assign category", f"{len(missing)} selected row(s) have no objects on {kind} plates, so a "
                                  f"decision limited to {kind} plates would never apply to them. Select only rows that "
                                  "occur on those plates.", parent=self)
                return
        for i in sel:
            self.rows[i]["feature"], self.rows[i]["scope"] = feature, scope
            self.rows[i]["plate_kinds"] = [kind] if kind else None
            self.tree.item(str(i), values=self._values(self.rows[i]))
        self._update_pending()
        self._show_selected()

    def _clear(self):
        for i in self._selected_rows():
            self.rows[i]["feature"], self.rows[i]["plate_kinds"] = "", None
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

# zoom levels of the picture viewer: (shrink, enlarge) whole factors, as Tk images can only be scaled by whole factors
ZOOMS = ((4, 1), (3, 1), (2, 1), (1, 1), (1, 2), (1, 3), (1, 4))


class PictureViewer(tk.Toplevel):
    """A review picture in its own window: Fit, zoom out / in (buttons, + / − keys, mouse wheel), 100 %, drag to
    move, Close. Shows the detailed copy of the picture when the check made one. Its Tk images are released on the
    Tk thread when it closes."""

    def __init__(self, master, path, caption, note=None):
        super().__init__(master)
        self.title(caption)
        from ui_layout import fit_window
        self.default_size = fit_window(self, 900, 760, 420, 360)
        self.source = tk.PhotoImage(master=self, file=str(path))
        self.shown = None
        self.level = 3
        bar = ttk.Frame(self, padding=6)
        bar.pack(side="top", fill="x")
        ttk.Button(bar, text="Fit", command=self.fit).pack(side="left")
        ttk.Button(bar, text="−", width=3, command=lambda: self.zoom(-1)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="+", width=3, command=lambda: self.zoom(1)).pack(side="left")
        ttk.Button(bar, text="100 %", command=lambda: self.set_level(3)).pack(side="left", padx=(6, 0))
        self.zoom_label = ttk.Label(bar, text="")
        self.zoom_label.pack(side="left", padx=10)
        ttk.Button(bar, text="Close", command=self.close).pack(side="right")
        if note:
            ttk.Label(self, text=note, foreground="#667b83", padding=(6, 0)).pack(side="bottom", anchor="w")
        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(frame, bg="#ffffff", highlightthickness=0)
        self._initial_fit_done = False
        self.canvas.bind("<Configure>", self._fit_when_sized)
        xs = ttk.Scrollbar(frame, orient="horizontal", command=self.canvas.xview)
        ys = ttk.Scrollbar(frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.item = self.canvas.create_image(0, 0, anchor="nw")
        self.canvas.bind("<ButtonPress-1>", lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind("<B1-Motion>", lambda e: self.canvas.scan_dragto(e.x, e.y, gain=1))
        self.canvas.bind("<MouseWheel>", lambda e: self.zoom(1 if e.delta > 0 else -1))
        self.canvas.bind("<Button-4>", lambda e: self.zoom(1))
        self.canvas.bind("<Button-5>", lambda e: self.zoom(-1))
        for key, d in (("<plus>", 1), ("<KP_Add>", 1), ("<minus>", -1), ("<KP_Subtract>", -1)):
            self.bind(key, lambda _e, d=d: self.zoom(d))
        self.bind("<Escape>", lambda _e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.update_idletasks()
        self.fit()

    def set_level(self, level):
        self.level = max(0, min(len(ZOOMS) - 1, level))
        shrink, grow = ZOOMS[self.level]
        img = self.source
        if shrink > 1:
            img = img.subsample(shrink, shrink)
        elif grow > 1:
            img = img.zoom(grow, grow)
        self.shown = img
        self.canvas.itemconfigure(self.item, image=img)
        self.canvas.configure(scrollregion=(0, 0, img.width(), img.height()))
        self.zoom_label.configure(text=f"{round(100 * grow / shrink)} %")

    def zoom(self, d):
        self.set_level(self.level + d)

    def _fit_when_sized(self, event):
        # On Windows the initial idle layout can still report a 1-pixel canvas.
        # Fit once when its real viewport arrives; later resizes preserve zoom.
        if not self._initial_fit_done and event.width > 100 and event.height > 100:
            self._initial_fit_done = True
            self.fit()

    def fit(self):
        """The largest zoom at which the whole picture fits the window."""
        w = max(100, self.canvas.winfo_width())
        h = max(100, self.canvas.winfo_height())
        best = 0
        for i, (shrink, grow) in enumerate(ZOOMS):
            if self.source.width() * grow / shrink <= w and self.source.height() * grow / shrink <= h:
                best = i
        self.set_level(best)

    def close(self):
        try:
            self.canvas.itemconfigure(self.item, image="")
        except tk.TclError:
            pass
        self.shown = self.source = None
        try:
            self.destroy()
        except tk.TclError:
            pass

