# ibm_engine — deterministic DXF → KMZ / SHP for IBM mining plans (experimental)

No AI, no network, no randomness. Same DXF + same rule library + same parameters gives
byte-identical KMZ, shapefile and CSV output (`cli.py ibm-determinism` checks those files;
reports, images and JSON metadata are not part of that comparison).

**Scope, honestly:** the rule library is seeded from one drafting style (ML 242/2009). Engine 1.2.0
was run end to end on four real drawings (ML 242/2009, Mitra, SHIVSHANKAR, updated.dxf) and on synthetic
plans; the results are in `REVIEW_RESPONSE.md`. 03-2020, SHRI NATH and Rampal drawings were not available
and have **not** been run. Internal checks passing is not accuracy and not approval: every report says
that professional review is required and that submission suitability is not assessed. Drawings above
150 MB go through **batched mode** (same output bytes as a single pass on every drawing it was compared on;
indexing memory does not depend on file or entity size; a single plate is still converted whole): see
`LARGE_FILES.md`.

## Jobs and results (nothing is overwritten)

Every run creates `<out>/jobs/<job id>/` (time + source hash + configuration hash + random suffix):

| File | Meaning |
|---|---|
| `jobs/<id>/job.json` | `running` → `succeeded` / `failed` / `cancelled` / `publication_failed`; source path and SHA-256, configuration SHA-256 (rules + mapping + parameters + engine version), times, verdict, the four statuses |
| `jobs/<id>/output/` | the published result — appears only after every plate, check and report finished |
| `jobs/<id>/RUN_FAILED.md`, `partial_output_DO_NOT_USE/` | a failed or cancelled job: what stopped it; partial files kept for diagnosis |
| `jobs/<id>/GEOREFERENCE_HELP.md`, `mapping_to_fill.json` | no usable coordinates: what was read and why it was not used |
| `CURRENT.json` | the last **successful** job (replaced atomically: temp file + `os.replace`) |
| `LATEST_ATTEMPT.json` | the newest attempt, whatever its outcome |

A failure, cancellation or publication error never moves `CURRENT.json`; earlier jobs are kept on
purpose; the tool never deletes files in the output folder that it did not create.

## Lease boundary, coordinates and alignment

* **Lease (`lease.py`)** — every closed polyline in a plate frame is a candidate. With printed
  coordinates the lease is the ring whose corners coincide with them (`controls.geometric`, bounded
  hypothesis-and-verify), preferring a true-scale fit; rings that fit only with a scale factor (a barrier
  drawn inside the lease) are listed as rejected alternatives with that reason. Without coordinates the
  candidates are ranked by independent clues (layer, pillar letters at ≥ 75 % of corners, declared area
  within its printing precision, an inward barrier ring) and the choice is reported as **not
  established** (🔴) unless two clues agree and no rival has as many. Title, colour, size or area alone never
  decide. Every other plate takes the ring congruent with the reference lease.
* **Coordinates (`controls.py`)** — parsing (shared `plan_sheets.coordinate_labels`, plus engine-only
  formats), identity (same value = one control; near-equal values, one letter with two values and
  regional outliers are conflicts), correspondence (pillar letters, label positions, geometry; a
  symmetric lease is decided by letters / label positions or reported ambiguous), calibration (rigid and
  similarity fits via `coordinate_controls.solve`, residuals, leave-one-out check points; rigid only when
  the scale is 1 within tolerance, otherwise similarity + review).
* **Alignment (`align.py`)** — staged: identical-vertex translation copy → corner-to-corner → matching-only
  collinear simplification (bound 0.05 m) → shape registration on the longest edges. Work is bounded
  (evaluations and seconds), cancellable, and ends as `aligned`, `ambiguous`, `no_match`, `work_limit` or
  `cancelled` — never a guessed transform. See `TRANSFORMATION_CHAIN.md`.

## When something cannot be converted

* **A plate that cannot be aligned** is not converted: status `unaligned` with the outcome, the
  candidates on that plate and the review action (set `plates.<title>.lease` in the mapping file — recorded
  as your decision). `run_manifest.json` / job statuses say the job is incomplete.
* **No usable pillar coordinates:** `GEOREFERENCE_HELP.md` + `mapping_to_fill.json`; nothing is guessed.
* **Blocks with parts that could not be converted** keep the converted parts; the missing parts are named.
  RAY / XLINE are omitted by a named profile policy.

