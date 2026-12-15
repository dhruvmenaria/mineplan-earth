# Review previews and evidence provenance Windows validation

Date: 4 December 2026. This report covers the code received at `d836924` and its local integration. It does not establish survey accuracy or government approval.

## Outcome

The updated preview branch passes the independently run Windows tests and preserves the checked real-drawing exports. Its configuration-aware evidence reuse is a substantial improvement over the earlier drawing-hash-only behavior. The candidate is available for local preview; main has not been changed.

## Imported code and working folders

The received bundle SHA-256 matches `0ee342110272ff1ebb3e0647cdc2f694dd8137abefa275c249683ec6c61a7233`. Git verified complete history and tip `d83692413dd185ed9e34bff7194161d3c7c46227` for `feat/review-previews-20261204`.

Its merge base with the existing integration is exactly `9803bb5`. A new worktree and local branch, `integration/review-previews-20261204`, were created directly from that descendant tip. No source files were copied over an existing checkout, no conflicts required resolution, and no application-code changes were needed for this validation.

Continue preview work in `work/mineplan-earth-review-previews`. The previous guided UI worktree remains at `9803bb5`, the original checkout remains on its feature branch at `93859cb` with its pre-existing status-document edit, and main remains `646b5e3`. Nothing was merged into main or pushed.

## What the update adds

- Preflight writes visual and textual evidence before the first export, while drawing context is available.
- Each review row can show plate overviews, representative object windows, handles, nearby text, matching index evidence and ambiguity warnings.
- Decisions can be limited by plate kind. Conflicting decisions with overlapping plate kinds are refused; disjoint scopes are supported.
- `ibm-export` and `ibm-preflight` accept explicit `--decisions user` or a store path. Without that option, historical CLI behavior remains unchanged.
- Guided steps identify the drawing, engine, rules, job and output folder. Results describe what their file actions open.

Selecting a review row still makes no classification decision. A category assignment requires review and an explicit save. Nothing was assigned to uncertain real-drawing objects during this validation.

## Evidence reuse correction

The imported follow-up fix compares the drawing SHA-256, engine version, evidence schema and engine configuration hash. The configuration hash incorporates rule content, saved decisions, mapping content and processing parameters. File-path equality is not used as proof of content equality.

A job selects the newest completed check with matching provenance. Missing or incompatible provenance causes check-derived pictures, explanation and plate-kind choices to be withheld, with a reason and a Run check again action. A job's own export preview may remain available; it belongs to that job rather than to a mismatched check.

A check viewing its own evidence remains supported. Saving decisions changes configuration, so the next job may need a new check before it can reuse evidence. This is an intentional conservative rule, not evidence that the save failed.

The provenance tests cover changed mapping content at the same path, identical content at another path, changed rules, saved decisions, settings, missing/old/incomplete provenance, another engine, newest compatible selection, a check's own evidence and the guided recheck journey. They passed on Windows.

## Independently executed tests

| Run | Result |
|---|---|
| Focused preview, provenance, CLI, plate-kind, guided UI, review-service and session tests | 75 passed, 1 warning in 158.93 seconds |
| Full Windows suite | 544 passed, 2 skipped, 1 warning in 1198.69 seconds |

The skips need the ML242 source drawing and an approved golden corpus. The Linux-only setup failure reported by Claude did not occur in the Windows run.

Both runs reported a Tk Variable destructor warning during `test_review_before_the_first_export_with_plate_kind_decisions`: `RuntimeError: main thread is not in main loop`. This is an ignored teardown exception, not a failed assertion. It should remain a cleanup follow-up rather than being suppressed. The inspected native-session stderr log was empty; that observation does not prove the lifecycle issue can never affect an application shutdown.

The slowest full-suite test deliberately uses extremely small tiles and took 266.52 seconds. Validation ran alongside other workloads, so these durations are not product performance benchmarks.

## Fresh real drawing exports

Fresh exports at the new tip were compared with the validated exports from the previous guided integration. Source hashes, engine mode and parameters were held equal; no user decisions were applied and overlays were disabled.

