"""Deterministic DXF -> KMZ + shapefile pipeline (guide steps 1-15). No AI, no network.

    from ibm_engine.pipeline import run
    R = run("plan.dxf", "out_dir")             # mapping / rules / params optional

Same input + same rule library + same parameters -> byte-identical outputs.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import secrets
import shutil
import time
import traceback
from pathlib import Path

from shapely.geometry import Point, Polygon

from . import ENGINE_VERSION
from .checks import area_check, conservation, output_hashes, pillar_check, profile_checks, projection_check, roundtrip, written_output
from .classify import Classifier
from .combined import _to_ref, build_combined
from .features import Builder, placemark_index, walk
from .kml import KMLWriter, overlay_png, validate_kmz
from .params import DEFAULT, Params
from .report import build_report, collect_issues, verdict, write_decisions_json, write_dwg_corrections, write_traceability
from .shp import build_shp, check_shp, ll_poly, shp_preview
from .source import Drawing, EngineError, GeorefNeeded
from .util import ROMAN, poly_area_ha, polygons_of

RULES_DIR = Path(__file__).resolve().parent / "rules"


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_") or "PLATE"


def load_rules(path=None):
    p = Path(path) if path else RULES_DIR / "default_template.json"
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def load_mapping(path):
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def analyse(dxf, mapping=None, rules=None, params=DEFAULT, log=print, cancel=None):
    """Steps 1-9 only (used by preflight and the GUI preview). cancel: callable that raises when the user cancels."""
    rules = rules if isinstance(rules, dict) else load_rules(rules)
    mapping = mapping if isinstance(mapping, (dict, type(None))) else load_mapping(mapping)
    t0 = time.time()
    steps = []

    def timed(msg):
        if msg.startswith("Step"):
            steps.append([msg[:60], round(time.time() - t0, 2)])
        log(msg)
    D = Drawing(dxf, rules, mapping, params, timed)
    D.cancel_cb = cancel
    D.t_start, D.step_times = t0, steps
    D.prepare()
    C = Classifier(D, params)
    try:
        C.run(timed)
    except BaseException:
        C.close()                                    # plate stores opened before the failure / cancellation
        raise
    return D, C


JOBS = "jobs"
INCOMPLETE_DIR = "output_INCOMPLETE"
CURRENT = "CURRENT.json"
LATEST = "LATEST_ATTEMPT.json"


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def config_hash(rules, mapping, params):
    """Everything besides the drawing that decides the output: rule library, mapping file, parameters, engine."""
    blob = json.dumps({"rules": rules, "mapping": mapping, "params": params.as_dict(), "engine": ENGINE_VERSION},
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _atomic_json(path, data):
    """Write JSON so that a reader sees either the old or the new file, never a partial one."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False, default=str)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class JobFailed(EngineError):
    pass


