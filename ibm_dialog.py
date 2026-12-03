"""IBM mining plan window: the deterministic engine (ibm_engine/) inside MinePlan Earth.

Pre-flight check -> Convert all plates -> read the verdict -> decide new signatures once.
No AI and no network: same DXF + same rule library = byte-identical output.
"""
from __future__ import annotations

import json
import os
import re
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ui_layout import FlowRow, fit_window

STEP_PROGRESS = [("Step 1", 0.03), ("Step 2", 0.08), ("Step 3", 0.10), ("Step 5", 0.12), ("Step 4", 0.15), ("Step 6", 0.18),
                 ("Steps 7", 0.20), ("Steps 10", 0.55), ("Step 11b", 0.70), ("Step 13", 0.78), ("Step 14", 0.85), ("Step 15", 1.0)]


def _progress_of(line, last, state=None):
    """Progress from the engine log. Batched mode (large drawings) reports stages and batches i/n; its per-batch
    'Step' lines are ignored so the bar does not jump."""
    import re as _re
    state = state if state is not None else {}
    if line.startswith("Batched mode"):
        state["batched"] = True
    if state.get("batched"):
        m = _re.search(r"indexing: (\d+) %", line)
        if m:
            return max(last, 0.15 * int(m.group(1)) / 100)
        m = _re.match(r"Batched — 4([AB]) batch (\d+)/(\d+)", line)
        if m:
            i, n = int(m.group(2)), int(m.group(3))
            return max(last, (0.20 + 0.15 * (i - 1) / n) if m.group(1) == "A" else (0.35 + 0.60 * (i - 1) / n))
        if line.startswith("Batched — 3"):
            return max(last, 0.17)
        if line.startswith("Batched — 5"):
            return max(last, 0.96)
        if line.startswith("Step 15"):
            return 1.0
        return last
    for key, p in STEP_PROGRESS:
        # "Step 1" must not consume "Step 13", "Step 14" or "Step 15".
        if line.startswith(key) and (len(line) == len(key) or not line[len(key)].isdigit()):
            return max(last, p)
    return last


MODES = [("Auto (batched above 150 MB)", "auto"), ("Batched (bounded memory)", "batched"), ("Single pass (whole drawing)", "single")]


