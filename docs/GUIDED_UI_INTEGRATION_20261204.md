# Guided UI integration and Windows validation

Date: 4 December 2026. This is a local integration preview, not a merge into main or a release certification.

## Code and repository state

The verified complete bundle was imported as `import/ui-guided-20261204`. Its SHA-256 is `843498449d04941436545c5dc45b08b225d3f58f1e07efe12c428accc7ca2f19`; its source branch tip is `7831206`.

All eleven UI commits were cherry-picked, in order, onto the latest local engine branch tip `93859cb`. This preserves the cancellable reads, reference accuracy corrections and pillar attribution fixes missing from the cloud UI branch. Git applied the changes without conflicts.

The combined branch is `integration/guided-ui-20261204`, in the sibling worktree `work/mineplan-earth-guided-ui`. The original `work/mineplan-earth` folder remains on `feat/cancellable-reads-reference-accuracy` at `93859cb`, including its pre-existing uncommitted status-document edit. Main and the locally observed origin/main ref remain `646b5e3`. Nothing was pushed or merged into main.

The imported UI commits run from `bb4bcaa` through `a6d9129`. Commit `adac144` adds the independently reproduced integration fixes described below. No co-author trailer was added to this integration fix.

## What the user can do now

The main window presents Drawing, Checks, Review, Export and Results. The former converter and its tools remain under Advanced.

1. Choose a DXF. Small drawings are checked automatically; large drawings have a visible Check drawing action and use the bounded backend.
2. Read the check summary. Drafting checks are distinguished from checks that only an export performs.
3. Review unresolved signatures. Selecting rows alone does not classify them. Choose a category, assign it to the appropriate rows, and provide the reviewer name.
4. Save decisions and export, or save decisions only. After an existing job's decisions change, the result is marked as needing a rebuild.
5. Rebuild from the displayed job. The previous job stays intact. Open-folder and file actions refer to the displayed result.

The mining-plan package uses the experimental IBM engine. Main-converter review rules and AI assistance are still separate and remain under Advanced. The guided interface makes that distinction explicit; it does not translate rules between incompatible classification systems.

The IBM results summary currently reports unresolved-object counts rather than the main converter's classification coverage percentage. Do not interpret the old 87.49% as a score for a newly generated IBM job. The main converter's coverage remains an assignment measure, not independently measured correctness.

## Additional faults found and fixed locally

### Damaged saved decisions treated as absent

Before the integration fix, a malformed JSON decision file or a JSON null value was silently treated as if no store existed. This could disable existing decisions and allow a later save to replace the damaged file.

Existing stores now fail explicitly when unreadable, invalid JSON or the wrong schema. The file stays unchanged. Missing files alone mean no store exists. The review page handles the error instead of claiming that everything is classified.

Three parameterized cases exercise malformed JSON, null and an array, verify refusal through both loading and saving, and verify unchanged file bytes. Two of those cases failed on the imported implementation; the array case was already rejected.

### Current result cache ignored external source changes

A session could cache “completed” and continue presenting a result as current after its source file was modified outside the app, even though a fresh staleness check detected the change.

Cached reasons are now tied to the current request identity and relevant settings. The idle interface refreshes the metadata-based state. The drawing itself is not hashed on the Tk thread. A regression changes a private source copy after a successful export and verifies out-of-date state. Native Windows observation also confirmed the warning, changed header and Rebuild action without reselecting the source.

The four regression cases produced three failures and one existing pass before the fixes, and all four pass afterwards. Evidence: `integrity_before.log`, `integrity_after.log` and `integrity_probe.json` in the integration inspection folder. The independent probe JSON records the pre-fix behavior.

## Automated validation

The full Windows suite was started on the combined imported code before the additional hardening regressions were added: **497 passed, 2 skipped in 1274.90 seconds**. The skips require the ML242 source drawing and an approved golden corpus. The post-hardening focused suite passed **88 tests in 140.42 seconds**, including all four new regression cases. The full suite was not repeated after the hardening changes; those changes were verified by the focused run and native UI checks.

That focused run includes reference accuracy, cancellable reads, pillar attribution, IBM review services, the real Tk review journey, session state, guided UI and layout sizing. It exercises saving, conflicts, migration from an edited base library without changing that file, single-pass and batched reviews, rebuilding, invalid values, cancellation, missing DWG setup and primary-action reachability at default and minimum window sizes.

The CLI help smoke checks for `accuracy` and `ibm-export` also passed. No live AI request, paid API call or credential setup was performed.

## Fresh comparisons on real drawings

Each drawing was exported afresh from both `93859cb` and the integrated UI code, using the same source bytes and engine parameters, single-pass processing and no overlay previews. These comparisons use an empty isolated review store. They test preservation of backend output; they do not measure accuracy against survey truth.

