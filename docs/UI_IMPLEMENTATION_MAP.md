# UI refactor: implementation map

Written 4 December 2026 from the code on `main` (`646b5e3`), the handoff of the same date and `docs/INTEGRATION_STATUS.md`. The feature branch `feat/cancellable-reads-reference-accuracy` (`93859cb`) was not on GitHub when this map was written. Recheck each row once that branch is the base, because it may change `app.py`, `cli.py` and the verification code.

## 1. Every visible action today

### Main window (`app.py`, class `App`)

| Action (label) | Handler | Backend | Rules read | Output / report |
|---|---|---|---|---|
| Browse, file entry | `_browse` → `_load_path` → `_scan` | as for Analyse | — | resets layers, plans, location, coordinate report and verify candidate |
| Analyse drawing / reload layers | `_scan` | `converter.scan`, `converter.analyze_plan_sheets` (`plan_sheets`); above the large-file limit `large_dxf.index_layers` | — | Activity log (JSON); fills the CRS box with `suggested_crs` when it is empty (the "verified" box stays unticked) |
| Large DXF: Create working DXF | `_configure_large_dxf` → `_create_large_subset` | `large_dxf.write_subset` | — | a new, smaller DXF that the user picks layers for; the handoff wants this forced manual split gone from the everyday path |
| Layer table, All / None | `_toggle_layer`, `_select_layers` | — | — | `Options.layers` |
| Clip and align detected plan maps; Choose detected plans / map margin | `plan_mode`, `_configure_plans` | `plan_sheets.alignment_fit_diagnostics` | — | `Options.plan_ids`, `plan_margin` |
| CRS preset, Check CRS, "I verified the source CRS…" | `_preset`, `_check_crs`, `location_ok` | `pyproj` | — | `Options.source_crs`, `location_confirmed` |
| Coordinate Control Wizard | `_coordinate_control_wizard` | `coordinate_controls` | — | `coordinate_control_report` → `Options.coordinate_control_json` |
| Google Maps / Earth Web / Copy coordinates | `_open_google_*`, `_copy_coordinates` | browser | — | none (inspection only) |
| Altitude, heights verified, labels, fill | Tk variables | — | — | `Options` |
| Advanced / DWG converter settings | `_advanced` | — | — | curve tolerance, scale, rotation, offsets, DWG converter path (not saved between sessions) |
| Try demo drawing | `_demo` | `converter.create_demo` | — | synthetic DXF in `demo/` |
| Preview selected layers | `_preview` | `converter.preview` | — | canvas |
| AI review & export | `_review_with_ai` → `ai_dialog.show` | `converter.prepare_semantic_review`, `ai_classification` (Claude / Gemini, consent, redaction, validation) | main review document (`review_rules/<stem>-<hash>.json`) | saves AI-reviewed mappings into the main review document; "Save reviewed & export" calls `App._export` |
| (AI window) Manual categories | `ai_dialog.manual` → `App._open_review_dialog` | `review_rules.add_rule` | main review document | the same document; this manual review has no button in the main window |
| Export KML / KMZ | `_export` | `converter.convert` (`semantic_layers`, `review_rules`) | main review document only | chosen `.kmz` and its JSON report; summary shows **Classification coverage** (`quality_metrics.classification_coverage_out_of_100`) |
| Government submission folder | `_export_submission` | `converter.convert_submission` | main review document | official-name KMZ folder, QA folder, manifest |
| Grouped large export | `_export_grouped` | `grouped_export.export` (`grouped_context`) | main review document | folder with parts and manifest; asks Yes/No/Cancel for "government plate package" |
| IBM mining plan (all plates) | `_ibm_plan` | opens `IBMDialog` (one instance) | — | — |
| Open last export | `_open_export` | `os.startfile(self.last_output)` | — | whichever export last set `last_output`: main, submission, grouped **or** an IBM job; not tied to a displayed job |
| Verify export tab | `VerifyPanel` | `verifier`, `verify_geometry`, `verify_source` | — | comparison report |
| Cancel | `_cancel` | `CancellationToken.cancel` | — | — |

### IBM window (`ibm_dialog.py`, class `IBMDialog`)