def run(dxf, out_dir, mapping=None, rules=None, params=DEFAULT, log=print, overlays=True, cancel=None, job_id=None, request=None):
    """One run = one job directory <out>/jobs/<job_id>/ (never reused, never deleted by the tool).

    The job writes into jobs/<id>/staging. Only after every plate, check and report has finished is staging
    renamed to jobs/<id>/output, job.json set to 'succeeded' and <out>/CURRENT.json (atomic replace) pointed
    at it. A failed, cancelled or unpublishable run gets status failed / cancelled / publication_failed in its
    job.json, keeps its partial files under partial_output_DO_NOT_USE/ and never changes CURRENT.json, so the
    last successful result stays the current one. <out>/LATEST_ATTEMPT.json always names the newest attempt.
    Files in <out> that the tool did not create are never touched.
    request: what the caller started the job with (the drawing it chose, rule library, mapping, options), kept in
    job.json so the job can be rebuilt with the same input and settings; it does not change the outputs."""
    t0 = time.time()
    root = Path(out_dir)
    (root / JOBS).mkdir(parents=True, exist_ok=True)
    rules = rules if isinstance(rules, dict) else load_rules(rules)
    mapping = mapping if isinstance(mapping, (dict, type(None))) else load_mapping(mapping)
    src_sha = _sha256_file(dxf) if Path(dxf).is_file() else None
    cfg = config_hash(rules, mapping, params)
    job_id = job_id or f'{time.strftime("%Y%m%d-%H%M%S")}-{(src_sha or "nofile")[:8]}-{cfg[:6]}-{secrets.token_hex(2)}'
    job = root / JOBS / job_id
    job.mkdir()                                       # a new, unique directory: fails rather than reuse one
    stage = job / "staging"
    stage.mkdir()
    meta = {"job_id": job_id, "status": "running", "engine": ENGINE_VERSION, "source": os.path.abspath(str(dxf)),
            "source_sha256": src_sha, "config_sha256": cfg, "started": _now(), "finished": None, "output": None,
            "verdict": None, "message": None}
    if request is not None:
        meta["request"] = request
    _atomic_json(job / "job.json", meta)
    _atomic_json(root / LATEST, {"job_id": job_id, "path": f"{JOBS}/{job_id}", "status": "running", "started": meta["started"]})
    step = {"name": "reading the drawing"}
    size_mb = os.path.getsize(dxf) / 2 ** 20 if Path(dxf).is_file() else 0
    batched = params.batched_mode == "batched" or (params.batched_mode == "auto" and size_mb > params.batched_above_mb)
    meta["mode"] = "batched" if batched else "single-pass"
    try:
        if batched:
            from .large import run_batched
            log(f"Batched mode: {size_mb:.0f} MB drawing, batches of about {params.batch_mb:g} MB")
            R = run_batched(dxf, stage, mapping, rules, params, log, overlays, step, cancel=cancel,
                            provenance={"source_sha256": src_sha, "config_sha256": cfg}, work=job / "batch_work")
        else:
            from .params import describe_large
            log(f"Memory settings: {describe_large(params, False)}")
            R = _run_into(dxf, stage, mapping, rules, params, log, overlays, step, cancel=cancel,
                          provenance={"source_sha256": src_sha, "config_sha256": cfg})
    except BaseException as exc:
        cancelled = type(exc).__name__ in ("CancelledError", "Cancelled", "KeyboardInterrupt")
        status = "cancelled" if cancelled else "failed"
        shutil.rmtree(job / "batch_work", ignore_errors=True)   # batched mode: our own temporary index and subsets
        if (job / "batch_work").exists():                       # still locked (Windows): reported, never hidden
            meta["cleanup_left"] = str(job / "batch_work")
        partial = job / "partial_output_DO_NOT_USE"
        try:
            stage.rename(partial)
            (partial / "README.txt").write_text("Partial output of a run that did not finish. Do not use or upload it. Read ../RUN_FAILED.md.\n",
                                                encoding="utf-8")
        except OSError:
            pass
        msg = str(exc) if isinstance(exc, EngineError) or cancelled else f"{type(exc).__name__}: {exc}"
        if isinstance(exc, GeorefNeeded):
            try:
                write_georef_help(exc.drawing, job)
            except Exception as exc2:            # the help is a convenience; never hide the original error
                msg += f" (help file could not be written: {exc2})"
        title = "Run cancelled" if cancelled else "Run failed"
        (job / "RUN_FAILED.md").write_text(
            f"# 🔴 {title} — nothing from this job was published\n\n"
            f"Job: `{job_id}`\n\nInput: `{os.path.basename(str(dxf))}` (sha256 {src_sha})\n\nStopped while: **{step['name']}**\n\n"
            f"Message: {msg}\n\n"
            + ("" if cancelled else
               "Ye drawing ki problem hai — message padh kar theek karein ya mapping file dein.\n" if isinstance(exc, EngineError) else
               "Ye tool ki galti hai (bug). Ye file aur drawing developer ko bhejein.\n\n```\n" + traceback.format_exc()[-4000:] + "```\n")
            + (f"\nTemporary folder could not be removed (a file is still in use): `{meta['cleanup_left']}` — delete it after closing "
               "the app.\n" if meta.get("cleanup_left") else "")
            + "\nThe last successful result (if any) is unchanged: see ../../CURRENT.json.\n", encoding="utf-8")
        meta.update(status=status, finished=_now(), message=msg, stopped_while=step["name"])
        _atomic_json(job / "job.json", meta)
        _atomic_json(root / LATEST, {"job_id": job_id, "path": f"{JOBS}/{job_id}", "status": status, "finished": meta["finished"]})
        try:
            exc.job_dir = str(job)
        except Exception:
            pass
        raise
    # ---------------------------------------------------------------- incomplete: an output could not be generated
    # A plate KMZ or the combined KMZ that the tool failed to write is a tool / output failure, not a finding about the
    # drawing: such a run never replaces the last complete export. Its files stay in output_INCOMPLETE with a note;
    # job.json and LATEST_ATTEMPT.json say "incomplete"; CURRENT.json is not touched. (Source / review RED findings
    # — e.g. a plate the drawing cannot support — are reported in the output and do not stop publication.)
    tool_failures = dict(R.get("plate_failures") or {})
    if R.get("combined_failure"):
        tool_failures["PROPOSED_ALL_YEAR_COMBINED"] = R["combined_failure"]
    if tool_failures:
        step["name"] = "keeping an incomplete result (not published)"
        _publish(job, stage, R, name=INCOMPLETE_DIR)
        why = "; ".join(f"{k}: {v}" for k, v in tool_failures.items())
        (Path(R["out"]) / "INCOMPLETE.md").write_text(
            "# Incomplete output — NOT the current result\n\n"
            f"Output generation failed for: {why}\n\n"
            "These files are kept for inspection only. CURRENT.json still points to the last complete export. "
            "Do not upload this folder; fix the cause and run again.\n", encoding="utf-8")
        meta.update(status="incomplete", finished=_now(), output=f"{JOBS}/{job_id}/{INCOMPLETE_DIR}", verdict=R["verdict"],
                    statuses=R.get("statuses"), message=f"not published — output generation failed for: {why}"[:2000])
        _atomic_json(job / "job.json", meta)
        _atomic_json(root / LATEST, {"job_id": job_id, "path": f"{JOBS}/{job_id}/{INCOMPLETE_DIR}", "status": "incomplete",
                                     "finished": meta["finished"]})
        R["seconds"] = round(time.time() - t0, 1)
        R["job_id"], R["job_dir"] = job_id, str(job)
        R["published"], R["job_status"], R["tool_failures"] = False, "incomplete", tool_failures
        log(f'Step 15 — INCOMPLETE, not published (CURRENT.json unchanged): output generation failed for {", ".join(tool_failures)}. '
            f'Partial files: {R["out"]}')
        return R
    # ---------------------------------------------------------------- publication (after every check)
    step["name"] = "publishing"
    try:
        _publish(job, stage, R)
        meta.update(status="succeeded", finished=_now(), output=f"{JOBS}/{job_id}/output", verdict=R["verdict"],
                    statuses=R.get("statuses"))
        _atomic_json(job / "job.json", meta)
        _atomic_json(root / CURRENT, {"job_id": job_id, "path": f"{JOBS}/{job_id}/output", "verdict": R["verdict"],
                                      "source": meta["source"], "source_sha256": src_sha, "config_sha256": cfg,
                                      "finished": meta["finished"], "statuses": R.get("statuses")})
    except Exception as exc:
        meta.update(status="publication_failed", finished=_now(), message=f"{type(exc).__name__}: {exc}")
        try:
            _atomic_json(job / "job.json", meta)
        except Exception:
            pass
        try:
            _atomic_json(root / LATEST, {"job_id": job_id, "path": f"{JOBS}/{job_id}", "status": "publication_failed", "finished": meta["finished"]})
        except Exception:
            pass
        err = JobFailed(f"Output was produced and checked but could not be published ({type(exc).__name__}: {exc}). "
                        f"CURRENT.json still points to the previous result. Job folder: {job}")
        err.job_dir = str(job)
        raise err from exc
    _atomic_json(root / LATEST, {"job_id": job_id, "path": f"{JOBS}/{job_id}", "status": "succeeded", "finished": meta["finished"]})
    R["seconds"] = round(time.time() - t0, 1)
    R["job_id"], R["job_dir"] = job_id, str(job)
    R["published"], R["job_status"], R["tool_failures"] = True, "succeeded", {}
    log(f'Step 15 — report written. Verdict {R["verdict"]} ({R["seconds"]} s). Job {job_id}')
    return R


