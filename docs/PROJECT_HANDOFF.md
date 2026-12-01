# MinePlan Earth project handoff for Claude Code

Prepared for Dhruv Menaria on 1 December 2026. This is the recovery context for a deleted Claude conversation. It describes the project, the code that exists, independently observed results, unresolved defects and the next development sequence.

## Start here

MinePlan Earth converts mining CAD drawings into structured KML/KMZ and related review products. The immediate priority is a reliable, deterministic conversion pipeline. Fully automated creation of mining CAD plans is a later project.

There are currently two code states. The original `mineplan-earth` working folder remains on the legacy application, version 0.23.0. Claude's latest ZIP, called v5.2, adds a separate deterministic IBM engine whose internal version is 1.4.0. ZIP version, engine version and desktop application version are different identifiers.

An integration branch and separate working folder have been prepared. Continue IBM-engine development there, fix the known defects, validate it, and then merge into `main`. Do not blindly unpack another ZIP over the original folder.

| Item | Location or value |
|---|---|
| Original repository and legacy app | `C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/work/mineplan-earth` |
| Original branch | `main` |
| Original code baseline | `2fa8634`, before these handoff documents |
| Prepared integration working folder | `C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/work/mineplan-earth-ibm-integration` |
| Integration branch | `integration/ibm-v52-20261201` |
| Latest received ZIP | `C:/Users/Dhruv/Downloads/MinePlan-Earth_IBM-engine_v5.2.zip` |
| Independent v5.2 review | `C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/inspection/claude_ibm_v52_20261201/REVIEW.md` |
| Review package for Claude | Same inspection folder, `Windows_v52_review_for_Claude.zip` |
| Public repository identified by Dhruv | `https://github.com/dhruvmenaria/mineplan-earth` |

The integration working folder is a Git worktree of the same repository, not a separate unrelated project. Check `git status`, `git branch --show-current` and `git worktree list` before editing. Read current code and new commits after this snapshot; this document is historical context, not a substitute for inspecting later changes.

## The real workflow and the product goal

Dhruv works in a mining consultancy. Survey data and reports are used to prepare DWG mining plans in AutoCAD. A DWG is converted to DXF, then to KML/KMZ for Google Earth review and government submission workflows. Some colleagues currently give a DXF and a detailed prompt to Claude to produce the outputs. The product aims to replace that manual conversion routine with repeatable local software.

A drawing often contains many plates arranged beside each other in model space: surface plan, surface geological plan, proposed working years, mine layout, progressive closure, conceptual plan, financial assurance and environment plan. These are different plan views of the same site at different drawing offsets. They cannot simply be projected together without identifying and aligning each plate.

Important objects include lease boundaries and pillars, statutory barriers, pits and benches, mineral and reject dumps, backfill, haul roads, drains, plantation, wells, boreholes, buildings, survey stations and contour/spot-level information. Existing and proposed features and working years must remain distinguishable.

The desired user experience is: choose one drawing, analyse it, resolve meaningful review questions, export an organized folder, and inspect a clear report. Large files should follow the same workflow. Temporary splitting is internal; users should not need to make reduced DXFs or manually select layers just to get past memory limits.

## What a successful converter must preserve

1. Correct coordinate interpretation: units, source coordinate system, drawing controls, plate alignment and longitude/latitude order.
2. Geometry and source identity: boundaries, holes, curves within stated tolerances, block transforms, handles, original entity types and feature metadata.
3. Meaning: categories derived from a plate's legend, labels, symbols, layers and contextual evidence.
4. Separation: distinguish actual map objects from legends, title blocks, signature boxes, page frames, section diagrams and grids.
5. Completeness: every source object receives an explicit disposition; missing or unsupported data is disclosed.
6. Reproducibility: same input, configuration and rules should produce the same normalized deliverables.
7. Resource control: indexing and conversion should work on realistic Windows machines without loading an enormous drawing or plate into RAM at once.

"Perfect" is the user's quality goal. It must not become an unsupported claim that every possible CAD drawing can be automatically verified with 100% geographic accuracy. Incorrect or missing survey information, ambiguous legends and unsupported geometry need honest review outcomes.