## What happens to every entity

Before filtering, each modelspace handle gets one disposition (`D.ledger`, written to
`traceability.csv`, totals in the QA report):

| disposition | meaning |
|---|---|
| map | inside a plate's map region (its real geometry intersects it, not just its bbox centre) → classified |
| sheet | inside a plate frame but outside the map region: index, title, sections, notes, printed pillar coordinates — not georeferenced |
| excluded | plate frame, sheet border, grid block, mapping exclusion — reason written |
| outside | outside every plate frame |
| not_converted | belongs to a plate that could not be converted (reason written) |
| no_extent | nothing to place (e.g. RAY/XLINE, ACIS solids) — reason written |

Map region = lease + buffer per plate kind (`structural.map_buffer_m`: 12 m, environment
plans 600 m; mapping `plates.<title>.map_buffer_m` overrides), inside the frame, minus the
index blocks and the title. The kind comes from the plate title; for environment plans the
known drafting misspellings ENVIROMENT, ENVIORNMENT and ENVIRNOMENT are read as ENVIRONMENT
(an explicit list, logged in the auto-decision log; no fuzzy matching), and
`plates.<title>.kind` in a mapping file sets any other title. Pre-flight lists each plate's
kind, where it came from, its margin and its map region before anything is exported. Geometry status of a map entity: `ok`, `zero` (verified
zero-length / empty block / hatch without boundary → drafting defect), `unsupported`
(tool limitation, listed, not drawn), `error`/`partial` (read failure → 🔴 tool issue).
Blocks are expanded with composed transforms through the app's `DXFExtractor`; a block is
reduced to one point only when it is a recognised symbol (its index swatch is that block,
or its feature is a point feature).

## Use it

* **App:** *IBM mining plan (all plates)* button → `1. Pre-flight check` → `2. Convert all plates`
  → read the verdict → *Review new signatures* (preview each one, decide once; scope = this
  drawing by default, or the whole drafting template).
* **Pre-flight** (app button 1 or `ibm-preflight`) writes `<drawing>_DWG_CORRECTIONS.md` and
  `PREFLIGHT.json` (mode, status, stage reached, time, process peak memory) into a new folder
  `<output folder>/preflight/<id>/`. The drawing's own folder is never written to, and earlier checks are kept.
  The CLI's default output folder is `<drawing>_IBM_KMZ` next to the drawing, as the app suggests. Pre-flight
  follows the same mode rule and options as conversion (`--mode auto|batched|single`, `--batch-mb`,
  `--strict-batches`, `--no-tiles`): a large drawing is checked through the batched path in bounded memory,
  with the export's index, calibration, plates, batches and tiles, and no KMZ is written. Whole-drawing items
  (layer use, pillar and index blocks, financial years) are counted over every batch and listed once.
  With strict batches, year plates in different batches are not compared with each other, and the list says so.
  **Scope:** pre-flight runs the drafting and classification checks only. Checks that need written output —
  closed outlines invalid in the drawing itself (self-intersections), KMZ read-back / written / round-trip,
  conservation, projection and area (lease area vs title block), extra lease-boundary objects, year working areas,
  shapefiles — run only when the drawing is converted. So zero 🔴 items in a pre-flight are not clearance for
  export; the window, the CLI, the top of the corrections list and `PREFLIGHT.json` (`checks`) say so.
* **Drag a DXF/DWG onto** `IBM Export (drop DXF here).cmd`.
* **CLI**

```powershell
.\.venv\Scripts\python.exe cli.py ibm-preflight  "C:\Plans\ML242.dxf" --out C:\Out\ML242   # DWG fixes only (no KMZ)
.\.venv\Scripts\python.exe cli.py ibm-export     "C:\Plans\ML242.dxf" C:\Out\ML242  # everything
.\.venv\Scripts\python.exe cli.py ibm-export     plan.dwg out --dwg-converter "C:\...\ODAFileConverter.exe"
.\.venv\Scripts\python.exe cli.py ibm-draft-mapping plan.dxf mapping.json            # editable overrides
.\.venv\Scripts\python.exe cli.py ibm-export     plan.dxf out --mapping mapping.json
.\.venv\Scripts\python.exe cli.py ibm-rule-add   out\new_signatures.json --by "Mohit"            # this drawing only
.\.venv\Scripts\python.exe cli.py ibm-rule-add   out\new_signatures.json --by "Mohit" --scope template
.\.venv\Scripts\python.exe cli.py ibm-golden     out\X.kmz approved\X.kmz             # golden-set score
.\.venv\Scripts\python.exe cli.py ibm-determinism plan.dxf
.\.venv\Scripts\python.exe cli.py ibm-export     huge.dxf out --mode batched --batch-mb 60      # bounded memory (auto above 150 MB)
.\.venv\Scripts\python.exe cli.py ibm-export     huge.dxf out --mode batched --strict-batches   # never exceed the batch size
.\.venv\Scripts\python.exe cli.py ibm-export     huge.dxf out --mode batched --no-tiles         # read each batch whole (more memory)
.\.venv\Scripts\python.exe cli.py ibm-large-probe huge.dxf probe --until plan                  # stage by stage: time, memory, plates, batches
```

