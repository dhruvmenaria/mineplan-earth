# Preview usability: independent Windows validation

4 December 2026. This report covers the received preview-usability bundle and two local corrections. It does not certify a mining plan or measure geographic/classification accuracy.

## Code and integration state

- Received branch: `feat/preview-usability-20261204`, tip `bb8e299`, based on the previously validated `3979062`.
- Received complete bundle SHA-256: `ee21559d96d9037b4424c1ee87aba356a0fa31554f6f41dc69492bc038588400`.
- Imported into a separate worktree, `work/mineplan-earth-preview-usability`, on `integration/preview-usability-20261204`.
- Local correction `736e330`: hard vertex budgets across multipart objects, lease boundaries and overview outlines.
- Local correction `323bddf`: fit the enlarged picture after Windows supplies its actual viewport size.
- Main remains `646b5e3`. Neither main nor the original working folder was replaced. Nothing was pushed. The original folder's existing change to `docs/INTEGRATION_STATUS.md` was preserved.

## Check 1: Tk cleanup

The received code releases review variables and images on the Tk thread when a panel closes. The focused Windows suite passed **63 tests**, with `pytest.PytestUnraisableExceptionWarning` treated as an error. The previous candidate had emitted that warning. The native test application's error logs were empty.

## Check 2: actual vertex limits

The received limits were approximate, rather than hard limits. Independent probes reproduced these overshoots against a 20,000-vertex object cap:

| Input | Vertices drawn before correction |
|---|---:|
| One 40,000-vertex line | 20,001 |
| 15,000 separate two-vertex lines | 30,000 |
| Block-style child lines plus a point | 30,001 |

The target could exceed a smaller picture budget. Lease and region outlines also bypassed the limits. Five added regression cases failed before correction and pass afterwards.

The correction distributes one budget across all paths. It preserves endpoints of retained lines and samples whole paths when all endpoints cannot fit, without connecting unrelated lines. Target, lease and context share the example-picture budget; region/lease outlines, markers and example boxes share the overview budget. Simplification/omission is disclosed in the picture notes. Example statistics include lease vertices and simplification.

All **18 review-evidence tests** passed after correction. The normal limits remain 20,000 vertices per object and 200,000 per review picture. These are rendering limits, not a guarantee that loading an arbitrarily huge source entity has bounded memory. The export renderer still receives no sampling limit.

## Check 3: zoom and panes

Native Windows checks at the default approximately 1366 by 768 layout confirmed that the table, picture, evidence and decision controls are visible. The table still needs horizontal scrolling for all columns; the embedded picture is a thumbnail. Enlarge opens the detailed copy.

An additional Windows defect was reproduced: Enlarge initially fitted against an unfinished viewport and showed 25% when 100% fitted. The correction fits once after the actual canvas size arrives, leaving subsequent user zoom intact. The review-before-export suite passed **8 tests** after this change, including an initial-fit assertion.

Native checks of the corrected version confirmed automatic 100% fit for the tested Mitra overview, the + button changing it to 200%, drag-to-pan, wheel zoom returning to 100%, and Escape closing the viewer. Closing the test app left no errors in its stderr log. No real classification decision was assigned merely to exercise the interface.

## Check 4: real drawing exports and Mitra evidence

Fresh exports used the original drawings read-only, explicit isolated decision stores and the same comparison baseline used in the preceding guided integration. Hashes of the source files, binary deliverables and traceability CSVs matched the baseline:

| Drawing | Binary deliverables identical | Traceability identical | QA verdict |
|---|---:|---|---|
| Mitra | 24/24 | yes | YELLOW |
| SHIVSHANKAR | 16/16 | yes | YELLOW |
| 03-2020 PLAN | 24/24 | yes | RED |
| updated | 19/19 | yes | RED |

That is **83 identical binary deliverables and four identical traceability CSVs**. The RED/YELLOW verdicts remain meaningful: matching an earlier export does not establish that the drawing is correct or ready for submission.

A fresh Mitra preflight took 24.07 seconds in the scripted run, reported 17 signature rows covering 287 unresolved objects, and supplied evidence for all 17 rows. It wrote **142 PNGs: 71 thumbnail/detailed pairs**. The new shortest/longest examples increase the logical picture count from the earlier 59; this is why the count is not simply 118 files. Whole-process peak working set recorded in that run was approximately 313 MB. It is one measured case, not a universal memory bound.

The job could reuse that check's evidence because its drawing and configuration matched. The existing provenance checks still protect against evidence from different rules, mappings, decisions or settings.

All 71 detailed copies were checked to have larger pixel dimensions than their corresponding thumbnails. The
45 example windows in this real check all stayed below the picture budget; the largest recorded total was
31,725 vertices against the 200,000 limit.

## Check 5: overlays and full suite

A separate synthetic drawing was exported with overlays enabled in both single and batched mode using the previous candidate and the corrected renderer. Of 23 single-mode output files and 30 batched-mode files, the only hash differences were QA reports containing elapsed-time and memory measurements. Exported previews, overlays, geometry files and traceability files matched.

The full Windows suite passed **556 tests, 2 skipped**, in 1516.13 seconds (25 minutes 16 seconds), with `pytest.PytestUnraisableExceptionWarning` treated as an error. There were no warnings. The skips require the ML242 DXF (`IBM_ML242_DXF`) and approved golden reference cases; neither was supplied for this run.

The full run began before the final viewport-fit correction. After that correction, the broader UI, review journey,
provenance and entry-point suite passed **50 tests** with the Tk warning treated as an error (212.30 seconds),
in addition to the eight-test review-before-export run. This distinction avoids claiming that the full suite ran
on a later UI change that it had already imported before the change was made.

## Remaining limits and next work

1. Review pictures sample very dense geometry. Use source geometry, coordinates and independent reference checks for survey decisions; never measure a sampled thumbnail.
2. The new preview renderer has not been exercised end-to-end on the 1.75 GB real drawing. Source geometry extraction can still be expensive before the drawing budget applies. Run a separate large preflight with stage timings/memory and cancellation evidence before claiming that case is covered.
3. Actual 125%/150% Windows display scaling, a clean-machine launcher installation and a real installed DWG conversion backend were not validated in this pass.
4. Identical style on the same plate kind can still contain different meanings. A saved style decision cannot separate those objects. Leave ambiguous rows unresolved or obtain more specific source drafting/mapping evidence.
5. These changes improve review safety and readability. They do not raise classification coverage automatically, establish 100% accuracy or provide IBM/QP approval.

## Evidence and handoff

Local evidence is under `inspection/preview_usability_validation_20261204` beside the worktrees. It contains before/after budget logs, strict test logs, comparison JSON, scripts and the native error logs. Survey inputs were not added to Git. Generated previews/exports remain outside the repository.

Continue from `integration/preview-usability-20261204` in `work/mineplan-earth-preview-usability`; do not rebuild this work from main at `646b5e3`. The complete handoff bundle includes the earlier integration history plus these two corrections. Do not merge or push without the owner's instruction.
