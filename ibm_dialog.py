"""IBM mining plan window: the deterministic engine (ibm_engine/) inside MinePlan Earth.

Pre-flight check -> Convert all plates -> read the verdict -> review unresolved signatures -> save the decisions and
rebuild the same job. No AI and no network: same drawing + same rules + same settings = byte-identical output.

The window shows one job at a time (the current result of the output folder, or the run just finished). Review,
rebuild and file actions use that job; a save marks it "Results need rebuilding" until a rebuild succeeds. Decisions
are kept in the user's own decision store (ibm_review.py); rule-library files are only read.
"""
from __future__ import annotations

import json
import os
import re
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import ibm_review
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
        self.default_size = fit_window(self, 860, 640, 720, 540)
        src = app.file.get().strip()
        self.input = tk.StringVar(value=src)
        self.output = tk.StringVar(value=self._default_out(src))
        self.mapping = tk.StringVar()
        self.rules = tk.StringVar(value=str(RULES_DIR / "default_template.json"))
        self.overlays = tk.BooleanVar(value=True)
        self.mode = tk.StringVar(value=MODES[0][0])
        self.tiles = tk.BooleanVar(value=True)
        self.strict = tk.BooleanVar(value=False)
        self.last_out = None                     # folder "Open output folder" opens (a failed job's folder after a failure)
        self.job_dir = None                      # the job this window shows: review, rebuild and comparisons use it
        self.rule_info = tk.StringVar()
        self.state_info = tk.StringVar()
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        intro = ttk.Label(body, text="One KMZ per plate, a combined all-year KMZ, shapefiles, a QA report and a list of DWG "
                                     "corrections. Run the pre-flight check first; if it shows 🔴 items, have the drawing "
                                     "corrected and check again.", wraplength=800)
        intro.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        body.bind("<Configure>", lambda e: intro.configure(wraplength=max(200, e.width - 40)), add="+")
        rows = [("DXF / DWG", self.input, self._pick_input), ("Output folder", self.output, self._pick_output),
                ("Mapping (optional)", self.mapping, self._pick_mapping), ("Rule library", self.rules, self._pick_rules)]
        for i, (lab, var, cmd) in enumerate(rows, start=1):
            ttk.Label(body, text=lab).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(body, textvariable=var).grid(row=i, column=1, sticky="ew", padx=6)
            ttk.Button(body, text="Choose…", command=cmd).grid(row=i, column=2, sticky="e")
        self.rule_label = ttk.Label(body, textvariable=self.rule_info, wraplength=780, foreground="#667b83")
        self.rule_label.grid(row=5, column=1, columnspan=2, sticky="w", padx=6)
        body.bind("<Configure>", lambda e: self.rule_label.configure(wraplength=max(200, e.width - 160)), add="+")
        # two option rows: on one row the last check box was cut off at the window's default width
        opts = ttk.Frame(body)
        opts.grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Checkbutton(opts, text="Overlay pictures (PNG)", variable=self.overlays).pack(side="left")
        ttk.Label(opts, text="   Mode").pack(side="left")
        ttk.Combobox(opts, textvariable=self.mode, values=[m for m, _ in MODES], state="readonly", width=34).pack(side="left", padx=4)
        opts2 = ttk.Frame(body)
        opts2.grid(row=7, column=0, columnspan=3, sticky="w", pady=(2, 4))
        ttk.Checkbutton(opts2, text="Low-memory tiled reading (large drawings)", variable=self.tiles).pack(side="left")
        ttk.Checkbutton(opts2, text="Strict batches (no combined KMZ / year shapefiles)", variable=self.strict).pack(side="left", padx=12)
        self.option_rows = (opts, opts2)
        # the actions wrap onto a second row in a narrow window instead of being cut off at its edge
        self.action_row = bar = FlowRow(body, gap=8)
        bar.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(8, 4))
        self.pre_btn = bar.add(ttk.Button(bar, text="1. Pre-flight check", command=self._preflight))
        self.run_btn = bar.add(ttk.Button(bar, text="2. Convert all plates", command=self._convert, style="Accent.TButton"))
        self.cancel_btn = bar.add(ttk.Button(bar, text="Cancel run", command=self._cancel, state="disabled"))
        self.sig_btn = bar.add(ttk.Button(bar, text="Review unresolved signatures", command=self._review, state="disabled"))
        self.rebuild_btn = bar.add(ttk.Button(bar, text="Rebuild export", command=self.rebuild, state="disabled"))
        self.open_btn = bar.add(ttk.Button(bar, text="Open output folder", command=self._open, state="disabled"))
        bar.add(ttk.Button(bar, text="Close", command=self.destroy))
        # the state of the shown job: current, or out of date after a save (never colour alone: the text says it)
        self.state_label = tk.Label(body, textvariable=self.state_info, anchor="w", justify="left", wraplength=800,
                                    padx=8, pady=5, bg="#eef5f6", fg="#18333b")
        self.state_label.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(2, 6))
        body.bind("<Configure>", lambda e: self.state_label.configure(wraplength=max(200, e.width - 40)), add="+")
        self.text = tk.Text(body, wrap="word", height=16, font=("Consolas", 9))
        self.text.grid(row=10, column=0, columnspan=3, sticky="nsew")
        sb = ttk.Scrollbar(body, command=self.text.yview)
        sb.grid(row=10, column=3, sticky="ns")
        self.text.configure(yscrollcommand=sb.set)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(10, weight=1)
        self.rules.trace_add("write", lambda *_: self._refresh_rules())
        self.output.trace_add("write", lambda *_: self._load_current())
        self._refresh_rules()
        self._show("Ready. Choose the drawing and press 1. Pre-flight check.")
        self._load_current()

    # ------------------------------------------------------------------ helpers
    def params(self):
        """Engine parameters from the window's options (the same switches as ibm-export --mode / --no-tiles /
        --strict-batches)."""
        import dataclasses
        from ibm_engine.params import DEFAULT
        mode = dict(MODES).get(self.mode.get(), "auto")
        return dataclasses.replace(DEFAULT, batched_mode=mode, tile_extraction=bool(self.tiles.get()),
                                   batched_combined=not self.strict.get())

    def request(self, src, out):
        """What a conversion started from this window's fields runs with (stored in the job, for a rebuild)."""
        return ibm_review.RunRequest(source=str(src), out_root=str(out), rules_base=self.rules.get().strip(),
                                     mapping=self.mapping.get().strip() or None, params=self.params().as_dict(),
                                     overlays=bool(self.overlays.get()), dwg_converter=self.app.dwg.get())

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

    def _refresh_rules(self):
        """Say which rule library and which saved decisions a run started now would use."""
        path = self.rules.get().strip()
        if not path or not Path(path).is_file():
            self.rule_info.set("Rule library file not found.")
            return
        try:
            _rules, src = ibm_review.effective_rules(path)
        except (OSError, ValueError) as exc:
            self.rule_info.set(f"Rule library cannot be read: {exc}")
            return
        mine = (f"your saved decisions: {src.user_decisions_applied} (revision {src.store_revision})" if src.store_exists
                else "no saved decisions yet")
        extra = f"; {len(src.not_applicable)} saved decision(s) do not fit this library and are not used" if src.not_applicable else ""
        self.rule_info.set(f"{src.base_decisions} decision(s) inside the library file (only read); {mine}{extra}. "
                           f"Decisions are saved in {src.store_path}.")

    def _load_current(self):
        """Show the current (last published) result of the output folder, if it has one."""
        if self.app.busy:
            return
        out = self.output.get().strip()
        job = ibm_review.current_job(out) if out and Path(out).is_dir() else None
        self.job_dir = job
        if job is not None:
            shown = ibm_review.output_dir_of(job)
            self.last_out = str(shown) if shown else str(job)
        self._refresh_state()

    def _refresh_state(self):
        """The shown job's state: current, or out of date (with the reasons) after decisions, rules, mapping or the
        drawing changed. A result that needs rebuilding is never presented as current."""
        if not self._alive():
            return
        if self.job_dir is None or not Path(self.job_dir).is_dir():
            self.job_dir = None
            self.state_info.set("No published result in this output folder yet.")
            self.state_label.configure(bg="#eef5f6", fg="#18333b")
            for b in (self.sig_btn, self.rebuild_btn):
                b.configure(state="disabled")
            if self.last_out is None:
                self.open_btn.configure(state="disabled")
            return
        s = ibm_review.job_summary(self.job_dir)
        reasons = ibm_review.job_staleness(self.job_dir, hash_source=False)
        unresolved = s["unresolved_items"]
        counts = (f"{unresolved} unresolved item(s) to review" if unresolved is not None else "unresolved items not listed")
        if reasons:
            self.state_info.set(f"⚠ RESULTS NEED REBUILDING — {'; '.join(reasons)}. The files of job {s['job_id']} have not "
                                "changed. Press Rebuild export to apply the changes with the same drawing and settings.")
            self.state_label.configure(bg="#fff4e5", fg="#7a3d00")
        else:
            self.state_info.set(f"✓ Current result: job {s['job_id']}, finished {s['finished'] or '—'}, verdict "
                                f"{s['verdict'] or '—'}; {counts}.")
            self.state_label.configure(bg="#eaf7f3", fg="#0b5f57")
        self.open_btn.configure(state="normal")
        self.sig_btn.configure(state="normal" if not self.app.busy else "disabled")
        # Rebuild is offered for an out-of-date result that recorded its request; 2. Convert all plates is always there
        self.rebuild_btn.configure(state="normal" if reasons and s["request"] and not self.app.busy else "disabled")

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
            self._refresh_state()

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
        req = self.request(src, out)             # the same rules (with saved decisions) and options as Convert
        prm = req.engine_params()
        self.last_out = str(out)
        self.open_btn.configure(state="normal")

        def op(token, log, progress):
            from ibm_engine import pipeline
            from ibm_engine.dwg_input import as_dxf
            lg = self._engine_log(token, log, progress)
            rules, mapping, params, _record = ibm_review.prepare_run(req)
            with as_dxf(src, req.dwg_converter, lg, token) as dxf:
                res = pipeline.preflight(dxf, out, mapping=mapping, rules=rules, params=params, log=lg,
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
                self._refresh_state()
        before = {d.name for d in (out / "preflight").iterdir()} if (out / "preflight").is_dir() else set()
        self._show(f"Pre-flight check of {Path(src).name} ({prm.batched_mode} mode)… Results go to {out / 'preflight'}. "
                   "(Cancel run stops it.)")
        self.app._run(op, done)
        self._busy_buttons()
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
        self._start(self.request(src, out))

    def rebuild(self):
        """Run the shown job again with the request it was started with: the same drawing, rule library, mapping and
        options, now with the saved decisions. The previous job stays as it is; CURRENT.json moves only if the new
        job succeeds."""
        if self.app.busy or self.job_dir is None:
            return
        try:
            req = ibm_review.request_of_job(self.job_dir)
        except ValueError:
            messagebox.showinfo("Rebuild export", "This result was made before jobs recorded their settings, so it cannot be "
                                "rebuilt exactly. Check the drawing, folders and options above and press 2. Convert all plates.",
                                parent=self)
            return
        if not Path(req.source).is_file():
            messagebox.showerror("Rebuild export", f"The drawing of this job is no longer at {req.source}.", parent=self)
            return
        self._start(req, before_job=self.job_dir)

    def _busy_buttons(self):
        self.cancel_btn.configure(state="normal")
        for b in (self.sig_btn, self.rebuild_btn):
            b.configure(state="disabled")

    def _start(self, req, before_job=None):
        src, out = req.source, Path(req.out_root)
        self.last_out = str(out)                 # so RUN_FAILED.md / GEOREFERENCE_HELP.md can be opened after a failure
        self.open_btn.configure(state="normal")
        before_summary = ibm_review.job_summary(before_job) if before_job else None

        def op(token, log, progress):
            from ibm_engine import pipeline
            from ibm_engine.dwg_input import as_dxf
            lg = self._engine_log(token, log, progress)
            rules, mapping, prm, record = ibm_review.prepare_run(req)
            try:
                with as_dxf(src, req.dwg_converter, lg, token) as dxf:
                    R = pipeline.run(dxf, out, mapping=mapping, rules=rules, log=lg, overlays=req.overlays,
                                     cancel=token.check if token is not None else None, params=prm, request=record)
            except Exception as exc:
                if type(exc).__name__ == "CancelledError":
                    raise
                job = Path(getattr(exc, "job_dir", "") or out)
                notes = [p for p in ("RUN_FAILED.md", "GEOREFERENCE_HELP.md", "mapping_to_fill.json") if (job / p).exists()]
                self.last_out = str(job)
                raise RuntimeError(f"{exc}\n\nNothing was published (the previous result in CURRENT.json is unchanged). "
                                   f"Job folder: {job}\nRead: " + ", ".join(notes)) from exc
            return {"verdict": R["verdict"], "out": R["out"], "plates": len(R["kmz"]), "combined": bool(R.get("combined")),
                    "issues": R["issues"], "seconds": R["seconds"], "zips": sorted(R["shp"]["zips"]),
                    "years": dict(R["shp"].get("year_status", {})), "job_dir": R.get("job_dir"), "job_id": R.get("job_id"),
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
            if res["published"] and res.get("job_dir"):
                self.job_dir = Path(res["job_dir"])
                if before_summary is not None:
                    L = self._comparison(before_summary, ibm_review.job_summary(self.job_dir)) + [""] + L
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
                self._show("\n".join(L))
                self._refresh_state()
            try:
                rep = (Path(res["out"]) / "QA_REPORT.md").read_text(encoding="utf-8")
                self.app._set_text(self.app.report_text, rep)
            except OSError:
                pass
            self.app.status.set((f'IBM export INCOMPLETE (not published): {res["out"]}' if not res["published"]
                                 else f'IBM export {res["verdict"]}: {res["out"]}'))
        prm = req.engine_params()
        what = "Rebuilding" if before_job else "Converting"
        self._show(f"{what} {Path(src).name}\n→ {out}\n\nMode: {dict((v, k) for k, v in MODES).get(prm.batched_mode, prm.batched_mode)}; "
                   f"tiled reading {'on' if prm.tile_extraction else 'off'}; strict batches {'on' if not prm.batched_combined else 'off'}; "
                   f"overlays {'on' if req.overlays else 'off'}.\nRule library: {req.rules_base}"
                   + (f"\nRebuilding job {Path(before_job).name} with the same drawing and settings and the saved decisions."
                      if before_job else "")
                   + "\nProgress is in the status bar and the Activity tab. Cancel run stops it; "
                   "nothing is published unless the run finishes.")
        self.app._run(op, done)
        self._busy_buttons()
        self.after(250, lambda: self._watch(state, lambda: self._show(self._stopped_message(out, before))))

    @staticmethod
    def _comparison(before, after):
        """Before → after for a rebuild, only when the jobs differ in their rules alone."""
        cmp = ibm_review.compare_jobs(before, after)
        head = f"Rebuilt job {before['job_id']} as job {after['job_id']}."
        if not cmp["comparable"]:
            return [head, "Unresolved items are not compared: " + ", ".join(cmp["why_not"]) + "."]
        return [head,
                f"Unresolved items (map items no index, rule or decision explains; counted per plate): "
                f"{cmp['unresolved_before']} → {cmp['unresolved_after']}.",
                f"Rule decisions the run received: {cmp['decisions_before']} → {cmp['decisions_after']}.",
                "Same drawing, engine, settings and mapping; only the decisions changed. A decided item has a category, "
                "which is not a check that the category is right."]

    def _open(self):
        if self.last_out:
            try:
                os.startfile(self.last_out)
            except (OSError, AttributeError):
                messagebox.showinfo("Output", self.last_out, parent=self)

    def _review(self):
        if self.app.busy:
            return
        job = self.job_dir
        if job is None:
            messagebox.showinfo("Unresolved signatures", "Convert the drawing first: the review lists what a conversion "
                                "could not classify.", parent=self)
            return
        try:
            review = ibm_review.load_review(job)
        except (OSError, ValueError) as exc:
            messagebox.showinfo("Unresolved signatures", str(exc), parent=self)
            return
        if not review.rows:
            messagebox.showinfo("Unresolved signatures", "Nothing unresolved — every map item matched the index, a rule or a "
                                "saved decision.", parent=self)
            return
        try:
            base = ibm_review.request_of_job(job).rules_base
        except ValueError:
            base = self.rules.get().strip()
        existing = getattr(self, "_review_window", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.destroy()
        except tk.TclError:
            pass
        self._review_window = SignatureReview(self, review, base, on_saved=self._after_save, on_recheck=self._recheck)
        return self._review_window

    def _recheck(self):
        """'Run check again' in a review whose evidence does not fit the job: close it and run the pre-flight with this
        window's drawing, folder and options."""
        w = getattr(self, "_review_window", None)
        try:
            if w is not None and w.winfo_exists():
                w.destroy()
        except tk.TclError:
            pass
        self._preflight()

    def _after_save(self, summary, rebuild):
        """A review save: say what was saved, mark the shown result out of date, and rebuild it if asked."""
        if not self._alive():
            return
        self._refresh_rules()
        self._refresh_state()
        self._show("\n".join(["Review decisions saved.", *summary.lines()]))
        self.app.status.set(f"{len(summary.saved)} review decision(s) saved; the IBM result needs rebuilding.")
        if rebuild and summary.saved:
            self.rebuild()


class SignatureReview(tk.Toplevel):
    """The signature review (review_panel.SignatureReviewPanel) in its own window, for the IBM window. Decide what each
    unresolved signature is, once; decisions are saved with date, name and scope (guide 8.2). Default scope is this
    drawing only; 'template' makes a decision apply to every drawing of this drafting style."""

    def __init__(self, parent, rows, rules_path, out_dir=None, on_saved=None, on_recheck=None):
        from review_panel import SignatureReviewPanel
        super().__init__(parent)
        self.on_saved = on_saved
        self.title("Review unresolved signatures — decide once, saved as a rule decision")
        self.default_size = fit_window(self, 1000, 600, 720, 460)
        self.panel = SignatureReviewPanel(self, rows, rules_path, out_dir, on_saved=self._saved, on_recheck=on_recheck)
        self.panel.pack(fill="both", expand=True, padx=10, pady=10)
        for name in ("rows", "tree", "feat", "scope", "by", "save_btn", "save_only_btn", "form_row", "save_row", "pending",
                     "assign_btn", "clear_btn"):
            setattr(self, name, getattr(self.panel, name))

    @property
    def last_summary(self):
        return self.panel.last_summary

    def _set(self):
        self.panel._set()

    def _clear(self):
        self.panel._clear()

    def _preview(self):
        self.panel._preview()

    def _save(self, rebuild=True):
        return self.panel._save(rebuild)

    def _saved(self, summary, rebuild):
        master = self.master
        self.destroy()
        if self.on_saved is not None:
            self.on_saved(summary, rebuild)
        else:
            messagebox.showinfo("Decisions saved", "\n".join(summary.lines()), parent=master)
