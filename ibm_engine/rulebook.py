"""Guide 8.2: the rule library only grows. Unknown signatures are never guessed — they are listed
in new_signatures.json; a person decides each one once and the decision is saved with date and name."""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

SIG_KEYS = ("type", "layer", "aci", "true_color", "lt_class", "pattern", "block")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save(rules, path):
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rules, fh, ensure_ascii=False, indent=1)
    tmp.replace(path)


def add_decision(rules, signature, feature, by, date=None, note="", scope="drawing", source_sha256=None, plate_kinds=None):
    """scope 'drawing' (default): applies only to the drawing with this SHA-256.
    scope 'template': applies to every drawing converted with this rule library — use only when the
    signature means the same thing in all drawings of this drafting template.
    plate_kinds: limit the decision to plates of these kinds (None = all). Two decisions for one signature and scope
    conflict only when their plate kinds overlap; decisions limited to different kinds are both kept (the classifier
    applies the first one in order whose scope and plate kinds fit a plate)."""
    if feature not in rules["features"]:
        raise ValueError(f'"{feature}" is not a feature key of this rule library. Keys: {", ".join(sorted(rules["features"]))}')
    if not by.strip():
        raise ValueError("Write who decided (name) — every rule keeps date and person.")
    if scope not in ("drawing", "template"):
        raise ValueError("scope must be 'drawing' or 'template'")
    if scope == "drawing" and not source_sha256:
        raise ValueError("A drawing-scope decision needs the drawing's SHA-256 (new_signatures.json carries it).")
    sig = {k: signature.get(k) for k in SIG_KEYS}
    kinds = set(plate_kinds) if plate_kinds else None          # None = every plate kind
    rules.setdefault("decisions", [])
    for d in rules["decisions"]:
        same_scope = d.get("scope", "template") == scope and (scope == "template" or d.get("source_sha256") == source_sha256)
        if d.get("signature") != sig or not same_scope:
            continue
        theirs = set(d["plate_kinds"]) if d.get("plate_kinds") else None
        if kinds is not None and theirs is not None and not kinds & theirs:
            continue                    # limited to other plate kinds: both apply, each on its own kinds
        if d["feature"] == feature:
            if theirs is None or (kinds is not None and kinds <= theirs):
                return False            # already decided this way on these plate kinds
            continue                    # the same meaning on more plate kinds: not a conflict
        where = "all plate kinds" if theirs is None else "plate kinds " + ", ".join(sorted(theirs))
        raise ValueError(f'This signature is already decided as {d["feature"]} on {where} by {d.get("by")} on {d.get("date")} '
                         f'(scope {scope}). Remove that rule first, or limit this decision to other plate kinds.')
    rules["decisions"].append({"signature": sig, "feature": feature, "by": by.strip(), "date": date or _dt.date.today().isoformat(),
                               "scope": scope, "source_sha256": source_sha256 if scope == "drawing" else None,
                               "plate_kinds": sorted(plate_kinds) if plate_kinds else None, "note": note})
    try:
        rules["version"] = int(str(rules.get("version", 1)).split(".")[0]) + 1
    except ValueError:
        rules["version"] = 2
    return True


def add_from_file(rules_path, new_signatures_path, by, date=None, scope="drawing"):
    """Apply every entry of new_signatures.json whose 'feature' was filled in. Returns (added, skipped).
    A row may set its own "scope" ("drawing" / "template") and "plate_kinds"."""
    rules = load(rules_path)
    rows = load(new_signatures_path)
    added = skipped = 0
    for r in rows:
        f = (r.get("feature") or "").strip()
        if not f:
            skipped += 1
            continue
        note = r.get("note", "")
        if add_decision(rules, r, f, by, date, "" if note.startswith("fill") else note, scope=r.get("scope") or scope,
                        source_sha256=r.get("source_sha256"), plate_kinds=r.get("plate_kinds")):
            added += 1
    save(rules, rules_path)
    return added, skipped
