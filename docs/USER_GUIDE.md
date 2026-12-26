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

The Review step lists the kinds of object that neither the plate index nor the rule library could classify. Before the first export it uses the check's list: the check classifies the drawing the same way an export does. After an export it uses the shown job's list, with the evidence of the newest check of the same drawing made with the same rules, saved decisions, mapping and settings. If no check fits, the pictures are withheld, the review says what differs, and **Run check again** makes a check that fits. Each row is one style: a type, layer, colour and line type, with its number of objects and its plates.

Select a row. You do not need AutoCAD:

* **Pictures** (◀ ▶ to move between them; **Enlarge**, or a click on the picture, opens a zoom view with a more detailed copy: Fit, − and + (or the mouse wheel), 100 %, drag to move, Esc to close). A very large object is drawn simplified (not every vertex) and the picture says so:
  * a plate overview with every object of this style marked in red;
  * up to three examples, each a close view with the example in red, other objects of the same style in orange, the rest of the drawing in grey, the lease boundary in black and the texts written nearby.
* **Evidence** beside the pictures:
  * whether the row is one object or many, and on which plates;
  * its variants: objects of the style that differ in plate kind, shape or the index meanings that fit them;
  * a ⚠ warning when the objects differ in shape or meaning;
  * the plate index entries with the same colour or line type, for comparison only;
  * for each example: its plate, shape, size, why it stayed unresolved and the texts near it;
  * the handles of all the row's objects.

The table's **evidence** column shows *⚠ mixed* when a row may hold objects with different meanings.

A row is one style, and a category you assign applies to **every** object of that style in its scope. The same style does not always mean the same thing, so look at the examples before deciding:

* **Selecting rows decides nothing.** Choose a category, then press **Assign to selected**. Assigning one category to several rows asks you to confirm what those rows cover.
* **Applies on** limits a decision to one plate kind. For example, a style can be a fence on the year plates and a wall on the surface plan: assign one category with *year plates only*, save, then assign the other with *surface plates only*.
* Leave a row **unresolved** when its examples disagree or you are not sure. Its objects are kept in the export and listed as unresolved; nothing is guessed. If one style is used for different things, ask the drafter to separate them by layer or colour.
* Scope **drawing** applies a decision to this drawing only. Scope **template** applies it to every drawing converted with the same rule library.
* Write your name in **Decided by** and press **Save decisions and export** (before the first export) or **Save decisions and rebuild export** (after one). The summary lists what was saved, what was unchanged, what was skipped and what was rejected, with the reason for each. If nothing was saved, it says why.

A row may have no pictures: the check was made by an earlier version, it is beyond the first 40 rows, or a picture could not be drawn. The evidence then says why. Run the check again, or use the handles: an export with overlay pictures on draws each plate with them in red, and DWG_CORRECTIONS.md lists them for the drafter.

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

## The same result from the command line

An export from the app uses the rule library plus your saved decisions. To get the same result from the command line, ask for the same decisions:

```
.venv\Scripts\python.exe cli.py ibm-export drawing.dxf out_folder --decisions user
```

`--decisions user` reads the decision store the app uses for that rule library. `--decisions path\to\file.decisions.json` reads a specific store, for example a copy kept with a project. The command prints the rule library, the decision store, its revision and how many decisions were applied, and records them in the job's `job.json`. With the same drawing, settings and decisions, it gives the same deliverables as the app.

Without `--decisions` the command line uses the rule library alone, as it always did. If the store you name is missing, damaged or holds two decisions that contradict each other, nothing is converted and the message says why. The store is never treated as empty. `ibm-preflight` takes the same option.

## Drone survey image → KML/KMZ (milestone M1)

The second group of steps in the left column works on a drone survey image (an orthomosaic GeoTIFF, or a JPEG) instead of a CAD drawing. It needs the optional raster package: `.venv\Scripts\python.exe -m pip install -r requirements-survey.txt` (`Setup or Repair.cmd` tries it too). Nothing here calls an AI model or uploads the image.

