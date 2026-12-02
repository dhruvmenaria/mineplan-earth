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

## Update — tiled extraction in batched mode (2 December 2026, Claude Code)

`params.tile_extraction` (default **False**; batched mode; uses the plate store) stops loading a batch's bulk geometry as one ezdxf document:

* **Base drawing:** texts, proxies, unmeasured entities and every entity whose box meets a legend window. `Drawing.swatch_windows` gives a superset of every area `_legend_rows` scans for swatches and table codes. Pass A and pass B load only this base. Legends, map regions, pillars and furniture therefore come from the same entities as before.
* **Bulk:** everything else, assigned to tiles of `tile_mb` source MB in file order. In pass B each tile is written as a small DXF (its entities plus the blocks they need) and loaded. Each entity is disposed through the same per-entity code as `cut_regions` (`Drawing._dispose`) and its map item is built (`Classifier.build_item`) directly into the plate store, together with its fine geometry for the round-trip check. The tile document is then released. Ledger and exclusions are re-sorted to handle order, and item decisions are replayed in handle order. Released entities stay in the conservation count as stubs (handle, type, INSERT block name and attribute tags).
* **Guard:** if a tile entity's ezdxf box centre lies in a legend window (a streamed box disagreeing with ezdxf), the run fails with an explicit error instead of silently differing.

Validation:

* `tests/test_plate_store_mode.py`: synthetic plan, large synthetic plan, and a plan with attributed block INSERTs in the map area. Tiled batched runs at 16 MB tiles and at one entity per tile are byte-identical to the whole-batch runs. The INSERTs were confirmed to pass through tiles.
* Full suite: 254 passed, 2 skipped.
* Real drawings, batched (2 MiB batches, 16 MB tiles, overlays off): Mitra, SHIVSHANKAR, 03-2020 and updated are byte-identical to the archived v5.2 hashes, and verdicts are unchanged. 50–970 entities per batch were read in tiles.
* Peak working set, batched untiled → tiled: Mitra 248 → 247 MB, SHIVSHANKAR 207 → 217 MB, 03-2020 227 → 232 MB, updated 615 → 516 MB. Only the drawing with substantial geometry improves; the small ones are dominated by fixed costs.

Still whole-plate in memory: texts and legend-window entities of the batch (base drawing), the compact item records, plate-level zone/working-polygon unions, the placemark tree and the KML string of each plate. Streaming output is the next step.

### 1.75 GB drawing: pass A with tiled extraction

`large.probe(..., until="passA")` with `batched_combined=False, plate_store=True, tile_extraction=True` ran on `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf` under a 3 GB working-set and 20-minute guard. The guard did not fire.

* **Completed:** all 11 batches, 170.6 s in total. Index 84.1 s, global analysis 10.8 s, pass A 4.7–8.2 s per plate.
* **Process peak working set: 425 MB**, sampled private peak 784 MB. Untiled, the engine estimated 4.4–5.2 GB per plate, so pass A had never been attempted.
* Per plate, the base drawing was 9.9–25.9 MB of source (1,465–1,669 entities, 13–16 of 42 block definitions). Bulk of 127–138 MB per plate goes to 8–11 tiles of 16 MB.

Pass B and a full export of this drawing have **not** been run. Pass B still builds each plate's placemark tree and KML string in memory, and one tile document holds the largest 32 MB POLYLINE whole. No output of this drawing has been validated.

## Update — first complete export of the 1.75 GB drawing (2 December 2026, Claude Code)

Run: `pipeline.run(..., batched_mode="batched", batched_combined=False, plate_store=True, tile_extraction=True)`, overlays off. It ran under a 3 GB working-set / 75-minute guard as a detached process (`full_big.py` in the session scratchpad). The source drawing was only read.

Attempts, kept for the record:

1. Killed by the end of the Claude session after 4 of 11 plates (not by the guard).
2. Failed in plate 5E: `checks.roundtrip` took `envelope(union_all(parts))` of a symbol INSERT, and the GEOS overlay raised a `TopologyException` on nearly coincident segments. **Fixed** (`checks.parts_envelope`, no overlay). The same overlay-free bounds are now used in `source._dispose`.
3. Completed but failed conservation on plate 3: `34CE73F` is a closed 2-vertex LWPOLYLINE, extracted as a 3-point "ring" and dropped by the placemark builder. All KMZs were named `skeleton_*.kmz`, because the mine-name fallback used the global-analysis subset's file name. **Both fixed** (`util.entity_geoms` emits a ring only with ≥ 4 positions; the mine name falls back to `source_name`). Regression tests fail on the old code.
4. **Completed on the fixed code (`50df41a`).**