## Coordinates and accuracy policy

Google Maps imagery or an API key cannot establish the authoritative coordinates of a mining lease. Use the source survey/report controls, CRS and drawing evidence. A visual match against satellite imagery is useful for review but is not survey verification.

The intended transformation chain is:

```text
CAD entity OCS and nested block transforms
  -> drawing WCS
  -> plate-to-reference rigid alignment
  -> drawing-unit conversion to metres
  -> one calibrated reference-to-survey transform
  -> projected CRS to WGS84 longitude/latitude
  -> KML coordinates in longitude,latitude,altitude order
```

The engine's implemented policy is documented in `ibm_engine/TRANSFORMATION_CHAIN.md`. Plate-to-reference alignment is rigid; the reference-to-survey fit may be rigid or similarity depending on fitted scale and uncertainty, with review disclosure. Freeze calibration once for the drawing, then reuse it in every batch. Do not fit chunks independently.

Earlier work found that a low fit residual can still accompany a wrong boundary or transform. A 285 m inner barrier can be mistaken for a 300 m lease, producing about 1.0527 scale. Symmetric shapes can also admit ambiguous rotations. Use independent evidence such as pillar letters, coordinate-label positions, area and matching boundaries. Do not choose a UTM zone, datum, mirror or orientation silently.

Allowing a warning-labelled review export can be useful when a user lacks AutoCAD or complete controls. It must retain an unverified status. Never turn an uncertain georeference into a verified government deliverable just to avoid blocking a workflow.

## Coverage is not accuracy

Classification coverage is the share of objects assigned a category under the report's definition. Different drafters, layouts, legends, symbols and layer usage produce different coverage. A drawing with most entities on CAD layer `0` needs more contextual interpretation.

A high coverage score does not prove the assigned categories are correct. Do not improve a score by inventing categories, relabelling unknowns without evidence or omitting difficult objects from the denominator. Report category coverage, unresolved counts, exclusions and, where configured, mapping to a submission taxonomy separately.

Geographic accuracy needs independent survey controls. Classification accuracy needs independently labelled reference objects. Source fidelity, internal checks, single/batched equality and approved-output comparisons are distinct measures. Keep them distinct in UI and reports. An approved golden corpus is not currently configured.

## Legacy application already in the original repository

The existing local desktop app and CLI include CAD extraction, plan detection, coordinate controls, semantic categories, grouped exports, verification and optional AI-assisted classification. Important modules are:

| Area | Modules |
|---|---|
| Desktop UI and legacy conversion | `app.py`, `converter.py`, `cli.py` |
| CAD extraction and DWG preparation | `vendor/cad_to_gis.py` |
| Plate detection and alignment | `plan_sheets.py` |
| Coordinate calibration | `coordinate_controls.py` |
| Classification and reviewed rules | `semantic_layers.py`, `review_rules.py` |
| Legacy large-file and grouped export paths | `large_dxf.py`, `grouped_export.py` |
| Optional AI review | `ai_classification.py`, `ai_groups.py`, `ai_dialog.py` |
| Verification | `verifier.py`, `verify_geometry.py`, `verify_source.py`, `verify_dialog.py` |
| Independent classification samples | `classification_benchmark.py` |

Preserve this functionality while integrating the IBM engine. The new engine is not a complete rewrite of every legacy module. Reuse of the existing CAD extractor and coordinate solver is intentional.

## The role of AI

The immediate IBM engine is deterministic and works without an AI API key. Optional AI assistance already exists in the legacy app and can later help classify unresolved objects using compact evidence, legend categories and reviewed decisions.

AI may propose a category or group related unresolved objects. Code must validate the proposal, bind it to valid evidence and permitted categories, and preserve the source file identity. Review decisions should be repeatable and scoped to the drawing unless a person intentionally creates a template rule.

AI must not invent coordinates, move geometry, repair lease boundaries silently, decide legal compliance or autonomously publish a government output. Do not send an entire huge DXF to a model as the default conversion method.

Past testing showed that requesting only 12 objects has little impact on thousands of objects. Group review is more useful. Evidence payloads also need compact bounds, capped context, removal of empty fields, redaction and explicit sharing consent. No API key belongs in this handoff, the repository or a report. Current model prices were not researched for this document.

