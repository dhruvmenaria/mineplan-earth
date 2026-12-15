> **Current status — PC migration, 15 December 2026:** read [PROJECT_STATUS_20261215.md](PROJECT_STATUS_20261215.md) and [../NEW_PC_SETUP.md](../NEW_PC_SETUP.md). The chronology below is retained as historical evidence; later reviewed fixes supersede earlier holds. The latest 1.75 GB rerun is still incomplete.

# Integration status on 1 December 2026

> **Superseded opening.** The first paragraphs below describe 1 December 2026. Since then the integration branch was merged into main (`bae9801`) and pushed on 3 December 2026. The validation-report fixes are on branch `fix/validation-20261203` (last section). Read the updates from the bottom up for the current state.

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
* `no_recognised_working` (renamed from `no_working_lines` in `977632f`; `review: true`): no line on the year's plate was *recognised* as that year's working. A year missing from the year-colour index is named. The detail and a 🟡 review item say that the year's working may be drawn but not recognised, and that this does not show there is no working.
* `no_new_area` (`review: true`): the recognised lines enclose no new area. Same caveat.
* `plate_not_exported`
* `not_produced_strict`

On the 1.75 GB drawing, no Working_Year2 file is produced. No line was recognised as year-II working, and the year-colour index read from the drawing is "I = ACI 5, III = ACI 200, IV = ACI 3, V = ACI 230", with no year II. Possible year-II linework on plate 5B is among its unresolved lines. **This is unrecognised linework that needs review. It is not evidence that year II has no mining activity or no new area, and it is not an export failure.** The saved benchmark output predates these fields; see the smoke-check section below for the fresh run.

**Open (as of `29aba89`).** Publication of runs with a plate-level write error was decided in `977632f` (see below). App smoke checks and an independent output review were done on 2 December (see below).

## Update — publication rule for incomplete runs (`977632f`, 2 December 2026)

A run in which the tool failed to write a plate KMZ or the combined KMZ is an output-generation failure, not a finding about the drawing. It never replaces the last complete export: its files go to `jobs/<id>/output_INCOMPLETE/` with `INCOMPLETE.md`; `job.json` and `LATEST_ATTEMPT.json` say `incomplete`; `CURRENT.json` is not touched; the CLI exits 4 and prints `published: false` with the reason; the app says "INCOMPLETE — NOT published". Source / review RED findings (e.g. a plate the drawing cannot support) still publish. Tests: `test_plate_write_failure_never_replaces_the_last_complete_output` (single and tiled batched), `test_source_red_still_publishes`.

## Update — hands-on app smoke check, Google Earth and survey-control review (2 December 2026)

Record, with screenshots, scripts and outputs: `C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/inspection/claude_app_smoke_20261202/SMOKE_CHECK.md`. The app was the integration worktree's `app.py` run with the legacy venv interpreter and the dependencies folder on `PYTHONPATH`; the launcher's first-run `pip install` was not exercised. The source drawings were only read (size and modification time unchanged).