Exit code of `ibm-export`: 0 = GREEN/YELLOW, 3 = RED. The JSON it prints names the job, its
output folder and `CURRENT.json`. GREEN/YELLOW are not approvals (see Job status in the report).

## What comes out

| File | What |
|---|---|
| `<PLAN>/<mine>_<PLAN>.kmz` | one KMZ per plate: plan → LEASE BOUNDARY (pillars inside) → index names in index order → not-in-index → UNRESOLVED kept under the DXF layer name |
| `PROPOSED_ALL_YEAR_COMBINED/…kmz` | FIXED features once, EXISTING from the first year plate, one folder per year with that year's own items |
| `SHAPEFILES/*.zip` | Lease_Boundary, Lease_Pillars, Working_YearN (as drawn when the year is one closed polygon, otherwise [DERIVED] and flagged for QP approval), Dump_YearN (hatched area); WGS 84, .prj, .cpg; + preview PNG |
| `QA_REPORT.md` | verdict of the engine's own checks; **Job status** (files complete? checks passed? review required — always; submission suitability — not assessed); requested vs exported plates; lease candidates and evidence; coordinate evidence (labels, controls, conflicts, correspondence, CRS/units, method, scale, rotation, residuals, check points); geometry fidelity of the written KMZ; classification coverage; accuracy ("not measured" against an independent survey); destination-profile checks (draft profile); index mapping with rejected index furniture; areas; two-way checks; decision log; runtime and memory |
| `DWG_CORRECTIONS.md` | what the drafter must fix, by plate / handle / layer, in simple language |
| `traceability.csv` | one row per handle per plate: DXF → layer → entity → feature → KMZ folder → year → cascade step → why |
| `new_signatures.json`, `review_previews/` | signatures nobody could name, with plates, handles and a preview picture — decide once, they become rules |
| `mapping_draft.json` | what was detected (plates, pillars, year colours) — edit and pass back with `--mapping` |
| `decisions.json`, `run_manifest.json` | decision log; input SHA-256, rule-library hash, parameters, SHA-256 of every output |

## The 15 steps (guide)

| Step | Module | Notes |
|---|---|---|
| 1 read + audit | `source.Drawing.read` | SHA-256, binary-DXF / recovery messages, layers, proxies |
| 2 plates + lease | `find_plates`, `lease.select` | frame = rectangle holding a PLAN title; sheet border excluded; identity from title, never from the number; lease from coordinates or independent evidence |
| 3 map regions | `cut_regions` | lease + 12 m; grid blocks / frames excluded with reason |
| 4 legend | `read_legends`, `_year_colours` | swatch left of label (or right, table style); composite swatches (tree + block frame) understood; year colours read from the coloured roman numerals |
| 5 pillars | `controls.py`, `read_pillars` | labels parsed → controls → corner correspondence; letters at corners; reference plate = the plate with the chosen lease and the most labels at its corners |
| units | `_guess_units`, `check_units` | frame-size guess, confirmed by the title-block area (m / mm / cm / ft); `$INSUNITS` is not trusted |
| 6 georeference | `align.match_rings`, `controls.calibrate`, `georeference` | every plate fitted to the reference lease (rotation + shift, bounded); rigid or similarity fit to UTM by policy; zone test |
| 7–9 classify | `classify.Classifier` | pre-passes → own swatch → sibling swatch → template rule → layer → block → label → zone → kinship → UNRESOLVED-PRESERVED |
| 10–11 build | `features.Builder`, `combined` | pits grouped + derived areas, year working C_N − C_(N−1) with the deepening rule, plantation blocks, pillar placemarks with ⚠ CONFLICT |
| 12 KML | `kml` | aabbggrr, 8 decimals, tessellate, clampToGround, outline width ≥ 2 |
| 13 SHP | `shp` | outer rings clockwise, read back and checked |
| 14 validate | `checks`, `kml.validate_kmz`, `shp.check_shp` | ledger + conservation, round trip against an independent fine read (blocks included), Krüger series, planar vs geodesic area, pillars both ways, shapefile read-back |
| 15 report | `report`, `preflight` | every check becomes an issue (🔴/🟡, kind source/output/review); verdict from all of them; DWG corrections; traceability |