1. **Survey image**: press **Add survey image…**. The image is only read; it is never changed, and nothing is written beside it except the survey project folder `<image>_survey` (or a folder you choose). The page lists what the file itself declares: size, bands, transparency (alpha band, no-data value or none), CRS and transform, pixel spacing, overviews and layout. Pixel spacing is not survey accuracy, and a CRS in the file is the producer's statement, not proof of ground accuracy.
   * **Display overviews.** An image that stores no overviews (for example a striped Pix4D GeoTIFF, or a JPEG) can only be shown zoomed out by decoding the whole file. Press **Build display overviews** once: it reads the image, writes reduced-resolution levels (×2 and smaller, never full resolution) into the project folder, and can be cancelled (the unfinished folder is removed). Rows the app cannot decode are listed, not hidden.
   * **Fast copy (lossless).** A striped image (one row per strip) is slow at every zoom, because each view decodes whole rows. **Make fast copy (lossless)…** writes a copy with the *same* pixels — every band and value unchanged, ZSTD compression with predictor, tiles of 512 (256 for very wide images), overviews inside the file — to a folder you choose (suggested: a drive with enough free space). The original is only read. The copy is kept only after it has been read back and every full-resolution pixel matched the original. A manifest beside it (`<name>_fast.fastcopy.json`) records both files' identities, the check and any rows of the original that could not be decoded (zeros in the copy, still shown hatched and treated as unreadable by Assist). The map and Assist then read the copy; the project, its positioning and its features stay tied to the original. A copy that was changed afterwards, or belongs to another image, is not used, and the page says why. **Read from the original again** stops using it (the file stays). QGIS and GDAL open the copy like any GeoTIFF. A copy of a JPEG-compressed source is much larger than the source; display overviews are usually enough there. A large image takes a long time to copy: run it on a stable PC with enough free space (the dialog shows the estimate).
   * **Positioning.** An image without georeferencing stays in **image space**: you can view and draw, but geographic export and measurements in metres are unavailable. To supply positioning, open *Supply positioning*, type the CRS explicitly (for example `EPSG:32643`) and choose the world file made for this image. Nothing is taken from another image or the last drawing. User-supplied positioning is recorded as such and is not verified by the app.
   * **Control points.** For an image without georeferencing (or to correct it): under *Supply positioning*, type the CRS your coordinates are in (for example EPSG:32643 easting/northing, or EPSG:4326 longitude/latitude), press **Pick points on the map**, zoom in and click places whose coordinates you know (pillars, corners, survey marks); type each point's coordinates (longitude/latitude may be decimal degrees or 26°55'30.5"N; decimals use a dot). Choose **Similarity** (2+ points: scale, rotation, shift — right for an orthophoto) or **Affine** (3+ points, also stretch and shear). The table shows each point's residual and its leave-one-out distance (where it lands when the fit is made without it); a wrong point is named, swapped easting/northing is reported as a mirrored image, and points bunched in one area are flagged. **Use / don't use** turns a point into a check point. Arrows on the map show where the fit puts each point. **Apply as positioning** records it as user-supplied (not verified); export and measurements then work. Longitude/latitude points are fitted in their UTM zone. **Save world file…** writes a world file and .prj for QGIS/GDAL (to a folder you choose; GIS programs use it only beside the image, with its name). Residuals show how well the points agree, not independent survey accuracy — that needs checkpoints not used in the fit.
   * **Overlay layers.** On a positioned image, *Overlay layers* → **Add file…** draws an existing KML/KMZ (for example the KMZ made from a CAD drawing), DXF (with the .prj beside it, or the CRS stated under *Supply positioning*) or GeoPackage/shapefile/GeoJSON over the image, each layer in its own colour; the **Overlays** switch on the map toolbar hides them all. The file is only read; its shapes are kept in the project in their original coordinates, so they follow any later change of the image's positioning. The table shows how many shapes fall inside, partly inside and outside the image, and what was not read (network links, ground overlays, GPS tracks, circles…). A shifted overlay means the image's positioning, the file's coordinates or the stated CRS is wrong. **Import as draft features…** adds the shapes that fall on the image as draft features (cut at the image edge, origin `import:<file>`), with the file's category or one you choose; they are reviewed and accepted like any other. An imported surveyed outline may be a scorecard reference. Large files are drawn only where you look, simplified to the zoom (a 323,000-vertex KMZ redraws in about 0.3 s).