| Run | Drawing, settings | What was done | Result |
|---|---|---|---|
| A | `updated.dxf` (51.6 MB), Auto → single pass, overlays, tiles on, strict off | full conversion | RED (drawing findings), 10 plate KMZ + combined + 8 shapefile zips, 68.7 s; published; 20 deliverables identical to the v5.2 single-pass hashes |
| B | same, Batched | Cancel in batch 1 pass B | cancelled; `partial_output_DO_NOT_USE` holds only its README; no `batch_work`, store or temp file; CURRENT and all 63 files of Run A unchanged |
| C | same, Auto | Cancel while plate KMZs were being written | cancelled while "writing the KMZ of plate 10"; the 4 finished KMZs kept (valid ZIPs) under `partial_output_DO_NOT_USE`; no `.body.tmp`; Run A unchanged |
| D | 1.75 GB drawing, Auto → batched, tiles | Cancel during tile extraction (dialog's own Cancel button) | cancelled while "batch 1 pass B: reading the bulk in tiles"; `batch_work` (123 MB subset, stores, index) removed; no CURRENT created; app responsive |
| E | `updated.dxf`, Auto, final code | full conversion | published; 60/61 files byte-identical to Run A (only `QA_REPORT.md` timings differ); year-status fields present in manifest, `job.json`, `CURRENT.json` |
| G | `updated.dxf`, Auto | IBM window closed 4 s into the run | run published; the main window showed the result and re-enabled its buttons |
| H | `updated.dxf`, Auto | reopened, started, Cancel run | cancelled during Step 1 (~10 s: no cancel point inside the DXF read); window named the unchanged current result (G) |
| F | 1.75 GB drawing, CLI `ibm-export`, defaults with overlays, `5cf4065` | full conversion | RED, published, 2,010 s; 19/19 deliverables byte-identical to the saved streamed benchmark; manifest / `job.json` / `CURRENT.json` give **Working_Year2 `no_recognised_working`, `review: true`** with the "may be drawn but not recognised … does not show that there is no year II working" detail; Working_Year1, 3, 4, 5 written |
| F2 | same as F, `93c10b4` (merged-report fix below), run alone | full conversion | RED, published, 2,112 s; 19/19 deliverables byte-identical again. The merged `QA_REPORT.md` now has the year table, with Working_Year2 "NOT PRODUCED — year working not recognised: review required". The Year II item is in the QP list right after the 🔴 items, and Job status answer 1 names it. Process peak 2,583 MB vs 2,283 MB in F (benchmark 2,292 MB); the difference is in batch 1 pass B, whose code is identical in F and F2, so it is run-to-run variation (not investigated) |
| I | 1.75 GB drawing **through the app's IBM window**, defaults, `525c121` | full conversion | RED, published, 1,926 s, peak 2,470 MB; 19/19 deliverables byte-identical. The window showed "Year shapefiles not produced …: Working_Year2 (plate 5B): NOT PRODUCED — year working not recognised: review required", put the Year II issue right after the 12 🔴 items, and ended "… first 30 of 2633 items (🔴 first); the full list is in DWG_CORRECTIONS.md". The app stayed responsive and left no process after it was closed |

**Fixed after run F: batched runs did not flag Year II in the main report.** The merged `QA_REPORT.md` showed only the first 200 of 2,633 QP items, 🔴 first, which cut the 🟡 Year II item, and it had no year-shapefile table; the item was only in the manifest, batch 1's report and `DWG_CORRECTIONS.md`. The merged report now has an uncapped "Year shapefiles (Working_YearN)" section (status, plate, area, why). Year review items come right after the 🔴 items, and Job status answer 1 names the year files that need review. Test: `test_batched_report_flags_unrecognised_year_working`.

**Fixed after that: the IBM window had the same gap.** After a conversion it showed "N shapefile zips" and the first 30 issues, 🔴 first, with no word about a missing year file. It now shows a "Year shapefiles not produced" line for each missing year file, worded as in the reports. It lists year review items right after the 🔴 items and says when the list is cut. `ibm_engine/report.py` now holds the shared labels and sort order (`YEAR_STATUS_LABEL`, `issue_order`). Test: `test_ibm_window_says_why_a_year_file_is_missing`.

Cancel latency: Cancel is honoured between steps, tiles, plates and every 2,000 placemarks, not inside ezdxf's reader. A cancel during a whole-file read waits for the read (≈10 s for updated.dxf in single pass; ≈80–105 s for a grouped batch's base drawing of the 1.75 GB drawing). Not changed.

Fixed during the check:

