# Round trip: every polygon part accounted for — 7 December 2026

Branch `fix/roundtrip-components-20261207`, built on the reviewed Windows candidate
`integration/holes-labels-20261207` at `566f75b` (bundle SHA-256
`7cca8a0a07d80120d540f651aa573fbe9ad62c3af0c368d8a73b665c33fd758a`, verified before use).
Main is unchanged. Nothing was merged or pushed.

This addresses the P1 blocker in
[HOLES_LABELS_WINDOWS_VALIDATION_20261207.md](HOLES_LABELS_WINDOWS_VALIDATION_20261207.md):
a KMZ missing a whole source polygon part, with its hole, passed the engine's round-trip
check. It also adds a tool to trace the two Mitra hatch differences on the real drawing.
Neither change alters conversion: exported files are byte-identical (below).

## The gap

`checks.roundtrip` read each written placemark, found a nearby source part of the same
handle and compared the two. Nothing counted the source parts left over, and nothing
stopped two written polygons from using the same source part. The conservation ledger
proves that a handle reached the KMZ, not that every part of it did.

## What the check now does

For every source entity on the plate, its polygon parts are taken once each, as
`features.item_pms` writes them:

- a block's `poly` and `ring` parts (its `ring` geoms repeat those parts without their
  holes, so they are not counted again);
- otherwise its closed rings and the regions of its hatch.

The written polygons of that handle are paired one for one with those parts, within the
round-trip tolerance (outline Hausdorff). The pairing finds a complete pairing when one
exists (augmenting paths), and never uses one source part for two written polygons.
Written polygons of one handle may be anywhere in the KMZ.

| Finding | Message |
|---|---|
| A source part with no written partner | `k of n source polygon part(s) not written (largest … m²)` |
| A written polygon that repeats a part already written | `k written polygon(s) repeat a source part already written once` |
| An entity with polygon parts but no polygon placemark (for example a hatch whose pattern lines were written but none of its regions) | `n source polygon part(s), none written as a polygon (largest … m²)` |

A written polygon far from every part already fails on its Hausdorff distance. It is
counted as standing for one unpaired part, so a moved part is reported once, not twice.

Parts not expected in the KMZ are listed by rule, not guessed:

- **Point representations.** An INSERT written as one point (a recognised symbol, or a
  block without converted parts) is not expected as polygons; its point is still checked
  against the block's extent, as before.
- **Features the plate does not draw.** `features.SKIP_FOLDER` without LEASE and
  UNRESOLVED (which have their own folders), plus conservation's not-drawn features.
  A test keeps this list equal to the plate tree's.
- **Disclosed small hatch pieces.** Classification does not write hatch boundary pieces
  under 0.01 m², and records how many on the item (`degenerate_parts`, decision 26).
  Only such a piece, on such an item, may be absent. It is counted
  (`components_excluded`) and named in the QA report's round-trip row. A larger piece,
  or a small piece on an item without the disclosure, still fails.
- **Polygons rewritten on the output grid** (decision 26 at write time) are not excused
  here. Their findings are reported and, as before, shown as review items rather than
  tool failures because the handle carries that decision.

There is no clipping in the writer, so none is assumed.

The result gains `components_checked`, `components_missing`, `components_repeated`,
`components_excluded` and `components_unchecked`. The last counts entities with neither a
source entity nor stored fine geometry; it was 0 in every run here.

## Memory, time and cancellation

The written polygons are not kept. For each one the check stores only the indices of the
source parts within tolerance, usually one small tuple. Source parts are measured only
when their bounding boxes agree with the written polygon's within the tolerance, which
any pair within that Hausdorff distance must. A 1,600-part hatch takes at most four
Hausdorff measurements per written polygon (test below), not one per pair.

The source reference stays in the existing bounded caches and is rebuilt on a miss. The
check calls the run's cancel hook every 256 placemarks, and every 256 entities while
looking for unwritten parts.

| Drawing (synthetic) | Mode | Round trip before | After | Peak memory before / after | Entities accounted | Result |
|---|---|---:|---:|---:|---:|---|
| huge_ev, 9 MB | single | 7.74 s | 8.27 s | 400 / 400 MB | 9 | pass |
| big_ev, 22 MB | single | 22.88 s | 22.10 s | 568 / 568 MB | 31 | pass |
| big_ev, 22 MB | batched (plate store) | 21.31 s | 22.79 s | 490 / 499 MB | 31 | pass |

These are one-off timings on a shared Linux container, not a controlled benchmark.

## Tests

`tests/test_roundtrip_components.py` has 28 tests. The hand-made group writes a tiny KMZ
against hand-made source records:

- missing part with its hole;
- parts in another order, far apart in the KMZ;
- repeated part;
- one source part offered to two written polygons;
- moved part reported once;
- added part;
- island inside a hole;
- pairing within tolerance where a greedy choice would block it;
- disclosed and undisclosed tiny pieces, with the size of a tiny piece still shown;
- a large piece that a disclosure cannot excuse;
- a hatch with only its pattern written;
- block parts counted once;
- a block shown as a symbol point;
- features that are not drawn;
- the not-drawn list matching the plate tree;
- a 1,600-part hatch with bounded work;
- cancellation during the comparison and during the search for unwritten parts.

The second group exports a real synthetic drawing with a three-part hatch (a square, a
rectangle with a hole, and an island in that hole), then alters the saved KMZ. The
intact export passes. Removing any one part fails, naming that part's area. Writing a
part twice fails. Adding a polygon with the hatch's handle that matches none of its parts
fails. Moving a part elsewhere in the KMZ passes. Removing every region while the pattern
lines stay fails.

