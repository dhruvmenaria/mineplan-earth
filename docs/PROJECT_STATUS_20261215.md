# Project status and PC migration — 15 December 2026

## Current code

This integration brings the reviewed branch `review/hatch-shared-resolution-20261210` at `f4c0d84` onto main's previous `646b5e3` baseline. That branch includes the earlier cancellable-read, reference-accuracy, pillar/label, guided-UI, provenance, preview, polygon-hole/component and shared-curve fixes. The original feature tip `93859cb` is an ancestor; its code is not discarded.

The application still contains the guided mining-plan workflow and the legacy tools under Advanced. No orthomosaic-processing feature is implemented by this integration. The new-PC instructions and orthomosaic roadmap are documentation; the small `tools/restore_review_rules.py` utility safely reattaches backed-up legacy rules after input paths change.

Read `NEW_PC_SETUP.md` at the repository root. Use the new PC's own Python environment; do not copy `.venv`. The validated Windows/Python 3.13 package profile is `requirements-windows-py313.txt`, with version constraints kept separately from the general requirements.

## Validation evidence and limits

The latest reviewed application code passed **706 tests, 3 skipped** on Windows with the two external Mitra samples enabled, plus 74 focused hatch checks. Four real-drawing exports produced 83 CRC-clean archives. All four disputed Mitra HATCHes passed actual KMZ readback; Mitra changed from RED to YELLOW. Full evidence: [Windows shared-resolution review](HATCH_SHARED_RESOLUTION_WINDOWS_REVIEW_20261210.md).

The 1.75 GB rerun stopped during KMZ writing without a completion record. It was not counted as success; its source hash and copied previous successful output were unchanged. The cause of termination was not established. Large-file output comparison and the following cancellation/cleanup test remain pending. Prior successful large runs are historical evidence, not a completed test of this latest version. Complete that validation on the new PC before asserting large-file release readiness.

Geographic/classification accuracy remains independently unmeasured; no approved golden corpus is supplied. QP review and destination submission assessment remain separate from passing internal checks. Integration for continued development/migration is not IBM approval or a claim of 100% accuracy. The IBM workflow's experimental/provisional status is retained.

Fresh validation of the integrated application on 15 December: **706 passed, 3 skipped in 993.52 seconds** (Tk unraisable warnings treated as errors, both external Mitra samples enabled). The five new migration-helper tests pass separately: **5 passed**. A fresh isolated Python 3.13 environment installed the runtime dependencies, passed import/CLI checks, then matched the pinned profile and opened/closed the actual App successfully. `pip check` found no broken requirements. The skipped cases still require the absent ML242 source, approved golden cases, or opt-in repeated Tk-start stress. Validation logs remain local under `inspection/pc_migration_20261215/`. Production application files match the reviewed candidate; the extra code is the migration helper. This is integration validation, not a rerun of the interrupted 1.75 GB export.

## Preserved local notes and data

The old checkout had an uncommitted update to `docs/INTEGRATION_STATUS.md`. It was backed up verbatim outside Git, with its patch, before integration. It describes draft v3 blind samples: Mitra's requested sample is recorded as 267 objects and updated as 250, but the large-drawing row still has placeholders. This is an unfinished local draft, not a completed independently labelled accuracy benchmark. The full draft is preserved in the private migration package; no placeholder results are promoted to verified facts.

Three ignored legacy review-rule JSON files were found and backed up separately. They are not published in Git. No default per-user IBM decision-store folder was found at the inspected location. Original survey drawings, images, outputs and private configuration must be transferred separately; they are not supplied by cloning the repository.

## Later on 15 December: the new PC and drone-survey M1

The repository was cloned on the new PC; Python 3.13.17 was added beside the installed 3.15 and the tested profile
installed (`pip check` clean). Drone-survey milestone M1 is implemented on branch `feat/survey-m1-viewer`, not merged
or pushed: [SURVEY_M1_20261215.md](SURVEY_M1_20261215.md). It adds the optional `requirements-survey.txt` (rasterio);
the CAD modules are unchanged apart from the shell's second step group and the App's close hook.

**The new PC is not stable under load.** A Windows bugcheck 0x50 occurred during a 4-thread image decode, a full test
run ended in an access violation (not reproducible), and bugchecks 0x0A / 0xFC plus five unexpected restarts are logged
for 13–14 December. Check the hardware (memory first) before trusting long runs on it. The regression suite was
therefore completed in two processes (746 tests: 694 passed, 52 skipped, 0 failed), not one uninterrupted run. The
two Mitra sample DXFs used by 49 optional tests are not on this PC, so those tests skipped here.

**Automatic tests:** `.github/workflows/tests.yml` runs the full suite on a clean Windows machine (Python 3.13, the
pinned profile plus the survey package, a 1920 × 1080 display) for every push to `main` and every pull request. Its
first passing run (16 December, run 49722849284): **709 passed, 52 skipped, 0 failed in one uninterrupted run**. The
first attempt failed two layout tests only because that machine's screen was 1024 × 768.

The 1.75 GB export validation interrupted on the old PC is **still not counted as passed**; it was not rerun, and should
not be until the new PC is stable.

## Next work

1. Finish the latest long-drawing export and interruption/cancellation/cleanup checks on the new PC in an isolated output folder.
2. Pilot the guided workflow using the same reviewed feature store and confirm that saved review decisions affect the next export.
3. Orthomosaic M1 is on branch `feat/survey-m1-viewer` for review; M2 starts only after the owner's go-ahead.
4. Obtain independent survey controls/approved labels and measure actual accuracy. Do not substitute coverage or test counts for it.

The new explicit user request authorises integrating these reviewed changes and pushing main for PC migration. It supersedes earlier instructions to keep the reviewed branches local; it does not remove any unresolved validation limitation.