Attempt 4 results:

* **1,466 s** in total (index 71 s, global analysis 10 s, pass A about 65 s for 11 plates, pass B about 2 min per plate, merge about 2 s).
* **Peak working set 1,896 MB**, reached in the two-way checks (step 14) of plate 3, the Surface Plan with 62,182 placemarks. Between plates the working set levels off at about 1.0–1.3 GB. Per plate: reading tiles 50–65 s (peak about 650 MB in plate 1); KML writing +120–340 MB; the two-way checks are the largest step (+120–400 MB).
* 11 plate KMZs (6.4–8.7 MB each), Lease/Pillar shapefiles, traceability, QA report and manifest. Strict batches: no combined KMZ and no year shapefiles (reported).
* Source ledger PASS: 53,319 entities, each with exactly one disposition. The written-KMZ checks pass for all 11 plates (lease 52/52 vertices, max 0.67 mm). Conservation and round-trip pass ("geometry and coordinate checks: all passed").
* Verdict **RED**. All remaining RED items are source / review items, not tool failures: self-intersecting closed outlines in the drawing on 11 plates (three per plate, written as drawn), and the certification sentence detected as a plate ("4B") and then not converted (an open issue since the v5.2 review).
* Compared with attempt 3, only the Surface Plan KMZ changed (34CE73F is now drawn); the other 10 KMZs are byte-identical.

Not established: the georeferenced position has not been checked against an independent survey; Google Earth inspection has not been done; no approved reference output exists for this drawing. The run is complete and internally consistent, not survey-validated.

## Update — review follow-up of 2 December 2026 (`8bf5011`, `aa14ffd`)

The independent review of `344d086` (inspection folder `claude_followup_20261202`) confirmed the bounds fixes and the saved 1.75 GB outputs. It preserved that run under `preserved_big_run/` and reported two defects. Both are now fixed, and the low-memory path is usable from the CLI and the app.

**Plate-store cleanup on failure and cancellation.** `pass_b` now owns the classifier and its stores from tile extraction to the end of checks (`try/finally`). Single-pass `analyse()` closes them if classification raises. `Classifier.close()` is idempotent and returns files it could not remove. A `batch_work` folder that is still locked is recorded in `job.json` / `RUN_FAILED.md`. `tests/test_store_cleanup.py` covers cancellation and errors during tile loading, classification, checks and writing, the real cancel callback, `analyse()` and a locked file; 8 cases fail on `344d086`.

**Certificate text is not a plate title.** Title-block wording (`plate_title_exclude_re`: certificate, QP, PREPARED/CHECKED BY …) never names a plate. A frame "titled" only by such wording is a *sheet without a plan title*. It is listed in the report (🟡 review item), in the plate table and in `run_manifest.json` (`non_plan_sheets`), its entities are recorded as sheet content, and it is not a requested plate. A real plan plate that cannot be matched still fails 🔴 (fixture `bad_plate`). On the 1.75 GB drawing, 4B is "SURFACE GEOLOGICAL SECTION OF BHAREWA…", a cross-sections sheet with no plan view.

A first version of this fix (`8bf5011`) broke border detection: the outer border around 4A and 4B was recognised only because it held two titled sheets. Without 4B it became 4A's frame. `aa14ffd` counts every sheet-like rectangle for borders again. 4A has its own frame, and 4B is listed. Both layouts are fixtures in `tests/test_plate_titles.py`.

**Low-memory path in the CLI and app.** `tile_extraction` is on by default for batched mode, and `params.effective()` switches the plate store on with it. Opt-outs: `ibm-export` / `ibm-large-probe --no-tiles` (and `--tile-mb`), and new app options (mode, low-memory tiled reading, strict batches). Effective settings appear in the log, in the batched QA report ("Memory settings") and in `run_manifest.json`. Strict batches with year plates now report the file set **incomplete**, with the omitted combined KMZ / year shapefiles named (`statuses.files.omitted`). `tests/test_entry_points.py` runs `cli.py` as a subprocess (default, `--no-tiles`, `--strict-batches`, probe up to pass A), combined grouping with overlays, and the real `App`/`IBMDialog` converting and cancelling during tile reading.

Validation: the suite passes, 292 passed and 2 skipped. Mitra, SHIVSHANKAR, 03-2020 and updated are byte-identical to the v5.2 hashes in single, default batched and `--no-tiles` runs.

