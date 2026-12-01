# Integration status on 1 December 2026

The legacy application code on main has not been replaced or merged with the IBM engine. Its baseline remains 2fa8634. New local handoff documents are present in that folder.

The sibling worktree mineplan-earth-ibm-integration contains the reviewed v5.2 package on integration/ibm-v52-20261201. The branch imports the new engine, its UI/CLI entry points and dependencies, preserves the legacy files, and includes this handoff plus independent review evidence.

Validation after importing into the worktree: 225 passed, 2 skipped in 114.54 seconds. Windows memory tests ran; skips need the exact ML242 regression drawing and an approved golden corpus. The CLI help smoke check passed. The portable independent reproducer was run against this worktree and still demonstrates all three known bounds defects. Existing suite success does not cover those defects.

No geometry fixes or within-plate conversion changes have been made in this handoff task. No full 1.75 GB export has been attempted. No remote push, main merge or deployment has occurred.

Next: open this integration worktree in Claude Code, read PROJECT_HANDOFF.md and reviews/ibm-v52-windows/REVIEW.md, add failing regression tests for the three geometry defects, fix them, then implement bounded within-plate processing. Review and merge into main after the documented checks. Keep source metadata distinct from any compact internal storage.

Use git log -1 and git status in the integration folder to identify the current commit and any changes after this snapshot.
