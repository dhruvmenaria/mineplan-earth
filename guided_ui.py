"""The guided workflow shell of the main window.

One window. A narrow left navigation lists the steps (Drawing, Checks, Review, Export, Results) and Advanced, where
the main converter and every earlier tool stay available unchanged. The main panel shows one step. The App's header
names the active drawing and its state; the persistent bar under the steps holds the step's one primary action, the
running stage with elapsed time and the time since the last update, and Cancel.

The steps render mineplan_job.Session. Long work runs through App._run: a worker thread posts events, and only the Tk
thread changes widgets or the session. The mining-plan package is made by the deterministic IBM engine
(ibm_engine.pipeline) with the request recorded in its job, so a review save is followed by a rebuild of the same job.
"""
from __future__ import annotations

import json
import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import ibm_review
import mineplan_job
from mineplan_job import BusyError, Session
from ui_layout import FlowRow

STEPS = (("drawing", "1  Drawing"), ("checks", "2  Checks"), ("review", "3  Review"), ("export", "4  Export"),
         ("results", "5  Results"))
# The second workflow: drone survey image -> reviewed geographic layer -> KML/KMZ (package survey/)
SURVEY_STEPS = (("survey_folder", "Folder → plans + KML"),
                ("survey", "1  Survey image"), ("survey_map", "2  Map & review"), ("survey_export", "3  Survey export"),
                ("survey_score", "4  Assist scorecard"), ("survey_terrain", "5  Heights & volumes"),
                ("survey_setbacks", "6  Distance checks"),
                ("survey_plan", "7  Year-wise plan"), ("survey_compare", "8  Two surveys"),
                ("survey_accuracy", "9  Accuracy check"), ("survey_register", "10  Quantity register"),
                ("survey_books", "11  Weighbridge check"))
AUTO_CHECK_MB = 150.0          # the check starts by itself below this size; above it the user starts it (it is long)


def open_path(path, parent=None):
    """Open a file or folder with its Windows application; elsewhere say where it is."""
    try:
        os.startfile(str(path))                   # noqa: S606 (Windows only)
    except (OSError, AttributeError):
        messagebox.showinfo("Open", str(path), parent=parent)


def _size(n):
    return f"{n / 2 ** 30:.2f} GB" if n >= 2 ** 30 else f"{n / 2 ** 20:.1f} MB" if n >= 2 ** 20 else f"{n / 1024:.0f} KB"


