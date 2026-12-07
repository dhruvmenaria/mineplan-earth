# Follow-up to the guided UI integration: review before export, GUI/CLI rule parity, workflow polish

Branch `feat/review-previews-20261204`, from `integration/guided-ui-20261204` at `9803bb5`. Not merged or pushed. The work was done in a Linux cloud session, using Python 3.12 and Tk 8.6 under a virtual display. Nothing here was run on Windows or on the owner's real drawings.

## Problem

The check (pre-flight) already listed the unresolved signatures, so they could be reviewed before the first export. A row only said "this type, layer, colour and line type was not explained". Pictures existed only after an export made with overlay pictures, and those drew whole plates. A reviewer without AutoCAD could not decide from that, and nothing showed whether all objects of a style meant the same thing.

## What was inspected first

* `pipeline._signature_preview`, the export's preview. It draws every item of up to four plates in grey and the row's objects in red. That suits an export with overlays (overlay pictures cost about 640 MB on the 1.75 GB drawing). It is not suitable before export.
* The check's context:
  * The single-pass check holds the classified items in memory.
  * The batched check holds one batch's base drawing (texts, legends) and its plate stores, with an R-tree on item boxes, geometry loaded on demand through a bounded cache, and each record's box kept in memory.
  * Each unresolved item keeps its reason (`note`) and the index meanings that fit it (`cands`).
  * Each plate keeps its index rows with their swatch signatures.
* `rulebook.add_decision` refused a second decision for a signature even when the two were limited to different plate kinds. The classifier itself applies plate kinds.

## What was built

| Commit | Layer | Change |
|---|---|---|
| `2057dfe` | engine | `ibm_engine/review_evidence.py`, run by the check. It writes `review_evidence.json` and pictures into the check's own folder. Exports are unchanged. |
| `a9d5661` | engine | Two decisions for one signature conflict only when their plate kinds overlap. |
| `890cedf` | UI | The review panel shows the pictures and evidence and offers "Applies on". The loader attaches evidence to check and job reviews. |

For each row, the evidence records:

* **Objects and plates:** how many objects the row is, and on which plates.
* **Variants:** groups of the row's objects that differ in plate kind, shape (closed outline, open line, point, hatched area, symbol) or index meanings. Each variant has its length and area ranges and its reasons.
* **Ambiguity:** reported when objects differ in shape or in the index meanings that fit them.
* **Scope note:** when the objects lie on plates of different kinds. That is not a conflict by itself, and a decision can be limited to one kind.
* **Examples:** up to three, chosen deterministically to cover different variants and plates. Each has its plate and kind, shape, size, reason, index meanings, nearby texts and handle, and a window picture.
* **Plate overviews:** up to two, marking every object of the row.
* **Index entries** of those plates that share the row's colour, or its type and line type. These are listed and never chosen.

Pictures and evidence are made only for unknown signatures (rows), never for classified objects.

## Bounds and safety

* **No second read.** The drawing is not read again; only the check's in-memory items and plate stores are used.
* **Window size.** A window draws at most 2,500 objects. Beyond that it thins evenly in handle order and says so on the picture.
* **Overviews.** An overview marks at most 3,000 objects, from stored boxes, so no geometry is loaded for it.
* **Picture limit.** Pictures are made for the first 40 rows, most objects first. Rows beyond that keep their facts and say why they have no pictures.
* **Failures and cancel.** A picture that cannot be drawn is reported with its reason, and the check still completes. Cancel stops the check, which is recorded as cancelled with no evidence file.
* **Read only.** Geometry, coordinates, classification and the other check results are only read. The drawing is not changed; a test compares its bytes and modification time.
* **Same in both modes.** Evidence is identical in single-pass and batched mode on the synthetic plan. Batched evidence is merged per signature.
* **Exports unchanged.** Evidence is never written into an export. The export's own preview now draws through the same item helper (`review_evidence.plot_item`). An export with overlays from `9803bb5` and from this branch, on the same synthetic drawing, gives byte-identical files and pictures: 21 files and 7 pictures single-pass, 19 files and 5 pictures batched.
* **No parameter change.** No engine parameter was added, because a new one would change every job's configuration hash. `pipeline.preflight(evidence=False)` turns the evidence off.

