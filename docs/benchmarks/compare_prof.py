"""Compare two profile_parts.py reports: deliverables, every check result, and per-component memory / time.
Usage: python compare_prof.py <before.json> <after.json> [label]"""
import json
import sys

a, b = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
label = sys.argv[3] if len(sys.argv) > 3 else ""


def diff(x, y, path="", out=None, limit=8):
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y), key=str):
            if k not in x or k not in y:
                out.append(f"{path}/{k}: only in {'after' if k not in x else 'before'}")
            else:
                diff(x[k], y[k], f"{path}/{k}", out, limit)
    elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for i, (p, q) in enumerate(zip(x, y)):
            diff(p, q, f"{path}[{i}]", out, limit)
    elif x != y:
        out.append(f"{path}: {str(x)[:120]} -> {str(y)[:120]}")
    return out


same_files = a["hashes"] == b["hashes"]
fdiff = sorted(k for k in set(a["hashes"]) | set(b["hashes"]) if a["hashes"].get(k) != b["hashes"].get(k))
cd = diff(a.get("checks"), b.get("checks"))
print(f"== {label}: deliverables identical: {same_files} ({len(a['hashes'])} files)" + ("" if same_files else f"; differ: {fdiff[:10]}"))
print(f"   checks identical: {not cd}" + ("" if not cd else "\n     " + "\n     ".join(cd)))
print(f"   peak {a['peak_mb']} -> {b['peak_mb']} MB, {a['seconds']} -> {b['seconds']} s, verdict {a['verdict']} -> {b['verdict']}")
keys = sorted(set(a["summary"]) | set(b["summary"]), key=lambda k: -max(a["summary"].get(k, {}).get("max_growth_mb", 0),
                                                                        b["summary"].get(k, {}).get("max_growth_mb", 0)))
for k in keys:
    x, y = a["summary"].get(k, {}), b["summary"].get(k, {})
    print(f"   {k:42s} growth {x.get('max_growth_mb', '-'):>5} -> {y.get('max_growth_mb', '-'):>5} MB   "
          f"peak {x.get('max_peak_mb', '-'):>5} -> {y.get('max_peak_mb', '-'):>5}   time {x.get('seconds', '-'):>7} -> {y.get('seconds', '-'):>7} s")