def _publish(job, stage, R, name="output"):
    final = job / name
    stage.rename(final)                               # same directory: atomic
    old, new = str(stage), str(final)
    for k in list(R.get("kmz", {}).values()) + ([R["combined"]] if R.get("combined") else []):
        k["path"] = k["path"].replace(old, new, 1)
    R["shp"]["zips"] = {n: z.replace(old, new, 1) for n, z in R["shp"].get("zips", {}).items()}
    R["out"] = new


def current_output(out_dir):
    """Path of the current (last successfully published) result, or None."""
    p = Path(out_dir) / CURRENT
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    return Path(out_dir) / d["path"]


def _run_into(dxf, out, mapping, rules, params, log, overlays, step, cancel=None, provenance=None, prepared=None, batch=None):
    """prepared = (D, C) already analysed (batched mode); batch = {"combined": bool, "shp": "full" | "lease_only" | None}
    says which cross-plate products this batch may build (None = single pass: everything). The classifier's plate
    stores (params.plate_store) are released when the outputs are written; compact item fields stay readable."""
    held = {}
    try:
        return _run_into_body(dxf, out, mapping, rules, params, log, overlays, step, cancel, provenance, prepared, batch, held)
    finally:
        C = held.get("C")
        if C is not None and hasattr(C, "close"):
            C.close()


def _run_into_body(dxf, out, mapping, rules, params, log, overlays, step, cancel, provenance, prepared, batch, held):
    if prepared is not None:
        D, C = prepared
    else:
        def log_step(msg):                            # a cancelled / failed job then says which of steps 1-9 stopped
            if msg.startswith("Step"):
                step["name"] = msg.strip()[:100]
            log(msg)
        D, C = analyse(dxf, mapping, rules, params, log_step, cancel=cancel)
    held["C"] = C
    D.provenance = provenance or getattr(D, "provenance", {}) or {}
    B = Builder(D, C, params)
    mine = D.mine["mine_name"]
    R = {"kmz": {}, "engine": ENGINE_VERSION, "plate_failures": {}}
    log("Steps 10–12 — building and writing one KMZ per plate")
    for pk, p in D.plates.items():
        D.check_cancel()
        step["name"] = f'writing the KMZ of plate {p["plate_no"] or pk}'
        d = out / safe_name(p["title"])
        tree = kml = geoms = W = None                  # the previous plate's output is released before this one is built
        try:
            tree = B.plate_tree(pk)
            W = KMLWriter(D, params)
            c = p["lease_poly"].centroid
            lookat = D.to_lonlat(pk, [(c.x, c.y)])[0]
            d.mkdir(exist_ok=True)
            path = d / f"{mine}_{safe_name(p['title'])}.kmz"
            W.write_kmz_stream(tree, lookat, path, check=D.check_cancel)    # never the whole KML text in memory
            chk, issues, geoms = validate_kmz(path, len(C.trees.get(pk, [])), C.fname(pk, "LEASE")[0])
            if overlays:
                overlay_png(D, C.items[pk], pk, geoms, d / f"{mine}_{safe_name(p['title'])}_overlay.png",
                            f'{p["title"]} (plate {p["plate_no"]})', review_marks(C, pk))
            # the tree holds the plate's whole geometry: keep only its placemark index once the KMZ is written and checked
            R["kmz"][pk] = {"path": str(path), "stats": dict(W.stats), "checks": chk, "issues": issues, "placemarks": placemark_index(tree),
                            "pillars": [pm["name"] for _, pm in walk(tree) if pm.get("kind") == "pillar"],
                            "source_invalid": list(W.source_invalid), "holes_merged": list(W.holes_merged)}
        except Exception as exc:                      # isolate one plate; reported 🔴 (tool), never silent
            if d.exists():
                shutil.rmtree(d)
            if type(exc).__name__ in ("Cancelled", "CancelledError"):
                raise                                 # a cancellation stops the job; it is not a plate failure
            R["plate_failures"][pk] = f"{type(exc).__name__}: {exc}"
            log(f'  plate {p["plate_no"] or pk} FAILED: {type(exc).__name__}: {exc}')
            D.decide(25, pk, f"KMZ of this plate could not be written: {type(exc).__name__}: {exc}", "🔴")
    tree = kml = geoms = W = None
    step["name"] = "building the combined all-year KMZ"
    try:
        if batch is not None and not batch.get("combined"):
            comb, cinfo = None, None
        else:
            comb, cinfo = build_combined(D, C, B, params, skip=set(R["plate_failures"]))
    except Exception as exc:
        comb, cinfo = None, None
        R["combined_failure"] = f"{type(exc).__name__}: {exc}"
        D.decide(25, "ALL", f"Combined KMZ could not be built: {type(exc).__name__}: {exc}", "🔴")
    if comb:
        log("Step 11b — combined all-year KMZ")
        W = KMLWriter(D, params)
        ref = D.ref_plate()
        c = ref["lease_poly"].centroid
        lookat = D.to_lonlat(D.reference, [(c.x, c.y)])[0]
        d = out / "PROPOSED_ALL_YEAR_COMBINED"
        d.mkdir(exist_ok=True)
        path = d / f"{mine}_PROPOSED_ALL_YEAR_COMBINED.kmz"
        W.write_kmz_stream(comb, lookat, path, check=D.check_cancel)
        exp = 0
        for pk2 in cinfo["years"]:
            y = D.plates[pk2]["year"]
            for b in B.plant_blocks(pk2):
                if b["year"] == y:
                    exp += sum(1 for t in C.trees.get(pk2, []) if b["box_poly"].contains(Point(t["pos"])))
        chk, issues, geoms = validate_kmz(path, exp, C.fname(cinfo["years"][0], "LEASE")[0])
        if overlays:
            last = cinfo["years"][-1]
            overlay_png(D, C.items[last], last, geoms, d / f"{mine}_PROPOSED_ALL_YEAR_COMBINED_overlay.png",
                        f'PROPOSED ALL YEAR COMBINED (grey = DXF of plate {D.plates[last]["plate_no"]})')
        R["combined"] = {"path": str(path), "stats": dict(W.stats), "checks": chk, "issues": issues, "info": cinfo,
                         "source_invalid": list(W.source_invalid), "holes_merged": list(W.holes_merged)}
    log("Step 13 — shapefiles")
    step["name"] = "writing the shapefiles"
    shp_dir = out / "SHAPEFILES"
    mode = "full" if batch is None else batch.get("shp")
    if mode == "full":
        R["shp"] = build_shp(D, C, B, str(shp_dir), skip=set(R["plate_failures"]))
    elif mode == "lease_only":
        R["shp"] = build_shp(D, C, B, str(shp_dir), skip=set(R["plate_failures"]) | {k for k, p in D.plates.items() if p["kind"] == "year"},
                             strict_years={k for k, p in D.plates.items() if p["kind"] == "year" and k not in R["plate_failures"]})
    else:
        R["shp"] = {"zips": {}, "areas": {}}
    log("Step 14 — two-way checks")
    step["name"] = "running the two-way checks and writing the reports"
    finalize(D, C, B, R, out, params, overlays, whole=batch is None)
    return R