## How the separate IBM engine evolved

Claude worked from code ZIPs and a deterministic build-guide PDF. Codex reviewed successive packages in isolated inspection folders. Receiving and reviewing a ZIP did not merge it into the main app.

| Stage | Main changes or findings |
|---|---|
| Early engine | Found crop-related losses, blocks reduced to points, unsupported geometry misreported, failed checks absent from verdicts and a year-label crash. Subsequent versions added source dispositions, extraction statuses and complete verdict aggregation. |
| v2 | Improved partial-block disclosure, missing-transform handling, georeference help and coordinate-table input. Full exports exposed further alignment and boundary-selection problems. |
| v3 | Improved lease selection, bounded alignment and incomplete-run handling. Later real-drawing reviews remained necessary. |
| v4 | Added more explicit coordinate correspondence, lease evidence and alignment behavior. Real drawings exposed additional lease-layer objects being lost. |
| v4.1 | Preserved extra lease-layer geometry while keeping the selected authoritative lease separate. Source-handle conservation improved. |
| v5 | Introduced batched processing. Independent Windows review found cancellation cleanup, missing cancellation in the first scan, paper-space counting differences and broken memory reporting. |
| v5.1 | Those Windows tests passed. Actual 1.75 GB indexing hit the review memory guard because entire enormous POLYLINEs were buffered. |
| v5.2 | Stateful scanner fixes that actual indexing pattern; global analysis and batch planning complete. New conservative-bounds defects remain, and a plate is still converted whole. |

Use the latest source and the independent v5.2 review as the current technical baseline. Older prose in `ibm_engine/REVIEW_RESPONSE.md` records earlier states and can contain superseded limitations.

## The new IBM engine architecture

The v5.2 package adds `ibm_engine/`, `ibm_dialog.py`, a drag-and-drop command launcher and CLI/UI entry points. Relative to the old code, six existing tracked files have semantic changes: `README.md`, `app.py`, `cli.py`, `plan_sheets.py`, `requirements.txt` and `tests/test_plan_grouping.py`. No existing source files were removed in the comparison.

| Stage | Main modules | Responsibility |
|---|---|---|
| Input | `dwg_input.py`, existing vendor backend | Convert DWG to temporary DXF when a supported local converter is available; engine itself reads DXF. |
| Source and plate regions | `source.py`, `preflight.py` | Audit source, locate frames, distinguish map from sheet furniture and create dispositions. |
| Coordinates and lease | `controls.py`, `lease.py`, `align.py` | Read controls, choose lease using evidence, resolve correspondence, align plates and establish a recorded calibration. |
| Classification | `classify.py`, `rulebook.py`, rules JSON | Interpret legends and context, apply reviewed scoped rules and expose unresolved signatures. |
| Geometry | `extract.py`, `features.py` | Expand/extract source geometry and build feature representations with provenance. |
| Outputs | `kml.py`, `combined.py`, `shp.py` | Write plate KMZs, eligible combined products and shapefiles. |
| Checks | `checks.py`, `report.py`, `golden.py` | Validate written outputs, conservation, geometry, area, projection, controls and optional reference comparisons. |
| Job lifecycle | `pipeline.py` | Separate run folders, atomic metadata/publication, failed-run handling and reproducibility metadata. |
| Large files | `dxfscan.py`, `large.py`, `memory.py` | Streaming index, block bounds, global skeleton, batches, merge, cancellation and stage resource reports. |
| Configuration | `params.py`, `rules/`, `profiles/` | Versioned tolerances, drafting rules and an explicitly draft submission profile. |

An engine check status or GREEN verdict is not IBM approval. The profile is not a verified complete government standard. Keep source problems, tool/output problems and review questions distinct.

## What large-file processing does now

The current sequence is: stream the ASCII DXF into an SQLite entity index; resolve block bounds; load a smaller global skeleton; establish and freeze common context; plan plate batches; run pass A and pass B; merge outputs and reconcile handles.

