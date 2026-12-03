# Independent Windows review — v5.2 / engine 1.4.0

Reviewed 1 December 2026. All work is isolated in this inspection folder. The main app and original drawings were not modified. No AI API calls or external uploads were used.

## Windows suite

225 passed, 2 skipped in 128.48 seconds on Windows/Python 3.13. See `pytest_windows.log`. Windows memory tests ran successfully; the skipped tests need the exact ML242 source drawing and an approved golden-output corpus.

## Actual 1.75 GB source: all requested probes completed

Source: `C:/Users/Dhruv/OneDrive/Desktop/17-11/BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf` (1,750,784,624 bytes).

| Requested endpoint | Result | Total seconds, including a fresh index | Process peak working set |
|---|---|---:|---:|
| index | completed | 79.8 | 161.8 MiB |
| global | completed | 83.4 | 235.2 MiB |
| plan, strict batches | completed | 85.3 | 236.0 MiB |

The new parser gets past v5.1's actual failure pattern. It indexed 53,319 model-space entities, excluded 2 paper-space entities, and read 42 block definitions. The largest entity is about 32.08 MiB with 155,869 vertices. Global analysis used 40,495 skeleton entities; only two source POLYLINEs were compacted, and three block definitions were kept. The plan run's sampled private commit peak was about 598.2 MiB; working set and committed memory are different measures.

These were guarded review invocations of the supplied engine: 15-minute allowance, 850 MiB working-set guard, strict-batch parameter. No guard fired. Temporary probe work folders were removed. Native reports and JSON are under `real_probe_index`, `real_probe_global`, and `real_probe_plan`; `real_probe.py` makes the review reproducible.

The plan contains 11 usable plates, from 131.71 to 159.32 MiB of source meeting each frame. All exceed the default 60 MiB batch target. The engine estimates approximately 4.4–5.2 GB peak per plate using an average model. These are estimates, not measured export peaks. Within-plate processing remains the next large-file task. Pass A and full export were not attempted: the host has 7.70 GB physical RAM with limited free memory, and the implementation still loads one whole plate.

Global analysis also detects the certification sentence as a candidate plate, then excludes it for lacking a matching lease. Investigate title/frame detection to avoid a spurious 'not converted' plate. Its reported reference fit has RMS about 1.0206 drawing units; completion of the probe does not independently validate its geographic placement.

## New P1: tilted ELLIPSE boxes are too small

`ibm_engine/dxfscan.py`, `_m_ell` and `Ent.finish` (approximately lines 512–519 and 672–677) retain only the XY components of the major axis and use their length as a square radius. A valid tilted ellipse can have much of its major axis along Z, with its minor axis projecting into XY. The computed box does not contain that geometry.

Independent valid ezdxf examples:

* Center (100,200,0), major axis (0,0,10), ratio 0.5, extrusion (1,0,0): index box `(100,200,100,200)`; ezdxf geometry box `(100,195,100,205)`.
* Center (0,0,0), major axis (3,0,10), ratio 0.8, extrusion (0,1,0): index box `(-3,-3,3,3)`; actual X extends approximately ±8.5463.

Both are reported as streamed/measured with no reason or warning. Fix by computing conservative bounds from the full 3D ellipse basis and parameters, or mark cases that cannot be bounded safely as unmeasured. A full 3D major-axis length can provide a conservative enclosing radius for valid ellipse ratios, but tight bounds and all supported conventions need tests. Preserve bounded memory.

## New P1: tilted 3D block INSERT bounds lose Z geometry

`dxfscan.py` defers INSERTs using XY insertion, XY scale and a 2D block box. `large.py::deferred_box` / `_block` (approximately lines 229–269) cannot represent Z geometry that projects into XY after an INSERT transform; the Z scale is also omitted.

Reproduction: a block contains a line `(0,0,0)` to `(0,0,100)`. Insert at OCS `(1000,1000,0)` with extrusion `(1,0,0)` and zscale 3. The index says `(0,1000,0,1000)`, whereas ezdxf yields `(0,1000,300,1000)`.

