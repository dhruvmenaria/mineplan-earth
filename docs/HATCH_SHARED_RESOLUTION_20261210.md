# Shared hatch curves at both loops' resolution (F1) and the Mitra BA68 / F5F1 holes (F2) — 10 December 2026

Branch `fix/hatch-shared-resolution-20261210`, built on the review branch
`review/hatch-shared-curves-20261210` at `deac8ca`. That branch is `85c668b` plus the reviewer's two F1
tests and review report. The review bundle was verified before use (SHA-256 `7b816b57…286a`, complete
history, contains `85c668b`). Main (`646b5e3`) is unchanged. Nothing was merged or pushed. No drawing is
committed.

| Commit | Change |
|---|---|
| `fd0ad82` | fix(ibm): sample a shared hatch curve once, at the finer loop's tolerance, for both loops (F1) |
| `f305395` | test: Mitra's four hatches at their original positions (F2) |
| `c4fd7b3` | docs: this report; `HATCH_SHARED_CURVES_20261210.md` marked as corrected in part |
| next commit | docs: export and full-suite results |

## F1 — fixed

**What was wrong.** In `85c668b`, the later loop took the earlier loop's vertices along a proven shared
curve. A narrow loop that its own adaptive sampling had flattened finely then got its wider
neighbour's coarser chords. The reviewer's tests (`tests/test_hatch_shared_curve_resolution.py`) showed
this, and it is confirmed here.

**What it does now.**

- Each loop's flattening reports the tolerance it used (`_flat_adaptive_used`; `_flat_adaptive` is
  unchanged).
- The shared stretch is sampled **once, from the curve itself**, at the **finer** of the two loops'
  tolerances.
- **Both** loops take those vertices between their own run end points. Each loop keeps its own end
  vertices and direction.
- A replacement that would make a valid loop invalid, or split it into more pieces after `buffer(0)`, is
  not made. Both loops then stay as drawn.
- The proof that two edges are one curve is unchanged: within 1 µm along a single stretch of at least
  1 cm, densely sampled in world coordinates.
- Nothing is filled or welded. Distinct nearby curves are untouched.

