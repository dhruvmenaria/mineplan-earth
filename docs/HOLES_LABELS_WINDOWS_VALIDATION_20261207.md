# Hole verification and review labels — Windows validation, 7 December 2026

## Candidate and scope

Worktree: `work/mineplan-earth-holes-labels`; branch: `integration/holes-labels-20261207`.
Tested application code: `f33004e`. Main has not been merged or pushed.
**Release recommendation: hold.** An independent negative probe still finds a
whole-component conservation gap in the engine's round-trip check (details below).
The [earlier large-file report](LARGE_PREVIEW_RELEASE_TEST_20261206.md) is retained
as historical evidence; this report records the new candidate's results.

The incoming complete bundle was verified against SHA-256
`e564e3fb972c95ad101f65ba9c9d71098b97ade4c9cc3ec74652e94f0ed79b9a`.
Its four commits, based on `bb8e299`, were cherry-picked onto the previously validated
`fd26cbd`. This preserves our hard vertex-budget and Windows initial-fit fixes.
Incoming authorship was preserved; no co-author trailers were added.

## Findings and corrections during integration

### Valid hole pairings could be falsely rejected

The incoming nearest-first matcher can consume the wrong nearby hole and reject a
valid complete pairing. A real geometry reproduction has source hole centres at
0 and 0.8, with the written copies translated by -0.41: every corresponding hole
is within a 1 m tolerance, but greedy pairing can report 1.21 m. The same issue
applies to matching polygon components in the legacy verifier.

Commit `4e98bf4` establishes a complete one-to-one pairing within tolerance using
the existing augmenting-path matcher and spatial prefilter. It has no arbitrary
four-centroid candidate limit. Nearest-centroid pairing of leftovers is used only
to describe differences after valid matching has failed. Missing polygon components
are also reported explicitly. Four new regressions failed before and passed after.

The original hole-corruption probe was repeated through the actual KMZ reader:
the intact control passes; missing, moved and added holes all fail. The moved hole
is reported at 14.142 m. This closes the tested gap for holes inside a matched
polygon; it does not establish complete source-component coverage or prove that
the real writer previously lost holes.

### Still open — P1: a whole missing polygon component can pass

> Update, 7 December 2026: addressed on `fix/roundtrip-components-20261207`. The round trip now pairs every
> source polygon part one for one; the probe below exits 0. That still needs this report's Windows checks
> (real comparisons and the large file). See [ROUNDTRIP_COMPONENTS_20261207.md](ROUNDTRIP_COMPONENTS_20261207.md).

An additional negative probe uses one source HATCH consisting of two disjoint
polygons, with a 1 m² hole in the second. Its written KMZ contains only the first
polygon. The actual KMZ reader and `checks.roundtrip()` report `ok: true`, one
placemark, zero worst distance and zero holes checked. Expected: failure for the
missing component, including its hole.

The engine visits written polygons and independently chooses a nearby source
candidate for each. It does not establish global one-to-one source-component
coverage for that handle. The entity conservation ledger establishes handle
delivery, which alone cannot establish delivery of every part of the entity.
The legacy cross-tool verifier's component mismatch fix does not close this
engine path. This is a demonstrated validator false negative, not an observed
component-loss defect in these real exports. It was found after the green full
suite and is outside that suite's current cases; do not count it as a passing test.

Reproduction: `inspection/holes_labels_validation_20261207/probe_missing_component.py`,
`missing_component_probe.json` and the tiny generated
`synthetic_missing_component.kmz`. These contain synthetic coordinates only.
Run `python probe_missing_component.py <checkout-path>` using the project's
environment. Its exit code is currently 1 for the false pass; it should become 0
when the engine correctly rejects the corrupted output.
The source polygons are 20×20 units at (10,10) and (50,10); the second has a
1×1 hole. The missing component is not a rounding or small-area difference.

A portable version is included in the source bundle at
`tools/probe_roundtrip_components.py`. From the checkout, run
`python tools/probe_roundtrip_components.py --out <evidence-directory>` with the
project environment. It also checks an intact two-component control: that control
passes, while the missing-component corruption incorrectly passes too, so the
diagnostic exits 1. It exits 0 only when the corruption is rejected and the intact
control still passes. This probe was added after the full suite; production
application code remains the tested `f33004e`.

