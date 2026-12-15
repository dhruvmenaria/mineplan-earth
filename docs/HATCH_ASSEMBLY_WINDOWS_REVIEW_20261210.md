# Hatch assembly review — release blocked, 10 December 2026

Incoming branch: `fix/mitra-hatch-assembly-20261210`, tip
`d86bca0747d32cef820f667396cf0883044955b3`, based on `db4e42e`.
Verified complete bundle SHA-256:
`4bd96eb86f96ac4aaa1d09fa152770ae5a2ada7db1c9f05c5e6c43d940bfc911`.

Review branch: `review/mitra-hatch-assembly-20261210`, worktree
`C:/Users/Dhruv/.codex/worktrees/mitra-hatch-assembly-20261210/mineplan-earth`.
No production conversion code was changed during this review. Main remains
`646b5e3`; nothing was merged or pushed.

## P1 — a real source gap is filled by the generic join-sliver rule

`ibm_engine/util.py:hatch_polygon` calls `close_join_slivers` for all joins of
multiple parts. The helper removes a hole if no individual part has that hole and
its inward buffer at half the grid is empty. This does not establish that two
copies of the same CAD curve caused the gap. A genuine gap between separate valid
regions satisfies the same condition. Decision 27 discloses an edit; it does not
prove that the edit preserves the drawing.

The independent counterexample has four valid external boundary paths, with all
vertices already on the existing 0.0005 drawing-unit grid. Units are metres:

1. Left rectangle: (0,0) to (5,10).
2. Right rectangle: (5.0005,0) to (10,10).
3. Bottom connector: (5,0) to (5.0005,2).
4. Top connector: (5,8) to (5.0005,10).

Their union intentionally leaves a courtyard 0.0005 m wide and 6 m long. No spline
is present, no path is invalid, and there are no contradictory shared-curve copies
to repair. The baseline preserves one hole and area 99.997 m². Incoming assembly
returns no hole and area 100 m²: **0.003 m² of empty source space is filled**.

The `buffer(-grid/2).is_empty` test also treats this exact grid-width case as empty;
it does not implement the documentation's strict claim of “narrower than the grid”.
Changing only the equality boundary is insufficient: width alone cannot distinguish
an intended gap from an extraction artefact.

## A second control demonstrates written geometry loss

Replace the two connectors with valid polygons enclosing a thin triangle:

- Bottom: (5,0), (5.0005,0), (5.0005,5), (5,2), closed.
- Top: (5,8), (5.0005,5), (5.0005,10), (5,10), closed.

The old assembly preserves the triangle hole. The incoming rule fills it, adding
0.0015 m². Its three distinct corners are far enough apart for the existing 2 mm
vertex merge to preserve the ring. An actual KMLWriter control writes one hole
from the source union, but zero from the new assembly. The control uses identity
projection and 12 decimal coordinates to isolate assembly from output rounding;
the existing 2 mm merge tolerance is unchanged. This is not just a message issue
or an unavoidable consequence of vertex deduplication.

## Independent Windows checks

- Incoming related tests, including all real-sample cases with
  `MINEPLAN_MITRA_SAMPLE` set: **44 passed**. One pytest-cache permission warning was
  recorded; no Tk unraisable warning was suppressed.
- Two new legitimate-hole regressions: **both fail** on incoming assembly.
- The exact same two controls pass with baseline `db4e42e` assembly.
- Standalone synthetic probe exits 1 for the demonstrated false modification.

The source bundle intentionally includes these **known failing regressions** at
`tests/test_hatch_legitimate_join_gap.py`. They are not marked xfail or skipped.
Run them from the candidate checkout:

```text
python -m pytest tests/test_hatch_legitimate_join_gap.py -q
```

Evidence is under `inspection/mitra_hatch_assembly_validation_20261210/` in the
original workspace: `focused.log`, `negative_tests.log`, `before_control.json`,
`probe_courtyard.py`, `courtyard_probe.json`, and `probe.log`.

The full suite, four full real exports and 1.75 GB export were not repeated after
this blocker was demonstrated. Do not describe this review as a clean full-suite
or large-file validation. No real survey drawing was altered.

## Required next change

Keep the useful spline investigation and diagnostic disclosures, but replace or
disable the generic gap-filling heuristic. A repair needs positive evidence that
the relevant boundaries represent the same source curve and that a gap was
introduced during extraction, not merely that a joined hole is narrow or small.

Prefer consistent sampling of a proven shared curve, retaining path direction,
parameter interval, OCS and island semantics. Do not weld independent nearby
boundaries or delete their gaps. Merely gating on “some spline was trimmed” in the
entity is also insufficient if another legitimate gap is present elsewhere.

Required controls: genuine narrow courtyards, multiple intended voids, mixed real
gaps plus corrected spline joins, identical and distinct nearby curves, valid
small islands, and both real Mitra hatches at original and grid-preserving shifts.
The two new regressions must pass while the real fixes remain source-justified.

Then run the full Windows suite, four real drawings with a geometric explanation
for every changed output, and the large export. This patch affects all hatches;
passing the two Mitra examples alone is not sufficient for release.