| Action | Handler | Backend | Rules read | Output / report |
|---|---|---|---|---|
| DXF / DWG, Output folder, Mapping, Rule library | Tk variables | — | the rule library defaults to the **shipped** `ibm_engine/rules/default_template.json` | output defaults to `<drawing>_IBM_KMZ` beside the drawing |
| Overlay pictures, Mode, Low-memory tiled reading, Strict batches | `params()` | `ibm_engine.params` | — | — |
| 1. Pre-flight check | `_preflight` | `pipeline.preflight` (via `dwg_input.as_dxf`) | chosen rule library | `<out>/preflight/<id>/PREFLIGHT.json`, corrections list |
| 2. Convert all plates | `_convert` | `pipeline.run` | chosen rule library | `<out>/jobs/<id>/output` (or `partial_output_DO_NOT_USE` / `output_INCOMPLETE`), `CURRENT.json`, `LATEST_ATTEMPT.json`; `QA_REPORT.md` is copied into the main window's report tab |
| Cancel run | `_cancel` | main window token | — | — |
| Open output folder | `_open` | `os.startfile(self.last_out)` | — | — |
| Review new signatures | `_review` → `SignatureReview` | reads `<last_out>/new_signatures.json` | — | — |
| (signatures) Preview, Feature, Scope, Set for selected, Decided by, Save to rule library | `SignatureReview._*` | `rulebook.add_decision`, `rulebook.save` | — | writes the chosen rule library file in place |

## 2. Why the owner still saw 87.49 %

The owner's journey went: add drawing → IBM → pre-flight → convert plates → review signatures → select all → save → main window → Export KML/KMZ.