Required next fix: account for all expected source components per handle and pair
them one-to-one with written components. Test missing, added and duplicated
components, component reordering and nested holes, and keep valid tolerance
matches passing. Explicitly account for intentional symbol/point representations,
clipping and documented exclusions; merely comparing raw counts can falsely
reject supported representations. A source/output comparison must not silently
reuse one source component for multiple written components. Re-run this probe,
the real cases and relevant large-file checks before a release decision.
Preserve streaming and bounded memory: do not fix this by loading the whole KMZ
tree or every source/written geometry in the drawing into RAM. Include a large
multipart case and cancellation/resource checks for the new matching path.

### Old cached checks could bypass evidence invalidation

The incoming job-review code rejects old evidence, but the guided UI's cached-check
lookup still accepted an unchanged request with schema /2 evidence. Commit
`0112bb2` requires current evidence and provenance before reusing a cached check.
Older checks remain readable on their own; they are regenerated for the current
workflow. Schema tests and a guided cache/rerun journey verify this behaviour.

### Tk image ownership

An initial focused run had one intermittent enlargement failure (the viewer
returned `None`); an isolated rerun passed. This alone did not establish its cause.
We found both image constructors relied on Tk's implicit default root. Commit
`f33004e` explicitly binds panel and enlarged images to their owning widget. A
supported single-root regression with implicit-root support disabled fails before
and passes after this change. An abandoned two-interpreter experiment hit host Tcl
limitations and is not treated as production regression evidence.

## Windows automated suite

**578 passed, 2 skipped**, in 782.02 s, with
`pytest.PytestUnraisableExceptionWarning` treated as an error.

The skips require the unavailable ML 242 drawing and configured approved golden
cases. No Tk unraisable warning occurred in this full run. This establishes
automated functional coverage, not measured geographic or classification accuracy.

From the candidate folder on this PC, the existing sibling environment can run:

```powershell
& ..\mineplan-earth\.venv\Scripts\python.exe -m pytest tests -q -rs -W error::pytest.PytestUnraisableExceptionWarning
```

The full-run log is `inspection/holes_labels_validation_20261207/full.log`.
The later independent missing-component probe is a separate failing check, as
reported above; the green suite must not hide that finding.

A separate workspace launcher, `Open MinePlan Review Candidate.cmd`, opens this
candidate. Native Windows launch was checked with isolated user data: the full
guided home window rendered, with Drawing → Checks → Review → Export → Results,
then closed without choosing a drawing. The normal `Open Guided MinePlan Earth.cmd`
launcher was not changed. This is a testing convenience, not a main merge or
release approval.

## Real drawings

All four source hashes match the earlier comparison inputs. All 83 KMZ/shapefile
packages and four traceability files are byte-identical to the earlier guided UI
baseline (which is a regression reference, not an independently approved result).
All 83 archives also pass independent ZIP CRC checks. These four comparisons use
single-pass mode with overlays disabled, matching that earlier baseline. The
large-file run separately exercises default batched mode with PNG overlays on.

| Drawing | Packages | Traceability | Current verdict |
|---|---:|---|---|
| Mitra | 24/24 unchanged | unchanged | RED |
| SHIVSHANKAR | 16/16 unchanged | unchanged | YELLOW |
| 03-2020 | 24/24 unchanged | unchanged | RED |
| updated | 19/19 unchanged | unchanged | RED |

Mitra was previously YELLOW and becomes RED solely because the stronger hole
check exposes the findings below. SHIVSHANKAR stays YELLOW. The other RED reasons
are unchanged: 03-2020's lease area differs from its title block by more than 0.5%,
and updated.dxf contains a self-intersecting source outline.

Do not interpret byte equality as all geometry checks passing. Mitra's strengthened
round-trip check exposes two cases in `EXIST. SCRENNING` hatches:

- Plate 8, handle `1142A`: a hole differs by 0.122099 m. The coarse extracted hole
  has area 0.000045875 m²; the fine-reference hole has area 0.000003125 m².
