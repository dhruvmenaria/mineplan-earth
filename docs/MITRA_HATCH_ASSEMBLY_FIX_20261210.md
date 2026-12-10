# Mitra hatches 1142A and 13CA7: cause and fix — 10 December 2026

> Superseded in part. The assembly rule in section 3, item 2 (closing join holes narrower than the grid)
> filled real source gaps and has been removed: see `HATCH_SHARED_CURVES_20261210.md` and
> `HATCH_ASSEMBLY_WINDOWS_REVIEW_20261210.md`. The investigation, the spline trimming and the tracing tool
> still stand.

Branch `fix/mitra-hatch-assembly-20261210`, built on the reviewed candidate
`integration/mitra-hatch-tk-startup-20261210` at `db4e42e`. The handoff bundle was
verified before use: complete history, and it contains `2f5a9fe`. Main is unchanged.
Nothing was merged or pushed.

The reproducer was the handoff's `evidence/mitra_original_cad_positions.dxf`. It holds
the two hatches at their original CAD positions: sample handle `2F` is 1142A, and `30`
is 13CA7.

## 1. Reproduced

| Hatch | Reading | Holes as drawn (before) | Sample moved by its exact corner |
|---|---|---|---|
| 2F / 1142A | coarse (export) | 4.5875e-05 m² | none |
| 2F / 1142A | fine (reference) | 3.125e-06 m² | none |
| 30 / 13CA7 | coarse | 1e-06 m² | none |
| 30 / 13CA7 | fine | 1.1625e-05 m² | none |

These match the Windows trace exactly. The control moved by its exact corner shows no
holes, as reported.

## 2. Where the topology changes (proven on the real paths)

**The paths.** Each hatch has four boundary paths, all flagged external, and the hatch
style is 1 ("outer"). Three are edge paths with spline edges; one is an 8-vertex
polyline. Paths 0, 1 and 2 are adjacent regions that tile the hatched area along one
curved boundary C. Path 3 is separate. No path contains another, so each "started a
part", and the parts are joined at the end. The engine nests by containment and does not
read the hatch style. With four external paths, style 1 would hatch all four too, so here
the engine's reading agrees with the drawing.

**The CAD data.** Path 2's spline edges are the pieces of C between its corners, and they
meet its line edges within 1e-9 m. Paths 0 and 1 do not trim theirs:

- Path 0 stores the whole of C. Its corners lie on the curve (within 0.12 mm) at
  parameters 0.015 and 0.804, so the spline runs 7.6 cm past one corner and 84.5 cm past
  the other.
- Path 1 stores C from its start to its east corner. That edge is reversed against the
  loop, and it runs 7.6 cm past the west corner (within 0.15 mm of the curve).

All three versions of C agree within 5e-10 m. So in the drawing the regions share their
boundary exactly. Rebuilt from the trimmed curves, densely sampled and not snapped, the
four loops join into one polygon of 26.011415 m² **without any hole**. The same is true of
both hatches, which have the same shape at two places.

**Where the hole first appears.** The engine's path builder (ezdxf) joins a loop's edges
in stored order and bridges gaps with straight lines. So paths 0 and 1 run out along the
extra curve and straight back. That makes them cross themselves (both invalid at both
tolerances) and gain or lose thin lenses beside the curve. Path 1's repaired region is
62 cm² off; path 0's is 1.7 cm² off.

The paths are then repaired one by one (`buffer(0)`), snapped to the 0.5 mm grid, and no
single snapped path has a hole. The hole is created in the **final join of the parts**.
Where two separately sampled and snapped copies of the shared curve do not coincide, the
join encloses a sliver 0.1–0.2 mm wide:

- 2F coarse: parts 0+1;
- 30 coarse: parts 0+2;
- 30 fine: parts 0+1 and 0+2.

Each hole lies on the boundaries of both parts. It sits next to a point where an
overshooting spline meets the loop's corner.

**Why the move mattered.** A move by a whole number of grid steps (whole metres, or any
multiple of 0.5 mm) gives exactly the original result. An arbitrary move changes the grid
phase, and the slivers close or appear elsewhere. The tracing tool's old sample was moved
by its exact lower-left corner, so it lost the holes. The tool now moves its sample by
whole units, and that sample reproduces the original exactly (`evidence/traces`).

**Intent.** These holes are not CAD islands:

- the curves coincide to 5e-10 m;
- the intended loops tile without a hole;
- each hole is 0.1–0.2 mm wide and exists only between two copies of one boundary;
- it moves with the sampling tolerance and with the grid phase.

## 3. The fix (commit `07bebad`)

1. **Extraction.** `util.hatch_boundary_path` is now used for every hatch boundary path.
   In an edge path, it looks for a spline edge whose two neighbouring corners lie on its
   curve within `vertex_dedup_m` (2 mm, the engine's existing "same position" tolerance)
   but not at its ends. Such an edge is replaced by the exact piece of the B-spline
   between those corners (`point_inversion` and `split`), in the loop's direction.

   An edge whose ends already meet its neighbours is used exactly as drawn. So is an edge
   with a corner off its curve, a fit-point spline, and every polyline path.
2. **Assembly.** In `util.hatch_polygon`, after separately started parts are joined, a
   hole of the join is closed only when all of these hold:
   - it lies in no hole of any part;
   - no disc of the grid's diameter fits in it, so it is narrower than 0.5 mm everywhere.

   Islands cut out of a part are never touched, and nor is any hole wider than the grid. A
   hatch with one part is unchanged.
3. **Disclosure.** Both corrections are recorded as decision 27 (🟡, in the decision log
   and `decisions.json`), with handle, path numbers, the distance beyond the corners, and
   the number and area of closed slivers. They are never silent.
4. **Wording.** The vertex-merge issue now reads "Hole not written: fewer than four
   positions remain after the writer's vertex merge". It explains that once consecutive
   positions closer than 2 mm are merged fewer than four remain, and that size alone does
   not decide it. It no longer claims every position lies within 2 mm.
5. **Tool.** `tools/trace_hatch_topology.py` uses the engine's functions and records
   both views:
   - as drawn: edges as stored, joined without closing slivers;
   - as built now: with each trimmed edge and the join step.

   Its sample now keeps the grid phase.

Nothing changed in coordinates, survey calibration, tolerances, the writer, the round-trip
check or the component accounting. Streaming and bounded memory are unchanged: the work is
per entity, and a trimmed edge costs one closest-point search and up to two exact splits.

## 4. Before and after

| | Before (`db4e42e`) | After |
|---|---|---|
| 2F holes, coarse / fine | 4.5875e-05 / 3.125e-06 m² | none / none |
| 30 holes, coarse / fine | 1e-06 / 1.1625e-05 m² | none / none |
| Same at an arbitrary sub-grid move | none (phase) | none |
| 1142A pattern exported on a synthetic plate, single and batched | RED: "1 hole(s) moved or changed (up to 0.122 m)" | no finding; verdict YELLOW (that plan's normal verdict) |

How the written polygon (export reading) changes:

| Hatch | Outline moves at most | Area change | Changed area in total | Holes |
|---|---|---|---|---|
| 1142A | 0.5 mm, one grid cell | +0.42 cm² | 0.50 cm² | 1 → 0 |
| 13CA7 | 0.5 mm, one grid cell | −0.07 cm² | 0.07 cm² | 1 → 0 |

The larger lens errors of paths 0 and 1 were inside the joined area, so the outline
barely moves.

## 5. Tests

`tests/test_hatch_spline_trim.py`:

- **Real pattern.** The tests marked "real" need the drawing: the repository ignores
  `*.dxf`, so no drawing is committed. They run when `MINEPLAN_MITRA_SAMPLE` names either
  `mitra_original_cad_positions.dxf` or the delivered copy moved by whole metres
  (`mitra_two_hatches_moved_whole_metres.dxf`). Both give identical results: 36 passed
  with each. The tests cover:
  - the original holes as drawn;
  - the two trimmed edges and their distances (0.8445 m, 0.0757 m);
  - both readings with one part and no hole, and coarse/fine agreement;
  - grid phase: whole moves keep the old result, arbitrary moves do not, and the new
    result has no hole at any of them;
  - independence from hatch style 0/1/2.
- **Synthetic analogue (always run).** Six adjacent external loops around one S-shaped
  spline at Mitra's scale, two storing it whole, one of them reversed, past their corners.
  The tests cover:
  - the defect reproduced as drawn at several phases;
  - the trimmed edges;
  - the block without a hole at Mitra's grid phase;
  - the remaining limit below;
  - single-pass and batched exports that pass the round trip and disclose the trim;
  - missing and duplicated output of the fixed hatch, still rejected.
- **Controls:**
  - a loop whose spline meets its corners is used exactly as drawn;
  - a spline with a corner off its curve is left as drawn;
  - single-loop hatches with a 3 mm island, a 0.6 mm × 50 mm island and a 5 m island
    keep all three;
  - adjacent loops around a 10 m courtyard keep it;
  - gaps of 5 mm and 1.2 mm between loops are kept, and only a 0.3 mm gap is closed;
  - an island cut out of a part is never touched;
  - 400 adjacent loops join in bounded time.

The earlier component and hole tests (missing, added, moved and duplicated parts, holes
sharing an exterior, reordering, matches within tolerance, cancellation) still pass in the
full suite.

**Full suite at `07bebad`** (Linux, Tk unraisable warnings as errors): 649 passed, 19
skipped, 0 failed. Of the skips:

- 15 are the real-sample tests, without `MINEPLAN_MITRA_SAMPLE`;
- 3 need Windows, the ML 242 drawing or golden cases;
- 1 is the opt-in Tk stress run.

With the variable set, the real tests pass too. The clone run is in `BUNDLE_NOTES.md`.

## 6. Remaining limits (tested, reported, not hidden)

- **Loops that share a curve each sample it at their own tolerance.** The engine refines
  a curved ring's sampling by that ring's own area and perimeter, so two loops sample one
  curve differently, and the join can enclose a gap along it. Narrower than the grid
  everywhere, it is now closed. At some grid phases it is just over 0.5 mm wide at one
  point and is kept. In the synthetic analogue that happens at 11 of 80 phases at Mitra's
  scale: a 2.1e-05 m² sliver, 0.27 mm wide on average. The round trip then reports "hole(s)
  written that the source does not have"; a test holds this. Mitra's own positions are not
  affected. A complete fix would sample each shared curve once for all its loops. That
  changes every hatch with several loops, correct drawings included, so it is not done
  here.
- **Only spline edges are trimmed.** An arc or ellipse edge running past its corners would
  still be used as drawn. None was seen.
- **Pattern lines are unchanged.** The hatch's pattern lines are still computed by ezdxf
  from the stored edges.
- **The hatch style is still not read.** Nesting is by containment.

## 7. Outputs

Synthetic exports were compared byte for byte with `db4e42e`
(`evidence/EXPORT_COMPARISON.md`):

| Drawing | Result |
|---|---|
| Shared plan, single (21 files) and batched (19) | identical |
| `huge_ev` (17 files) and `big_ev` | identical |
| Sliver test plan | identical except `DWG_CORRECTIONS.md`, which has only the new wording |
| 1142A pattern on a synthetic plate, single and batched | see below |

On the pattern plate, the plate KMZ and the combined KMZ each differ in exactly one
placemark, the pattern hatch's, whose sliver hole is gone. All other KMZ text is
identical. The overview pictures that draw it change, and in single mode so does one
review preview. `decisions.json` gains the decision-27 entries, and `DWG_CORRECTIONS.md`
loses the round-trip RED item.

**Expected on the real drawings.** Outputs change only where a decision 27 appears.

- **Mitra:** the KMZs of plate 8, the environment plate and the combined KMZ change in
  the placemarks of 1142A and 13CA7 only, and only by losing the sliver holes and moving
  by up to 0.5 mm.
  - The round-trip findings for both handles should clear.
  - The vertex-merge record for 13CA7 should disappear, because there is no hole left to
    merge.
  - Mitra's verdict may leave RED if nothing else holds it there.
  - Shapefiles change only where a changed hatch is a REJECT hatch.
- **Any other drawing:** a change there needs its decision-27 entry and an explanation
  before it is accepted.

The changed path runs for every hatch, so the 1.75 GB export must be repeated. Expect
identical outputs unless decision 27 appears.

## 8. Still to do on Windows

1. Run the full suite, with `MINEPLAN_MITRA_SAMPLE` set to the two-hatch sample so the
   real tests run too.
2. Run the four real comparisons, explaining every changed hash against the decision-27
   entries.
3. Repeat the 1.75 GB export.
4. Re-run `tools/trace_hatch_topology.py` on the full Mitra drawing with `--analyse`,
   for the written-stage record.
5. Real DWG conversion, 125 % / 150 % display scaling, an independent reference set, and
   accuracy measurement remain open.

Coverage and these synthetic and two-hatch tests are not proof of survey or
classification accuracy. The IBM engine stays experimental and provisional.