## Rule library (one per drafting template)

`rules/default_template.json` holds the vocabulary (`features`: key, role, label regex, names),
structural rules (tree colours, dump/wall/M.S.Y. hatch patterns, pillar name pattern, legend
headings), `signature_rules` (named template rules, step 1t), `label_patterns`, `rl_text` and
`decisions` (human decisions: signature → feature, with `by`, `date`, `scope` = `drawing` (with the
drawing's SHA-256) or `template`, optional `plate_kinds`). A decision never overrides a plate's own
index: if the index shows the same signature as another feature, the index wins and the conflict is
logged. Copy the file for another consultancy's drafting style and pass it with `--rules`.
Automatic detection of which template a drawing follows is not implemented — choose the file.

## Mapping file (optional overrides)

Start from `mapping_draft.json`. Keys: `mine` (ml_no, mine_name, lessee, location, mineral,
lease_area_ha), `plates` (by title: plate_no, kind, year, lease handle, skip, legend list),
`pillars` (name → lat/lon), `year_colours` (ACI → year), `exclude_handles` (handle → reason),
`source_crs` (only when no pillar coordinates are printed).

## Tolerances

All in `params.py` (logged in every report): curve sagitta 0.02 m (finer for small curved rings so
the area error stays < 0.05 %), snap 0.3 m, pit join 0.5 m, label 3 m (12 m same colour),
kinship 2 m, same feature on two plates Hausdorff 0.5 m, round trip 0.05 m / 0.1 %, lease area 0.5 %.

## Tests

`tests/test_ibm_engine.py`: synthetic plans (metres, millimetres, rotated grid, rotated plate,
UTM drawing, shifted pillar letters, decoy ring, index furniture, invalid outline, degenerate hatch
islands), determinism, Krüger vs pyproj, rule-library learning, golden compare.
`tests/test_ibm_controls.py`: coordinate-label formats, square lease with an inner barrier (scale decides,
label positions orient), ambiguous symmetric lease, bounded matching (work limit, ambiguity, cancellation).
`tests/test_ibm_batched.py`: batched output byte-identical to the single pass, strict batches, ledger owning
every entity once (also outside all frames), cancellation in the scan / global step / a batch with the index
connection closed and no temporary files left, paper space ignored as in the single pass, memory never reported
as 0, the probe (also cancelled), POLYLINE / polyface / bulge boxes equal to ezdxf's, a large synthetic plan with
batches under the limit.
`tests/test_ibm_large_entities.py` (fixtures in `tests/ibm_bigent.py`): one enormous linked POLYLINE, one enormous
LWPOLYLINE, the same bytes as many small entities, huge bulged / curve-fit / OCS / 3D geometry, polyface records,
HATCH edge types, SPLINE, a LEADER through the bounded fallback (and one over it), a large BLOCKS section with
nesting and attributes, a large global-analysis skeleton, a plate over the batch size, a line crossing two
plates. Checks: identity and boxes against a complete ezdxf read, an identical index for 4 MB / 4099-byte /
1009-byte chunks, indexing memory flat as one entity grows (fresh process), cancellation inside a huge entity
(prompt, connection closed, nothing left) and in global analysis / pass A / pass B / merge, single pass = batched.
`tests/test_ibm_jobs.py`: fresh success, fresh failure, success → failure, success → fewer-plate success,
cancellation, publication failure, retry, atomic CURRENT.json. `IBM_ML242_DXF=...\ML242.dxf` adds the ML 242/2009 regression (areas to 4 decimals).
Approved submissions in `tests/golden/<mine>/` (`input.dxf`, `approved.kmz`, optional `score.json`)
form the golden set (guide 8.5).