1. **Two engines, two rule stores.** The IBM review saves into the IBM rule library (`ibm_engine/rulebook.py`, the file in the window's "Rule library" box). The main **Export KML/KMZ** runs `converter.convert`, which reads only the main review document (`review_rules.py`). Its 87.49 % is the main converter's assignment coverage, so no IBM decision can change it.
2. **Selecting rows does not decide anything.** `SignatureReview._save` saves only rows whose *feature* was set with *Set for selected*. With rows selected and no feature set, it saves 0 rules and still shows a "Saved" box: "0 rule(s) saved to … Convert again to apply them."
3. **Nothing is rebuilt.** Even when rules are saved, the IBM output only changes after the user presses *2. Convert all plates* again in the IBM window. The review window closes after saving, the IBM window keeps showing the old result, and "Open last export" in the main window still points at it.

What the owner's rule library actually contains can only be checked on their PC (`ibm_engine/rules/default_template.json`, list `decisions`). The shipped file on `main` has `version 1` and 0 decisions.

## 3. Defects found while mapping (beyond the journey)

| # | Defect | Where | Effect |
|---|---|---|---|
| D1 | Batched jobs write `new_signatures_summary.json` at the top and per-batch `batches/batchN/new_signatures.json`, but the window only looks for `<out>/new_signatures.json` | `ibm_dialog._review`, `large.merge` | signature review is unavailable for every drawing over 150 MB in Auto mode ("No new_signatures.json in the output folder") |
| D2 | Saving with no feature chosen saves 0 rules and shows a success box | `SignatureReview._save` | silent no-op (the reported journey) |
| D3 | Decisions are written into the shipped, Git-tracked `ibm_engine/rules/default_template.json` | `IBMDialog.__init__`, `SignatureReview._save` | a ZIP or Git update of the app can lose or conflict with the owner's decisions; template-scope decisions silently apply to every drawing |
| D4 | One conflicting row raises `ValueError` mid-loop; earlier rows are already added in memory; nothing is saved but the count shown on retry is wrong | `SignatureReview._save` | confusing partial state |
| D5 | *Set for selected* gives one feature to every selected row without showing how many objects, types or plates that covers | `SignatureReview._set` | accidental one-category approval |
| D6 | After a save the old result is still presented as current | `IBMDialog` | stale result shown as current |
| D7 | `job.json` records the DXF the engine read (for a DWG, the temporary converted DXF), not the original drawing; rule-library path, mapping path and overlay choice are not recorded | `pipeline.run` | a job cannot be rebuilt from its own record |
| D8 | `last_output` (main window) and `last_out` (IBM window) are separate "last" pointers; neither names a job | `app.py`, `ibm_dialog.py` | file actions can open a different job from the one displayed |

## 4. Design

### Job and review services (no Tk)

* `ibm_review.py` — **prepare review** (`load_review`) for single and batched jobs (reads per-batch files, merges rows by signature with counts, plates and handles; preview paths relative to the job output); **save decisions** (`save_decisions`) validates every row first, then writes once, and returns a `SaveSummary` (saved, unchanged, skipped with reason, rejected with reason, objects covered, rule file, version before/after); **staleness** (`job_staleness`) compares the job's `source_sha256` and `config_sha256` with the current drawing, rules, mapping and parameters through the engine's own `config_hash`; **counts** (`unresolved_count`) from the structured signature files, not the log.
* **Rule store.** Decisions go to a writable user rule library (`%APPDATA%\MinePlan Earth\ibm_rules\<template>.json`; `MINEPLAN_USER_DATA` overrides the folder for tests and portable use). It is created from the rule library the job used, so that library's existing decisions carry over. The new library's `migrated_from` records the source file and its SHA-256. Shipped libraries are never written by the app. The IBM window uses the user library when it exists and shows which file is in use.
* **Run request.** `pipeline.run(..., request=…)` stores the original source path, rule-library path, mapping path, parameters and overlay choice in `job.json` (outside the deliverables, so outputs are unchanged). **Rebuild** reruns exactly that request with the rule library that received the decisions, into the same output root. The previous job stays intact, and `CURRENT.json` moves only when the new job succeeds.

### IBM window (Phase 2)

* Signature review: a category choice per row; a multi-row assignment asks for confirmation that names the rows, objects and plates. Primary action **Save decisions and rebuild export**, secondary **Save decisions only**. A summary lists saved, unchanged, skipped (with why) and rejected (with why). Zero saved rules never shows "Saved"; it explains why.
* After a save the IBM window shows **Results need rebuilding**, with the reason (rule library changed since job …), until a rebuild succeeds.
* After a rebuild: before → after unresolved objects and rule decisions applied, shown only when source, parameters, mapping and engine match. Otherwise it says why the counts are not comparable.

### Shared shell (Phase 3–4, after Phase 2)

* One window: left navigation (Drawing, Checks, Review, Export, Results); header with active drawing and job state; persistent bottom area with the step's primary action, stage, elapsed time, heartbeat and Cancel.
* `mineplan_job.py`: a widget-free session (`source`, SHA-256, engine and version, configuration snapshot, rule stores and revisions, pending decisions, analysis validity, current job, last successful job, outputs, metrics). States are empty → analysing → checks ready → review pending → ready to export → exporting → completed, plus failed, cancelled and results-out-of-date. Changing the source, a geometry option, the plates or the rules invalidates the dependent results. Workers post events; only the Tk thread touches widgets.
* Output presets: **Mining plan package** (IBM engine: per-plate KMZ, combined years, shapefiles, QA, traceability) and **Google Earth package** (named engine). The **legacy converter**, government folder and grouped export go under Advanced until parity is shown. Strict mode lists the omitted files before starting.
* Results page: source, engine, rule revision, job id, finish time, output folder and exact counts. Actions: Open output folder, Open Google Earth file, Review remaining items, View full report, all bound to the displayed job.

## 5. Order of work

1. Baseline on the feature branch: focused tests, full suite, pillar fixes `549baa8` / `352388d`.
2. Phase 2 (this branch first): `ibm_review.py`, run request in `job.json`, user rule store, signature-review rework, stale marking, rebuild, regression for the owner's journey and for batched review.
3. Phase 3: job model, services, shell; legacy actions under Advanced.
4. Phase 4: shared review workspace (manual first, AI optional inside it) and results page.
5. Phase 5: full suite, UI checks at 1366×768 and the minimum size, representative conversions compared with the pre-refactor outputs, README and user guide.

Windows-only checks (125 % and 150 % scaling, `os.startfile`, the launchers, the 1.75 GB drawing) need the owner's PC; this cloud session runs Linux under a virtual display.

## 6. Status on branch `ui/guided-workflow` (4 December 2026)

Built on `main` (`646b5e3`) because the feature branch was not on GitHub; it needs a rebase onto `feat/cancellable-reads-reference-accuracy` before any merge. Every change was made in this cloud session (Linux, Python 3.12, Tk 8.6 under a virtual display). Nothing here was run on Windows.

| Item | Done | Where |
|---|---|---|
| D1 batched jobs reviewable | yes | `ibm_review.load_review` merges `batches/batchN/new_signatures.json` |
| D2 zero-rule save | yes: warning with reasons, review stays open | `ibm_review.SaveSummary`, `review_panel` |
| D3 shipped library written | no longer: decisions go to the user store; libraries are only read; earlier decisions inside a library are copied on the first save | `ibm_review.save_decisions` / `effective_rules` |
| D4 partial save on conflict | rows are checked one by one; conflicts are reported as rejected, the rest saved once | `save_decisions` |
| D5 one category for many rows | confirmation names rows, items, plates and kinds | `review_panel._set`, `describe_assignment` |
| D6 stale result shown as current | "Results need rebuilding" with reasons (decisions, rule file, mapping, options, overlay choice, drawing size/time) until a rebuild succeeds | `ibm_review.job_staleness`, `mineplan_job.Session` |
| D7 job cannot be rebuilt | `job.json` keeps the run request (original drawing, rule library and decision-store revision, mapping and its SHA-256, options, overlays, drawing size/time); `PREFLIGHT.json` too | `pipeline.run/preflight(request=)` |
| D8 file actions not tied to a job | guided Results and the IBM window act on the shown job; "Open last export" follows guided exports | `guided_ui.ResultsPage`, `ibm_dialog` |
| Review before the first export | the pre-flight writes the same signature list as an export | `pipeline.signature_rows`, `merge_signature_rows` |
| Shell, session, persistent bar | yes | `guided_ui.py`, `mineplan_job.py`, `app.py` |
| Legacy converter, IBM window, AI review, verification | unchanged, under Advanced | `app.py` (layout moved into the Advanced page) |

What this evidence does and does not show:

* The tests and screenshots use synthetic drawings in a Linux virtual display. They show that the workflow behaves as
  designed: saves, out-of-date marking, rebuilds, cancellation, request records and layout. They are **not** evidence
  of classification accuracy, geographic accuracy or Windows behaviour.
* Fewer unresolved items after a rebuild (9 → 3 on the synthetic drawing) shows that saved decisions were applied.
  It does not show that the decisions are correct. Coverage is not accuracy.
* The IBM engine is **experimental**. Its place as the guided steps' default package is **provisional** until its
  outputs have been validated on representative drawings. The Export step, the Results step, the README and the user
  guide say so.

Next steps, in this order:

1. Integrate onto `feat/cancellable-reads-reference-accuracy` (`93859cb`) once it is on GitHub: rebase this branch
   through Git (no file copying), resolve conflicts (likely in `app.py`, `ibm_engine/pipeline.py`, `cli.py`), rerun
   the focused tests (reference accuracy, cancellable reads, pillar letters, UI layout) and the full suite, and
   check the pillar fixes `549baa8` / `352388d`.
2. Windows UI tests on the owner's PC: file picking, check, review, save, rebuild, export, opening results, resizing
   to 1366×768 and the minimum size at 100 %, 125 % and 150 % scaling, cancellation, the launchers, and a DWG with an
   installed converter.
3. Real-drawing output comparisons: run the representative drawings (Mitra, SHIVSHANKAR, 03-2020, updated, and the
   1.75 GB drawing as the release check) through the guided steps with the same engine and settings as before the
   UI work. Compare deliverables (geometry, categories, styles, dispositions, file inventory) and report any
   difference with its cause.
4. Decision-store migration checks: the owner's existing `ibm_engine/rules/default_template.json` (with any decisions
   saved by the old window) must keep working; the first save copies those decisions into the store without
   duplicates and leaves the library file byte-identical; template-scope decisions are re-checked.
5. CLI compatibility: `ibm-export` / `ibm-preflight` reproduce the app's output only when given the same effective
   rules (an option to read the user decision store, or an exported effective library); `ibm-rule-add` behaviour is
   documented or aligned. Existing scripts keep their current behaviour.

Not done yet, beyond those steps: AI suggestions for mining-plan signatures (the existing AI flow serves the main
converter only), and a Google Earth package from the main converter inside the guided steps (it stays in Advanced).

Tests added: `test_ibm_review.py`, `test_review_journey.py` (the owner's journey through the real App and IBM window, single-pass and batched), `test_session_model.py` and `test_guided_ui.py`. One existing test now opens the Advanced page first, because the legacy action row is there.