### 1.75 GB drawing in the default configuration (non-strict, overlays on, tiles): not yet within 4 GB

The grouped first batch holds the reference and the five year plates (911 MB of source).

* **Run 1:** used the wrong 4A frame (the regression above), so its outputs are not valid. It completed in 2,560 s with peak 3,862 MB, and produced a complete package: 11 plates, the combined KMZ, the year Working shapefiles and 13 overlays.
* **Run 2:** on the fixed code (concurrently with the test suite). Stopped by the 4 GB guard after 1,080 s, in the two-way checks of that grouped batch.

Batch 1 profile from run 2:

| Step | Working set |
|---|---|
| Reading 56 tiles | 1.33 GB |
| Classifying 6 plates | rises to 2.24 GB (about 150–300 MB per plate) |
| Writing 6 KMZs with overlays | 3.94 GB |
| Combined KMZ, then checks | above 4.0 GB |

The strict configuration (one plate per batch, overlays off) completed earlier at 1.9 GB.

Next memory work, from this profile:

1. Keep only one plate's placemark tree at a time; the checks need only a compact handle-to-folder index.
2. One geometry-cache budget shared by all plate stores (64 MB each today, counted in WKB bytes), trimmed after each plate's classification.
3. Stream the KML text and the two-way checks.
4. Draw overlays from decimated geometry.

Until this is done, a non-strict run of this drawing needs about 4 GB of working set. `--strict-batches` completes at 1.9 GB but omits the combined KMZ and the year shapefiles, and says so.

## Update — bounded output memory for batches of several plates (`181c736`, 2 December 2026)

Changes (deliverables byte-identical):

* A written plate keeps only its placemark index (handle, folder path; `features.placemark_index`), not its placemark tree. The tree holds the plate's whole geometry, and a batch of several plates used to keep every tree until its checks.
* All plate stores of a batch share one geometry cache. It is charged at an estimate of in-memory size (WKB ×2, pickled coordinate lists ×6), not per-store budgets of serialised bytes.
* The combined KMZ keeps every item's reference length and rebuilds shapes on demand in a bounded cache. The round-trip check bounds its reference geometry the same way. Rebuilding is deterministic, so the results are identical.

Measured:

* updated.dxf, non-strict batches with overlays: peak 643 → 488 MB. Default batched 516 → 409 MB. Single pass 840 → 712 MB.
* **1.75 GB drawing, default configuration** (non-strict grouping, overlays on, tiles), 4 GB guard: **completed** in 2,108 s (slowed by a concurrent test run), peak **2,559 MB**. Before these changes: stopped at 4.0 GB, or 3.86 GB with the wrong 4A frame.

Grouped batch 1 (reference and five year plates, 911 MB of source):

| Step | Before | After |
|---|---|---|
| Classifying 6 plates | +900 MB | +36 MB |
| Writing KMZs with overlays (peak) | 3.94 GB | 2.56 GB |
| Combined KMZ | 70 s, 3.49 GB | 14 s, no new peak |
| Two-way checks | 993 s, above 4 GB | 461 s, no new peak |

Result of that run:

* Complete: 11 of 11 plates, the combined all-year KMZ, year Working shapefiles for years I, III, IV and V, Lease/Pillar shapefiles and 13 overlays. All checks passed.
* Year II has no newly enclosed working area on plate 5B ("—" in the derived-area table), so no Year 2 file; it is reported as such.
* 4B is listed as a sheet without a plan title. The only RED items are the drawing's self-intersecting outlines.
* **All 11 plate KMZs are byte-identical to the independently preserved strict run.** Every KMZ passes its zip / `doc.kml` check.

Mitra, SHIVSHANKAR, 03-2020 and updated remain byte-identical to the v5.2 hashes in single and default batched runs. The suite passes (293 passed, 2 skipped).

Still whole-plate:

* Each plate's placemark tree, KML text and parsed read-back exist while that plate is written and checked. The peak is now set by writing the largest plates with overlays.
* A single entity is read whole inside its tile.

Not established:

* Survey positions have not been checked independently, and the outputs have not been inspected in Google Earth.

## Update — streamed KML writing and read-back checks (`6fb0f2c`, `29aba89`, 2 December 2026)

**Writing.** `KMLWriter.write_kmz_stream` writes the body piece by piece, with the same order, folder-emptiness rule and `pm_xml` calls as `document()`, to a temporary file beside the KMZ. It then streams header, styles and body into the archive member, framed and compressed exactly as `write_kmz` does it.

