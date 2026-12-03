# Response to the independent reviews of 30 November 2026

Each finding, what changed, and the test that reproduces the reviewer's probe.
Run: `pytest tests/test_ibm_engine.py` (set `IBM_ML242_DXF` for the ML 242/2009 regression).

| Finding | Change | Regression test |
|---|---|---|
| P1 content disappears before the conservation check | `source.cut_regions` gives **every** modelspace handle one disposition (map / sheet / excluded / outside / no_extent, with a reason) before filtering. Map membership uses the entity's real geometry when its bbox crosses the map edge. Per-plate map extent: lease + buffer per plate kind (environment 600 m), inside the frame, minus index blocks and title; mapping override `map_buffer_m`. Conservation now checks modelspace = ledger, every map handle classified exactly once and present in its KMZ or listed. `traceability.csv` has a row for every handle. | `test_every_source_entity_is_accounted_for_and_crossing_lines_are_kept`, `test_environment_plate_keeps_its_surroundings` |
| P1 INSERT reduced to a point | Blocks go through the app's existing `DXFExtractor` (composed transforms, ByBlock styles, XCLIP, attributes, lineage). A block becomes one point only when it is a recognised symbol (its index swatch is that block, or the feature is a point feature). Unknown blocks keep every part, coloured per part. Round trip compares against an independent fine read of the true block geometry. | `test_unknown_block_keeps_its_geometry` |
| P1 unsupported geometry called zero-length | `extract.py` statuses: `ok`, `zero` (verified: all vertices coincide / empty block / hatch without boundary), `unsupported` (tool limitation), `error`/`partial` (read failure). Faces, meshes, dimensions, leaders, multilines, images now drawn via `DXFExtractor`. Unsupported/no-extent items are reported as tool limitations, not drafting defects. | `test_faces_are_drawn_unsupported_is_not_called_empty` |
| P1 failed checks not in the verdict | All checks run first (shapefile read-back moved before the verdict). `report.check_issues` turns every check (KMZ read-back, ledger, conservation, round trip, projection, planar/geodesic area, title area, shapefile validity, inside-lease, outside/no-extent entities, derived polygons) into an issue with a severity and a kind (`source` / `output` / `review`). `verdict()` uses only the issues. The RED text says whether the DWG or the tool's output failed. `run_manifest.json` lists the red reasons. | `test_every_failed_check_reaches_the_verdict` |
| P1 year-label crash (03-2020 PLAN) | One checked parser `util.parse_year_label` (case-insensitive: `ii yr.`, `IST YR`, `1st Year`, `YEAR III`, `Year - 2` …) used by every caller; no unchecked `re.match(...).group()` left. The exact 03-2020 drawing was not available here, so its case is covered by the variants, not by the file. | `test_year_labels_parse_without_crashing`, `test_lowercase_and_ordinal_block_labels_do_not_crash_classification` |
| P2 large files | Streaming SHA-256; files over `max_file_mb` (300 MB) are refused with a message to make a working subset. **Not solved:** bounded/streaming processing — the engine still loads the whole DXF. | `test_file_size_limit_gives_plain_message` |
| P2 rule applicability | Decisions carry `scope` (`drawing` with the source SHA-256 — the default — or `template`) and optional `plate_kinds`. A decision never overrides a plate's own index (logged conflict). `new_signatures.json` lists plates + handles and links a preview PNG per signature; the review window has Preview and Scope. **Not done:** automatic drafting-template detection. | `test_rule_library_decision_resolves_an_unknown_signature`, `test_template_decision_never_overrides_the_plates_own_index` |
| P2 derived working areas | A year drawn as closed polygon(s) is used as drawn (not derived). Derived years stay in separate [DERIVED] placemarks and raise a 🟡 "QP must approve before submission" review item, so such a run can never be GREEN. | ML242 regression + synthetic tests |

Still open (unchanged by this round): full exports and review of the other mines (Mitra,
SHIVSHANKAR — it needs pillar coordinates or a mapping CRS —, 03-2020), Windows UI and DWG
back-end runs, bounded large-file processing, template detection.


## Second review (v2) — engine 1.1.0