def _hms(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def context_lines(session):
    """Two lines for the top of every step: which drawing and job are active, how many objects stay unresolved,
    whether review assignments are unsaved; which engine, rules (library + saved decisions and revision) and output
    folder are used."""
    s = session
    if not s.source:
        first = "No drawing chosen"
    else:
        first = f"Drawing: {Path(s.source).name}"
        if s.job is not None:
            summ = ibm_review.job_summary(s.job)
            first += f"  ·  Job: {Path(s.job).name} ({'NEEDS REBUILDING' if s.job_reasons() else 'current'})"
            n = summ.get("unresolved_items")
            first += f"  ·  Unresolved: {n if n is not None else 'not listed'}"
        else:
            first += "  ·  Job: none yet"
            res = (s.check or {}).get("result") or {}
            n = ibm_review.unresolved_items(res["dir"]) if res.get("dir") else None
            if n is not None:
                first += f"  ·  Unresolved in the check: {n}"
        if s.pending_decisions:
            first += f"  ·  ✎ {s.pending_decisions} review assignment(s) NOT SAVED"
    from ibm_engine import ENGINE_VERSION
    try:
        _rules, src = ibm_review.effective_rules(s.settings.rules_base)
        rules = (f"{Path(src.base_path).name} + {src.user_decisions_applied} saved decision(s), revision {src.store_revision}"
                 if src.store_exists else f"{Path(src.base_path).name} + no saved decisions yet")
    except (OSError, ValueError) as exc:
        rules = f"⚠ cannot be used: {str(exc).splitlines()[0][:160]}"
    second = (f"Engine: IBM mining-plan engine {ENGINE_VERSION} (experimental)  ·  Rules: {rules}"
              + (f"  ·  Output folder: {s.settings.out_root}" if s.settings.out_root else ""))
    return first, second


class Collapsible(ttk.Frame):
    """A titled section that starts closed; details and overrides live here so the default view stays short."""

    def __init__(self, master, title, opened=False):
        super().__init__(master)
        self.title = title
        self.toggle = ttk.Button(self, command=self.flip, style="Link.TButton")
        self.toggle.pack(anchor="w")
        self.body = ttk.Frame(self, padding=(16, 4, 0, 4))
        self.opened = not opened
        self.flip()

    def flip(self):
        self.opened = not self.opened
        self.toggle.configure(text=("▾ " if self.opened else "▸ ") + self.title)
        if self.opened:
            self.body.pack(fill="x")
        else:
            self.body.pack_forget()


def _fields(master, rows, width=640):
    """label: value rows in two columns; returns the value labels."""
    out = {}
    for i, (k, v) in enumerate(rows):
        ttk.Label(master, text=k, style="Field.TLabel").grid(row=i, column=0, sticky="nw", padx=(0, 14), pady=2)
        lab = ttk.Label(master, text=v, wraplength=width, justify="left")
        lab.grid(row=i, column=1, sticky="w", pady=2)
        out[k] = lab
    master.columnconfigure(1, weight=1)
    return out


class Page(ttk.Frame):
    title = ""

    def __init__(self, shell):
        super().__init__(shell.content, padding=(22, 16, 22, 10))
        self.shell, self.app, self.session = shell, shell.app, shell.session
        ttk.Label(self, text=self.title, style="H1.TLabel").pack(anchor="w")

    def refresh(self):
        pass

    def primary(self):
        """(text, command or None) of the step's one main action."""
        return None, None


# ---------------------------------------------------------------------------------------------- 1 Drawing
class DrawingPage(Page):
    title = "Drawing"

    def __init__(self, shell):
        super().__init__(shell)
        ttk.Label(self, text="Choose the survey drawing: DXF, or DWG through an installed converter. The drawing is only "
                             "read; it is never changed.", wraplength=820, style="Muted.TLabel").pack(anchor="w", pady=(2, 10))
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.path = ttk.Label(row, text="No drawing chosen.", wraplength=700)
        self.path.pack(side="left")
        self.another = ttk.Button(row, text="Choose another drawing…", command=self.choose)
        self.card = ttk.Frame(self, padding=(0, 12, 0, 0))
        self.card.pack(fill="x")
        self.facts = _fields(self.card, [("Name", "—"), ("Folder", "—"), ("Size", "—"), ("Modified", "—"), ("Type", "—"),
                                         ("Output folder", "—"), ("Result in that folder", "—"), ("Check", "—")])
        out = ttk.Frame(self)
        out.pack(fill="x", pady=(6, 0))
        ttk.Button(out, text="Change output folder…", command=self.choose_output).pack(side="left")
        self.dwg = Collapsible(self, "DWG converter (only for .dwg drawings)")
        self.dwg.pack(fill="x", pady=(14, 0))
        self.dwg_state = ttk.Label(self.dwg.body, text="", wraplength=760)
        self.dwg_state.pack(anchor="w")
        ttk.Button(self.dwg.body, text="Locate DWG converter…", command=self.locate_dwg).pack(anchor="w", pady=(4, 0))

    def choose(self):
        if self.app.busy:
            return
        path = filedialog.askopenfilename(parent=self, title="Choose a CAD drawing",
                                          filetypes=[("CAD drawings", "*.dxf *.dwg"), ("DXF", "*.dxf"), ("DWG", "*.dwg")])
        if path:
            self.shell.set_source(path)

    def choose_output(self):
        if self.app.busy or not self.session.source:
            return
        path = filedialog.askdirectory(parent=self, title="Choose the output folder (each run gets its own job folder)")
        if path:
            self.session.update_settings(out_root=path)
            self.shell.load_cached_check()

    def locate_dwg(self):
        path = filedialog.askopenfilename(parent=self, title="Choose ODA File Converter or dwg2dxf",
                                          filetypes=[("Executable", "*.exe"), ("All files", "*.*")])
        if path:
            self.app.dwg.set(path)
            if not self.app.busy:
                self.session.update_settings(dwg_converter=path)
            self.refresh()

    def dwg_status(self):
        from vendor import cad_to_gis as cad
        try:
            found = cad.detect_dwg_converter(self.app.dwg.get() or None)
        except Exception:                        # a broken configured path must not break the page
            found = None
        if found:
            return True, f"DWG converter found: {found.get('path') or found}. DWG drawings are converted to a temporary DXF."
        return False, ("No DWG converter is set up. Install the ODA File Converter (free, from opendesign.com) or "
                       "LibreDWG's dwg2dxf, then press Locate DWG converter. Or save the drawing as DXF in AutoCAD.")

    def refresh(self):
        s = self.session
        ok, text = self.dwg_status()
        self.dwg_state.configure(text=("✓ " if ok else "⚠ ") + text)
        if not s.source:
            self.path.configure(text="No drawing chosen.")
            self.another.pack_forget()
            for v in self.facts.values():
                v.configure(text="—")
            return
        p = Path(s.source)
        self.path.configure(text=str(p))
        if not self.another.winfo_ismapped():
            self.another.pack(side="left", padx=12)
        try:
            st = p.stat()
            size, mod = _size(st.st_size), time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
        except OSError:
            size = mod = "file not found"
        kind = p.suffix.lower()
        typ = ("DXF — read directly" if kind == ".dxf" else
               ("DWG — converted with " + ("the installed converter" if ok else "a converter that is NOT set up yet (see below)"))
               if kind == ".dwg" else "not a DXF or DWG file")
        job = s.job
        result = (f"job {Path(job).name} — open Results" if job is not None else "none yet for this drawing")
        check = ("checked with the current settings" if s.check_valid else
                 "checking…" if s.state == "analysing" else "not checked with the current settings")
        for k, v in (("Name", p.name), ("Folder", str(p.parent)), ("Size", size), ("Modified", mod), ("Type", typ),
                     ("Output folder", s.settings.out_root), ("Result in that folder", result), ("Check", check)):
            self.facts[k].configure(text=v)

    def primary(self):
        s = self.session
        if not s.source:
            return "Choose drawing…", self.choose
        if not s.check_valid:
            return "Check drawing", self.shell.run_check
        return "Next: Checks", lambda: self.shell.show("checks")


# ---------------------------------------------------------------------------------------------- 2 Checks
class ChecksPage(Page):
    title = "Checks"

    def __init__(self, shell):
        super().__init__(shell)
        self.state = ttk.Label(self, text="", wraplength=820)
        self.state.pack(anchor="w", pady=(2, 6))
        self.tiles = ttk.Label(self, text="", style="Tile.TLabel")
        self.tiles.pack(anchor="w", pady=(0, 6))
        self.scope = ttk.Label(self, text="", wraplength=820, style="Muted.TLabel")
        self.scope.pack(anchor="w")
        self.scope_more = Collapsible(self, "What only an export checks")
        self.scope_more.pack(fill="x")
        self.scope_rest = ttk.Label(self.scope_more.body, text="", wraplength=800, style="Muted.TLabel")
        self.scope_rest.pack(anchor="w")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(6, 4))
        self.open_list = ttk.Button(bar, text="Open corrections list", command=self.open_corrections, state="disabled")
        self.open_list.pack(side="left")
        self.again = ttk.Button(bar, text="Run the check again", command=self.shell.run_check)
        self.again.pack(side="left", padx=6)
        ttk.Label(bar, text="Filter:").pack(side="left", padx=(16, 4))
        self.filter = tk.StringVar()
        ttk.Entry(bar, textvariable=self.filter, width=24).pack(side="left")
        self.filter.trace_add("write", lambda *_: self._fill_issues())
        self.detail = ttk.Label(self, text="Select an item to read its explanation.", wraplength=820, style="Muted.TLabel")
        self.detail.pack(side="bottom", anchor="w", pady=(4, 0))
        split = ttk.Panedwindow(self, orient="vertical")
        split.pack(fill="both", expand=True)
        plates = ttk.Frame(split)
        split.add(plates, weight=1)
        cols = ("plate", "title", "kind", "margin", "region")
        self.plates = ttk.Treeview(plates, columns=cols, show="headings", height=4)
        for c, w in zip(cols, (60, 360, 160, 160, 90)):
            self.plates.heading(c, text=c)
            self.plates.column(c, width=w, stretch=c == "title")
        self.plates.pack(fill="both", expand=True)
        issues = ttk.Frame(split)
        split.add(issues, weight=3)
        cols = ("flag", "what", "where")
        self.issues = ttk.Treeview(issues, columns=cols, show="headings", height=6)
        for c, w in zip(cols, (50, 420, 260)):
            self.issues.heading(c, text={"flag": "", "what": "Item", "where": "Where"}[c])
            self.issues.column(c, width=w, stretch=c != "flag")
        ys = ttk.Scrollbar(issues, orient="vertical", command=self.issues.yview)
        self.issues.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        self.issues.pack(fill="both", expand=True)
        self.issues.bind("<<TreeviewSelect>>", lambda _e: self._show_detail())
        self._items = []

    def open_corrections(self):
        res = (self.session.check or {}).get("result") or {}
        if res.get("path"):
            open_path(res["path"], self)

    def _fill_issues(self):
        self.issues.delete(*self.issues.get_children())
        f = self.filter.get().strip().lower()
        for i, it in enumerate(self._items):
            if f and f not in (it.get("what", "") + " " + it.get("where", "") + " " + it.get("detail", "")).lower():
                continue
            self.issues.insert("", "end", iid=str(i), values=(it.get("flag", ""), it.get("what", ""), it.get("where", "")))

    def _show_detail(self):
        sel = self.issues.selection()
        if sel:
            it = self._items[int(sel[0])]
            self.detail.configure(text=f'{it.get("flag", "")} {it.get("what", "")} — {it.get("where", "")}: {it.get("detail", "")}')

    def refresh(self):
        s = self.session
        check = s.check
        res = (check or {}).get("result") or {}
        if s.state == "analysing":
            self.state.configure(text="Checking the drawing… Progress is shown below; Cancel stops it.")
        elif not s.source:
            self.state.configure(text="Choose a drawing first.")
        elif not check:
            self.state.configure(text="Not checked yet. The check reads the drawing, finds the plates and lists what a "
                                      "drafter should correct. It writes nothing beside the drawing.")
        elif not s.check_valid:
            self.state.configure(text="⚠ This check was made with other settings or before the drawing or the decisions "
                                      "changed. Run the check again to see the current state.")
        else:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(check.get("finished") or time.time()))
            self.state.configure(text=f"✓ Checked {when} ({res.get('mode', '—')} mode, {res.get('seconds', '—')} s). "
                                      f"Record: {res.get('dir', '—')}")
        items = res.get("issues") or []
        red = sum(1 for i in items if i.get("flag") == "🔴")
        yellow = sum(1 for i in items if i.get("flag") == "🟡")
        if res:
            self.tiles.configure(text=f"Plates found: {len(res.get('plates') or [])}     🔴 must fix: {red}     "
                                      f"🟡 to review: {yellow}     All items: {len(items)}")
            from ibm_engine.pipeline import preflight_scope_lines
            first, *rest = preflight_scope_lines(red)
            self.scope.configure(text=first)
            self.scope_rest.configure(text=" ".join(rest))
        else:
            self.tiles.configure(text="")
            self.scope.configure(text="")
            self.scope_rest.configure(text="")
        self.open_list.configure(state="normal" if res.get("path") else "disabled")
        self.again.configure(state="disabled" if self.app.busy or not s.source else "normal")
        if items is not self._items:
            self._items = items
            self._fill_issues()
        self.plates.delete(*self.plates.get_children())
        for r in res.get("plates") or []:
            margin = "not set" if r.get("margin_m") is None else f'{r["margin_m"]:g} m ({r.get("margin_basis", "")})'
            self.plates.insert("", "end", values=(r.get("plate_no") or "—", r.get("title", ""),
                                                  f'{r.get("kind", "")} — {r.get("kind_basis", "")}', margin,
                                                  "" if r.get("region_ha") is None else f'{r["region_ha"]:g} ha'))

    def primary(self):
        s = self.session
        if not s.source:
            return "Choose drawing…", self.shell.pages["drawing"].choose
        if not s.check_valid:
            return "Check drawing", self.shell.run_check
        sig = (s.check.get("result") or {}).get("dir")
        if s.job is None and sig and ibm_review.unresolved_items(sig):
            return "Next: Review", lambda: self.shell.show("review")
        return "Next: Export", lambda: self.shell.show("export")


