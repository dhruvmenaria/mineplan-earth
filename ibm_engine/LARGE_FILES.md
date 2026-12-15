# Large drawings — batched mode (engine 1.4.0)

**What is bounded now, and what is not**

| Stage | Memory depends on | Status |
|---|---|---|
| 1–2 indexing (one read of the file) | nothing in the drawing — not the file size, not the size of the largest entity | **fixed in 1.4.0** (engine 1.3 held a whole entity: 2.3 GB for one 68 MB POLYLINE) |
| 3 global analysis | the skeleton: ~2 KB per text, ~40 bytes + 32 bytes per vertex of a large closed POLYLINE ring | **narrowed and compacted in 1.4.0**; still grows with the number of texts |
| 4 pass A / pass B | the batch, and a batch holds at least one whole plate | **not bounded within a plate** — splitting one plate is not implemented |
| 5 merge | small (records on disk) | bounded |

Output is byte-identical to the single pass on every drawing compared (synthetic fixtures and the four real
drawings here). **Your 1.75 GB drawing has not been run here** (not available), and nothing has been run on
Windows here. Synthetic results below show behaviour with the same structures; they are not a validation of
that drawing.

## When it is used

`batched_mode = "auto"` (default): files above `batched_above_mb` (150 MB) go through batched mode, smaller
files through the single pass. `"batched"` / `"single"` force one (`cli.py ibm-export … --mode batched`).
The job records the mode in `job.json`, `run_manifest.json` and the QA report. The single pass still refuses
files above `max_file_mb` (300 MB) when forced.

## How it works

| Stage | What |
|---|---|
| 1 stream index | One read of the file by a **stateful streaming parser** (`ibm_engine/dxfscan.py`): SHA-256 of every byte, the section map, the layer table, the block table and one SQLite row per model-space entity (type, handle, layer, colour, linetype, byte range, vertex count, flags, conservative box, how it was measured). Tags are consumed once, per 4 MB chunk, by small per-entity state machines that keep only what the row needs — see the table below. Paper-space entities (group 67 = 1) are counted, not indexed, as in the single pass. |
| 2 block boxes | INSERT / DIMENSION boxes from the block table read in the same pass: block extents = the block's own entities plus nested inserts (resolved recursively, a block inside itself is cut). No second read, no ezdxf load of the BLOCKS section. |
| 3 global analysis | A **skeleton** DXF chosen from the index with a recorded reason — texts (titles, mine details, coordinate labels, pillar letters) and closed or nearly closed 2D / 3D polylines (frames, lease candidates), the only entities the global steps read; open polylines, other types and polygon / polyface meshes are left to the batches. POLYLINEs of ≥ 100 vertices are written in compact form (as LWPOLYLINE with the same handle, layer, colour, linetype, closed flag and the same x, y vertex strings and bulges — ezdxf keeps 40 bytes a vertex instead of ~1 KB per VERTEX entity); this copy is used for analysis only, never for exported geometry. The skeleton carries only the block definitions its entities use (none). The normal global steps then run: plates, units, mine information, lease candidates and selection, coordinate labels / controls / correspondence, plate alignment, georeferencing; their result is frozen before any feature geometry is read. |
| 4 batches | Plates are grouped by the source bytes that meet their frames (`batch_mb`, default 60). Each batch's subset DXF copies the **raw bytes** of every entity whose box meets a batch frame (1 % margin), plus entities without a box, and **only the block definitions those entities can use** (INSERT / DIMENSION names and everything nested in them; all definitions when an entity of a type that can refer to blocks in other ways is present, e.g. LEADER). Pass A reads each batch's index (legend) and map regions; pass B classifies, builds, writes and checks the batch's plates with every other plate as context (no entities). An entity belongs to exactly the plate that owns it in a single pass; elsewhere it is `foreign`. |
| 5 merge | Plate KMZs (self-contained, one per plate), combined KMZ and shapefiles (when built), `traceability.csv` in single-pass order, the ledger (every indexed handle exactly one disposition — exported, excluded with reason, not converted with reason, outside every plate; duplicates and missing entities fail the check), issues, the four statuses, `run_manifest.json` (source hash, engine, parameters, batches, output hashes) and a summary report; per-batch reports in `batches/batchN/`. |

