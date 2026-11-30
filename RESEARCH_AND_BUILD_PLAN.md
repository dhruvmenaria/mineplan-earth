# MinePlan Earth: reliable conversion first, mining-plan generation second

Research and repository review: 30 November 2026. Scope: the existing Windows desktop application, version 0.23.0. This is a proposed build plan, not a claim that the proposed work is implemented or that a government authority has certified the application.

## 1. Decision

Keep the current Python application and improve it in stages. Use a CAD engine to read DWG, deterministic geometry and coordinate code to perform conversion, and optional AI to help interpret ambiguous drawing content. Do not make an AI agent responsible for recreating coordinates or redrawing the source during conversion.

The first product should do this:

**Open DWG/DXF → identify maps and their coordinate evidence → interpret each map's legend → show only decisions needing review → export the correct destination format → produce an evidence report.**

The second product, built after the first is dependable, should use structured survey and engineering inputs to generate drawings and reports. The converter and its verification engine then become the independent checks on those generated outputs.

“Perfect for every file without any problem” is not a defensible technical promise. A drawing may contain missing external references, proprietary objects, wrong coordinates, or no geographic reference at all. A reliable product must explain those cases rather than silently invent the missing information. Our practical target is a well-defined supported drawing range, complete accounting of its content, accurate conversion within an agreed error budget, and fast review of exceptions.

## 2. What we have, and what remains unproven

Repository inspection covered the README, extraction engine, grouped exporter, coordinate helpers, classification benchmark and saved offline audit. The full current test suite was run: **127 passed**. No paid AI requests, new field survey checks, live portal uploads, or fresh conversion of the entire drawing collection were performed for this research.

| Area | Existing implementation | Next gap |
|---|---|---|
| DWG input | External converter adapter; separate converter license | Select a commercially suitable backend and compare DWG against its DXF output |
| CAD extraction | Adapted MIT engine, nested block matrices, curves, surfaces, styles and issue reporting | Formal support matrix and traceable accounting of expanded instances and dependencies |
| Repeated plates | Detection, clipping, shared alignment, review warnings | Broader plate layouts, scale differences and explicit per-plate identity |
| Coordinates | CRS conversion, controls, fit diagnostics, numerical round-trip checks | One transformation policy throughout; stronger independent verification and provenance |
| Classification | Legends, vocabulary, spatial evidence, reviewed rules | Difficult layer-0 drawings, mixed meanings, annotation separation and destination mapping |
| AI | Bounded proposals, connected groups, source-bound human approval | Whole-drawing queue, cost budget, checkpoints and measured model comparison |
| Large files | Indexed ASCII subsets, frozen core settings, sequential bulk parts | Large mixed layer 0, large BLOCKS sections and bounded intermediate storage |
| Quality | Geometry/source checks and a reference-sample workflow | Independent labelled real drawings and accepted portal pilot cases |

The saved `output/grouped-review-audit.json` reports classification coverage of **80.70% for updated, 86.48% for SHIVSHANKAR and 92.07% for mitra mine**. These are previous local audit results, include saved review rules where stated, and have not been re-measured in this research. Their independent accuracy fields are still `not_measured`. Coverage excludes unsupported or omitted source objects, so it is not an extraction-completeness score.

The same audit shows why grouping is useful: the first 12 review cases cover 131, 201 and 56 objects respectively. This is potential review scope, not proof that AI would classify those objects correctly.

## 3. Research findings that change our design

### DWG reading needs a deliberate engine choice

