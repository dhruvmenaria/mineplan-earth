# Bounded processing within a plate — design (proposed, not implemented)

Status, 1 December 2026: design only. The three bounds defects from `docs/reviews/ibm-v52-windows/REVIEW.md` are
fixed on `integration/ibm-v52-20261201` (see `tests/test_ibm_bounds.py`). A batch still converts at least one whole
plate. On the 1.75 GB drawing every plate meets 131–159 MiB of source, with an *estimated* 4.4–5.2 GB peak each.

> **Revised by `WITHIN_PLATE_INVENTORY.md`:** classification is order-dependent and transitive, so it is *not*
> tiled. Only extraction is tiled. The cascade runs unchanged over compact records, with geometry on disk behind
> `ibm_engine/plate_store.py`. Sections B–C below describe the earlier tiled-classification idea and are superseded
> where they conflict.

## Where the memory goes today

A batch (`large.pass_b`) does, for its plates:

1. `batch_subset` copies every entity whose index box meets the plate frames into a temporary DXF.
2. `batch_drawing` loads that DXF with ezdxf (`Drawing.read`) — the whole plate's entities as Python objects.
3. `cut_regions` gives every entity a disposition and fills `p["raw"]` / `p["raw_text"]`.
4. `Classifier.classify` builds an item dict per entity, including extracted geometry (`D.geometry(e)`), signature,
   colours and candidates — all items of the plate live at once in `C.items[pk]`.
5. `Builder.plate_tree` builds the whole placemark tree; `KMLWriter.document` returns the whole KML as one string;
   `validate_kmz` parses it back whole; `overlay_png` draws every geometry.

Steps 2, 4 and 5 each hold the whole plate. Splitting the input alone (step 1) is not enough.

## Principles

* **Freeze once, reuse everywhere.** Units, controls, calibration (`R`, `t`, zone, EPSG), plate alignment, lease
  selection, legend rows / year colours, rulebook and mapping are decided once (global analysis + pass A) and passed
  to every piece as read-only context. No piece re-fits, re-selects a lease or re-learns a legend.
* **Context is queried, not loaded.** Cross-object rules (labels near objects, pillar letters, containment in the
  lease, pit/dump grouping, legend symbols on other layers, layer `0` interpretation) query the SQLite index and a
  small per-plate *context store* rather than the full entity list.
* **Identity is separate from representation.** Every record keeps source handle, original DXF type, layer and
  byte range; compact internal geometry never replaces provenance (no POLYLINE becoming an LWPOLYLINE in reports).
* **Each entity is owned once.** Pieces may *read* an entity as context; only the piece that owns it (by a
  deterministic rule) emits it. The ledger must still balance: indexed = owned + explicitly excluded/unmeasured.

## Proposed pipeline for one plate

### A. Plate context (bounded, per plate)

Built from the index plus small reads, then frozen:

* texts in the plate frame (already in the global skeleton: positions, strings, heights, colours);
* lease ring, pillars, legend rows, year colours, map region and furniture handles (pass A output);
* a *label index*: R-tree of text positions → nearest-label queries without loading geometry;
* closed-polyline candidates used for containment (pit / dump outlines) as compact rings with handles.

Size is proportional to texts and closed outlines, not to vertex mass. Measure it on the 1.75 GB plates; if a plate's
context alone exceeds the budget, report that plate as a bounded-processing failure rather than silently loading it.

### B. Tiles (pieces) of the plate

* Split the plate's map region into tiles by **cumulative source bytes** from the index (quadtree on entity boxes),
  target e.g. 32 MiB of source per tile.
* Ownership: an entity belongs to the tile containing its box's lower-left corner (deterministic, independent of
  tile order). Unmeasured entities (no box) belong to a dedicated *unmeasured piece* processed with full context.
* A tile DXF holds its owned entities plus the block definitions they need (existing `write_subset`), nothing else.
* An entity larger than the tile budget gets its own piece (see D).

### C. Per-tile classification and features

* Load the tile with ezdxf, classify each owned entity with the frozen legend / rules and *queries* into the plate
  context for labels and containment (instead of scanning `p["raw_text"]`).
* Emit **placemark records** (handle, type, layer, feature, year, folder path, style id, geometry in lon/lat,
  extraction status) to an on-disk spool (SQLite or JSON-lines), then drop the tile.
* Cross-tile groupings (pit groups, working polygons by year, plant blocks) become a second, bounded reduction over
  spooled records keyed by feature/year, reading geometry back only for the groups that need union/area.

### D. Single huge entities

The 32 MiB / 155,869-vertex POLYLINEs need a streaming path: read vertices from the byte range
(`_transcode_polyline` already streams), transform in chunks with the frozen transform, write coordinates straight
into the KML spool, and compute area/length/containment incrementally. Bulges/curves are flattened within the stated
tolerance per segment. Classification uses the index row (layer, colour, closedness, box) and the plate context.

### E. Streaming output

* KML written as a stream: folder tree from the spooled records (sorted deterministically by folder path then
  handle), coordinates written per placemark — never one big string. Same for the combined KMZ.
* `validate_kmz` becomes an incremental parser (`iterparse`) over the written file.
* Overlays: optional, rendered from a decimated preview or skipped for large plates, disclosed in the report.
* Shapefiles: `pyshp` already writes record by record; feed it from the spool.
* Trace CSV and ledger rows appended per tile (already on disk in batched mode).

### F. Verification of the design

* Single vs batched vs tiled output hashes identical on Mitra, SHIVSHANKAR, 03-2020, updated (tiles forced small,
  e.g. 0.5 MiB, so that every plate is tiled).
* Synthetic fixtures: geometry crossing tile edges (owned once, not duplicated, not dropped), labels in a neighbouring
  tile, a pit outline spanning tiles, a single entity larger than the tile budget, unmeasured entities.
* Real 1.75 GB drawing: pass A and full export under a measured working-set guard, with cancellation tested in
  scan, global, tile conversion, reduction and KMZ assembly.

## Open questions to settle before coding

1. Exact cross-object rules in `classify.py` (≈800 lines) that read the whole plate: each needs an index/context
   query equivalent. An inventory of these is the first implementation task.
2. Whether pit/working-polygon unions can be computed per year group within budget on the real drawing.
3. Strict-mode products: combined KMZ and year shapefiles should come from the spool (all plates' records), removing
   the need to group the reference and year plates in one batch.