def review_marks(C, pk):
    """What the QP should look at on the overlay (guide 8.7)."""
    marks = {}
    for it in C.items[pk]:
        f = it["feat"]
        if f == "UNRESOLVED":
            marks[it["h"]] = "UNRESOLVED"
        elif f and f not in ("EXCLUDED", "PILLARPT", "LEASE") and not C.fname(pk, f)[1]:
            marks[it["h"]] = "not in index"
        elif it["conf"] in ("MEDIUM", "LOW") and f not in ("EXCLUDED", "PILLARPT"):
            marks[it["h"]] = "MEDIUM/LOW"
    return marks


def _extra_areas(D, C, B, R):
    extra = collections.OrderedDict()

    def area_of(pk, poly):
        return poly_area_ha(ll_poly(D, pk, poly))
    years = R["combined"]["info"]["years"] if R.get("combined") else []
    fy = [(pk, it) for pk in D.plates for it in C.items[pk] if it["feat"] == "FYPL" and D.plates[pk]["kind"] in ("layout", "conceptual", "closure")
          and it["geoms"] and it["geoms"][0][0] == "ring"]
    if not fy:
        fy = [(pk, it) for pk in D.plates for it in C.items[pk] if it["feat"] == "FYPL" and it["geoms"] and it["geoms"][0][0] == "ring"]
    if fy:
        # the plate whose own index lists the limit, layout plan first, then the largest ring, then the lowest handle
        pk, it = max(fy, key=lambda x: (C.fname(x[0], "FYPL")[1], D.plates[x[0]]["kind"] == "layout",
                                        round(Polygon(x[1]["geoms"][0][1]).area, 3), -int(x[1]["h"], 16)))
        fyp = Polygon(it["geoms"][0][1]).buffer(0)
        extra[f'{C.fname(pk, "FYPL")[0]} (plate {D.plates[pk]["plate_no"]}, {it["h"]})'] = (area_of(pk, fyp), "closed source ring")
        if years and B.derived[years[-1]].get("working_cum") is not None and D.plates[pk].get("to_ref") is not None:
            last = years[-1]
            cum = _to_ref(D, last, B.derived[last]["working_cum"]).buffer(0)
            fyr = _to_ref(D, pk, fyp).buffer(0)
            un = fyr.difference(cum)
            un = un if not un.is_empty else None
            R["unassigned_m2"] = un.area * D.unit_to_m ** 2 if un is not None else 0.0
            # back into plate pk frame for lon/lat (both are in the reference frame now)
            R["fypl_ll"] = ll_poly(D, D.reference, fyr)
            R["unassigned_ll"] = ll_poly(D, D.reference, un) if un is not None and any(q.area > 0 for q in polygons_of(un)) else None
            extra["Inside the five-year limit but not enclosed by any year line"] = (poly_area_ha(R["unassigned_ll"]) if R.get("unassigned_ll") is not None else 0.0,
                                                                                     "left unassigned — QP to decide")
    tot = sum(R["shp"]["areas"].get(f'Working_Year{D.plates[pk]["year"]}', 0) for pk in years)
    if years:
        extra[f"Sum of year working areas ({ROMAN[D.plates[years[0]]['year']]}–{ROMAN[D.plates[years[-1]]['year']]})"] = (tot, "derived")
    for pk, p in D.plates.items():
        for it in C.items[pk]:
            if it.get("label_area"):
                lab, calc, ok = it["label_area"]
                extra[f'{C.fname(pk, it["feat"])[0]} ring (plate {p["plate_no"]}, {it["h"]})'] = (
                    area_of(pk, Polygon(next(g for k, g in it["geoms"] if len(g) >= 4))), f"label on plate: {lab} HECT" + ("" if ok else " — DIFFERS"))
            if it["feat"] == "WATER" and it.get("hpoly") is not None:
                extra[f'{C.fname(pk, "WATER")[0]} (plate {p["plate_no"]}, {it["h"]})'] = (area_of(pk, it["hpoly"]), "hatch boundary")
    return extra


