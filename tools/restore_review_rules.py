"""Reattach a backed-up legacy review file to an unchanged drawing at a new path.

Run with the app closed. Refuses changed drawings and conflicting destination rules.
IBM guided-workflow decisions live in the separate per-user store; see NEW_PC_SETUP.md.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_rules


def restore(backup, drawing, directory=None):
    drawing = Path(drawing).expanduser().resolve(strict=True)
    document = json.loads(Path(backup).read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict) or document.get("schema_version") != review_rules.SCHEMA_VERSION:
        raise ValueError("Unsupported review-rule backup format.")
    digest = document.get("source_sha256")
    rules = document.get("rules")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise ValueError("The backup has no valid source SHA-256.")
    if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
        raise ValueError("The backup's rules must be a list of objects.")
    actual = review_rules.source_digest(drawing)
    if actual != digest.lower():
        raise ValueError("Drawing contents do not match the reviewed source; no rules were restored.")
    expected = {"schema_version": review_rules.SCHEMA_VERSION, "source_path": str(drawing),
                "source_sha256": actual, "rules": rules}
    target = review_rules.rule_path(drawing, directory)
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as exc:
            raise ValueError("Destination rules already exist and cannot be verified; left unchanged.") from exc
        if existing == expected:
            return target, False
        raise FileExistsError("Destination review rules already exist and differ; left unchanged.")
    result = review_rules.save_rules(drawing, rules, directory, source_sha256=actual)
    return result, True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", help="One backed-up review_rules JSON file")
    parser.add_argument("drawing", help="The matching original drawing on this PC")
    parser.add_argument("--directory", help="Override the destination review_rules folder")
    args = parser.parse_args()
    try:
        path, changed = restore(args.backup, args.drawing, args.directory)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Not restored: {exc}\n")
    print(("Restored: " if changed else "Already restored: ") + str(path))


if __name__ == "__main__":
    main()
