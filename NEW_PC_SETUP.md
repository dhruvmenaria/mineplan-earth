 
 
 
 
 
 
   # Move MinePlan Earth to another Windows PC

## Install and start

1. Install **64-bit Python 3.13** with pip and Tcl/Tk, and enable **Add Python to PATH**. This is the Python line used for the validated Windows profile. Install Git too, or download the repository ZIP from GitHub and extract it.
2. Clone the repository into a new folder:

   ```powershell
   git clone https://github.com/dhruvmenaria/mineplan-earth.git
   cd mineplan-earth
   py -3.13 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-windows-py313.txt
   ```

   For the optional drone-survey steps (survey image viewer and reviewed KML/KMZ), also install the raster package:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements-survey.txt -c constraints-windows-py313.txt
   ```

   If only a newer Python is installed, the Windows Python install manager can add 3.13 beside it: `py install 3.13`,
   then create the environment with `py -V:3.13 -m venv .venv`.
3. Double-click **Start MinePlan Earth.cmd**. The guided workflow should open; older tools are under **Advanced**. `Setup or Repair.cmd` also installs the general requirements, but the command above reproduces the tested Python 3.13 dependency versions.
4. Try a small DXF before starting a large job. Google Earth Pro is needed to inspect exports there. Reading DWG also needs a separately installed ODA File Converter or supported LibreDWG converter; neither AutoCAD nor an AI key is required for deterministic DXF conversion.

Do not copy `.venv` from the old PC: its paths and binaries are machine-specific. If `python` opens Microsoft Store instead of Python, install/configure Python first; use `py -3.13` in the commands above. Other Python versions can use the general `requirements.txt`, but they are outside this tested Windows/Python 3.13 profile.

16 GB of RAM gives more headroom than the old 8 GB machine; it does not establish a fixed maximum drawing size or guarantee every drawing fits. Retain tiled/batched processing. Do not start by disabling it or enabling strict batching without reading its output omissions.

## Copy your data separately

GitHub contains the application, shipped rule library, tests and documentation. It does **not** contain:

- Your original DXF/DWG survey drawings, drone TIFF/JPEG images, DEMs, point clouds or survey reports.
- Your previously exported job folders and their reports, previews and `CURRENT.json`.
- Private saved review decisions or API keys.
- The old `.venv`, external CAD converters or Google Earth Pro.

Copy original data folders and any wanted output folders using an external drive or your own file transfer. Keep large inputs outside the Git checkout, for example `D:\MinePlanData`. Preserve the original bytes and related sidecar/coordinate files. Selecting files at their new paths is expected; historical absolute paths in old reports do not locate files automatically on the new PC.

For this migration, a separate **private migration ZIP** is prepared on the old PC. Keep it private; it is not committed or uploaded. It holds the saved legacy review JSON files that were found, the previous local status-note draft, and the private orthomosaic assessment/handoff. Large source drawings/images must still be copied separately.

## Restore saved review decisions

There are two different stores. They are not interchangeable.

**Guided IBM workflow:** defaults to `%APPDATA%\MinePlan Earth\ibm_rules\`. Copy the old per-user data folder to the corresponding location on the new PC with the app closed. If `MINEPLAN_USER_DATA` was explicitly configured, copy that directory and configure the new path instead. Do not overwrite an existing new-PC store without comparing/backup. No per-user store was found at the default location during this migration; the private backup records what was actually present.

**Legacy/AI reviewed rules:** live in `review_rules\` inside the old checkout and are ignored by Git. Their filenames depend on the drawing's absolute path. If the drawing moved, merely copying the JSON back will not reattach it. With the app closed, restore one backup against its matching original drawing:

```powershell
.\.venv\Scripts\python.exe tools\restore_review_rules.py `
  "D:\MigrationBackup\review_rules\one-saved-file.json" `
  "D:\MinePlanData\the-matching-drawing.dxf"
```

The helper compares the drawing's SHA-256 to the saved source identity and writes the correct new-path rule file. A changed or wrong drawing is refused. Conflicting destination rules are refused, and an identical repeated restore does nothing. Keep the backup until you have opened and checked the drawing. It does not translate legacy rules into the separate guided workflow's decision store.

Reconfigure any optional AI API keys locally on the new PC. Do not put them in Git or send them in chat. Copy separately saved mapping/control files if you use them; validate the drawing's source CRS and coordinate evidence again rather than blindly choosing the last CRS used on the old PC.

## Validate and continue development

Start with [the current project status](docs/PROJECT_STATUS_20261215.md), then [the orthomosaic roadmap](docs/ORTHOMOSAIC_ROADMAP.md). Historical reports remain as evidence and may describe older holds that later fixes resolved.

For development checks:

```powershell
.\.venv\Scripts\python.exe -m pip install pytest -c constraints-windows-py313.txt
.\.venv\Scripts\python.exe -m pytest tests -q -rs
```

Some real-hatch tests use optional external DXF fixtures; approved reference cases and a separate ML242 drawing are not in Git. On a new PC their absence causes documented skips, not proof those real cases were rerun. Never commit real survey drawings to make tests stop skipping.

The latest 1.75 GB export validation was interrupted during KMZ writing. Complete a fresh isolated run and its output/cancellation/cleanup checks on the new PC before calling that version fully large-file validated. The historical successful large runs and the interruption are both documented. Geographic/classification accuracy remains independently unmeasured and professional review is still required.

Tell Claude Code: **Read `CLAUDE.md`, `docs/PROJECT_STATUS_20261215.md` and `docs/ORTHOMOSAIC_ROADMAP.md`. Verify Git state. The orthomosaic feature is planned, not implemented; start its M1 viewer/coordinate/export milestone on a separate branch. Do not merge or push without my instruction.**