- Environment plate, handle `13CA7`: the fine reference contains a 0.000011625 m²
  hole; the written polygon has no hole. The coarse extraction also has a tiny
  hole (0.000001 m²).

Both hatches have four source paths, including invalid polygonal paths at both
coarse and fine extraction tolerances. This is the extracted polygonal geometry;
whether the original CAD curves or their extraction causes the invalidity is not
yet established. The existing `hatch_polygon` repairs paths
with `buffer(0)` and uses a fixed precision grid. These observations establish
topology differences between extracted references and written output; they do not
establish whether the tiny openings represent intended CAD islands or artefacts
of invalid-path repair. The check remains RED. Do not hide this by dropping small
holes or loosening tolerances globally. A follow-up should trace the original
paths, repair, curve sampling and coordinate rounding, then preserve supported
topology or explicitly report unsupported/ambiguous source geometry.

Mitra's fresh schema /3 check has 17 signature rows for 287 unresolved objects,
45 examples and 26 overviews: 142 PNG files including detailed copies. Every
referenced file exists and is a valid PNG, each detailed copy is larger, no PNG
is orphaned, and no recorded example exceeds its vertex budget. The job correctly
reuses this check's evidence because its drawing and configuration match.

Native Windows inspection of the real panel at a 1366×768 requested client size
confirmed that its controls are visible, selecting a row shows its pictures and
evidence, Enlarge opens the detailed overview, zoom reaches 200%, Fit returns to
the fitted 100% view, Esc returns to the panel, and picture navigation shows an
Example A caption matching its rendered title and handle. No category was assigned
and no decisions were saved. This used the actual review widget with the completed
Mitra check and an isolated user-data directory, not the full guided-window journey.

## Large-file validation

### Full default export — completed

Input: `BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf`, 1,750,784,624 bytes
(1.75 GB decimal), source SHA-256
`57424f4151388211b68b01103d5d824cf5f8fc247c6f12e212c3b257041ba538`.
Default automatic batched mode, 60 MiB source target, 16 MiB extraction tiles,
64 MiB geometry cache, PNG overlays on, combined and year processing enabled.
The target is not a hard batch-size or RAM ceiling; six related plates are grouped
in the first batch. The drawing has 11 plates and is processed in six batches.

Completed in **2,385.268 s (39 min 45 s)**. Peak working set was
**2,349.64 MiB (2.29 GiB)**; peak private commit was **3,050.70 MiB**.
The resource guard did not fire. Timings are observations on this occupied Windows
machine, not a controlled speed comparison against another version.

All 11 plates exported, with the combined all-year KMZ enabled. Independent checks:

- **12 KMZs, 6 shapefile ZIPs and 7 traceability CSVs** match the preserved prior
  complete export byte-for-byte (25 files; no added, missing or changed files).
- All 18 archives pass ZIP CRC checks, and all 103 external PNGs are valid.
- No temporary DXF/database files or `batch_work` directory remain in the new job.
- Every file in the copied earlier job is unchanged. `CURRENT.json` now identifies
  the new completed export rather than a partial attempt.
- The engine reports its internal output checks passed. This does not close the
  independent missing-component false-negative probe described above.

The result remains **RED** for self-intersecting outlines reported in the source
and requires professional review (2,630 flagged items). Submission suitability is
not assessed. `Working_Year2.zip` is not written: the index has no recognised year-II
colour, and no line on plate 5B was recognised as year-II working. This does not
establish that year-II working is absent from the drawing. The four other working
years, lease boundary and lease pillars are written as shapefile ZIPs. Although
the pipeline records all requested plates as complete, this must not be presented
as every intended mining feature being correctly understood.

### Fresh preflight and cross-batch label checks — completed

Completed in **1,111.509 s (18 min 32 s)**. Peak working set was **1,529.10 MiB**;
peak private commit was **1,946.05 MiB**. All 11 plates and six batches were
processed, producing 37 signature rows for 717 unresolved objects, as before.
The completed export and `CURRENT.json` remained unchanged. No temporary work or
DXF/database files remained after completion.

The final schema /3 evidence contains **159 examples and 85 overviews**: 244
thumbnail/detailed pairs, or **488 PNG files**. Independent checks found:

- No label/title/handle disagreement across the 244 actual render records and
  final metadata. Each overview's drawn letters match its retained examples.
- The original failing case, signature `d592cff6f901`, plate 4A, handle `24FDA8F`,
  is now **D** in the metadata and its actual rendered title. The detailed picture
  was also visually inspected and says `Example D`.
- No duplicated row letters, no style above nine examples or four overviews,
  and no example above the 200,000-vertex picture budget (the largest reaches it).
- Every referenced PNG exists and is valid; every detailed copy is larger than
  its thumbnail. There are **zero unreferenced PNGs** and no picture failures.
- The completed export's review correctly finds this check as matching drawing
  and configuration; it is not borrowing old schema /2 evidence.

For context, the earlier run stored 586 PNGs but referenced only 308 of them
(154 pairs). This run stores 488 and references all of them. That is a measured
change in evidence selection/storage, not a claim of improved geographic or
classification accuracy. Timings were not measured under controlled equal load.

### Cancellation during actual preview rendering

**Passed on the real 1.75 GB drawing.** Cancellation was requested at 586.764 s
while the first preview function was active. The engine observed it 0.509 s later
and the call returned after cleanup **3.367 s** after the request (590.131 s total,
including reading and analysis before the request). Status: `cancelled`.

One picture function returned before the next checkpoint stopped the run. This
verifies cooperative cancellation in the preview stage, not interruption inside
every plotting primitive. Peak working set was **1,457.25 MiB**; peak private
commit was **1,901.49 MiB**. The resource guard did not fire.

No temporary DXF/database files or `batch_work` directory remained. Hash checks
confirm that all files in the completed export, `CURRENT.json` and the preceding
completed preflight stayed unchanged. Source SHA-256, size and modification time
also matched before and after all three runs. Rechecking job-review evidence after
cancellation still selects the matching completed preflight, not the cancelled one.

The detached supervisor completed normally and released its temporary Windows
sleep request. Permanent power settings were not changed.

Evidence is under `inspection/holes_labels_validation_20261207/`, outside Git.
The runner used isolated user data and fresh output folders. Original drawings
are read-only. Its temporary Windows sleep request applies only while validation
runs and did not change permanent power settings. The original main checkout
still has its pre-existing `docs/INTEGRATION_STATUS.md` edit; it was not touched.
Local main remains `646b5e3`. No merge or push was performed.

## Remaining scope limits

- No independent reference labels or survey checkpoints have been supplied;
  geographic and classification accuracy remain unmeasured.
- No supported DWG converter was detected in the earlier Windows check. Real DWG
  conversion remains unverified on this machine.
- Actual Windows 125% and 150% display scaling remains unverified; automated Tk
  layout tests do not substitute for that native check.
- Review decisions scoped by style and plate kind cannot distinguish different
  meanings sharing both. Keep ambiguous objects unresolved.
- Engine completion and byte equality with earlier outputs do not constitute IBM
  approval or a Qualified Person's acceptance.

## Next engineering work

1. Close the P1 whole-component conservation gap above. Do not merge main or call
   geometry verification complete while the missing-component probe passes.
2. Investigate Mitra's two hatch cases using the original path definitions, not
   just their repaired polygons. Record boundary validity, island/nesting rules,
   coarse/fine curve sampling and output rounding separately. Make a small
   reproducible case from the faulty path pattern before changing conversion.
3. Preserve intended islands when the source supports them. For ambiguous invalid
   paths, produce a specific review finding with handle and plate; do not silently
   repair topology and call it source-faithful. Any approved repair must be
   explicit, traceable and independently checked. Keep the missing/moved/added-hole
   corruption tests and legitimate within-tolerance controls passing.
4. Re-run the four real comparisons after any writer change. Expected hash changes
   need a geometric explanation and review; never update a golden reference simply
   to silence a difference. Re-run the large file if the changed path is used there.
   Update engine/evidence identity as appropriate when extraction or analysis
   changes, so old cached checks cannot silently stand in for fresh results.
5. Separately arrange a supported DWG backend and actual Windows scaling checks.
   Obtain independent classification labels and geographic checkpoints before
   reporting accuracy. Review coverage alone is not correctness.