# ---------------------------------------------------------------------------------------------- 3 Review
class ReviewPage(Page):
    title = "Review"

    def __init__(self, shell):
        super().__init__(shell)
        self.state = ttk.Label(self, text="", wraplength=820)
        self.state.pack(anchor="w", pady=(2, 6))
        self.note = ttk.Label(self, wraplength=820, style="Muted.TLabel",
                              text="Manual review; nothing here is sent anywhere. (AI suggestions serve only the main converter, "
                                   "under Advanced.)")
        self.holder = ttk.Frame(self)
        self.holder.pack(fill="both", expand=True, pady=(6, 0))
        self.panel = None
        self._panel_src = None
        self._panel_error = None
        self._building = False

    def _source(self):
        """What is reviewed: the shown job's list, or before any export the check's list (same classification)."""
        s = self.session
        res = (s.check or {}).get("result") or {}
        if s.job is not None:                   # a new check may bring evidence that fits the job: reload then
            return ("job", str(s.job), res.get("dir"))
        if res.get("dir") and (Path(res["dir"]) / "new_signatures.json").is_file():
            return ("check", res["dir"])
        return None

    def _build_panel(self, src):
        self._panel_error = None
        if self.panel is not None:
            self.panel.destroy()
            self.panel = None
        self._panel_src = src
        if src is None:
            return
        try:
            review = ibm_review.load_review(src[1])
        except (OSError, ValueError) as exc:
            self.state.configure(text=str(exc))
            return
        if not review.rows:
            return
        base = self.session.settings.rules_base
        if src[0] == "job":
            try:
                base = ibm_review.request_of_job(src[1]).rules_base
            except ValueError:
                pass
        from review_panel import SignatureReviewPanel
        self._building = True
        try:
            self.panel = SignatureReviewPanel(
                self.holder, review, base, on_saved=self._saved,
                on_pending=lambda n: None if self._building else self.session.set_pending(n),
                rebuild_label="Save decisions and rebuild export" if src[0] == "job" else "Save decisions and export",
                on_recheck=self.shell.run_check if src[0] == "job" else None)
            self.panel.pack(fill="both", expand=True)
        except (OSError, ValueError) as exc:
            self._panel_error = f"Review cannot load the saved decisions: {exc}"
        finally:
            self._building = False

    def _saved(self, summary, rebuild):
        self.shell.last_save = summary
        self._panel_src = None                   # rebuilt from its source on the next refresh
        had_job = self.session.job is not None
        self.session.decisions_changed()
        self.app.status.set(f"{len(summary.saved)} review decision(s) saved; "
                            + ("the result needs rebuilding." if had_job else "they apply to the next export."))
        messagebox.showinfo("Decisions saved", "\n".join(summary.lines()), parent=self)
        if rebuild:
            self.shell.run_export("rebuild" if had_job else "export")

    def refresh(self):
        s = self.session
        src = self._source()
        if src != self._panel_src:
            self._build_panel(src)
        if self._panel_error:
            self.state.configure(text=self._panel_error)
        elif src is None:
            self.state.configure(text="Nothing to review yet. Check the drawing (Checks) or export it: both list the objects "
                                      "that neither the plate index nor the rule library explains.")
        elif self.panel is None:
            what = f"job {Path(src[1]).name}" if src[0] == "job" else "the check"
            self.state.configure(text=f"Nothing unresolved in {what}: every map item matched the index, a rule or a saved "
                                      "decision.")
        else:
            items = sum(int(r.get("count") or 0) for r in self.panel.rows)
            kinds = f"{len(self.panel.rows)} kind(s) of unresolved object, {items} item(s)"
            manual = " Manual review: nothing here is sent anywhere."
            if src[0] == "job":
                stale = s.job_reasons()
                self.state.configure(text=f"Job {Path(src[1]).name}: {kinds}."
                                          + (" ⚠ This job needs rebuilding: " + "; ".join(stale) + "." if stale else "") + manual)
            else:
                self.state.configure(text=f"Found by the check (no export yet): {kinds}. Decisions you save apply to the "
                                          "first export." + ("" if s.check_valid else " ⚠ This list was made before the "
                                                             "latest decisions or settings; run the check again to see "
                                                             "what is still unresolved.") + manual)
        if self.panel is not None:
            busy = "disabled" if self.app.busy else "normal"
            for b in (self.panel.save_btn, self.panel.save_only_btn):
                b.configure(state=busy)

    def primary(self):
        s = self.session
        if self.panel is not None and self.panel.assigned():
            return self.panel.save_btn.cget("text"), lambda: self.panel._save(True)
        if s.job is None:
            if not s.check:
                return "Check drawing", self.shell.run_check
            return "Go to Export", lambda: self.shell.show("export")
        if s.job_reasons():
            return "Rebuild export", lambda: self.shell.run_export("rebuild")
        return "Next: Results", lambda: self.shell.show("results")


