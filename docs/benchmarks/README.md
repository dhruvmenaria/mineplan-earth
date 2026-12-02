# Memory benchmarks

`profile_parts.py` runs one export in a fresh process and attributes the sampled working-set peak to the engine
component running at that moment: base drawing, every DXF read (base subsets, tiles, with file sizes), classification,
placemark tree, KML writing, overlays, read-back checks and the combined KMZ. It wraps engine functions without
changing them. It also records the deliverable hashes and every check result, so two runs can be compared file by
file and check by check (`compare_prof.py`).

```powershell
$env:PYTHONIOENCODING = "utf-8"
.\.venv\Scripts\python.exe docs\benchmarks\profile_parts.py . "C:\path\drawing.dxf" out_dir report.json --auto
.\.venv\Scripts\python.exe docs\benchmarks\compare_prof.py before.json after.json "label"
```

Options: `--auto` (default configuration: batched above 150 MB), `--single`, `--strict`, `--no-overlays`,
`--limit-mb N` (stop the run above N MB working set). Run one benchmark at a time, without the test suite: the figures
are per process, but timings and the system's free memory are not.
