# Drone survey workflow — M1 implemented on a branch; M2–M5 planned

**Status, 15 December 2026.** Milestone M1 (viewer, positioning, reviewed export) is implemented in the `survey/`
package and the guided shell's *Drone survey* steps on branch `feat/survey-m1-viewer`; it is not merged. See
[SURVEY_M1_20261215.md](SURVEY_M1_20261215.md) for what it does, the tests and the measured results on the new PC.
Not in M1: a reviewed photography mask for annotated JPEGs (white or black areas stay image content), control-point
fitting for unpositioned images (a world file plus an explicit CRS is the supported route), vertex editing (redraw),
an imagery super-overlay. (Vertex editing and smooth quarter-step zoom were added on 16 December.)

**M2, step 1** (branch `feat/survey-m2-assist`, on top of M1, not merged): weight-free box/click-assisted
proposals with provenance, accept/reject/discard, rejections that never return, polygons with holes and their
export; see [SURVEY_M2_20261215.md](SURVEY_M2_20261215.md). Model backends and their benchmark wait for the
owner's go-ahead and a hardware check. The plan below is unchanged.

The user wants one MinePlan Earth application with two entry paths: **CAD drawing → reviewed export** and **drone survey → reviewed geographic layers → export**. Preserve the existing converter. Add a separate image-processing module and share the reviewed project/geometry model where appropriate.

The private assessment on the old PC proved bounded overview/window reads on a multi-GB georeferenced TIFF and a large JPEG. It did not run an AI model, build the application feature or establish survey accuracy. Its full file-specific handoff is in the private migration package, not the public repository: it contains original image positions and source identities.

## M1: viewer, positioning and reviewed export

Build this milestone first, with no paid model calls.

- Read original rasters in read-only mode using Rasterio/GDAL; inspect dimensions, bands, CRS, affine transform, masks and overviews.
- Use existing overviews and viewport/window reads. Do not load a whole multi-GB image, convert it to a float array or rewrite it to COG merely to display it.
- Keep decoded/GDAL caches bounded and configurable. Use a background worker with owned dataset handles; Tk widgets/images remain on the Tk thread. Stale viewport results cannot update a newly opened project.
- Preserve alpha/no-data. Treat shadow/low contrast as a separate quality condition, not automatically transparent. White quarry material is not automatically background. An annotated JPEG needs a reviewed photography mask; a red outline is not an authoritative lease boundary.
- GeoTIFF metadata supplies the declared CRS, not proof of ground accuracy. Do not reuse the last drawing's CRS. A JPEG without georeferencing stays in image-space mode, with geographic export and metric measurements unavailable until positioning is supplied.
- Add a small manual reviewed point/line/polygon layer, save/reopen it and export KML/KMZ directly from accepted features. Do not manufacture a DXF just to route an image through CAD classification.

Use the existing desktop stack initially, with a tiled canvas. The flow is **Add survey → Choose area/features → Review → Export**. Advanced settings stay collapsed. The user manages one source/project rather than thousands of tiles.

Store accepted geographic features in a GeoPackage and job/review records in SQLite/JSON. The raster is referenced by identity/path rather than copied into every job. Keep pixel geometry separate when the source has no CRS.

For each inference/view patch retain original source identity, CRS/transform, crop offsets/dimensions, resampling, output size, halo/padding/rotation, mask and processing versions. Map pixels through the full recorded affine transform. Resizing a patch changes its transform. Test pixel-centre versus pixel-corner conventions, rotation and axis order. KML uses WGS84 longitude,latitude; metric quantities use an appropriate projected CRS. Numerical transform precision is not physical survey accuracy.

For an unpositioned image, prefer the original georeferenced TIFF or matching world file plus CRS. A control-point fit needs well-distributed redundant controls and independent checkpoints. A small fit residual alone is not survey verification. Different datasets must not be aligned automatically merely because both are drone images.

## M2: assisted segmentation

Add click/box-assisted proposals on selected areas and benchmark compact segmentation/aerial-model candidates on the target hardware. A mask is not itself a semantic diagnosis such as mineral versus waste dump. Keep model/weight hashes, preprocessing, evidence, uncertainty and accept/edit/reject history.

Export must read the same accepted feature store that review updates. Do not reproduce the earlier confusion where a saved decision affected a different exporter. Rejected proposals must not silently return on resume.

