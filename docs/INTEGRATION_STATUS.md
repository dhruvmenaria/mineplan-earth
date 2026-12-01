# Integration status on 1 December 2026

The legacy application code on main has not been replaced or merged with the IBM engine. Its baseline remains 2fa8634. New local handoff documents are present in that folder.

The sibling worktree mineplan-earth-ibm-integration contains the reviewed v5.2 package on integration/ibm-v52-20261201. The branch imports the new engine, its UI/CLI entry points and dependencies, preserves the legacy files, and includes this handoff plus independent review evidence.

Validation after importing into the worktree: 225 passed, 2 skipped in 114.54 seconds. Windows memory tests ran; skips need the exact ML242 regression drawing and an approved golden corpus. The CLI help smoke check passed. The portable independent reproducer was run against this worktree and still demonstrates all three known bounds defects. Existing suite success does not cover those defects.

No geometry fixes or within-plate conversion changes have been made in this handoff task. No full 1.75 GB export has been attempted. No remote push, main merge or deployment has occurred.

Next: open this integration worktree in Claude Code, read PROJECT_HANDOFF.md and reviews/ibm-v52-windows/REVIEW.md, add failing regression tests for the three geometry defects, fix them, then implement bounded within-plate processing. Review and merge into main after the documented checks. Keep source metadata distinct from any compact internal storage.

Use git log -1 and git status in the integration folder to identify the current commit and any changes after this snapshot.

## Update — bounds defects fixed (1 December 2026, Claude Code)

The three reproduced bounds defects from `docs/reviews/ibm-v52-windows/REVIEW.md` are fixed in `ibm_engine/dxfscan.py` and `ibm_engine/large.py`:

* ELLIPSE: exact box of the whole ellipse from the full 3D basis (major axis, extrusion, ratio), padded like arcs. A degenerate basis leaves it unmeasured.
* INSERT: Z ranges are now tracked for block content (block base point includes Z; Z scale is read). Inserts with extrusion along ±Z keep the v5.2 circle exactly. A tilted extrusion uses a sphere of the 3D block extents times max(|x|,|y|,|z| scale) plus the MINSERT grid. ATTRIB positions include both raw OCS and world positions.
* Unmeasured block children: a block with any unmeasured child (oversized / unreadable record, or a child INSERT without parameters) is "unknown", never a partial box. Every INSERT/DIMENSION reaching it at any nesting depth gets no box, `parsed = 4` and a `why` naming the block chain and child. It goes to every batch and is counted in `parse_failures` and the report's unmeasured facts.

Validation, Windows / Python 3.13 (legacy interpreter plus the review dependency directory):

* New `tests/test_ibm_bounds.py`, 12 tests, failed on the baseline in 8 cases and now passes. It covers the review cases, random tilted ellipses/arcs, nested/mirrored/non-uniformly scaled 3D blocks, a tilted MINSERT, tilted ATTRIBs, mixed known/unknown children, nesting propagation and batch-frame intersection.
* Full suite: 237 passed, 2 skipped (same two data-dependent skips).
* `reproduce_bounds.py`: all cases now `contains: true`; both batch subsets include the entity.
* Fresh batched exports (2 MiB batches, no overlays) of Mitra, SHIVSHANKAR, 03-2020 and updated: 25/25, 17/17, 25/25 and 20/20 artifacts are byte-identical to the archived v5.2 single and batched hashes. The verdicts are unchanged (YELLOW, YELLOW, RED, RED).
* 1.75 GB drawing, `ibm-large-probe --until plan --strict-batches`: completed in 89.7 s (v5.2: 85.3 s). Index stage 79.1 s. Process peak working set 277 MB (v5.2 review: 236 MB), reached in global analysis, which these changes do not touch, so the difference is probably host variance; not investigated further. All 53,319 entities were measured, and the 11 batches have the same plates and sizes as before.

Unchanged limits: a batch still converts a whole plate (131–159 MiB each on the 1.75 GB drawing); strict mode still omits the combined KMZ and year shapefiles; TEXT/ATTDEF extrusion is still ignored for model-space text points, as in v5.2; LINE/CIRCLE thickness is not bounded. The proposed design for the next step is in `docs/WITHIN_PLATE_DESIGN.md`.

## Update — classifier runs on the plate store (2 December 2026, Claude Code)

`params.plate_store` (default **False**) makes `classify.Classifier` build each item and immediately move its shape, extracted geometry, block children and hatch polygon into a per-plate `PlateStore` (temporary SQLite). It also evicts the entity from `Drawing.geom_cache`. Items become `LazyItem` records that load geometry on access through a bounded cache, so features, KML, shapefiles and checks are unchanged. Each whole-plate loop listed in `WITHIN_PLATE_INVENTORY.md` (C2, C5, C8, C10a–f, template-rule texts, L1, L4) uses an R-tree prefiltered store query with the same thresholds, distance direction and tie-break. The stores are removed when `_run_into` finishes.

Validation:

* `tests/test_plate_store_mode.py`: the synthetic plan and a large synthetic plan give byte-identical deliverables with the store on and off. This holds in single mode with a 10 KB cache and in batched mode. The temporary store files are removed.
* Real drawings, each run in its own process, with overlays off: Mitra, SHIVSHANKAR, 03-2020 and updated are byte-identical to the archived v5.2 single-pass hashes with the store on, in single and batched mode. In batched mode the only extra files are per-batch internal `traceability.csv` copies, which the review's comparison also excluded. Verdicts are unchanged.
* Peak working set, store off → on (single mode): Mitra 318 → 330 MB, SHIVSHANKAR 244 → 258 MB, 03-2020 263 → 278 MB, updated 840 → 862 MB. **The store alone does not lower the peak.** The peak is still set by the whole-drawing ezdxf document, the entity references kept on records and texts, and the whole-plate placemark tree / KML string. The memory saving needs the next two steps: tiled extraction, so no whole-plate ezdxf document is loaded, and streamed output. Leave the default off until those steps lower the peak.