| Drawing | KMZ and shapefile ZIP deliverables | Binary hashes | Traceability CSV | Verdict before and after |
|---|---:|---|---|---|
| Mitra | 24 | Identical | Identical | YELLOW |
| SHIVSHANKAR | 16 | Identical | Identical | YELLOW |
| 03-2020 | 24 | Identical | Identical | RED |
| updated.dxf | 19 | Identical | Identical | RED |

All **83** binary deliverables and all four traceability CSVs match. This includes styles and geometry contained in those binaries. Existing RED drawing findings remain RED; the UI has not hidden them to improve a score.

The comparison script, manifests, source hashes and output paths are in `inspection/guided_ui_integration_20261204/compare_real_exports.py`, `real_export_comparisons.json`, `real_comparisons.log` and the per-repository case JSON files. Timings were collected while other tests were running and should not be used as performance benchmarks.

## Native Windows UI observations

The integration app was opened at 1366 by 768 client geometry using the existing Python environment and an isolated decision store.

- A real Mitra source copy was chosen through the Windows file picker. The check started automatically and found 11 plates.
- Review was available before export and listed 17 unresolved signature kinds covering 287 objects.
- Saving without assigned categories produced “Nothing saved,” explained the 17 skipped rows and left review available.
- Export completed through the real worker and Results page: all 11 plates were exported; 287 unresolved objects remained preserved.
- Results separated completeness, drawing issues, internal checks, coordinate evidence, independent accuracy, professional review and submission suitability.
- Open output folder launched Explorer at the exact displayed job output directory.
- After restarting on the hardened code, an external edit to the private source copy automatically produced “Results need rebuilding.” The original survey file was not changed.
- Rebuild completed as a new job, preserving the original job. Because the source bytes changed, the UI correctly declined the before/after classification comparison rather than suggesting a rules-only improvement.

The application's stderr logs for these sessions are empty. Native GUI testing did not approve guessed classifications on real source objects. The successful save-and-rebuild classification journey is covered separately with synthetic known-answer fixtures in the Windows tests.

## Large drawing checks

The real `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf` contains 1,750,784,624 bytes, approximately 1.75 GB or 1.63 GiB.

The integrated CLI probe completed through batch planning with strict batches:

- 53,319 model-space entities indexed; two paper-space entities counted separately.
- Global skeleton analysis and batch planning completed.
- Elapsed time: 198.9 seconds under concurrent validation load.
- Process peak working set: about 252 MB; the report separately records private memory.

This is a planning probe, not a full export or a full-export memory claim. See `big_plan_probe/PROBE_REPORT.md` and `big_plan_probe.log`.

In the real Windows interface, the large source was selected without a forced reduced-DXF dialog. Check drawing entered batched indexing. Clicking Cancel returned the app to a usable cancelled state. The written PREFLIGHT.json records `status: cancelled`; no batch-work directory remained. No new successful result was published.

## Remaining limits and next work

1. Actual Windows display scaling at 125% and 150% still needs visual testing. Sizing arithmetic is covered by tests; that is not a substitute for real DPI testing.
2. This integration did not repeat the approximately 35-minute full export of the 1.75 GB drawing. The fresh planning and native cancellation checks passed; a full export remains a release check.
3. No installed DWG backend was available in the focused missing-backend test. Real DWG conversion and a clean-machine launcher/setup run remain unverified.
4. Preflight lists signatures before export, but preview images are generally available only after conversion with overlays enabled. A source-aware preview before the first export would improve manual review. Do not guess from a style signature when visual/context evidence is missing.
5. The IBM signature workspace has manual decisions; AI suggestions still serve the main converter under Advanced. A future integration requires a separate validated category/evidence adapter.
6. CLI exports do not automatically consume the new per-user decision store. To match GUI results, the same effective rule library must be supplied explicitly; an accessible effective-library export or explicit CLI store option is still needed.
7. The IBM guided default remains provisional and explicitly experimental. Passing these comparisons confirms preservation on the selected cases, not universal drafting-template support or IBM approval.
8. Classification accuracy and geographic accuracy remain unmeasured until independent signed reference labels and survey checkpoints are provided.

## How to open and continue

Use `Open Guided MinePlan Earth.cmd` in the parent workspace. It starts this integration worktree using the existing environment from the original checkout, without copying the environment or installing dependencies. This launcher was executed during validation. It uses the normal user decision store; the automated and native test journeys above used isolated stores.

For further Claude Code UI work, connect it to `work/mineplan-earth-guided-ui` and branch `integration/guided-ui-20261204`. Read this report and `docs/USER_GUIDE.md`. Do not overwrite the original checkout or its status-document edit, and do not merge/push main as part of opening this preview.

All integration evidence is under the sibling workspace folder `inspection/guided_ui_integration_20261204`; the full-suite log is `inspection/guided_ui_full_suite_20261204.log`. These evidence folders are outside the Git repository. Original source drawings and historical reports were preserved.