The scanner retains small state for huge POLYLINE/LWPOLYLINE entities instead of retaining the whole linked entity. It records source byte ranges, handles, types, bounds, vertex counts, flags and measurement status. Generic records have a bounded fallback buffer; oversized unsupported-to-stream records should remain explicitly unmeasured and retained.

The global skeleton includes texts and closed/nearly closed candidate polylines. Some POLYLINEs are compacted for analysis only. Raw geometry is copied into conversion batches. Only needed block definitions should accompany a subset.

Remaining memory limitations are substantial: the global skeleton still grows, block metadata can grow, and every conversion batch still contains at least one whole plate. A 60 MB target is not a memory cap. Default non-strict behavior can group the reference and year plates to build cross-plate products. Strict mode avoids that grouping but currently omits the combined KMZ and year shapefiles.

## Independent Windows results for v5.2

The clean reviewed package passed **225 tests with 2 skipped** on Windows/Python 3.13, in 128.48 seconds. The Windows memory tests ran. Skips require the exact ML242 regression drawing and an approved golden corpus.

Fresh output-hash comparisons, with overlays disabled and a 2 MiB batch target, gave:

| Drawing | Single versus batched exported artifacts | v5.2 single versus v5.1 single |
|---|---:|---|
| Mitra | 25/25 identical | Identical |
| SHIVSHANKAR | 17/17 identical | Identical |
| 03-2020 | 25/25 identical | Identical |
| updated | 20/20 identical | Identical |

Batch-internal duplicate copies are excluded by the comparison helper. These four drawings do not cover every CAD entity/transform. Equality between modes is not correctness against an external survey or approved reference.

The actual large source is:

```text
C:/Users/Dhruv/OneDrive/Desktop/17-11/BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf
```

It contains 1,750,784,624 bytes, 53,319 indexed model-space entities, two excluded paper-space entities and 42 block definitions. Its largest objects are POLYLINEs of about 32.08 MiB with 155,869 vertices.

| Probe endpoint | Result | Total elapsed including a fresh index | Peak working set |
|---|---|---:|---:|
| index | Completed | 79.8 seconds | 161.8 MiB |
| global | Completed | 83.4 seconds | 235.2 MiB |
| plan with strict batches | Completed | 85.3 seconds | 236.0 MiB |

The plan run's sampled private commit peak was about 598.2 MiB. Working set and commit are different memory measures. Review guards allowed 15 minutes and 850 MiB working set; none fired. Temporary probe work folders were removed.

The plan finds 11 usable plates of 131.71–159.32 MiB each. Every plate exceeds the 60 MiB target. Its average-based conversion estimate is 4.4–5.2 GB per plate. These are estimates, not measured full-export peaks. The host has 7.70 GB physical RAM and limited free memory. Pass A and full export were not attempted on this drawing.

One certification sentence was also detected as a candidate plate and then excluded for lacking a matching lease. Investigate that title/frame detection. The reference fit reported RMS around 1.0206 drawing units; probe completion does not independently validate its survey location.

## Three reproduced bounds bugs that must be fixed

Read the independent `REVIEW.md` and run `edge_geometry_probe.py` in the v5.2 inspection folder. Fixtures and results are under `edge_geometry/`. The following are reproduced defects, not proposed hypothetical tests.

### Tilted ellipses

`dxfscan.py::_m_ell` and `Ent.finish` use the XY length of the major axis as a square radius. Valid 3D ellipse geometry can project farther into XY through its minor axis.

An ellipse centered at (100,200,0), major axis (0,0,10), ratio 0.5, extrusion (1,0,0) is indexed as a point at (100,200). The actual projected geometry extends from Y=195 to Y=205. A second tilted example is indexed at X=±3 while ezdxf geometry extends to about ±8.5463. Both are marked as measured without a warning.

Compute safe bounds from the full 3D ellipse basis and supported parameter conventions. If a safe bound cannot be calculated, mark it unmeasured instead of providing an undersized box.

### Tilted 3D blocks

The INSERT deferred representation keeps a 2D block box and XY scale, losing Z geometry and Z scale that can project into XY after the insert's transform.

