"""Assist scorecard: how closely Assist reproduces outlines the reviewer drew by hand.

A reference outline is a polygon drawn by hand and marked as a reference (store.Project.set_reference). For each
ACCEPTED reference the scorecard asks Assist for a proposal the way a reviewer would: a box around the reference with a
margin, and one click at the reference's most interior point (pole of inaccessibility). It never stores these
proposals in the project. It then compares the proposal with the reference:

* overlap: IoU (intersection / union), precision (share of the proposal inside the reference) and recall (share of
  the reference covered);
* boundary distance: distances between the two outlines (holes included), sampled about every image pixel along both
  — mean, 95th percentile and maximum (Hausdorff, approximate) — in image pixels, and in metres when the image is
  positioned (metres per pixel measured at the reference with the project's positioning);
* a failure (Assist refused, or found nothing) counts as IoU 0 and is listed with its reason.

What the numbers mean: agreement with the reviewer's own outlines in this project, with one automatic click. They are
not accuracy against ground truth, say nothing about what the material is, and a handful of references is a small
sample (the counts are always shown). Compare runs (methods, settings) on the same references.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from pathlib import Path

import numpy as np

FORMAT = "mineplan-assist-scorecard-1"
MARGIN_FRAC = 0.25            # box margin around a reference: this share of its larger side …
MARGIN_MIN_PX = 16            # … but at least this many pixels
MAX_SAMPLES = 4000            # boundary samples per outline (spacing grows for very long outlines)
GOOD_IOU = 0.8


def task_for(ref, width, height):
    """(box, seed) Assist is asked with for a reference polygon (pixel coordinates)."""
    from shapely.ops import polylabel
    g = ref.geometry()
    x0, y0, x1, y1 = g.bounds
    m = max(MARGIN_MIN_PX, MARGIN_FRAC * max(x1 - x0, y1 - y0))
    box = [max(0.0, x0 - m), max(0.0, y0 - m), min(float(width), x1 + m), min(float(height), y1 + m)]
    try:
        p = polylabel(g, tolerance=0.5)
        if not g.contains(p):
            p = g.representative_point()
    except Exception:
        p = g.representative_point()
    return [round(v, 2) for v in box], [round(p.x, 2), round(p.y, 2)]


def _samples(geom):
    """Points about every pixel along all rings of a polygon (at most MAX_SAMPLES)."""
    import shapely
    rings = [r for g in getattr(geom, "geoms", [geom]) for r in (g.exterior, *g.interiors)]
    total = sum(r.length for r in rings) or 1.0
    step = max(1.0, total / MAX_SAMPLES)
    pts = []
    for r in rings:
        n = max(4, int(math.ceil(r.length / step)))
        d = np.linspace(0, r.length, n, endpoint=False)
        pts.append(shapely.line_interpolate_point(r, d))
    return np.concatenate(pts)


def compare(ref_geom, prop_geom):
    """Overlap and boundary-distance figures (pixels) of a proposal against a reference polygon."""
    import shapely
    inter = ref_geom.intersection(prop_geom).area
    union = ref_geom.union(prop_geom).area
    a = shapely.distance(_samples(prop_geom), ref_geom.boundary)
    b = shapely.distance(_samples(ref_geom), prop_geom.boundary)
    d = np.concatenate([a, b])
    return {"iou": inter / union if union else 0.0, "precision": inter / prop_geom.area if prop_geom.area else 0.0,
            "recall": inter / ref_geom.area if ref_geom.area else 0.0,
            "boundary_mean_px": float(d.mean()), "boundary_p95_px": float(np.percentile(d, 95)),
            "boundary_max_px": float(max(a.max(), b.max())), "area_ratio": prop_geom.area / ref_geom.area}


def metres_per_pixel(georef, geom):
    """Ground metres of one image pixel at the geometry's centre (mean of the two image axes), or None."""
    if georef is None:
        return None
    from shapely.geometry import LineString
    c = geom.centroid
    try:
        mx = georef.measure(LineString([(c.x - 50, c.y), (c.x + 50, c.y)]))["length_m"] / 100.0
        my = georef.measure(LineString([(c.x, c.y - 50), (c.x, c.y + 50)]))["length_m"] / 100.0
        return (mx + my) / 2.0
    except Exception:
        return None


