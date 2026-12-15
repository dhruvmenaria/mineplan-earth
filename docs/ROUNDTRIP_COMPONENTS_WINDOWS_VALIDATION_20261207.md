# Round-trip component accounting — independent Windows review

Reviewed incoming bundle: `d20f36f9630aee43b2b0445e811ed41de93b2551`, SHA-256
`6476e02ef0e7fc67d090d24698a6281106ad8b358b71812c46379d1fc6487150`.
It builds on our prior reviewed candidate `566f75b`.

Candidate worktree: `C:/Users/Dhruv/.codex/worktrees/roundtrip-components-20261207/mineplan-earth`.
Branch: `integration/roundtrip-components-20261207`. Main was not merged or pushed.

## Independent findings and corrections

The incoming component-loss diagnostic correctly rejects a missing polygon part
and still accepts its intact control. Its 47 focused component/hole/tracing tests
passed on Windows before our corrections.

Two additional geometry regressions failed on the incoming code:

1. Two parts of an INSERT share an exterior but have different holes. Writing the
   first part twice in place of the second incorrectly passes: component accounting
   matches only exteriors, and each local hole check can select the same source part.
2. An intact pair shares an exterior, area and centroid, but has different hole
   arrangements. The local nearest-candidate tie selects the wrong source holes
   and incorrectly reports moved holes.

Commit `c9e0667` fixes both by building matching edges using exterior distance,
hole compatibility and the existing area tolerance/bound. The local comparison
uses a compatible full polygon when available; unmatched geometry retains its
diagnostic failures. No writing, classification, coordinates or tolerances changed.

A third independent regression showed that cancellation was not observed inside
the final maximum-pairing search. The helper now accepts the engine callback and
checks it during traversal, as well as during source-candidate comparison.

All **50 focused tests passed** after these changes, including the three new
regressions. The standalone component-loss probe exits 0. The before/after logs
are retained under `inspection/roundtrip_components_validation_20261207/`.

## Windows suite

An earlier detached run stopped without a result; its partial
log is retained as `full_interrupted_1456.log`, not counted as success. A fresh
run started on 7 December at 21:57 India time, with Tk unraisable warnings treated
as errors. It finished with **603 passed, 2 skipped, 11 setup errors**. All 11
errors share one failed module fixture: Tk could not read its installed
`ttk/scrollbar.tcl` file while creating the guided app. The file was present when
inspected afterwards; an isolated launch test passed. The cause of its temporary
unavailability is not established, and no Python installation file was changed.

A rerun of the guided UI and grouped-export modules passed **17 tests**, including
all 11 previously affected tests and the Linux line-ending test. Thus 614 distinct
tests passed across the full run plus targeted rerun, with two skips. This is not
a claim of one clean full-suite run. Retain the startup failure as an intermittent
environment/runtime finding and repeat cold-start validation before release.

The skips require ML 242 and approved golden cases, neither available here.

## Real drawings and hatch diagnosis

Mitra, SHIVSHANKAR, 03-2020 and updated exports completed. All **83 KMZ/shapefile
packages and four traceability files** match the preserved baseline. All archives
pass independent CRC checks. Original source hashes match; no survey file was edited.

Mitra stays RED with the two established hatch findings. SHIVSHANKAR stays YELLOW;
03-2020 and updated stay RED for their existing source findings. Raw round-trip
findings on SHIVSHANKAR and updated were compared using the previous (`566f75b`),
incoming (`d20f36f`) and reviewed validators against the same outputs: all three
report the same differences on the inspected plates. These should not be misreported
as regressions introduced here. Job status can account for disclosed precision
rewrites; a raw failure list and the overall check verdict are different records.

The hatch tracing tool completed on the actual Mitra drawing and fresh plate KMZs.
Both handles have four paths, with extracted paths 0 and 1 invalid at coarse and
fine tolerances. For 1142A, the coarse/fine hole displacement is 0.12225 m and the
actual output comparison reports 0.122 m. For 13CA7, both sampled forms have one
hole but their positions differ by 3.585527 m; the actual written polygon has no
hole relative to the fine reference. These are tiny slivers in extracted/repaired
geometry, not proof of intended CAD islands. Investigate the original curves,
sampling, grid repair and output rounding before changing conversion.

Full stage records and a small translated sample are retained locally under
`inspection/roundtrip_components_validation_20261207/mitra_trace/`.

Do not clear Mitra's RED hatch findings from synthetic tests. Its original-path,
sampling, repair, precision and rounding evidence must be inspected first.
The tracing tool diagnoses topology; it changes no conversion.

## Fresh 1.75 GB export

Source: `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf`, 1,750,784,624 bytes,
SHA-256 `57424f4151388211b68b01103d5d824cf5f8fc247c6f12e212c3b257041ba538`.
Default automatic batching, 60 MiB source target (not a hard limit), 16 MiB tiles,
64 MiB geometry cache, PNG overlays and combined/year processing enabled.

Completed all **11 plates in six batches** in **2,037.558 s (33m58s)**, at
**2,605.18 MiB (2.54 GiB)** peak resident / **3,038.24 MiB** peak private memory.
No resource guard fired. Timings are observations on an occupied PC, not a controlled
performance comparison with earlier versions.

Independent checks confirm 12 KMZs, 6 shapefile ZIPs and 7 traceability CSVs are
byte-identical to the earlier completed export (25 files, no changes/omissions).
All 18 archives pass CRC checks and all 103 external PNGs are valid. No temporary
DXF/database files or batch work remain. The previous copied job is unchanged;
the source hash, size and modification time are unchanged. The temporary Windows
awake request was released; permanent power settings were not changed.

Internal output checks passed, but the job remains RED for source self-intersections
and still requires professional review. Working_Year2 is not written because year-II
working is not recognised from the index/geometry; this does not establish its
absence. The other four working-year ZIPs and lease boundary/pillars are written.
Do not equate all plates exported with every intended feature being understood.

This run tests the revised accounting in a full large export. It does not repeat
the earlier large preview/cancellation test; the added cancellation checkpoint was
verified by the new focused regression instead.

## Limits and next work

Internal consistency and byte equality do not measure survey or classification
accuracy. Independent reference labels/checkpoints and Qualified Person review
remain necessary. Real DWG conversion and native 125%/150% scaling remain open.
Main and the existing launchers remain unchanged during this review.