Run against `566f75b`, 21 of the 28 fail. Each corruption test fails there because the
corrupted KMZ produced no finding: missing parts, repeated parts, a hatch with only its
pattern left, and a part removed or written twice in the real export. The pass-case tests
fail there only because the new result fields do not exist. Seven pass on both:

- an added part (hand-made and real export), which the old distance check already
  rejected;
- a moved part, which the old distance check already reported;
- parts written in another order (hand-made and real export), which passed before too;
- pairing within tolerance;
- features that are not drawn.
`tools/probe_roundtrip_components.py` now exits 0: the intact control passes and the
missing part is rejected (`1 of 2 source polygon part(s) not written (largest 399.000 m²)`).

## Outputs unchanged

The shared synthetic drawing was exported with `566f75b` and with this branch.

- Single mode: 21 files. Batched mode: 19 files.
- Every file is byte-identical except `QA_REPORT.md` and `run_manifest.json`. Those two
  carry timings and paths and are left out of the comparison. The QA report's round-trip
  row now also says how many entities' parts were paired.
- Round trip PASS and verdict YELLOW in both, as before.

## Mitra hatches 1142A and 13CA7: a tracing tool, not a fix

Mitra's verdict stays RED for these two findings until the real drawing is investigated.
The tool below helps diagnose them; it does not fix them. Nothing in conversion was
changed for them. Small holes are not dropped and tolerances are not loosened, and the
new component accounting excuses neither finding: they are hole differences inside paired
parts, which it does not touch. Its only exclusion is for missing parts.

`tools/trace_hatch_topology.py` records each stage separately for chosen hatch handles:

- the raw boundary paths: polyline or edge path, flags, vertex and edge counts, bulges,
  curve edges, and gaps between edges;
- the hatch style (island rule) next to the engine's own rule. The engine nests by
  containment and does not read the hatch style.
- every path flattened at the export and the reference tolerances, exactly as the engine
  does, with its validity and the place it is invalid;
- what `buffer(0)` and the 0.5 mm grid make of each path, with the exact repaired area
  against the 10⁻⁶ threshold below which `hatch_polygon` drops a path;
- which paths touch or come within 1 mm of each other;
- how `hatch_polygon` nests the paths into parts and holes, step by step;
- coarse against fine, parts and holes paired one for one;
- with `--analyse`: the classified item, the placemarks the writer makes from it, and
  those placemarks after output rounding, read back into drawing coordinates and compared
  with the reference. With `--kmz`, it also records the round-trip check's own findings
  for the handle.

The record says whether its sampling matches the engine's extraction and whether its
nesting matches `hatch_polygon`. A test holds both true, so the record describes what the
engine actually did. Positions in the record are relative to each hatch's lower-left
corner. `--sample-dxf` writes the traced hatches, moved to the origin, into a small DXF:
a reproducible case that does not reveal the site. The drawing is only read. A test
checks its SHA-256 before and after.

Run on the Windows PC, from the checkout, with the project environment:

```powershell
& ..\mineplan-earth\.venv\Scripts\python.exe tools\trace_hatch_topology.py "<Mitra drawing>.dxf" 1142A 13CA7 --out "<new evidence folder>" --analyse --kmz "<Mitra export folder>" --sample-dxf
```

`--kmz` takes KMZ files, folders holding them, or patterns. For each handle it uses the
plate KMZ that holds it, so one command covers plate 8 and the environment plate.

### Two leads from the reported numbers

These are inferences, not findings. The tool is what will settle them.

- **Every reported hole area is a whole multiple of 1.25 × 10⁻⁷ m².** The areas are
  4.5875 × 10⁻⁵, 3.125 × 10⁻⁶, 1.1625 × 10⁻⁵ and 1 × 10⁻⁶ m², which are 367, 25, 93 and 8
  multiples. 1.25 × 10⁻⁷ m² is half a cell of the 0.5 mm grid `hatch_polygon` snaps to,
  taking the drawing in metres. By Pick's theorem, any polygon with its corners on that
  grid has such an area. So the holes are outputs of the repair grid, at most a few dozen
  cells in size. That is consistent with repair or sampling artefacts, but it does not
  prove they are not islands drawn in CAD.
- **13CA7's coarse hole is exactly 1 × 10⁻⁶ m².** `hatch_polygon` keeps a repaired path
  only when its area is strictly above 10⁻⁶ drawing units². A path on that threshold is
  dropped, or kept, depending on the last bit of a floating-point area. That would
  explain why the written polygon has no hole while the coarse reading shows one. The
  tool records the exact area (`grid_area_units2`) and whether the path was dropped.

Two patterns were tried here and do not reproduce such holes. One was a path that runs
into a slit and back with an arc on one side. The other was an island that runs along an
arc and back, which is what CAD boundary detection can make of an open arc inside a hatch.
The second showed something else: such a zero-area island is flattened into thousands of
positions (up to 32,769) before it is dropped as too small. This costs time but changes
no output. It is noted for later and not changed here.

## Still to do on Windows

1. Run the four real comparisons. Expect identical packages and traceability, and check
   whether any new component findings appear. A finding needs a geometric explanation
   and review, not a tolerance change.
2. Re-run the 1.75 GB export with this branch, to measure the round trip's time and
   memory on real multipart hatches.
3. Run the tracing tool on Mitra (command above). Then make the small reproducible case
   from the faulty path pattern before any conversion change.
4. Real DWG conversion and 125 % / 150 % display scaling remain unverified.

Coverage and these synthetic tests are not proof of accuracy. The IBM engine stays
experimental and provisional until representative drawings are validated.
