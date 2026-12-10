# Hatch assembly blocker: join-hole filling replaced by shared-curve sampling — 10 December 2026

> Corrected in part (review of 10 December 2026; see `HATCH_SHARED_RESOLUTION_20261210.md` and
> `HATCH_SHARED_CURVES_WINDOWS_REVIEW_20261210.md`):
> - **F1.** "The later loop uses the earlier loop's vertices" coarsened narrow loops. Both loops now take one
>   sampling of the stretch from the curve, at the finer of their two tolerances.
> - **F2.** The fine-only holes at BA68 and F5F1 were caused by this change. The "remaining limit" below (13CA7 at
>   (−0.00031, 0.00011)) was misdiagnosed: it lay between the two copies of the shared curve, not between distinct
>   boundaries. It is the same mechanism, and it is gone.

Branch `fix/hatch-shared-curves-20261210`, built on the review branch
`review/mitra-hatch-assembly-20261210` at `e15138f`. That branch holds `d86bca0` and the
reviewer's two failing regressions. The review bundle was verified before use (SHA-256
`6ee7c89d…26aa47d`, complete history). Main is unchanged. Nothing was merged or pushed.

## The blocker, confirmed

`d86bca0` closed any hole of the final join that lay in no part and was narrower than the
0.5 mm grid. The review's two controls are valid regions with all vertices on the grid:

- a 0.5 mm × 6 m courtyard;
- a thin triangle that the writer can write.

Both fail on `d86bca0` and pass on `db4e42e`. Width says nothing about where a gap came
from, and the decision-27 disclosure recorded the edit without justifying it. The
reviewer was right.

## What replaces it

`hatch_polygon` is the original join again and **closes nothing**. The Mitra evidence
already pointed at the real cause: two loops sample one source curve separately, so their
polylines differ and the join encloses slivers. The fix makes such loops use one sampling
of that curve, and only where it is proven to be one curve.

`util.hatch_rings` (used by `entity_geoms` and the tracing tool):

1. Trims a spline edge that runs past its loop's corners, as in `07bebad`. This is kept:
   the corners lie on the curve within 2 mm, and the edge is cut exactly with
   `point_inversion` and `split`.
2. Flattens every path as before.
3. For curved edges (spline, arc, ellipse) of different loops whose boxes meet, samples
   each densely, within 0.25 µm, in **world coordinates after the OCS**.
4. Treats two edges as one source curve only along a **single stretch at least 1 cm long
   where every dense point of one lies within 1 µm of the other**.
5. Along that stretch, the later loop takes the earlier loop's vertices, keeping its own
   end points and its own direction.

Boundaries that are not the same curve, however close, are left exactly as drawn.
Crossings and touches are too short to count. Lines are already sampled identically,
because their end points are the same coordinates. Each loop keeps its own corners, so a
gap between corners in the drawing stays a gap.

**Disclosure:** decision 27 now records the trimmed spline edges and the curves sampled
once (paths and length). The join-sliver disclosure is gone.

**Cost.** The search uses a spatial index of the curves' boxes and of each dense curve's
segments. A hatch of 120 loops with 119 shared semicircular arcs (5 m radius) takes about
17 s here, roughly 0.14 s per shared pair. Hatches without curves shared between loops do
no extra work beyond a bounding box per curved edge.

## Results

**Real hatches** (`MINEPLAN_MITRA_SAMPLE`, original positions and the copy moved by whole
metres; 42 tests pass with each):

- 2F (1142A) and 30 (13CA7): one part and no hole in both readings.
  - Two spline edges trimmed (0.8445 m and 0.0757 m beyond their corners).
  - Paths 0 and 1 share about 3.78 m of curve.
  - Coarse and fine readings agree.