# ---------------------------------------------------------------------------------------------- 4 Export
class ExportPage(Page):
    title = "Export"

    def __init__(self, shell):
        super().__init__(shell)
        self.preset = tk.StringVar(value="mining")
        ttk.Radiobutton(self, text="Mining plan package (experimental IBM engine)", value="mining", variable=self.preset,
                        command=self.refresh).pack(anchor="w", pady=(4, 0))
        self.mining_text = ttk.Label(self, wraplength=800, style="Muted.TLabel", text=(
            "IBM mining-plan engine (deterministic, no AI). One KMZ per plate, a combined all-year KMZ, year and lease "
            "shapefiles, QA_REPORT.md, DWG_CORRECTIONS.md, traceability and a run manifest. Every run gets its own job "
            "folder; the previous result stays until a new one succeeds. Large drawings are processed in bounded memory "
            "automatically. Status: EXPERIMENTAL and sensitive to drafting conventions; the name is not IBM approval or "
            "certification. It is selected here by default only provisionally, until its outputs have been validated on "
            "representative drawings."))
        self.mining_text.pack(anchor="w", padx=(22, 0))
        ttk.Radiobutton(self, text="Google Earth package from the main converter", value="legacy", variable=self.preset,
                        command=self.refresh).pack(anchor="w", pady=(8, 0))
        ttk.Label(self, wraplength=800, style="Muted.TLabel", text=(
            "Main (legacy) converter: one KMZ of the selected CAD layers, a government folder or a grouped export. It uses "
            "its own legend matching and review windows, not the decisions saved here. Set it up under Advanced.")
                  ).pack(anchor="w", padx=(22, 0))
        self.where = ttk.Label(self, wraplength=800)
        self.where.pack(anchor="w", pady=(12, 0))
        self.rules = ttk.Label(self, wraplength=800)
        self.rules.pack(anchor="w", pady=(4, 0))
        self.strict_note = ttk.Label(self, wraplength=800, style="Warn.TLabel")
        self.strict_note.pack(anchor="w", pady=(4, 0))
        self.adv = Collapsible(self, "Advanced processing options")
        self.adv.pack(fill="x", pady=(10, 0))
        b = self.adv.body
        self.mode = tk.StringVar()
        self.tiles = tk.BooleanVar()
        self.strict = tk.BooleanVar()
        self.overlays = tk.BooleanVar()
        r = ttk.Frame(b)
        r.pack(anchor="w")
        ttk.Label(r, text="Mode").pack(side="left")
        self.mode_box = ttk.Combobox(r, textvariable=self.mode, values=list(mineplan_job.MODES.values()), state="readonly", width=32)
        self.mode_box.pack(side="left", padx=6)
        self.mode_box.bind("<<ComboboxSelected>>", lambda _e: self._apply())
        for text, var in (("Overlay pictures (PNG) and review previews", self.overlays),
                          ("Low-memory tiled reading (batched mode)", self.tiles),
                          ("Strict batches: never group plates (leaves out the combined KMZ and year shapefiles)", self.strict)):
            ttk.Checkbutton(b, text=text, variable=var, command=self._apply).pack(anchor="w")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Mapping file…", command=self._pick_mapping).pack(side="left")
        ttk.Button(r, text="No mapping", command=lambda: self._set(mapping=None)).pack(side="left", padx=4)
        ttk.Button(r, text="Rule library…", command=self._pick_rules).pack(side="left", padx=(12, 0))
        ttk.Button(r, text="Default rule library", command=lambda: self._set(rules_base=str(ibm_review.default_base_rules()))
                   ).pack(side="left", padx=4)
        self.files = ttk.Label(b, wraplength=760, style="Muted.TLabel")
        self.files.pack(anchor="w", pady=(4, 0))
        self.legacy_btn = ttk.Button(self, text="Open the main converter (Advanced)", command=lambda: self.shell.show("advanced"))

    def _set(self, **kw):
        if self.app.busy:
            self.refresh()
            return
        try:
            self.session.update_settings(**kw)
        except (BusyError, ValueError) as exc:
            messagebox.showerror("Settings", str(exc), parent=self)
        self.shell.load_cached_check()

    def _apply(self):
        mode = next((k for k, v in mineplan_job.MODES.items() if v == self.mode.get()), "auto")
        self._set(mode=mode, tiles=bool(self.tiles.get()), strict=bool(self.strict.get()), overlays=bool(self.overlays.get()))

    def _pick_mapping(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Mapping JSON", "*.json")])
        if p:
            self._set(mapping=p)

    def _pick_rules(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Rule library JSON", "*.json")])
        if p:
            self._set(rules_base=p)

    def refresh(self):
        st = self.session.settings
        self.where.configure(text=f"Output folder: {st.out_root or '— (choose a drawing)'} — each run gets its own "
                                  "jobs/<id> folder there.")
        self.mode.set(mineplan_job.MODES.get(st.mode, st.mode))
        self.tiles.set(st.tiles)
        self.strict.set(st.strict)
        self.overlays.set(st.overlays)
        try:
            _r, src = ibm_review.effective_rules(st.rules_base)
            mine = (f"{src.user_decisions_applied} of your saved decision(s) (store revision {src.store_revision})"
                    if src.store_exists else "no saved decisions yet")
            self.rules.configure(text=f"Rules: {Path(st.rules_base).name} ({src.base_decisions} decision(s) inside the file, "
                                      f"only read) + {mine}.")
        except (OSError, ValueError) as exc:
            self.rules.configure(text=f"⚠ The rule library cannot be read: {exc}")
        self.strict_note.configure(text=("⚠ Strict batches are on: this export will NOT include "
                                         + " or ".join(mineplan_job.omitted_by_strict()) + ".") if st.strict else "")
        self.files.configure(text=f"Mapping: {st.mapping or 'none'}. Rule library: {st.rules_base}.")
        if self.preset.get() == "legacy":
            self.legacy_btn.pack(anchor="w", pady=(10, 0))
        else:
            self.legacy_btn.pack_forget()

    def primary(self):
        s = self.session
        if self.preset.get() == "legacy":
            return "Open the main converter", lambda: self.shell.show("advanced")
        if not s.source:
            return "Choose drawing…", self.shell.pages["drawing"].choose
        if s.job is not None and s.job_reasons():
            return "Rebuild export", lambda: self.shell.run_export("rebuild")
        if s.job is not None:
            return "Export again", lambda: self.shell.run_export("export")
        return "Export mining plan package", lambda: self.shell.run_export("export")


# ---------------------------------------------------------------------------------------------- 5 Results
class ResultsPage(Page):
    title = "Results"

    def __init__(self, shell):
        super().__init__(shell)
        self.banner = tk.Label(self, anchor="w", justify="left", wraplength=820, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.banner.pack(fill="x", pady=(4, 8))
        actions = FlowRow(self, gap=6)
        actions.pack(fill="x")
        self.btn_folder = actions.add(ttk.Button(actions, text="Open output folder", command=self.open_folder))
        self.btn_earth = actions.add(ttk.Button(actions, text="Open Google Earth file", command=self.open_earth))
        self.btn_review = actions.add(ttk.Button(actions, text="Review remaining items", command=lambda: self.shell.show("review")))
        self.btn_report = actions.add(ttk.Button(actions, text="View full report", command=self.open_report))
        self.actions = actions
        self.opens = ttk.Label(self, text="", style="Muted.TLabel", wraplength=900, justify="left")
        self.opens.pack(anchor="w", pady=(4, 0))
        holder = ttk.Frame(self)
        holder.pack(fill="both", expand=True, pady=(8, 0))
        canvas = tk.Canvas(holder, highlightthickness=0, bg="#ffffff")
        ys = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.grid_frame = ttk.Frame(canvas)
        win = canvas.create_window((0, 0), window=self.grid_frame, anchor="nw")
        self.grid_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        self._shown = None
        self.comparison = None                   # (before summary, after summary) of the last rebuild

    def _out(self):
        return ibm_review.output_dir_of(self.session.job) if self.session.job is not None else None

    def open_folder(self):
        if self._out():
            open_path(self._out(), self)

    def open_earth(self):
        out = self._out()
        f = ibm_review.google_earth_file(out) if out else None
        if f:
            open_path(f, self)

    def open_report(self):
        out = self._out()
        if out and (Path(out) / "QA_REPORT.md").is_file():
            open_path(Path(out) / "QA_REPORT.md", self)

    def refresh(self):
        s = self.session
        job = s.job
        for b in (self.btn_folder, self.btn_earth, self.btn_review, self.btn_report):
            b.configure(state="normal" if job is not None else "disabled")
        out = self._out()
        earth = ibm_review.google_earth_file(out) if out else None
        self.opens.configure(text=(f"Open output folder opens: {out}\nOpen Google Earth file opens: "
                                   f"{Path(earth).relative_to(out) if earth else 'no KMZ in this job'}") if out else "")
        if job is None:
            msg = "No export of this drawing in the output folder yet." if s.source else "Choose a drawing first."
            if s.outcome:
                msg = f"Last run {s.outcome['status'].upper()}: {s.outcome.get('message') or ''}\n" + msg
            self.banner.configure(text=msg, bg="#eef5f6", fg="#18333b")
            self._render([])
            return
        reasons = s.job_reasons()
        if reasons:
            self.banner.configure(text=f"⚠ RESULTS NEED REBUILDING — {'; '.join(reasons)}. The files below are those of job "
                                       f"{Path(job).name}; they have not changed. Rebuild to apply the changes.",
                                  bg="#fff4e5", fg="#7a3d00")
        else:
            extra = (f"\nLast run {s.outcome['status'].upper()} (not published): {s.outcome.get('message') or ''}"
                     if s.outcome else "")
            self.banner.configure(text=f"✓ Current result of this drawing with the current settings: job {Path(job).name}.{extra}",
                                  bg="#eaf7f3", fg="#0b5f57")
        key = (str(job), tuple(reasons), bool(s.outcome))
        if key == self._shown:
            return
        self._shown = key
        rows = list(ibm_review.result_overview(job))
        if self.comparison and self.comparison[1]["job_id"] == Path(job).name:
            cmp = ibm_review.compare_jobs(*self.comparison)
            rows.insert(0, ("After rebuild", f"unresolved items {cmp['unresolved_before']} → {cmp['unresolved_after']}; "
                                             f"decisions received {cmp['decisions_before']} → {cmp['decisions_after']} "
                                             f"(job {self.comparison[0]['job_id']} → {Path(job).name})"
                            if cmp["comparable"] else "not compared with the previous job: " + ", ".join(cmp["why_not"])))
        out = self._out()
        files = ibm_review.deliverables(out) if out else []
        rows.append(("Files", "\n".join(f"{rel}  ({_size(n)})" for rel, n in files) or "—"))
        self._render(rows)

    def _render(self, rows):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.values = _fields(self.grid_frame, rows, width=600)

    def primary(self):
        s = self.session
        if s.job is None:
            return ("Go to Export", lambda: self.shell.show("export")) if s.source else ("Choose drawing…", self.shell.pages["drawing"].choose)
        if s.job_reasons():
            return "Rebuild export", lambda: self.shell.run_export("rebuild")
        return "Open Google Earth file", self.open_earth


# ---------------------------------------------------------------------------------------------- the shell
class GuidedShell(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, style="Panel.TFrame")
        self.app = app
        self.session = None
        self.new_session()
        self.last_save = None
        from survey.session import SurveySession
        self.survey = SurveySession()            # the drone-survey workflow's own state (separate from the drawing's)
        self.survey.subscribe(lambda _what: self.refresh() if getattr(self, "current", None) else None)
        self._styles()
        self.nav = ttk.Frame(self, style="Nav.TFrame", padding=(10, 14, 10, 10), width=200)
        self.nav.pack(side="left", fill="y")
        self.bar = ttk.Frame(self, style="Action.TFrame", padding=(16, 9))
        self.bar.pack(side="bottom", fill="x")
        self.content = ttk.Frame(self, style="TFrame")
        self.content.pack(side="left", fill="both", expand=True, padx=(10, 0))
        # what is active, on every step: drawing, job, unresolved count, unsaved decisions, engine, rules, output folder
        self.context = ttk.Label(self.content, text="", style="Context.TLabel", justify="left", wraplength=1000,
                                 padding=(22, 8, 22, 0))
        self.context.pack(side="top", fill="x")
        self.nav_buttons = {}
        ttk.Label(self.nav, text="CAD DRAWING → KML/KMZ", style="NavHead.TLabel").pack(fill="x", pady=(0, 2))
        for name, label in STEPS:
            b = ttk.Button(self.nav, text=label, style="Nav.TButton", command=lambda n=name: self.show(n))
            b.pack(fill="x", pady=1)
            self.nav_buttons[name] = b
        ttk.Separator(self.nav).pack(fill="x", pady=6)
        ttk.Label(self.nav, text="DRONE SURVEY → KML/KMZ", style="NavHead.TLabel").pack(fill="x", pady=(0, 2))
        for name, label in SURVEY_STEPS:
            b = ttk.Button(self.nav, text=label, style="Nav.TButton", command=lambda n=name: self.show(n))
            b.pack(fill="x", pady=1)
            self.nav_buttons[name] = b
        ttk.Separator(self.nav).pack(fill="x", pady=6)
        b = ttk.Button(self.nav, text="Advanced", style="Nav.TButton", command=lambda: self.show("advanced"))
        b.pack(fill="x")
        self.nav_buttons["advanced"] = b
        ttk.Label(self.nav, text="Main converter, layers, CRS, coordinate controls, AI review, government and grouped "
                                 "exports, verification and the IBM window.", wraplength=170, style="NavNote.TLabel"
                  ).pack(fill="x", pady=(4, 0))
        self.pages = {"drawing": DrawingPage(self), "checks": ChecksPage(self), "review": ReviewPage(self),
                      "export": ExportPage(self), "results": ResultsPage(self)}
        from survey.ui import SurveyExportPage, SurveyMapPage, SurveyPage, SurveyScorePage
        from survey.setbacks_ui import SurveySetbacksPage
        from survey.terrain_ui import SurveyTerrainPage
        from survey.yearplan_ui import SurveyPlanPage
        from survey.compare_ui import SurveyComparePage
        from survey.accuracy_ui import SurveyAccuracyPage
        from survey.register_ui import SurveyRegisterPage
        from survey.books_ui import SurveyBooksPage
        from survey.folder_ui import SurveyFolderPage
        self.pages.update({"survey": SurveyPage(self), "survey_map": SurveyMapPage(self),
                           "survey_export": SurveyExportPage(self), "survey_score": SurveyScorePage(self),
                           "survey_terrain": SurveyTerrainPage(self),
                           "survey_setbacks": SurveySetbacksPage(self),
                           "survey_plan": SurveyPlanPage(self),
                           "survey_compare": SurveyComparePage(self),
                           "survey_accuracy": SurveyAccuracyPage(self),
                           "survey_register": SurveyRegisterPage(self),
                           "survey_books": SurveyBooksPage(self),
                           "survey_folder": SurveyFolderPage(self)})
        self.legacy_page = ttk.Frame(self.content, style="Panel.TFrame")
        self.pages["advanced"] = self.legacy_page
        # the persistent bar: the step's one primary action, what runs (stage, elapsed, last update) and Cancel
        self.primary_btn = ttk.Button(self.bar, text="", style="Accent.TButton", command=self._primary)
        self.primary_btn.pack(side="left")
        self.cancel_button = ttk.Button(self.bar, text="Cancel", command=self.app._cancel, state="disabled",
                                        style="Danger.TButton")
        self.cancel_button.pack(side="right")
        self.activity = ttk.Label(self.bar, text="", style="Bar.TLabel", wraplength=760)
        self.activity.pack(side="left", padx=16, fill="x", expand=True)
        self.current = None
        self._primary_cmd = None
        for page in self.pages.values():
            if isinstance(page, Page):
                page.session = self.session
        self.show("drawing")
        self.after(500, self._tick)

    def _styles(self):
        st = ttk.Style(self)
        st.configure("Nav.TFrame", background="#eaf1f3")
        st.configure("Nav.TButton", anchor="w", padding=(12, 3), background="#eaf1f3", font=("Segoe UI", 10))
        st.map("Nav.TButton", background=[("active", "#dce8eb")])
        st.configure("NavCurrent.TButton", anchor="w", padding=(12, 3), background="#ffffff", foreground="#08746b",
                     font=("Segoe UI Semibold", 10))
        st.configure("NavNote.TLabel", background="#eaf1f3", foreground="#667b83", font=("Segoe UI", 8))
        st.configure("NavHead.TLabel", background="#eaf1f3", foreground="#3d5961", font=("Segoe UI Semibold", 8))
        st.configure("H1.TLabel", font=("Segoe UI Semibold", 15), foreground="#08746b")
        st.configure("Field.TLabel", font=("Segoe UI Semibold", 9), foreground="#3d5961")
        st.configure("Tile.TLabel", font=("Segoe UI Semibold", 11))
        st.configure("Warn.TLabel", foreground="#7a3d00")
        st.configure("Bar.TLabel", background="#f7fafb", foreground="#3d5961")
        st.configure("Link.TButton", padding=(2, 4), background="#ffffff", foreground="#08746b", borderwidth=0)
        st.configure("Context.TLabel", background="#ffffff", foreground="#3d5961", font=("Segoe UI", 9))
        st.configure("TRadiobutton", background="#ffffff")
        st.map("TRadiobutton", background=[("active", "#ffffff")])

    def new_session(self):
        """Start again with no drawing (fresh launch state)."""
        if self.app.busy:
            raise BusyError("Wait for the current operation to finish or cancel it first.")
        self.session = Session()
        self.session.subscribe(lambda _what: self.refresh())
        for page in getattr(self, "pages", {}).values():
            if isinstance(page, Page):
                page.session = self.session
        if getattr(self, "current", None):
            self.show("drawing")
        return self.session

    # ------------------------------------------------------------------ navigation
    def show(self, name):
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        self.current = name
        self.refresh()

    def _marks(self):
        s = self.session
        res = ((s.check or {}).get("result") or {}) if s.check_valid else {}
        red = sum(1 for i in res.get("issues") or [] if i.get("flag") == "🔴")
        stale = bool(s.job is not None and s.job_reasons())
        unresolved = ibm_review.job_summary(s.job)["unresolved_items"] if s.job is not None else None
        return {
            "drawing": "✓" if s.source else "",
            "checks": "…" if s.state == "analysing" else (f"✓ {red} 🔴" if red else "✓") if s.check_valid else "",
            "review": f"✎ {s.pending_decisions}" if s.pending_decisions else (f"{unresolved}" if unresolved else ""),
            "export": "…" if s.state == "exporting" else "⚠" if stale else "✓" if s.job is not None else "",
            "results": "⚠" if stale else "✓" if s.job is not None else "",
        }

    def _survey_marks(self):
        ss = getattr(self, "survey", None)
        if ss is None or not ss.active:
            return {k: self.pages[k].mark() if k == "survey_folder" else "" for k, _ in SURVEY_STEPS}
        c = ss.project.counts()
        return {"survey": "⚠" if (ss.source_state[0] != "ok" or ss.needs_overviews) else "✓",
                "survey_map": (f"✎ {c['draft']}" if c["draft"] else "") + (f"  ✓ {c['accepted']}" if c["accepted"] else ""),
                "survey_export": "✓" if ss.last_export else "",
                "survey_score": (f"★ {len(ss.project.references())}"
                                 if ss.project.get("reference_uids") else ""),
                "survey_terrain": "✓" if ss.project.get("dem") else "",
                "survey_setbacks": self.pages["survey_setbacks"].mark(),
                "survey_plan": "✓" if ss.project.get("yearplan") else "",
                "survey_compare": "✓" if ss.project.get("compare") else "",
                "survey_accuracy": self.pages["survey_accuracy"].mark(),
                "survey_register": self.pages["survey_register"].mark(),
                "survey_books": self.pages["survey_books"].mark(),
                "survey_folder": self.pages["survey_folder"].mark()}

    def refresh(self):
        if not hasattr(self, "pages"):
            return
        s = self.session
        marks = self._marks()
        for name, label in STEPS:
            self.nav_buttons[name].configure(text=f"{label}   {marks[name]}".rstrip(),
                                             style="NavCurrent.TButton" if name == self.current else "Nav.TButton")
        smarks = self._survey_marks()
        for name, label in SURVEY_STEPS:
            self.nav_buttons[name].configure(text=f"{label}   {smarks[name]}".rstrip(),
                                             style="NavCurrent.TButton" if name == self.current else "Nav.TButton")
        self.nav_buttons["advanced"].configure(style="NavCurrent.TButton" if self.current == "advanced" else "Nav.TButton")
        page = self.pages.get(self.current)
        if isinstance(page, Page):
            page.refresh()
            text, cmd = page.primary()
        else:
            text, cmd = None, None
        self._primary_cmd = cmd
        if text:
            self.primary_btn.configure(text=text, state="disabled" if self.app.busy else "normal")
            if not self.primary_btn.winfo_ismapped():
                self.primary_btn.pack(side="left", before=self.activity)
        else:
            self.primary_btn.pack_forget()
        self.cancel_button.configure(state="normal" if self.app.busy else "disabled")
        if self.current in dict(SURVEY_STEPS):
            from survey.ui import survey_context
            ss = self.survey
            self.app.header_state.set(f"Survey: {ss.info.name}" if ss.active else "No survey image chosen")
            self.context.configure(text="\n".join(survey_context(ss)))
            if not self.app.busy:
                c = ss.project.counts() if ss.active else None
                self.activity.configure(text=(f"{ss.info.name}: {c['accepted']} accepted, {c['draft']} draft, "
                                              f"{c['rejected']} rejected" + (f" · last export {Path(ss.last_export['path']).name}"
                                                                             if ss.last_export else ""))
                                        if c is not None else "No survey image chosen")
            return
        self.app.header_state.set(f"{Path(s.source).name} — {s.state_label}" if s.source else "No drawing chosen")
        if self.current == "advanced":
            self.context.configure(text="Advanced: the main (legacy) converter and earlier tools. It uses its own legend "
                                        "matching and review windows; the rules and decisions of the guided steps are not "
                                        "used here, and its coverage figure is not the guided result.")
        else:
            self.context.configure(text="\n".join(context_lines(s)))
        if not self.app.busy:
            self.activity.configure(text=self._idle_text())

    def _idle_text(self):
        s = self.session
        if s.outcome:
            return f"Last {s.outcome['kind']} {s.outcome['status']}: {s.outcome.get('message') or ''}"[:300]
        return s.state_label

    def _primary(self):
        if self._primary_cmd is not None and not self.app.busy:
            self._primary_cmd()

    def _tick(self):
        """While something runs: its stage, elapsed time and the time since the engine last reported (a heartbeat
        that shows work goes on even when a percentage cannot be given)."""
        try:
            op = self.session.operation
            if self.app.busy and op:
                since = time.monotonic() - getattr(self.app, "_last_activity", time.monotonic())
                self.activity.configure(text=f"{op['kind'].capitalize()}: {self.app.status.get()[:160]} — "
                                             f"{_hms(time.time() - op['started'])} elapsed — last update {int(since)} s ago")
            elif self.app.busy:                  # survey work (display overviews, export): no drawing operation
                since = time.monotonic() - getattr(self.app, "_last_activity", time.monotonic())
                started = getattr(self.app, "_run_started", None)
                self.activity.configure(text=f"{self.app.status.get()[:160]}"
                                             + (f" — {_hms(time.time() - started)} elapsed" if started else "")
                                             + f" — last update {int(since)} s ago")
            elif not self.app.busy:
                # Refresh metadata-based validity even when an external program changes the source or rules.
                self.refresh()
        finally:
            self.after(500, self._tick)

    # ------------------------------------------------------------------ drone survey
    def open_survey_image(self, path, project_path=None):
        """Inspect a survey image (read-only), open or create its project, start its tile worker."""
        if self.app.busy:
            return
        try:
            self.survey.open_image(path, project_path)
        except Exception as exc:                 # SurveyError, or rasterio missing/unable to open the file
            messagebox.showerror("Survey image", str(exc), parent=self)
            return
        self.survey_opened()
        self.show("survey")

    def open_survey_project(self, path):
        if self.app.busy:
            return
        try:
            self.survey.open_project(path)
        except Exception as exc:
            messagebox.showerror("Survey project", str(exc), parent=self)
            return
        self.survey_opened()
        self.show("survey")

    def survey_opened(self):
        """(Re)start the tile worker for the current survey image (new session id: stale tiles are ignored)."""
        try:
            self.survey.start_worker()
        except Exception as exc:
            messagebox.showerror("Survey image", f"The image cannot be displayed: {exc}", parent=self)
        self.refresh()

    def build_overviews(self):
        """Build the display overviews of the current survey image through the shared worker/Cancel."""
        ss = self.survey
        if self.app.busy or not ss.active or not ss.needs_overviews or not ss.pixels_available:
            return
        from survey import pyramid
        info, root, st = ss.info, ss.cache_root, ss.settings()
        est = pyramid.estimate(info)
        if not messagebox.askyesno("Build display overviews", (
                f"{info.name} stores no overviews. Building them reads the whole image once "
                f"({_size(est['read_bytes'])}, {est['decoded_bytes'] / 1e9:.1f} GB decoded) and writes about "
                f"{_size(est['disk_bytes_estimate'])} of reduced-resolution levels to:\n{root}\n\nThe original is not "
                "changed. Cancel stops it and removes the unfinished folder. Continue?"), parent=self):
            return

        def work(token, log, progress):
            return pyramid.build(info, root, cancel=token.check if token is not None else None, progress=progress,
                                 log=log, gdal_cache_mb=st["gdal_cache_mb"], threads=st["threads"])

        def done(pyr):
            if ss.info is not None and ss.info.fingerprint == info.fingerprint:
                ss.overviews_built(pyr)
                self.survey_opened()
            m = pyr.manifest
            self.app.status.set(f"Display overviews ready in {m['seconds']} s ({len(m['levels'])} levels)"
                                + (f"; UNREADABLE rows {m['unreadable_rows']}" if m.get("unreadable_rows") else ""))

        self.app._run(work, done, on_stop=lambda status, msg: self.app.status.set(
            f"Display overviews {status}: {(msg or '').splitlines()[0][:200] if msg else ''} — nothing was kept."))

    def make_fast_copy(self):
        """Write a lossless, tiled copy with internal overviews of the current survey image, check it pixel by pixel
        and read from it (through the shared worker/Cancel). The original is only read."""
        ss = self.survey
        if self.app.busy or not ss.active or not ss.pixels_available or ss.fast is not None:
            return
        import shutil
        from survey import fastcopy
        info, st = ss.info, ss.settings()
        est = fastcopy.estimate(info)
        folder = fastcopy.suggest_folder(info, ss.project.folder)
        ans = messagebox.askyesnocancel("Make fast copy", (
            f"A fast copy of {info.name} holds the same pixels (lossless ZSTD, tiled, overviews inside) so the map "
            f"and Assist read it quickly.\n\nIt reads the whole original once ({_size(est['read_bytes'])}, "
            f"{est['decoded_bytes'] / 1e9:.1f} GB decoded), writes about {_size(est['disk_bytes_estimate'])}, then reads "
            "the copy back and compares every pixel. A large image takes a long time; Cancel stops it and removes the "
            f"unfinished file. The original is not changed.\n\nWrite it to:\n{folder}\n\nYes = this folder, "
            "No = choose another folder."), parent=self)
        if ans is None:
            return
        if ans is False:
            chosen = filedialog.askdirectory(parent=self, title="Folder for the fast copy", mustexist=False)
            if not chosen:
                return
            folder = Path(chosen)
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(folder).free
        except OSError as exc:
            messagebox.showerror("Make fast copy", f"The folder cannot be used: {exc}", parent=self)
            return
        if free < est["need_free_bytes"]:
            messagebox.showerror("Make fast copy", (
                f"{folder} has {_size(free)} free; the copy needs about {_size(est['need_free_bytes'])} with margin. "
                "Choose a folder on a drive with more space."), parent=self)
            return
        proj_path = ss.project.path

        def work(token, log, progress):
            return fastcopy.make(info, folder, cancel=token.check if token is not None else None, progress=progress,
                                 log=log, gdal_cache_mb=st["gdal_cache_mb"], threads=st["threads"])

        def done(fc):
            m = fc.manifest
            if ss.active and ss.project.path == proj_path:
                try:
                    ss.use_fast_copy(fc)
                except Exception as exc:
                    messagebox.showerror("Fast copy", str(exc), parent=self)
                self.survey_opened()
            self.app.status.set(f"Fast copy ready in {m['seconds']} s: every pixel matched the original"
                                + (f"; UNREADABLE rows of the original {m['unreadable_rows']}" if m.get("unreadable_rows") else ""))

        self.app._run(work, done, on_stop=lambda status, msg: self.app.status.set(
            f"Fast copy {status}: {(msg or '').splitlines()[0][:200] if msg else ''} — the unfinished file was removed."))

    def shutdown(self):
        """Stop the survey tile worker and close the project (on application close)."""
        try:
            self.survey.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ drawing and checks
    def set_source(self, path):
        try:
            self.session.set_source(path)
        except BusyError as exc:
            messagebox.showerror("Drawing", str(exc), parent=self)
            return
        self.app.file.set(self.session.source)   # the main converter and the IBM window start from it too
        self.load_cached_check()
        if self.session.job is not None:
            self.show("results")
        else:
            self.show("drawing")
        if not self.session.check_valid and self.session.job is None and Path(self.session.source).suffix.lower() == ".dxf":
            try:
                small = Path(self.session.source).stat().st_size <= AUTO_CHECK_MB * 2 ** 20
            except OSError:
                small = False
            if small:
                self.after_idle(self._auto_check)

    def _auto_check(self):
        """The automatic check after choosing a small drawing, if it is still needed when it fires (the output folder
        or a setting may have changed in between and brought a matching earlier check)."""
        self.load_cached_check()
        s = self.session
        if s.source and not s.check_valid and s.job is None and not self.app.busy and not s.operation:
            self.run_check()

    def load_cached_check(self):
        """Reuse the newest completed check of this request (same drawing, rules, decisions, mapping, options)."""
        s = self.session
        if not s.source or s.operation:
            return
        key = s.request_key()
        if s.check and s.check.get("key") == key:
            return
        res = mineplan_job.find_check(s.settings.out_root, key)
        if res:
            s.check = {"key": key, "result": res, "dir": res.get("dir"), "finished": res.get("finished_epoch") or time.time()}
            s._changed("check")

    def _engine_log(self, token, log, progress):
        from ibm_dialog import _progress_of
        state = {"p": 0.0}

        def f(line):
            if token is not None:
                token.check()
            state["p"] = _progress_of(line, state["p"], state)
            log(line)
            progress(state["p"], line)
        return f

    def run_check(self):
        if self.app.busy:
            return
        try:
            op = self.session.begin("check")
        except (BusyError, ValueError) as exc:
            messagebox.showerror("Check", str(exc), parent=self)
            return
        req = op["request"]

        def work(token, log, progress):
            from ibm_engine import pipeline
            from ibm_engine.dwg_input import as_dxf
            lg = self._engine_log(token, log, progress)
            rules, mapping, params, record = ibm_review.prepare_run(req)
            with as_dxf(req.source, req.dwg_converter, lg, token) as dxf:
                res = pipeline.preflight(dxf, req.out_root, mapping=mapping, rules=rules, params=params, log=lg,
                                         cancel=token.check if token is not None else None, source=req.source, request=record)
            keep = {k: res.get(k) for k in ("issues", "path", "dir", "plates", "mode", "seconds", "peak_rss_mb", "batches")}
            keep["finished_epoch"] = time.time()
            ibm_review._atomic_json(Path(res["dir"]) / mineplan_job.CHECK_RESULT, keep)
            return keep

        def done(res):
            self.session.finish_check(op, res)
            self.app.status.set(f"Check finished: {len(res.get('issues') or [])} item(s). Record: {res.get('dir')}")
            if self.current in ("drawing", "checks"):
                self.show("checks")

        self.show("checks")
        self.app._run(work, done, on_stop=lambda status, msg: self.session.stopped(op, status, msg))

    # ------------------------------------------------------------------ export and rebuild
    def run_export(self, kind="export"):
        if self.app.busy:
            return
        s = self.session
        if s.pending_decisions and not messagebox.askyesno(
                "Unsaved review decisions", f"{s.pending_decisions} row(s) have a category assigned in Review but not saved. "
                "This export will not use them. Export anyway?", parent=self):
            self.show("review")
            return
        if s.settings.strict and not messagebox.askyesno(
                "Strict batches", "Strict batches are on. This export will NOT include:\n\n• "
                + "\n• ".join(mineplan_job.omitted_by_strict()) + "\n\nThe report will record what was left out. Continue?",
                parent=self):
            return
        if kind == "rebuild" and s.job is not None:
            try:                                 # a rebuild repeats the job's own request with the current decisions
                old = ibm_review.request_of_job(s.job)
                if Path(old.source).resolve() == Path(s.source) and old.params != s.request().params:
                    if not messagebox.askyesno("Rebuild with the current settings?", "The processing options changed since "
                                               "this job. The rebuild uses the current options. Continue?", parent=self):
                        return
            except ValueError:
                pass
        try:
            op = s.begin(kind)
        except (BusyError, ValueError) as exc:
            messagebox.showerror("Export", str(exc), parent=self)
            return
        req = op["request"]
        before = ibm_review.job_summary(s.job) if s.job is not None else None
        latest_before = ibm_review._read_json(Path(req.out_root) / "LATEST_ATTEMPT.json", {}) or {}

        def work(token, log, progress):
            from ibm_engine import pipeline
            from ibm_engine.dwg_input import as_dxf
            lg = self._engine_log(token, log, progress)
            rules, mapping, params, record = ibm_review.prepare_run(req)
            with as_dxf(req.source, req.dwg_converter, lg, token) as dxf:
                R = pipeline.run(dxf, req.out_root, mapping=mapping, rules=rules, log=lg, overlays=req.overlays,
                                 cancel=token.check if token is not None else None, params=params, request=record)
            return {"job_dir": R.get("job_dir"), "published": R.get("published", True), "out": R["out"],
                    "verdict": R["verdict"], "tool_failures": R.get("tool_failures") or {}}

        def done(res):
            msg = None if res["published"] else ("INCOMPLETE — not published: output generation failed for "
                                                 + ", ".join(res["tool_failures"]) + f". Files kept for inspection: {res['out']}")
            if res["published"]:
                self.app.last_output = res["out"]
                self.app.open_button.configure(state="normal")
                after = ibm_review.job_summary(res["job_dir"])
                self.pages["results"].comparison = (before, after) if before else None
            s.finish_export(op, res["job_dir"], published=res["published"], message=msg)
            self.app.status.set(f"Mining plan package {res['verdict']}: {res['out']}" if res["published"] else msg)
            self.show("results")

        def stopped(status, message):
            lat = ibm_review._read_json(Path(req.out_root) / "LATEST_ATTEMPT.json", {}) or {}
            where = ""
            if lat.get("job_id") and lat.get("job_id") != latest_before.get("job_id"):
                meta = ibm_review._read_json(Path(req.out_root) / "jobs" / lat["job_id"] / "job.json", {}) or {}
                where = (f" while {meta.get('stopped_while') or '—'}; job folder {Path(req.out_root) / 'jobs' / lat['job_id']} "
                         "(RUN_FAILED.md)")
            keep = " The shown result is unchanged." if s.job is not None else ""
            s.stopped(op, status, (message.splitlines()[0][:200] if message else "") + where + keep)
            self.show("results")

        self.app._run(work, done, on_stop=stopped)
        self.refresh()