| Drawing | KMZ and shapefile ZIP files | Binary contents | Traceability CSV | Verdict |
|---|---:|---|---|---|
| Mitra | 24 | Identical | Identical | YELLOW, unchanged |
| SHIVSHANKAR | 16 | Identical | Identical | YELLOW, unchanged |
| 03-2020 | 24 | Identical | Identical | RED, unchanged |
| updated.dxf | 19 | Identical | Identical | RED, unchanged |

All **83 binary deliverables** and all four traceability files match. The comparison confirms preservation on these inputs; it does not turn the existing RED findings into acceptable survey data. This independent comparison did not repeat Claude's synthetic overlay-PNG comparison.

## Real Mitra evidence and native Windows inspection

The real Mitra preflight produced:

- 17 review signature rows, covering 287 unresolved objects.
- Evidence attached to all 17 rows.
- 59 PNG pictures, available before a first export.
- Compatible evidence when loaded for a same-configuration job.
- Preflight elapsed time of 13.47 seconds in the scripted run; the separate native journey reported 14.6 seconds.

The scripted process peaked at approximately 318 MiB working set across its Mitra export and preflight. This is a process high-water mark, not isolated preview overhead and not a large-drawing memory guarantee.

The largest row covers 100 white layer-0 polylines. Its evidence correctly reports both open and closed shapes and differing possible index meanings. Its overview and example images were inspected. A same-style row must not be treated as a single known category just because pictures now exist.

The native Windows test used a separate application window, isolated decision store and owned output folder. It covered the automatic real preflight, opening Review before export, selecting a row, displaying an overview, moving to another picture, opening and closing Enlarge, and inspecting the Applies on list. That list showed the plate kinds present in the evidence. No live AI request, network upload or real-object approval was performed.

At 1366 by 768, the controls are reachable, but the inline image is small and the evidence column is narrow. Enlarge opens the source-resolution image successfully. Better zoom and adjustable/default pane allocation remain useful usability work; this is not a claim that the interface is fully polished.

## Remaining limits and next checks

1. A shared style can still represent different things within one plate kind. Plate-kind scope cannot split those objects. Leave such rows unresolved until there is a supported narrower decision mechanism or corrected source evidence.
2. Actual Windows 125% and 150% display scaling remains unverified. Window-size tests are not actual DPI testing.
3. The new evidence renderer caps objects per picture, examples and rows with pictures. Those are not limits on the number of vertices in an individual object. Large-entity and complete 1.75 GB preflight/evidence memory and cancellation behavior still require a dedicated release check.
4. Neither a full 1.75 GB export nor a full evidence-enabled preflight on it was rerun here. The earlier integration's large planning/cancellation results do not validate the new rendering stage. The 8 GB PC had less than roughly 1.2 GiB free physical memory during these concurrent checks; no additional large rendering stress job was launched.
5. Real DWG conversion with an installed backend and clean-machine setup remain unverified.
6. AI assistance remains attached to the legacy converter under Advanced; this update does not make it classify IBM signatures.
7. Independent classification accuracy and geographic accuracy remain unmeasured. Passing comparisons, fewer unresolved items and successful preview rendering do not establish correctness.

## How to use this candidate

The existing parent-workspace launcher, `Open Guided MinePlan Earth.cmd`, now points to `work/mineplan-earth-review-previews`, using the original checkout's existing Python environment. Its previous contents were preserved in the inspection folder. The regular source checkout and main were not replaced.

For Claude Code, use the new worktree and `integration/review-previews-20261204`. Start with this report and `docs/REVIEW_BEFORE_EXPORT_20261204.md`. The next development priorities are Tk cleanup, clearer preview zoom/pane sizing and measured large-entity preview limits, followed by real DPI and DWG release validation. Do not merge or push main without the owner's instruction.

Evidence is in the sibling workspace `inspection/review_previews_validation_20261204`: `focused_windows.log`, `full_windows.log`, `real_comparisons.json`, `real_checks.py`, `mitra_previews.json`, `native_ui_stderr.log` and the fresh outputs. Original survey drawings and earlier output folders were preserved.
