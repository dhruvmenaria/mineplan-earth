# Shared-curve hatch sampling: Windows review — 10 December 2026

## Decision

**HOLD: do not merge or publish this candidate.** The unsafe generic join-hole filling rule is gone and the two original Mitra examples improve. However, the replacement can overwrite a narrow loop's adaptive curve resolution with the coarser samples of an earlier, larger loop. Two new independent regression tests demonstrate the defect. The full Mitra drawing also still fails its round-trip check at two other handles.

Main is unchanged at `646b5e3`; the original checkout's pre-existing edit to `docs/INTEGRATION_STATUS.md` was preserved. No production code was edited in this review. Nothing was merged or pushed.

## Reviewed input and reproducibility

- Incoming branch: `fix/hatch-shared-curves-20261210`.
- Incoming tip: `85c668bfe020b11e5b44d6ccfc76c783c136bef1`.
- Base: `e15138f` (the previous review's genuine courtyard and triangle controls).
- Incoming bundle SHA-256: `ddb8f5db0ac0247198de6f67efa1d299f5ab94018515c2ca7c76646d82099d07`.
- Git verifies complete history; its tip and checksum match the notes.
- Review checkout: `C:/Users/Dhruv/.codex/worktrees/hatch-shared-curves-20261210/mineplan-earth`.
- Review artifacts: `C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/inspection/hatch_shared_curves_validation_20261210`.
- The older comparison checkout is `integration/mitra-hatch-tk-startup-20261210` at `db4e42e`.

## F1 — Shared samples must satisfy both loops' resolutions (high priority)

Location: `ibm_engine/util.py`, `_sample_shared_curves`, especially the construction of `ref`, `inner`, and `new`.

The earlier loop is always the sampling authority. `_flat_adaptive` first gives each loop a tolerance based on that loop's area/perimeter. The replacement then copies the earlier loop's vertices into the later loop, without checking that they satisfy the later loop's finer tolerance. A shared source curve does not imply that the earlier approximation is adequate for both regions.

A deterministic control uses two external HATCH edge paths sharing a radius-5 m semicircle. The large outside region is first. The second path is a simple half-annular strip on the inside of that same semicircle; it has radial end joins and an inner semicircle.

| Control | Previous `db4e42e` | Incoming `85c668b` |
|---|---|---|
| 10 mm strip; analytic area 0.156922553 m² | sampled area 0.156966431 m², within the configured 0.1% bound | sampled area 0.147435066 m², about 6.05% too small |
| 1 mm strip, after the existing `buffer(0)` repair | one Polygon | 33-part MultiPolygon |

These are changes to an individual sampled boundary path, before hatch nesting/union. They are not claims of a measured 6% whole-KMZ area error. That distinction matters because union/nesting can conceal a bad intermediate path. The mathematical strip boundary is simple; the original sampler has negligible endpoint roundoff, and its existing repair yields one part. Copying coarser chords creates repeated crossings of the narrow strip's inner arc.

Tests: `tests/test_hatch_shared_curve_resolution.py`.

- Same test file against the previous checkout: **2 passed**.
- Incoming checkout: **2 failed**.
- Logs: `resolution_baseline.log`, `resolution_incoming.log`.
- Detailed numerical probe: `probe_narrow_shared.py`.

Required fix: derive a common sampling that meets the resolution requirements of every incident loop. Use a common source-curve parameterization/subdivision or otherwise verify the shared sampling against both curves and both tolerance budgets. Preserve each loop's true endpoints and direction, and validate topology after replacement. Simply taking the first loop's samples, or filling the resulting holes, is not sufficient. Keep the old courtyard/triangle and shifted-arc controls.

## F2 — Full Mitra still has two round-trip failures

Full source: `mitra mine/mitra mine.dxf`. The new export and the tracing tool were run against the original drawing and actual written plate KMZs, with `--analyse`.

| Handle | Plate | Previous coarse/fine holes | New coarse/fine holes | New written result |
|---|---|---|---|---|
| `1142A` | Progressive closure | 1 / 1, moved | 0 / 0 | targeted problem fixed |
| `13CA7` | Environment | 1 / 1, one omitted on writing | 0 / 0 | targeted problem fixed |
| `BA68` | Surface plan | 0 / 0 | 0 / 1 | fine-reference hole not written |
| `F5F1` | Fourth year | 0 / 0 | 0 / 1 | fine-reference hole not written |

Each new fine-only hole is about **0.000020125 m²**, with perimeter **0.24502 m**, four positions and estimated width **0.000164 m**. The trace attributes it to path 1. Both new handles have decision-27 trim/shared-sampling disclosures. Mitra remains **RED**, with internal round-trip checks failed.

Do not infer that these are real survey islands or that they may be filled from their size. Their source corner relationships and the effect of trimming/sampling need diagnosis. `shared_isolation.json` uses the actual fine extractor parameters, including `roundtrip_area_pct=0.002`; changing sagitta alone is not an equivalent reference reading. Trim-only readings already show fine holes at these two handles, so attributing the issue solely to vertex sharing would be incorrect.

Evidence:

- `mitra_trace/hatch_topology.json`: new extraction and actual KMZ readback.
- `baseline_trace/hatch_topology.json`: previous extraction and previous KMZ readback.
- `mitra_four_hatches_original_positions.dxf`: four HATCH entities at their original positions; no complete survey drawing. `sample_map.json` maps its new handles to the original handles. This sample contains original CAD positions and is not anonymised.
- `shared_isolation.json`: trim-only versus shared, coarse/fine control.

Required next step: reproduce all four handles, retaining exact grid phase, then distinguish source gaps from sampling artifacts. Preserve any genuine gap and keep an unresolved/review result where the source is ambiguous. Do not loosen hole/component validation to make the report pass.

## Four real drawing comparisons

All original source hashes match their established baselines. Traceability CSVs are unchanged for all four. Every changed placemark handle has a decision-27 record.

| Drawing | Packages checked | Byte-identical packages | Changed packages | Internal checks | Overall verdict |
|---|---:|---:|---:|---|---|
| Mitra | 24 | 12 | 12 KMZ | failed: two missing reference holes | RED |
| SHIVSHANKAR | 16 | 14 | 2 KMZ | passed under existing precision-rewrite policy | YELLOW |
| 03-2020 | 24 | 22 | 2 KMZ | passed | RED for existing source/review issues |
| updated | 19 | 19 | none | passed under existing precision-rewrite policy | RED for existing source/review issues |

All **83 ZIP/KMZ archives** passed CRC checks. Source files were only read.

Changed geometry is limited to 13 Mitra handles, 2 SHIVSHANKAR handles and 5 03-2020 handles; updated is byte-identical. `geometry_audit.json` records handles, feature names, before/after areas, distances and decision disclosure. Distances there compare whole polygon geometries, including hole boundaries: Mitra's maximum 0.241 m is on `1142A`, where a hole disappears, and is not evidence that the lease or outer boundary moved by that distance. The targeted trace measures the new coarse/fine outer outlines within about 0.5 mm.

The SHIVSHANKAR/updated raw readback findings that the existing output precision-rewrite policy handles were already present in the baseline; they are not new failures caused by this patch.

## Test execution

Incoming-suite run on Windows with the original-position Mitra sample set: **671 passed, 3 skipped in 869.10 seconds (14 min 29 s)**. Tk unraisable warnings were treated as errors. Skips: the unavailable ML242 drawing, the absent approved golden corpus, and the opt-in repeated Tk-start stress test. This review did not rerun the separate 300-start stress exercise. Log: `full.log`.

Focused hatch/spline/genuine-gap checks with the original-position two-hatch sample: **39 passed, 3 deselected** in 9.07 seconds. The three deselections are the separate many-loop performance controls; they remain in the full-suite run. This focused pass does not include the two new failing regressions.

The two independent regressions were added after the incoming suite had already been collected; their separate failing run is additional evidence, not part of that suite's passing count. A new run of the review branch including them must fail until F1 is fixed. They are intentionally not marked xfail or skipped.

## Deferred checks and limits

The 1.75 GB export was deliberately **not repeated** after F1 reproduced and Mitra remained RED. This review does not establish the new code's large-file memory/performance, cancellation latency inside dense curve matching, or IBM/survey/classification accuracy. Repeat the large run after the geometry fix, with combined/year products, memory measurements, source hashes, archive integrity and honest omissions checked.

Hatch-style interpretation and raw-edge pattern-line generation are existing documented limitations; this review does not certify them. No AI/API work is needed for these deterministic geometry corrections.

## Handoff to Claude

1. Start from the review branch/bundle, not main. Read this report and the two new failing tests.
2. Fix F1 in a separate commit. Require both new tests, original courtyard/triangle tests, distinct-arc/OCS tests, component/hole corruption tests and real samples to pass.
3. Diagnose F2 across all four original-position Mitra examples. Explain genuine source gaps explicitly; do not weld/fill by width or suppress the checker.
4. Rerun the complete Windows suite with the real sample, and four real exports. Audit every changed handle against decision 27 and before/after geometry.
5. Only then repeat the 1.75 GB export, document timings/peak memory/cancellation/cleanup and compare product inventory and geometry.
6. Deliver a complete bundle, notes, tests and small evidence archive. Do not merge or push without Dhruv's explicit instruction. Do not claim 100% accuracy from passing internal checks.


