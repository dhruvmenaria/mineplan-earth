# Whole-plate accesses — inventory for bounded within-plate processing

Engine 1.4.0 on `integration/ibm-v52-20261201`, 1 December 2026. Companion to `WITHIN_PLATE_DESIGN.md`.

Every place where conversion of one entity reads *other* entities of the plate, with the spatial query it needs and
the ordering rule that decides ties. A bounded implementation must reproduce each row exactly, or single, batched and
bounded outputs will stop being byte-identical.

## Consequence for the design (revises WITHIN_PLATE_DESIGN.md §B–C)

Classification cannot be tiled. The cascade is **order-dependent** and **transitive**:

* items are visited in handle order (`hkey`), and the first rule that answers wins;
* `resolved` grows *during* a pass, in resolution order, and later items in the same pass see earlier results;
* `while changed:` repeats passes until a fixed point, so kinship (step 6), pit-outline joins and same-hatch
  siblings chain across arbitrary distances — beyond any tile edge.

Revised plan:

1. **Extraction is tiled.** Loading the DXF with ezdxf and extracting geometry (`D.geometry(e)`, hatch polygons,
   signatures, colours) is per-entity and local. It runs tile by tile and writes to a per-plate on-disk store
   (`ibm_engine/plate_store.py`). Tiles are an extraction detail, not a semantic boundary.
2. **The cascade runs unchanged in order over compact records.** Each item becomes a small record (handle, type,
   layer, colours, linetype, signature, feature state, box, length, closed flag); its geometry stays in the store.
   Every cross-object test becomes a store query: an R-tree prefilter by box expanded by the threshold, then the
   exact shapely test on geometry loaded on demand through a byte-bounded cache. Box prefiltering is exact for
   `distance <= d`, `contains` and `intersects` predicates, so answers and tie-breaks are unchanged.
3. **Outputs stream from the store** (features, KML, shapefiles, overlays, checks).

Memory then scales with the number of entities (records of a few hundred bytes) plus the cache, not with vertex
mass. The 1.75 GB drawing has 53,319 entities in total, so the records fit comfortably. Plate-level aggregate
geometries (dump / wall / M.S.Y. zones, working polygons) are the remaining unbounded part, measured separately.

## classify.Classifier.classify (per plate)

| # | Lines | Rule | Reads | Query | Order / tie rule |
|---|---|---|---|---|---|
| C1 | 312–345 | Tree crown ↔ trunk pairing | small closed rings of crown / trunk colours | nearest unused trunk centroid to crown centroid, `< tree_pair_m` | crowns in handle order, greedy `used`; tie `(distance, hkey)` |
| C2 | 347–371 | Plantation block | year-colour closed rings; tree positions; year texts | trees inside ring; year texts inside `ring.buffer(1 m)` | items in handle order; first year text in text handle order |
| C3 | 373–386 | Dump / wall / M.S.Y. zones | all hatch polygons by pattern + colour | union + buffer (aggregate) | — (geometry aggregate per plate) |
| C4 | 387–400 | Dip texts, survey points, bench-mark anchors, black RL texts | texts; small circles; legend rows of all plates | small point sets, kept in memory | text / item handle order |
| C5 | 412–440 | Phase A hatches | own + sibling legend swatches; texts | `near_text_re` texts within `near_m`; texts inside `hpoly.buffer(0.5 m)` | first text in handle order |
| C6 | 441–444 | `hatch_feat` | resolved hatches | first resolved hatch per colour | handle order |
| C7 | 447–539 | Phase B1 structural | lease vertices, survey points, BM anchors, dip texts, dump zones, wall / M.S.Y. zones, decisions, template rules | distances `< survey_symbol_m`, `< bm_m`, `< dip_m`, `< 5 m`; `intersection` length with zone; zone `contains` | handle order |
| C8 | 541–575 | Rings labelled "AREA OF … HECT" | unresolved closed linear rings; texts | rings containing the text, smallest area; then same-colour linear items inside `ring.buffer(0.5 m)` | texts in handle order; `(area, hkey)`; items in handle order |
| C9 | 577–595 | Phase B2 swatch / rules / layer names | legend rows | local | — |
| C10a | 623–629 | Pit outline pieces | resolved PIT items | distance `< 0.3 m` | `near[0]` = first in **resolution order** (note text only) |
| C10b | 632–649 | Step 4 attached label | texts | distance `< label_m`, or `< label_same_colour_m` with same colour | **first text in handle order** that qualifies (not the nearest) |
| C10c | 651–663 | Step 5 containment in another colour's dump zone | dump zones; resolved hatches | zone `contains` | zones by colour; first parent hatch in resolution order |
| C10d | 664–673 | Same pattern + colour hatch sibling | resolved hatches | `hpoly` distance `<= kinship_m` | min `hkey` |
| C10e | 602–614, 675–681 | Step 6 kinship | resolved linear items, same colour + linetype | distance `<= kinship_m` | min `(distance, hkey)` |
| C10f | 682–688 | Grey slope tick | resolved XDUMP | distance `< 4 m` | first in resolution order (note only) |
| C10g | 689–695 | Black spline beside pit RL | black RL points | distance `< 8 m` | first in text handle order |
| C10h | 616 | `while changed` | all unresolved items | repeated passes to a fixed point | handle order every pass |

## classify.Classifier.classify_labels

| # | Lines | Rule | Query | Order / tie rule |
|---|---|---|---|---|
| L1 | 740–747 | `near_feat` (ROAD RL, PIT RL) | items of a feature, distance `<= maxd` | min distance, strict `<` keeps the first in item handle order |
| L2 | 757 | Pillar letter | lease vertices | local |
| L3 | 761–763 | BM text | BM anchors `< 8 m` | local |
| L4 | 801–811 | Same-colour fallback | resolved items with the same colour, distance `< text_fallback_m` | min distance, strict `<` keeps the first in handle order |

## Downstream consumers of whole-plate items

| # | Where | Use | Query / aggregate |
|---|---|---|---|
| D1 | `features.working_polygons` | union of WORKING lines with year ≤ N; closed own rings | aggregate per year |
| D2 | `features.pit_groups` | PIT items joined when distance `< join` (currently all pairs) | R-tree pair query |
| D3 | `features.fill_reject` | labels in `hpoly.buffer(2 m)`; nearest hatch to item / label | nearest `(distance, handle)` |
| D4 | `features.plant_blocks` / `fill_plant` | trees in blocks; PLANT items | point in polygon |
| D5 | `features.plate_tree` | every item grouped by feature → placemarks | stream by feature then handle |
| D6 | `combined.py` | year plates vs reference plate shapes | cross-plate; needs every year plate's store |
| D7 | `pipeline._extra_areas` | FYPL rings across plates; WATER hatch areas | small set |
| D8 | `kml.KMLWriter`, `kml.overlay_png` | every geometry | stream |
| D9 | `checks` (line 108–124) | re-extracts geometry from the ezdxf entity `it["e"]` at fine tolerance | needs the source entity: re-read from the byte range |
| D10 | `shp.py` | REJECT hatch polygons per year | per-feature query |
| D11 | `report.py` | counts, confidence, steps, unresolved lists | compact records only |
| D12 | `Drawing.cut_regions` | map membership by real geometry for every entity | per-entity against region polygons (local) |

## Not covered yet

`source.py` legend reading (`read_legends`, `_legend_rows`) and `read_pillars` read the plate's texts and legend-area
entities. These already run on the global skeleton and pass A, so they are bounded by text count, not vertex mass.
They need a check that pass A of a 150 MiB plate stays bounded.
