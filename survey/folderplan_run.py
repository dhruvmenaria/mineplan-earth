"""Runs inside the separate program MinePlan Generator, with that program's own Python: see survey/folderplan.py.

    python -P folderplan_run.py <folder of MinePlan Generator>          the job comes on stdin as JSON

Answers on stdout, one JSON object a line: {"p": 0.4, "t": "what is being done"} … and at the end {"done": {…}} or {"error": "…"}.
It uses nothing of MinePlan Earth and changes no file of the other program: where shapes drawn on the photo are to be used, it hands them
over in place of the outlines guessed from the heights, for this one run."""
from __future__ import annotations

import json
import os
import sys

DRAWN = "drawn on the photo in MinePlan Earth"


def main():
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)                                             # whatever the other program prints goes with the messages, not into the answer

    def say(**m):
        out.write(json.dumps(m, ensure_ascii=False) + "\n")
        out.flush()
    sys.path.insert(0, sys.argv[1])
    try:
        job = json.loads(sys.stdin.read())
        say(done={"check": check, "make": make}[job["do"]](job, lambda p, t="": say(p=round(float(p), 4), t=str(t))))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        known = type(exc).__name__ == "InputError"            # written for people; anything else is a fault of the program
        say(error=str(exc) if known else f"The plan maker failed: {type(exc).__name__}: {exc}")
        return 1
    return 0


def _need(n):
    return {k: getattr(n, k, "") or "" for k in ("item", "status", "detail", "action", "short", "todo")}


def check(job, progress):
    import core
    from core.plan_set import scan_folder
    from core.requirements import check_folder
    progress(0.1, "Looking through the folder…")
    scan = scan_folder(job["folder"])
    needs, facts = check_folder(scan, progress=lambda f, m: progress(0.2 + 0.8 * f, m))
    rows = facts.pillars.rows if facts.pillars else []
    from core.georef import make_pillars
    pillars = [{"name": str(p.name), "lat": p.lat, "lon": p.lon} for p in make_pillars(rows)[0]] if len(rows) >= 3 else []
    return {"needs": [_need(n) for n in needs], "ortho": scan.ortho, "orthos": list(scan.orthos), "dtm": scan.dtm, "drawing": scan.drawing,
            "notes": list(scan.notes), "pillars": len(rows), "pillar_rows": pillars, "pillar_file": os.path.basename(getattr(scan, "pillar_file", "") or ""), "version": getattr(core, "__version__", "")}


def _place(shapes, rows):
    """(pits, dumps, other features, names that lie elsewhere) in the metres of the lease."""
    from pyproj import Transformer
    from shapely.geometry import LineString, Polygon
    from core.georef import make_pillars
    from core.standard_template import pillars_epsg
    pillars = make_pillars(rows)[0]
    t = Transformer.from_crs(4326, pillars_epsg(pillars), always_xy=True)
    lease = Polygon([(p.E, p.N) for p in pillars]).buffer(0)
    metres = lambda ring: [t.transform(*p[:2]) for p in ring]
    ground, features, away = {"EXIST. PIT": [], "EXIST. DUMP": []}, [], []
    for s in shapes:
        ring = metres(s["lonlat"])
        area = s["kind"] == "area"
        g = Polygon(ring, [metres(h) for h in s.get("holes") or []]).buffer(0) if area else LineString(ring)
        if g.is_empty or g.distance(lease) > 100:
            away.append(s["name"] or s["row"])
        elif s["row"] in ground:
            ground[s["row"]] += [q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon"]
        else:
            features.append({"name": s["row"], "kind": "area" if area else "line", "coords": [list(p) for p in (ring[:-1] if area else ring)],
                             "width_m": s.get("width_m"), "source": DRAWN})
    return ground["EXIST. PIT"], ground["EXIST. DUMP"], features, away


def _hand_over(pits, dumps, features):
    """The shapes drawn on the photo take the place of the pits and dumps that the program would outline from the heights."""
    import core.ground as ground
    import core.scheme_values as values
    if pits or dumps:
        def cut(polys, area):
            got = [q for p in polys for q in getattr(p.intersection(area), "geoms", [p.intersection(area)])]
            return sorted((q for q in got if q.geom_type == "Polygon" and q.area > 1), key=lambda q: -q.area)

        def both(_dtm, lease, *_a, **_k):
            return {"pit": cut(pits, lease), "dump": cut(dumps, lease)}
        ground.pits_and_dumps = both
        ground.outlines = lambda dtm, lease, *a, **k: (both(dtm, lease), f"existing pits and dumps as {DRAWN}")
    if features:
        typed = values.features
        values.features = lambda v: typed(v) + typed({"features": features})


def make(job, progress):
    import core
    from core.plan_set import build_plan_set, make_all_plans, make_plate_kmls, scan_folder
    from core.requirements import check_folder
    from core.summary_doc import Made, make_summary
    scan = scan_folder(job["folder"])
    used, away, notes = [], [], []
    shapes = job.get("shapes") or []
    if shapes:
        rows = check_folder(scan)[1].pillars.rows
        if len(rows) < 3:
            notes.append("The shapes drawn on the photo were not used: the folder gives no lease pillars of its own to place them by.")
        else:
            pits, dumps, features, away = _place(shapes, rows)
            if not job.get("use_drawn", True):
                pits = dumps = []
            _hand_over(pits, dumps, features)
            used = [f"{len(pits)} pit(s)"] * bool(pits) + [f"{len(dumps)} dump(s)"] * bool(dumps) + sorted({f["name"] for f in features})
    res = build_plan_set(scan, job["out"], progress=lambda f, m: progress(0.02 + 0.68 * f, m))
    if used and not any(DRAWN in q for q in res.lines):
        used = []
        notes.append("The shapes drawn on the photo were not used: this folder has an older plan drawing, and what stands on the ground was taken from it.")
    names, krs, plans = {}, [], []
    for i, (title, path) in enumerate(res.dxfs):
        progress(0.7 + 0.25 * i / max(len(res.dxfs), 1), f"Google Earth file: {title.title()}")
        got = {"title": title, "dxf": path, "kml": "", "legends": 0, "missing": [], "error": ""}
        try:
            kr = make_plate_kmls(path, os.path.join(job["out"], "KML"), dtm_path=scan.dtm, names=names)[0]
            krs.append(kr)
            got.update(kml=kr.kml, legends=sum(1 for _n, _s, c in kr.items if c), missing=[n for n, s, _c in kr.items if s == "NOT FOUND"],
                       error=kr.error or kr.skipped, off_m=kr.off_m)
        except Exception as exc:                              # the other plans get theirs all the same
            got["error"] = str(exc).split("\n")[0] or type(exc).__name__
        plans.append(got)
    together = make_all_plans(krs) if len(krs) > 1 else None
    progress(0.96, "Summary document…")
    summary = ""
    try:
        summary = make_summary(Made(plans=res, kmls=krs, says=[(sum(1 for _n, _s, c in k.items if c), "made") for k in krs], scan=scan,
                                    together=str(together or ""), last="kmls"))
    except Exception as exc:
        notes.append(f"The summary document was not made: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}")
    return {"out": job["out"], "plans": plans, "sections": [list(q) for q in res.sections], "tables": list(res.tables), "report": res.report,
            "todo": list(res.todo), "warnings": list(res.warnings), "together": str(together or ""), "summary": str(summary), "used": used, "away": away,
            "notes": notes, "version": getattr(core, "__version__", "")}


if __name__ == "__main__":
    sys.exit(main())
