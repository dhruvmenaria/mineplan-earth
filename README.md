# MinePlan Earth

[![Tests](https://github.com/dhruvmenaria/mineplan-earth/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/dhruvmenaria/mineplan-earth/actions/workflows/tests.yml)

**Dhruv Menaria**

**Moving to another PC:** follow [NEW_PC_SETUP.md](NEW_PC_SETUP.md). [Current integration status](docs/PROJECT_STATUS_20261215.md) records the reviewed changes and the unfinished large-file check. Original data and private saved decisions must be transferred separately.

**Two workflows in one window.** *CAD drawing → KML/KMZ* (below) and *Drone survey → KML/KMZ*. The drone-survey
workflow implements milestone M1 of the [drone-survey roadmap](docs/ORTHOMOSAIC_ROADMAP.md): a read-only image viewer
with bounded pan/zoom, the image's declared positioning (or image-space mode without it), a manually drawn and
reviewed point/line/polygon layer, and KML/KMZ export of accepted features. It needs the optional
`requirements-survey.txt`. No AI, no upload; segmentation and automatic proposals (M2/M3) are not implemented. Details:
[survey M1](docs/SURVEY_M1_20261215.md) and the user guide.

## Everyday use: the guided steps

The main window opens on the steps in the left column: five for a CAD drawing, three for a drone survey image. Short
guide: `docs/USER_GUIDE.md`.

1. **Drawing**: choose the DXF (or a DWG, with an installed ODA File Converter or LibreDWG `dwg2dxf`). The drawing is
   only read. The output folder defaults to `<drawing>_IBM_KMZ` beside it.
2. **Checks**: the drawing is checked automatically below 150 MB; larger drawings start when you press
   **Check drawing**. You get the plates found, 🔴 / 🟡 items and the corrections list. A check is reused while the
   drawing, rules, decisions, mapping and options are unchanged.
3. **Review**: the objects neither the plate index nor the rule library explains, from the check (before the first
   export) or from the shown export, with evidence and, after an export with overlay pictures, a preview. Selecting
   rows decides nothing: assign a category to the rows you are sure about, then **Save decisions and export** (or
   **… and rebuild export**).
4. **Export**: **Mining plan package** made by the **experimental** IBM engine (KMZ per plate, combined all-year KMZ,
   shapefiles, QA report, corrections, traceability). It is the default of the guided steps only **provisionally**,
   until its outputs have been validated on representative drawings. Processing options are under *Advanced
   processing options*. With strict batches on, the app lists what will be left out before it starts.
5. **Results**: separate answers for completeness, unresolved items, issues, internal checks, coordinate evidence,
   independent accuracy (not measured), professional review (required) and submission suitability (not assessed).
   After a review save it says **Results need rebuilding** until the rebuild succeeds; the previous job stays.

Review decisions are kept per user (`%APPDATA%\MinePlan Earth\ibm_rules\<template>.decisions.json`); rule-library
files, including the shipped `ibm_engine/rules/default_template.json`, are only read. The command line uses them only
when asked: `cli.py ibm-export plan.dxf out --decisions user` (or `--decisions path\to\store.json`, also for
`ibm-preflight`) builds the same rules as the app, prints the library, store and revision used, and records them in
the job; without `--decisions` the command line uses the rule library alone, as before. A missing, damaged or
conflicting store is refused. **Advanced** holds the main
(legacy) converter with every earlier tool: layers, CRS, coordinate controls, AI review, government and grouped
exports, verification and the IBM window. Its coverage figure belongs to that converter and does not include the
review decisions made in the guided steps.

### IBM mining plan — deterministic engine (no AI) — EXPERIMENTAL

Status: experimental and template-specific. The guided steps use it for the Mining plan package and say so on the
Export step; that default is provisional until representative drawings have been validated. The existing converter
is unchanged (Advanced) and nothing is routed through the engine silently. Engine 1.2.0 was run end to
end on four real drawings (ML 242/2009, Mitra, SHIVSHANKAR, updated.dxf) — results and limits in
`ibm_engine/REVIEW_RESPONSE.md`. 03-2020, SHRI NATH and Rampal have not been run.

Button **IBM mining plan (all plates)**, `IBM Export (drop DXF here).cmd`, or
`cli.py ibm-export plan.dxf out_folder`. Every run gets its own `out_folder/jobs/<job id>/`;
`CURRENT.json` points to the last successful job and moves only after all checks finished
(a failed or cancelled run never replaces it). Outputs: one KMZ per plate, the combined all-year KMZ,
WGS 84 shapefiles, `QA_REPORT.md` with four separate statuses (files complete / checks passed /
professional review required / submission suitability — not assessed), lease and coordinate evidence,
`DWG_CORRECTIONS.md` and `traceability.csv` (one row for every modelspace handle). The lease is chosen
from the printed coordinates (or reported as not established), plates are aligned with bounded,
cancellable matching, and coordinate labels are parsed with the same parser as the existing converter.
Unknown symbols are never guessed. Drawings above 150 MB are processed in **batched mode** (streamed index whose
memory does not depend on entity size, plates in batches, same output bytes as a single pass on every drawing
compared; tiled within-batch extraction is available): `ibm_engine/LARGE_FILES.md`.
Details: `ibm_engine/README.md`.

Version 0.23.0 adds bounded grouped AI review and a real accuracy-measurement workflow.

- **Connected groups:** candidates must share plate, original CAD layer, full style
  and source year, and touch within 0.01 drawing units. At most 40 explicit source
  objects form a case. Conflicting legend meanings prevent grouping. Polygons,
  text and disconnected same-style objects remain individual cases. No snapping
  or geometry editing is performed. Largest groups are reviewed first.
- **Explicit approval scope:** `C1 ×40` means approval applies to those 40 listed
  objects, not every same-colour object. Group rules store the explicit handles,
  style/layer/year guards, evidence-package ID, model/provider where available,
  explanation and model confidence. They remain tied to the source SHA-256.
  Existing entity rules still work; direct entity decisions override group decisions.
- **Evidence:** mining terms such as crusher, weighbridge, magazine, sump, ramp,
  check dam and forest survive redaction. Unknown names, non-Latin labels and
  geographic coordinate pairs stay withheld. Crops highlight the target in cyan;
  that overlay is not a CAD source colour. AI context and legend candidate lookup
  use plan-local STRtrees. Legends support multiple text columns and additional
  headings including REFERENCES, SYMBOLS and CONVENTIONAL SIGNS.
- **AI contract:** requests use category enums, explicit assign/abstain decisions
  and LOW/MEDIUM/HIGH confidence tiers. Assignments must cite target E0. Claude
  uses `strict: true`; both provider responses still pass local validation.
  Abstained, omitted and rejected cases are counted separately. Confidence tiers
  are model judgements, not measured probabilities; nothing is autoaccepted.
  Network requests are capped at 20 cases/images; the default remains 12 cases.

Offline preparation on the supplied drawings found 12 cases covering 201 unresolved
objects for SHIVSHANKAR, 131 for updated, and 56 for mitra mine. These counts
measure grouping opportunity, not correct AI classifications or future costs.
Grouped prompts/strict responses are tested with mocked transports; no new live
model-quality benchmark or paid request was run for this release.

### Independent classification benchmark

Under **More options**, choose **Create accuracy sample**. This creates a random
sample of up to 100 extracted records, PNG target previews, a private JSON
manifest and a `.labels.csv` template. An independent mining reviewer fills
`reference_category` and `verified_by` in the CSV after checking the source/legend.
No reference category is prefilled from an AI suggestion or saved approval.
Use canonical `category_choices` in the JSON where appropriate. Keep the sample
files private; this workflow does not upload them.

Choose **Score verified sample** to compare fresh predictions. It reports accuracy,
precision among assignments, abstentions, per-category precision/recall and
reference completeness. Unlabelled samples produce **not measured**, not 100%.
Samples with saved review rules are flagged as human-assisted. Source-hash or
object-identity mismatches fail rather than silently reusing stale references.

For a declared drawing holdout, use the CLI and list every drawing used to tune
or train rules/models. Split by whole drawing/source hash, not random entities:

```powershell
.\.venv\Scripts\python.exe cli.py benchmark-sample "C:\Plans\new.dxf" output\reference.json --count 100
# Independently fill output\reference.labels.csv, then:
.\.venv\Scripts\python.exe cli.py benchmark-score output\reference.json output\accuracy.json --training-source "C:\Plans\training.dxf"
```

No independently verified mining reference labels have been supplied yet, so no
new real-world accuracy percentage is claimed. The benchmark measures sampled
classification only, not georeferencing accuracy or regulatory approval. Broad
style promotion, automatic acceptance from model agreement, automatic boundary
repair, and learned local classifiers are not enabled. Right-side swatches and
multi-colour composite-symbol inference still need representative test drawings.

### Accuracy against independent references (delivered exports, including the IBM engine)

`reference_accuracy.py` (also `cli.py accuracy …`) measures a **delivered** export (an IBM engine job's `output`
folder, or a legacy KML/KMZ) against references that come from outside the tool. It never invents a reference.
With no signed labels or no independent checkpoints it reports "not measured".

```powershell
# Classification: blind, stratified sample (the labels CSV never shows the tool's category)
.\.venv\Scripts\python.exe cli.py accuracy class-sample "out\jobs\<id>\output" refs\mitra_labels --total 150
#   give the reviewer refs\mitra_labels.labels.csv + .INSTRUCTIONS.txt; keep refs\mitra_labels.json private
.\.venv\Scripts\python.exe cli.py accuracy class-score refs\mitra_labels.json --out refs\mitra_class_report
#   later engine version, same drawing, same labels:  --predictions "out\jobs\<new id>\output"

# Coordinates: independent survey checkpoints, each tied to a DXF handle
.\.venv\Scripts\python.exe cli.py accuracy coord-template refs\checkpoints.csv
.\.venv\Scripts\python.exe cli.py accuracy coord-score "out\jobs\<id>\output" --checkpoints refs\checkpoints.csv --out refs\coord_report
#   optional: --tolerance-m 1.0 --tolerance-approved-by "<reviewer>"  (not applied without a named approver)
```

* **Classification:** the sample is drawn from the objects the export **delivered** (found in its KMZs). Objects
  left out on purpose (SHEET, OUTSIDE, EXCLUDED, NO_EXTENT) are a separate population
  (`--population not-exported`), never mixed in. The sample is stratified by the tool's category, with at least
  one object of every category (`--min-per-category`, default 3), so rare categories are sampled too. The rows
  are in random order. Estimates are weighted back to the whole export, and per-category precision, recall and
  accuracy by confidence use intervals for the stratified design (withheld when one sample stands for many
  objects).
* **Whole-export accuracy is stated only when every sampled object has a signed, decided label.** With blank,
  unsigned or `UNSURE` rows it is "not measured". The report then gives bounds (each unanswered object counted
  wrong, then right where it could be) and the accuracy on answered objects, marked as conditional, with the
  share of the export its categories hold. The report also gives abstentions (UNRESOLVED), a confusion table and
  accuracy by the tool's own confidence. Edited identity columns are refused (Excel's number for a hex handle
  such as 1E5 is recognised). Labels used to write or tune the rule library cannot measure it afterwards.
* **Coordinates:** each checkpoint is found in the export by its source handle, never by the nearest feature. The
  match is a point, a given vertex, or the nearest vertex; a nearest vertex is refused when a second vertex is
  within twice the distance. Rows with non-finite or out-of-range positions, a negative precision or a geometry
  with non-finite coordinates are refused with the reason. Repeated observations of one place count as one
  **site**: the same delivered vertex (under one handle or several), or survey positions within 0.5 m of each
  other. Every row stays in the report with its site. The report gives the east, north and horizontal error of
  every observation, then RMSE, bias, median and maximum over sites (all sites, away from and at calibration
  controls), and the NSSDA 95 % figure from 20 distinct sites. Reports are standard JSON (no NaN).
* A checkpoint equal (within 5 cm) to a coordinate **printed on the drawing** is the calibration's own input. It is
  listed as not independent and left out of every statistic. Coordinates copied from the drawing, the KMZ,
  imagery, or a lease deed that prints the same values are not checkpoints.

Version 0.22.0 simplifies AI review into one guided window:

1. Click **AI review & export** on the main screen, enter a provider/key and **Ask AI**.
2. Click suggestions to inspect their highlighted target and explanation. Tick
   **Reviewed** beside the ones you checked, or explicitly **Mark all reviewed**.
   Selecting a row alone never approves it. No suggestions are preapproved.
3. Click **Save reviewed & export**. The app saves only checked mappings,
   refreshes coverage, closes the review window and opens the normal export dialog.

The table has a scrollbar and the preview uses a separate resizing panel to stay
visible. Offline JSON tools and manual classification are under **More options**.
**Save & next batch** refreshes unresolved objects and prepares the next unsent
cases; it does not make another paid request automatically. **Skip batch** leaves
those objects unresolved. Keys stay only in this window's memory across batches
and are cleared on close/provider change, with no credential persistence to disk.

Export reports now state **AI-reviewed mappings applied**, saved AI rules loaded,
and coverage before saved review rules, so a successful model call cannot be
confused with saved/applied mappings. Coverage remains separate from accuracy.
The local SHIVSHANKAR check reproduced 12 saved/applied AI mappings and coverage
of 86.26% before saved rules versus 86.48% after. This is assignment coverage,
not an independent check of those twelve category decisions.

Version 0.21.0 adds Gemini alongside Claude in **Review categories → AI-assisted
classification**. Choose **Gemini**, model `gemini-2.5-flash`, and enter a temporary
API key in the masked field, or set `GEMINI_API_KEY` locally. Temporary keys are
cleared from the field after sending and are not written to source, settings,
drawings or reports. `MINEPLAN_GEMINI_MODEL` can select another explicit model ID.
Provider changes clear the temporary key and job consent. The request goes only
to the selected provider; there is no fallback to another provider/model.

Gemini receives the same bounded, redacted evidence through one forced function
call. The same category, evidence, duplicate and geometry-edit checks apply.
Blocked/truncated responses are rejected, and proposals require human approval.
Usage includes input, output and thinking tokens plus the reported model ID.
Google may change model availability or route legacy model IDs; see its official
[deprecation schedule](https://ai.google.dev/gemini-api/docs/deprecations).

A live `gemini-2.5-flash` smoke test on three redacted drawing objects returned
three structurally valid proposals (2,712 input tokens, 204 output tokens).
These were not applied or independently verified. This verifies integration,
not a classification-accuracy percentage or a full-drawing cost estimate.

Version 0.20.1 lets you continue exporting after a scale/rotation warning, without
editing the source DXF. The desktop export actions show the fitted correction
and ask **Continue export?**. Choosing Yes uses the same calculated transform;
it does not certify or change the fit. The KML/KMZ description and QA report
retain **UNVERIFIED ALIGNMENT**, and government/grouped manifests record the
acknowledgement. This choice is per export, with no permanently enabled bypass.
CLI users can explicitly pass `--allow-unverified-alignment`. Invalid transforms,
wrong CRS, missing required controls and actual conversion errors still fail.

Version 0.20.0 enforces automatic GPS alignment trust limits. A fitted scale
outside 1 ± 0.001 or rotation outside ±1 degree requires survey review and
blocks ordinary, government and grouped exports, even with a small residual.
Discovery still identifies suspect plates, preventing fallback to ordinary
layout-coordinate export. Saved detections are checked from their actual affine
matrices, not a stored confidence flag. Repeated translated copies use one
frozen orientation/scale to avoid symmetric-outline rotation alternatives.
The UI and JSON reports expose per-plate scale and rotation. These limits are
software triage thresholds, not survey-accuracy standards; check drawing units,
orientation and control correspondences before correcting the source.

AI evidence now keeps at most 30 nearby records per case, omits empty fields,
uses local bounds rounded to three decimals, and includes only the relevant
plates' compact legend observations. **Redaction is on by default**: GPS text,
unknown names and custom style names are withheld; unfamiliar category names
use aliases whose original labels stay local. This reduces context and can
increase abstentions. Shapes can still identify a site; redaction does not
guarantee anonymity. Use **Inspect outbound evidence** before approving a job.
Disabling redaction may send names/location labels. Each request needs explicit
job consent plus send confirmation; consent is not saved. Shared evidence files
and API requests exclude private category mappings and source identities.

The adapter uses the regular Messages API, not the discounted Batch API. Real
cost depends on actual response usage; character-based token estimates and image
allowances are only estimates. No live API quality/cost benchmark has run.
Reports distinguish overall assignment coverage from built-in category coverage.
IBM mapping stays **not assessed** until an approved IBM taxonomy is configured;
free-text legend names do not establish compliance. Group rules and a verified
human-labelled model benchmark are not implemented by this release.

Version 0.19.0 improves offline classification of exact named tree blocks,
split/abbreviated dump and facility labels, paired section endpoints A–Z and
contour colour shades supported by the plate legend and nearby level labels.
Unlabelled contours require three independently supported lines of that style
in the same plate. Conflicting legend meanings remain unresolved. Generic dump
labels retain a generic meaning; material is not inferred from the word dump.
These rules change categories only, preserving geometry and coordinates.

Export reports show progress against an 80% minimum coverage target and a 90%
goal, including the number of additional objects requiring classification.
These are targets, not a guarantee for every drawing and not verified accuracy.
Unresolved source objects remain available for review; they are not hidden to
raise the score. No API key is required for these improvements.

Version 0.18.0 adds optional Claude-assisted classification with local evidence
preparation, PNG previews, validated proposals and explicit human approval.
The existing converter continues to work without an API key.

## Optional Claude classification

1. Analyse a drawing and choose **Review categories**.
2. Click **AI-assisted classification (Claude)**. This prepares up to 12 review
   cases locally, each with source handles, nearby text/styles, plate legend
   observations and a cropped PNG of the extracted linework.
3. **Save evidence (offline)** works without any API account. The shareable JSON includes
   base64 PNGs, instructions, response schema and an evidence-package identity.
   To import a manually obtained response, retain its `evidence_package_id` and
   supply an `assignments` array following the included schema.
4. Later, configure `ANTHROPIC_API_KEY` in the computer's environment and restart
   the application. Set `MINEPLAN_CLAUDE_MODEL` to a supported Claude model ID,
   or enter that ID in the dialog. Do not put keys in source code, reports or Git.
5. Inspect the outbound evidence and approve this job. **Ask Claude** sends the batch after confirmation. Only cropped
   linework, labels, styles and legend metadata are submitted; the full DXF is
   not uploaded. This API use can incur charges. Usage tokens appear in the UI.
6. Select proposed mappings, inspect the image and cited evidence, then choose
   **Save selected reviewed mappings**. Re-run review or export to apply them.

The model proposes categories only; geometry, coordinates and CRS stay under
the converter's control. Proposals with unknown case IDs, unsupported categories,
invalid evidence references or conflicting duplicates are rejected. Rules are
bound to the source SHA-256; changed drawings require new evidence. Objects
without a unique plan/handle identity are left for the ordinary review workflow.
The tool handles a bounded batch, not every unresolved object in one request.

AI proposals are not independent verification or a measured accuracy score.
The Claude adapter has been tested with mocked transport; live API performance,
model quality and billing remain untested until an approved key/model is supplied.

Version 0.17.0 fixes premature shared-base consolidation: only known static
features identical in geometry and style across every selected plate can be
shared. Year-specific and unresolved objects remain in their source plates.
It recognises proposed mineral/reject-dump label variants, attaches nearby
same-colour features, pairs section/grid endpoint labels and identifies source
numeric level annotations. Detected drawing frames have a separate folder,
hidden initially. These changes preserve source geometry and do not alter the
coordinate transformation.

Version 0.16.0 improved layer-0 classification with retained hatch patterns and
angles, plate-local anonymous-block legend matching, confirmed block ownership,
matched lease-boundary identities and coordinate annotations. Horizontal Roman
year-colour keys can now group otherwise unidentified linework by source year.
These year groups explicitly retain a feature-role review flag; they do not
claim that every coloured line is a working pit or dump. Human review rules
can resolve that remaining role. Pit containment now requires the full object
to lie inside the pit, avoiding representative-point false matches.

Version 0.15.0 added plate-specific legend wording, index-column and row checks,
pairing confidence and legend coverage reports. Unknown legend terms can be
retained inside evidenced index regions. Ambiguous pairs are reported and do
not teach automatic style rules. Unresolved geometry is preserved under its
original source layer in an `UNRESOLVED - ...` folder. Both full and government
exports carry the source legend and per-feature naming evidence.

Version 0.14.0 added sequential grouped large-DXF export, stricter mining text
classification and GPS label parsing, panel-fit diagnostics, and sampled buffer
distance statistics. The preceding release added mining-specific geometry QA, a clean government-package
preset and cross-tool shape verification. MinePlan Earth now reports lease area,
pit/dump containment, boundary-pillar offsets and approximate 7.5 m, 60 m and
500 m boundary distances. Government KMZ members omit decorative contours,
grids, section lines and unclassified hatches while the normal full export stays
unchanged. Verification can compare equivalent geometry by Hausdorff distance
even when another tool writes a different number of vertices.

Local Windows desktop converter for DXF/DWG drawing outlines to Google Earth KML/KMZ.
Built on the MIT-licensed CAD extraction engine from [CAD to GIS Studio](https://github.com/ricbencar/cad-to-gis-convert).
See `THIRD_PARTY_NOTICES.md` and the preserved upstream license in `vendor/`.

## Start

Double-click **Start MinePlan Earth.cmd**. Python 3.11 or newer is required (this installation uses Python 3.13).
The local `.venv` has been installed on this computer. For a fresh copy, the launcher installs the dependencies on its first run.
Run **Setup or Repair.cmd** if dependencies need reinstalling. Python's Tkinter component must be available.
Conversion and drawing preview run locally without a map or AI API key. Optional
Claude-assisted classification sends selected evidence only when explicitly requested.
The initial dependency installation requires internet access. Some specialized coordinate transformations may require separately supplied PROJ grid files.

## Try the demo (main converter, under Advanced)

1. Open **Advanced** and click **Try demo drawing**. This creates a clearly labeled synthetic drawing near Udaipur, not an actual mining lease.
2. It uses **EPSG:32643 (WGS 84 / UTM zone 43N)**, in metres.
3. Click **Preview selected layers** to view the source drawing.
4. For this synthetic file, tick **I verified the source CRS and drawing units**.
5. Keep **Follow ground (2D overlay)** and click **Export KML / KMZ**.
6. Save the file, then click **Open last export**. If Windows has no KML/KMZ association, open Google Earth Pro and use File > Open.
7. In Google Earth's Places panel, toggle the separate layer folders. The first lease vertex is 73.7 longitude, 24.58 latitude.

## Your own drawing in the main converter (Advanced)

1. Open **Advanced**, browse to a DXF and analyse its layers.
2. Include/exclude layers with a click. Remove title blocks, legends, and other sheet furniture as appropriate.
3. If the drawing contains repeated side-by-side plans, the app enables **Clip and align detected plan maps**. Open **Choose detected plans / map margin** to select individual years or plan types.
4. Preview the selected content. Normal preview uses original drawing coordinates; Plan mode previews the clipped maps after alignment.
5. Enter the **verified source CRS**, supplied by the survey team, or open **Coordinate Control Wizard** and fit matched CAD/survey controls.
6. In the wizard, keep one point as an independent verification point whenever four or more controls are available. Review every residual before applying.
7. Check drawing units. Advanced scale applies to X, Y, and Z; rotation is around the origin, followed by XY offsets and CRS transformation.
8. Select ground mode or an appropriate elevation mode. Detected Plan mode is intentionally limited to a 2D ground overlay.
9. Open **Review categories**. Inspect any uncertain objects and save only the decisions you can confirm from the source drawing or survey documentation.
10. Export and review the adjacent JSON report, including selected plans, coordinate controls, unsupported objects, and warnings.
11. Open the result in Google Earth and compare independent known survey points before using it in a deliverable.

An EPSG code identifies what the numbers in your drawing already mean. Choosing the location you want is not enough.

When a plan contains latitude/longitude boundary labels, MinePlan Earth calculates the lease centre and displays its confidence and coordinate count. Use **Google Maps** or **Earth Web** to inspect that location, or copy the coordinates. These buttons use ordinary web links: no Google Maps API key, account, or billing is required.

## Coordinate Control Wizard

Use authoritative controls from the survey report or the coordinate labels in
the CAD drawing. The accepted CSV columns are:

```text
name,source_x,source_y,latitude,longitude
A,1234.50,5678.25,26.74894444,75.22721944
B,1320.10,5681.80,N26°44'57.10",E75°13'39.20"
```

The wizard converts WGS 84 latitude/longitude into a verified projected CRS,
then calculates a 2D similarity/Helmert transformation containing uniform
scale, rotation and translation. It reports calculated and expected coordinates,
east/north residuals, RMS error, maximum error, coordinate-label precision,
control-polygon area difference and possible outliers. With four or more points,
the last point can be withheld from fitting as an independent check.

The built-in decision limits are PASS at no more than 0.5 m RMS and 1.0 m
maximum, REVIEW at no more than 2.0 m RMS and 5.0 m maximum, and FAIL above
those values. A FAIL cannot be applied. REVIEW requires explicit confirmation.
These software limits do not replace the accuracy standard required by the
surveyor or government authority. Plan Mode avoids double transformation by
applying only the calculated correction after its existing panel alignment.
The full control table and transformation are embedded in every export report.

Google Maps and satellite imagery are visual references only. They are not
survey controls and no Google Maps API key is used to calculate coordinates.

## Mining geometry QA

When a drawing legend identifies a closed lease boundary, the export report
contains a `mining_geometry_audit` section. It records calculated lease area in
hectares and conservatively checks classified pits, dumps, topsoil, backfill and
reclaimed areas against the lease. Boundary pillars farther than 2 m from the
lease and statutory/environment boundaries whose sampled median distance does
not resemble 7.5 m, 60 m or 500 m are flagged for review. These are software QA
checks, not survey or regulatory certification.

The government submission folder enables a clean-review preset. It removes
classified contour, grid and section-line furniture and unclassified decorative
hatches from those KMZ members only. The source drawing and ordinary full KMZ
export are not altered. Confirm the required contents with the responsible
qualified person because scrutiny requirements can vary by authority and case.

## Cross-tool verification

The verifier first checks corresponding WGS 84 vertices. If component structure
or vertex density differs, it projects both features into the local UTM zone and
uses Hausdorff distance; polygon comparisons also report overlap percentage.
This permits comparison with geometrically equivalent KML from other tools while
still flagging actual boundary displacement.

Every difference names its kind: geometry, labels, categories/folders, CAD
identity, missing metadata, missing or extra, ambiguous pairing, unreadable, or
packaging. The report counts each kind separately. A grouped export's
`COMPLETE PLAN.kmz` wraps each converted part in one top-level folder (`CORE`,
`BULK-0001`, …). That one level is considered packaging only when every
top-level folder is a part folder and the reference has none. Then:

* the export's `manifest.json` beside the file names this file and lists
  exactly those parts in that order: the level is set aside, confirmed by the
  manifest;
* there is no `manifest.json` beside the file: the level is set aside by its
  folder names alone, and the report says this is a heuristic, not confirmed
  by a manifest;
* a `manifest.json` is there but cannot confirm it (unreadable, not valid JSON,
  for another file, malformed part rows, or different parts): the folders are
  kept and compared as they are, and the report lists the problem as a
  packaging review item.

Every placemark inside is still compared, so real changes are reported;
folders nested deeper are compared as they are.

## Large DXF Mode

**Grouped large export** processes the core together and then converts known
contour/topography layers in bounded temporary DXF parts. All parts reuse the
core's plan alignment, CRS and legend rules. The output includes individual
KMZ parts, a self-contained `COMPLETE PLAN.kmz`, and a manifest with the source
SHA-256 and reconciled DXF record counts. The complete file contains all parts
and may still use substantial memory in Google Earth; open individual parts
for lighter internal review. Choose the government purpose in the grouped-export
dialog to skip contour/topography bulk before conversion and produce the existing
self-contained plate package from the shared core. The manifest records those
bulk records as deliberately excluded.

Before any part is converted, the decisions a normal export takes over the
whole drawing are taken once, over every part, and applied to each part: an
Environment plate's crop (its largest closed study outline), the sheet-furniture
mask, exact duplicates, frame outlines, base-map features shared by every
plate, and the shared outer outline. Classification gets the evidence that lies
in other parts: map text, contours beside a level label, explicit pits, the
lease outline and copies of the same geometry on other plates, each read as its
own part reads it, plus each plate's full extent. A level label on layer 0 beside
a contour in a bulk part is therefore a contour label, as in a normal export,
and the government purpose removes it with the contours. The manifest's
`whole_drawing_decisions` lists these decisions and the evidence each part
received. One case is reported for review instead: objects in a bulk part that
remain unread after their layer, text, block and legend, whose reading could
depend on another part's later spatial reading. The legend is still read from
the core. On ML 24/2011 the grouped and normal exports (and government
packages) now agree placemark for placemark; the extra passes cost about 50% more
time than the old grouped export on that drawing.

Partitioning preserves POLYLINE/VERTEX/SEQEND and INSERT/ATTRIB groups. Mixed
layers (including layer 0) remain in the core. A core larger than 64 MB, shared
BLOCKS/header data above 32 MB, or an individual entity exceeding the 32 MB part
budget causes an explicit stop rather than unsafe splitting. This first version
does not partition arbitrary mixed layer-0 geometry or prune shared BLOCKS.
Repeated plan layouts require selecting the core's plan sheets first. Verify
the source CRS using survey controls before exporting.

DXF files larger than 250 MB are indexed with a low-memory streaming reader instead of being fully opened. MinePlan Earth displays object and legacy-vertex totals by layer, lets you select the useful planning layers, and writes a lightweight working DXF without modifying the original. The working file is then analysed and exported normally. Avoid selecting layers with millions of vertices unless they are essential.

## Government Submission Mode

When repeated plan sheets are detected, **Government submission folder** creates a uniquely named directory such as `03-2020 PLAN - FINAL KMZ`, containing separate, officially named KMZ files for Surface, Surface Geological, combined yearly working, Mine Layout, Progressive Closure, Financial Assurance, Conceptual and Environment plans. A matching `03-2020 PLAN - FINAL KMZ QA` directory contains per-file reports, a submission manifest and a mandatory manual-review checklist. The package is never represented as government-approved automatically; survey and regulatory review remain required.
Both full KMZ exports and Government Submission exports read the legends embedded
in the current DXF and use only that file's recognised legend vocabulary for
semantic Google Earth folders such as `LEASE BOUNDARY`, `CONTOUR`, `EXIST. PIT`,
and `PROP. HAULAGE ROAD`. Learned legend rules apply only to that source drawing
and are never reused for another file. Legend matching is scoped to each plan
plate, so a reused AutoCAD colour can mean different things on different
plates. Numeric contour labels and geometry contained by an explicit pit
boundary are attached only through constrained spatial rules. Everything else
that cannot be matched remains under `UNCLASSIFIED - REVIEW`.
The **Review categories** window lets a human resolve those uncertain objects.
An individual rule targets one DXF entity handle; a matching-style rule is
restricted to the same detected plan, original CAD layer, geometry family,
colour and linetype. Rules are stored locally under `review_rules/`, never
uploaded, and are bound to a SHA-256 digest of the source drawing. If the DXF
changes, its old decisions are ignored and the drawing must be reviewed again.
Before manual review, MinePlan also uses named AutoCAD block names/attributes,
closed areas containing explicit labels, multi-part symbols connected to one
agreeing label, conservative same-colour line labels, repeated aligned geometry
across plan plates, and strongly dominant contour legend evidence. A nearby
label is never sufficient when multiple nearby categories disagree. The review
window explains whether an item remains uncertain because it is on generic
layer `0`, its legend style has several meanings, its block name is unknown, or
its text is only an annotation/value.
Environment plates tolerate millimetre-level copied-boundary drift and the
common `ENVIROMENT PLAN` spelling, and export the full 60 m/500 m study area
without the surrounding AutoCAD paper frame.
For local/non-georeferenced sheet coordinates, obtain a verified engineering transformation before exporting. Plan mode activates only when it can match repeated lease geometry to either explicit DXF survey POINT controls or a complete set of embedded latitude/longitude boundary labels.

## Features

- Native DXF extraction; optional DWG bridge through an installed ODA File Converter or LibreDWG `dwg2dxf`.
- Layer selection, local zoom/pan preview, cancellable background processing.
- One KML/KMZ with CAD layers as folders; entity colors, text labels at insertion points, optional transparent polygon fills.
- Repeated-plan detection, per-plan selection, map-area clipping, translation onto DXF survey controls, and one Google Earth folder per selected plan.
- Lease-shaped cropping removes detected legends, title blocks, scale bars, certification tables, and other sheet furniture outside the mapped lease area.
- Exact repeated geometry is consolidated into one `Shared base map` folder. Combined exports open with one plan visible so overlapping year plans do not obscure the map.
- Lines, points, closed boundaries, curves approximated with a configurable tolerance, block expansion, hatch boundaries, and other geometry supported by the upstream engine.
- Ground, absolute, and relative altitude modes, with validation of finite coordinates and longitude/latitude ranges.
- Exported geometry validity checks, XML roundtrip validation, KMZ archive verification, per-export JSON report, and atomic replacement of each file.
- Repeated side-by-side paper plans are blocked from ordinary export and must use reviewed Plan mode, preventing plausible but geographically scattered output.
- Polygon placemarks include geodesic area (square metres and hectares) and perimeter metadata; reports aggregate the same measurements by folder.
- Invalid closed polygons are repaired with a topology-preserving geometry operation and recorded in the JSON QA report.
- Failed non-HATCH extraction/transformation errors block export. Malformed HATCH fills are omitted and reported as warnings because the line overlay remains usable.
- A damaged/recovered DXF may produce warnings: review them and compare with the original drawing.

## DWG

Use the team's existing DWG-to-DXF workflow, or install ODA File Converter / LibreDWG separately.
The app can detect supported installations, or you can choose the executable in Advanced settings.
External converter software and licenses are not included. DWG conversion has not been verified on a company drawing.

## Important limits

- Plan mode has been exercised on the supplied `03-2020 PLAN .dxf`, where it detected 11 panels. This is software validation, not field-survey or government-submission certification.
- Plan alignment uses either a survey-control translation or a least-squares similarity fit to embedded GPS boundary labels. It refuses to activate if adequate evidence is absent; independently distorted panels still need a surveyor-approved transformation.
- Map margin is a geometric crop around the lease boundary. Review every plan for annotations or features that should be included/excluded and adjust the margin as needed.
- The app cannot infer mineral deposits, mining depth, government approval, or survey accuracy from drawing outlines.
- A 2D CRS transformation does not convert vertical datums. Absolute-height interpretation in Google Earth must match the verified source height reference.
- CAD line dashes, hatch patterns, fonts, text rotation/scale, external references, and print layouts are not reproduced exactly. Blocks/entities not supported by the reader appear in the report.
- Geographic range checks will catch many bad coordinate settings, but a wrong CRS can still yield plausible coordinates. Use survey control points.
- Preview sampling affects only the preview. Export processes the full selected geometry.
- Coordinates in the report are boundary extents, not an accuracy certification.
- KML and its JSON report are each written atomically, but the pair is not a single filesystem transaction.
- Drone survey images: RGB(A) pixels give no heights, volumes, legal boundaries, geology or designs. A declared CRS and
  pixel spacing are not survey accuracy; user-supplied positioning is not verified by the app. Features are digitised
  by a reviewer, not detected.

## Optional command line

```powershell
.\.venv\Scripts\python.exe cli.py demo
.\.venv\Scripts\python.exe cli.py scan demo\DEMO_ONLY_Udaipur_UTM43N.dxf
.\.venv\Scripts\python.exe cli.py plans "C:\path\to\plan.dxf"
.\.venv\Scripts\python.exe cli.py convert demo\DEMO_ONLY_Udaipur_UTM43N.dxf output\demo.kmz --source-crs EPSG:32643 --confirm-crs
```

Add `--layer "Year 1"` to limit export, `--fill` for transparent polygons, or `--no-labels` to omit text. Use repeated `--plan plan-03` arguments after reviewing `cli.py plans` output to export detected plans from the terminal.

## Development checks

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe app.py --smoke-ui
```

The tests exercise real synthetic DXF extraction, known coordinate conversion, layer selection, elevation handling,
KML/KMZ structure, cancellation, label filtering, and invalid-setting/geometry rejection. These do not establish field accuracy.

Every push to `main` and every pull request runs the full suite on a clean Windows machine with Python 3.13 and the
pinned profile (`.github/workflows/tests.yml`); results are under the repository's **Actions** tab. Tests that need
private sample drawings skip there.

The drone-survey tests (`tests/test_survey_core.py`, `tests/test_survey_ui.py`) need `requirements-survey.txt`; without
rasterio they are skipped. They use small synthetic rasters whose colours encode their own pixel position, so crops,
resizes, tiles and overviews are checked pixel by pixel. `tools/survey_benchmark.py IMAGE --cache DIR [--build]`
measures the viewer on a real image (read-only) on the PC it runs on.