| Reviewer's strip (semicircle of radius 5 m) | `85c668b` | Now |
|---|---|---|
| 10 mm: strip area against 0.156922553 m² | 0.147435066 m² (−6.05 %) | 0.156966431 m² (+0.028 %, the original adaptive sampling's result) |
| 1 mm: strip area against 0.015706392 m² | 0.006179419 m² (−60.7 %), invalid, 33 pieces after `buffer(0)`; joined hatch 24 parts | 0.015710784 m² (+0.028 %), valid, 1 piece; joined hatch 1 part |

## F2 — diagnosed, caused by `85c668b`, and removed

### Reproduction at the original positions

The sample holds four copies of **one hatch shape**, drawn on four plans at four positions:

- the same four boundary paths;
- the same two trimmed spline edges (0.8445 m and 0.0757 m beyond their corners);
- the same 3.773 m of curve shared by paths 0 and 1;
- the same drawn area, 26.011415 m².

The sample's handles are 2F → BA68, 30 → F5F1, 31 → 1142A and 32 → 13CA7. The sample keeps the
drawing's coordinates and is **not anonymised**. It ran only at its original positions and at moves by
whole metres (which keep the 0.5 mm grid phase).

| Hatch | As drawn (`db4e42e`), coarse / fine holes | `85c668b`, coarse / fine | Now, coarse / fine |
|---|---|---|---|
| BA68 (Surface plan) | none / none | none / **2.0125e-05 m²** | none / none |
| F5F1 (Fourth year) | none / none | none / **2.0125e-05 m²** | none / none |
| 1142A | 4.5875e-05 / 3.125e-06 m² | none / none | none / none |
| 13CA7 | 1e-06 / 1.1625e-05 m² | none / none | none / none |

`85c668b` reproduces the review's findings exactly: a fine-only hole of 2.0125e-05 m², perimeter 0.245 m
and width about 0.16 mm, at BA68 and F5F1, and none at 1142A and 13CA7. **F2 was a regression introduced
by my previous change**: as drawn, BA68 and F5F1 had no hole.

### Where the hole was, and why

- **Location.** Between paths 0 and 1, the two copies of the one shared curve, in the last chord before
  the corner where paths 0, 1 and 2 meet.
- **The geometry.**
  - Path 0's last chord along the curve is 0.1226 m long.
  - Path 1 had taken path 0's vertices along the stretch but kept its own last vertex of the stretch.
  - That vertex is on the curve, at the middle of path 0's chord and 8.7 µm from it.
- **Before snapping.** Both loops' rings were joined: a 5.34e-07 m² sliver, at **all four** positions.
- **After snapping.** Each loop is snapped to the 0.5 mm grid on its own. That moved the three nearly
  collinear vertices apart independently and grew the sliver to 2.0125e-05 m² at BA68 and F5F1. At 1142A
  and 13CA7 the same sliver collapsed. **The grid phase decided which positions showed it.**

### Why trim-only readings show holes too

The review noted that trim-only readings already show fine holes at these handles. That is correct, and
it is the same mechanism.

- In a trim-only reading each loop samples **its own copy** of the curve.
- Every trim-only hole lies between paths 0 and 1, along the shared curve:
  - BA68: six holes, including the 2.0125e-05 m² one in that last chord;
  - F5F1: one, in that last chord;
  - 1142A: six;
  - 13CA7: one.
- `85c668b`'s sharing removed all of them except the one in the last chord.
- As drawn, paths 0 and 1 flatten the same **whole** spline, so their points coincide. That is why BA68
  and F5F1 had no hole before trimming. 1142A's and 13CA7's holes came from the overshooting lenses that
  trimming removes.

Attributing F2 to vertex sharing alone would be wrong. The cause is that two different samplings of one
drawn curve coexist. Trimming introduced the second sampling, and `85c668b`'s sharing left it in place
for one chord.

### Source gap or artefact

The drawn region has **no gap** there. Every path, rebuilt from its trimmed curves, was flattened at 1 µm
and joined without snapping:

- one part, 26.011415 m², at all four positions;
- 322 interiors from the 1 µm flattening of separate copies, totalling 1.31e-09 m²;
- the largest interior is 1.69e-11 m², about a million times smaller than the F2 hole.

The drawn corners where the loops meet do differ slightly, by 0.03–0.4 mm. For example, at the west end
of the shared curve, path 0 ends 0.38 mm from the point where paths 1 and 2 meet. The engine keeps
those corners exactly as drawn.

### Now

- No hole in either reading at any of the four positions, or at whole-metre moves.
- Coarse and fine readings agree within the round-trip tolerances.
- Joined before snapping, the largest sliver between the two copies is 3.6e-09 m² (coarse) and
  5e-11 m² (fine). It lies at the west end, where each loop keeps its own drawn corner. `85c668b` left
  5.34e-07 m² at every position.
- Exported on a synthetic plate (single and batched), each of the four hatches passes the round trip,
  and decision 27 discloses both the trim and the shared curve.

### Correction of my previous report

`85c668b`'s report and a test kept a "remaining limit": 13CA7's fine reading at a sub-grid move,
(−0.00031, 0.00011), had a 2.0125e-05 m² hole. I described it as lying between **distinct**
boundaries. **That was wrong.** It is this same F2 mechanism: paths 0 and 1, the last chord, 5.34e-07 m²
before snapping. The test now asserts that the hole is gone and records the correction.
`HATCH_SHARED_CURVES_20261210.md` carries a notice.

## A variant tried and rejected

To remove even the 3.6e-09 m² sliver, I tried giving both loops the same vertices across the **whole**
stretch, including each other's run end points.

- **The problem:** this adds a 0.38 mm zig-zag at the corner where path 1 shares a straight edge with
  path 2.
- **The result:** at F5F1's original position, it opened a **6.925e-05 m²** hole between paths 1 and 2
  in both readings.

It is not used. Each loop keeps its own drawn corners.

## Supplementary robustness probe (not a reproduction)

The cases above are reproduced at their original positions only. As a separate probe of the remaining
grid-phase risk, I moved the four hatches by 100 sub-grid offsets on a regular lattice and read each in
both readings:

| Version | Coarse extractions with a hole or split | Fine extractions with a hole or split |
|---|---|---|
| `85c668b` | 0 of 400 | **55 of 400**, all the 2.0125e-05 m² hole, at all four hatches |
| Now | 0 of 400 | 0 of 400 |

This lowers the risk. It is not proof that no grid phase can show a sliver: see the limits below.

## Tests

- **F1:** the reviewer's two tests pass. They also pass the controls:
  - the courtyard and thin triangle;
  - five courtyards from 0.3 mm to 1 m;
  - a 10 m courtyard;
  - a real 0.4 mm courtyard next to corrected spline joins;
  - an identical arc in two loops, sampled once;
  - the arc moved by 0.2 mm or 2 mm, left as drawn;
  - a mirrored OCS;
  - islands;
  - 120 strips sharing 119 arcs (14.9 s) and 400 adjacent loops.
- **F2:** `tests/test_hatch_mitra_four_positions.py` (`MINEPLAN_MITRA_FOUR`) has 33 tests:
  - the as-drawn holes of each hatch, both readings;
  - one part and no hole in both readings at four positions per hatch (original and whole-metre moves);
  - no sliver above 1e-8 m² between the copies of the shared curve before snapping;
  - each hatch exported, single and batched: round trip passes, and decision 27 discloses the trim and
    the shared curve.

  **Against `85c668b`, 16 of the 33 fail**, including the exported round trip of BA68 and F5F1.
- **Two-hatch sample** (`MINEPLAN_MITRA_SAMPLE`, original positions and the whole-metre copy): 40 pass
  with each.
- **Component and hole corruption tests** (missing, added, moved and duplicated parts and holes): pass.
- **Full suite:** see below.

## Exports

The same inputs were exported by `85c668b` and by this branch, and by `db4e42e` for the four-hatch
plan. Full detail is in `EXPORT_COMPARISON.md` in the evidence archive.

| Drawing | Against `85c668b` | Against `db4e42e` |
|---|---|---|
| Shared synthetic plan (single, batched), `huge_ev` (9 MB), `big_ev` (22 MB) | byte-identical | byte-identical |
| Sliver test plan | byte-identical | only `DWG_CORRECTIONS.md` (wording from an earlier round) |
| 1142A pattern on a synthetic plate (single, batched) | KMZ placemark rotated only (same ring, different start vertex); pictures differ | as reported before: the sliver hole is gone, RED → YELLOW |
| Mitra's four hatches on a synthetic plate, whole-metre moves (single, batched) | **RED → YELLOW**: the round-trip RED item for the BA68 and F5F1 copies (`1 hole(s) of the source not written`) is gone. The KMZ placemarks are rotated only; pictures differ; `decisions.json` identical | BA68 and F5F1 written identically. 1142A loses its 4.59e-05 m² hole, and 13CA7 changes by at most 0.14 mm near the shared curve's ends: both come from trimming, are the same in `85c668b`, and are disclosed |

In drawing coordinates, the written polygons of the four hatches are identical to `85c668b`'s: symmetric
difference 0. This round changes the reference reading and the pictures, not the written outline of
these hatches. Other drawings may differ where the finer sampling of a shared curve reaches a hatch's
outline.

## Full suite

A clean clone at `f305395`, with `MINEPLAN_MITRA_SAMPLE` and `MINEPLAN_MITRA_FOUR` set and Tk unraisable
warnings as errors: **705 passed, 4 skipped, 0 failed** in 736.6 s. The skips are the Windows-only memory
probe, the absent ML 242 drawing, the absent golden corpus and the opt-in Tk stress test. The later commit
only changes documentation.

## What still has to happen on Windows

1. Run the full suite with `MINEPLAN_MITRA_SAMPLE` and `MINEPLAN_MITRA_FOUR` set.
2. Run the four real comparisons against `85c668b`'s outputs and against the established baselines.
   - Audit every changed handle against decision 27 and its before/after geometry.
   - BA68 and F5F1 should now pass the round trip.
   - Any other hatch whose loops share a curve may change, because both loops now use the finer
     sampling.
3. Only then repeat the 1.75 GB export: timings, peak memory, cancellation, clean-up, product inventory
   and geometry. The changed code runs for every hatch whose loops share a proven curve.
4. Run the tracing tool on the full Mitra drawing with `--analyse`.

## Remaining limits

- **Loop ends at a shared stretch.** Each loop keeps its own drawn corners at the ends of a shared
  stretch. Where those corners differ (0.03–0.4 mm in Mitra), a sliver of at most 3.6e-09 m² remains
  before snapping. In principle, the per-loop snap could grow such a sliver at some grid phase. That was
  not seen at Mitra's positions, at whole-metre moves or in the probe. It is never filled, and the round
  trip reports it.
- **Three or more loops on one curve.** Pairs are processed in order, and the last pair sets each
  loop's vertices, so loops could use samplings at different tolerances. Not seen in the real hatches.
- **The loop-health guard is defensive.** No real or synthetic case here triggers it.
- **Hatch handling.** Only spline edges are trimmed. Pattern lines come from the stored edges. The
  hatch style is not read.

Passing internal checks is not government approval, independent survey verification or proof of
classification accuracy. Synthetic and sample tests are not proof of accuracy. The IBM engine stays
experimental, and its default status stays provisional until representative drawing validation.