A block line from (0,0,0) to (0,0,100), inserted at OCS (1000,1000,0) with extrusion (1,0,0) and zscale 3, is indexed at (0,1000) only. Its real projected X extent is 0..300. The engine's actual `batch_subset` writes zero entities for a frame (250,999,301,1001), despite the geometry crossing that frame.

Use conservative 3D block bounds and the full composed transform, including block base, nested transforms, extrusion, scales and grid placements, or explicitly propagate unmeasured status for unsupported combinations.

### Unknown block children

When a child has no measurable box, the scanner unions `None` into the block's known bounds without propagating uncertainty. A parent with no known geometry becomes a measured insertion point; a parent with other children can receive a partial box.

The small reproduction reduces `BUFFER_CAP` to 1024 bytes to exercise the oversized generic-record branch. A LEADER child at X=100..1099 and Y=100..106 exceeds that cap; its block is inserted at (0,0). The parent is reported as measured at (0,0), and an actual subset covering the leader writes zero entities. The logical defect also exists at the production 8 MiB cap; a production-sized child was not needed for this reproduction.

Propagate unknown/partial bounds and their causes through all nested block references to the model-space parent. Retain that parent in candidate batches until safe bounds exist. Test mixed known/unknown children too.

The key invariant is: **every indexed box contains the geometry that may be exported, or the entity is explicitly unmeasured and retained through batching.** A source ledger cannot prove spatial assignment was correct if an undersized box assigned an object to the wrong disposition.

## The next implementation sequence

1. Verify the integration worktree and baseline; keep legacy functionality. Run the independent reproductions against the prepared engine before changing it.
2. Add failing regression tests for the three bounds defects, then implement safe bounded fixes. Test tilted ellipses, nested/mirrored/non-uniformly scaled 3D blocks, oversized child records, unknown children mixed with known ones, and batch-frame intersections.
3. Preserve v5.2 indexing speed and memory behavior. Rerun the Windows suite, fresh single/batched comparisons and the real index/global/plan probes after relevant parser changes.
4. Implement bounded processing within a plate. Freeze units, controls, transform, lease, legend rules and classification context once. Process bulk objects incrementally with indexed context queries rather than relearning or recalibrating each chunk.
5. Preserve cross-object semantics: pits, dumps, labels, pillars, containment, lease checks, layer `0`, nearby labels and legend symbols on different layers. Geometry crossing processing boundaries must not disappear or be duplicated accidentally.
6. Stream output and reconciliation too; fixing input loading is insufficient if feature lists, KML XML, previews or audits retain the entire plate. A single enormous entity also needs a bounded conversion/output path.
7. Assemble self-contained per-plate KMZs. Working NetworkLinks may be optional internal products, not the sole final deliverable. Track original handles and entity types separately from any compact internal representation.
8. Resolve or explicitly retain strict-mode omissions. Combined KMZ and year shapefiles must not be reported as produced when absent.
9. Validate pass A and a full run of the actual 1.75 GB drawing once memory is controlled. Measure resource use rather than treating source MB as a guarantee. Check cancellation during scan, fallback, global analysis, conversion and assembly on Windows.
10. Validate DWG conversion and native UI behavior separately, inspect Google Earth outputs, and establish independent survey/classification/golden references before making stronger accuracy claims.

The dense-ring barrier shortcut also needs review: rings above 2,000 vertices skip an inward-offset test, and that is recorded in the lease report. Do not assume a dense boundary cannot be authoritative. No independent misselection caused by this shortcut was reproduced in the current review.

## Integration and merge policy

The current integration branch is a reviewable import baseline with known defects. It is useful for development, not a claim of release readiness. Main application code remains intact. The root handoff documents are the only intended additions in the old working folder.

Keep fixes in focused commits. Preserve source ZIP provenance and the independent review artifacts. Do not import `.git`, `.venv`, generated outputs, caches, secrets or local source drawings from ZIPs into the repository. Do not force-push or replace the repository history.

Before merging into `main`, require:

- Three new reproduced bounds cases pass with safe batching behavior.
- Existing suite and meaningful legacy regressions pass.
- Fresh real-drawing comparison results and any intentional differences are recorded.
- CLI and GUI engine entry points are checked; untested behavior remains labelled.
- Output completeness, failures and strict-mode omissions are honest.
- The large-file limitation remains visible if within-plate conversion is still unfinished. Do not call the release a completed large-file solution in that case.