| Finding | Change | Regression test |
|---|---|---|
| P1 unalignable plates crash export (`pillar_pms → from_utm` on a missing transform; Mitra, 03-2020) | `copy_test` now tries, in order: corner-to-corner; corner match after dropping collinear vertices; rigid shape registration of the two boundaries (edge-pair candidates, refined on coinciding vertices, scored by densified Hausdorff). Before alignment, `_harmonise_leases` looks for a ring with the other plates' lease shape when one plate's ring has a different area (wrongly detected boundary). A plate that still does not align within `plate_copy_fail_m` (0.5 m) is **taken out of the run** with a plate-specific reason (lease handle, corners, areas, each attempt's residual) — no identity or guessed transform. Its entities stay in the ledger as `not_converted`. A plate without any lease ring is handled the same way. `to_utm_pts` / `from_utm` raise a plain error instead of unpacking `None`. | `test_extra_collinear_vertex_is_aligned_not_rejected`, `test_wrongly_detected_lease_is_redetected_by_shape`, `test_unalignable_plate_is_reported_and_the_run_completes` |
| Incomplete output could look complete | Staged publication: the run writes into `<out>/.ibm_run_incomplete/` and moves files into `<out>` only after every check and report is written. A run that stops leaves only `RUN_FAILED.md` (step, message; traceback for tool errors) and `_FAILED_RUN_DO_NOT_USE/`. An unexpected error while writing one plate is isolated: that plate has no KMZ, a 🔴 *tool/output* issue names the error, and `run_manifest.json` says `"complete": false` with `plates_not_converted` / `plate_export_failures`. | `test_a_failed_run_never_looks_complete`, `test_unexpected_plate_error_is_isolated_and_red` |
| P1 partly extracted blocks reported as fully extracted | The adapter records every unsupported / failed child with its handle and type (the vendor logs only the first few). Status is `partial` (a child failed → 🔴 tool issue), `partial_unsupported` (🟡 tool limitation) or `partial_policy` (🟡 review) whenever any child is missing, even if other children converted. The missing children are named in the decision log, the issue list and the KMZ placemark description ("NOT converted: …"). RAY / XLINE are omitted by a named profile policy (`structural.omit_entity_types`), top-level ones are recorded as *excluded* with that reason and listed. An INSERT whose extent ezdxf cannot measure is placed from its converted geometry instead of being called extent-less. | `test_block_with_unconverted_children_is_disclosed`, `test_faces_are_drawn_unsupported_is_not_called_empty` |
| SHIVSHANKAR needs an assisted workflow | Pillar coordinate **tables** are read (name + lat/lon in one or two cells, DMS split over six cells, decimal degrees, or Easting/Northing when a UTM zone is written on the drawing or given as `utm_zone`; lat vs lon by range, valid for India). When fewer than two pillars are found, the run stops with `GeorefNeeded` and writes `GEOREFERENCE_HELP.md` (corners and letters found, every coordinate-like text and why it was not used, whether drawing coordinates look like UTM, any zone text) and `mapping_to_fill.json` (pillar letters with empty lat/lon). Nothing is chosen silently; a `source_crs` placeholder left unedited is refused. Filled-in DMS strings are accepted. | `test_pillar_coordinate_tables_are_read`, `test_missing_coordinates_give_assisted_help_and_no_guess` |
| Large files | Unchanged: the 300 MB limit is a refusal, not bounded processing. | — |

Not verified here: the real Mitra, 03-2020 and SHIVSHANKAR drawings were not available to this
session, so their complete exports must be re-run by the reviewer. The fixes target the reported
failure paths and are reproduced with synthetic drawings only.


## Third review (v3 spec with mitra / SHIVSHANKAR / updated) — engine 1.2.0

Status words used below: **implemented** = in the code; **tested** = covered by an automated test
(named) or by the real-drawing runs listed at the end; **unverified** = not run on real data, or depends on
something we do not have (the portal specification, an independent survey, the missing drawings).

### Findings

| # | Finding | Change (file / function) | Tests | Status |
|---|---|---|---|---|
| 1 | **Lease picked inconsistently** (Mitra: 9-, 223-, 521- and 182-vertex rings on different plates; old `_harmonise_leases` took the area-majority group, which was wrong) | New `ibm_engine/lease.py`: `collect` (every closed ring in a frame), `_evidence` (layer, pillar letters ≥ 75 %, declared area within its printed rounding, inward barrier ring via `buffer(-d)`+Hausdorff, copies, style), `select` (coordinate correspondence first; otherwise evidence ranking that is *established* only with ≥ 2 independent clues and no equal rival, else 🔴 with alternatives), per-plate congruent ring via `align.match_rings`, mapping override recorded as a user decision. `_find_lease`, `_harmonise_leases` removed. Report section "Lease boundary — candidates, evidence and selection". | `test_decoy_ring_with_letters_is_not_taken_as_the_lease`, `test_square_lease_is_chosen_by_scale_and_oriented_by_label_positions`; real: Mitra now BF67 (9 vertices, 4.9728 ha) on all 11 plates | implemented, tested |
| 2 | **Mitra CPU-bound > 3 min** in `_register_shapes` | New `ibm_engine/align.py`: staged `match_rings` (translation copy → corner-to-corner → matching-only collinear simplification, bound 0.05 m → shape registration on the 8 longest edges with STRtree Hausdorff). `Budget` (evaluations + seconds + cancel callback); outcomes `aligned / ambiguous / no_match / work_limit / cancelled`; symmetric rings: pillar letters decide, else the plate-copy rule (same orientation) when exactly one solution is a pure translation, else `ambiguous`. Never identity by default. Unaligned plates get status `unaligned`, the outcome, the candidates and a review action; their entities stay in the ledger as `not_converted`. The O(n²) Python fingerprint was the actual hot spot (20 M `round` calls) — now O(n) NumPy. | `test_match_rings_work_limit_is_a_status_not_a_guess`, `…symmetric_square_rotated_is_ambiguous_without_letters`, `…translation_copy_and_cancellation`, `test_unalignable_plate_is_reported_and_the_run_completes`, `test_extra_collinear_vertex_is_aligned_not_rejected`; real: Mitra analysis 4.9 s (was > 240 s), full export 42 s | implemented, tested |
| 3 | **SHIVSHANKAR: reuse the existing parser** | `plan_sheets.coordinate_labels` (new, shared): returns every label with handle, position, raw text, format, precision (coarser printed seconds); degree variants (`Â°`, `�`, `º`, `%%d`, `˚`), multiline MTEXT, unprefixed pairs, opt-in `spaced_dms`. `_gps_coordinates` is now a thin wrapper — output byte-identical on all four drawings, main-app tests unchanged. Engine: `controls.read_labels` (shared parser + engine-only formats), `identities` (duplicates grouped, near-equal values, one letter with two values, regional outliers), `geometric`/`decide` (correspondence by letters, label positions, bounded geometry), `calibrate` (rigid + similarity via `coordinate_controls.solve`, residuals, leave-one-out check points). Parsing, correspondence and calibration are separate and reported separately ("Coordinate evidence"). | `test_shared_parser_formats` (6 formats), `test_shared_parser_rejects`, `test_main_app_parser_output_is_unchanged_by_default`, `test_square_lease_without_label_positions_is_ambiguous_not_guessed`, `test_pillar_coordinate_tables_are_read`, `test_missing_coordinates_give_assisted_help_and_no_guess` | implemented, tested |
| 3a | **SHIVSHANKAR scale 1.0527356** | Investigated, not hidden: 1.0527 = 300 / 285. The existing converter fits the dashed 285 m ring (3C02, the 7.5 m barrier); a similarity fit cannot tell concentric rings apart. The engine fits the 300 m lease (3C01: declared 9.00 ha, letters A–D, barrier inside) at scale 1.000099 → rigid by policy (RMS 0.079 m). The barrier is listed in the report as rejected: *"fits the coordinates only with scale 1.052736"*. Also found: the square lease fits the four coordinates in four rotations equally (see the v4 section below: the four fits tie to 9 decimals, so which rotation the existing converter returns is decided by floating-point noise — 179.99° on our Linux run, not reproduced on Codex's Windows run); the label positions put vertex 0 at 27° 07' 51.98" → rotation −0.008°. The engine reports the symmetry and uses label positions / letters. The existing converter's review gate already flags this drawing (rotation > 1°, scale ≠ 1); its code is unchanged. | `test_square_lease_is_chosen_by_scale_and_oriented_by_label_positions`, `test_rotated_drawing_of_a_square_lease` | implemented, tested; existing converter unchanged (recommended follow-up: reuse the lease ranking there) |
| 4 | **Old KMZs + `complete:true` beside `RUN_FAILED.md`; obsolete plate folders** | `pipeline.run`: one directory per run `jobs/<time>-<source sha8>-<config sha6>-<rand>/`, `job.json` (status, source SHA-256, configuration SHA-256 of rules + mapping + parameters + engine), writing into `staging/`, publication (`_publish`: rename to `output/`) only after every check and report, `CURRENT.json` written atomically (temp + `fsync` + `os.replace`) only on success, `LATEST_ATTEMPT.json` for every attempt, statuses `failed / cancelled / publication_failed` with `RUN_FAILED.md` and `partial_output_DO_NOT_USE/`. Nothing in the output folder is deleted. CLI no longer needs `--overwrite`; the dialog shows the job folder. | `tests/test_ibm_jobs.py`: fresh success (user file untouched), fresh failure, success → failure, success → fewer-plate success, cancellation, publication failure, retry, atomic `CURRENT.json` | implemented, tested |
| 5 | **Legend furniture** (03-2020: plan title, title block, certificate as index rows) | `source._legend_rows` + `_legend_furniture`: rows that repeat the plate title, read like a plan title, carry title-block / certificate / coordinate-table wording, hold a coordinate value, are ≥ 1.6× taller than the index rows, are too long, or have no symbol / line / code beside them are recorded in `legend_rejected` with the reason (decision log + report table), never used as categories. Kept rows record wording, category key, index kind (general / geological), existing / proposed, year, plate, symbol handles and a row confidence. Seen on SHIVSHANKAR (the geological plate's title had been read as an index row). | `test_index_furniture_is_not_a_feature_category` | implemented, tested on synthetic + SHIVSHANKAR; 03-2020 not available — **unverified** there |
| 6 | **Keep earlier fixes** | All earlier regression tests kept and passing (ledger, unknown blocks, faces, verdict mutations, year labels, environment, size limit, collinear vertex, isolation, mixed blocks, tables, ML 242 areas). The ML 242 regression still ends RED for the shifted pillar letters with the same areas. | full suite | tested |
| 7 | **One transformation chain; check the written file** | Chain documented in `TRANSFORMATION_CHAIN.md` (OCS/block → WCS → plate alignment → units → rigid/similarity → UTM → WGS 84; each stage once); `self.R` may now carry a scale (similarity). New `checks.written_output`: parses the KMZ independently (finite, longitude-first inside the drawing's region, closed rings ≥ 4 positions, holes inside, every `styleUrl` resolves) and compares the LEASE BOUNDARY vertex by vertex. Round-trip area tolerance is now max(0.1 %, perimeter × (flattening sagitta + 2 output steps)) — the relative limit alone failed every small curved symbol on Mitra on rounding, not on geometry. | basic / variant / UTM tests (`_all_ok`), real runs: written-output check passes on all 41 plate KMZs | implemented, tested |
| 7a | Problems the real runs exposed (all fixed or attributed) | (i) hatch islands that enclose nothing were written as zero-area polygons → not written, disclosed per handle (decision 26); (ii) feature polygons valid in the drawing but invalid on the 8-decimal grid (rings touching within ~1 mm) → written on the grid by GEOS precision reduction, area change logged; (iii) duplicate closing vertex 1e-9 units away → merged (< 2 mm), no fake self-intersection; (iv) polygons invalid in the drawing itself (updated.dxf: self-intersecting splines, checked independently) → written as drawn, 🔴 **DWG** issue, not "tool"; (v) PIT labels (RL values, "PIT- 2") not inside a pit group were dropped from the KMZ → every PIT label written exactly once; (vi) entity on a layer missing from the LAYER table crashed the engine → treated as colour 7 / CONTINUOUS; (vii) map labels beside pillar letters were read as a "coordinate table" (Mitra) → kept as positioned labels. The lease is never altered by (ii)/(iii). | `test_invalid_outline_in_the_drawing_is_written_as_drawn_and_blamed_on_the_drawing`, `test_degenerate_hatch_pieces_are_disclosed_not_written`; real runs | implemented; (ii)/(iii)/(v)/(vii) tested on real drawings only |
| 8 | **03-2020 area 1.0122 ha vs 1.00 declared** | Not investigated with the engine: the drawing is not available. The bundled inspection report of the existing converter gives 1.0114 ha planar / 1.0122 ha ellipsoidal. The engine's area check would report it (−/+ 1.2 % > 0.5 % → 🔴 "Lease area differs from the title block"); the lease ranking only counts area agreement within the printed rounding (1.00 → ±0.005 ha), so it would not be used as a clue. | — | **unverified** |
| 9 | **Large files** | Design only: `LARGE_FILES.md` (streaming hash and tag read, SQLite + R*Tree index, block dependency graph, global analysis on the index, frozen transforms, bounded spatial batches with halo queries, incremental KML, cancellation, resource measurement). The 300 MB refusal remains. | — | **not implemented** |
| 10 | **Reports** | QA report: "Job status" with four separate answers (files complete / checks passed / professional review required — always yes / submission suitability — *not assessed*), requested vs exported plates, lease evidence, coordinate evidence, geometry fidelity, classification coverage, accuracy (*not measured* against an independent survey), destination profile `ibm-kmz-draft v0.1` (marked DRAFT, not verified against the portal, with its unknowns), runtime and peak memory. The "Checks passed n/m" line and the GREEN text "upload kar sakte hain" were removed. AI stays optional and unused by the engine. | `test_fresh_success` (statuses in the manifest), example reports | implemented |

### Test results (exact)

Environment used for the delivery (pinned): Python 3.12.3, ezdxf 1.4.5, shapely 2.1.2, pyproj 3.7.2
(PROJ 9.5.1), numpy 2.5.5, matplotlib 3.11.2, pyshp 2.4.2, geopandas 1.1.4, pyogrio 0.13.0.

| Run | Collected | Passed | Skipped | Skip reasons |
|---|---|---|---|---|
| `pytest tests` with `IBM_ML242_DXF` set | 197 | 196 | 1 | `test_golden_set`: no approved submissions in `tests/golden/` |
| `pytest tests` without the ML 242 drawing (as delivered) | 197 | 195 | 2 | the above + `test_ml242_regression`: set `IBM_ML242_DXF` |

Per file: existing app 127, `test_ibm_engine.py` 45, `test_ibm_controls.py` 17, `test_ibm_jobs.py` 8.
A skipped test is not a pass: the golden-set comparison has never been run (no approved KMZ available).
GUI smoke test (Xvfb): IBM dialog convert → succeeded; second run cancelled from the main Cancel button →
job `cancelled`, `CURRENT.json` unchanged. Determinism (`determinism_check`, KMZ/zip/csv bytes): Mitra
25 files identical, SHIVSHANKAR 17 files identical.

### Real drawings (full exports, engine 1.2.0, overlays on)

| Drawing | Verdict | Files | Checks | Lease (method) | Controls used | Fit | Time / peak RSS |
|---|---|---|---|---|---|---|---|
| mitra_mine.dxf | 🟡 YELLOW | 11/11 plates + combined | passed | BF67, 9 corners, 4.9728 ha (= declared), on all 11 plates (coordinates: 9 of 9) | 9 of 9 values (10 labels) | rigid, rotation −0.0017°, RMS 0.083 m, max 0.153 m; similarity scale 0.999911 | 42 s / 411 MB |
| SHIVSHANKAR_LAT_LONG.dxf | 🟡 YELLOW | 9/9 + combined | passed | 3C01, 300 m square, 9.00 ha (coordinates 4 of 7; symmetric — label positions decide) | 4 of 7 values (41 labels); 3 borehole coordinates (PBH-1..3) parsed, not lease corners, not used | rigid, rotation −0.008°, RMS 0.079 m; similarity scale 1.000099; one label printed to 0.1" (±3 m) flagged | 58 s / 338 MB |
| updated.dxf (54 MB) | 🔴 RED — drawing: 11 self-intersecting closed splines (checked independently at 2 mm) | 10/10 + combined | passed | 711DD, 4.00 ha (coordinates 4 of 4; 2 symmetric assignments — letters decide) | 4 of 4 (10 labels); one value printed beside letters A and X (conflict listed) | rigid, rotation −0.014°, RMS 0.048 m | 85 s / 853 MB |
| ML 242/2009 | 🔴 RED — printed pillar letters shifted (as before) | 11/11 + combined | coordinate controls failed (letter mismatch) | 4.00 ha ring (coordinates 4 of 5); barrier rejected ("scale 1.080547") | 4 of 5 | rigid, RMS 0.379 m; scale 0.998605 within 3σ (0.0033) | 29 s / 325 MB |

Existing converter (`plan_sheets.detect`) on the same files: Mitra BF67 (same ring, scale 0.99991,
same rotation); updated 711DD (same ring, scale 0.99991); SHIVSHANKAR 3C02 (barrier, scale 1.0527, 179.99°,
review flagged); ML 242 not detected.

Not available, therefore **not run**: 03-2020 PLAN, SHRI NATH, Rampal.

### Limitations that remain

* Accuracy against an independent survey is not measured anywhere; the control fit only shows agreement
  with the coordinates printed on the same drawing.
* The destination profile is a draft; suitability for submission is not assessed.
* The rule library is still one drafting style; most review items on the real drawings are unidentified
  entities and unattributed texts, kept and listed, not guessed (Mitra 156, SHIVSHANKAR 1043, updated 251).
* Large files: design only. Peak memory 0.85 GB for the 54 MB drawing.
* No approved golden submissions, no Windows / DWG-converter run in this round.


## Fourth review (v4 run on the full corpus, Windows) — engine 1.2.1

| # | Finding | Change (file / function) | Tests | Status |
|---|---|---|---|---|
| 1 | **Rampal: objects on layer `LEASE BOUNDRY` vanished.** The classifier put several objects on that layer in the lease category; the plate builder wrote only the selected lease ring and skipped the category, so the other objects were missing from the KMZ (conservation failed, correctly reported as a tool failure). | `features.Builder.plate_tree`: every object classified as lease boundary that is not the selected lease ring is written as drawn in a sub-folder *"Other objects drawn as lease boundary — QP review"* (name *"Lease-style object (not the selected lease boundary)"*, source handle, layer, style, cascade step, status). The LEASE BOUNDARY polygon stays the selected ring only. `report.check_issues` adds a 🟡 review item naming each object and the selected lease. Second bug found while fixing it: the lease placemark took its description and colour from the *first* lease-classified object, which could be one of these extras — it now uses the selected ring's own item. | `test_extra_objects_on_a_lease_layer_are_written_not_dropped` (open polyline, closed ring and LINE on `LEASE BOUNDRY`: all written, conservation passes, one LEASE BOUNDARY polygon, review item present) | implemented, tested on a synthetic reproduction; **Rampal itself not re-run here** (drawing not available to us) |
| 2 | **180° rotation in the existing converter not reproduced on Windows** | Qualified. On our Linux run (Python 3.12.3, NumPy 2.5.5) `plan_sheets.detect` returns rotation 179.992° for SHIVSHANKAR. Re-fitting its boundary (3C02) to the four GPS targets in all cyclic orders gives RMS 0.075967345 m for −0.008°, 89.992°, 179.992° and −90.008° alike — identical to 9 decimals. The "best" fit is therefore chosen by floating-point noise, and a different platform can return a different one of the four. What holds on every platform: the similarity fit alone cannot fix the orientation of a square lease, and its scale 1.0527 comes from the barrier ring. The engine decides the orientation from label positions / pillar letters and reports the symmetry. | `test_square_lease_is_chosen_by_scale_and_oriented_by_label_positions`, `test_rotated_drawing_of_a_square_lease` | claim corrected; existing converter unchanged |

**Re-run here after the fix** (the four drawings we have; same results as 1.2.0, no lease-layer extras in
them): Mitra 🟡 11/11, checks passed, 42 s · SHIVSHANKAR 🟡 9/9, checks passed, 54 s · updated 🔴 (drawing:
self-intersecting splines) 10/10, checks passed, 79 s · ML 242 🔴 (shifted pillar letters) 11/11.
03-2020, SHRI NATH, Rampal and the second SHIVSHANKAR file need the re-run on your side.

**Tests:** 198 collected. With `IBM_ML242_DXF`: 197 passed, 1 skipped (no golden cases). As delivered
(no ML 242 drawing): 196 passed, 2 skipped (golden set; ML 242 regression).

**Still open:** large-file processing (design only, `LARGE_FILES.md`); accuracy against an independent
survey (not measured); destination profile not verified against the portal; lease-style extras are not
added to the combined all-year KMZ (it never carried lease-category objects; the plate KMZs do).


## Large-file processing — engine 1.3.0

The design in `LARGE_FILES.md` is now implemented as **batched mode** (`ibm_engine/large.py`). It is used
automatically above 150 MB (`--mode auto`), or forced with `--mode batched`; smaller drawings still take the
single pass, which is unchanged. No manual "make a subset DXF" step.

| Design item | Implemented as (file / function) | Evidence |
|---|---|---|
| streaming hash and index | `DXFIndex.build`: one pass, SHA-256 of the whole file, every modelspace entity (VERTEX / ATTRIB / SEQEND kept with it) with byte range, handle, type, layer, box in an on-disk SQLite table; a tag-level fast path for LWPOLYLINE without bulges, LINE, TEXT, MTEXT, POINT, ezdxf for everything else; handle-less or duplicate-handle files refused with a message | 317 MB indexed in 26 s at 77 MB RSS; fast-path boxes equal ezdxf's (`test_large_synthetic_plan_batches_stay_under_the_limit`; 0 differences on 40 230 entities) |
| disk-backed storage | SQLite index + `ledger` table; per-plate traceability rows in files | RSS after each of 8 batches stays at 822–883 MB, peak flat at 1.65 GB |
| block dependencies | structure DXF (no modelspace entities) → block extents for INSERT (MINSERT grid, attributes) and DIMENSION | — |
| global analysis / frozen transforms | `global_analysis` on a skeleton of texts + closed polylines runs the existing plate, lease, coordinate, alignment and georeference steps; `freeze` keeps their result without entities | the lease, controls and fit are the same as in the single pass (identical KMZ bytes) |
| bounded batches | `plan_batches` (source bytes meeting each frame, `batch_mb`), `batch_subset` (raw byte copy of every entity meeting a batch frame + entities without a box), `pass_a` (index rows, map regions), `pass_b` (classify, build, write, check with every other plate as context) | `test_strict_batches_hold_one_plate_each_and_say_what_is_missing` |
| cross-batch queries | `Drawing.context_plates`, `legend_plates()`, `ref_plate()`; `cut_regions` uses every plate's map region in drawing order so ownership equals the single pass, other batches' entities are `foreign` | byte-identical outputs: synthetic (all files), ML 242 25/25, SHIVSHANKAR 17/17, Mitra 25/25, updated 20/20 |
| ledger over the whole drawing | `merge`: every indexed handle exactly one disposition (conflict = 🔴 tool error); entities in no batch get theirs from the index | `test_batched_ledger_owns_every_entity_once_including_entities_outside_all_frames`; 317 MB: 520 230 = 520 230 |
| bounded output | per-plate KMZ written per batch; files moved into one job output; reports merged, per-batch reports in `batches/` | — |
| cancellation and progress | cancel checked every 5 000 indexed entities, between stages and batches, inside the plate steps; temporary files removed; progress "indexing %", "batch i/n" drives the app's bar | `test_batched_run_can_be_cancelled_and_cleans_its_temporary_files` |
| resource measurement | `Stages`: seconds, RSS before / after, peak per stage in the report and the job result | report section "Runtime and resources" |

**Cross-plate products.** The combined KMZ and the Working / Dump shapefiles need the reference and every
year plate together. By default they share one batch, which may exceed `batch_mb` (🟡 reported).
`--strict-batches` keeps every batch under the limit and then does not produce those files (🟡 reported).

**Measured** (2 CPUs, 8 GB): updated.dxf 52 MB — single pass 59 s / 801 MB, batched 96 s / 616 MB, strict
95 s / 338 MB; synthetic 317 MB, 520 230 entities — single pass refused, strict batched 16.2 min / 1.65 GB,
all checks passed.

**Tests:** 204 collected — with `IBM_ML242_DXF` 203 passed, 1 skipped (no golden cases); as delivered 202
passed, 2 skipped (also the ML 242 regression). New: `tests/test_ibm_batched.py` (6).

**Not done / not verified:** no real drawing above 150 MB was available — batched mode has been verified on
real drawings only by forcing it on files of 3–52 MB. One plate is still processed in memory (a single plate
too large for the machine is not handled) and its KML is built in memory. Batched mode reads every subset twice
and is slower than the single pass on files that fit. Windows interface and DWG adapter not verified here.


## v5 review (Windows run) — engine 1.3.1

| # | Finding | Change (file / function) | Tests | Status |
|---|---|---|---|---|
| 1 | **Cancellation leaves temporary files; the SQLite connection is not reliably closed** | `large.run_batched` is one `try/finally`: `DXFIndex.close()` (connection and structure drawing released), `gc.collect()`, then `remove_tree` (retries, read-only flags cleared, Python 3.12 `onexc`); if the folder still cannot be removed the log says so. `build_index` closes the index if the scan itself fails. The same path runs on success, failure, cancellation and Ctrl+C. | `test_cancel_closes_the_index_and_removes_temporary_files[scan / global / pass_b]` — tracks every SQLite connection the run opens and asserts all are closed and `batch_work/` is gone | implemented, tested on Linux; **Windows file locking itself not reproduced here** — please re-run the Windows suite |
| 2 | **The initial file scan ignores cancellation** | The separate pre-scan is gone: hash, section map and index are one read (`DXFIndex.build`); cancellation is checked every 8 MB (also while only hashing the rest of the file), every 20 000 entities when writing a subset, before and after loading the block definitions. | same parametrised test, cancel during the scan; Ctrl+C after 20 s on a 1.8 GB file stopped the probe cleanly (report written, work folder removed) | implemented, tested |
| 3 | **Paper-space accounting differed between modes** | The ENTITIES section also holds the active layout's paper-space entities (group 67 = 1). The scanner now counts them and leaves them out of the index, as the single pass does (it reads model space only); the count is in the audit and the report. | `test_paper_space_is_not_counted_in_batched_mode_either` (paper-space line and text: traceability and every output identical) | implemented, tested |
| 4 | **Windows memory: 0 MB or no peak** | New `ibm_engine/memory.py`: Windows working set and peak via `K32GetProcessMemoryInfo` with declared argument and return types (the old call passed the process handle without them, which can fail silently on 64-bit and left the counters at 0); Linux `/proc` + `ru_maxrss`; `None` = "not measured", never 0. A sampling thread gives each stage its own peak. The single-pass runtime uses the same module (its old macOS check `os.name != "darwin"` was also wrong). | `test_memory_is_measured_and_never_reported_as_zero`; `test_windows_memory_counters` (Windows only — skipped here) | implemented; **Windows path not run here** |
| 5 | Scan speed (~4 MB/s on updated.dxf, the rate seen on the 1.75 GB file) | 94 % of updated.dxf is POLYLINE vertex records, each loaded as an ezdxf entity. POLYLINE / VERTEX are now measured from their group codes (polyface face records skipped; bulges, curve fitting, other extrusions still through ezdxf); simple-type parsing and line offsets vectorised. Also fixed: bulged POLYLINEs went through ezdxf without their vertices linked, so their box failed and they were sent to every batch. | `test_index_matches_ezdxf_for_polylines_polyface_and_bulges`; index of all five drawings equals ezdxf's model space (handles, types), byte ranges contiguous, a subset of every entity loads the same model space | updated.dxf 3.3 s (was 14 s); 13–16 MB/s |
| 6 | **Stage-by-stage test of a real large drawing** | `cli.py ibm-large-probe big.dxf out --until index|global|plan|passA`: time, sampled stage peak and process peak per stage (also for an interrupted stage), file sections, entity types, paper-space count, scan speed, plates with the source MB meeting each frame, batch plan, expected memory per batch. Nothing is published; Ctrl+C is clean. | `test_probe_stops_after_a_stage_and_reports_plates_and_memory`, `test_a_cancelled_probe_reports_the_interrupted_stage_and_leaves_no_work_folder` | implemented; **your 1.75 GB drawing has not been run** (not available here) |

**Re-run comparisons after these changes** (single pass vs batched, all KMZ / zip / csv): ML 242 25/25,
SHIVSHANKAR 17/17, Mitra 25/25, updated 20/20 identical. 03-2020 is not available here.

**Large synthetic runs:** 317 MB (520 230 entities), strict batches — all checks passed, ledger complete,
1.65 GB peak, scan 22 s, batch work folder removed. 1 814 MB (2 976 230 entities), probe to the batch plan —
scan 135 s (13.5 MB/s), 308 MB peak; its plates are 218–229 MB each, so each batch would need about 7 GB.

**Tests:** 213 collected. With `IBM_ML242_DXF`: 211 passed, 2 skipped (no golden cases; the Windows-only memory
test). As delivered: 210 passed, 3 skipped (also the ML 242 regression).

**What is still not solved:** one plate is still processed in memory — a plate of ~200 MB needs ~7 GB. Strict
batching still drops the combined KMZ and year shapefiles. Both are reported, not hidden. Recommended order:
run the probe on the 1.75 GB drawing (`--until plan`, then `--until passA`) and send `PROBE_REPORT.md`; it shows
whether its largest plate fits the machine, i.e. whether splitting a plate into tiles is needed next.


## v5.1 review on the real 1.75 GB drawing — engine 1.4.0

What the review found: indexing of `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf` (1 750 784 624 bytes) was stopped
by the reviewer's 750 MiB guard after 16.8 s at 128 of 1 670 MiB (31 252 entities), process peak 818.6 MiB.
Cause, as the review traced it: the scanner streamed chunks but kept an unfinished entity whole and re-split it
every chunk; that drawing has single POLYLINEs of 14–33 MB. **That drawing is not available here and nothing in
this round was run on Windows**: everything below is measured on synthetic fixtures with the same structures and
on the four real drawings here.

| Review item | What changed (file / function) | Tests | Status |
|---|---|---|---|
| §4 Stateful streaming indexer | New `ibm_engine/dxfscan.py`: tags consumed once per chunk by per-entity state machines (`Ent`, `Scanner`). POLYLINE: vertex count, first / last vertex, flags, pending bulge, running box — no vertex list. LWPOLYLINE fed tag by tag across chunks. INSERT → ATTRIB → SEQEND, paper-space exclusion, polyface face records, OCS / extrusion, bulges (exact arc boxes), curve- / spline-fit flags, widths, HATCH paths and edges, SPLINE, encoding, handles and byte ranges kept. Other types: bounded buffer (8 MB) + ezdxf; larger → no box, every batch, reason recorded. `large.DXFIndex.build` uses it; block extents and the layer table come from the same pass (the ezdxf load of the BLOCKS section is gone). | `test_index_streams_every_representative_entity_and_its_box_contains_the_geometry` (handles / types / layers = complete ezdxf read; every box contains ezdxf's geometry), `test_index_is_identical_whatever_the_chunk_size` (4 MB / 4099 B / 1009 B chunks), `test_an_oversized_record_…`, the earlier POLYLINE / polyface / bulge test | done; one 68 MB POLYLINE: 2 352 MB → 163 MB, 72 s → 4.9 s |
| §4 cancellation inside a huge entity | checked between chunks (every 8 MB) | `test_cancel_inside_a_huge_entity_is_prompt_and_leaves_nothing` (stops inside a 40 MB POLYLINE, < 2 s after the request, connections closed, no work folder) | done (Linux) |
| §5 global analysis | Skeleton chosen from the index with a recorded reason (`SKELETON_WHERE` / `SKELETON_REASON`); POLYLINE rings in compact form (analysis only); only needed block definitions; candidate rings > 5 000 vertices as float arrays, their fingerprint as a digest; barrier offset skipped (and recorded) for rings > 2 000 vertices — it took ~400 MB at 10 000 vertices and was what failed; exact but faster pillar-letter matching; cancel checks between the global steps | `test_huge_closed_rings_global_analysis_matches_the_single_pass`, `test_cancel_in_…[global]` | done; one 250 000-vertex ring: v5.1 failed at 3.8 GB, now 167 MB. Texts still cost ~2 KB each (not narrowed — their content decides plates, details and coordinates) |
| §5 large BLOCKS sections | block table streamed (extents, byte ranges, nesting, attributes); subsets carry only the definitions their entities can use (all, if an entity type that can refer to blocks otherwise is present) | mixed fixture with 120 nested blocks: `test_huge_entities_end_to_end_…` (one batch keeps 2 of 125 definitions, outputs = single pass) | done |
| §5 / §6 within-plate processing (a 200 MB plate without loading it whole) | **not implemented.** Measured instead (synthetic): pass B adds ~16 MB per MB of POLYLINE source (27 MB POLYLINE → 601 MB peak; 33 MB ring → 857 MB). The probe now shows every plate's source size, MB by type and largest entity, and flags plates that exceed the batch size alone; the report says such a plate is converted whole. | `test_a_plate_larger_than_the_batch_size_is_reported_not_hidden` | **open** — next task, after your `--until plan` probe shows the real plate sizes |
| §7 deliverables | unchanged: self-contained KMZ per plate, feature folders, QA and traceability reports, `run_manifest.json`; strict batching still omits the combined KMZ and year shapefiles and says so | existing | unchanged |
| §8 identity and dispositions | unchanged ledger (every handle one disposition, duplicates / missing fail); the index now also records how each entity was measured and why one was not | crossing line owned once: `test_huge_entities_end_to_end_…` (traceability identical to the single pass) | done for batches; within-plate pieces not applicable yet |
| §9 representative tests | `tests/ibm_bigent.py` (raw-text fixtures) and `tests/test_ibm_large_entities.py` (14 tests): huge linked POLYLINE, huge LWPOLYLINE, many small entities of similar size, huge bulged / curve-fit / OCS / 3D geometry, polyface, HATCH edge types, SPLINE, LEADER fallback, large BLOCKS, large skeleton, plate over budget, geometry crossing plates; cancellation in a huge entity / global / pass A / pass B / merge; memory flat as one entity grows (fresh process) | — | done (cancellation *inside* the 8 MB ezdxf fallback call is not possible; it is bounded to that call) |
| §10 per-stage records | each stage row: time, working set before / after, sampled stage peak, process peak, private memory after and stage peak (Windows commit charge; Linux RssAnon), and what it processed (bytes / entities read, skeleton, compact POLYLINEs, blocks kept, subset sizes) — in the probe and the QA report. Linux peak now from `VmHWM` (ru_maxrss carried a parent's peak across exec) | `test_index_memory_does_not_grow_…` | done; Windows path not run here |

Also found and fixed while testing: the round-trip check ranked candidate pieces with per-pair shapely calls,
quadratic in the number of pieces of one entity (a 1 500-face polyface took 146 s); keys are now computed once
per entity with the same operations (same ranking, 146 s → 28 s). The code-page lookup for pre-2007 DXF
(`$DWGCODEPAGE`) imported a function that does not exist in ezdxf 1.4 (latent: never reached by the drawings
here).

**Synthetic whole-file runs (1.4.0):** 317 MB, 520 230 small entities, strict batches: 21 min, peak 1 688 MB, all
checks passed, ledger complete (v5.1: 19 min, 1 652 MB). 1 814 MB probe to the batch plan: index 148 s, peak 230 MB
(v5.1: 135 s, 308 MB). Pass-B memory is unchanged by this round (it is the within-plate limit).

**Re-run comparisons** (all KMZ / zip / csv files): batched = single pass on ML 242 25/25, SHIVSHANKAR 17/17,
Mitra 25/25, updated 20/20; single pass of 1.4.0 = single pass of v5.1 on all four (25/25, 17/17, 25/25, 20/20).

**Tests:** 227 collected. With `IBM_ML242_DXF`: 225 passed, 2 skipped (Windows-only memory counters; no golden
cases). Without it: 224 passed, 3 skipped.
