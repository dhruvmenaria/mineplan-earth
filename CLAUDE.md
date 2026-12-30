# MinePlan Earth project context

Updated 30 December 2026. Check `git log` and `git status` first: later work may have changed what is written here.

## What this is

One Tk desktop app (`app.py`, Python 3.13 in `.venv`), all on branch `main`:

* **Drawings:** CAD drawing to reviewed KML/KMZ. The engine is in `ibm_engine/`, the older tools are under Advanced.
* **Drone survey:** `survey/`. Photo viewer, positioning, drawing and assisted drawing, KML/KMZ/DXF export.
* **Mine planning:** also `survey/`. Heights and volumes, distance checks, year-wise plan, sheets and report, two surveys compared, accuracy check, quantity register, weighbridge check.
* **Folder → plans + KML:** `survey/folderplan.py` starts MinePlan Generator, a separate private program in its own folder with its own Python. It has no licence and this repository is public: copy none of its code here. The tests use a small stand-in; set `MINEPLAN_GENERATOR` to its folder to run the one that uses the real program. The lease line and the suggested pits and dumps are drafts made by `survey/suggest.py`, the suggested roads come from `survey/roads.py`. `survey/barrier.py` adds the 7.5 m barrier to Google Earth files that lack it.

Automatic proposals (M3 in `docs/ORTHOMOSAIC_ROADMAP.md`) are not built.

## What to read

* `docs/USER_GUIDE.md`: what the app does, step by step.
* `docs/TERRAIN_PLAN_20261225.md`: the mine-planning side, the rules it follows and what comes next.
* `docs/TRIAL_BEACH_20261227.md`, `docs/TRIAL_QUARRY_20261227.md`, `docs/TRIAL_GLACIER_20261228.md`: the trials on real public surveys.
* `NEW_PC_SETUP.md`: setting up a PC.
* Before IBM-engine work: `docs/INTEGRATION_STATUS.md`, then `docs/PROJECT_HANDOFF.md`.

The handoff, integration and status documents of early and mid December are history. Folders under `C:/Users/Dhruv/` and the `integration/`, `review/` and `feat/` branches they name are not on this PC. The three bounds defects in `docs/reviews/ibm-v52-windows/REVIEW.md` are fixed (`tests/test_ibm_bounds.py`).

## Testing

* While working, run only the tests for what you changed, once.
* At the end, run the full suite once.
* One run at a time. This PC crashes under load, so split a long run into parts and run them one after another, never side by side. This holds until the owner says the memory was tested or replaced.
* Do not repeat tests that passed unless the code changed since.
* For a bug that is hard to reproduce, or a risky change, check as much as it needs.
* A run that was cut off is not a pass. Say what was not run.

GitHub also runs the full suite on every push to `main` (`.github/workflows/tests.yml`).

## Rules that always hold

* Keep original survey drawings and images unchanged. Preserve source handles and types, honest omissions and review status.
* Coverage is not accuracy, and internal checks are not IBM approval. Accuracy is measured only against independent survey points.
* No API key is required for the deterministic engine.
* Survey image names, positions and hashes stay out of Git (local `inspection/` only). So do large images, private review stores and environments.
* The 1.75 GB drawing export was interrupted while writing the KMZ and has not been completed since. Do not claim it passed, and do not restart it without the owner's word.