### How each entity is measured while streaming

| Entity | Kept while reading | Box |
|---|---|---|
| POLYLINE → VERTEX … → SEQEND (2D, 3D, curve-fit, spline-fit) | vertex count, first / last vertex, flags, elevation, extrusion, the bulge waiting for the next vertex, running box, largest width | exact: vertices + the exact box of every bulge arc (widened by 0.1 % of the radius — CAD and ezdxf draw arcs through Bezier curves) + half the largest width; 2D polylines built in their OCS and carried to world coordinates; curve-fit / spline-fit: all stored vertices (control points included — conservative) |
| polyface / polygon mesh | the same; face records (flag 128 without 64) carry no position and are skipped | vertices |
| LWPOLYLINE (one record, any size) | the same, fed tag by tag across chunks | as above |
| LINE, POINT, 3DFACE | — | points |
| TEXT, MTEXT, ATTDEF, ATTRIB | — | insertion point (as the engine places texts) |
| ARC, CIRCLE | centre, radius, angles, extrusion | exact arc / circle box (OCS → world) |
| ELLIPSE | centre, major axis | centre ± major axis (conservative) |
| SPLINE (non-rational, with control points) | — | control points + fit points (the curve lies in the control hull) |
| SPLINE fit-points-only or rational | the record, up to the buffer cap | ezdxf (control-point hull and flattened curve) |
| HATCH | path state | polyline paths with bulges; line, arc (centre ± r), ellipse (centre ± major), spline (control + fit points) edges; elevation point and pattern data skipped; OCS → world |
| INSERT + ATTRIB … + SEQEND | block name, insertion point (OCS → world), scale, MINSERT grid, box of attribute positions | after the scan: circle around the insertion point holding the scaled block extents |
| DIMENSION | geometry block name, definition points | after the scan: the geometry block's extents (or the points) |
| anything else (LEADER, MLINE, IMAGE, ACAD_TABLE, MULTILEADER, proxies …) | the record, up to `BUFFER_CAP` (8 MB) | ezdxf. **Larger record: not kept**, no box, sent to every batch (never dropped), reason recorded, counted in the report |

Every value that cannot be read marks that entity unmeasured (no box → every batch) instead of stopping the
scan. The index records how each box was measured (`streamed` / `ezdxf` / unmeasured with the reason).

**Cancellation** is checked between chunks (every 8 MB), so it is as prompt inside one huge entity as anywhere
else; also every 20 000 entities while writing a subset (and per chunk while writing a compact POLYLINE), between
the global steps, between stages and batches and inside the per-plate steps. On success, failure and
cancellation the SQLite connection is closed first, then `jobs/<id>/batch_work/` is removed (with retries —
Windows keeps an open file locked); if it still cannot be removed the log says so. An ezdxf call on one buffered
record (≤ 8 MB) cannot be interrupted midway; it takes about a second at most.

**Whole-file reads** (a batch file, a tile, the single-pass drawing, pre-flight, plan detection, legend learning)
go through `dxf_read.readfile`. It reads like `ezdxf.readfile`, but checks the cancel before every 1 MiB of the
file and after every 2,000 entities it builds, and logs progress at most every 5 s. A cancel there is never
taken for a damaged file, so it does not start ezdxf's recovery read. Before 3 December 2026 a cancel during a
read waited for that read to finish: about 5 s for a 28 MB drawing, and up to one tile read (about 6 s) per
check in the 1.75 GB drawing's tile stage. Measured afterwards: at most 0.14 s on three drawings of 11–27 MB,
and 0.04–0.10 s in the 1.75 GB drawing's pre-flight. These figures hold for those drawings; they are not a time
limit. One entity is always built whole, so a very large one (a polyline or hatch with millions of vertices, a
huge MTEXT) delays the next check by its build time, and ezdxf's final set-up after the entities (about 8 % of a
read) has no check: a cancel there is raised when it ends, before the drawing is used. The entity checks use
ezdxf internals; `dxf_read.ENTITY_CHECKS` says whether the installed ezdxf supports them (tested for the pinned
1.4 series), and without them a warning is given and only the chunk checks remain.

