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
3. **Survey export**: exports only **accepted** features, to KMZ (or KML), optionally with a GeoPackage in the image's own CRS. It is refused while the image is not positioned. Each file is written under a temporary name, renamed when complete, and read back from disk; the result line and the `.report.json` beside the export say how many features were checked. **DXF (CAD, planar)** writes the same accepted features for CAD: one layer per category (`MP_<CATEGORY>`, plus `_LABEL` layers with the names), polygons as closed polylines with their holes, lines as open polylines, points as POINT entities, the review record (name, category, note, status, origin) attached to each entity as XDATA, Z = 0 (no heights from RGB). Coordinates are in the positioning's CRS when it is projected (metres); an image positioned in degrees is written in its UTM zone. DXF has no CRS of its own: it is named in the drawing header, in a `.prj` beside the DXF and in the report. The file is read back and checked before it gets its final name. **Make summary report** writes a printable page (HTML; print it to PDF from the browser) with the accepted features' totals by category (areas with holes excluded, lengths, outer perimeters — geodesic, with planar grid values in the CSV), a map picture with a scale bar, and for each feature how it was made (drawn, Assist with its method, or imported from which file) and when it was reviewed; plus a CSV for spreadsheets, a JSON record and the picture, in `<project>/reports`. An unpositioned image is reported in pixels, marked NOT POSITIONED. The map uses the same bounded reads as Assist; when the image cannot be read that way (no overviews), the features are drawn on a plain background and the report says so. **Make image KMZ…** puts the survey image itself into Google Earth: zoomable 512-pixel tiles (a super-overlay: Google Earth loads only the tiles in view), each placed by its four corners through the image's positioning, with the accepted features on top. Choose the detail: overview (16 Mpx), standard (64 Mpx), high (256 Mpx) or full resolution; the dialog shows the number of tiles, the finest ground pixel and the estimated size first. Tiles are read only through bounded reads, so a striped image without overviews needs its display overviews or a fast copy first (the app says so). Transparent tiles are left out; the file is read back (links, tile sizes, corners) before it is kept. It is a picture for viewing and sharing, not survey data. **Make surface plan (PDF)** draws the accepted features on an A3 to A0 sheet at 1:500, 1:1000 or 1:2000: choose the area (the lease boundary once it is marked in step 6, any accepted polygon, or the whole image), the contour interval and the scale, or leave them automatic. The sheet has the coordinate grid, true north, a 25 cm scale bar, a legend of what is on it, the marks (category *marker / reference*) with latitude and longitude as drawn, and mine, lease holder, purpose and survey date. Contours need an elevation file from step 5; without one the plan is made and says so. Print at 100 % ('actual size') and check the scale bar with a ruler. It shows only what was drawn and accepted, and it is a DRAFT for the Qualified Person, not a statutory plan.
4. **Assist scorecard**: measures how closely Assist reproduces outlines you drew by hand. On *Map & review*, draw typical objects with the **Polygon** tool, give each a category, tick **Reference ★** (below the feature details) and **Accept** it (a ★ marks references in the list; an outline that came from Assist cannot be a reference). **Run scorecard** asks Assist for each accepted reference — a box around it with a margin and one click at its most interior point — and compares: **IoU** (overlap; 1 = identical), **precision** (share of Assist's outline inside the reference), **recall** (share of the reference covered) and the **boundary distance** between the outlines (95th percentile, in metres when the image is positioned). A refusal counts as IoU 0 with its reason; draft references are listed but not counted. Nothing is added to your features. **Show on map** draws Assist's outline (cyan, dotted) beside the reference. Each run is kept in the project (the list of earlier runs compares methods and settings) and written as JSON and CSV to the project's `scorecards` folder. The figures are agreement with your own outlines in this project, not accuracy against ground truth; a few references are a small sample.
5. **Heights & volumes**: choose the DSM or DTM GeoTIFF from the same drone survey and state its height reference. A file in degrees (latitude and longitude) works as it is. Heights are never taken from the photo. For an accepted polygon, **Measure volume** gives the material above and below the *edge surface* (the ground levels along your outline), the *edge plane*, or a *level* you type. Draw heaps along the foot of the slope and pits along the top edge; the page warns when the outline looks wrong. **Work out the cut** digs down to a floor RL and keeps the cover (soil, kankar) apart from the mineral: state the cover thickness (0 if none). Tonnes and dump room appear only when you enter density, recovery and swell. **Save height profile** writes the levels along an accepted line. Areas without height data are reported, not filled. A result is marked OUT OF DATE when the shape, the elevation file or the positioning changes. These are planning figures for a Qualified Person to check. **Draw contours on the map** makes lines of equal level over the whole image or inside a chosen polygon; they appear as an overlay layer (hide or remove it under *Overlay layers*) and, if you wish, as DXF (each line at its true level) and KMZ. The page says how close the lines are to the measured ground; a DSM's lines follow tree and roof tops. **Draw section** cuts the ground along an accepted line: an on-screen view (move the mouse to read distance and level), a PDF sheet at 1:500, 1:1000 or 1:2000 with the same scale for heights, and a DXF. Cuts you worked out show soil and mineral apart. Fill in mine, lease holder, purpose and survey date once; whatever is missing prints as NOT STATED. With *with the years of step 7* ticked, the section also shows what the year-wise plan digs along that line: each year in its own colour, cover hatched, with the areas per year in the result; such a section goes OUT OF DATE when the plan changes. Every sheet is a DRAFT until a Qualified Person signs it.
   * The app looks at how fine the heights in the file really are. A satellite model spread over small cells, or heights rounded to whole metres, can look like a drone survey. It is then named with ⚠ beside the file, in the volumes and contours, and in the reports of steps 8 and 10. Ask the survey team for the DSM or DTM of the drone survey itself. A "before" model like that is enough for a rough total, not for what was dug in a month.
   * Survey software often fills gaps with smooth heights of its own: at the edges, over water, and where the photos did not match. In one public drone file such ground was 51 m wrong. The app looks for places that are far smoother than the rest of the file, and says *NOT MEASURED* under the file name, with volumes, contours and the year-wise plan, and in steps 8 and 9. Do not use figures from such ground: draw the area smaller, or have the place flown again. Still water looks the same.
6. **Distance checks**: is a pit too close to a road, a building, water or the lease boundary? Choose the rules (Rajasthan minor mineral, RMMCR 2017, or major mineral, MCR 2016), say what each road, building and water feature is, and press **Check distances**. Results are TOO CLOSE, TO CONFIRM, NO RULE READ or OK, each with its clause. A kind you have not stated is never guessed: it is OK only when the pit is far enough for every kind it could be. Give a road drawn as a line its full width, or draw its outer edge as a polygon. Mark the lease polygon as *lease boundary* to check for working outside it; a barrier inside the lease is checked only when you type its width and where the figure comes from. **Show the part that is too close on the map** draws it. Only drawn and accepted features are checked, and the page says when the image ends too soon. It is not an approval: a permission can allow less, and a Qualified Person must confirm.
7. **Year-wise plan**: a first draft of what is dug each year. Draw the final edge of the pit as a polygon, accept it, and choose it here (step 5 must have an elevation file). Type the figures from the lease papers: deepest floor, bench height, width and face slope, the same for the soil and other cover, how far the cover is kept ahead of the mineral, density, recovery, years, and a yearly target or limit. Nothing is assumed. The pit is laid out in benches, cover is dug apart and first, and every year ends with a pit that keeps the same bench rules. The working starts from the old pit (accepted *disturbed / excavated ground*) or from one side; *Moves out* shows how far it goes each year. With a waste dump chosen, each year's waste is put on it (see below). The distance checks of step 6 are repeated for the pit limit. **Show the years on the map** makes one overlay layer per year; **Save CSV and DXF** writes the table, notes and typed values, and the benches of each year on their own layers. **Make the plan sheets (PDF)** writes one page for all years (ground coloured by the year it is first dug, benches with their levels, dump, table) and one page for the end of each year, at 1:500, 1:1000 or 1:2000; the names on the sheets are typed below the buttons (the same ones as under *Section drawing* in step 5).
   * *Waste dump* (optional): draw the dump area as a polygon, accept it and choose it. Type its top level, its side slope, and the height and width of its terraces (leave both blank for one slope without terraces), and choose the side where the dumping starts. The foot stays inside the area, the terraces are built from the bottom up, and each year's rejects and cover (not the topsoil, not what is filled back) are added. The page says how high and how large the dump gets, the year in which it is full and what top level would hold the rest, how much of it is finished for planting, and whether it lies on the pit or outside the lease boundary marked in step 6. State the narrowest working width too, so that no terrace is made too narrow for a truck. No ramp, drain or wall is designed and its stability is not checked.
   * *Haul road into the pit* (optional; blank = no road): type its full width with drain and safety bund, the gradient (1 in …) and the tightest turn, and choose where it enters: a side of the pit, or an accepted point or line that comes to the pit's edge. The road is laid down along the wall, the benches are laid out again round it, and the page says how much mineral it leaves standing, how deep it gets, and in which years a temporary ramp is still needed. Floors it cannot reach are not counted. No width or gradient is checked against the regulations: confirm them yourself.
   * *Backfilling the worked-out part* (optional; blank = none, needs the swell factor): type the top level of the fill, its side slope and how far it stays behind the digging. Each year's rejects and cover (not the topsoil) go into the part of the pit that was finished before that year; the rest goes to the dump, and *Dump room* counts only that rest. The fill never lies on the haul road or above the old ground.
   * The road, the fill and the dump are shown on the map, on the plan sheets, on sections, and in the CSV and DXF (the road's centre line and the foot of the dump as 3D lines with their levels).

   * **Make the plan report (PDF)** puts everything in one file, saved in the project's *reports* folder: a first page with the names, the main figures, what must be settled first and the photo with the outlines; then the typed values, the years, the waste and the dump, the haul road, the distance checks (run again at that moment), and every open point with an empty column for the Qualified Person's decision; then the drawings at their true scale: the surface plan (when a lease boundary is marked in step 6), the year sheets, and the sections you made in step 5 that cross the pit or the dump. Type the names below the button first; what is blank is printed as NOT STATED. The plan must be up to date. Print the drawings at 100 % for the scale to hold.
   * Without a yearly target the pit is shared evenly over the years. The working moves in steps, so the years differ a little. When the end of an old wall gives way and much ground comes free at once, one year ends short: the plan names it and gives both tonnages. Decide by hand which year takes that ground, or try another side to start from.

   It is a DRAFT for the mining engineer: no ground water, grade, or stability of slopes, fill and dump.

8. **Two surveys**: what was really dug and dumped between two dates. You need two elevation files (DSM or DTM GeoTIFF) of the same site.
   * The file of step 5 is one survey. Choose the other one here, say whether it is a DSM or DTM and what its height reference is, and type the date of each survey (day-month-year). Either file may be the older one.
   * Two surveys never agree exactly in height. Draw a polygon on ground that did NOT change (a road, a yard, bare rock), accept it, and click it in the list; several pieces on different sides of the working are better than one. The height difference found there is taken out everywhere, and the scatter there decides how small a change still counts. Keep the polygon on the bare ground: where it runs over trees, water or the edge of the survey, that part is left out and the page names the piece. When too little steady ground is left, or the pieces do not agree with each other, nothing is compared and the page says why. Without such ground you must type the smallest change that counts, and the page says that a height difference between the surveys stays in the volumes.
   * When one file is a coarse model (from a satellite, for example), mark at least three pieces of unchanged ground, on different sides. The page then gives a ROUGH TOTAL with a wide *±*, and about one time in five the true volume lies outside even that. It is good for a first idea, not for settling a quantity.
   * Heights on water and on trees are not ground. Draw a sump, a pond or a wood in Map & review, give it the category *water* or *vegetation* and accept it: with **Leave out water and vegetation** ticked it is not counted, and the page says what the heights there did. Do this when "Outside these areas" shows far more than was really moved.
   * **Compare the two surveys** lists every accepted polygon (not the lease, not the unchanged ground) with the m³ dug, the m³ put down, the changed area, the deepest cut and the highest rise. *±* is what the volume moves by if the height difference is out as much there as it differs between the pieces of unchanged ground; a thin layer over a wide area is much less sure than a deep cut of the same volume. It is not the accuracy of the survey. What happened outside all areas, and outside the lease boundary marked in step 6, is said. The page also warns when one survey lies sideways of the other, when one is tilted, and when the "unchanged" ground did change.
   * *Compare with the plan of step 7*: choose a year. The plan must have been made from the older survey, so keep that file in step 5 and choose the newer one here. The page then says how many tonnes and m³ are dug against the plan, what was planned by then and not dug yet, what was dug early, and what was dug where the plan never digs.
   * **Show the changes on the map** makes layers (red: dug, blue: put down, and the differences from the plan). **Save CSV** writes all figures. **Make the report with the coloured map (PDF)** writes the figures, how sure they are, the points to check with room for a decision, the coloured map at its true scale (a site too large for 1:2000 is drawn at 1:5000 or 1:10000), and the pit against the plan.
   * For monthly or yearly quantities, press **Keep it in the quantity register** after each comparison (step 10). This page itself holds only the latest one.

   It cannot see what was dug and filled again between the two dates, or why the ground changed. In a DSM, trees and vehicles appear as changes. Volumes are as they lie (a dump is loose); they are not tonnes sold.

9. **Accuracy check**: how many cm the elevation file is off, against points a surveyor measured on the ground (DGPS or total station).
   * Ask the surveyor for a list as CSV, TXT or Excel (.xlsx), one point a line: name, east, north, height. For example:

     ```
     Point,Easting,Northing,RL
     CP1,500012.350,2699984.120,301.254
     CP2,500087.900,2699941.700,298.870
     ```

     The columns are found by their names; without names the numbers are compared with where the file lies. The page says how the list was read: look at that line. Latitude and longitude work too: type `4326` as the coordinate system of the list. An old `.xls` must be saved again as `.xlsx`.
   * Good points: at least 30, spread over the whole lease and at different depths, on open even ground, 3 m or more from any step or edge, and NOT used to make the elevation file. Points that were used to make it only show that the file fits them. Say on the page which of the two they are.
   * Type how exact the points are and the limit you want to hold the file to, both in metres (5 cm is `0.05`). The app sets no limit itself: IBM's procedure for drone surveys names none.
   * The page shows the RMSE (the usual figure for "how far off"), the average, the worst point, and what that means in m³ for every accepted area. It names a point that does not fit, a file that is too high or too low everywhere (often a wrong height reference), one that is tilted or bent like a bowl, and says when there are too few points.
   * It also names a point that lies where the file was probably never measured (see step 5), and a point so far from the others that its numbers must be wrong in the list.
   * A point is never dropped by itself. **Leave the chosen point out** asks for the reason, and the report prints the point, the reason and the result with it.
   * **Show the points on the map** makes layers (blue: file too high, red: file too low). **Save CSV** writes all figures. **Make the accuracy report (PDF)** writes the result, a picture of the points, the volumes and every point. The plan report (step 7) and the report on two surveys (step 8) then say how good the heights are; without a check they say NOT CHECKED.
   * The file of step 8 has its own check: choose it at the top of the page.

   It checks heights only, not whether the file lies in the right place sideways.

10. **Quantity register**: how much was dug and dumped, month after month and by year (April to March).
   * After every new survey: put the earlier file in step 5 and the new one in step 8 (or the other way round), compare them in step 8, and press **Keep it in the quantity register**. The register keeps a copy of the figures; it does not change when you draw or compare something else later.
   * Survey at the end of every month if you can. A survey within 3 days of the first of a month counts as taken on it. When a period runs over the end of a month, its volume is divided by days: the page and the report then say *divided by days*, which is an estimate, not a measurement.
   * No day is counted twice. When two comparisons cover the same days, the shorter ones are added up. Once a year, compare the first survey with the last one directly and keep that too: the register uses it as a check and says how far the sum of the months is from it.
   * Days without a survey are named *NOT SURVEYED*. Nothing is filled in for them.
   * **Show** one area to see its own figures. Areas are known by their name, so keep the names the same. Type the weight of what is dug there (t/m³) to get tonnes; they are everything dug in that area, waste and cover included.
   * The same period again: the app asks before it replaces the old figures. **Leave the chosen line out** asks for a reason, which is printed. What was replaced or removed stays in the project's history.
   * Use one project for one site: only the elevation files change each month. If you made a new project for a new photo, open the newest one and press **Take in the register of another project…**. The other project is only read. Its t/m³ and the books typed in step 11 come along where this project has none.
   * With a year-wise plan (step 7) whose first year is typed like 2027-28, the report sets what was dug in the pit beside what the plan digs in that year.
   * **Make the register report (PDF)** writes the years, a picture of how fast it went, the months, the areas, every period, the surveys used and the points to check. **Save CSV** writes the same for a spreadsheet, for every area.

   These are volumes measured from surveys, not tonnes sold. What was dug and filled again between two surveys is not seen.

11. **Weighbridge check**: do the tonnes in your books agree with the survey?
   * It needs the quantity register (step 10) with a drawn pit. A dump and a stockpile drawn as areas of their own make it better. The three must not lie on one another.
   * State what the figures rest on, then press **Use these values**: the pit; the weight of the mineral in the ground (t/m³); whether your books hold the *production* (weighed out of the pit) or the *despatches* (weighed out of the mine); and what to do about the waste. The waste can be what the dump grew by (divided by the swell factor), a figure you type for each month (m³ in the ground), or none. For despatches also choose the stockpile and its loose weight, or say that there is none.
   * Choose a month in the list, type its tonnes and press Enter; the next month is chosen by itself. Leave a month blank when you do not know it. Blank is not 0.
   * Only whole months with a survey at both ends are compared. When a survey was missed, the months are compared together (*May to June 2026*). Nothing is divided by days here.
   * The page shows the survey's tonnes, the tonnes of the books, the difference and its %, for each span and together. You may type the difference that is still in order for you. The app has no limit of its own: none was found in the rules read.
   * Look at the notes. A difference that is about the same every month often comes from the t/m³, the swell factor or the weighbridge; the report prints the t/m³ at which the two would agree. Differences that cancel out over the months often come from timing or from a stock that is not counted.
   * **Make the report (PDF)** and **Save CSV** write the comparison, how the survey's tonnes come about, everything you stated and typed, and the points to check.

   A difference does not say who is wrong. What you type is not checked against slips or returns.

What it does not do: it infers no heights, volumes, legal or lease boundaries, geology or designs from RGB pixels. A line drawn on the image is not a surveyed boundary, and a red outline drawn into an image is a picture, not an authoritative lease boundary.

## Survey folder → plans + KML

The first line of the second group, **Folder → plans + KML**, makes a whole set of drawings from one folder: the surface plan, the five year plans, the layout, environment and closure plans, a Google Earth file of each, and a Word summary. The drawings are made by a separate program, **MinePlan Generator**, which must be on the PC with its own Python environment. It is not part of MinePlan Earth. If it is not found, press **Where is the plan maker…** once and choose its folder. Nothing is uploaded.

1. Put the files of **one lease** in one folder:

   | File | Needed | How it is recognised |
   |---|---|---|
   | Drone height map (DTM) | yes | a `.tif` with `DTM` in its name |
   | Pillar list | yes, unless the old plan gives the pillars | Excel (`.xlsx`) or CSV with `pillar` or `coord` in its name; columns Pillar, Latitude, Longitude |
   | Photo (orthomosaic) | to draw on | a `.tif` with `ORTHO` in its name |
   | Mining scheme | for the year plans, or type the figures | PDF |
   | Old plan | if there is one | DXF or DWG |

2. **Choose the survey folder…** The table says what was found, what the tool makes itself and what is missing. Your files are only read.
3. **Open its photo and suggest.** The app opens the photo, draws the lease line and the pillars from the pillar list, and suggests pits, dumps and roads from the height map (up to half a minute). All of them are **drafts**.
   * Click a line in the list and press **Show it on the photo**. If the outline is right, press **Accept the chosen**. If not, correct it in *Map & review* (**Edit shape**) or press **Reject the chosen**. Several lines can be chosen at once with Ctrl or Shift. Undo works.
   * A suggestion says how deep or high it is and how much of its edge is steep. The heights cannot tell waste from a mineral stack, a crusher's ramp or a natural mound: rename it (*Stack 1*) or delete it.
   * Where a pit or dump ends level with the ground on one side, as in a quarry open to a hillside, the outline comes out too small or is missed. Draw it yourself. A pit filled to the old level is not seen. On steep hills and in woods look twice.
   * Very small pieces are only counted. Tick **also the small and less clear ones** and press **Suggest again** to get them. What you accepted, corrected or rejected stays as it is.
   * A road is suggested as a line along its middle, with the width that is level across. Drains and bunds are not in that width: correct it in *Distance checks*. Only roads in the lease and up to 50 m around it are suggested.
   * Look at every suggested road. The edge of a yard or a field, a bank or a heap's foot can look like one: on the quarry it was tried on, about one third of the suggested length was no road, and about one fifth of the real roads was missing. A road that is level with the ground beside it, without a bank or bund, is not found: draw it yourself. Level benches in a pit are left out; a ramp is kept.
   * Roads need a height map with a cell of 1 m or finer. If yours is coarser, the page says so and suggests only pits and dumps.
   * Buildings, ponds and power lines are not suggested. Draw them in *Map & review*, name them and accept them.

   The page then lists which accepted shapes go on the plans, and as what:
   * by the name: *Pit*, *Quarry*, *Dump*, *OB*, *Road*, *Office*, *Crusher*, *Shed*, *Temple*, *Nala*, *Well*, *Wall*, *Electric line*, and so on;
   * otherwise by the category (excavated ground, road, structure, water, stockpile, vegetation).
   * Names with *limit*, *lease*, *boundary*, *proposed*, *planned* or *year* are left out: they are not what stands there today. What is left out is listed.
   * A road drawn as a line gets the width stated in *Distance checks*, or the width typed here.
4. Type the figures the papers do not give: M.L. No., mineral, EC limit, bench height, the tonnes of each year. Without yearly tonnes only the surface plan is made. Nothing is made up. Geology, financial rates and the rest are typed in the plan maker: press **Open the plan maker's own window**, choose the same folder there, and afterwards press **Look again** here.
5. **Make the plans and KML files.** A new folder is made in `MinePlan Output` inside the survey folder; earlier ones stay. Then **Show the chosen plan on the photo**, open it in Google Earth, or open the Word summary. *Left to do* lists what is still missing.

Good to know:

* Without accepted pits and dumps the plan maker guesses them itself. On one large quarry it guessed 46 pits and 63 dumps where there is one pit. So accept or draw them first.
* When the folder holds an old plan drawing, the pits, dumps and roads come from that plan and not from the photo. The page says so.
* *Nothing drawn for* beside a plan names the lines of its index that were not found. Look at them before the plan is used.
* Everything made here is a DRAFT. A Qualified Person must check it.

### The 7.5 m barrier in files you already have

Google Earth files that the plan maker makes straight from an old drawing often lack the 7.5 m barrier, because the line lies on a layer that does not say what it is. At the bottom of the same page:

1. Press **Choose KML or KMZ files…** and choose one or many files of one folder.
2. Every plan in every file is looked at. Where the barrier is missing, it is worked out 7.5 m inside the `LEASE BOUNDARY` of that file.
3. The files that needed it are written as copies into a new folder, `7.5 m barrier`, beside them. Your files stay as they are.

* A barrier that is there is never changed or doubled. If it comes nearer than 6.5 m to the lease line, the page says so. Then either that line is wrong, or the coordinates of a pillar do not agree with the lease line on the drawing: check both.
* The added line says in Google Earth that it was worked out and not read from the drawing. The width of 7.5 m is the one the plans name; the Qualified Person confirms it.
* No line is made where the file has no closed lease boundary, more than one, or a lease too narrow for it. The reason is shown.
* Files made with **Make the plans and KML files** are checked in the same way by themselves.

## What the figures do not mean

* An assigned category is not proof that the category is right.
* Agreement with the coordinates printed on the drawing is not survey accuracy.
* Independent accuracy needs independent survey checkpoints or signed reference labels. Until those exist, it is shown as not measured.
* A professional (QP) review is always required. Suitability for submission is not assessed by the app.