def run(info, pyramid, references, georef=None, params=None, label="", cancel=None, progress=None, proposer=None):
    """Score Assist on every accepted reference. Returns the run record (see summary()). Draft or rejected
    references are listed as skipped. cancel() raises to stop; progress(fraction, text)."""
    from shapely.geometry import Polygon
    from survey import assist
    propose = proposer or assist.propose
    params = dict(params or {})
    t0 = time.perf_counter()
    rows = []
    todo = [r for r in references if r.status == "accepted"]
    for r in references:
        if r.status != "accepted":
            rows.append({"uid": r.uid, "name": r.name, "category": r.category or "(none)", "status": "skipped",
                         "reason": f"reference is {r.status}: accept it to count it"})
    for i, ref in enumerate(todo):
        if cancel is not None:
            cancel()
        if progress is not None:
            progress(i / max(1, len(todo)), f"Scorecard: reference {i + 1} of {len(todo)}")
        geom = ref.geometry()
        box, seed = task_for(ref, info.width, info.height)
        row = {"uid": ref.uid, "name": ref.name, "category": ref.category or "(none)", "box": box, "seed": seed,
               "ref_area_px": round(geom.area, 2)}
        t1 = time.perf_counter()
        try:
            rec = propose(info, pyramid, tuple(box), seeds=[tuple(seed)], params=params)
            pg = Polygon(rec["outer"], rec["holes"] or None)
            if not pg.is_valid:
                pg = pg.buffer(0)
            row.update({k: round(v, 4) for k, v in compare(geom, pg).items()})
            row.update(status="ok", method=rec["method"], method_version=rec["method_version"],
                       outer=rec["outer"], holes=rec["holes"], vertices=rec["metrics"]["vertices"],
                       pixels_from=rec["metrics"]["pixels_from"], notes=rec["metrics"].get("notes", []))
        except assist.AssistError as exc:
            row.update(status="failed", reason=str(exc), iou=0.0, precision=0.0, recall=0.0)
        except Exception as exc:                 # an image read problem: counted as a failure, named
            row.update(status="failed", reason=f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}", iou=0.0,
                       precision=0.0, recall=0.0)
        row["seconds"] = round(time.perf_counter() - t1, 2)
        mpp = metres_per_pixel(georef, geom)
        if mpp:
            row["m_per_px"] = round(mpp, 5)
            for k in ("boundary_mean", "boundary_p95", "boundary_max"):
                if f"{k}_px" in row:
                    row[f"{k}_m"] = round(row[f"{k}_px"] * mpp, 3)
        rows.append(row)
    if progress is not None:
        progress(1.0, "Scorecard: done")
    shown = {k: v for k, v in params.items() if k in ("method", "tolerance", "lightness_weight")}
    m = params.get("method") or assist.METHOD
    method = next((r["method"] + " v" + r["method_version"] for r in rows if r.get("method")),
                  f"{m} v{assist.METHOD_VERSIONS.get(m, '?')}")
    out = {"format": FORMAT, "id": uuid.uuid4().hex[:12], "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "label": label, "method": method, "params": shown, "source_fingerprint": info.fingerprint,
           "pixels_from": getattr(info, "pixel_source", "original"), "rows": rows,
           "seconds": round(time.perf_counter() - t0, 1)}
    out["summary"] = summary(rows)
    return out


def summary(rows):
    """Per category and overall: counted references, failures, mean/median IoU, share with IoU ≥ GOOD_IOU, median
    boundary p95 (px, and m when known)."""
    groups = {}
    for r in rows:
        if r["status"] == "skipped":
            continue
        groups.setdefault(r["category"], []).append(r)
    out = {c: _agg(rs) for c, rs in sorted(groups.items())}
    out["overall"] = _agg([r for rs in groups.values() for r in rs])
    out["skipped"] = sum(r["status"] == "skipped" for r in rows)
    return out


def _agg(rs):
    if not rs:
        return {"n": 0, "failed": 0}
    iou = np.array([r.get("iou", 0.0) for r in rs])
    ok = [r for r in rs if r["status"] == "ok"]
    out = {"n": len(rs), "failed": len(rs) - len(ok), "iou_mean": round(float(iou.mean()), 3),
           "iou_median": round(float(np.median(iou)), 3), "good_share": round(float((iou >= GOOD_IOU).mean()), 3)}
    if ok:
        out["boundary_p95_px_median"] = round(float(np.median([r["boundary_p95_px"] for r in ok])), 2)
        ms = [r["boundary_p95_m"] for r in ok if "boundary_p95_m" in r]
        if len(ms) == len(ok):
            out["boundary_p95_m_median"] = round(float(np.median(ms)), 3)
    return out


def write_report(run_rec, folder):
    """scorecard_<time>_<id>.json (everything) and .csv (one row per reference) in `folder`. Returns the paths."""
    import csv
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"scorecard_{run_rec['created'].replace(':', '').replace('-', '')}_{run_rec['id']}"
    jp, cp = folder / f"{stem}.json", folder / f"{stem}.csv"
    tmp = jp.with_suffix(".json.partial")
    tmp.write_text(json.dumps(run_rec, indent=1), encoding="utf-8")
    tmp.replace(jp)
    cols = ["name", "category", "status", "iou", "precision", "recall", "boundary_mean_px", "boundary_p95_px",
            "boundary_max_px", "boundary_p95_m", "area_ratio", "vertices", "seconds", "reason", "uid"]
    tmp = cp.with_suffix(".csv.partial")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in run_rec["rows"]:
            w.writerow(r)
    tmp.replace(cp)
    return jp, cp


def headline(run_rec):
    """One line for the run: method, counts and the overall figures."""
    o = run_rec["summary"]["overall"]
    if not o.get("n"):
        return f"{run_rec['method']}: no accepted reference outlines to score."
    p95 = (f", median boundary p95 {o['boundary_p95_m_median']:.2f} m" if "boundary_p95_m_median" in o else
           f", median boundary p95 {o['boundary_p95_px_median']:.1f} px" if "boundary_p95_px_median" in o else "")
    return (f"{run_rec['method']} {_params_text(run_rec['params'])}: {o['n']} reference(s), {o['failed']} failed; "
            f"mean IoU {o['iou_mean']:.2f} (median {o['iou_median']:.2f}), {o['good_share'] * 100:.0f} % at IoU ≥ "
            f"{GOOD_IOU}{p95}")


def _params_text(p):
    bits = []
    if "tolerance" in p:
        bits.append(f"similarity {p['tolerance']:g}")
    if p.get("lightness_weight") not in (None, 1.0):
        bits.append("shadow-tolerant")
    return f"({', '.join(bits)})" if bits else ""
