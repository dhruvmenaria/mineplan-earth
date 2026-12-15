# Large drawing release checks — 6 December 2026

Tested application code: `fd26cbd` on `integration/preview-usability-20261204`, in the separate `work/mineplan-earth-preview-usability` worktree. Main was not merged or pushed. This is a functional/resource test, not an independent survey-accuracy measurement or IBM approval.

## Drawing and test conditions

- Input: `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf`, **1,750,784,624 bytes** (1.75 GB decimal / 1,669.68 MiB).
- Source SHA-256: `57424f4151388211b68b01103d5d824cf5f8fc247c6f12e212c3b257041ba538`.
- Windows machine: approximately 8 GB physical RAM, with roughly 0.6 GB initially free and other desktop applications open. No other user apps were closed. Timings are observations of this run, not a controlled performance comparison.
- Default engine settings: auto/batched mode, 60 MiB source target per batch, 16 MiB extraction tiles, a shared 64 MiB geometry cache, combined/year processing enabled. No strict-batch omissions were requested.
- Actual plan: **11 plates in six batches**. The first batch groups six related year/reference plates and covers 910.65 MiB of source. The batch-size setting is a target, not a hard RAM or source-size limit.
- Input was opened read-only. Outputs and isolated user data are under `inspection/large_preview_validation_20261204/run_20261206`.
- The harness wraps preview functions to log start/return and samples process memory. It does not change geometry, rules, calibration or vertex limits. A resource guard requests cooperative cancellation above 3.5 GiB resident or 6 GiB private process memory; a guard stop must not be reported as a completed test.

## Complete preflight and preview generation

**Completed in 1,025.444 seconds (17 minutes 5 seconds).** Process peak working set: **1,533.52 MiB**; peak private commit: **1,946.88 MiB**. The resource guard was not triggered.

The check covered all 11 plates and six batches. Its review metadata contains **37 signature rows covering 717 unresolved objects**, and the evidence contains the same 37 rows and 717 objects. Every row has pictures.

The final merged review references **96 examples and 58 overviews**, or 154 thumbnail/detailed pairs. The renderer made 293 pairs in total (586 PNGs); 139 pairs are not referenced after cross-batch selection. This is a disk/CPU efficiency opportunity, not evidence of lost source geometry.

Independent output checks found:

- no missing referenced picture files;
- no invalid PNGs across all 586 stored files;
- every referenced detailed copy has larger dimensions than its thumbnail;
- no recorded picture-generation exceptions;
- no example above the 200,000-vertex picture limit; the largest reaches exactly that limit;
- no temporary DXF/database files or `batch_work` folder left by this completed run;
- the copied earlier completed export and its `CURRENT.json` remained byte-identical.

The preflight itself does **not** write KMZs or execute the checks explicitly deferred to export. These include written-KMZ/read-back, source conservation, round-trip, projection/area and shapefile checks. Its success is not clearance for submission.

## Review label defect found — P2

`review_evidence.merge()` changes example letters after the PNGs have already been rendered. As a result, the review's example letter can disagree with the picture title and overview annotations.

Real reproduction: signature `d592cff6f901`, plate `4A`, CAD handle `24FDA8F`. The final metadata calls it **B**; visually inspecting its detailed PNG shows **Example A**. The plate and handle match, so this case does not show misplaced geometry. It does present contradictory labels to a reviewer.

A separate two-batch reproduction records A in each rendered image, but A/B in the merged metadata. It also confirms that `merge()` mutates input example dictionaries while renumbering them.

Required follow-up before merging: make metadata, picture titles and overview annotations use consistent identifiers after merging. Preserve the original plate/handle identity. Either preserve qualified local labels, use stable object identifiers throughout, or regenerate all affected pictures and overviews after final selection. Do not merely renumber JSON. Add a failing regression that covers several actual batches and confirms agreement between rendering labels and final metadata. Account for older saved evidence when changing this contract.

The application code has not been changed to hide or repair this finding during the release test.

## Round-trip hole verification gap — P1

A targeted synthetic test of the actual KMZ reader and `checks.roundtrip()` found false passes for three
source/output differences: a missing 1 m² hole, a hole moved 10 units along each axis, and an added 1 m² hole.
The intact control also passes, as expected. All three corrupted cases report `ok: true` and `worst_m: 0`.
The test isolates geometry using identity projection and the same stored-fine-geometry branch used by tiled
records; it does not mock the distance or area checks.