* The temporary file is always removed. A partial KMZ that the call created is removed on failure or cancellation.
* A cancellation inside a plate's write stops the job; it is no longer recorded as a plate failure.
* The write-only `pm["_ll"]` / `pm["_area_ha"]` are gone.

**Read-back.** `iter_kmz` / `KmzGeoms` stream the saved archive's `doc.kml` with `iterparse` and release finished placemarks; they read the file on disk, never the writer's records.

* `validate_kmz` runs in one pass. Style-dependent checks are evaluated after the pass, so they no longer rely on styles coming first. Duplicate polygons are detected by an outer-ring digest, with a second pass only to name their sources. The two text checks are a streamed byte search.
* `written_output` and the round-trip check read through the same stream.

**Tests.**

* `tests/test_kml_stream.py`: byte-identical KMZs (plates and combined) and identical writer side effects compared with `document()` + `write_kmz`. Read-back results identical to the previous whole-text implementations, kept in the test as the reference, on real and crafted files (duplicates, missing lease, UNMAPPED, wrong colours, label codes, invalid and thin polygons, missing styles, styles after placemarks). Reader memory stays below 2 MB for a 6 MB `doc.kml`.
* Cleanup: no temporary or partial files after cancellation, a placemark error or a failing archive write. A cancelled or failing run never moves `CURRENT.json` and leaves the last good output byte-identical, in single and tiled batched mode. A plate-level write error is isolated (🔴 plate failure, `complete: false`).
* `tests/test_year_status.py`: see below. The suite passes (315 passed, 2 skipped).

**Measurement.** Default configuration (`batched_mode="auto"`) with overlays. Every run was a fresh process with nothing else running, measured with `docs/benchmarks/profile_parts.py`.

| Drawing | Deliverables | Check results | Peak before → after |
|---|---|---|---|
| Mitra | 25/25 identical | identical | 368 → 383 MB (noise; overlays and whole-drawing read set it) |
| SHIVSHANKAR | 17/17 identical | identical | 322 → 304 MB |
| 03-2020 | 25/25 identical | identical | 345 → 345 MB |
| updated | 20/20 identical | identical | 807 → 747 MB |
| 1.75 GB drawing | 19/19 identical | identical | **2,500 → 2,292 MB**, 2,026 → 2,057 s |

Growth by component on the 1.75 GB drawing, baseline → after (largest single call):

| Component | Baseline | After | Note |
|---|---|---|---|
| Base drawing (ezdxf load) | +973 MB | +974 MB | grouped batch: reference + 5 year plates; base subset 117 MB of source (texts and legend windows) |
| Overlay pictures | +648 MB | +641 MB | matplotlib draws a whole plate; not changed here |
| Round-trip check | +604 MB | **+157 MB** | still 620 s: reprojects every output vertex in Python |
| KML writing (text + zip → stream) | +210 / +52 MB | **+75 MB** | the placemark tree itself (+81 MB) is built whole per plate |
| validate_kmz | +174 MB | **+20 MB** | |
| written_output | +151 MB | **+28 MB** | |
| Combined KMZ build | +94 MB | +111 MB | sets the run's peak (2,292 MB) |
| Tile reading (largest single tile) | +70 MB | +65 MB | the tile holding the 32.9 MB / 155,869-vertex POLYLINE |
| Classification | +30 MB | +18 MB | |

Still whole: the base drawing of a grouped batch, overlay pictures, each plate's placemark tree, the combined KMZ's matching, and a single huge entity inside its tile.

**Year shapefiles say why they are absent.** `statuses.files.year_shapefiles` (manifest, both modes) and the report's area table give each `Working_YearN` a status:

* `written`
* `no_working_lines`: nothing on the year's plate is classified as that year's working. A year missing from the year-colour index is named.
* `no_new_area`: the year's lines enclose no new area.
* `plate_not_exported`
* `not_produced_strict`

On the 1.75 GB drawing, Year II is `no_working_lines`. No line on any plate is classified as year-II working, and the year-colour index read from the drawing is "I = ACI 5, III = ACI 200, IV = ACI 3, V = ACI 230", with no year II. Possible year-II linework on plate 5B is among its unresolved lines. This is a drawing / review question, not an export failure.

**Open.**

* A run whose only problem is a plate-level write error is still published as the current result, marked incomplete (`complete: false`, 🔴). Whether such a run should move `CURRENT.json` is a publication-policy decision, not changed here.
* App smoke checks (beyond the automated `App`/`IBMDialog` tests) and an independent output review, including Google Earth and survey controls, remain before merging into `main`.