Measured on a synthetic plan in this session: 21 MB, 6 batches, 24,000 unknown objects of one style, separate processes. The batched check took 56.1 s without evidence and 64.3 s with it, with peak memory 310 MB and 387 MB. The added memory is mostly the plotting library. Each overview reported "3000 of 4000 objects marked". This is not a measurement of the 1.75 GB drawing.

## How review works now

1. Choose the drawing; the check runs (automatically below 150 MB).
2. In Review, select a row:
   * The pictures show where the style occurs and close views of the examples. **Enlarge** opens a picture full size in its own window.
   * The evidence explains one object or many, the variants, a possible ambiguity, comparable index entries, each example's facts and texts, and the handles.
3. Assign a category only when sure, and limit it with **Applies on** if the meaning differs between plate kinds. Otherwise leave the row unresolved. The decision applies to every object of the style in its scope.
4. **Save decisions and export.** The first export already uses them.

After an export, the review of that job uses the evidence of the newest check in its output folder that **fits the job**:

* the same drawing content (SHA-256);
* the same engine and evidence version;
* the same configuration hash. This is the engine's own `config_hash` over the rule library and saved decisions as content, the mapping as content, and every processing setting. It is recorded by the check before anything runs, exactly as an export records it.

Correct handles are not enough, because the pictures, plate kinds, variants and "Applies on" choices come from the check's own plates and classification.

When no check fits, the pictures and evidence are withheld, and the review names what differs: drawing, engine, rule library or saved decisions (with the store revisions), mapping, or the processing settings that changed. It then offers **Run check again**. Evidence without provenance is never reused by a job; that includes files written by the first version of this feature. A check's own review always shows its own evidence. Saving decisions after a check therefore withholds that check's pictures from the next job until the check is run again with those decisions.

## Tests run in this session

| Test set | Result |
|---|---|
| `test_review_evidence.py` | 8 passed: same evidence in both modes, ambiguity, bounds, failed picture, export without evidence, cancel, drawing read only |
| `test_rulebook_plate_kinds.py` | 4 passed: both kept, overlap refused, covered and widened decisions, export with FENCE on year plates and WALL on the surface plan |
| `test_review_before_export.py` | 6 passed: evidence on check and job reviews, explanations without evidence, the panel's pictures, Enlarge and Applies on, and the guided journey with plate-kind decisions before the first export |
| Existing engine, window and review tests | 137 passed, 3 skipped (engine); 69 passed together with the new UI and review tests |

## GUI / CLI rule parity (`2a60b42`)

I chose the smallest explicit option: `--decisions` on `ibm-export` and `ibm-preflight`. An exported effective library was the alternative, but it would be a second copy to keep in step.

* **The option.** `--decisions user` uses the per-user store the app uses for the library's template. `--decisions PATH` uses a specific store file.
* **Same code as the app.** The rules are built by the app's code (`ibm_review.effective_rules`): the library's decisions first, then the store's in the order saved. That is the classifier's precedence. Drawing and template scope, source hashes, reviewer, date and plate kinds are kept as saved.
* **Sources shown.** The library, store, revision and counts are printed in the command output (`rules`) and recorded in `job.json` / `PREFLIGHT.json`. An explicit store is recorded too, so a rebuild uses the same one.
* **Without the option, nothing changes.** The rule library alone, as before, with no request recorded. A test compares its deliverables with a library-only engine run.
* **Refusals.** A store asked for but missing, a damaged or foreign store, and conflicting decisions are refused with the reason. Conflicting means the same signature, scope and drawing, overlapping plate kinds and different categories. Nothing is converted and no file is changed. The app refuses a conflicting store the same way; the classifier would otherwise silently apply whichever decision came first.
* **The two schemas stay separate.** The main converter's review rules are a different schema; they are not merged with these and are not read here.
* **Tests** (`test_cli_decisions.py`, 11 passed). The app's export path and the CLI give identical deliverables (KMZ, shapefile ZIPs, traceability, signature lists, decisions, corrections) and identical rules and configuration hashes, with `--decisions user` and with a store path. Also covered: the pre-flight naming its sources, a missing store, damaged stores (4 kinds), a conflicting store, and decisions limited to different plate kinds.

## Workflow polish (`22ff9ca`)

* **Context line.** A line above every guided step names:
  * the drawing;
  * the job, and whether it needs rebuilding;
  * the unresolved count (of the job, or of the check before an export);
  * unsaved review assignments;
  * the engine (experimental);
  * the rules (library + saved decisions and revision, or why they cannot be used);
  * the output folder.