2. **Map & review**: pan (drag, or right-drag in every tool), zoom with the wheel or the + / − keys in small steps (four per doubling), the toolbar's **− / +** in half doublings, **Fit** (the largest step that shows the whole image) and **1:1**. The line above the map says where the pixels come from (the original's native pixels, an overview stored in the file, or a display overview). Choose **Point**, **Line** or **Polygon** and click on the image; double-click or Enter finishes a line or polygon, Backspace removes the last vertex, Esc cancels. Each new feature is a **draft**. Select it (click it in *Pan*, or in the list), give it a name, category and note, then **Accept** or **Reject**. Moving an accepted feature's vertices returns it to draft. Every change is saved at once in the project file (`.mpsurvey`) with its history. Transparent parts of the image show as a checkerboard; unreadable image data shows as red hatching.
   * **Measure**: choose *Measure* and click points: the status line shows the distance (total and last segment) and, from three points, the closed area and perimeter — geodesic metres from the image's positioning, or pixels on an unpositioned image. Double-click or Enter finishes, Backspace removes the last point, Esc clears. Nothing is saved.
   * **Undo / redo**: ↶ and ↷ on the toolbar, or Ctrl+Z and Ctrl+Y (Ctrl+Shift+Z) on the map or the feature list. They cover drawing, editing details or shape, accepting/rejecting, deleting, Assist proposal decisions (undoing an accepted proposal returns it to pending) and a whole import as one step. Pointing at ↶/↷ names the step. If a feature was changed in another way in between, undo refuses and leaves the project as it is. The undo list lasts while the project is open; every change and every undo stays in the project's history.
   * **Edit shape**: select a feature, press **Edit shape**, then drag vertex squares, drag the small circles between them to add vertices, or click a vertex and press Delete. Enter saves (crossing edges are refused), Esc cancels. A new shape of an accepted feature returns it to draft.
   * **Assist** (M2): choose the method on the toolbar — **colour-region** (one colour range, exact on sharp edges) or **grabcut** (starts from the colour region and refines it with colour models and image edges; better on textured objects such as tree crowns; needs the optional OpenCV package). Use the Assist scorecard to see which works better on your images. Drag a box around an object or click inside it. A blue dashed proposal is grown from similar colours; its bar says the method, area, holes and any warning. **Accept as draft** makes a draft polygon (holes kept) to name, categorise and accept like any other; **Reject** is remembered, so the same box and similarity never propose it again; **Discard** just clears it. While a proposal is shown, **Shift+click** adds an include point (grow into that colour too) and **Ctrl+click** an exclude point (keep that colour out); or use *Next click* in the proposal bar. *Similarity* sets how different a colour may be (default 10); tick *Shadows (shadow-tolerant)* for trees and shadows, where brightness should count less. A proposal is a shape, not a statement of what the material is.
