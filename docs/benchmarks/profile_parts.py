"""Per-component memory profile of one export, run alone in a fresh process.

Usage: python profile_parts.py <repo> <dxf> <out> <report.json> [--strict] [--no-overlays] [--single] [--limit-mb N]

Wraps engine functions (without changing them) and attributes the sampled working-set peak to the innermost one
running: base drawing (batch_drawing), every DXF read (base subsets, tiles: file size recorded, so the tile holding a
huge entity is visible), classification, KML writing (KMLWriter.document / write_kmz / streamed writer), overlays,
the read-back checks (validate_kmz, roundtrip, written_output, conservation) and the combined KMZ. Writes per-call
rows and a per-component summary to report.json; prints the summary and the deliverable hashes.
"""
import dataclasses
import json
import os
import sys
import threading
import time
from pathlib import Path

repo, dxf, out, rep = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
opts = sys.argv[5:]
sys.path.insert(0, str(repo))
import ezdxf  # noqa: E402
from ibm_engine import classify, kml, large, pipeline  # noqa: E402
from ibm_engine.checks import output_hashes  # noqa: E402
from ibm_engine.memory import rss_mb  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402

LIMIT = float(opts[opts.index("--limit-mb") + 1]) if "--limit-mb" in opts else 6000
t0 = time.monotonic()
stack, calls = [], []
state = {"peak": 0.0}
lock = threading.Lock()


def sampler():
    while True:
        r = rss_mb() or 0
        with lock:
            state["peak"] = max(state["peak"], r)
            for fr in stack:
                fr["peak"] = max(fr["peak"], r)
        if r > LIMIT:
            print(json.dumps({"guard": "fired", "rss_mb": round(r), "in": [f["label"] for f in stack]}), flush=True)
            rep.write_text(json.dumps({"guard": round(r), "in": [f["label"] for f in stack], "calls": calls}, indent=1))
            os._exit(9)
        time.sleep(0.05)


def wrap(obj, name, label, extra=None):
    fn = getattr(obj, name)

    def w(*a, **k):
        r0 = rss_mb() or 0
        fr = {"label": label, "peak": r0}
        with lock:
            stack.append(fr)
        t = time.monotonic()
        try:
            return fn(*a, **k)
        finally:
            with lock:
                stack.remove(fr)
            row = {"label": label, "start_mb": round(r0), "peak_mb": round(fr["peak"]), "end_mb": round(rss_mb() or 0),
                   "growth_mb": round(fr["peak"] - r0), "seconds": round(time.monotonic() - t, 2)}
            if extra:
                row.update(extra(*a, **k))
            calls.append(row)
    setattr(obj, name, w)


def dxf_kind(path, *a, **k):
    p = str(path)
    size = round(os.path.getsize(p) / 2 ** 20, 2) if os.path.exists(p) else None
    kind = "tile" if "_tile" in p else ("skeleton" if "skeleton" in p else ("base" if "batch" in p else "whole drawing"))
    return {"dxf": kind, "file_mb": size}


wrap(ezdxf, "readfile", "dxf read", dxf_kind)
wrap(large, "batch_drawing", "base drawing (batch_drawing)")
wrap(large, "extract_tiles", "tile extraction (all tiles)")
wrap(classify.Classifier, "classify", "classification")
wrap(pipeline, "overlay_png", "overlay picture")
wrap(pipeline, "validate_kmz", "read-back: validate_kmz")
wrap(pipeline, "roundtrip", "read-back: roundtrip")
wrap(pipeline, "written_output", "read-back: written_output")
wrap(pipeline, "conservation", "check: conservation")
wrap(pipeline, "build_combined", "combined KMZ: build")
if hasattr(pipeline, "write_kmz"):
    wrap(pipeline, "write_kmz", "KML: write_kmz (zip)")
wrap(kml.KMLWriter, "document", "KML: document (text)")
if hasattr(kml.KMLWriter, "write_kmz_stream"):
    wrap(kml.KMLWriter, "write_kmz_stream", "KML: streamed writer")
import ibm_engine.features as F  # noqa: E402
wrap(F.Builder, "plate_tree", "KML: placemark tree")

threading.Thread(target=sampler, daemon=True).start()
kw = {"batched_mode": "auto" if "--auto" in opts else ("single" if "--single" in opts else "batched"), "batched_combined": "--strict" not in opts}
R = pipeline.run(dxf, out, params=dataclasses.replace(DEFAULT, **kw), overlays="--no-overlays" not in opts, log=lambda s: None)
summary = {}
for c in calls:
    key = c["label"] + (f' [{c["dxf"]}]' if "dxf" in c else "")
    s = summary.setdefault(key, {"calls": 0, "max_growth_mb": 0, "max_peak_mb": 0, "seconds": 0.0, "max_file_mb": 0})
    s["calls"] += 1
    s["max_growth_mb"] = max(s["max_growth_mb"], c["growth_mb"])
    s["max_peak_mb"] = max(s["max_peak_mb"], c["peak_mb"])
    s["seconds"] = round(s["seconds"] + c["seconds"], 1)
    s["max_file_mb"] = max(s["max_file_mb"], c.get("file_mb") or 0)
hashes = {k: v for k, v in output_hashes(R["out"]).items() if not k.startswith("batches/")}
res = {"seconds": round(time.monotonic() - t0, 1), "peak_mb": round(state["peak"]), "verdict": R["verdict"],
       "complete": R["statuses"]["files"]["complete"], "summary": summary, "calls": calls, "hashes": hashes, "out": R["out"],
       # every read-back result, for a check-by-check comparison of two runs (deliverable hashes do not cover them)
       "checks": json.loads(json.dumps({"checks8": R.get("checks8"), "written": R.get("written"),
                                        "kmz_checks": {k: v.get("checks") for k, v in R.get("kmz", {}).items()},
                                        "kmz_issues": {k: v.get("issues") for k, v in R.get("kmz", {}).items()},
                                        "combined_checks": (R.get("combined") or {}).get("checks"), "issues": R.get("issues")},
                                       default=str))}
rep.write_text(json.dumps(res, indent=1, default=str))
for k, s in sorted(summary.items(), key=lambda kv: -kv[1]["max_growth_mb"]):
    print(f'{k:42s} calls {s["calls"]:4d}  max growth {s["max_growth_mb"]:6d} MB  max peak {s["max_peak_mb"]:6d} MB  '
          f'{s["seconds"]:8.1f} s' + (f'  largest file {s["max_file_mb"]} MB' if s["max_file_mb"] else ""))
print(json.dumps({k: res[k] for k in ("seconds", "peak_mb", "verdict", "complete")}))
