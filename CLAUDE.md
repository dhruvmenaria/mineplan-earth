# MinePlan Earth integration context

Read `docs/PROJECT_HANDOFF.md` and `docs/reviews/ibm-v52-windows/REVIEW.md` before changing the IBM engine. The former recovers the project history and next steps; the latter records the independent Windows evidence.

This worktree is on `integration/ibm-v52-20261201`, prepared from legacy main plus the reviewed v5.2 package (engine 1.4.0). Check current Git state; do not assume later fixes are already present. The old main worktree remains separate.

Immediate work: reproduce and fix tilted-ellipse bounds, full 3D INSERT bounds, and propagation of unmeasured block-child bounds. Preserve streaming indexing and legacy behavior. Then implement bounded within-plate conversion with frozen calibration and complete classification context.

See `docs/reviews/ibm-v52-windows/reproduce_bounds.py` and the recorded fixtures/results. No AI key is required for the deterministic engine. Preserve original survey drawings, source handles/types, honest omissions and review states. Coverage is not accuracy; internal checks are not IBM approval.
