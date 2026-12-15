# Mitra hatch topology and intermittent Tk start-up — 9 December 2026

Branch `fix/mitra-hatch-tk-startup-20261209`, built on the reviewed candidate
`integration/roundtrip-components-20261207` at `3fec3e6` (including Codex's `c9e0667`).
The incoming bundle was verified before use (SHA-256
`4174d5ef21bf56075400e12c3463f17df52270acd8df2ad24fadbc85f7ee99d4`, complete history,
contains `d20f36f`). Main is unchanged. Nothing was merged or pushed.

There was no `WINDOWS_REVIEW.md` in the bundle or the uploads. The review read was the
bundle's own `docs/ROUNDTRIP_COMPONENTS_WINDOWS_VALIDATION_20261207.md`. The Mitra trace
records and the translated sample it mentions stayed on the Windows PC, under
`inspection/roundtrip_components_validation_20261207/mitra_trace/`. They were not in the
bundle, and the PC was not reachable from this session. The Mitra work below is
therefore code-path analysis and synthetic reproduction. It names the mechanisms to
confirm on the real paths; it does not confirm them.

## 1. Mitra hatches 1142A and 13CA7 — still RED

What the Windows trace reported:

- Both hatches have four paths, and paths 0 and 1 are invalid at both tolerances.
- For 1142A, the coarse and fine holes are 0.12225 m apart.
- For 13CA7, coarse and fine each have one hole, 3.585527 m apart, and the written
  polygon has no hole.
- Every reported hole area is a whole multiple of 1.25 × 10⁻⁷ m² (half a 0.5 mm grid
  cell), and 13CA7's coarse hole is exactly 1 × 10⁻⁶ m².

Two mechanisms were found in the code that change a hatch's topology below a
millimetre. Each is reproduced in `tests/test_hatch_sliver_mechanisms.py`.

### a. The writer silently left out holes smaller than its 2 mm vertex merge

Before rounding, `KMLWriter.geom_xml` merges consecutive positions closer than
`vertex_dedup_m` (2 mm). It then keeps only rings with at least four positions. A hole
whose positions all lie within 2 mm of each other leaves no ring and was dropped with no
record:

- no decision;
- no "invalid in drawing" entry;
- no precision-rewrite count.

A probe shows holes of 1.0, 1.5 and 1.9 mm side are dropped, and holes of 2.1 mm and 10 mm
are written.

That fits 13CA7. Its coarse hole of 1 × 10⁻⁶ m² is a 1 mm square or smaller, the written
polygon has no hole, and the job is RED (not shown for review). A rewrite on the output
grid would have carried decision 26 and been shown for review. This is still to be
confirmed by the trace (below).

**Change (commit `07b81b6`)**

- The hole is still left out, so the written geometry and output hashes are unchanged.
- The writer now records it per plate (`holes_merged`: handle, name, count, largest
  area).
- The QA report adds an issue: "Hole smaller than the writer's vertex-merge tolerance
  not written". It is 🔴, or 🟡 only where the handle already carries the output-grid
  rewrite (decision 26), exactly as its round-trip finding is shown. No finding is
  cleared.
- Small holes are still not dropped anywhere new, and no tolerance changed.

### b. The 0.5 mm grid cuts a self-touching island into fragments that depend on sampling

`hatch_polygon` repairs each boundary path with `buffer(0)` and snaps it to a 0.5 mm grid
before nesting. Where an island path touches itself, or narrows below the grid, the snap
cuts it into small pieces, and each piece becomes a hole.

Which pieces appear depends on how the curves were sampled. So the export (coarse,
20 mm sagitta) and the round-trip reference (fine, 2 mm) hold different sets of tiny
holes in different places. In the synthetic case, an island traced along an arc and back
along a smaller arc touching it, they differ as follows:

| Reading | Tiny holes | Their size |
|---|---:|---|
| Coarse (export) | 4 | ~4 × 10⁻⁵ m² |
| Fine (reference) | 35 | down to 7.5 × 10⁻⁷ m², several exactly 1 × 10⁻⁶ m² |

All of them lie within 2 m of the touching point. Every area is a whole multiple of half
a grid cell, the same signature as Mitra.

This fits both handles: invalid paths 0 and 1, and tiny holes that move between readings
(0.12 m for 1142A, 3.59 m for 13CA7). In this synthetic case the coarse fragments are
thinner than the 8-decimal output grid, so the written polygon is rewritten (decision
26) and shown for review. Mitra's polygons were not rewritten that way, because its
findings are RED. Nothing in conversion was changed for this mechanism. The test
requires the difference to be reported, not cleared.

### What the tracing tool now records (re-run it on Mitra with this branch)

- **Each hole's origin:** the innermost path it was cut from (`from_path`) and every
  path holding it (`inside_paths`).
- **Grid fragments:** for each path, the pieces the 0.5 mm grid cut it into
  (`grid_split_pieces`, `grid_piece_areas_m2`).
- **The writer's merge:** for each classified hole, the positions left after the 2 mm
  merge, and whether the writer leaves it out (`left_out_by_writer`). Each placemark also
  says how many holes the merge left out (`holes_left_out_by_vertex_merge`).

```powershell
& ..\mineplan-earth\.venv\Scripts\python.exe tools\trace_hatch_topology.py "<Mitra drawing>.dxf" 1142A 13CA7 --out "<new evidence folder>" --analyse --kmz "<Mitra export folder>" --sample-dxf
```

How to read it:

| What the record shows | What it means |
|---|---|
| 13CA7's classified hole has `left_out_by_writer: true` | Mechanism (a) is confirmed |
| The tiny holes come from path 0 or 1 (`from_path`), and that path has `grid_split_pieces` > 0 at either tolerance | Mechanism (b) is confirmed |
| Neither of the above | Neither mechanism; the real path pattern is needed |

In every case, send `hatch_topology.json` and `hatch_topology_sample.dxf`. Positions in
the record are relative to each hatch, and the sample is moved to the origin, so neither
reveals the site.

**What would resolve them (not done here).** If (b) is confirmed, the faithful topology is
the island as drawn. The fragments are an artefact of snapping each path before nesting.
A conversion fix would snap after nesting, or merge fragments back into their island.
That changes written geometry and needs the four real comparisons and a geometric
explanation for every changed hash. If (a) is confirmed, the hole is below the writer's
2 mm merge. Whether to write it on the output grid or keep reporting it is a policy
decision for you and the QP. Until then both findings stay RED.

## 2. Intermittent Tk start-up — cause narrowed; one Tk start per test process

**What was ruled out.** The suite was audited with a pytest plugin that counts Tk
interpreters, live roots, threads and open files at each module's start:

- The suite starts exactly five Tk interpreters, all of them the real App, one per
  module that uses it. The guided-UI App was the third.
- No root was left alive, no thread was left running, and open files stayed between
  29 and 33.
- Starving the process of file handles gives different errors ("Can't find a usable
  init.tcl", "couldn't connect to display"), not a failure partway through the ttk
  scripts.
- On Linux, Tk reads `ttk/scrollbar.tcl` during its own start-up, from its compiled-in
  library folder, so the Windows failure happened inside `Tk()`.

So it is not a leak or exhaustion in the suite. Both failures seen on Windows were Tk
starts after an earlier interpreter in the same process:

- `invalid command name tcl_findLibrary`, already noted in `test_entry_points`;
- `couldn't read file …/ttk/scrollbar.tcl`.

A transient failure to read a library file at a later start fits both. Its operating
system reason is in the Windows log, which was not in the bundle.

**Changes**

- The five app-using modules now share one App per test process (`conftest.shared_app`),
  reset to launch state at the start and end of each module: dialogs closed, a new
  session, withdrawn. The suite now starts Tk once.
- Those 52 tests pass together in forward and reverse module order, and each module
  passes alone.
- A start failure other than a missing display now writes a diagnostics file
  (`tests/tk_start.py`), then still fails. The file records:
  - the exact Tcl error and the OS reason;
  - whether Python can read the named file at that moment;
  - handles, GDI/USER objects and memory;
  - threads and earlier starts;
  - whether a plain start straight after works.

  Nothing is retried away or skipped. Set `MINEPLAN_TK_DIAG` to choose the folder (the
  default is the temp folder).
- `tools/tk_startup_stress.py` starts Tk, or with `--app` the real App, many times in one
  process, and records any failure the same way. Here, 300 plain starts and 60 App starts
  all succeeded.

**To reproduce on Windows, and to get a clean full run there**

```powershell
& ..\mineplan-earth\.venv\Scripts\python.exe tools\tk_startup_stress.py --rounds 300 --app --out "<new folder>"
& ..\mineplan-earth\.venv\Scripts\python.exe -m pytest tests -q -rs -W error::pytest.PytestUnraisableExceptionWarning
```

What the stress run's failure reason means:

| OS reason | Likely cause |
|---|---|
| permission denied | the file was locked during a scan |
| too many open files | handles ran out |
| no such file or directory | the library path was wrong at that moment |

If the full run still fails at start-up, the new diagnostics file names the cause.

## Tests and outputs

Tests ran here on Linux, Python 3.12, under xvfb. The logs are in the evidence folder.

- **Full suite at `8bdccda`:** 628 passed, 4 skipped, 0 failed, with Tk unraisable warnings treated as
  errors. The one skip beyond the three
  environmental ones is the opt-in Tk stress run.
- **Line-ending test:** `test_grouped_whole_drawing.py::test_parts_split_across_many_bulk_files_still_reproduce_it`
  now passes on Linux. Its fixture writes the drawing with CRLF on every platform, as on
  Windows, so it splits the same everywhere (commit `8bdccda`; explained on 7 December).
- **Tk audit:** before, the suite started 5 Tk interpreters per process; now it starts 1,
  kept for the app modules and destroyed at the end. In both runs no roots, threads or
  files were left behind.
- **Mechanism and tool tests:** `tests/test_hatch_sliver_mechanisms.py` has 9 tests.
  - Against `3fec3e6`, 7 fail, because the merged-away hole was not recorded.
  - The 2 that pin the fragment mechanism pass on both, as they should: the behaviour
    exists in both.
  - Together with the tracing-tool and Tk start tests: 20 passed and 1 opt-in skipped.

**Exports** (byte comparison against `3fec3e6`; details in `EXPORT_COMPARISON.md`):

| Drawing | Mode | Result |
|---|---|---|
| Shared synthetic drawing | single, 21 files | all byte-identical; verdict YELLOW in both |
| Shared synthetic drawing | batched, 19 files | all byte-identical; verdict YELLOW in both |
| Tiny island and self-touching island | single, 19 files | every KMZ, shapefile and traceability file identical; only `DWG_CORRECTIONS.md` differs |

On the second drawing, `DWG_CORRECTIONS.md` gains the vertex-merge line twice, for the
plate and for the combined KMZ, and the manifest's RED reasons gain it too. The verdict was
RED and stays RED.

Neither change alters written geometry. Drawings with no hole under 2 mm get no new issue.

## Still to do on Windows

1. Re-run the tracing tool on Mitra with this branch, and send `hatch_topology.json` and
   `hatch_topology_sample.dxf`.
2. Run the Tk stress tool and a full suite.
3. Run the four real comparisons. Expect identical KMZ, shapefile and traceability files,
   and Mitra's QA report possibly gaining the vertex-merge line for 13CA7.
4. The 1.75 GB export is not needed for these changes: the writer change records only
   and alters no written bytes. Repeat it with any later conversion fix.
5. Real DWG conversion and 125 % / 150 % display scaling remain open.

Synthetic reproductions show which mechanism to look for. They are not proof about the
real paths. The IBM engine stays experimental and provisional.