def finalize(D, C, B, R, out, params, overlays=True, whole=True):
    """whole=False: D is one batch of a large drawing; whole-drawing drafting items are left to the merge, which lists
    them once from every batch's R["drawing_facts"]."""
    R["extra_areas"] = _extra_areas(D, C, B, R)
    index = {pk: k["placemarks"] for pk, k in R["kmz"].items()}
    pillars = {pk: k["pillars"] for pk, k in R["kmz"].items() if "pillars" in k}
    R["checks8"] = {"conservation": conservation(D, C, index, failed=set(R.get("plate_failures", {})), pillars=pillars),
                    "roundtrip": {pk: roundtrip(D, C, k["path"], pk, params) for pk, k in R["kmz"].items()},
                    "projection": projection_check(D), "area": area_check(D), "pillars": pillar_check(D)}
    R["written"] = {pk: written_output(D, k["path"], pk) for pk, k in R["kmz"].items()}
    shp_dir = os.path.join(out, "SHAPEFILES")
    R["shp_checks"] = check_shp(D, shp_dir) if os.path.isdir(shp_dir) else []   # every check first, then one verdict
    R["profile"] = profile_checks(D, R)
    R["issues"] = collect_issues(D, C, R, B, whole=whole)
    if not whole:
        from .preflight import drawing_facts
        R["drawing_facts"] = drawing_facts(D)
    R["verdict"] = verdict(R["issues"])
    R["statuses"] = job_statuses(D, R)
    R["runtime"] = runtime_info(D)
    if overlays and os.path.isdir(shp_dir):
        shp_preview(D, shp_dir, R.get("fypl_ll"), R.get("unassigned_ll"))
    write_traceability(D, C, R, os.path.join(out, "traceability.csv"))
    build_report(D, C, B, R, os.path.join(out, "QA_REPORT.md"))
    write_dwg_corrections(D, C, R["issues"], os.path.join(out, "DWG_CORRECTIONS.md"), R)
    write_decisions_json(D, os.path.join(out, "decisions.json"))
    write_new_signatures(D, C, os.path.join(out, "new_signatures.json"), previews=overlays)
    write_mapping_draft(D, os.path.join(out, "mapping_draft.json"))
    R["hashes"] = output_hashes(out)
    manifest = {"engine": ENGINE_VERSION, "input": os.path.basename(getattr(D, "source_name", None) or D.path), "input_sha256": D.sha256, "verdict": R["verdict"],
                "red_reasons": sorted({f'{i.get("kind")}: {i["what"]}' for i in R["issues"] if i["flag"] == "🔴"}),
                "complete": not (D.skipped or R.get("plate_failures") or R.get("combined_failure")),
                "plates_not_converted": {k: v["reason"] for k, v in D.skipped.items()},
                "plate_export_failures": R.get("plate_failures", {}),
                "params": params.as_dict(), "rules_template": D.rules.get("template", "default"), "rules_version": D.rules.get("version"),
                "rules_sha256": hashlib.sha256(json.dumps(D.rules, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                "rules_decisions": len(D.rules.get("decisions", [])),
                "plates": {pk: {"title": p["title"], "plate_no": p["plate_no"], "kind": p["kind"], "year": p.get("year")} for pk, p in D.plates.items()},
                "non_plan_sheets": [{"title": s["title"], "plate_no": s["plate_no"], "frame": s["frame"]} for s in getattr(D, "non_plan_sheets", [])],
                "statuses": R["statuses"], "config_sha256": getattr(D, "provenance", {}).get("config_sha256"),
                "destination_profile": R["profile"]["profile"],
                "outputs_sha256": R["hashes"]}
    with open(os.path.join(out, "run_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)


def job_statuses(D, R):
    """Four separate answers — never folded into one score."""
    c8 = R["checks8"]
    cons = {k: v for k, v in c8["conservation"].items() if k != "_ledger"}
    failed = []
    if not c8["conservation"].get("_ledger", {}).get("ok", False):
        failed.append("source ledger")
    if not all(x["ok"] for x in cons.values()):
        failed.append("conservation")
    rewritten = {d["handle"] for d in D.decisions if d["case"] == 26 and d.get("handle")}
    if any(f[0] not in rewritten for x in c8["roundtrip"].values() for f in x["fails"]):
        failed.append("round trip")
    if not c8["projection"]["ok"]:
        failed.append("projection")
    if not c8["area"]["ok"]:
        failed.append("planar/geodesic area")
    if not all(w["ok"] for w in R.get("written", {}).values()):
        failed.append("written KMZ")
    if D.pillar_mismatch or (D.fit.get("rms") == D.fit.get("rms") and D.fit["rms"] > D.params.fit_red_rms_m):
        failed.append("coordinate controls")
    if not getattr(D, "lease_report", {}).get("established", True):
        failed.append("lease boundary not established")
    requested = list(D.plates) + list(D.skipped)
    exported = sorted(R["kmz"])
    files_complete = not (D.skipped or R.get("plate_failures") or R.get("combined_failure"))
    review = [i["what"] for i in R["issues"] if i["flag"] in ("🔴", "🟡")]
    return {
        "files": {"complete": files_complete, "plates_requested": len(requested), "plates_exported": len(exported),
                  "not_exported": {k: v["reason"][:200] for k, v in D.skipped.items()} | {k: v for k, v in R.get("plate_failures", {}).items()},
                  "year_shapefiles": dict(R.get("shp", {}).get("year_status", {}))},
        "checks": {"passed": not failed, "failed": failed},
        "review": {"required": True, "items": len(review),
                   "why": "Professional (QP) review is always required; the engine checks internal consistency only."},
        "submission": {"assessed": False, "profile": R["profile"]["profile"], "profile_checks_ok": R["profile"]["all_ok"],
                       "note": "Suitability for submission is NOT assessed: the destination profile is a draft not verified against the portal."},
    }


def runtime_info(D):
    info = {"seconds_to_reports": round(time.time() - getattr(D, "t_start", time.time()), 1), "steps": getattr(D, "step_times", [])}
    from .memory import peak_mb
    pk = peak_mb()                                          # None = not measured (never reported as 0)
    info["peak_rss_mb"] = round(pk, 1) if pk else None
    try:
        info["input_mb"] = round(os.path.getsize(D.path) / 2 ** 20, 2)
    except OSError:
        pass
    info["entities"] = D.audit.get("entities")
    return info


def signature_rows(D, C):
    """[(signature key, row)] of the unknown signatures of a classified drawing, most frequent first: the drawing's
    SHA-256 (decisions default to this drawing only), the plates and handles each occurs on. No pictures."""
    out = []
    for k, n in sorted(C.new_signatures.items(), key=lambda x: (-x[1], str(x[0]))):
        where = collections.defaultdict(list)
        for pk, h in C.new_sig_handles.get(k, []):
            where[D.plates[pk]["plate_no"] or pk].append(h)
        row = {"type": k[0], "layer": k[1], "aci": k[2], "true_color": k[3], "lt_class": k[4], "pattern": k[5], "block": k[6], "count": n,
               "plates": {p: hs for p, hs in sorted(where.items())}, "source_sha256": D.sha256, "feature": "", "scope": "drawing",
               "plate_kinds": None,
               "note": "fill 'feature' with a rule-library key (scope 'drawing' = this drawing only, 'template' = all drawings of this "
                       "drafting style), then: python cli.py ibm-rule-add new_signatures.json --by NAME"}
        out.append((k, row))
    return out


def merge_signature_rows(lists):
    """Rows of several batches as one list: the same signature's counts added and its plates and handles joined; the
    drawing's SHA-256 is kept only when every batch agrees (a decision is never bound to a guessed drawing)."""
    merged = {}
    for rows in lists:
        for r in rows:
            k = tuple(r.get(f) for f in ("type", "layer", "aci", "true_color", "lt_class", "pattern", "block"))
            if k not in merged:
                merged[k] = dict(r, plates={p: list(h) for p, h in (r.get("plates") or {}).items()})
                continue
            m = merged[k]
            m["count"] += r["count"]
            for p, hs in (r.get("plates") or {}).items():
                have = m["plates"].setdefault(p, [])
                have.extend(h for h in hs if h not in have)
            if m.get("source_sha256") != r.get("source_sha256"):
                m["source_sha256"] = None
    return sorted(merged.values(), key=lambda r: (-r["count"], str(tuple(r.get(f) for f in
                                                                            ("type", "layer", "aci", "true_color", "lt_class",
                                                                             "pattern", "block")))))


def write_new_signatures(D, C, path, previews=True):
    """Unknown signatures, each with the drawing's SHA-256 (decisions default to this drawing only), the plates and
    handles it occurs on, and a preview picture of every affected entity (guide 8.2 / 8.7)."""
    rows = []
    pdir = Path(path).parent / "review_previews"
    for i, (k, row) in enumerate(signature_rows(D, C)):
        if previews and i < 40:
            pdir.mkdir(exist_ok=True)
            row["preview"] = f"review_previews/sig_{i + 1:02d}.png"
            _signature_preview(D, C, C.new_sig_handles.get(k, []), pdir / f"sig_{i + 1:02d}.png", row)
        rows.append(row)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)


def _signature_preview(D, C, hits, png, row):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plates = []
    for pk, _ in hits:
        if pk not in plates:
            plates.append(pk)
    plates = plates[:4]
    fig, axes = plt.subplots(1, len(plates), figsize=(5.5 * len(plates), 5.5), squeeze=False)
    from .review_evidence import plot_item
    for ax, pk in zip(axes[0], plates):
        hs = {h for p2, h in hits if p2 == pk}
        for it in C.items[pk]:
            hit = it["h"] in hs
            plot_item(ax, it, "red" if hit else "0.8", 2.4 if hit else 0.6, 3 if hit else 1, points=hit)
        lx, ly = zip(*D.plates[pk]["lease_ring"])
        ax.plot(list(lx) + [lx[0]], list(ly) + [ly[0]], color="k", lw=1)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f'plate {D.plates[pk]["plate_no"] or pk}: {len(hs)} entities (red)', fontsize=9)
    fig.suptitle(f'{row["type"]}, layer "{row["layer"]}", ACI {row["aci"]}, {row["lt_class"]}' +
                 (f', pattern {row["pattern"]}' if row["pattern"] else "") + (f', block {row["block"]}' if row["block"] else ""), fontsize=10)
    fig.savefig(png, dpi=90, bbox_inches="tight")
    plt.close(fig)


PREFLIGHT = "preflight"
# What a pre-flight checks and what only a conversion can check (it needs the written KMZ / shapefiles). Shown in the
# result, PREFLIGHT.json, the corrections list, the CLI and the window, so that zero 🔴 items in a pre-flight are not taken
# for clearance for export (independent review of 3 December 2026: the 1.75 GB pre-flight listed no 🔴 item, the
# export 12 invalid outlines).
PREFLIGHT_CHECKS = {
    "run": [
        "plates, plate kinds, map margins and regions (steps 1-9)",
        "pillar letters vs printed coordinates, pillar fit, plate alignment and copies of the reference plate",
        "index reading and classification: entities and texts not identified, features missing from a plate's index, "
        "map colour vs index swatch, zero-length entities, area written on a plate vs the drawn ring",
        "drafting standard: layer use, pillar and index blocks, allowed layers, duplicates, symbol names across plates, "
        "index entries, plate numbering, year plates and financial years",
        "plates that cannot be converted, unsupported or unreadable entities",
    ],
    "deferred_to_export": [
        "closed outlines that are invalid in the drawing itself (self-intersections), found when outlines are written",
        "KMZ read-back, written-KMZ and round-trip checks of every plate and the combined KMZ",
        "conservation (every entity accounted for), entities outside every plate frame or without an extent",
        "projection and area checks, including the lease area against the title block",
        "objects drawn as lease boundary besides the selected lease ring",
        "year working areas (derived from lines, unassigned area, year working not recognised)",
        "shapefile read-back and features outside the lease",
    ],
    "note": "A pre-flight runs the drafting and classification checks only, so zero 🔴 items here are not clearance "
            "for export. The checks deferred to export run only when the drawing is converted (2. Convert all plates / "
            "ibm-export) and are listed in its QA_REPORT.md. Coverage is not accuracy; QP review is still required.",
}


def preflight_scope_lines(red):
    """The pre-flight's scope in two lines, for the CLI and the window."""
    return [f"Scope: drafting and classification checks only; {red} 🔴 here is not clearance for export.",
            "Checked only by a conversion (2. Convert all plates / ibm-export; QA_REPORT.md): "
            + "; ".join(PREFLIGHT_CHECKS["deferred_to_export"]) + "."]


def preflight_scope_markdown():
    """The scope paragraph at the top of a pre-flight's corrections list."""
    return ("\n> **Pre-flight scope.** " + PREFLIGHT_CHECKS["note"] + "\n>\n> Checked here: "
            + "; ".join(PREFLIGHT_CHECKS["run"]) + ".\n>\n> Checked only by a conversion:\n"
            + "".join(f"> * {item}\n" for item in PREFLIGHT_CHECKS["deferred_to_export"]))


def preflight(dxf, out_root, mapping=None, rules=None, params=DEFAULT, log=print, cancel=None, source=None, request=None,
              evidence=True):
    """Pre-flight check (steps 1-9 and the drafting checks; no KMZ) into its own new folder
    <out_root>/preflight/<id>/: <drawing>_DWG_CORRECTIONS.md and PREFLIGHT.json (status, mode, stage reached).
    Output checks need a conversion; the result, the record and the list say which (PREFLIGHT_CHECKS).

    The drawing's folder is never written to, and earlier pre-flight folders are kept (validation report F8).
    The mode follows the same rule as conversion (params.batched_mode: auto = batched above batched_above_mb):
    a large drawing is checked through the batched path in bounded memory, with the export's calibration, plates
    and batch context (F5). A cancelled or failed check records where it stopped in PREFLIGHT.json, then re-raises.
    source: the drawing the user chose, when dxf is a temporary DXF converted from it (names and the record).
    request: what the caller started the check with, kept in PREFLIGHT.json so a later check of the same drawing
    and settings can be recognised; it does not change the check.
    evidence: also write review evidence for each unknown signature (review_evidence.py: facts, examples, bounded
    pictures) from the classified drawing already in memory, so the rows can be reviewed before the first export.
    It reads nothing more from the drawing and changes no geometry, classification or other check result."""
    t0 = time.time()
    rules = rules if isinstance(rules, dict) else load_rules(rules)
    mapping = mapping if isinstance(mapping, (dict, type(None))) else load_mapping(mapping)
    prov = None
    if evidence:                                      # identities taken before anything runs, as run() takes them
        from . import review_evidence
        prov = review_evidence.provenance(None, rules, mapping, params, request)
    chosen = Path(source or dxf)
    size_mb = os.path.getsize(dxf) / 2 ** 20
    batched = params.batched_mode == "batched" or (params.batched_mode == "auto" and size_mb > params.batched_above_mb)
    pid = f'{time.strftime("%Y%m%d-%H%M%S")}-{safe_name(chosen.stem)[:40]}-{secrets.token_hex(2)}'
    job = Path(out_root) / PREFLIGHT / pid
    job.mkdir(parents=True)                           # a new, unique folder: never reuses or replaces one
    path = job / f"{chosen.stem}_DWG_CORRECTIONS.md"
    meta = {"preflight_id": pid, "status": "running", "engine": ENGINE_VERSION, "source": os.path.abspath(str(chosen)),
            "input_mb": round(size_mb, 2), "mode": "batched" if batched else "single-pass", "started": _now(), "finished": None,
            "checks": PREFLIGHT_CHECKS}
    if request is not None:
        meta["request"] = request
    _atomic_json(job / "PREFLIGHT.json", meta)
    step = {"name": "reading the drawing"}
    try:
        if batched:
            from .large import preflight_batched
            log(f"Pre-flight in batched mode: {size_mb:.0f} MB drawing, batches of about {params.batch_mb:g} MB")
            res = preflight_batched(dxf, job / "batch_work", mapping, rules, params, log, step, cancel,
                                    evidence_dir=job if evidence else None)
            issues, scope = res["issues"], res["plates"]
            sig_rows = res.get("signatures") or []
            evidence_rows, evidence_sha = res.get("evidence"), res.get("source_sha256")
            from .report import whole_drawing_corrections
            path.write_text(f"# DWG corrections — {chosen.name} (batched pre-flight — whole drawing, then one section per batch)\n"
                            + preflight_scope_markdown()
                            + whole_drawing_corrections(res["whole"])
                            + "".join(f"\n\n<!-- batch {b}: plates {', '.join(pl)} -->\n\n" + text
                                      for b, pl, text in res["corrections"]),
                            encoding="utf-8")
            meta.update(batches=res["batches"], peak_rss_mb=res["peak_rss_mb"],
                        stages=[{k: r.get(k) for k in ("stage", "seconds", "process_peak_mb")} for r in res["stages"]])
        else:
            from .memory import peak_mb
            D, C = analyse(dxf, mapping, rules, params, log=log, cancel=cancel)
            try:
                step["name"] = "drafting checks"
                issues = collect_issues(D, C, None, Builder(D, C, params))
                write_dwg_corrections(D, C, issues, path, preamble=preflight_scope_markdown())
                scope = plate_scope(D)
                sig_rows = [row for _k, row in signature_rows(D, C)]
                evidence_rows, evidence_sha = None, D.sha256
                if evidence:
                    step["name"] = "review evidence (examples and pictures of unknown signatures)"
                    from . import review_evidence
                    evidence_rows = review_evidence.build(D, C, list(C.new_signatures), job, cancel=cancel, log=log)
            finally:
                C.close()
            peak = peak_mb()
            meta["peak_rss_mb"] = round(peak, 1) if peak is not None else None     # of the whole process
    except BaseException as exc:
        cancelled = type(exc).__name__ in ("CancelledError", "Cancelled", "KeyboardInterrupt")
        shutil.rmtree(job / "batch_work", ignore_errors=True)
        meta.update(status="cancelled" if cancelled else "failed", stopped_while=step["name"], finished=_now(),
                    seconds=round(time.time() - t0, 1), message=str(exc)[:1000])
        if (job / "batch_work").exists():
            meta["cleanup_left"] = str(job / "batch_work")
        _atomic_json(job / "PREFLIGHT.json", meta)
        try:
            exc.preflight_dir = str(job)
        except Exception:
            pass
        raise
    red = sum(1 for i in issues if i["flag"] == "🔴")
    # the same classification as an export: its unknown signatures can be reviewed before the first export
    with open(job / "new_signatures.json", "w", encoding="utf-8") as fh:
        json.dump(sig_rows, fh, ensure_ascii=False, indent=1)
    if evidence and evidence_rows is not None:
        from . import review_evidence
        doc = review_evidence.write(job, evidence_rows, evidence_sha, provenance=dict(prov, source_sha256=evidence_sha))
        meta["review_evidence"] = {"file": review_evidence.FILE, "rows": len(doc["rows"]),
                                   "pictures": sum(1 for ev in doc["rows"].values()
                                                   for x in ev["examples"] + ev["overviews"] if x.get("picture"))}
    meta.update(status="completed", finished=_now(), seconds=round(time.time() - t0, 1), corrections=path.name,
                items=len(issues), red=red, plates=scope,
                signatures={"rows": len(sig_rows), "items": sum(r["count"] for r in sig_rows)})
    _atomic_json(job / "PREFLIGHT.json", meta)
    return {"issues": issues, "path": str(path), "dir": str(job), "plates": scope, "mode": meta["mode"],
            "seconds": meta["seconds"], "peak_rss_mb": meta.get("peak_rss_mb"), "batches": meta.get("batches"),
            "checks": PREFLIGHT_CHECKS}


def plate_scope(D):
    """What each plate will be exported as, shown before export: plate kind (and how it was decided), map margin
    around the lease (and where it came from) and the resulting map region. The kind sets the margin, so a wrongly read
    kind changes which entities are map content; plates.<title>.kind / map_buffer_m in a mapping file override."""
    rows = []
    for p in D.plates.values():
        reg = p.get("region")
        rows.append({"plate_no": p.get("plate_no") or "", "title": p["title"], "kind": p["kind"],
                     "kind_basis": p.get("kind_basis", "title"), "margin_m": p.get("map_buffer_m"),
                     "margin_basis": p.get("map_buffer_basis", ""),
                     "region_ha": round(reg.area * D.unit_to_m ** 2 / 1e4, 2) if reg is not None and not reg.is_empty else None})
    return rows


def plate_scope_line(r):
    margin = "map margin not set" if r["margin_m"] is None else f'map margin {r["margin_m"]:g} m ({r["margin_basis"]})'
    region = f', map region {r["region_ha"]:g} ha' if r["region_ha"] is not None else ""
    return f'{r["plate_no"] or "—"}  {r["title"]}  [{r["kind"]} — {r["kind_basis"]}; {margin}{region}]'


def write_mapping_draft(D, path):
    """What the engine detected, in mapping-file form: edit and pass back with --mapping to override."""
    d = {"_about": "Detected by the engine. Edit only what is wrong and pass this file with --mapping. Delete keys you do not override.",
         "mine": {k: v for k, v in D.mine.items() if k in ("ml_no", "mine_name", "lessee", "location", "mineral", "scale")} | {"lease_area_ha": D.title_area_ha},
         "plates": {p["title"]: {"plate_no": p["plate_no"], "kind": p["kind"], "year": p.get("year"), "lease": p["lease"]} for p in D.plates.values()},
         "pillars": {n: {"lat": round(s["lat"], 9), "lon": round(s["lon"], 9), "raw": s["raw"]} for n, s in D.supplied.items()},
         "year_colours": {str(a): y for a, y in sorted(D.year_colours.items())},
         "exclude_handles": {},
         "_plates_not_converted": {v["title"]: {"plate_no": v["plate_no"], "reason": v["reason"], "lease": None,
                                                "_how_to_fix": "set 'lease' to the handle of this plate's lease ring and move this entry into 'plates'"}
                                   for v in D.skipped.values()}}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)


def write_georef_help(D, out):
    """Assisted georeferencing: what the engine saw, and a mapping file to fill in (never a guessed CRS)."""
    h = D.georef_help()
    letters = [c["letter"] for c in h["corners"] if c["letter"]]
    fill = {"_about": "Fill lat/lon (decimal degrees, WGS 84) of each pillar from the lease deed / DGPS report, then run again "
                      "with --mapping this_file. Use the letters drawn at the lease corners. Delete 'source_crs' unless you KNOW "
                      "the drawing is in that UTM zone.",
            "pillars": {l: {"lat": None, "lon": None} for l in (letters or [f"P{i + 1}" for i in range(len(h["corners"]))])}}
    if h["utm_like"]:
        fill["source_crs"] = "EPSG:326?? — only if the drawing coordinates ARE UTM; replace ?? with the zone (Rajasthan: 42 or 43)"
    if not letters:
        fill["_corners_without_letters"] = h["corners"]
    with open(os.path.join(out, "mapping_to_fill.json"), "w", encoding="utf-8") as fh:
        json.dump(fill, fh, ensure_ascii=False, indent=1)
    L = ["# Georeference help — pillar coordinates not recognised\n",
         "Tool ko is drawing mein kam se kam 2 pillars ke coordinates (lat/long) nahi mile, isliye koi KMZ nahi banaya. "
         "Tool khud koi coordinate system nahi chunta — galat jagah par map rakhna sabse badi galti hogi.\n",
         "## Kya karein (ek option chunein)\n",
         "1. **Pillar coordinates bharein:** `mapping_to_fill.json` kholein, har pillar ka `lat`, `lon` lease deed / DGPS report se bharein, "
         "phir `cli.py ibm-export drawing.dxf out --mapping mapping_to_fill.json` (ya app mein Mapping file chunein).",
         "2. **Drawing mein likhein:** har lease corner ke paas uska letter (A, B, C…) aur uske paas `N24 35 10.12 / E75 00 05.33` jaisa coordinate, "
         "ya plate par ek coordinate table (Pillar | Latitude | Longitude).",
         "3. **Drawing pehle se UTM mein ho** (aur aapko zone pata ho): mapping file mein `source_crs` likhein, jaise `EPSG:32643`.\n",
         "## Drawing mein kya mila\n",
         f'Reference plate: **{h["reference_plate"]}**. Plates: ' + "; ".join(f"{a or '—'} {b} [{c}]" for a, b, c in h["plates"]) + "\n",
         "Lease corners (drawing units) and the letter found beside each:\n",
         "| Corner | Letter | X | Y |", "|---|---|---|---|"]
    L += [f'| {i + 1} | {c["letter"] or "— (no letter)"} | {c["x"]} | {c["y"]} |' for i, c in enumerate(h["corners"])]
    L.append("\nDrawing coordinates look like UTM: **" + ("yes" if h["utm_like"] else "no") + "**"
             + (f'; a UTM zone is written on the drawing ({h["zone_text"][2]}).' if h["zone_text"] else "; no UTM zone is written on the drawing.") + "\n")
    L.append("## Coordinate-like texts and why they were not used\n")
    if h["coordinate_texts"]:
        L.append("| Plate | Handles | Text | What happened |\n|---|---|---|---|")
        L += [f'| {c["plate"]} | {" ".join(c["handles"])} | {c["text"][:90].replace("|", "/")} | {c["status"]} |' for c in h["coordinate_texts"][:200]]
    else:
        L.append("No text that looks like a latitude/longitude or an Easting/Northing was found on any plate.")
    with open(os.path.join(out, "GEOREFERENCE_HELP.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def determinism_check(dxf, out_a, out_b, **kw):
    """Run twice into two folders; every KMZ / zip / csv must be byte-identical."""
    ra = run(dxf, out_a, overlays=False, **kw)
    rb = run(dxf, out_b, overlays=False, **kw)
    ha, hb = output_hashes(ra["out"]), output_hashes(rb["out"])
    diff = sorted(k for k in set(ha) | set(hb) if ha.get(k) != hb.get(k))
    return {"ok": not diff, "files": len(ha), "different": diff}