ODA documents both command-line conversion and an optional audit/repair operation. Its current FAQ says non-members may use the free example applications for non-commercial applications only. For consultancy work, do not assume that a free download permits production use or redistribution. Confirm the applicable membership/agreement before choosing this backend. Work on copies and record whether a repair was applied. [ODA converter](https://www.opendesign.com/guestfiles/oda_file_converter), [ODA usage FAQ](https://www.opendesign.com/faq/question/what-are-oda-viewer-and-oda-file-converter).

Autodesk RealDWG is an alternative native DWG/DXF SDK for C++/.NET applications and does not require installed AutoCAD. AutoCAD Core Console is a separate route: it uses an installed AutoCAD engine, supports scripts and APIs, and has command/API restrictions. It is useful if the consultancy already has a suitable installation and entitlement; it is not our default assumption because Dhruv does not have AutoCAD. Cloud Automation is another future option with separate cost and upload implications. [RealDWG](https://aps.autodesk.com/developer/overview/realdwg-api), [RealDWG licensing and host distinction](https://forge.autodesk.com/developer/overview/realdwg-api), [Core Console](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-Core-Console/files/AUTOCAD_CORE_CONSOLE.html), [APS Automation](https://aps.autodesk.com/en/docs/design-automation/v3/developers_guide/overview/).

**Proposed choice:** retain backend adapters. Begin with DXF files and an appropriately licensed DWG backend; run a small comparison before buying or deeply integrating an SDK. Test custom objects, Xrefs and the actual team drawings, rather than accepting a general DWG read/write claim as proof of mining semantics.

### Streaming exists, but swapping one reader is insufficient

`ezdxf.addons.iterdxf` reads modelspace entities one at a time, including files beyond 5 GB, but supports ASCII DXF only. Its simple foreign-entity transfer does not preserve all resources, and INSERT has document dependencies. Streaming also does not substitute for structural validation. [iterdxf documentation](https://ezdxf.readthedocs.io/en/stable/addons/iterdxf.html).

Our partitioner still keeps ambiguous layers in a core file, rejects an oversized core and copies non-ENTITIES sections into temporary parts. Therefore, a huge mixed layer `0` or BLOCKS section remains a real limit. The solution is a multi-pass pipeline with disk-backed context, not just more temporary layer files.

### Geographic metadata is evidence, not automatic proof

ezdxf can obtain a WCS-to-CRS transform from GEODATA, but documents support only for tested Local Grid configurations. Disabling checks can produce incorrect results. We should recognize unsupported configurations, rather than force them through. [GeoData documentation](https://ezdxf.readthedocs.io/en/stable/dxfobjects/geodata.html).

PROJ warns that a ballpark transformation can omit a needed datum shift. Our vendored engine has strict transformation options, but some application-level helper transformers use only `always_xy=True`. Audit and unify these paths before claiming consistent strict behavior. [PROJ transformation selection](https://proj.org/en/stable/development/reference/functions.html), [PROJ glossary](https://proj.org/en/stable/glossary.html), [pyproj Transformer](https://pyproj4.github.io/pyproj/stable/api/transformer.html).

### CAD appearance and geographic meaning are different outputs

KML supports geographic features and styles, not a complete AutoCAD sheet renderer. We can preserve feature position and meaning while deliberately excluding a title block from the ground map. Full CAD fonts, dash patterns, hatches and annotation placement require a different fidelity target. GDAL also documents styling and geometry limitations; using another parser is useful for comparison, but does not automatically preserve everything. [KML reference](https://developers.google.com/kml/documentation/kmlreference), [GDAL DXF driver](https://gdal.org/en/stable/drivers/vector/dxf.html).

### A generic “government export” is too broad

IBM's FAQ describes UTM-based maps and electronic KML/KMZ/SHP submissions. A particular 2022 scrutiny document asks for synchronization with CAD and distinct mining-feature boundaries, and says contours/grids are unnecessary in that case. This is useful evidence for a clean mining export, not a universal rule for every authority or future submission. [IBM FAQ](https://ibm.gov.in/writereaddata/files/09082021173248FAQ%20on%20MINING%20Plan.pdf), [Bhod scrutiny, page 4](https://ibm.gov.in/writereaddata/files/07272022163054Bhod_LST_RRMinerals_RMG.pdf).

The PARIVESH **KYA** SOP, page 18 as printed, lists KMZ and KML files larger than 200 MB among unsupported cases. Its MultiGeometry wording also needs interpretation/testing before turning it into a hard validator. These are KYA-specific instructions, not evidence of a universal limit across all PARIVESH modules. An indexed IBM applicant manual mentions a 10 MB upload allowance, but the original document redirected and could not be opened directly in this research; treat that limit as unconfirmed until tested against the actual upload field. [PARIVESH KYA SOP](https://parivesh.nic.in/kya/assets/sop_file/sop_kml_creation.pdf), [IBM applicant manual link](https://miningplan.ibm.gov.in/MINING_PLAN/uploaddoc/165788454662d14f8211141Applicant_User_Manual_MPAS.pdf).

Build versioned destination profiles and confirm the live target workflow before calling an export submission-ready.

## 4. Proposed conversion architecture

```text
Source DWG/DXF, plus optional survey controls/reference files
   ↓
Read-only intake and dependency inventory
   ↓
DWG backend → working DXF + conversion diagnostics
   ↓
Pass 1: entity/block/layout index and source ledger on disk
   ↓
Pass 2: plate detection, control fitting, legend interpretation
   ↓
Frozen project context: transforms, units, legends, profile, reviewed rules
   ↓
Pass 3: bounded extraction → local geometry → classification → disk feature store
   ↓
Review queue: coordinates / uncertain classifications / geometry issues
   ↓
Destination writer → reopen and verify actual output
   ↓
KML/KMZ deliverables + report + manifest
```

### A. Preserve source identity and reconcile everything

Copy/hash the input; preserve the original. Inventory DWG/DXF version, units, layouts, external dependencies, entity types, blocks and reference paths. Missing Xrefs must appear as an explicit omission; do not fetch arbitrary reference paths automatically.

Introduce a stable identity such as:

`source_hash / layout / INSERT-instance-path / entity_handle / output-part`

A block definition's handle is not enough when the block is inserted repeatedly. Record definition-to-instance lineage and every normalization, expansion, clipping or deliberate omission.

The accounting is hierarchical: one INSERT can expand into many source instances, and one instance can produce several output features. Do not compare raw DXF entity count directly with KML placemark count. Reconcile each stage separately:

1. Indexed source references → processed, intentionally excluded, unsupported or failed.
2. Expanded instances → retained/clipped pieces, duplicate aliases, annotations or review items.
3. Retained feature pieces → emitted feature IDs, rejected features or profile exclusions.

No unaccounted objects is the target. An unsupported critical lease boundary still prevents a verified result, even when its omission is correctly counted.

### B. Establish coordinates once and preserve the explanation

Use this evidence order: verified survey controls or authenticated boundary data; supported embedded CRS/geodata checked against the drawing; explicit known CRS with checks; drawing GPS labels; manual anchors. Record disagreements instead of silently letting one overwrite another.

Keep these operations separate: OCS/block-to-WCS geometry, plate alignment, unit conversion/local-grid calibration, then CRS-to-WGS84 transformation. Compose them in a documented order and apply each exactly once. A printed scale such as 1:1000 is not by itself the modelspace unit scale.

For side-by-side plates, share the geographic calibration. Reuse one scale/orientation only when corresponding geometry supports it; drawings with genuinely different plate scales need explicit per-plate transforms in the same project context. Never independently recalibrate arbitrary file chunks.

Two distinct matched points can determine a 2D similarity transform, but fitting those two points cannot independently validate it. Prefer redundant well-distributed points, inspect mismatches/outliers, and use independent held-out checks where available. Store fit scale, rotation, residuals, check-point errors, spatial distribution, source precision and units. Rounded GPS text limits what can be concluded.

A low numerical round-trip error proves computational stability, not correct location. Google Maps imagery/API access cannot recover an unknown survey datum or prove cadastral accuracy. If no usable geographic anchors exist, allow local drawing inspection and explain why a defensible geographic export needs an anchor.

Keep the existing acknowledged unverified export path for usable but suspect fits. Clearly distinguish it from a verified submission candidate. Do not force Dhruv to edit every DXF, and do not hide uncertainty to avoid an error dialog.

### C. Learn legends per plate and separate map content from sheet furniture

Detect INDEX/LEGEND tables, geological indexes, year keys and title blocks. Recognize their rows and pair each label with its symbol sample. Retain color, linetype, width, block identity, hatch pattern and geometry type as evidence. Resolve BYLAYER/BYBLOCK inheritance before comparing styles.

Use a structured feature identity: category, existing/proposed status, year, plate, role and source evidence. Preserve the original legend term while separately mapping it to our vocabulary and, when configured, the destination vocabulary. An arbitrary newly discovered legend term is not automatically an approved government category.

For layer `0`, interpret each object or justified connected group. A white line can be a section line, road edge, frame or pit detail; a source layer name alone cannot decide this. Use legend agreement, block ancestry, nearby labels and geometry relations. Preserve uncertainty when evidence conflicts.

Treat section lines, spot levels, survey stations, dimensions, frames and certifications as distinct roles. In submission profiles, exclude sheet furniture using explicit evidence. Do not discard every closed rectangle, every white line, or every unknown hatch. The current clean-profile treatment of unknown hatches needs review because an unclassified hatch can carry geological meaning.

### D. Preserve geometry before offering repairs

Build a support matrix for LINE, POINT, TEXT/MTEXT, legacy and lightweight polylines, bulges, circles/arcs/ellipses/splines, HATCH holes, nested and array blocks, attributes, meshes, Xrefs and proxy/custom objects. For each type, state exact, approximated, partial or unsupported behavior.

Choose curve approximation from a declared error budget in verified units; test non-uniform block transforms and topology after flattening. ezdxf explicitly recommends external validity checks for hatch-derived polygons. [Geo interface limitations](https://ezdxf.readthedocs.io/en/stable/addons/geo.html).

Pit/dump area boundaries may need polygons; internal benches and road centerlines may correctly remain lines. Check closure, self-intersections, holes, area, containment and relevant relationships without forcing all geometry into polygons. Differentiate errors from contextual warnings: an environmental road outside the lease is not automatically wrong.

Offer repair proposals with a preview and change measurements. Never silently snap a lease boundary, alter its area, or run broad polygon repair to raise a score. Deduplicate only with appropriate plate/year/category/role context, preserving all source aliases. Identical geometry in Year 1 and Year 5 may be intentional.

### E. Make AI handle the whole review job

Keep the existing restriction: AI proposes meaning; code owns coordinates and geometry. Send compact evidence for unresolved objects, not the entire unfiltered DXF. Give the model relevant legend rows, style, local labels, highlighted crops and existing/proposed/year context. Keep abstention as a valid answer.

Replace repeated manual 12-case calls with a managed queue: one job consent, estimated usage and spending cap, bounded batches, progress, pause/resume and source-bound checkpoints. Retries must respect the budget and record potentially billable attempts. Show cases completed and objects covered separately. Prioritize lease/pit/dump boundaries before decorative objects.

Retain explicit member lists and human approval. Provide bulk review of consistent groups, without converting a model's HIGH label into a measured probability. On completion show: proposed, abstained, rejected, approved, actually applied and remaining. Recompute export coverage after applying approved rules.

Compare candidate models on the same independently labelled drawings before selecting the default. Measure correct assignments, false assignments, abstention, cost per correctly resolved object and review time. Existing Gemini/Claude adapters are enough for the first comparison; adding providers is lower priority than a useful queue and trustworthy evidence. Model versions, availability and pricing must be checked at implementation time.

### F. Process large files internally; export normal deliverables

Use a disk-backed feature/context store, for example SQLite with an R-tree, rather than collecting every geometry in a Python list. Keep block definitions/dependencies separately indexed and expand instances lazily with bounded caching. A spatial index of the entire drawing must also live on disk when necessary.

The first passes collect control, legend and plate information globally; the later pass streams all content using that frozen context. Huge layer `0` is handled by complete entity/instance batches, not by loading it as one core file. Cross-batch pit/label/lease queries use the shared store. Extremely large single entities need a documented bounded strategy or an explicit supported-limit failure.

Do not copy the entire BLOCKS section into each temporary part. Normalize binary DXF through a suitable backend before the ASCII streaming path. Enforce RAM/disk limits, cancellation, cleanup, resumable stage checkpoints and atomic final publication. Test the DWG-to-DXF backend's memory too: a bounded DXF pipeline does not make the preceding DWG conversion bounded.

The user opens one source and chooses the destination. Internal chunks are implementation details. Produce a self-contained combined review KMZ when feasible, or the destination's per-plate submission files. If a portal cap is exceeded, report it and use its allowed packaging; do not silently simplify critical boundaries.

Google Earth's 10,000-feature/250,000-vertex thresholds concern editable cloud-project imports, not universal desktop or government limits. Large local KML performance still depends on complexity. Optional Regions/LOD or linked review datasets are separate viewer optimizations, requiring compatibility tests before use in a portal deliverable. [Google Earth data types](https://developers.google.com/maps/documentation/earth/projects-kml).

### G. Verify the file that was actually written

Reopen the completed archive/KML. Validate XML/schema where applicable, unique IDs, references/styles, finite longitude-first coordinates, closed rings, holes, bounds and declared altitude behavior. Package required local assets; avoid external paths in self-contained submissions.

Compare source-derived features and written features by stable identity. Measure coordinate deviation and relevant area/length changes, verify critical feature presence, and explain every profile exclusion. Independent reader comparisons are useful for common entities, but parser disagreement needs investigation; GDAL is not an infallible oracle. [OGC KML](https://www.ogc.org/standards/kml/), [LIBKML driver](https://gdal.org/en/stable/drivers/vector/libkml.html).

Preserve source elevation and its datum separately. A 2D transformation does not establish a vertical datum, and clamp-to-ground display does not verify surveyed height. Store the source hash, backend/version, application/dependency versions, transformations, profile revision, review provenance, exclusions, errors and output hashes in the manifest.

## 5. The interface and report

Use three main actions: **Open drawing → Review issues → Export**. Advanced settings remain available. The review screen prioritizes critical uncertainty, shows the affected source objects, and gives plain-language actions. Avoid a mandatory layer-selection window for every large file.

Offer separate products:

| Product | Purpose |
|---|---|
| Working map | Broad useful content, original meanings and unresolved review items preserved |
| IBM submission candidate | Versioned plate/category packaging checked against the selected IBM workflow |
| PARIVESH KYA candidate | KML-specific profile checked against KYA requirements |

Report multiple dimensions, not “accuracy 93/100”:

- Source accounting and extraction failures, including unsupported critical content.
- Coordinate status: independently checked / supported by drawing evidence / acknowledged unverified / unavailable.
- Geometry fidelity and validity within the declared tolerance.
- Classification coverage, separately from independently measured classification accuracy.
- Destination checks: passed, failed or not tested, with the profile revision.
- Time, peak RAM, temporary disk and AI usage/cost.

“Ready for review” and “submission candidate checks passed” describe software outcomes. Neither should be labelled government-approved.

## 6. How we prove reliability

Start with the six existing drawings, then build a proposed 20–30-drawing corpus from multiple drafters/sites. Include both real failures and synthetic fixtures: mixed layer 0, repeated blocks, different plate scales, incomplete legends, missing Xrefs, custom entities, DMS rounding, unit mistakes, wrong zones, rotated grids, huge BLOCKS, binary DXF, dense contours and oversized individual entities.

Keep whole drawings/sites/drafters outside tuning where possible. Have a mining reviewer label semantic samples and verify all critical boundary cases. Obtain independent survey checks for coordinate claims; a reference KMZ made by another AI is a comparison artifact, not unquestioned ground truth. Report sample size and uncertainty, and do not turn zero observed errors in a small sample into a universal guarantee.

Proposed release gates, to agree with the consultancy:

| Dimension | Acceptance check |
|---|---|
| Accounting | Every indexed source item has a traceable disposition; no unexplained critical omissions |
| Coordinates | No silent CRS/units/axis-order changes; independent check errors meet the project's documented tolerance when verified status is claimed |
| Fidelity | Selected critical geometry agrees with source-derived geometry within a declared approximation/serialization budget; every deliberate modification documented |
| Classification | Publish held-out results by category; review all critical uncertain assignments; coverage alone never passes this gate |
| Large-mode equivalence | Whole and streamed exports agree by identity, geometry within tolerance, category, year, exclusions and counts |
| Resource behavior | Proposed test sizes: 50 MB, 250 MB, 1 GB and larger if realistic; bounded RAM/temp disk measured on the actual target Windows machine |
| Recovery | Cancellation, disk-full and backend/API failures leave source untouched and no misleading completed deliverable |
| Submission | Offline profile validation plus authorized pilot uploads to the actual destination; record remaining manual checks |

Do not invent one statutory centimetre threshold. Separate source survey uncertainty, fit/check-point error, curve approximation and serialization error. For serialization we can propose a much tighter numerical budget than the source precision, but field accuracy must be supported by the supplied survey evidence.

## 7. Build order and approximate effort

These are planning estimates for one experienced developer with regular mining-reviewer access, not fixed delivery promises. Re-estimate after measuring the corpus and selecting a DWG engine. Licensing, missing reference data and portal access can extend the calendar.

| Milestone | Work | Approximate effort | Exit evidence |
|---|---|---|---|
| 1. Baseline | Inventory source files, critical features, failures, profiles and independent references | 3–5 working days | Reproducible corpus and explicit support matrix |
| 2. Coordinates and identity | Shared strict transform service, full lineage, control provenance, plate-transform validation, output reconciliation | 1–2 weeks | Wrong-unit/CRS/scale tests; per-feature source/output trace |
| 3. Legends and useful AI | Legend row pairing, annotation roles, mixed-0 review, managed whole-file queue, benchmark comparison | 2–3 weeks | Held-out category results and measured review-time reduction |
| 4. Large pipeline | Disk-backed stores, multi-pass streaming, block dependencies, bounded writer, resume | 2–4 weeks | RAM/disk measurements and split/full equivalence |
| 5. Submission release | Versioned destination profiles, written-output checks, packaging and pilot use | 1–2 weeks | Approved internal checklist and real destination trial evidence |

The rough total is **about 7–12 weeks of engineering/review work**, depending especially on streaming and custom DWG content. We can deliver useful increments earlier. Do not start with a wholesale GUI rewrite or another AI provider.

The first implementation slice should be a source ledger, a single coordinate-transform policy and a reproducible real-drawing QA runner. Then build the managed AI queue while extending the large-file pipeline. This exposes actual omissions and location risks before optimizing a headline coverage score.

## 8. Reusable tools and comparison candidates

| Tool/project | Useful role | Limit |
|---|---|---|
| Existing CAD-to-GIS engine | Retain our extraction work and MIT attribution | Does not establish survey or mining correctness |
| ezdxf + pyproj + Shapely | Parsing, transformations and geometry checks | Each has documented format/model limitations |
| QGIS | Independent inspection and CAD/GIS comparison | Different backend behavior can still omit content |
| AutoCAD Map 3D/Civil 3D | Commercial comparison export for supported coordinated drawings | Requires suitable software; no mining legend interpretation guarantee |
| FME | Evaluate difficult CAD dependencies and larger workflows if budget permits | Proprietary; compare actual workload before adopting |
| Automapki | Reference CAD-to-GIS workflow and styling | Requires a supported CAD host; does not replace our mining review workflow |
| Cad2earth | Inspect CLI organization, CRS metadata handling and fixtures | Its joins/repairs must not be copied blindly into critical boundaries |
| kml_convertor | Compare API/preview architecture and extraction cases | README's self-described certification is not independent evidence; check license before reuse |

Sources: [our MIT upstream](https://github.com/ricbencar/cad-to-gis-convert), [QGIS CAD import](https://docs.qgis.org/3.44/en/docs/user_manual/managing_data_source/opening_data.html), [Map 3D KML export](https://help.autodesk.com/cloudhelp/2022/ENU/MAP3D-Use/files/GUID-C41966B6-D2A5-41A4-A33F-E7EC0B8C74B7.htm), [FME DWG readers](https://support.safe.com/hc/en-us/articles/25407506962829-AutoCAD-DWG-Which-format-should-I-use), [Automapki](https://www.automapki.com/products/automapki-application.html), [Cad2earth](https://github.com/silaselisha/Cad2earth), [kml_convertor](https://github.com/csharikrishna/kml_convertor).

No evaluated source demonstrates a drop-in solution to our complete mining workflow. That is narrower than claiming no competing product exists.

## 9. Phase two: survey data to generated mining plans

Start this only after conversion, source accounting and independent verification are stable. Reuse a canonical project model, not the KML display file, as the source of truth.

1. **Structured intake:** survey points and breaklines, authenticated lease boundary, CRS/datum/units, terrain surface, geological observations, existing facilities, constraints and planning assumptions. Import tables directly; use OCR/AI to draft extractions from reports with page references and human verification.
2. **Engineering inputs:** production targets, bench geometry, slopes, haulage/access, equipment, reserves assumptions, waste/material balance, drainage and closure requirements supplied or approved by the responsible professional. AI must not invent these from an outline.
3. **Project model:** versioned features with geometry, elevation, category, status, year and source provenance. Keep calculation inputs/results separately traceable.
4. **Deterministic generation:** templates and geometry algorithms generate named layers, reusable symbol blocks, labels, legends, title blocks, scale bars, grids, sections and year-wise plates. Begin with one approved template family.
5. **Controlled CAD output:** generate DXF, reopen and validate it, then write/convert DWG through the selected licensed CAD backend. Test the CAD file in that backend as well as the GIS conversion.
6. **Verification:** compare generated coordinates and quantities with inputs; check sections/surfaces and year-wise changes; run converter QA and obtain professional review. Report assumptions and revisions.
7. **Later optimization:** AI can propose alternatives or translate an approved instruction into structured operations. The calculation engine evaluates the proposal; a person approves material planning changes.

A sensible first generation pilot is **survey points + approved lease + existing features → surface-plan DXF with an index and coordinate table → verified KML**. Next add one year-wise template; only then tackle full five-year planning, geology/quantity models and closure design. Those later stages require their own feasibility, validation corpus and estimates.

IBM's preparation page describes qualifications and experience for the person preparing a mining plan. Software automation supports that work; it does not replace professional responsibility or approval. [IBM preparation requirements](https://www.ibm.gov.in/IBMPortal/pages/Preparation_of_Mining_Plan).

## 10. Open questions to resolve during the first milestone

- Which exact IBM/state/PARIVESH workflows must the first release support, and what does each live upload field accept?
- What DWG engine entitlement is available for consultancy/commercial use?
- What are the largest real file, available RAM and permitted temporary-disk budget?
- Which reference coordinates/lease records and reviewers can support independent checks?
- Which unresolved content is genuinely missing from extraction, versus extracted but semantically ambiguous?
- What minimum measured category accuracy and review effort will the consultancy accept for release?

These questions refine the implementation. They do not prevent starting the local inventory, source ledger, coordinate audit and benchmark work now.