The source polygon is 70 by 70 units with a 1 by 1 hole. The missing/added area difference is only about
0.0204%, below the overall area tolerance; moving the hole changes no area. The distance helper's polygon
coordinate extraction reads only the exterior ring. As a result, these hole differences escape that check.

This establishes a **validator weakness**, not an observed hole-loss defect in the real writer. Comparing the
new export to the old export also cannot independently establish whether both are faithful to every source hole.

Required follow-up: check interior-ring topology and geometry explicitly, with one-to-one matching of source/output
components and holes where applicable. Preserve legitimate curve-flattening/rounding tolerances. Add real-reader
regressions for missing, moved and added holes, plus intact curved/rounded controls. Do not fix this by merely
tightening the whole-polygon area percentage, skipping the check or declaring all source geometries verified.

The probe and its small synthetic KMZs are under the inspection folder; no real survey data was edited.

## Cancellation during real preview rendering

**Passed on the real drawing.** The request occurred while a picture was active, at 531.275 seconds into the run.
The engine observed it 0.364 seconds later, and the entire call returned with cleanup after **1.844 seconds**.
The recorded status is `cancelled`, stopped during `batch 1 checks: review evidence`. One picture finished before
the next cooperative cancellation checkpoint; the test does not claim interruption inside every drawing operation.

Peak working set was 1,470.65 MiB, peak private commit 1,894.06 MiB. The job's `batch_work` folder was gone and no
temporary DXF/database files remained. Hash checks confirm that the earlier completed export, `CURRENT.json`,
and every file of the preceding complete preflight remained unchanged. The source hash, size and modification
time also matched before/after. The resource guard was not triggered.

The test requests cancellation 0.25 seconds after the first actual preview-render call begins, through the same cooperative callback contract used by the application. It records whether rendering was active, request-to-return latency, recorded status, temporary work remaining, and preservation of the completed export and preceding complete preflight.

## Fresh export with the default PNG option

**Completion not established.** On resuming on 7 December, no export test process was running and no
`export_result.json` had been written. The last log reached batch 6/6, tile 5/9, at 1,852.85 seconds (about
31 minutes). The last recorded process peak was 2,106.46 MiB resident / 2,700.94 MiB private commit.
`CURRENT.json` still points to the earlier completed export, so the incomplete attempt was not published.

Seven completed KMZs with PNGs (the six related plates and combined plan) were compared during the run and were
byte-identical to the earlier baseline. That partial comparison does not establish that the entire new export,
its traceability files or its final checks completed. No exception establishing the cause of termination was
recorded. Fix the two findings below/above and perform a fresh uninterrupted export before release; the current
pipeline does not provide a validated resume from this partial batch.

This is separate from the completed preflight. The default PNG option also drives export overlays and whole-plate signature previews, whose rendering is not covered by the bounded preflight renderer alone. A completed export must be checked for file completeness, internal geometry/source checks, traceability and preservation of the previous good job on failure/cancellation. The existing large export from 2 December is a regression baseline, not an approved accuracy reference.

## DWG backend check

The application's `detect_dwg_converter(None)` returned `None`. Sample DWGs are available locally, but no supported installed backend was detected. Real DWG conversion was therefore **not run**. Mocked/unit tests of converter integration do not close this gap.

## Actual Windows 125%/150% scaling

The computer-use helper could list the desktop windows, but launching Windows Settings produced `launched app did not expose a targetable window`. Refreshing the window list did not expose Settings either. No display setting was changed. Actual OS scaling at 125%/150% remains **unverified**. Previously passed automated layout tests are distinct from this native check.

## Earlier interrupted attempts and cleanup limits

The 4 December attempts ended without final results. The later attempt reached tile 45/56 of the first batch, with a recorded peak of approximately 1,436 MiB working set, before its process disappeared. There was no engine exception report or cancellation request. These attempts are recorded as interrupted, not as successful cancellation tests or evidence of a memory failure.

Their logs and metadata were retained. Automatic approval review rejected the command to remove the old temporary work folders, so those old folders were left in place. They are separate from the successful 6 December run's cleanup result. No alternate deletion method was used.

## Evidence and next work

The inspection folder contains the launch/monitor script, memory timelines, full logs, source identity, complete-result metadata, independent image checks, old-export hashes and the label-mismatch reproduction. Real drawings, generated images and large outputs are not added to Git.

Finish the open checks above, correct the merged-label defect and rerun its focused regressions before a merge decision. Geographic and classification accuracy still require independent reference data; 717 unresolved objects should not be assigned guessed categories merely to improve coverage.
