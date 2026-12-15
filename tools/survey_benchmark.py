"""Measure the drone-survey viewer on a real image, the way the app uses it (read-only).

    .venv\\Scripts\\python.exe tools\\survey_benchmark.py IMAGE --cache DIR [--build] [--cancel-after SECONDS]
                                                       [--view 1100x560] [--out result.json]

Stages, each with elapsed time and sampled process memory (working set and commit charge, via ibm_engine.memory):
1. inspection (no pixel data);
2. optionally a display-overview build into DIR (--cancel-after first starts one, cancels it after the given seconds,
   and records how long stopping took and whether the unfinished folder was removed);
3. a sequence of map views through the same TileWorker the app uses: fit, ×2 reduced, native centre, pan right, pan
   down, magnified, back to fit (warm). For each: tiles, time until all arrived, status counts, pixel source.

Nothing is written beside the image. Results are measurements on this PC at this time, not capacity guarantees.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ibm_engine import memory  # noqa: E402
from survey import pyramid, raster, tiles  # noqa: E402


class _Stop(Exception):
    pass


def _views(info, pyr, vw, vh, gdal_mb, tile_mb, timeout):
    w = tiles.TileWorker(info, pyr, session_id=1, gdal_cache_mb=gdal_mb, tile_cache_mb=tile_mb)
    fz = tiles.fit_zoom(info.width, info.height, vw, vh)
    cx, cy = info.width / 2, info.height / 2
    plan = [("fit (cold)", fz, cx, cy), ("reduced x2", -1, cx, cy), ("native centre", 0, cx, cy),
            ("native pan right 600 px", 0, cx + 600, cy), ("native pan down 400 px", 0, cx + 600, cy + 400),
            ("magnified x2", 1, cx + 600, cy + 400), ("fit (warm)", fz, cx, cy)]
    out = []
    try:
        for name, z, x, y in plan:
            ox, oy = x - vw / 2 * 2.0 ** -z, y - vh / 2 * 2.0 ** -z
            keys = [(z,) + k for k in tiles.visible_tiles(z, ox, oy, vw, vh, info.width, info.height)]
            r0 = dict(w.stats)
            t0 = time.perf_counter()
            with memory.Sampler(0.05) as s:
                w.want(keys)
                got, status, sources = set(), {}, {}
                while len(got) < len(keys) and time.perf_counter() - t0 < timeout:
                    try:
                        _sid, res = w.results.get(timeout=0.1)
                    except Exception:
                        continue
                    if res.key in keys and res.key not in got:
                        got.add(res.key)
                        status[res.status] = status.get(res.status, 0) + 1
                        sources[res.source or res.status] = sources.get(res.source or res.status, 0) + 1
            out.append({"view": name, "zoom": z, "tiles": len(keys), "received": len(got),
                        "seconds": round(time.perf_counter() - t0, 3), "status": status, "sources": sources,
                        "reads": w.stats["reads"] - r0["reads"], "cache_hits": w.stats["hits"] - r0["hits"],
                        "peak_ws_mb": s.peak_mb and round(s.peak_mb), "peak_commit_mb": s.private_peak_mb and round(s.private_peak_mb)})
            print(json.dumps(out[-1]), flush=True)
    finally:
        w.stop()
    return out, {"tile_cache_mb": tile_mb, "gdal_cache_mb": gdal_mb, "max_read_ms": round(w.stats["max_read_ms"]),
                 "errors": w.stats["errors"], "retried": w.stats["retried"], "cache_bytes_at_end": w.cache_bytes}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("image")
    ap.add_argument("--cache", required=True, help="display-overview cache folder (not beside the image)")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--cancel-after", type=float, default=None)
    ap.add_argument("--view", default="1100x560")
    ap.add_argument("--gdal-cache-mb", type=int, default=None)
    ap.add_argument("--tile-cache-mb", type=int, default=192)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    vw, vh = (int(v) for v in a.view.lower().split("x"))
    gdal_mb = a.gdal_cache_mb or raster.default_cache_mb()
    rec = {"image": str(Path(a.image).resolve()), "pc": {"physical_memory_mb": round(raster.physical_memory_mb() or 0),
                                                         "cpus": os.cpu_count()}, "view_px": [vw, vh]}
    t0 = time.perf_counter()
    with memory.Sampler(0.05) as s:
        info = raster.inspect(a.image)
    rec["inspect"] = {"seconds": round(time.perf_counter() - t0, 3), "peak_ws_mb": s.peak_mb and round(s.peak_mb),
                      "summary": dict(info.summary_rows())}
    print(json.dumps(rec["inspect"]["summary"], ensure_ascii=False), flush=True)
    pyr = pyramid.Pyramid.find(a.cache, info)
    if a.cancel_after is not None and pyramid.needs_overviews(info):
        flag = threading.Event()
        stopped = {}

        def cancel():
            if flag.is_set():
                raise _Stop()
        tm = threading.Timer(a.cancel_after, lambda: (stopped.setdefault("asked", time.perf_counter()), flag.set()))
        tm.start()
        t0 = time.perf_counter()
        prog = {"f": 0.0}
        with memory.Sampler(0.1) as s:
            try:
                pyramid.build(info, Path(a.cache) / "_cancel_test", cancel=cancel, gdal_cache_mb=gdal_mb,
                              progress=lambda f, _t: prog.__setitem__("f", f))
                rec["cancel_test"] = {"note": "finished before the cancel time"}
            except _Stop:
                end = time.perf_counter()
                left = list((Path(a.cache) / "_cancel_test").glob("*"))
                rec["cancel_test"] = {"cancel_after_s": a.cancel_after, "rows_done_fraction": round(prog["f"], 4),
                                      "stop_latency_s": round(end - stopped["asked"], 3), "left_behind": [str(p) for p in left],
                                      "peak_ws_mb": s.peak_mb and round(s.peak_mb)}
        tm.cancel()
        print(json.dumps({"cancel_test": rec["cancel_test"]}), flush=True)
    if a.build and pyramid.needs_overviews(info) and pyr is None:
        t0 = time.perf_counter()
        with memory.Sampler(0.1) as s:
            pyr = pyramid.build(info, a.cache, gdal_cache_mb=gdal_mb, log=lambda t: print(t, flush=True))
        rec["build"] = {"seconds": round(time.perf_counter() - t0, 1), "peak_ws_mb": s.peak_mb and round(s.peak_mb),
                        "peak_commit_mb": s.private_peak_mb and round(s.private_peak_mb),
                        "disk_mb": round(pyr.disk_bytes() / 2 ** 20, 1), "levels": [l["factor"] for l in pyr.levels],
                        "unreadable_rows": pyr.bad_rows, "transient_read_failures": pyr.manifest["transient_read_failures"],
                        "settings": pyr.manifest["settings"]}
        print(json.dumps({"build": rec["build"]}), flush=True)
    elif pyr is not None:
        rec["build"] = {"reused": str(pyr.folder), "seconds_when_built": pyr.manifest["seconds"],
                        "disk_mb": round(pyr.disk_bytes() / 2 ** 20, 1), "unreadable_rows": pyr.bad_rows,
                        "transient_read_failures": pyr.manifest["transient_read_failures"]}
    rec["views"], rec["worker"] = _views(info, pyr, vw, vh, gdal_mb, a.tile_cache_mb, a.timeout)
    rec["process_peak_ws_mb"] = memory.peak_mb() and round(memory.peak_mb())
    rec["process_peak_commit_mb"] = memory.peak_private_mb() and round(memory.peak_private_mb())
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"worker": rec["worker"], "process_peak_ws_mb": rec["process_peak_ws_mb"]}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
