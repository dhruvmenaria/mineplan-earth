# Shared-curve resolution fix: Windows verification — 10 December 2026

## Outcome

**F1 and F2 pass independent Windows verification. Keep this candidate unmerged until the 1.75 GB run and cancellation/cleanup checks are completed.** No new geometry blocker was found in the completed focused, full-suite and four-real-drawing checks. The large-file test was interrupted, so this is a partial validation report, not approval of that test.

The previous F1 sampling regression is fixed in the reviewed cases. The previous F2 fine-only Mitra holes are also gone in the full original drawing and its actual written KMZs. Main was not changed, merged or pushed.

## Reviewed code and provenance

- Incoming tip: `3d18d6c175197c827e6fa789a2ace2394e9489e9`.
- Incoming branch: `fix/hatch-shared-resolution-20261210`, based on review `deac8ca`.
- Bundle SHA-256: `d5d81e154f53ad55388855b3433f2cdde78b7b3e757a2a61d6ee217d41f9f99c`.
- Evidence ZIP SHA-256: `9dec3d2e736345260d6f5006fc2739144ccb66ca21f43a7891e551903f4db627`.
- Both hashes match the delivery notes; Git verifies complete history and the expected tip.
- Candidate checkout: `C:/Users/Dhruv/.codex/worktrees/hatch-shared-resolution-20261210/mineplan-earth`.
- Artifacts: `C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/inspection/hatch_shared_resolution_validation_20261210`.
- Original main remains `646b5e3`; its pre-existing local `docs/INTEGRATION_STATUS.md` edit was preserved.

The production diff is confined to `ibm_engine/util.py`. It records each loop's actual adaptive tolerance, samples the shared source curve at the finer tolerance, replaces the matching portions of both loops, and rejects replacements that worsen loop validity or repaired component count. It does not fill holes, change coordinates through a new georeferencing transform, or weaken the component/hole checker.

## F1: independent strip regressions

Both regression tests from the previous Windows review now pass.

| Source control | Rejected `85c668b` | This version |
|---|---|---|
| 10 mm half-annular strip, expected area 0.156922553 m² | sampled path area 0.147435066 m², about −6.05% | 0.156966431 m², about +0.028%, matching the pre-sharing adaptive sampler |
| 1 mm half-annular strip | repair split into 33 pieces | valid sampled loop; repair remains one Polygon |

These are boundary-path measurements, not a claim that whole KMZ area was previously wrong by 6%. The independent probe shows both loops are refined; the narrow loop is no longer overwritten with the large loop's coarse chords.

Focused controls with both real samples: **74 passed, 3 deselected in 20.16 seconds**. The three deselections are many-loop performance controls, which remain in the full-suite run. This focused run covers F1, all four original-position Mitra cases, genuine courtyard/triangle holes, nearby distinct arcs and related spline controls.

## F2: full Mitra drawing and actual KMZ readback

The full source `mitra mine/mitra mine.dxf` was exported, then `tools/trace_hatch_topology.py` was run with `--analyse` against the source and the new output folder. These are not only synthetic-plate results.

| Original handle | Plate | Coarse / fine holes now | Actual KMZ round-trip finding |
|---|---|---|---|
| BA68 | Surface plan | 0 / 0 | none |
| F5F1 | Fourth year | 0 / 0 | none |
| 1142A | Progressive closure | 0 / 0 | none |
| 13CA7 | Environment | 0 / 0 | none |

All four have one joined component in both readings. The diagnostic still marks individual path 1 invalid before the existing repair/nesting step; the successful result concerns the joined/exported region, not certification that every raw CAD loop is valid. Mitra's internal checks pass and its overall verdict changes from **RED to YELLOW**. Yellow still requires review; it is not IBM approval or independently measured geographic/classification accuracy.

The diagnosis in the incoming report is consistent with these observations: the earlier patch kept differently sampled points along one shared curve, and independent per-loop grid rounding exposed slivers at two other CAD positions. The new fix removes that disagreement without a hole-size filling rule. The incoming report explicitly corrects its earlier assertion that the residual 13CA7 case was a distinct source gap.

## Four real-drawing comparisons

All original source hashes match the established baselines, and traceability CSVs match in all four cases. All **83 ZIP/KMZ archives** pass CRC checks.

| Drawing | Packages | Identical to pre-hatch-fix `db4e42e` baseline | Internal checks | Overall verdict |
|---|---:|---:|---|---|
| Mitra | 24 | 12 | pass | YELLOW |
| SHIVSHANKAR | 16 | 14 | pass under existing precision-rewrite policy | YELLOW |
| 03-2020 | 24 | 22 | pass | RED for existing source/review issues |
| updated | 19 | 19 | pass under existing precision-rewrite policy | RED for existing source/review issues |