### Global analysis: what was changed for very large rings

* Skeleton narrowing and compact POLYLINEs (above).
* Candidate rings of more than 5 000 vertices are stored as two float arrays (16 bytes a vertex instead of ~100
  for a list of tuples), read back as exactly the same floats.
* Their copy-detection fingerprint is kept as a SHA-256 of the same canonical form (equal digests ⇔ equal forms).
* The barrier test (a ring drawn at a constant distance inside another) offsets the outer ring inward; for dense
  rings GEOS needs memory far beyond their size (~400 MB at 10 000 vertices). Rings over
  `lease_barrier_max_vertices` (2 000) are not offset; this is recorded in the lease report, every other clue is
  still evaluated for them. A lease boundary is not such a ring.
* Pillar letters at ring vertices: for large rings, numpy narrows the letters within reach block by block and the
  exact loop decides — same result as before.

Results on the four real drawings are unchanged by these (identical to v5.1, see below).

## Pre-flight of a large drawing

`cli.py ibm-preflight big.dxf --out out_root` (and the app's pre-flight button) use batched mode above 150 MB, as
conversion does. They run the streaming index, global analysis, batch plan and pass A, and then per batch the same
reading (tiles), context and classification as pass B, followed by the drafting checks. Nothing is written but the
corrections list and `PREFLIGHT.json` in `out_root/preflight/<id>/`. The temporary index and subsets are removed on
success, failure and cancellation. Each batch reports only its own share of the whole-drawing facts (entities on
layer 0, pillar and index blocks, financial-year text); they are added up and the items are listed once.

A pre-flight does not run the output checks (see `PREFLIGHT_CHECKS` in `pipeline.py`): on the 1.75 GB drawing it
listed no 🔴 item, while the full export listed 12 closed outlines that are invalid in the drawing itself. The
window, the CLI, the corrections list and `PREFLIGHT.json` say that zero 🔴 items in a pre-flight are not clearance
for export.

## Stage-by-stage probe

```
python cli.py ibm-large-probe big.dxf probe_out --until index|global|plan|passA [--batch-mb 60] [--strict-batches]
```
runs batched mode up to that stage and writes `PROBE_REPORT.md` / `probe.json`: per stage time, working set
before / after, sampled stage peak, process peak, private memory after and its stage peak, and what the stage
processed (bytes read and entities indexed — also for an interrupted stage —, skeleton entities and MB, compact
POLYLINEs, block definitions kept, subset entities and MB); file sections, entity types, how boxes were measured,
unmeasured entities, the 10 largest entities; the skeleton and why it holds what it holds; per plate the source
MB meeting its frame, entities, MB by type and its largest entity; the batch plan, plates larger than the batch
size on their own, and a rough memory guide per batch (an average, labelled as such — not a limit). Ctrl+C stops
it cleanly and still writes the report; nothing is published.

**Memory** is measured without extra packages (`ibm_engine/memory.py`): Windows working set, peak working set,
commit charge (private) and its peak through `K32GetProcessMemoryInfo`; Linux RSS, `VmHWM` (peak of this process
image — `ru_maxrss` would carry over a parent's peak) and `RssAnon` (private resident). A sampling thread (0.2 s)
gives each stage its own peaks. A value that cannot be read is "not measured", never 0.

## Measured (this sandbox: 2 CPUs, 8 GB RAM, Python 3.12, Linux; each run in its own process)

### Indexing memory as one entity grows (synthetic fixtures: a small plan + one entity)

| Fixture | File | Engine 1.3.1 (v5.1): time, peak | Engine 1.4.0: time, peak |
|---|---|---|---|
| one POLYLINE, 50 000 vertices | 6.8 MB | 0.9 s, 254 MB | 1.0 s, 155 MB |
| one POLYLINE, 200 000 vertices | 27 MB | 11 s, 939 MB | 2.2 s, 161 MB |
| one POLYLINE, 500 000 vertices | 68 MB | 72 s, 2 352 MB | 4.9 s, 163 MB |
| one POLYLINE, 500 000 vertices, a bulge on every third | 69 MB | — | 5.7 s, 165 MB |
| one LWPOLYLINE, 200 000 vertices | 5.6 MB | — | 0.7 s, 166 MB |
| one LWPOLYLINE, 2 000 000 vertices | 55 MB | 12 s, 1 724 MB | 3.8 s, 174 MB |
| 280 000 small LWPOLYLINEs (same order of bytes) | 74 MB | — | 9.2 s, 153 MB |
| one HATCH, 500 000 bulged boundary vertices + edges | 18 MB | — | 2.6 s, 180 MB |
| one SPLINE, 300 000 control points | 14 MB | — | 1.6 s, 187 MB |

About 70 MB of each peak is the Python process with its libraries loaded; the rest (~80–110 MB) is the chunk
being parsed and SQLite's cache, whatever the entity. The real drawing's largest entities in its first 180 MB
were POLYLINEs of 14–33 MB; v5.1 held such an entity whole.

### Global analysis with very large closed rings

| Fixture | Engine 1.3.1 | Engine 1.4.0 |
|---|---|---|
| plan + one closed POLYLINE ring of 250 000 vertices (33 MB) | index 1 217 MB; global analysis **failed** at 3.8 GB (GEOS out of memory, run under a 6 GB limit) | index 164 MB; global 6.5 s, 167 MB (skeleton file 7 MB) |
| plan + six closed rings of 200 000 vertices + 60 000 texts (177 MB) | — | index 12 s, 166 MB; global 41 s, 356 MB |

The 60 000 texts account for most of the second case (~2 KB per text in ezdxf): texts are not narrowed further
(their content decides plates, mine details and coordinates). The probe reports the skeleton size.

### Whole files

| Drawing | Result |
|---|---|
| ML 242 (2.9 MB), SHIVSHANKAR (5.3 MB), Mitra (11 MB), updated.dxf (52 MB) | batched = single pass: 25/25, 17/17, 25/25, 20/20 identical files; single pass identical to v5.1 on all four |
| synthetic 1 814 MB, 2 976 230 entities, probe to the batch plan | index 148 s (12.6 MB/s), process peak 230 MB (v5.1: 135 s, 308 MB); 8 plates of 218–229 MB |
| synthetic 317 MB, 520 230 entities, strict batches (8 batches of 38–40 MB), full run | 21 min, process peak 1 688 MB (v5.1: 19 min, 1 652 MB); all checks passed; ledger 520 230 = 520 230; index 24 s / 161 MB, pass A ~24 s / 404 MB, pass B ~125–140 s / 1.62–1.69 GB per batch. The working set *after* each pass-B batch rose from 0.90 to 1.20 GB over the 8 batches while the per-batch peak did not rise (freed memory the allocator kept; not investigated further) |

### The limit that remains: one plate is converted whole (pass A / pass B)

| Plate content (fixture) | Pass A: start → peak | Pass B: start → peak | Pass B time |
|---|---|---|---|
| one open POLYLINE, 200 000 vertices (27 MB) | 120 → 364 MB | 158 → 601 MB | 26 s |
| one closed POLYLINE ring, 250 000 vertices (33 MB) | peak 433 MB | peak 857 MB | 64 s |

Pass B added about 16 MB of memory per MB of that POLYLINE (ezdxf keeps ~1 KB per VERTEX entity; classification,
KML and checks add their own copies). A plate holding several such polylines needs several GB. An experiment that
read those POLYLINEs in the compact form in pass A / B too cut the 27 MB case to +35 MB (pass A) and +263 MB
(pass B), but it changes the entity type written in KMZ descriptions and `traceability.csv` (LWPOLYLINE instead of
POLYLINE), so it is **not enabled**; it is a candidate for the within-plate work.

## Tiled reading (default in batched mode, December 2026)

Batched mode reads each batch as a small **base drawing** (texts, proxies, unmeasured entities and every entity
near a legend heading) plus **tiles** of its remaining geometry (`tile_mb`, default 16 MB). Each tile is loaded,
its entities are disposed and built into an on-disk plate store, and it is released before the next one. The
resolution cascade then runs unchanged, in handle order, over compact records with geometry read back on demand
(`plate_store.py`; see `docs/WITHIN_PLATE_INVENTORY.md`). Deliverables are byte-identical to whole-batch reading.

* On by default for batched mode; it switches the plate store on. Opt out: `ibm-export … --no-tiles` (or the
  app's "Low-memory tiled reading" box). `--tile-mb` sets the tile size. The log, the QA report ("Memory
  settings") and `run_manifest.json` (`params`) record the effective settings.
* 1.75 GB drawing, strict batches, overlays off: pass A peak 425 MB; full export 24 minutes, peak 1.9 GB (set by
  the two-way checks of the largest plate).

## Limits that remain

* **A plate's output is built whole.** Reading is bounded by tiles, but each plate's placemark tree, KML text,
  two-way checks and overlay picture are still built for the whole plate in memory. A single entity is read whole
  inside its tile (the 32 MB POLYLINE of the 1.75 GB drawing). The probe shows every plate's source size and
  largest entity before a conversion.
* Global analysis grows with the number of texts (~2 KB each) and with the vertices of closed rings (compact).
* Strict batching (`--strict-batches`) does not produce the combined KMZ and the year (Working / Dump)
  shapefiles; the report says so (🟡), and with year plates present the file set is reported **incomplete** with
  that reason (`statuses.files.omitted`) — a strict package is never presented as the full deliverable set.
* A framed sheet whose only text mentioning PLAN is title-block wording (certificate, QP line) is a sheet
  without a plan title (sections, notes): listed in the report and the manifest (`non_plan_sheets`), its
  entities recorded as sheet content, not counted as a failed plate. A real plan plate that cannot be matched
  still fails 🔴.
* Relational features built from huge entities cost CPU: pit outlines are unioned and snapped together (a
  synthetic case with thousands of dense lines classified as pits took minutes); the round-trip check reprojects
  every output vertex in Python (~45 µs a vertex).
* An entity of a type without a streaming parser that is larger than 8 MB has no box and is read by every batch.
* Every subset is read twice (pass A and pass B). Disk: subsets ≈ plate content plus overlap; deleted at the end.
* DXF without entity handles (some R12 files) and binary DXF are refused in batched mode.

## Windows validation, in the review's order

From the app folder (PowerShell). `$F` is the drawing; each probe writes `PROBE_REPORT.md` into its folder.

```
$F = "C:\Users\Dhruv\OneDrive\Desktop\17-11\BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf"
.\.venv\Scripts\python.exe -m pytest tests -q -rs                                              # Windows suite
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_1_index  --until index              # 1. indexing only
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_2_global --until global             # 2. + global analysis
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_3_plan   --until plan --strict-batches   # 3. + plate sizes, batch plan
.\.venv\Scripts\python.exe cli.py ibm-large-probe $F probe_4_passA  --until passA --strict-batches  # 4. only if step 3's plates fit
.\.venv\Scripts\python.exe cli.py ibm-export $F out_big --mode batched --strict-batches        # 5. only if step 4 fits
```

* Cancellation: press Ctrl+C during step 1 — the report shows the stage as INTERRUPTED with the bytes read, and no
  `probe_work_*` folder is left. In the app, Cancel does the same for a job (`jobs/<id>/batch_work` removed).
* At this sandbox's 12–15 MB/s, step 1 on 1.67 GB takes 2–3 minutes; a two-minute time limit may still be too
  short. On the fixtures here its process peak stayed under 250 MB whatever the entity size.
* Step 3 lists every plate's source MB, MB by type and largest entity: a plate of hundreds of MB, or a plate
  with many large POLYLINEs, will need memory in pass A / B in proportion (see the table above) — that is the
  remaining within-plate limit; please send `PROBE_REPORT.md` of steps 1–3.