3. **Survey export**: exports only **accepted** features, to KMZ (or KML), optionally with a GeoPackage in the image's own CRS. It is refused while the image is not positioned. Each file is written under a temporary name, renamed when complete, and read back from disk; the result line and the `.report.json` beside the export say how many features were checked. **DXF (CAD, planar)** writes the same accepted features for CAD: one layer per category (`MP_<CATEGORY>`, plus `_LABEL` layers with the names), polygons as closed polylines with their holes, lines as open polylines, points as POINT entities, the review record (name, category, note, status, origin) attached to each entity as XDATA, Z = 0 (no heights from RGB). Coordinates are in the positioning's CRS when it is projected (metres); an image positioned in degrees is written in its UTM zone. DXF has no CRS of its own: it is named in the drawing header, in a `.prj` beside the DXF and in the report. The file is read back and checked before it gets its final name. **Make summary report** writes a printable page (HTML; print it to PDF from the browser) with the accepted features' totals by category (areas with holes excluded, lengths, outer perimeters — geodesic, with planar grid values in the CSV), a map picture with a scale bar, and for each feature how it was made (drawn, Assist with its method, or imported from which file) and when it was reviewed; plus a CSV for spreadsheets, a JSON record and the picture, in `<project>/reports`. An unpositioned image is reported in pixels, marked NOT POSITIONED. The map uses the same bounded reads as Assist; when the image cannot be read that way (no overviews), the features are drawn on a plain background and the report says so. **Make image KMZ…** puts the survey image itself into Google Earth: zoomable 512-pixel tiles (a super-overlay: Google Earth loads only the tiles in view), each placed by its four corners through the image's positioning, with the accepted features on top. Choose the detail: overview (16 Mpx), standard (64 Mpx), high (256 Mpx) or full resolution; the dialog shows the number of tiles, the finest ground pixel and the estimated size first. Tiles are read only through bounded reads, so a striped image without overviews needs its display overviews or a fast copy first (the app says so). Transparent tiles are left out; the file is read back (links, tile sizes, corners) before it is kept. It is a picture for viewing and sharing, not survey data.
4. **Assist scorecard**: measures how closely Assist reproduces outlines you drew by hand. On *Map & review*, draw typical objects with the **Polygon** tool, give each a category, tick **Reference ★** (below the feature details) and **Accept** it (a ★ marks references in the list; an outline that came from Assist cannot be a reference). **Run scorecard** asks Assist for each accepted reference — a box around it with a margin and one click at its most interior point — and compares: **IoU** (overlap; 1 = identical), **precision** (share of Assist's outline inside the reference), **recall** (share of the reference covered) and the **boundary distance** between the outlines (95th percentile, in metres when the image is positioned). A refusal counts as IoU 0 with its reason; draft references are listed but not counted. Nothing is added to your features. **Show on map** draws Assist's outline (cyan, dotted) beside the reference. Each run is kept in the project (the list of earlier runs compares methods and settings) and written as JSON and CSV to the project's `scorecards` folder. The figures are agreement with your own outlines in this project, not accuracy against ground truth; a few references are a small sample.
5. **Heights & volumes**: choose the DSM or DTM GeoTIFF from the same drone survey and state its height reference. Heights are never taken from the photo. For an accepted polygon, **Measure volume** gives the material above and below the *edge surface* (the ground levels along your outline), the *edge plane*, or a *level* you type. Draw heaps along the foot of the slope and pits along the top edge; the page warns when the outline looks wrong. **Work out the cut** digs down to a floor RL and keeps the cover (soil, kankar) apart from the mineral: state the cover thickness (0 if none). Tonnes and dump room appear only when you enter density, recovery and swell. **Save height profile** writes the levels along an accepted line. Areas without height data are reported, not filled. A result is marked OUT OF DATE when the shape, the elevation file or the positioning changes. These are planning figures for a Qualified Person to check. **Draw contours on the map** makes lines of equal level over the whole image or inside a chosen polygon; they appear as an overlay layer (hide or remove it under *Overlay layers*) and, if you wish, as DXF (each line at its true level) and KMZ. The page says how close the lines are to the measured ground; a DSM's lines follow tree and roof tops. **Draw section** cuts the ground along an accepted line: an on-screen view (move the mouse to read distance and level), a PDF sheet at 1:500, 1:1000 or 1:2000 with the same scale for heights, and a DXF. Cuts you worked out show soil and mineral apart. Fill in mine, lease holder, purpose and survey date once; whatever is missing prints as NOT STATED. Every sheet is a DRAFT until a Qualified Person signs it, and benches are not designed.
6. **Distance checks**: is a pit too close to a road, a building, water or the lease boundary? Choose the rules (Rajasthan minor mineral, RMMCR 2017, or major mineral, MCR 2016), say what each road, building and water feature is, and press **Check distances**. Results are TOO CLOSE, TO CONFIRM, NO RULE READ or OK, each with its clause. A kind you have not stated is never guessed: it is OK only when the pit is far enough for every kind it could be. Give a road drawn as a line its full width, or draw its outer edge as a polygon. Mark the lease polygon as *lease boundary* to check for working outside it; a barrier inside the lease is checked only when you type its width and where the figure comes from. **Show the part that is too close on the map** draws it. Only drawn and accepted features are checked, and the page says when the image ends too soon. It is not an approval: a permission can allow less, and a Qualified Person must confirm.
7. **Year-wise plan**: a first draft of what is dug each year. Draw the final edge of the pit as a polygon, accept it, and choose it here (step 5 must have an elevation file). Type the figures from the lease papers: deepest floor, bench height, width and face slope, the same for the soil and other cover, how far the cover is kept ahead of the mineral, density, recovery, years, and a yearly target or limit. Nothing is assumed. The pit is laid out in benches, cover is dug apart and first, and every year ends with a pit that keeps the same bench rules. The working starts from the old pit (accepted *disturbed / excavated ground*) or from one side; *Moves out* shows how far it goes each year. With a waste dump chosen, its room is compared with the waste year by year, and a dump on the pit is reported. The distance checks of step 6 are repeated for the pit limit. **Show the years on the map** makes one overlay layer per year; **Save CSV and DXF** writes the table, notes and typed values, and the benches of each year on their own layers. It is a DRAFT for the mining engineer: no haul road ramp, ground water, grade or slope stability.

What it does not do: it infers no heights, volumes, legal or lease boundaries, geology or designs from RGB pixels. A line drawn on the image is not a surveyed boundary, and a red outline drawn into an image is a picture, not an authoritative lease boundary.

## What the figures do not mean

* An assigned category is not proof that the category is right.
* Agreement with the coordinates printed on the drawing is not survey accuracy.
* Independent accuracy needs independent survey checkpoints or signed reference labels. Until those exist, it is shown as not measured.
* A professional (QP) review is always required. Suitability for submission is not assessed by the app.