* **Advanced.** On the Advanced page the line says that the main converter does not use the guided steps' rules and decisions, and that its coverage is not the guided result.
* **Results.** Results show the exact folder and Google Earth file each button opens.
* **Review row.** The decision controls fit one row at 1366 × 768. The redundant Preview button is gone; an export's preview picture shows in the picture area.

## Windows, DWG and large-file checks: still open

None of these could be run in this session, which has no Windows desktop, no installed DWG converter and none of the owner's drawings:

* actual 125 % and 150 % Windows display scaling, and the supported minimum size on a real display;
* the native Windows journeys: file picking, check, review with pictures and Enlarge, Applies on, save, rebuild, export, opening outputs, Cancel with its progress, elapsed time and activity text;
* the launchers (`Start MinePlan Earth.cmd`, `Setup or Repair.cmd`, `IBM Export (drop DXF here).cmd`, `Open Guided MinePlan Earth.cmd`);
* real DWG conversion with an installed ODA File Converter or LibreDWG;
* the full conversion of the 1.75 GB drawing, as a release check, and a check of that drawing with review evidence (time and memory);
* failed or cancelled jobs preserving the last successful output, on Windows. This is covered here by the synthetic tests of the guided steps and the engine.

The layout tests check that controls are reachable at the default, minimum and 1366 × 728 sizes under a Linux virtual display. They are not DPI validation.

## After the Windows validation of 4 December 2026 (`feat/preview-usability-20261204`)

The owner's validation of `d836924` was imported as `integration/review-previews-20261204` at `3979062`. It found:

* all 83 real deliverables and the 4 traceability files identical;
* the Windows suite at 544 passed, 2 skipped;
* the real Mitra check giving 17 rows, 287 objects and 59 pictures.

It listed five follow-ups. This branch takes up the first three:

| Commit | Change |
|---|---|
| `bf19fbc` | **Tk teardown.** A closed review panel frees its Tk variables, pictures and zoom view at once on the Tk thread. Before, the garbage collector could free them later in a worker thread, giving the "Variable.__del__ … main thread is not in main loop" warning seen on Windows and Linux. The plate-kind journey and a new test fail on the old code with that warning treated as an error, and pass now. The 63 window and evidence tests pass with that setting. |
| `6a0f00b` | **Vertex limits for review pictures.** An object is drawn with at most 20,000 vertices; beyond that, every k-th vertex is drawn. A picture holds at most 200,000 vertices; objects that do not fit are left out. Both are said on the picture and recorded per example. Drawing only: geometry, measures and classification are unchanged, and the export's own preview still draws every vertex. When a row gives fewer than three examples, its longest and shortest objects are added. |
| `a2dff59` | **Detailed copies.** Each review picture is also saved at twice the detail (`_large.png`) for zooming. |
| `15e21b1` | **Zoom view and panes.** Enlarge opens a zoom view: Fit, 25 %–400 %, mouse wheel, drag, Esc. Panes are allocated by the pictures' square shape, so at 1366 × 728 the evidence column grows from about 360 to about 455 px. The caption has its own line. |

Exports with overlays remain byte-identical to `9803bb5` on the shared synthetic drawing: 21 files and 7 pictures single-pass, 19 files and 5 pictures batched. This was checked after `6a0f00b`; the later commits do not touch the export path.

Measured on synthetic drawings in this session, each run in a separate process. These are not measurements of the 1.75 GB drawing.

| Drawing | Check without evidence | Check with evidence |
|---|---|---|
| One 300,000-vertex polyline plus 2,000 small objects of one style, single pass | 6.6 s, 242 MB | 7.6 s, 240 MB. Every picture drew 20–26 thousand vertices, the huge line simplified. |
| 21 MB, 6 batches, 24,000 unknown objects of one style | 62.5 s, 310 MB | 82.2 s, 398 MB, 8.3 MB of pictures. Before the detailed copies the same drawing measured +8.2 s and +77 MB; part of the difference is machine variance. |

Still open from the validation:

