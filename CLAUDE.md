# MinePlan Earth project context

## Current entry point — PC migration, 15 December 2026

Read `NEW_PC_SETUP.md` and `docs/PROJECT_STATUS_20261215.md` first. The reviewed guided-workflow and geometry fixes are being integrated for the user's new PC; inspect current Git refs rather than relying on the historical folder/branch descriptions below. `docs/ORTHOMOSAIC_ROADMAP.md` describes the drone-survey workflow; its M1 (viewer, positioning, reviewed KML/KMZ) is implemented in `survey/` on branch `feat/survey-m1-viewer` (see `docs/SURVEY_M1_20261215.md`), not merged; M2+ is not implemented. Survey image file names, positions and hashes stay out of Git (local `inspection/` only). Large survey images, private review stores and environments are not in Git. The latest long-drawing validation remains incomplete after an interrupted run; do not claim it passed.

The sections below preserve older recovery context and may describe a state superseded by the current status document. Keep source data unchanged and treat coverage separately from independently measured accuracy.

Read `docs/PROJECT_HANDOFF.md` and `docs/INTEGRATION_STATUS.md` before IBM-engine work. They recover the deleted Claude conversation, project history, verified results, known defects and next steps as of 1 December 2026. Check current Git state because later changes may supersede that snapshot.

The original working folder is:
`C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/work/mineplan-earth`

The prepared IBM integration worktree is:
`C:/Users/Dhruv/Documents/Codex/2026-10-13/ju/work/mineplan-earth-ibm-integration`
Branch: `integration/ibm-v52-20261201`.

If this checkout has no `ibm_engine/`, it is the old application: continue IBM work in the integration folder rather than replacing this folder from a ZIP. Do not check out a branch already held by another worktree. If the engine has since been merged, inspect its current fixes and continue from that state.

In the integration folder, read `docs/reviews/ibm-v52-windows/REVIEW.md` and run `reproduce_bounds.py` there. Immediate baseline issues: tilted-ellipse bounds, full 3D INSERT bounds and propagation of unmeasured block-child bounds. Preserve the successful streaming indexer and legacy behavior; then implement bounded within-plate processing with frozen calibration and classification context.

Keep original survey drawings unchanged. Preserve source handles/types, honest omissions and review status. Coverage is not accuracy, and internal checks are not IBM approval. No API key is required for the deterministic engine.