Compared with the pre-hatch-fix baseline, changed geometry belongs to 13 Mitra handles, 2 SHIVSHANKAR handles and 5 03-2020 handles. Every changed handle has a decision-27 disclosure. `geometry_audit.json` lists handles, features, areas and distances. Its whole-polygon Hausdorff distances include hole boundaries; the 0.241 m Mitra value on 1142A is not evidence that the lease or outer outline moved by that amount.

A second comparison uses the immediately rejected `85c668b` Windows exports:

- Mitra: 11 KMZ packages differ, containing 11 changed serialized geometry records; all 11 normalize to the **same geometry**, within 1e-9 m after the same projection. Ring start order changes.
- SHIVSHANKAR, 03-2020 and updated: all packages are byte-identical to those previous outputs.
- Thus the new F2 pass is not obtained by silently deleting a written hole: the source reference extraction is now consistent with the existing written regions.

The existing SHIVSHANKAR/updated raw findings covered by the output precision-rewrite policy were already in the baseline. This review did not remove them or change that policy.

## Full Windows suite

**706 passed, 3 skipped in 833.17 seconds (13 min 53 s)** on Windows, with both real samples enabled. Skips: the unavailable ML242 drawing, absent approved golden cases, and the opt-in repeated Tk-start stress test. No Tk unraisable warnings occurred under the warnings-as-errors run. This review did not repeat the separate 300-start stress exercise.

Both environment variables point to the original-position samples: `MINEPLAN_MITRA_SAMPLE` (the original two handles) and `MINEPLAN_MITRA_FOUR` (the review's four-hatch sample). Tk unraisable warnings are treated as errors. Passing tests establish these checked behaviors, not 100% survey accuracy.

## 1.75 GB drawing

**Incomplete: interrupted during KMZ writing.** The last heartbeat is from 16:06:05 on 10 December 2026, at 545.948 seconds. Indexing, batch-region analysis and first-batch tiled extraction had progressed to steps 10–12 (building/writing plate KMZs). Last recorded peak resident memory was 1,579.09 MiB (about 1.54 GiB), and peak private memory was 1,988.33 MiB. These are partial-run observations, not completed-run peaks or timing.

When inspected after the interruption, no validation Python process remained. The new job metadata still says running, with no finished time or published output; neither export_result.json nor validation_summary.json was produced. The exact cause of termination is not established. Do not treat this as either a successful export or a demonstrated engine failure.

The source SHA-256 still matches 57424f4151388211b68b01103d5d824cf5f8fc247c6f12e212c3b257041ba538. The copied previous successful job and CURRENT.json are unchanged. Partial staging files and temporary DXFs/databases remain in the isolated validation job; they are retained for inspection and are not a completed deliverable. The post-export cancellation test never started. See interrupted_large_run.json for the inventory.

The source is `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf`, 1,750,784,624 bytes. Validation uses a fresh isolated output folder and keeps a copied previous successful job to check that it is not damaged. It runs the default batched/tiled pipeline with PNG overlays, combined KMZ and year products enabled; strict batching is off.

The independent runner samples memory every two seconds and requests cooperative cancellation if resident memory exceeds 3.5 GiB or private memory exceeds 6 GiB. Those are instrumentation safeguards, not a claim of a fixed memory cap in the application. A temporary Windows sleep-inhibition request is released in the runner's finally block; no permanent power setting is changed.

## Remaining limits and next step

- Geographic and classification accuracy are still not independently measured. An approved reference corpus is absent.
- Source/review warnings remain in 03-2020, updated and the large drawing; passing file integrity checks does not make them government-ready.
- Hatch style is still handled by the existing containment logic rather than full style interpretation; pattern lines still come from stored edges.
- A source curve shared by three or more loops is processed pair by pair. This review does not certify all overlapping/non-manifold configurations.
- Each loop retains its own drawn corner at a shared stretch. Finite tests do not prove that every possible grid phase is harmless.
- New dense curve matching has no cancellation callback inside every operation. This review's cancellation measurement applies only to the stage explicitly recorded below.

First complete a fresh isolated 1.75 GB run, then verify all products, byte/geometry comparisons, source hashes, cancellation and cleanup. Preserve the interrupted job as evidence rather than interpreting its stale running status as success. If that completes without a regression, the candidate can be considered for integration on explicit user instruction. After integration, prioritise an approved reference corpus and a real guided-workflow pilot; passing internal checks does not establish 100% accuracy. No restart, merge or push was performed after the interruption.