* **Windows scaling.** Actual 125 % and 150 % Windows display scaling.
* **The 1.75 GB drawing.** A complete check of it with evidence: time, memory and cancellation during the picture stage. The owner's PC had little free memory during validation, so this needs a quiet machine.
* **DWG.** Real DWG conversion with an installed backend, and a clean-machine setup.
* **Shared styles.** A shared style can still mean different things on one plate kind. Plate-kind scope cannot split such objects: leave them unresolved until there is a supported narrower decision or corrected source evidence.

## Fixes of 7 December 2026 (`fix/holes-and-labels-20261207`, from `bb8e299`)

The owner's verification of `bb8e299` confirmed two defects. Each fix has its own commit and regression tests that fail on the old code.

| Commit | Defect | Fix |
|---|---|---|
| `6f381d7` | **Round trip.** The check compared a written polygon with its source by the outer rings only. A moved hole was never seen. A missing or added hole was seen only through a large area change. | Holes are paired one for one (`checks.hole_differences`). The check reports holes not written, holes added and holes moved. Polygons without holes are checked as before. |
| `fe28a54` | **Verifier.** A missing or added hole close to the outer ring stayed within the outline tolerance and was reported as matched. No finding named a hole. | Holes are paired one for one in metres. A missing or added hole is a change; a hole moved beyond the tolerance is a change. The finding says which. |
| `4f415cc` | **Batched evidence labels.** Each batch lettered its examples from A. The merge relettered and dropped examples, so pictures, metadata and overview boxes disagreed. | A label is given once, from a count per style shared across batches, and the merge keeps everything as drawn. A style gets at most 9 examples and 4 overviews. Evidence schema /3: jobs do not reuse older evidence. |

Exports with overlays are still byte-identical to `9803bb5` on the shared synthetic drawing (21 files and 7 pictures single-pass, 19 files and 5 pictures batched). The hole checks can change check results on real drawings whose written holes differ from their source; that is the intended effect, and each such result should be looked at.

### Running the 1.75 GB export without interruption

The last attempt reached batch 6 and recorded no completion. An engine failure writes `failed` and `RUN_FAILED.md` into the job, and a cancel writes `cancelled`. A job left at `running`, with `CURRENT.json` unchanged, means the process was stopped from outside: a tool's command time limit, the session ending, sleep, or the memory of the machine. The full export ran for about 35 minutes and peaked at 2.3–2.6 GB of working set on earlier runs.

To run it unattended on Windows, in the worktree, with nothing else heavy running:

```
Start-Process -FilePath .\.venv\Scripts\python.exe -ArgumentList 'cli.py','ibm-export','<drawing.dxf>','<new output folder>' -RedirectStandardOutput big_export.log -RedirectStandardError big_export.err -WindowStyle Hidden
```

The engine's stage lines go to `big_export.log`. When the run ends, the JSON result is the last thing printed. The outcome is in `<output>\LATEST_ATTEMPT.json` and the job's `job.json`.

## Not established, and next

**Windows follow-up:** the later [independent validation](PREVIEW_USABILITY_WINDOWS_VALIDATION_20261204.md)
records the Windows tests and real-drawing comparisons. It also corrects the original vertex-limit claim above:
`6a0f00b` could exceed the advertised limits for long and multipart objects, and did not budget outlines. The
integration now shares hard budgets across paths and outlines instead of using every-k-th sampling. The viewer
also fits after its Windows viewport is sized. The remaining large-drawing, display-scaling and accuracy limits
are described in that validation report. The bullets below describe what was unestablished when this branch
was first sent.

* **Not tested on Windows.** No real drawing, Windows display, 125 % or 150 % scaling, or the 1.75 GB drawing was tried with this branch. These need the owner's PC.
* **Real drawings.** The owner's comparison script should be rerun on Mitra, SHIVSHANKAR, 03-2020 and updated.dxf. Exports are expected to stay byte-identical, because evidence is written only by checks. The 17 Mitra rows (287 objects) are the first real test of how useful the pictures are.
* **Pictures at 1366 × 768.** Pictures are scaled down to fit at this size; Enlarge shows them full size. An option for larger review pictures may be wanted after real use.
* **Narrower decisions.** Decisions can be limited by plate kind. Two meanings of one style on the same plate kind cannot be split by a decision. The row is then left unresolved and the drawing should be corrected, as the evidence says.
* **No accuracy shown.** Evidence helps a person decide. It does not show that a decision is right. Classification and geographic accuracy remain unmeasured.
