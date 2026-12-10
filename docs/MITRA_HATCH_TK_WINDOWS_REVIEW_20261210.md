# Independent Windows review — Mitra hatches and Tk startup, 10 December 2026

Incoming tip: `2f5a9fe699054eb20cbc12b3750de590c58ae433`; verified bundle SHA-256:
`b29b7b04f7e626a1bc9b3bb06b1aaf381a4f608f906e0b73649b5fcb833cddb2`.
Candidate: `integration/mitra-hatch-tk-startup-20261210`, in
`C:/Users/Dhruv/.codex/worktrees/mitra-hatch-tk-startup-20261210/mineplan-earth`.
Main and existing launchers are unchanged. No merge or push was performed.

## Windows results

- Full suite: **629 passed, 3 skipped, zero failures**, 804.72 s. Tk unraisable
  warnings were errors. Skips require ML 242, approved golden references and opt-in
  Tk stress. The formerly platform-dependent grouped fixture passes here.
- Dedicated stress: **300/300 real App starts succeeded**, zero failures, 52.4 s.
  This validates this Windows run; it does not establish the original OS cause of
  the intermittent Tcl file-read failure.
- Four real drawings retain all **83 KMZ/shapefile packages and four traceability
  files** byte-for-byte. All 83 archives pass independent ZIP CRC checks.
- Verdicts stay Mitra RED, SHIVSHANKAR YELLOW, 03-2020 RED and updated RED. The new
  diagnostic does not clear an existing finding or change written geometry.
- No full large export was repeated: the production change only records an existing
  omission. The four real comparisons and synthetic tests support unchanged output.
  Repeat the large export after any actual extraction/writer geometry change.

Evidence: `inspection/mitra_hatch_tk_validation_20261210/` in the original workspace.
Original survey drawings were read only; output and user data were isolated.
The temporary awake request was released without changing permanent power settings.

## Real Mitra findings

Actual trace: `mitra_trace/hatch_topology.json`, generated with analysis and the
fresh written plate KMZs, not inferred from the synthetic mechanism tests.

**13CA7: vertex-merge omission confirmed.** Its classified hole has area 0.000001 m²,
four positions before merging and three afterwards. `left_out_by_writer` is true,
and `holes_left_out_by_vertex_merge` is one. The actual written polygon has no hole.
The output-grid rewrite flag is false. Keep this finding RED.

**1142A: retained but different hole.** Its classified hole retains six positions;
it is not dropped by the writer's vertex merge. Actual output/fine-reference hole
distance is 0.122099 m. Coarse/fine distance before writing is 0.12225 m. Keep RED.

**The synthetic grid-fragment hypothesis is not confirmed on these real paths.**
Every `grid_split_pieces` count is zero, for all four paths at both tolerances in
both hatches. Paths 0 and 1 are invalid in their sampled polygonal forms. Coarse
path 1 has a hole after buffer(0), which is absent after the grid; other recorded
individual gridded paths have no holes. Final hatch assembly nevertheless has one
hole. All four nesting entries say `started a part`. Investigate repaired paths
and final union/assembly, including near-coincident boundaries; do not blindly
apply a fix justified only by the synthetic self-touching-island example.

`from_path` records the innermost containing path; containment alone is not proof
of which Boolean operation created a hole. Also, a tiny area does not imply that
every position lies within 2 mm: 13CA7's hole perimeter is about 18.8 mm. The current
report's “every position” wording should be corrected when refining diagnostics.

## Critical reproducer finding: translation changes the result

The tracing tool's origin-shifted DXF does **not** reproduce the original holes.
Re-reading its two hatches gives zero coarse and fine holes for both, with no
coarse/fine hole displacement. Do not give this translated sample to another
developer as an exact reproducer or accept its passing result as a fix.

A second minimal DXF preserving the **original CAD positions** reproduces both
original coarse/fine distances exactly: 0.12225 m and 3.585527 m. It contains only
the two HATCH entities, not the complete mine plan, controls, labels or other sheets.
It is not an origin-anonymised sample; keep that distinction explicit.

Files retained locally and included in the handoff:

- `mitra_original_cad_positions.dxf` — validated reproducer.
- `original_position_retrace/hatch_topology.json` — reproduced distances.
- `mitra_trace/hatch_topology.json` — full original-drawing/writer trace.
- `mitra_trace/hatch_topology_sample.dxf` and `sample_retrace/hatch_topology.json`
  — translated control demonstrating the lost reproduction.
- Original-to-sample handles: `1142A → 2F`, `13CA7 → 30` in both minimal samples.

From this checkout's Python environment:

```text
python tools/trace_hatch_topology.py mitra_original_cad_positions.dxf 2F 30 --unit-to-m 1 --out retrace
```

This minimal drawing has no lease/control context: use the raw tracing command,
not `--analyse`. Use the full drawing for classified/written-stage checks.

## Next work

1. Make the real-position two-hatch pattern a stable regression. Account for grid
   phase and floating-point effects before translating/minimising it further.
2. Trace final assembly of the repaired paths to establish intended topology.
   The present evidence does not decide whether the slivers are intended islands.
3. Design an explicit fidelity policy for vertex merging, rounding and topology.
   Do not drop more holes, increase tolerances or downgrade RED to improve coverage.
4. After any conversion fix, compare all four real outputs and explain changed
   geometry/hashes; repeat the large export if that conversion path is affected.

No geographic/classification accuracy or government approval is established by
these checks. Independent references, Qualified Person review, real DWG conversion
and native 125%/150% display scaling remain open.