A general vision-language model may help label/interpret candidate regions and supplied survey text. Coordinate transforms and authoritative geometry remain deterministic. Do not let model output invent GPS points, heights, legal boundaries or engineering parameters.

## M3: automatic proposals with bounded resources

Use coarse site context plus native detail on selected regions. Choose working scale in ground units appropriate to the features; native drone imagery can show only a small area in a model-sized crop. Use AOI and valid masks, overlapping patches, stable object IDs and explicit reconciliation across patch boundaries.

Reconcile duplicate instances without merging nearby parallel roads. Preserve holes and multipart features. Use nearest-neighbour resampling for discrete masks. Do not apply arbitrary buffering or width-only hole filling to hide seams. Validate after simplification/vectorisation and after export.

Maintain a SQLite ledger: every planned patch is completed, skipped for a valid reason, failed or cancelled. Resume identity includes source hash, georeferencing, AOI, scale, grid/halo, masks, model/preprocessing/prompt/taxonomy and settings. Partial work cannot claim completeness.

Default to local processing. Optional cloud use needs a displayed outbound crop preview, provider, request estimate and enforceable budget, with actual usage recorded. Do not send the whole raster or every native crop automatically. Keep keys, image metadata and local paths out of requests unless deliberately required/approved; visual content itself can still identify a location.

Start with a limited visible-feature set: roads/tracks, structures, vegetation, disturbed/excavated ground, water candidates and unknown. Keep uncertain objects for review. Physical field edges are not cadastral boundaries, and RGB colours do not establish geology or ore grade.

## M4: measured accuracy and real-site pilot

Use human-labelled representative areas/classes, including shadow, blur, annotations, transparent edges and tile seams. Spatial/site holdouts prevent adjacent overlapping crops leaking into both training and validation. Report per-class sample sizes, precision/recall, mask overlap and boundary errors; an overall unverified 90–100% score is not acceptable.

Report processing coverage, reviewed/unresolved counts and independent positional accuracy separately. Approved lease/pillar coordinates and independent survey checkpoints are required to validate map placement. Pixel spacing alone is not an accuracy certificate.

## M5: terrain, quantities, CAD and design

RGB plus alpha is not elevation. Contours, slopes, bench heights and volume calculations require a suitable DTM/DSM or surveyed point cloud, with horizontal/vertical datum, units, date and accuracy. Volumes also need a base/reference surface. Do not treat monocular AI depth as survey elevation.

Future mine planning additionally requires approved boundaries, geology/boreholes/reserves, production targets, equipment and reviewed engineering requirements. AI can propose alternatives; deterministic geometry/constraint/quantity checks and professional review remain explicit. Keep existing-site evidence separate from proposed designs.

KML/KMZ and later DXF should be outputs of the same reviewed geometry. Native DWG support needs a separately assessed converter/writer. Keep full-resolution imagery out of ordinary vector KMZ by default. A separate internal-review imagery super-overlay can use zoom-dependent tiles; NetworkLinks are not proof of submission portability or suitability.

## Acceptance and dependencies

Test known transforms with crop/resize/halos, rotated rasters, missing/mismatched CRS, genuine holes, white material, shadow, annotations, corrupt blocks, failed requests, cancel/close and process interruption. Track RSS/VRAM and responsiveness on the actual PC; 16 GB RAM is useful headroom, not a universal capacity guarantee.

Keep raster/model dependencies optional or isolated until GDAL/PROJ compatibility is tested alongside pyogrio/pyproj. Preserve the existing CAD dependency profile and tests. Commit small synthetic fixtures; keep full survey rasters, weights, private decisions and keys outside Git. No timeline/model cost is established until representative benchmarks are complete.

References: [Rasterio windows](https://rasterio.readthedocs.io/en/stable/topics/windowed-rw.html), [GDAL JPEG georeferencing](https://gdal.org/en/stable/drivers/raster/jpeg.html), [GDAL COG](https://gdal.org/en/stable/drivers/raster/cog.html), [tiled segmentation example](https://samgeo.gishub.org/examples/sam3_tiled_segmentation/), [ODM survey outputs](https://docs.opendronemap.org/outputs/), [KML Regions](https://developers.google.com/kml/documentation/regions).
