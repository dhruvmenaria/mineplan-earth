# MinePlan Earth: everyday guide

This guide covers the guided steps in the main window. The main (legacy) converter and the separate IBM window are under **Advanced** and work as before.

## 1. Drawing

Press **Choose drawing…** and pick the DXF. MinePlan Earth only reads the drawing and never changes it.

* A **DWG** needs an installed converter. If the Type line says the converter is not set up, open *DWG converter* on this page and press **Locate DWG converter…**. Use the ODA File Converter or LibreDWG `dwg2dxf`, or save the drawing as DXF in AutoCAD instead.
* Results go to the output folder, which is `<drawing name>_IBM_KMZ` beside the drawing unless you change it. Each run gets its own `jobs/<id>` folder there. Earlier runs are never deleted.

## 2. Checks

A drawing under 150 MB is checked automatically. For a larger drawing, press **Check drawing**; the check runs in bounded memory and can take a quarter of an hour for a drawing of about 1.75 GB. **Cancel** stops it.

The check lists the plates it found (kind, map margin, map region) and the items a drafter should look at: 🔴 must fix, 🟡 to review. *Open corrections list* opens the list for the drafter. Zero 🔴 items here is **not** clearance for export. Some checks run only during an export; *What only an export checks* lists them.

The result of a check is reused while the drawing, the rule library, your saved decisions, the mapping and the processing options stay the same. If any of these change, the check is marked as made with other settings.

## 3. Review

The Review step lists the kinds of object that neither the plate index nor the rule library could classify. Before the first export it uses the check's list: the check classifies the drawing the same way an export does. After an export it uses the shown job's list. Each row shows a type, layer, colour and line type, with its number of items and its plates. Select a row to see its evidence. A preview picture appears after an export made with overlay pictures on.

* **Selecting rows decides nothing.** Choose a category, then press **Assign to selected**. Assigning one category to several rows asks you to confirm what those rows cover.
* Leave rows you are not sure about unresolved. Unresolved items are kept in the export; they are not guessed.
* Scope **drawing** applies a decision to this drawing only. Scope **template** applies it to every drawing converted with the same rule library.
* Write your name in **Decided by** and press **Save decisions and export** (before the first export) or **Save decisions and rebuild export** (after one). The summary lists what was saved, what was unchanged, what was skipped and what was rejected, with the reason for each. If nothing was saved, it says why.

Decisions are saved in your own decision store (`%APPDATA%\MinePlan Earth\ibm_rules\`), never in the rule-library file. They apply to the next export or rebuild.

## 4. Export

Choose **Mining plan package** and press **Export mining plan package**. The package is made by the IBM mining-plan engine, which is **experimental** and sensitive to drafting conventions; its name is not IBM approval or certification. It is the default here only provisionally, until its outputs have been validated on representative drawings. The package contains:

* one KMZ per plate
* the combined all-year KMZ
* year and lease shapefiles
* `QA_REPORT.md` and `DWG_CORRECTIONS.md`
* `traceability.csv` and a run manifest

Large drawings are processed in bounded memory automatically. *Advanced processing options* holds the mode, tiled reading, strict batches, overlay pictures, the mapping file and the rule library. With **strict batches** on, the app lists what will be left out before the run starts (the combined KMZ and the year Working shapefiles), and the report records it afterwards.

The bottom bar shows the running stage, the elapsed time and how long ago the engine last reported. **Cancel** stops the run. A cancelled or failed run never replaces the result you already have.

*Google Earth package from the main converter* opens the main converter under Advanced. That converter has its own review windows and its own coverage figure.

## 5. Results

The Results step shows the shown job. Each of these is a separate answer:

* the drawing, engine and rules used
* the job and the output folder
* output completeness and year shapefiles
* unresolved items
* drawing and geometry issues
* internal checks
* coordinate evidence
* independent accuracy (not measured)
* professional review (required)
* submission suitability (not assessed)

After a rebuild, Results shows unresolved items before → after, but only when the drawing, engine, settings and mapping are the same.

After review decisions, rules, the mapping, options or the drawing change, Results shows **Results need rebuilding** with the reason. The files shown are still those of the old job. Press **Rebuild export** to apply the changes.

The actions are **Open output folder**, **Open Google Earth file** (the combined KMZ when there is one), **Review remaining items** and **View full report**. All of them use the job shown.

## What the figures do not mean

* An assigned category is not proof that the category is right.
* Agreement with the coordinates printed on the drawing is not survey accuracy.
* Independent accuracy needs independent survey checkpoints or signed reference labels. Until those exist, it is shown as not measured.
* A professional (QP) review is always required. Suitability for submission is not assessed by the app.