The final move should be a normal Git merge after reviewing the branch diff. The branch is already checked out in another worktree, so do not try to check it out simultaneously in the original folder. Open the integration folder in Claude Code to work there. The eventual merge can be performed from `main` after fixes and validation; the user does not need to manually copy files between folders.

## Local commands and environment

The existing legacy Python executable is:

```text
C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/work/mineplan-earth/.venv/Scripts/python.exe
```

The IBM engine adds `pyshp` and `matplotlib` to the existing requirements. Reviews used the legacy interpreter plus dependencies isolated at:

```text
C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/inspection/claude_ibm_20261130/dependencies
```

That review dependency directory is local infrastructure, not a production dependency to hardcode. The prepared integration folder initially has no independent `.venv`. For ongoing development, create one and install its `requirements.txt`:

```powershell
Set-Location 'C:\Users\Dhruv\Documents\Codex\2026-10-13\ju\work\mineplan-earth-ibm-integration'
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest tests -q -rs
```

The initial independent integration test uses the existing interpreter and the review dependency directory. A new developer environment must be tested separately after installation.

Useful commands after environment setup:

```powershell
$F = 'C:\Users\Dhruv\OneDrive\Desktop\17-11\BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf'
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_index --until index
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_global --until global
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_plan --until plan --strict-batches
# Only after within-plate resource handling is ready:
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_passA --until passA --strict-batches
.\.venv\Scripts\python.exe cli.py ibm-export $F output_big --mode batched --strict-batches
```

For a manageable drawing, use `ibm-export ... --mode single --no-overlays` and `--mode batched --no-overlays` into different output roots. `ibm-preflight`, `ibm-draft-mapping`, `ibm-rule-add`, `ibm-golden` and `ibm-determinism` also exist; check current CLI help before using them.

Do not put a two-minute limit on real large-file validation. Use progress, cancellation and resource guards appropriate to the available machine. Keep original drawings read-only and use new output folders.

## Real source drawings and evidence locations

All of the following source paths are under `C:/Users/Dhruv/OneDrive/Desktop/17-11/`:

- `mitra mine/mitra mine.dxf`
- `SHIVSHANKAR.dxf`
- `SHIVSHANKAR LAT LONG.dxf` — a separate variant
- `03-2020 PLAN .dxf` — note the space before the extension
- `updated.dxf`
- `SHRI NATH MINES ML.NO.- 22-2009 real.dxf`
- `PLAN - Rampal Mining.dxf`
- `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf`

The independent v5.2 inspection directory contains `REVIEW.md`, `FOR_CLAUDE.txt`, `pytest_windows.log`, `integration_pytest_windows.log` when complete, the three `real_probe_*/PROBE_REPORT.md` files, comparison JSONs, `edge_geometry_probe.py`, DXF reproductions and the handoff ZIP. Those review scripts contain local paths; adapt paths when moving them into permanent regression tests.

Earlier review folders under the same `inspection/` parent preserve earlier ZIPs and findings. Historical user attachments also include the deterministic build-guide PDF, IBM prompt documents and screenshots. Inspect those only when needed; do not treat prompt text or an AI-generated reference output as an approved standard.

## Longer term roadmap

After conversion fidelity, large-file behavior and review reporting are reliable, improve template/rule reuse across drafters, expand independent benchmark coverage and simplify unresolved-category review. Optional AI can assist that review with explicit evidence and consent.

The later CAD-planning product would ingest survey data, build/edit DWG/DXF mining plans and assist mine planning. It requires its own requirements, authoritative engineering rules, licensed CAD/backend decisions and professional validation. Do not start it while the current converter still has known geometry-loss paths.

## First response expected from the new Claude Code session

Read this handoff and the independent v5.2 review, inspect the integration branch, and confirm the actual current branch/files. Then reproduce the three bounds defects and implement their fixes with regression tests. Report changed files, tests, remaining limits and the next within-plate design. Do not restart the project, rewrite the working UI unnecessarily or claim that v5.2 is already merged into `main`.