* **The job did not say where a cancel stopped.** In batched mode `stopped_while` was only "batch N pass B (classify, build, write, check)", in single pass "reading the drawing" for steps 1–9. Now pass B records its sub-stage (reading the base drawing / reading the bulk in tiles / classifying / writing the KMZ of plate …) and single pass records the current "Step N" line. Test: `test_cancel_names_the_stage_and_keeps_the_last_complete_output` (single and tiled; cancel during extraction/classification and inside a plate's KMZ stream; checks stage name, no temp/partial file, valid partial KMZs, CURRENT and the last output byte-identical).
* **The IBM window kept showing the previous run's result after a cancel or failure**, and only the main window had a Cancel button. The window now has **Cancel run**, says "Converting …" when a run starts, and after a cancel or failure reports it from the engine's own records (status, stopped while, job folder, and that the current result is unchanged). Tests in `tests/test_entry_points.py`.
* **The options row overflowed** (the "Strict batches" check box was cut off at the default width): two rows now. **A second click on the IBM button opened a second IBM window** behind the main one; it now brings back the existing window, which stays above the main window. Tests in `tests/test_entry_points.py`.
* **Closing the IBM window during a run hung the app afterwards** (found in code review, reproduced by a test): the run's result callback hit the destroyed window, the `TclError` escaped `App._poll` before it rescheduled itself, and the app stayed on "Working..." for every later operation. `_poll` now always reschedules and logs a failing callback; the IBM window's callbacks update only widgets that still exist (the main window's status and report still show the result). Test: `test_closing_the_ibm_window_during_a_run_keeps_the_app_working`.

Checked, not changed:

* Memory after a cancel: the app process kept about 1.6 GB private after Run D. In a probe on `updated.dxf`, no engine / ezdxf / shapely object survives a cancel, and a full run after the cancel peaked at 785 MB against 789 MB in a fresh process, so the retained memory is allocator-held and reused, not leaked. Not repeated on the 1.75 GB drawing.
* Two `%TEMP%\mineplan-plates-*` folders found earlier came from running the new cleanup tests against the pre-fix code on purpose (11:37); no current path leaves one.

**Google Earth Pro** (copies of the Run A KMZs; imagery dated 17 Dec 2023): the SURFACE PLAN and combined KMZs load with their folders, styles and per-placemark source handles (e.g. lease polygon "DXF handle 711DD, POLYLINE"); unresolved geometry is kept and labelled with the competing meanings. The 4 ha lease lies on a rocky ridge beside a larger excavated area; the drawn road's northern branch follows a track visible in the imagery. Some drawn existing pits (e.g. PIT-4) have no clear counterpart in the 2023 imagery. This is a qualitative check only.

**Survey controls.** No independent survey controls are available for ML 130/2008. The only controls are the 4 lease-pillar coordinates printed on the drawing, which the engine itself uses to georeference. An independent read of all 11 KMZs (plain zip/XML + pyproj, no engine code) finds each pillar placemark ≤ 0.001 m from its printed DMS, lease corners 0.026–0.062 m from the pillars (report: RMS 0.048 m, max 0.062 m), identical lease polygon and pillars in every KMZ, and a geodesic lease area of 4.002 ha against the declared 4.00 ha. **This shows agreement with the drawing's own coordinates, not survey accuracy; geographic accuracy remains unmeasured.**

**State after the smoke check (3 December 2026, `525c121` + this record).** Full suite: 327 passed, 2 skipped. The release-readiness items pass: real drawings were converted through the app (updated.dxf; the 1.75 GB drawing in run I); cancels during extraction and writing keep the last complete output; output-generation failures never replace CURRENT.json; Year II stays a review item ("not recognised", never "no working"); fresh reports carry the year-status fields; Google Earth and the pillar controls were checked. Nothing is merged into main or pushed. Still open, and not blockers found by this check:

* cancel waits for an ezdxf whole-file read to end (≈10 s small drawing, ≈80–105 s per base-drawing read of the 1.75 GB drawing);
* geographic accuracy is unmeasured (no independent controls); the Google Earth check is qualitative;
* the launcher's first-run environment creation (`pip install`) was not exercised;
* QP review is still required: Year II working on plate 5B, 2,633 flagged items, and coordinate C1, which is printed beside two pillar letters (A and X);
* the 1.75 GB drawing needs about 2.6 GB of memory (peaks 2.28–2.58 GB between runs); no further memory work was done, as asked.

## Update — fixes for the full validation report of 3 December 2026 (branch `fix/validation-20261203`)

Report: `inspection/full_validation_20261203/MinePlan_Earth_Full_Validation_Report.md` (its failing outputs are kept there as evidence). Record of these fixes, with scripts and outputs: `inspection/claude_validation_fixes_20261203/`. One fix per commit, failing regression first, on top of main `bae9801`; nothing merged or pushed. Survey drawings were only read.

| Finding | Commit | Fix | Verified on |
|---|---|---|---|
| F1 environment plate read as "other" | `f95ffef` | explicit misspellings (ENVIROMENT, ENVIORNMENT, ENVIRNOMENT) read as ENVIRONMENT, logged; pre-flight shows each plate's kind, basis, margin and region | Mitra: other / 12 m → environment / 600 m; 246 entities moved from sheet to map, none lost |
| F2 grouped export differed from the normal export | `b1c9ddb` | `grouped_context.WholeDrawing` takes crops, duplicates, shared features, outer outline and cross-part evidence once over every part before any part is converted | Mitra: 0 differences in a strict comparison (folder path, name, all metadata, exact coordinates, resolved style); government package 7/7 files identical; 19.9 s vs 13.5 s (old grouped) and 11.7 s (normal) |
| F3 verifier reported grouped packaging as thousands of changes | `6ee41f7` | only the exact CORE/BULK-#### wrapper level (checked against the manifest) is set aside; every finding names its kind | Mitra: old grouped export shows geometry 6, categories 174, presence 1 (the real F2 changes); fixed grouped export = normal export |
| F4 golden comparison ignored holes | `d168493` | whole geometries (holes, multipart) by boundary Hausdorff distance; hole/part count differences are errors with a named kind | validator's probe: 100 % → 0 % ("missing hole: approved 1, output 0") |
| F5 pre-flight refused the 1,670 MiB drawing | `b89e17b` | pre-flight uses the conversion's mode rule and options; a batched pre-flight runs the export's index, global analysis, batches, pass A and per-batch classification, then the drafting checks; no KMZ | see below |
| F8 pre-flight wrote beside the source | `b89e17b` | each check writes `<output root>/preflight/<id>/` (corrections list + `PREFLIGHT.json`); earlier checks kept; cancel/failure records where it stopped | tests with a read-only source, repeated runs and cancellation; app window test |
| whole-drawing items counted per batch (found while fixing F5) | `2903183` | layer-0 counts, pillar/index blocks and financial-year text come from every batch's facts and are listed once, first in the corrections list, in the batched pre-flight and the batched export; strict batches say that year plates in different batches were not compared | synthetic plan: batched issues = single-pass issues; the 1.75 GB export of run F2 had listed "features are not on named layers" 4 times with batch-local counts (582/707, 166/196, 43/73, 574/604) |
| F6 review form hidden at 1000×520 / F7 export actions hidden at 1320×900 | `68f1ee7` | `ui_layout.py`: sizes at 96 dpi scaled with the display and kept on screen; footers/forms packed before expanding areas; action rows wrap instead of clipping; the review table scrolls | screenshots `f67_screenshots/` at default and minimum sizes (1920×1080, 100 %); layout tests at default and minimum size |

**1.75 GB drawing, pre-flight, run alone** (`f5_big_preflight.py`; guard 4 GB / 90 min; defaults: auto → batched, tiles on, non-strict; code `b89e17b`):

* completed in **845 s**, peak working set **1,448 MB** (sampled; engine counter 1,456 MB), 6 batches, 2,612 items (no 🔴), source size and modification time unchanged. For comparison the full export (run F2) took 2,112 s with a 2,583 MB peak.
* the list matches the export's except for output checks a pre-flight never runs (12 🔴 "closed outline is invalid in the drawing itself — written as drawn", derived year areas, shapefile checks). Its corrections file lacked the four whole-drawing items (they were in the item list); `2903183` adds them. **Rerun on `68f1ee7`** (includes `2903183`): completed in 900 s, peak 1,454 MB sampled (engine 1,480 MB), 6 batches, 2,612 items, no 🔴, source unchanged; the corrections file opens with the whole-drawing section — "7556 of 9445 map entities are on layer 0" (listed once), pillars are loose texts, index is loose entities, no financial years on the plates.
* **cancelled** after 300 s: stopped at 308 s while "batch 1 checks: reading the bulk in tiles"; `batch_work` removed; status `cancelled` in `PREFLIGHT.json`; the completed check's folder kept.

Full suite after these fixes (`68f1ee7`, run alone): **394 passed, 2 skipped** (the ML242 drawing and the golden corpus are not on this machine) in 555 s.

Still open:

* a pre-flight (single-pass or batched) lists drafting and classification items only; output checks (written KMZ, shapefiles, derived areas) exist only after a conversion. Since `3094c29` it says so wherever its result is shown (see below);
* bulk objects that stay unread after the first grouped reading are flagged for review; cross-part classification evidence carries each record's primary reading only (F2 limits, documented in README);
* layout checks ran at 100 % scaling on this 1920×1080 display; other scalings are covered by the `fit_window` unit test, not by a screenshot on a scaled display;
* cancellable reads and progress were not changed in this round: a cancel that arrives during one whole-file read takes effect when that read ends (the cancel above landed during tiled reading and stopped 8 s after the request);
* coverage is not accuracy: geographic accuracy remains unmeasured, and QP review is still required.

## Update — independent review of the fix branch (3 December 2026)

Commit hashes: before pushing, the commits of this branch were rewritten without a co-author line (files, authors and dates unchanged), so their hashes changed. This document names the pushed hashes. The review, the evidence logs and some evidence file names (for example `independent_probes_rerun_c81d585.log`) name the earlier ones; `inspection/claude_validation_fixes_20261203/commit_map_before_push.txt` maps each earlier hash to its pushed one (`c81d585` → `05d8f3a`, `4ab6e19` → `19c9090`, …).

Review: `inspection/claude_validation_fixes_20261203/INDEPENDENT_REVIEW.md` (tip `05d8f3a`: suite 394 passed / 2 skipped; F1, F2 and the screenshots confirmed; two follow-ups and a scope request). Its probe outputs are kept as reviewed in `independent_probes_as_reviewed/`. Rerunning `independent_review_probes.py` on `05d8f3a` reproduced both follow-ups (`independent_probes_rerun_c81d585.log`). One fix per commit, failing regressions first:

| Review item | Commit | Fix | Verified on |
|---|---|---|---|
| F4 follow-up: parts that swap roles (a hole and a separate closed line) scored 100 % though the filled area grew 50 % | `d8f6cce` | parts are compared one for one, by kind; a polygon pairs only if its outer ring, its number of holes and each of its holes are within the tolerance (one-for-one pairing by augmenting paths, so near-duplicate parts cannot block it); a different count per kind is a "parts" error; each error names every difference (missing / added / changed hole, outline, line, point); among equally near output placemarks one that matches part for part is preferred | the review's probe: 100 % → 0 %, "changed hole; line", 30 m; new regressions (hole moved to another part, polygon written as a closed line, polygon and line swapping roles) fail on `05d8f3a`; a real 4,290-placemark export compared with itself: 100 %, 15 s as before (it also exposed a degenerate one-point ring, now handled) |
| F3 follow-up: a present but unusable `manifest.json` was ignored and the part folders set aside (PASS); string part rows raised `AttributeError` | `eddbe5a` | a manifest beside the file must name this file and list exactly the part folders, in order, with well-formed rows (a skipped part has no file but a reason); otherwise the folders are kept, the packaging report gives the problem and a "packaging" review item carries it. Without a manifest the level is still set aside, described as a heuristic, not confirmed by a manifest | the review's three probes now report "not valid JSON", "for 'something_else.kmz'", "part 1 is a str"; ten bad-manifest regressions; saved real Mitra comparison rerun (`f3_verify_check_after_review.json`): the pre-F2 grouped export still shows geometry 6, categories 174, presence 1, the fixed one matches the normal export, both confirmed by their real manifests |
| Pre-flight scope not visible: 0 🔴 in the 1.75 GB pre-flight vs 12 invalid outlines in the export | `3094c29` | `PREFLIGHT_CHECKS` lists the checks run and those deferred to export; shown in the result and `PREFLIGHT.json` (`checks`), at the top of the corrections list (both modes), in the CLI and in the IBM window: "zero 🔴 items here are not clearance for export" | tests of the result, record and list in both modes, the CLI and the window |

The 15-minute 1.75 GB pre-flight was not rerun for `3094c29`: it changes only what is written around the same items.

Full suite after these fixes (`3094c29`, run alone): **417 passed, 2 skipped** (the same two: ML242 drawing and golden corpus) in 563 s (`full_suite_after_review_fixes.log`). Still open as listed above: cancellable whole-file reads, geographic accuracy (unmeasured), QP review.

## Update — cancellable reads and accuracy against independent references (3 December 2026, on main `646b5e3`)

Work in the `mineplan-earth` folder, committed on branch `feat/cancellable-reads-reference-accuracy` (from main `646b5e3`), not merged or pushed. Evidence: `inspection/cancellable_reads_20261203/` (scripts and logs) and `inspection/reference_accuracy_20261203/`. Survey drawings were only read.

### Cancellable reads (`dxf_read.py`)

A cancel used to wait for a whole `ezdxf.readfile` call. ezdxf reads in two stages of about equal length: reading the text into tags, then building entities. `dxf_read.readfile` and `recover_readfile` read the same document, but check the cancel before every 1 MiB of the file and after every 2,000 entities built. They also report progress at most every 5 s. About 3 % slower (Contour.dxf: 4.62 s against 4.47 s). A cancel is marked (`dxf_read.is_cancel`), so callers re-raise it instead of trying ezdxf's recovery read. Wired into:

* the engine's single pass (`source.Drawing.read`, also its 1 MiB hash loop and recovery fallback);
* the batched tiles (`large.extract_tiles`, plus a check every 200 entities while a tile is disposed and a progress line every 15 s);
* the legacy converter (`cad_to_gis._load_dxf_document`, used for scanning and export);
* plan detection, legend learning, the grouped export and the app's plan analysis.

`tests/test_cancellable_reads.py` (9 tests) covers these cases:

* a cancel requested the moment a read starts stops the engine pre-flight (single and batched) and the converter before ezdxf finishes the read;
* a cancel starts no recovery read;
* the reader reads what ezdxf reads;
* it stops in either stage;
* ezdxf's own reader is unaffected;
* a damaged file still goes to recovery.

The four caller tests failed before the wiring.

Delay between the cancel request and the stop. Before = the rest of the `ezdxf.readfile` call (median of 3 reads); after = measured (`medium_read_cancel.py`):

| Drawing | Read | Cancel at 25 % / 50 % / 75 % — before | after |
|---|---|---|---|
| Contour.dxf, 26.8 MB | 5.07 s | 3.80 / 2.53 / 1.27 s | 0.142 / 0.027 / 0.013 s |
| Ram Karan fadak_cleaned.dxf, 16.7 MB | 3.11 s | 2.33 / 1.55 / 0.78 s | 0.063 / 0.053 / 0.015 s |
| mitra mine.dxf, 11.0 MB | 1.72 s | 1.29 / 0.86 / 0.43 s | 0.067 / 0.002 / 0.030 s |

The 1.75 GB drawing, batched pre-flight with defaults, run alone. "Before" is the code at `646b5e3` in a temporary worktree. "Noticed" is the first cancel check after the request. "Ended" is when the pre-flight returned, including closing the plate store and removing `batch_work`:

| Cancel at | Stage | Before: noticed / ended | After: noticed / ended |
|---|---|---|---|
| 95 s | batch 1 pass A, reading its 117 MB batch file | +14.3 s / 111.3 s | **+0.04 s** / 96.8 s |
| 300 s | batch 1 checks, reading 16 MB tiles (about 6 s each) | — / 302.4 s (this time the request landed near a tile boundary; the earlier baseline stopped at 308 s) | **+0.10 s** / 301.8 s (1.7 s of it clean-up after the cancel was noticed) |

Every run ended with status `cancelled`, `batch_work` removed and the source unchanged. At 95 s the notice and end times come from separate runs with the same settings (`notice_*.log`, `before_/after_cancel_at_*.log`); at 300 s both new-code figures come from one run. About 1.7–2 s of every end time is clean-up, which a cancel cannot shorten.

### Accuracy against independent references (`reference_accuracy.py`, `cli.py accuracy …`)

It reads a **delivered** export: an engine job's `output` folder (`traceability.csv`, KMZs, `run_manifest.json`) or a legacy KML/KMZ. It never reads or changes the drawing, and never makes up a reference.

* **Classification.** `class-sample` draws a blind sample, stratified by the tool's category and in random order. The labels CSV shows the drawing, plate, handle, entity type and layer, never the tool's category or confidence. The tool's answers stay in a private manifest. `class-score` then reports:
  * accuracy weighted back to the export, with a conservative 95 % interval;
  * per-category precision (Wilson 95 % interval) and estimated recall;
  * abstentions, a confusion table and accuracy by the tool's own confidence.

  Unsigned rows are not scored and `UNSURE` is never truth. Changed identity columns are refused. `--predictions` re-scores a later output of the same drawing (same input SHA-256) on the same labels.
* **Coordinates.** `coord-template` writes an empty checkpoint CSV with instructions. `coord-score` finds each checkpoint by its source handle (never the nearest feature), as a point, a given vertex, or a nearest vertex that is refused when ambiguous. It reports:
  * per-point east, north and horizontal error;
  * RMSE, bias, median and maximum for all points, away from controls and at controls;
  * the NSSDA 95 % figure from 20 points.

  A checkpoint within 5 cm of a coordinate printed on the drawing is listed as not independent and left out of every statistic. A tolerance applies only with a named approver.
* `tests/test_reference_accuracy.py`: synthetic exports and references, every expected figure worked out by hand.

**Run on what exists: nothing could be measured.**

* No signed classification labels exist: the 30-object legacy Mitra sample (`full_validation_20261203/legacy/reference_sample.labels.csv`) is still blank. Blind engine samples are now ready to label in `inspection/reference_accuracy_20261203/`: Mitra 274 objects, `updated.dxf` 277, BHAREWA 305 (150 requested; at least 3 for each of the 67–70 categories). Each has a labels CSV and instructions for the reviewer, and a private manifest. Scored now, each reports `awaiting_independent_reference_labels`. **Superseded** (see the next section): these samples also hold objects the export left out; do not label them.
* No independent coordinate checkpoints exist. The engine's control fit and leave-one-out checks use the coordinates printed on the drawing (Mitra: RMS 0.083 m, worst check point 0.185 m). They show the drawing agrees with itself, not that it is right on the ground. `coord-score` on the three exports reports `no_independent_checkpoints`; it found the printed coordinates (Mitra 9, updated 4, BHAREWA 21; BHAREWA's 1.75 GB export read in 12 s). Guard check: Mitra's nine printed values, given as if they were checkpoints, were all refused as not independent. Their distances to the delivered lease vertices (0.031–0.154 m) equal the QA report's control residuals (0.031–0.153 m), so the reader finds the right vertices.
* `Desktop/17-11/FINAL KMZ/*.kmz` are **not** an independent reference. Their descriptions are an earlier version of this engine's ("Resolved by cascade step", "Legend match confidence", source handles). Their SURFACE PLAN lease is POLYLINE handle 711DD, plate 3, 4.0020 ha: the lease of `updated.dxf` in the current export. They can show a regression against an earlier output, not accuracy.

Needed to measure accuracy:

1. a qualified reviewer fills and signs a blind labels CSV from the source drawing and its legend, without the KMZ;
2. field-surveyed checkpoints (DGPS / RTK / total station) at identifiable drawing objects, preferably away from the lease pillars, with method and verifier. Coordinates copied from the drawing, the KMZ, imagery or a lease deed that prints the same values do not count;
3. a tolerance approved by the reviewer, if a pass/fail statement is wanted.

Full suite with these changes (run alone): **440 passed, 2 skipped** (the same two: ML242 drawing and golden corpus) in 571 s (`inspection/reference_accuracy_20261203/full_suite.log`). Still open: geographic and classification accuracy (unmeasured until the references above exist), QP review.

## Update — review of the cancellable reads and reference accuracy (3 December 2026)

An independent review of branch tip `32ed4ff` (`inspection/reference_accuracy_20261203/INDEPENDENT_REVIEW.md`) found five measurement faults (A1–A5) and asked for the cancellation claims to be scoped. Each fix has its own commit on the same branch, with tests that fail on the commit before it: `a36da5b` (A1), `19c6174` (A2), `72c9716` (A3), `3e9862f` (A4), `40306dd` (A5) and `f2a517f` (reads). Not merged or pushed. Evidence: `inspection/reference_accuracy_fixes_20261203/`. The reviewer's probe script was rerun before and after the fixes (`before_fixes_probes.log`, `after_fixes_probes.log`).

| Finding | Before (review probe) | After |
|---|---|---|
| A1: the classification frame included rows the export left out | Mitra frame 4,789 rows, 1,283 of them SHEET | frame = objects found in the delivered KMZs (Mitra 3,474); left-out objects are a separate population (`--population not-exported`) |
| A2: weighted precision with an unweighted interval | 99.0 % with interval 1.6–37.7 % | interval for the stratified design, withheld (with the reason) when one sample stands for many objects; 400-trial coverage test |
| A3: repeated observations counted as independent checkpoints | 20 rows of one point: `measured_on_20_independent_points`, NSSDA 2.448 m | `measured_on_1_independent_sites`, NSSDA not computed; all 20 rows kept with their site |
| A4: non-finite coordinates accepted | easting `nan`: scored, RMSE NaN, non-standard JSON | row refused ("not finite"), `no_independent_checkpoints`; reports are standard JSON |
| A5: partial labels reported as whole-export accuracy | 90 of 100 labelled: 100 % | "not measured"; bounds 90–100 %, and 100 % on answered objects, marked as conditional |

* **A1.** A row counts as delivered only if its handle is in a delivered placemark. A pillar letter counts as delivered if its pillar placemark exists. The partition is in the sample manifest. Left out on purpose: Mitra 1,314 rows (SHEET 1,283, EXCLUDED 28, OUTSIDE 3); `updated.dxf` 1,742 of 4,085 (SHEET 1,704, NO_EXTENT 19, EXCLUDED 11, OUTSIDE 8); BHAREWA 40,141 of 53,319 (OUTSIDE 31,026, SHEET 9,090, EXCLUDED 15, NO_EXTENT 10). The superseded samples held 46 of 274, 72 of 277 and 119 of 305 objects that were never delivered. **Engine finding, not changed here:** Mitra's traceability records the pillar letter "X" (TEXT 108FE, plate "PROPOSED FIFTH YEAR WORKING PLAN & SECTION") as carried by a pillar placemark, but that plate's pillar placemarks are A–I. The row is reported as `recorded_exported_not_found` and left out of the sample. (Fixed afterwards: see "Pillar letters recorded as carried" below.)
* **A2.** Per-category precision and recall, accuracy by confidence, precision among assigned objects and abstention use a linearised (Taylor) stratified variance with finite-population correction, then a Wilson interval at the effective sample size.
* **A3.** Observations of the same delivered vertex (under one handle or several), or surveyed within 0.5 m of each other, are one site. A site counts once in every statistic, with the mean of its errors. The NSSDA minimum (20) and the tolerance count sites.
* **A4.** Rejected: eastings and northings that are not finite numbers, latitudes and longitudes that are not finite or out of range, and a negative or non-finite `precision_m`. A tolerance must be positive and finite. An output geometry with a non-finite coordinate is refused whole for its handle, so that no vertex is renumbered. A report with a non-finite value is refused before any file is written.
* **A5.** Accuracy for the whole export is given only when every sampled object of every category has a signed, decided label. UNSURE, blank and unsigned rows are listed and counted per category. An object the tool left UNRESOLVED is never right, whatever its label. A sample must now take at least one object of every category.
* **Reads.** Not a time limit. One entity is always built whole, so a very large one delays the next check. A cancel during ezdxf's final set-up (about 8 % of a read) is raised when the set-up ends. The delays measured above hold for those drawings only. The per-entity hook needs ezdxf's loader internals. It is installed only if they match (`dxf_read.ENTITY_CHECKS`, true for the pinned 1.4 series); otherwise a warning is given and only the chunk checks remain. New tests cover a cancel during the final set-up, a 50,000-vertex polyline built whole before the cancel is noticed, and a read held and cancelled in one thread while reads in another thread run unchanged. `ibm_engine/LARGE_FILES.md` says the same.
* Tests at `32ed4ff` and now: `test_reference_accuracy.py` 14 → 30, `test_cancellable_reads.py` 9 → 13.

New blind samples, delivered objects only, same settings (150 requested, at least 3 per category, seed 17), in `inspection/reference_accuracy_fixes_20261203/samples_v2/`:

| Drawing | Delivered objects | Categories | Sample |
|---|---|---|---|
| mitra mine.dxf | 3,474 | 67 | 263 |
| updated.dxf | 2,343 | 66 | 250 |
| BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf | 13,178 | 63 | 279 |

Give the reviewer `*_exported_labels_v2.labels.csv` and `.INSTRUCTIONS.txt` and keep the `.json` private. Scored now, each reports `awaiting_independent_reference_labels` with no accuracy figure. The original samples stay in `inspection/reference_accuracy_20261203/` as historical, marked superseded.

**Still unmeasured.** No signed reference labels and no field checkpoints exist, so the export's classification and geographic accuracy remain unmeasured. Blank or insufficient references give no whole-export figure (tests: unlabelled sample, partial labels, UNSURE rows, no independent checkpoints, repeated sites).

Full suite at `f2a517f` (run alone): **460 passed, 2 skipped** in 603 s (`inspection/reference_accuracy_fixes_20261203/full_suite_after_fixes.log`; 440 at `32ed4ff`, plus the 20 new tests). Still open: geographic and classification accuracy (unmeasured until the references exist), the engine's pillar "X" traceability record (A1 above; fixed in the next update), QP review.

## Update — pillar letters recorded as carried by a pillar placemark (3 December 2026)

The follow-up review (`inspection/reference_accuracy_followup_review_20261203/REVIEW_RESULT.md`) confirmed the A1 finding. Mitra's text "X" (`108FE`, plate 5E) was recorded as "pillar letter — carried by the pillar placemark", but that plate's pillar placemarks are A–I. Before, every single letter within 15 m of a lease corner was recorded that way. Fixed in `549baa8` (letters) and `352388d` (points on lease corners). Evidence: `inspection/pillar_letter_fix_20261203/` (README, source-context script and renderings, reruns, before/after comparison). Not merged or pushed.

**What "X" is.** It is not a pillar letter. It stands beside lease corner 8, which is lettered H, and it differs from the pillar letters A–I: layer 0 in ACI 7 at height 3 and z 0, in the plain Standard font, where they are ACI 1 at height 5 and z 566.1, in Times New Roman. It lies 0.23 m from a vertex of the proposed fencing (`1413E`). No other "X" or "X'" is in the drawing, and no section line ends there. Its meaning cannot be read from the drawing, so it is kept for review: `UNRESOLVED (label)`, LOW, delivered in the UNRESOLVED-PRESERVED folder under layer "0", with decision case 12. No pillar was invented, and the single-letter section-end pattern was not applied without a partner.

**Rampal**, the second real drawing, had the same fault:

* Corner letters E and F (20 texts) were recorded as carried. No pillar placemark is named E or F there: the pillars are named after their printed coordinates, and letters and coordinates do not pair up (the existing 🔴). They are now `— (no pillar placemark)`. The reason names the placemark at that corner ("L" at F), and each has decision case 3.
* "E" (`1A6919`, plate 4) beside corner A is the end of section E–E′. It is drawn in the style of that plate's section labels, and its partner "E′" (`1A6920`) is on the same plate. It is now a SECTION LINE label, as its partner is.

The rule, in `classify_labels`, for a single letter within 15 m of a lease corner:

| The letter is | Recorded as |
|---|---|
| that corner's letter, and a pillar placemark of that name is written | carried (`carried_by`) |
| that corner's letter, but no placemark of that name is written | `PILLARTXT`, folder `— (no pillar placemark)` |
| not that corner's letter, with its primed partner (same layer and height) on the plate | read by the ordinary label rules, with the reason |
| not that corner's letter, with no partner | `UNRESOLVED (label)`, LOW, kept for review |

**Count reconciliation.** Each plate's KMZ record now lists the pillar placemarks written in it, and the batched summary keeps the list. The completeness check (`checks.conservation`) compares the two. A letter recorded as carried by a pillar that the plate does not write is a lost text, and the plate fails. Each plate reports `pillar_letters` (carried, no placemark, claimed but not written).

Real reruns compared with the engine at `42c6baa`, same source bytes:

| | Mitra | Rampal |
|---|---|---|
| Rows that change | 1 of 4,789 | 21 of 4,737 |
| Placemarks | +1 (X delivered for review) | +1 (E as a section label) |
| `recorded_exported_not_found` | 1 → 0 | 21 → 0 |
| Completeness check | passed on every plate; 0 claimed but not written | passed on every plate; 0 claimed but not written, 20 with no placemark |

Every other row is unchanged. Compared with the 3 December export itself, Mitra also differs on ENVIROMENT PLAN (246 more objects converted), which comes from the misspelt-title fix `f95ffef`, not from this one. The blind samples in `samples_v2` were drawn from the 3 December exports, so a new export needs its own sample.

**Points on lease corners** (`PILLARPT`, not drawn) made the same claim: every POINT within 0.5 m of a corner was "carried by the pillar placemark". It is now carried only when a written pillar placemark stands at that corner. Placemarks are written at the printed coordinates, and each belongs to its nearest corner on the plate, within the pillar-letter distance. The reason names that placemark. Without one, the point gets folder `— (no pillar placemark)` and decision case 3. The completeness check counts a point carried by an unwritten pillar as lost and reports `pillar_points` per plate. No real export has such points (Mitra and Rampal reruns unchanged: 0 rows differ).

Tests: `tests/test_ibm_pillar_letters.py`, 6 new tests. Each fails on the code before its fix and passes now:

* a stray letter;
* a letter with its primed partner, and the same letter without one;
* a corner whose pillar placemark is absent, with its count reconciliation;
* the completeness check refusing a letter whose pillar is not written;
* a point on a corner with and without a placemark there;
* the completeness check refusing such a point.

Engine and accuracy suites after the letter fix: 166 passed, 2 skipped. Full suite with both fixes (run alone): **466 passed, 2 skipped** in 599 s (`inspection/pillar_letter_fix_20261203/full_suite.log`; 460 before, plus the 6 new tests).

Classification and geographic accuracy remain unmeasured.

## Independent Windows review — 7 December 2026

Candidate: `integration/holes-labels-20261207` in `work/mineplan-earth-holes-labels`.
The incoming hole/label fixes were applied on top of our vertex-budget and initial-fit
fixes. Additional corrections address valid one-to-one geometry matching, old cached
evidence and explicit Tk image ownership. Production application code `f33004e`
passed **578 tests, 2 skipped** on Windows with Tk unraisable warnings treated as errors.
Four real drawings retain all 83 export packages and four traceability files unchanged.
The 1.75 GB default export completed all 11 plates in 39m45s at 2.29 GiB peak
resident memory; the fresh preflight's 244 rendered labels match its metadata, and
cancellation returned after cleanup in 3.37s while preserving completed results.

**Release hold:** a later independent negative probe still falsely passes when a
whole source polygon component, including its hole, is missing from the KMZ. The
intact control passes too. The source bundle includes
`tools/probe_roundtrip_components.py` (currently exits 1); this is separate from
the passing suite. This is a validator gap, not observed component loss in the real
exports. Mitra also has two newly exposed hatch-topology findings requiring investigation.

Read [the complete Windows report](HOLES_LABELS_WINDOWS_VALIDATION_20261207.md)
for evidence, timings, scope limits and next work. Main remains `646b5e3` and nothing
was merged or pushed. Classification/geographic accuracy, real DWG conversion,
native 125%/150% scaling and Qualified Person acceptance remain unverified.