class IBMDialog(tk.Toplevel):
    def __init__(self, app):
        # Resolve engine dependencies before creating a native window. A failed
        # import after Toplevel.__init__ leaves an empty, orphaned dialog.
        from ibm_engine.pipeline import RULES_DIR
        super().__init__(app)
        self.app = app
        self.title("IBM mining plan — all plates to KMZ + shapefiles (deterministic, no AI)")
        self.transient(app)                      # stays above the (often maximised) main window while a run is going
        self.default_size = fit_window(self, 860, 620, 720, 520)
        src = app.file.get().strip()
        self.input = tk.StringVar(value=src)
        self.output = tk.StringVar(value=self._default_out(src))
        self.mapping = tk.StringVar()
        self.rules = tk.StringVar(value=str(RULES_DIR / "default_template.json"))
        self.overlays = tk.BooleanVar(value=True)
        self.mode = tk.StringVar(value=MODES[0][0])
        self.tiles = tk.BooleanVar(value=True)
        self.strict = tk.BooleanVar(value=False)
        self.last_out = None
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        intro = ttk.Label(body, text="Har plate ki alag KMZ, ek combined all-year KMZ, shapefiles, QA report aur DWG corrections list. "
                                     "Pehle pre-flight chalayein; 🔴 aaye to DWG theek karwa kar dobara chalayein.", wraplength=800)
        intro.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        body.bind("<Configure>", lambda e: intro.configure(wraplength=max(200, e.width - 40)), add="+")
        rows = [("DXF / DWG", self.input, self._pick_input), ("Output folder", self.output, self._pick_output),
                ("Mapping (optional)", self.mapping, self._pick_mapping), ("Rule library", self.rules, self._pick_rules)]
        for i, (lab, var, cmd) in enumerate(rows, start=1):
            ttk.Label(body, text=lab).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(body, textvariable=var).grid(row=i, column=1, sticky="ew", padx=6)
            ttk.Button(body, text="Choose…", command=cmd).grid(row=i, column=2, sticky="e")
        # two option rows: on one row the last check box was cut off at the window's default width
        opts = ttk.Frame(body)
        opts.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Checkbutton(opts, text="Overlay pictures (PNG)", variable=self.overlays).pack(side="left")
        ttk.Label(opts, text="   Mode").pack(side="left")
        ttk.Combobox(opts, textvariable=self.mode, values=[m for m, _ in MODES], state="readonly", width=34).pack(side="left", padx=4)
        opts2 = ttk.Frame(body)
        opts2.grid(row=6, column=0, columnspan=3, sticky="w", pady=(2, 4))
        ttk.Checkbutton(opts2, text="Low-memory tiled reading (large drawings)", variable=self.tiles).pack(side="left")
        ttk.Checkbutton(opts2, text="Strict batches (no combined KMZ / year shapefiles)", variable=self.strict).pack(side="left", padx=12)
        self.option_rows = (opts, opts2)
        # the actions wrap onto a second row in a narrow window instead of being cut off at its edge
        self.action_row = bar = FlowRow(body, gap=8)
        bar.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(8, 8))
        self.pre_btn = bar.add(ttk.Button(bar, text="1. Pre-flight check", command=self._preflight))
        self.run_btn = bar.add(ttk.Button(bar, text="2. Convert all plates", command=self._convert, style="Accent.TButton"))
        self.cancel_btn = bar.add(ttk.Button(bar, text="Cancel run", command=self._cancel, state="disabled"))
        self.open_btn = bar.add(ttk.Button(bar, text="Open output folder", command=self._open, state="disabled"))
        self.sig_btn = bar.add(ttk.Button(bar, text="Review new signatures", command=self._review, state="disabled"))
        bar.add(ttk.Button(bar, text="Close", command=self.destroy))
        self.text = tk.Text(body, wrap="word", height=18, font=("Consolas", 9))
        self.text.grid(row=8, column=0, columnspan=3, sticky="nsew")
        sb = ttk.Scrollbar(body, command=self.text.yview)
        sb.grid(row=8, column=3, sticky="ns")
        self.text.configure(yscrollcommand=sb.set)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(8, weight=1)
        self._show("Ready. Choose the drawing and press 1. Pre-flight check.")

    # ------------------------------------------------------------------ helpers
    def params(self):
        """Engine parameters from the window's options (the same switches as ibm-export --mode / --no-tiles /
        --strict-batches)."""
        import dataclasses
        from ibm_engine.params import DEFAULT
        mode = dict(MODES).get(self.mode.get(), "auto")
        return dataclasses.replace(DEFAULT, batched_mode=mode, tile_extraction=bool(self.tiles.get()),
                                   batched_combined=not self.strict.get())

    @staticmethod
    def _default_out(src):
        if not src:
            return ""
        p = Path(src)
        return str(p.with_name(p.stem + "_IBM_KMZ"))

    def _show(self, s):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", s)
        self.text.configure(state="disabled")

    def _pick_input(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("CAD drawing", "*.dxf *.dwg"), ("All files", "*.*")])
        if p:
            self.input.set(p)
            if not self.output.get():
                self.output.set(self._default_out(p))

    def _pick_output(self):
        p = filedialog.askdirectory(parent=self, title="Choose a new or empty output folder")
        if p:
            self.output.set(p)

    def _pick_mapping(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Mapping JSON", "*.json")])
        if p:
            self.mapping.set(p)

    def _pick_rules(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Rule library JSON", "*.json")])
        if p:
            self.rules.set(p)

    def _check_input(self):
        src = self.input.get().strip()
        if not src or not Path(src).is_file():
            raise ValueError("Choose the DXF or DWG file first.")
        if Path(src).suffix.lower() not in (".dxf", ".dwg"):
            raise ValueError("Use a .dxf or .dwg file.")
        if self.mapping.get().strip() and not Path(self.mapping.get().strip()).is_file():
            raise ValueError("Mapping file not found.")
        if not Path(self.rules.get().strip()).is_file():
            raise ValueError("Rule library file not found.")
        return src

    def _cancel(self):
        if self.app.busy:
            self.app._cancel()

    @staticmethod
    def _read_json(path):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _alive(self):
        """False once the window has been closed (a run started here goes on and reports in the main window)."""
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _watch(self, state, on_stop):
        """Follow a run started from this window. done() handles a finished run; a cancelled or failed one never
        reaches it, so this says what happened here too instead of leaving the previous result on screen."""
        if not self._alive():
            return
        if self.app.busy:
            self.after(250, lambda: self._watch(state, on_stop))
            return
        self.cancel_btn.configure(state="disabled")
        if not state.get("done"):
            on_stop()

    def _preflight_stopped_message(self, out, before):
        """What a cancelled / failed pre-flight left: its own PREFLIGHT.json says where it stopped."""
        root = Path(out) / "preflight"
        new = sorted(d for d in (root.iterdir() if root.is_dir() else []) if d.name not in before)
        meta = self._read_json(new[-1] / "PREFLIGHT.json") if new else {}
        if not meta.get("status"):
            return "Pre-flight check stopped before it started — see the status bar and the Activity tab."
        word = {"cancelled": "CANCELLED", "failed": "FAILED"}.get(meta["status"], meta["status"])
        return (f"Pre-flight check {word} while: {meta.get('stopped_while', '?')}.\n\n{meta.get('message') or ''}\n\n"
                f"Record: {new[-1] / 'PREFLIGHT.json'}. Earlier pre-flight reports in {root} are kept.")

    def _stopped_message(self, out, before):
        """What a cancelled / failed run left, from the engine's own records (LATEST_ATTEMPT.json, job.json,
        CURRENT.json): nothing was published and the current result is unchanged."""
        out = Path(out)
        lat = self._read_json(out / "LATEST_ATTEMPT.json")
        cur = self._read_json(out / "CURRENT.json")
        keep = (f"The current result is unchanged: job {cur['job_id']} ({out / cur['path']})." if cur.get("job_id") else
                "There is no published result in this output folder yet.")
        if not lat.get("job_id") or lat.get("job_id") == before.get("job_id"):
            return ("Stopped before a job was started — see the status bar and the Activity tab. Nothing was published.\n\n"
                    + keep)
        job = out / "jobs" / lat["job_id"]
        meta = self._read_json(job / "job.json")
        status = meta.get("status") or lat.get("status")
        head = {"cancelled": "⏹ CANCELLED", "failed": "🔴 FAILED", "publication_failed": "🔴 COULD NOT PUBLISH"}.get(status, f"STOPPED ({status})")
        L = [f"{head} — nothing from this run was published.", f"Stopped while: {meta.get('stopped_while') or '—'}"]
        if meta.get("message") and status != "cancelled":
            L.append(f"Message: {str(meta['message'])[:400]}")
        L += [f"Job folder: {job}", "  RUN_FAILED.md says what happened; any partial files are in partial_output_DO_NOT_USE "
                                    "(do not use or upload them).", "", keep]
        self.last_out = str(job)
        return "\n".join(L)

    def _engine_log(self, token, log, progress):
        state = {"p": 0.0}

        def f(line):
            if token is not None:
                token.check()
            state["p"] = _progress_of(line, state["p"], state)
            log(line)
            progress(state["p"], line)
        return f

    # ------------------------------------------------------------------ actions
    def _preflight(self):
        if self.app.busy:
            return
        try:
            src = self._check_input()
            # results go under the chosen output folder, <out>/preflight/<id>/ (never beside the drawing; earlier checks kept)
            out = Path(self.output.get().strip() or self._default_out(src))
        except Exception as exc:
            messagebox.showerror("Pre-flight", str(exc), parent=self)
            return
        mapping, rules, dwg = self.mapping.get().strip() or None, self.rules.get().strip(), self.app.dwg.get()
        prm = self.params()                      # the same mode / tiles / batch options as Convert
        self.last_out = str(out)
        self.open_btn.configure(state="normal")

        def op(token, log, progress):
            from ibm_engine import pipeline
            from ibm_engine.dwg_input import as_dxf
            lg = self._engine_log(token, log, progress)
            with as_dxf(src, dwg, lg, token) as dxf:
                res = pipeline.preflight(dxf, out, mapping=pipeline.load_mapping(mapping), rules=rules, params=prm, log=lg,
                                         cancel=token.check if token is not None else None, source=src)
            return res | {"plates": [pipeline.plate_scope_line(r) for r in res["plates"]]}

        state = {"done": False}

        def done(res):
            state["done"] = True
            red = [i for i in res["issues"] if i["flag"] == "🔴"]
            from ibm_engine.pipeline import preflight_scope_lines
            L = [("🔴 " if red else "🟡 " if res["issues"] else "🟢 ") + f'{len(res["issues"])} item(s) to fix, {len(red)} red.',
                 *preflight_scope_lines(len(red)),
                 f'Full list: {res["path"]}',
                 f'Mode: {res["mode"]}' + (f' ({len(res["batches"])} batches)' if res.get("batches") else "")
                 + f'; {res["seconds"]} s; process peak memory '
                 + (f'{res["peak_rss_mb"]:.0f} MB' if res.get("peak_rss_mb") is not None else "not measured"), "",
                 "Plates found (kind, map margin around the lease, map region — check before converting; a mapping file "
                 "can set plates.<title>.kind or map_buffer_m):"]
            L += [f"  {line}" for line in res["plates"]]
            L += ["", "Top items:"] + [f'  {i["flag"]} {i["what"]} — {i["where"]}: {i["detail"][:140]}' for i in (red + [i for i in res["issues"] if i["flag"] != "🔴"])[:25]]
            self.app.status.set("Pre-flight done: " + res["path"])
            if self._alive():
                self._show("\n".join(L))
        before = {d.name for d in (out / "preflight").iterdir()} if (out / "preflight").is_dir() else set()
        self._show(f"Pre-flight check of {Path(src).name} ({prm.batched_mode} mode)… Results go to {out / 'preflight'}. "
                   "(Cancel run stops it.)")
        self.app._run(op, done)
        self.cancel_btn.configure(state="normal")
        self.after(250, lambda: self._watch(state, lambda: self._show(self._preflight_stopped_message(out, before))))

    def _convert(self):
        if self.app.busy:
            return
        try:
            src = self._check_input()
            out = Path(self.output.get().strip() or self._default_out(src))   # each run: <out>/jobs/<id>, nothing replaced
        except Exception as exc:
            messagebox.showerror("Convert", str(exc), parent=self)
            return
        mapping, rules, dwg, overlays = self.mapping.get().strip() or None, self.rules.get().strip(), self.app.dwg.get(), self.overlays.get()
        prm = self.params()
        self.last_out = str(out)                 # so RUN_FAILED.md / GEOREFERENCE_HELP.md can be opened after a failure
        self.open_btn.configure(state="normal")

        def op(token, log, progress):
            from ibm_engine import pipeline
            from ibm_engine.dwg_input import as_dxf
            lg = self._engine_log(token, log, progress)
            try:
                with as_dxf(src, dwg, lg, token) as dxf:
                    R = pipeline.run(dxf, out, mapping=pipeline.load_mapping(mapping), rules=rules, log=lg, overlays=overlays,
                                     cancel=token.check if token is not None else None, params=prm)
            except Exception as exc:
                if type(exc).__name__ == "CancelledError":
                    raise
                job = Path(getattr(exc, "job_dir", "") or out)
                notes = [p for p in ("RUN_FAILED.md", "GEOREFERENCE_HELP.md", "mapping_to_fill.json") if (job / p).exists()]
                self.last_out = str(job)
                raise RuntimeError(f"{exc}\n\nKuch publish nahi hua (pichla result CURRENT.json mein waisa hi hai). Job folder: {job}\n"
                                   "Padhein: " + ", ".join(notes)) from exc
            return {"verdict": R["verdict"], "out": R["out"], "plates": len(R["kmz"]), "combined": bool(R.get("combined")),
                    "issues": R["issues"], "seconds": R["seconds"], "zips": sorted(R["shp"]["zips"]),
                    "years": dict(R["shp"].get("year_status", {})),
                    "published": R.get("published", True), "tool_failures": R.get("tool_failures") or {}}

        state = {"done": False}
        before = self._read_json(out / "LATEST_ATTEMPT.json")

        def done(res):
            state["done"] = True
            self.last_out = res["out"]
            self.app.last_output = res["out"]
            self.app.open_button.configure(state="normal")
            icon = {"RED": "🔴", "YELLOW": "🟡", "GREEN": "🟢"}[res["verdict"]]
            L = [f'{icon} {res["verdict"]} — {res["plates"]} plate KMZ' + (" + combined KMZ" if res["combined"] else "") +
                 f', {len(res["zips"])} shapefile zips ({res["seconds"]} s)', f'Output: {res["out"]}',
                 "Read QA_REPORT.md first; give DWG_CORRECTIONS.md to the drafter.", ""]
            if not res["published"]:
                L = ["⚠ INCOMPLETE — NOT published as the current result (CURRENT.json unchanged). Output generation failed for: "
                     + "; ".join(f"{k}: {v}"[:160] for k, v in res["tool_failures"].items()),
                     f'Partial files kept for inspection only: {res["out"]} (see INCOMPLETE.md). Do not upload them.', ""] + L
            from ibm_engine.report import YEAR_STATUS_LABEL, issue_order
            missing = [(n, ys) for n, ys in sorted(res.get("years", {}).items()) if ys.get("status") != "written"]
            if missing:                          # say why a year file is absent here too: the issue list below is cut at 30
                L += ["Year shapefiles not produced (see QA_REPORT.md; a review state is not evidence of no working):"]
                L += [f'  {"🟡" if ys.get("review") else "·"} {n} (plate {ys.get("plate") or "—"}): '
                      f'{YEAR_STATUS_LABEL.get(ys["status"], ys["status"])}' for n, ys in missing]
                L.append("")
            L += [f'  {i["flag"]} {i["what"]} — {i["where"]}: {i["detail"][:140]}' for i in sorted(res["issues"], key=issue_order)[:30]]
            if len(res["issues"]) > 30:
                L.append(f'  … first 30 of {len(res["issues"])} items (🔴 first); the full list is in DWG_CORRECTIONS.md.')
            if self._alive():                    # the window may have been closed while the run went on
                self.open_btn.configure(state="normal")
                self.sig_btn.configure(state="normal")
                self._show("\n".join(L))
            try:
                rep = (Path(res["out"]) / "QA_REPORT.md").read_text(encoding="utf-8")
                self.app._set_text(self.app.report_text, rep)
            except OSError:
                pass
            self.app.status.set((f'IBM export INCOMPLETE (not published): {res["out"]}' if not res["published"]
                                 else f'IBM export {res["verdict"]}: {res["out"]}'))
        self._show(f"Converting {Path(src).name}\n→ {out}\n\nMode: {self.mode.get()}; tiled reading "
                   f"{'on' if prm.tile_extraction else 'off'}; strict batches {'on' if not prm.batched_combined else 'off'}; "
                   f"overlays {'on' if overlays else 'off'}.\nProgress is in the status bar and the Activity tab. Cancel run stops it; "
                   "nothing is published unless the run finishes.")
        self.app._run(op, done)
        self.cancel_btn.configure(state="normal")
        self.after(250, lambda: self._watch(state, lambda: self._show(self._stopped_message(out, before))))

    def _open(self):
        if self.last_out:
            try:
                os.startfile(self.last_out)
            except (OSError, AttributeError):
                messagebox.showinfo("Output", self.last_out, parent=self)

    def _review(self):
        if not self.last_out:
            return
        p = Path(self.last_out) / "new_signatures.json"
        if not p.exists():
            messagebox.showinfo("New signatures", "No new_signatures.json in the output folder.", parent=self)
            return
        rows = json.loads(p.read_text(encoding="utf-8"))
        if not rows:
            messagebox.showinfo("New signatures", "Nothing unknown — every entity matched the index or a rule.", parent=self)
            return
        SignatureReview(self, rows, self.rules.get().strip(), self.last_out)


class SignatureReview(tk.Toplevel):
    """Decide each unknown signature once; saved in the rule library with date, name and scope (guide 8.2).
    Default scope is this drawing only; 'template' makes it apply to every drawing of this drafting style."""

    def __init__(self, parent, rows, rules_path, out_dir=None):
        super().__init__(parent)
        from ibm_engine import rulebook
        self.rulebook = rulebook
        self.rules_path = rules_path
        self.rules = rulebook.load(rules_path)
        self.rows = rows
        self.out_dir = Path(out_dir) if out_dir else None
        self.title("Review new signatures — decide once, saved as a rule")
        self.default_size = fit_window(self, 1000, 560, 720, 420)
        keys = [""] + sorted(self.rules["features"])
        top = ttk.Frame(self, padding=10)
        top.pack(fill="both", expand=True)
        intro = ttk.Label(top, text="Har row ek aisa signature hai jo index ya rules se pehchana nahi gaya. Pehle 'Preview' se dekhein ki kaun "
                                    "si entities hain (red). Feature chunein (pakka na ho to khaali chhodein), scope chunein, apna naam "
                                    "likhein, Save karein.", wraplength=960)
        intro.pack(side="top", anchor="w")
        top.bind("<Configure>", lambda e: intro.configure(wraplength=max(200, e.width - 24)), add="+")
        # The form is packed at the bottom before the table, so the table gives up space first and Preview, Feature,
        # Scope, Decided by and Save stay visible at the default size (validation F6); the table scrolls instead.
        form = ttk.Frame(top)
        form.pack(side="bottom", fill="x", pady=(6, 0))
        self.form_row = row1 = FlowRow(form, gap=6)
        row1.pack(side="top", fill="x")
        row1.add(ttk.Button(row1, text="Preview", command=self._preview))
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Feature:").pack(side="left")
        self.feat = ttk.Combobox(pair, values=keys, state="readonly", width=16)
        self.feat.pack(side="left", padx=4)
        row1.add(pair, gap_before=12)
        pair = ttk.Frame(row1)
        ttk.Label(pair, text="Scope:").pack(side="left")
        self.scope = ttk.Combobox(pair, values=["drawing", "template"], state="readonly", width=9)
        self.scope.set("drawing")
        self.scope.pack(side="left", padx=4)
        row1.add(pair, gap_before=12)
        row1.add(ttk.Button(row1, text="Set for selected", command=self._set))
        row2 = ttk.Frame(form)
        row2.pack(side="top", fill="x", pady=(6, 0))
        self.save_btn = ttk.Button(row2, text="Save to rule library", command=self._save, style="Accent.TButton")
        self.save_btn.pack(side="right")
        ttk.Label(row2, text="Decided by:").pack(side="left")
        self.by = ttk.Entry(row2, width=18)
        self.by.pack(side="left", padx=4)
        table = ttk.Frame(top)
        table.pack(side="top", fill="both", expand=True, pady=(6, 0))
        cols = ("count", "type", "layer", "aci", "linetype", "pattern/block", "plates", "feature", "scope")
        self.tree = ttk.Treeview(table, columns=cols, show="headings", height=6)
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width={"layer": 120, "feature": 130, "plates": 160}.get(c, 80), minwidth=50)
        for i, r in enumerate(rows):
            self.tree.insert("", "end", iid=str(i), values=(r["count"], r["type"], r["layer"], r["aci"], r["lt_class"],
                                                           r.get("pattern") or r.get("block") or "", ", ".join(r.get("plates", {})),
                                                           r.get("feature", ""), r.get("scope", "drawing")))
        ys = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)

    def _preview(self):
        sel = self.tree.selection()
        if not sel:
            return
        r = self.rows[int(sel[0])]
        p = (self.out_dir / r["preview"]) if (self.out_dir and r.get("preview")) else None
        if p is None or not p.exists():
            messagebox.showinfo("Preview", "No preview picture (run the conversion with overlay pictures switched on).\n\nHandles: "
                                + "; ".join(f"plate {k}: {', '.join(v[:12])}" for k, v in r.get("plates", {}).items()), parent=self)
            return
        try:
            os.startfile(str(p))
        except (OSError, AttributeError):
            messagebox.showinfo("Preview", str(p), parent=self)

    def _set(self):
        for iid in self.tree.selection():
            vals = list(self.tree.item(iid, "values"))
            vals[-2], vals[-1] = self.feat.get(), self.scope.get()
            self.tree.item(iid, values=vals)
            self.rows[int(iid)]["feature"] = self.feat.get()
            self.rows[int(iid)]["scope"] = self.scope.get()

    def _save(self):
        by = self.by.get().strip()
        if not by:
            messagebox.showerror("Save", "Write your name — every rule keeps who decided and when.", parent=self)
            return
        if any(r.get("feature") and r.get("scope") == "template" for r in self.rows):
            if not messagebox.askyesno("Template scope", "Some decisions are set to 'template': they will apply to EVERY drawing converted "
                                                         "with this rule library. Continue?", parent=self):
                return
        added = 0
        try:
            for r in self.rows:
                if r.get("feature"):
                    added += bool(self.rulebook.add_decision(self.rules, r, r["feature"], by, scope=r.get("scope") or "drawing",
                                                             source_sha256=r.get("source_sha256"), plate_kinds=r.get("plate_kinds")))
            self.rulebook.save(self.rules, self.rules_path)
        except ValueError as exc:
            messagebox.showerror("Save", str(exc), parent=self)
            return
        messagebox.showinfo("Saved", f"{added} rule(s) saved to\n{self.rules_path}\n\nConvert again to apply them.", parent=self)
        self.destroy()