- Grid-preserving moves give the same results. Arbitrary sub-grid moves give no hole,
  with one exception: at (−0.00031, 0.00011), 13CA7's fine reading keeps a 2.0e-05 m²
  hole. It lies where three loops meet near corner A′, and their drawn corners differ by
  0.1–0.3 mm, with path 2's curve piece beside straight edges of paths 0 and 1. These are
  distinct boundaries, so nothing is welded or filled. A test holds this, and the round
  trip reports the difference between the readings.
  **Correction:** this hole lay between paths 0 and 1, the two copies of the one shared
  curve, in path 0's last chord before that corner. It was not between distinct boundaries
  (see `HATCH_SHARED_RESOLUTION_20261210.md`).
- The hatch style (0, 1 or 2) does not change the result. The engine nests by
  containment and does not read the style.

**Controls** (`tests/test_hatch_spline_trim.py`, `tests/test_hatch_legitimate_join_gap.py`):

| Case | Result |
|---|---|
| The reviewer's 0.5 mm courtyard and thin-triangle hole (assembly and writer) | kept |
| Five courtyards 0.3 mm–1 m wide between valid loops | all kept, exactly as before |
| A 10 m courtyard among nine loops | kept |
| A real 0.4 mm courtyard in the same hatch as corrected spline joins and shared curves | kept |
| An identical arc drawn by two loops | sampled once: no overlap, no gap, one part |
| The same arc moved by 0.2 mm or 2 mm | not shared; left exactly as drawn |
| A mirrored OCS (extrusion 0, 0, −1) | shared curve still found in world coordinates |
| Single loops with 3 mm, 0.6 mm × 50 mm and 5 m islands | kept unchanged |
| A loop whose spline meets its corners; a spline with a corner off its curve | used as drawn |
| Synthetic analogue of the Mitra structure | no hole at any of 80 grid phases (the width rule left a sliver at 11). Single-pass and batched exports pass the round trip; missing and duplicated output is still rejected |
| 400 adjacent loops (straight edges); 120 loops sharing 119 arcs | bounded |

The earlier component and hole tests still pass (missing, added, moved and duplicated
parts, holes sharing an exterior, reordering, matches within tolerance, cancellation).

## Before and after

See `evidence/EXPORT_COMPARISON.md` in the delivery.

| Drawing | Against `db4e42e` | Against `d86bca0` |
|---|---|---|
| Shared synthetic plan (single, batched) | byte-identical | byte-identical |
| Sliver test plan | only `DWG_CORRECTIONS.md`: the corrected wording | byte-identical |
| `big_ev` (22 MB), `huge_ev` (9 MB) | byte-identical | — |
| 1142A pattern on a synthetic plate (single, batched) | one placemark per KMZ: the hatch's sliver hole is gone, outline within 0.5 mm. Its pictures, `decisions.json` and `DWG_CORRECTIONS.md` change; RED becomes YELLOW | KMZs byte-identical; only the plate picture, one review preview and `decisions.json` (the shared-curve disclosure) differ |

Against `d86bca0`, the pattern hatch's written outline is unchanged because the shared
stretch lies inside the joined hatch. The pictures draw the individual boundary rings, and
there path 1 now uses path 0's vertices along the shared curve.

## What still has to happen on Windows

1. Run the full suite with `MINEPLAN_MITRA_SAMPLE` set.
2. Run the four real comparisons. Every changed output must have a decision 27 (trimmed
   edges or curves sampled once) and a geometric explanation.
3. Repeat the 1.75 GB export. The changed code runs for every hatch with more than one
   boundary path.
4. Run the tracing tool on the full Mitra drawing with `--analyse`.

## Remaining limits

- Distinct boundaries that nearly coincide (sub-grid) can still snap apart at some grid
  phases and enclose a sliver. It is never filled; the round trip reports it when the two
  readings differ.
- Only spline edges are trimmed. The pattern lines come from the stored edges. The hatch
  style is not read.
- A curve shared by three or more loops is sampled consistently pair by pair, from the
  lowest-numbered loop. This was not seen in the real hatches.

Synthetic and two-hatch tests are not proof of survey or classification accuracy. The IBM
engine stays experimental and provisional.