Calling the engine's actual `batch_subset` for a frame `(250,999,301,1001)` writes **zero entities**, despite the line crossing the frame. This is a reproduced batch-exclusion error, not only a loose-box disagreement. It has not been demonstrated in a completed government output.

Use 3D conservative block bounds/base points and the full composed affine transform, including nested inserts, extrusion, all scales and grid placements. A safe temporary alternative is unmeasured propagation for unsupported transform/geometry combinations, which sends the parent to candidate batches. Do not treat an unsafe box as measured.

## New P1: an unmeasured child becomes a measured parent point

`dxfscan.py::Scanner._finish_entity` unions `E.box` into `B['box']` (approximately line 989), but does not propagate an unknown child's bounds/reason. `large.py::deferred_box` then substitutes the insertion point when the block has no measured box. If the block also contains measured children, a partial box is similarly unsafe.

The independent fixture reduces `BUFFER_CAP` to 1024 bytes to exercise the production oversized-record path with a small file. A block contains a LEADER with 1,000 vertices at X=100..1099, Y=100..106 and is inserted at (0,0). Its child exceeds the cap. The parent INSERT is still recorded as measured, with no warning, at `(0,0,0,0)`. `batch_subset` for a frame covering the actual leader writes **zero entities**.

The same logical branch applies at the production 8 MiB cap; an actual >8 MiB child fixture was not required or run for this reproduction. Track unknown/partial bounds as a distinct block state and propagate it through every nested INSERT/DIMENSION to the owning model-space entity. Record the child reason and send the parent to all relevant batches until it has safe bounds. Check the case where known and unknown children coexist too.

## Reproductions

Run `edge_geometry_probe.py` using the same Python environment as the Windows tests. It creates small valid DXF fixtures, indexes them, compares against ezdxf geometry, and calls the actual batch subsetter. Results and source fixtures are in `edge_geometry/`, especially `result.json`. It intentionally does not change engine code or assertions in the supplied suite.

## Next requested implementation

1. Keep the stateful parser and successful Windows cleanup/memory work.
2. Fix the three bounds cases above; add them to the regression suite. The invariant is: an indexed box contains all exported XY geometry, or the entity is explicitly unmeasured and retained for candidate batches.
3. Process a plate in bounded internal pieces, preserving the frozen global transform, complete legend/context, raw-source identity, handle/type metadata and audits. If compact geometry storage solves part of the problem, keep original source type separately instead of changing provenance to LWPOLYLINE.
4. Preserve self-contained plate KMZs, cross-piece geometry, classification context and reconciliation. Strict mode still omits combined KMZ and year shapefiles; disclose this until implemented.
5. Do not assume a dense ring cannot be a lease. The >2,000-vertex barrier shortcut is disclosed in a lease note, but evaluate whether uncertain lease selection should require review. No independent dense-lease misselection was reproduced here.
6. Rerun the actual drawing through pass A/full export after the memory limit within a plate is addressed, then verify geometry and survey placement independently.

## Limits of this review

The supplied synthetic 317 MB full export was not independently rerun. No 1.75 GB full export, DWG backend, native GUI workflow or independent survey-accuracy benchmark was validated. Passing the suite and comparing modes do not establish IBM approval or universal correctness.

## Fresh real-drawing comparisons

Fresh comparisons are recorded in the accompanying `*_comparison.json` files. Runs use overlays disabled and a 2 MiB batch target; the engine's output-hash helper excludes batch-internal copies. Final results are appended after completion.

| Drawing | v5.2 single/batched artifacts | v5.1 single vs v5.2 single | Single seconds | Batched seconds |
|---|---:|---|---:|---:|
| mitra_mine | 25/25 identical | identical | 19.64 | 29.18 |
| SHIVSHANKAR | 17/17 identical | identical | 20.35 | 25.09 |
| 03-2020_PLAN_ | 25/25 identical | identical | 15.14 | 19.2 |
| updated | 20/20 identical | identical | 52.32 | 81.82 |

All four comparisons have no missing, extra or different exported artifacts; all four also match v5.1 single-pass hashes. These four source drawings do not cover the new adversarial geometry cases.
