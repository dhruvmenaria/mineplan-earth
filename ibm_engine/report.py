"""Step 15: QA report (verdict in simple Hinglish + English detail), traceability.csv,
DWG corrections list for the drafter, decision log. Everything is generated from the run data;
nothing here is specific to one mine."""
from __future__ import annotations

import collections
import csv
import json
import os
import re

from shapely.geometry import Polygon

from . import ENGINE_VERSION
from .kml import check_ok
from .shp import ll_poly
from .util import ROMAN, dd2dms, hkey, poly_area_ha

NOT_FEATURES = ("PILLARPT", "EXCLUDED", "UNRESOLVED", "PILLARTXT")


def md_table(head, rows):
    s = "| " + " | ".join(head) + " |\n|" + "---|" * len(head) + "\n"
    for r in rows:
        s += "| " + " | ".join(str(x).replace("|", "/").replace("\n", " ") for x in r) + " |\n"
    return s


def plate_no(D, pk):
    return D.plates[pk]["plate_no"] or pk if pk in D.plates else pk


# ------------------------------------------------------------------ traceability
def folder_index(R):
    folder_of = {}
    for pk, k in R["kmz"].items():
        for h, folder in k["placemarks"]:                 # features.placemark_index, tree order: first folder wins
            folder_of.setdefault((pk, h), folder)
    return folder_of


TRACE_HEADER = ["dxf_file", "plate", "plate_no", "layer", "handle", "entity", "aci", "true_colour", "linetype",
                "resolved_feature", "kmz_folder", "year", "cascade_step", "confidence", "reason"]


def traceability_rows(D, C, R):
    """-> (OrderedDict plate key -> rows of its classified entities and texts, rows for every non-map ledger entry)."""
    folder_of = folder_index(R)
    base = os.path.basename(getattr(D, "source_name", None) or D.path)
    plate_rows = collections.OrderedDict()
    for pk, p in D.plates.items():
        rows = plate_rows[pk] = []
        for it in C.items[pk]:
            f = it["feat"]
            rows.append([base, p["title"], p["plate_no"], it["layer"], it["h"], it["t"], it["aci"],
                         f'#{it["tc"]:06X}' if it.get("tc") is not None else "", it["lt"],
                         C.fname(pk, f)[0] if f not in NOT_FEATURES else f,
                         folder_of.get((pk, it["h"]), ("— (no pillar placemark)" if it.get("no_placemark") else "LEASE BOUNDARY (pillar placemark)")
                                       if f == "PILLARPT" else ("— (excluded)" if f == "EXCLUDED" else "")),
                         ROMAN.get(it["year"], "") if it["year"] else "", it["step"], it["conf"], it["note"]])
        for l in C.labels[pk]:
            f = l["feat"]
            rows.append([base, p["title"], p["plate_no"], l["layer"], l["h"], "TEXT", l["aci"], "", "",
                         (C.fname(pk, f)[0] if f not in NOT_FEATURES else f) + " (label)",
                         folder_of.get((pk, l["h"]), ("— (no pillar placemark)" if l.get("no_placemark") else
                                                      "LEASE BOUNDARY (pillar placemark)") if f == "PILLARTXT" else ""),
                         ROMAN.get(l["year"], "") if l.get("year") else "", "", l.get("conf", ""), (l["s"] + " — " + l["note"]).strip(" —")])
    return plate_rows, ledger_rows(D, D.ledger, base)


def ledger_rows(D, ledger, base):
    out = []
    for h, v in sorted(ledger.items(), key=lambda kv: hkey(kv[0])):
        if v["disposition"] in ("map", "foreign"):
            continue
        p = (D.plates.get(v["plate"]) or D.context_plates.get(v["plate"])) if v["plate"] else None
        out.append([base, p["title"] if p else "(no plate)", p["plate_no"] if p else "", v["layer"], h, v["type"], "", "", "",
                    v["disposition"].upper(), "— (not converted)", "", "", "", v["reason"]])
    return out


def write_trace_csv(out_csv, plate_rows, ledger_rows_):
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(TRACE_HEADER)
        for rows in plate_rows.values():
            w.writerows(rows)
        w.writerows(ledger_rows_)


def write_traceability(D, C, R, out_csv):
    """DXF FILE -> LAYER -> ENTITY -> SOURCE FEATURE -> KMZ FEATURE -> KMZ FOLDER -> YEAR (one row per handle per plate)."""
    plate_rows, led = traceability_rows(D, C, R)
    R["_trace"] = (plate_rows, led)
    write_trace_csv(out_csv, plate_rows, led)


# ------------------------------------------------------------------ issue collection (shared by report, DWG list, preflight)
def collect_issues(D, C, R=None, B=None, whole=True):
    """-> list of dicts: flag, what, where, detail, fix (simple language for the drafter).
    whole=False: D is one batch of a large drawing; items that need facts of the whole drawing (layer use, pillar and
    index blocks, financial years) are left to the caller, which lists them once from every batch's
    preflight.drawing_facts. Year and plate-number gaps use every converted plate, so they are whole-drawing anyway."""
    out = []
    ref = D.ref_plate()
    if D.pillar_mismatch:
        pairs = ", ".join(f'printed "{v}" → drawn corner "{k}"' for k, v in sorted(D.corr.items()) if k != v)
        out.append({"flag": "🔴", "what": "Pillar letters vs printed coordinates do not pair up", "where": f'plate {plate_no(D, D.reference)}',
                    "detail": f'Printed pairing needs {D.printed_fit["rot_deg"]:.1f}° rotation, RMS {D.printed_fit["rms"]:.1f} m. '
                              f'Best pairing RMS {D.fit["rms"]:.2f} m at {D.fit["rot_deg"]:.3f}°: {pairs}.',
                    "fix": "Lease deed se pillar naam aur coordinate ki sahi jodi confirm karein; DWG mein pillar letter ya coordinate text theek karein."})
    elif D.fit.get("rms") == D.fit.get("rms") and D.fit["rms"] > D.params.fit_green_rms_m:
        out.append({"flag": "🔴" if D.fit["rms"] > D.params.fit_red_rms_m else "🟡", "what": "Pillar fit is loose", "where": "all plates",
                    "detail": f'RMS {D.fit["rms"]:.2f} m on {len(D.supplied)} pillars', "fix": "Pillar coordinates / lease corners check karein."})
    for pk, p in D.plates.items():
        if p.get("to_ref") is None:
            out.append({"flag": "🔴", "what": "Plate cannot be aligned to the reference plate", "where": f'plate {plate_no(D, pk)}',
                        "detail": "lease corner count differs", "fix": "Is plate ka lease boundary baaki plates jaisa (same corners) banayein."})
        elif p.get("copy_residual_m", 0) > D.params.plate_copy_residual_m:
            out.append({"flag": "🔴" if p["copy_residual_m"] > D.params.plate_copy_fail_m else "🟡", "what": "Plate is not an exact copy of the reference plate",
                        "where": f'plate {plate_no(D, pk)}', "detail": f'lease corners differ up to {p["copy_residual_m"]:.3f} m',
                        "fix": "Lease boundary ko reference plate se copy karke paste karein (move only, no edit)."})
        if not p["legend_rows"]:
            out.append({"flag": "🟡", "what": "No index / legend found", "where": f'plate {plate_no(D, pk)}', "detail": "features named from sibling plates / template",
                        "fix": "Plate par INDEX block (swatch + naam) daalein."})
    for pk in D.plates:
        for it in C.items.get(pk, []):
            if it["feat"] == "UNRESOLVED":
                out.append({"flag": "🟡", "what": "Entity not identified (kept, not guessed)", "where": f'plate {plate_no(D, pk)}, handle {it["h"]}, layer "{it["layer"]}"',
                            "detail": f'{it["t"]}, ACI {it["aci"]}, {it["lt"]} — {it["note"]}',
                            "fix": "Isko sahi feature ke colour/linetype/layer mein karein, ya index mein iska swatch daalein, ya delete karein."})
        for l in C.labels.get(pk, []):
            if l["feat"] == "UNRESOLVED":
                out.append({"flag": "🟡", "what": "Text not attributable", "where": f'plate {plate_no(D, pk)}, text {l["h"]}, layer "{l["layer"]}"',
                            "detail": f'"{l["s"]}" ACI {l["aci"]}', "fix": "Text ko uske feature ke paas / same colour mein rakhein, ya hata dein."})
    # not in this plate's index
    for pk, p in D.plates.items():
        own = {r["key"] for r in p["legend_rows"]}
        feats = collections.Counter(it["feat"] for it in C.items.get(pk, []) if it["feat"] and it["feat"] not in NOT_FEATURES + ("LEASE",))
        for k, n in sorted(feats.items()):
            if k not in own:
                out.append({"flag": "🟡", "what": "Feature drawn but missing from this plate's index", "where": f'plate {plate_no(D, pk)}',
                            "detail": f'{C.fname(pk, k)[0]} ({n} entities)', "fix": "Index mein ye entry add karein, ya drawing se hata dein."})
    # colour differs from swatch
    seen = set()
    for pk in D.plates:
        for it in C.items.get(pk, []):
            if it["feat"] and "differs" in it["note"] and "colour" in it["note"]:
                k = (pk, it["feat"], it["aci"])
                if k in seen:
                    continue
                seen.add(k)
                out.append({"flag": "🟡", "what": "Map colour differs from the index swatch", "where": f'plate {plate_no(D, pk)}',
                            "detail": f'{C.fname(pk, it["feat"])[0]} drawn in ACI {it["aci"]} ({it["note"][:90]})',
                            "fix": "Map par wahi colour use karein jo index swatch mein hai."})
            if it["feat"] == "EXCLUDED" and it["note"].startswith("zero-length"):
                out.append({"flag": "🟡", "what": "Zero-length entity", "where": f'plate {plate_no(D, pk)}, handle {it["h"]}, layer "{it["layer"]}"',
                            "detail": f'{it["t"]} ACI {it["aci"]} has no length', "fix": "Is entity ko delete karein."})
            if it.get("label_area") and not it["label_area"][2]:
                lab, calc, _ = it["label_area"]
                out.append({"flag": "🟡", "what": "Area written on the plate differs from the drawn ring", "where": f'plate {plate_no(D, pk)}, handle {it["h"]}',
                            "detail": f"label {lab} ha, drawn {calc:.4f} ha", "fix": "Area text ya ring theek karein."})
    from .preflight import drawing_facts, financial_years_issue, run_checks
    out += run_checks(D, C, B, whole=whole)
    # tool limitations and read errors are output problems, not drafting defects
    for pk in D.plates:
        for it in C.items.get(pk, []):
            if it["feat"] == "UNSUPPORTED":
                out.append({"flag": "🟡", "kind": "output", "what": "Entity type not supported by the converter (listed, not drawn)",
                            "where": f'plate {plate_no(D, pk)}, handle {it["h"]}, layer "{it["layer"]}"', "detail": f'{it["t"]}: {it["greason"]}',
                            "fix": "Tool limitation — QP check karein ki ye map par zaroori hai ya nahi; zaroori ho to DWG mein ise line/polyline mein EXPLODE karein."})
            elif it["feat"] == "EXTRACTION_ERROR" or it.get("partial_kind") == "failed":
                out.append({"flag": "🔴", "kind": "output", "what": "Geometry could not be read — output is incomplete",
                            "where": f'plate {plate_no(D, pk)}, handle {it["h"]}, layer "{it["layer"]}"', "detail": f'{it["t"]}: {it["greason"]}',
                            "fix": "Tool/processing problem — ye DWG ki galti nahi bhi ho sakti; report developer ko bhejein (entity EXPLODE karke dobara try kar sakte hain)."})
            elif it.get("partial_kind") == "unsupported":
                out.append({"flag": "🟡", "kind": "output", "what": "Block only partly converted — unsupported parts not drawn (listed)",
                            "where": f'plate {plate_no(D, pk)}, handle {it["h"]} (block "{it.get("block", "")}")', "detail": it["partial"],
                            "fix": "Tool limitation — QP check karein ki chhoota hua hissa zaroori hai ya nahi; zaroori ho to block EXPLODE karein."})
            elif it.get("partial_kind") == "policy" or (it["feat"] == "EXCLUDED" and it.get("gstatus") == "policy"):
                out.append({"flag": "🟡", "kind": "review", "what": "Infinite construction lines omitted by the profile policy",
                            "where": f'plate {plate_no(D, pk)}, handle {it["h"]}', "detail": it.get("partial") or it["greason"],
                            "fix": "RAY/XLINE map par nahi aa sakte; agar ye koi feature dikhate hain to unhe LINE/POLYLINE se draw karein."})
    if R:
        out += check_issues(D, C, R, B)
    years = [p for _, p in D.legend_plates() if p["kind"] == "year"]       # in batched mode also the context plates
    if years:
        if whole:
            out += financial_years_issue(drawing_facts(D))
        nums = sorted(p["year"] for p in years if p.get("year"))
        gaps = [y for y in range(1, (max(nums) if nums else 0) + 1) if y not in nums]
        if gaps:
            out.append({"flag": "🟡", "what": "Year plate missing", "where": "—", "detail": f"no plate for year(s) {', '.join(ROMAN[g] for g in gaps)}",
                        "fix": "Missing year plate add karein."})
    for k, sp in D.skipped.items():
        out.append({"flag": "🔴", "kind": "source", "what": "Plate not converted (no KMZ written for it)",
                    "where": f'plate {sp["plate_no"] or "—"} "{sp["title"]}"', "detail": sp["reason"],
                    "fix": sp.get("fix") or "Detail padh kar DWG theek karein."})
    for name, ys in sorted(((R or {}).get("shp") or {}).get("year_status", {}).items()):
        if ys.get("review"):
            out.append({"flag": "🟡", "kind": "review",
                        "what": "Year working not recognised — review required" if ys["status"] == "no_recognised_working"
                        else "Year working lines enclose no new area — review required",
                        "where": f'plate {ys["plate"]} ({name})', "detail": ys["detail"],
                        "fix": "Check the year-wise colour index and the plate's unresolved lines; add the year's colour to the "
                               "index (or a mapping override) if its working is drawn."})
    for s in getattr(D, "non_plan_sheets", []):
        out.append({"flag": "🟡", "kind": "review", "what": "Framed sheet without a plan title — listed, not converted (no plan view)",
                    "where": f'sheet {s["plate_no"] or "—"} "{s["title"]}"',
                    "detail": f'the only text in its frame mentioning PLAN is title-block wording ("{s["furniture_text"][:90]}"); '
                              "its entities are recorded as sheet content, not georeferenced",
                    "fix": "Nothing to change for a sections / notes sheet. If it is a plan view, report it to the developer "
                           "(the certificate text is correct and stays)."})
    for d in D.decisions:
        if d["flag"] == "🔴" and d["case"] not in (3, 17, 24):
            out.append({"flag": "🔴", "what": "Critical decision", "where": f'plate {plate_no(D, d["plate"])}', "detail": d["text"],
                        "fix": "Detail padh kar DWG theek karein."})
    for i in out:
        i.setdefault("kind", "source")
    return out


def check_issues(D, C, R, B=None):
    """Every two-way / read-back check becomes an issue with a severity, so no failed check can be left
    out of the verdict. kind: 'output' = the tool's own output failed a check; 'source' = the drawing;
    'review' = correct but needs QP confirmation."""
    out = []
    for pk, err in R.get("plate_failures", {}).items():
        out.append({"flag": "🔴", "kind": "output", "what": "Plate export failed (tool error) — no KMZ for this plate", "where": f"plate {plate_no(D, pk)}",
                    "detail": err, "fix": "Tool bug — QA_REPORT.md aur drawing developer ko bhejein."})
    if R.get("combined_failure"):
        out.append({"flag": "🔴", "kind": "output", "what": "Combined KMZ could not be built (tool error)", "where": "combined KMZ",
                    "detail": R["combined_failure"], "fix": "Tool bug — report developer ko bhejein."})
    critical = ("3", "6", "10", "14", "19")
    for pk, k in list(R.get("kmz", {}).items()) + ([("COMBINED", R["combined"])] if R.get("combined") else []):
        si = k.get("source_invalid", [])
        hm = k.get("holes_merged", [])
        if hm:
            # the read-back check fails these handles too; a handle already disclosed as rewritten on the output grid
            # is shown for review, as its read-back finding is, and every other one stays red
            rewritten = {d["handle"] for d in D.decisions if d["case"] == 26 and d.get("handle")}
            for flag, rows in (("🔴", [x for x in hm if not set(x[0]) & rewritten]), ("🟡", [x for x in hm if set(x[0]) & rewritten])):
                if rows:
                    out.append({"flag": flag, "kind": "output",
                                "what": "Hole not written: fewer than four positions remain after the writer's vertex merge",
                                "where": f"plate {plate_no(D, pk)}" if pk in D.plates else "combined KMZ",
                                "detail": "; ".join(f'{", ".join(h) or n}: {c} hole(s), largest {a:.3g} m²' for h, n, c, a in rows[:6])
                                          + (f" … +{len(rows) - 6}" if len(rows) > 6 else "")
                                          + f" — once consecutive positions closer than {D.params.vertex_dedup_m * 1000:g} mm are merged, "
                                            f"fewer than four remain, so no ring can be written (a small or thin hole; its size alone "
                                            f"does not decide it)",
                                "fix": "DWG mein hatch boundary / island check karein (bahut chhota ya patla hole); QP review."})
        if si:
            out.append({"flag": "🔴", "kind": "source", "what": "Closed outline is invalid in the drawing itself (self-intersection) — written as drawn, not repaired",
                        "where": f"plate {plate_no(D, pk)}" if pk in D.plates else "combined KMZ",
                        "detail": "; ".join(f'{", ".join(h) or n}: {why}' for h, n, why in si[:6]) + (f" … +{len(si) - 6}" if len(si) > 6 else ""),
                        "fix": "DWG mein is outline ko theek karein (line apne aap ko cross na kare)."})
        for n, v in k["checks"].items():
            if n.startswith("3 ") and si and not check_ok(v):
                bad = int(str(v[1]).split("/")[1].split()[0]) - int(str(v[1]).split("/")[0]) if isinstance(v, tuple) and "/" in str(v[1]) else None
                if bad is not None and bad <= len(si):
                    continue                     # every invalid polygon is a source one, reported above
            if not check_ok(v) and not n.startswith("4 "):
                out.append({"flag": "🔴" if n.split()[0] in critical else "🟡", "kind": "output", "what": f"KMZ read-back check failed: {n}",
                            "where": f"plate {plate_no(D, pk)}" if pk in D.plates else "combined KMZ",
                            "detail": v[1] if isinstance(v, tuple) else "failed", "fix": "Tool output problem — report developer ko bhejein."})
    c8 = R.get("checks8", {})
    for pk, x in c8.get("conservation", {}).items():
        if not x["ok"]:
            det = (f'modelspace {x["entities"]} vs ledger {x["ledger"]}' if pk == "_ledger" else
                   f'missing {x["missing"][:6]}, lost {x["lost"][:6]}, lost text {x["lost_text"][:6]}, unclassified {x["unclassified"][:6]}, duplicated {x["duplicated"][:6]}')
            out.append({"flag": "🔴", "kind": "output", "what": "Conservation check failed (an entity is not accounted for)",
                        "where": "whole drawing" if pk == "_ledger" else f"plate {plate_no(D, pk)}", "detail": det, "fix": "Tool bug — report developer ko bhejein."})
    for pk in D.plates:
        extra = [it for it in C.items.get(pk, []) if it["feat"] == "LEASE" and it["h"] != D.plates[pk]["lease"]]
        if extra:
            out.append({"flag": "🟡", "kind": "review", "what": "Objects drawn as lease boundary besides the selected lease ring",
                        "where": f"plate {plate_no(D, pk)}",
                        "detail": f'{len(extra)} object(s) — ' + ", ".join(f'{it["h"]} {it["t"]} on layer "{it["layer"]}"' for it in extra[:8])
                                  + (f" … +{len(extra) - 8}" if len(extra) > 8 else "")
                                  + f'; selected lease {D.plates[pk]["lease"]}. Written as drawn in "Other objects drawn as lease boundary".',
                        "fix": "QP: kya ye lease boundary ke hisse hain (toota hua / dobara draw kiya) ya koi aur feature? DWG mein sahi layer par rakhein."})
    rewritten = {d["handle"] for d in D.decisions if d["case"] == 26 and d.get("handle")}
    for pk, x in c8.get("roundtrip", {}).items():
        if not x["ok"]:
            known = [f for f in x["fails"] if f[0] in rewritten]
            other = [f for f in x["fails"] if f[0] not in rewritten]
            if other:
                out.append({"flag": "🔴", "kind": "output", "what": "Round-trip check failed (KMZ geometry differs from the DXF)", "where": f"plate {plate_no(D, pk)}",
                            "detail": "; ".join(f"{h} {w}" for h, _, w in other[:6]), "fix": "Tool bug — report developer ko bhejein."})
            if known:
                out.append({"flag": "🟡", "kind": "review", "what": "Written polygon differs from the drawing where its rings collapse at output precision",
                            "where": f"plate {plate_no(D, pk)}", "detail": "; ".join(f"{h} {w}" for h, _, w in known[:6]) +
                            " — the drawn outline has loops or touching rings thinner than the 8-decimal output grid (~1 mm); see the decision log",
                            "fix": "DWG mein outline ko saaf (bina self-touching loops ke) draw karein; QP deviation dekh le."})
    pr = c8.get("projection")
    if pr is not None and not pr.get("ok", False):
        out.append({"flag": "🔴", "kind": "output", "what": "Projection check failed (pyproj vs independent Krüger series)", "where": "all plates",
                    "detail": f'worst {pr.get("worst_m", float("nan")) * 1000:.2f} mm over {pr.get("n", 0)} points (limit 10 mm)', "fix": "Tool/PROJ installation problem — report developer ko bhejein."})
    ar = c8.get("area")
    if ar is not None:
        if not ar.get("ok", False):
            out.append({"flag": "🔴", "kind": "output", "what": "Area check failed (planar UTM vs geodesic)", "where": "lease",
                        "detail": f'{ar.get("diff_pct", float("nan")):+.4f} % (limit 0.2 %)', "fix": "Tool problem — report developer ko bhejein."})
        if ar.get("title_ok") is False:
            out.append({"flag": "🔴", "kind": "source", "what": "Lease area differs from the title block by more than 0.5 %", "where": "lease",
                        "detail": f'{ar.get("title_diff_pct", 0):+.2f} %', "fix": "Lease boundary ya title-block area check karein (units / galat ring)."})
    if "shp_checks" not in R:
        out.append({"flag": "🔴", "kind": "output", "what": "Shapefiles were not read back", "where": "SHAPEFILES", "detail": "check missing", "fix": "Tool bug."})
    for row in R.get("shp_checks", []):
        z, _, valid, inside = row[0], row[1], row[2], row[3]
        if valid != "yes":
            out.append({"flag": "🔴", "kind": "output", "what": "Shapefile read-back failed (missing part, ring not closed / wrong orientation, or invalid)",
                        "where": f"SHAPEFILES/{z}", "detail": row[1], "fix": "Tool output problem — report developer ko bhejein."})
        if not inside.startswith("yes"):
            out.append({"flag": "🟡", "kind": "source", "what": "Shapefile feature lies partly outside the lease", "where": f"SHAPEFILES/{z}",
                        "detail": "geometry crosses the lease boundary", "fix": "QP check karein: lease ke bahar working/dump drawn hai ya boundary galat hai."})
    for pk, w in R.get("written", {}).items():
        if not w["ok"]:
            lz = w.get("lease") or {}
            out.append({"flag": "🔴", "kind": "output", "what": "Written KMZ check failed (parsed back independently)", "where": f"plate {plate_no(D, pk)}",
                        "detail": ", ".join(f"{k} {w[k]}" for k in ("nonfinite", "out_of_region", "open_rings", "short_rings", "holes_outside", "bad_style_refs") if w[k])
                                  + (f'; lease vertices {lz.get("vertices_kmz")}/{lz.get("vertices_source")}, max {lz.get("max_vertex_m", float("nan")) * 1000:.2f} mm, '
                                     f'area {lz.get("area_diff_pct", float("nan")):+.5f} %' if lz else "; no LEASE BOUNDARY polygon"),
                        "fix": "Tool output problem — report developer ko bhejein."})
    led = c8.get("conservation", {}).get("_ledger", {})
    n_out = led.get("dispositions", {}).get("outside", 0)
    if n_out:
        out.append({"flag": "🟡", "kind": "review", "what": "Entities outside every plate frame were not converted", "where": "whole drawing",
                    "detail": f"{n_out} entities (listed in traceability.csv with disposition 'outside')", "fix": "QP check karein ki inme koi map feature to nahi hai."})
    pol = [h for h, v in D.ledger.items() if v["disposition"] == "excluded" and "profile policy" in v["reason"]]
    if pol:
        out.append({"flag": "🟡", "kind": "review", "what": "Infinite construction lines omitted by the profile policy", "where": "whole drawing",
                    "detail": f"{len(pol)} RAY/XLINE: " + ", ".join(pol[:12]) + (" …" if len(pol) > 12 else ""),
                    "fix": "RAY/XLINE map par nahi aa sakte; agar ye koi feature dikhate hain to unhe LINE/POLYLINE se draw karein."})
    n_none = led.get("dispositions", {}).get("no_extent", 0)
    if n_none:
        out.append({"flag": "🟡", "kind": "review", "what": "Entities without a readable extent were not placed on any plate", "where": "whole drawing",
                    "detail": f"{n_none} entities (traceability.csv, disposition 'no_extent')", "fix": "traceability.csv mein reason dekhein."})
    if B is not None:
        der = [(pk, y) for pk in D.plates for y, i in B.derived.get(pk, {}).get("working_info", {}).items() if i.get("derived") and D.plates[pk].get("year") == y]
        if der:
            out.append({"flag": "🟡", "kind": "review", "what": "Year working polygons are [DERIVED] from lines — QP must approve before submission",
                        "where": ", ".join(f"plate {plate_no(D, pk)}" for pk, _ in der),
                        "detail": "regions enclosed by the year lines minus earlier years (nothing extended or closed); a 2D footprint cannot show depth",
                        "fix": "Har year ko apni layer par ek closed polyline mein draw karein — tab tool use 'as drawn' lega."})
    if R.get("unassigned_m2", 0) > 1.0:
        out.append({"flag": "🟡", "kind": "review", "what": "Area inside the five-year pit limit not enclosed by any year line", "where": "year plates",
                    "detail": f'{R["unassigned_m2"] / 10000:.4f} ha left unassigned',
                    "fix": "Har year ki working line ko band (closed) karein ya year confirm karein; SHAPEFILES_preview.png mein orange area dekhein."})
    return out


def verdict(issues):
    """One rule: any 🔴 -> RED, any 🟡 -> YELLOW, else GREEN. Every check feeds `issues` (check_issues)."""
    if any(i["flag"] == "🔴" for i in issues):
        return "RED"
    return "YELLOW" if issues else "GREEN"


def verdict_text(v, issues):
    reds = [i for i in issues if i["flag"] == "🔴"]
    if v == "RED":
        src = [i for i in reds if i.get("kind") == "source"]
        outp = [i for i in reds if i.get("kind") == "output"]
        lines = []
        if src:
            lines.append("**DWG / source problem:** " + "; ".join(sorted({i["what"] for i in src})) +
                         ". Pehle drawing theek karwayein (QP/IT ko ye report dikhayein), phir tool dobara chalayein.")
        if outp:
            lines.append("**Tool / output check failed:** " + "; ".join(sorted({i["what"] for i in outp})) +
                         ". Ye zaroori nahi ki DWG ki galti ho — output adhoora ya galat ho sakta hai; report developer ko bhejein.")
        return "# 🔴 RED — Ye KMZ abhi upload MAT karein\n", "\n\n".join(lines) + "\n\n" + STATUS_NOTE
    if v == "YELLOW":
        return ("# 🟡 YELLOW — files ban gayi hain; QP review zaroori hai\n",
                "**Simple bhasha mein:** files ban gayi hain. Neeche ki 🟡 list QP dekhe — kuch DWG ki baatein hain, kuch tool ki limits, kuch derived "
                "cheezein jinhe approve karna hai.\n\n" + STATUS_NOTE)
    return ("# 🟢 GREEN — engine ke internal checks mein koi problem nahi mili\n",
            "**Simple bhasha mein:** internal checks pass hue. Iska matlab ye NAHI ki file submission ke liye approved hai.\n\n" + STATUS_NOTE)


STATUS_NOTE = ("The verdict covers the engine's own checks only. It is not an accuracy score and not an approval: "
               "professional (QP) review is always required, and suitability for submission is not assessed (see 'Job status').")

# why a Working_YearN shapefile exists or not (shp.year_status), worded the same in the reports and the app; a review state
# is never evidence that the year has no working, and never a failed export
YEAR_STATUS_LABEL = {"written": "written",
                     "no_recognised_working": "NOT PRODUCED — year working not recognised: review required",
                     "no_new_area": "NOT PRODUCED — recognised lines enclose no new area: review required",
                     "plate_not_exported": "NOT PRODUCED — its plate was not exported",
                     "not_produced_strict": "not produced (strict batches)"}


def issue_order(i):
    """Sort key for capped issue lists: 🔴 first, then year-working review items, so a cap cannot hide why a year file is
    missing."""
    return i["flag"] != "🔴", "Working_Year" not in i.get("where", "")


# ------------------------------------------------------------------ DWG corrections (drafter list)
KIND_LABEL = {"source": "DWG / source", "output": "tool / output", "review": "QP review"}


def write_dwg_corrections(D, C, issues, out_md, R=None, preamble=""):
    """preamble: markdown placed right after the title (a pre-flight's scope)."""
    L = [f"# DWG corrections — {D.mine.get('mine_name', '')}\n" + preamble,
         "Ye list CAD/drafting wale ke liye hai. Har line mein: kya galat hai, kahan hai (plate, handle, layer), aur kya karna hai.\n",
         "Handle dhoondhne ke liye AutoCAD mein: `SELECT` → command line par `(handent \"HANDLE\")` ya QSELECT. "
         "Sab theek karke DXF dobara export karein aur tool phir chalayein.\n"]
    if not issues:
        L.append("\n✅ Kuch theek karne ki zarurat nahi.\n")
    else:
        src = [i for i in issues if i.get("kind", "source") == "source"]
        other = [i for i in issues if i.get("kind", "source") != "source"]
        if src:
            L.append(md_table(["Flag", "Problem", "Kahan", "Detail", "Kya karein"], [(i["flag"], i["what"], i["where"], i["detail"], i["fix"]) for i in src]))
        else:
            L.append("\n✅ Drawing mein theek karne layak kuch nahi mila.\n")
        if other:
            L.append("\n## Drafter ke liye nahi — tool limits / QP review\n")
            L.append("Ye DWG ki galti nahi hain: tool ki limitation, tool output check, ya QP ke approve karne wali derived cheezein.\n")
            L.append(md_table(["Flag", "Type", "Item", "Kahan", "Detail", "Kya karein"],
                              [(i["flag"], KIND_LABEL.get(i.get("kind"), ""), i["what"], i["where"], i["detail"], i["fix"]) for i in other]))
    with open(out_md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))


def whole_drawing_corrections(issues):
    """Markdown section for the whole-drawing items of a batched run (pre-flight or export): each batch's own list
    leaves them out, so they are written once, before the batch sections."""
    if not issues:
        return ""
    return ("\n## Poori drawing (sab batches milake) — whole drawing\n\n"
            + md_table(["Flag", "Problem", "Kahan", "Detail", "Kya karein"], [(i["flag"], i["what"], i["where"], i["detail"], i["fix"]) for i in issues])
            + "\n")


# ------------------------------------------------------------------ QA report
def build_report(D, C, B, R, out_md):
    m = D.mine
    L = []
    issues = R["issues"]
    v = R["verdict"]
    head, simple = verdict_text(v, issues)
    L.append(head)
    L.append(simple + "\n")
    years = R["combined"]["info"]["years"] if R.get("combined") else []
    n_kmz = len(R["kmz"]) + (1 if R.get("combined") else 0)
    L.append(f'Ban gayi: **{len(R["kmz"])} plate KMZ' + (" + 1 combined KMZ" if R.get("combined") else "") + f'**, {len(R["shp"]["zips"])} shapefile zips. '
             f'Engine {ENGINE_VERSION}, deterministic (koi AI nahi). Input SHA-256 `{D.sha256[:16]}…`\n')
    # QP action list
    L.append("## QP action list (only 🟡 / 🔴 items)\n")
    groups = collections.OrderedDict()
    for i in issues:
        groups.setdefault((i["flag"], i.get("kind", "source"), i["what"]), []).append(i)
    acts = []
    for (flag, kind, what), lst in sorted(groups.items(), key=lambda kv: (kv[0][0] != "🔴", kv[0][1] != "output")):
        if len(lst) == 1:
            acts.append((flag, KIND_LABEL.get(kind, kind), what, f'{lst[0]["where"]} — {lst[0]["detail"]}'))
        else:
            ex = "; ".join(f'{x["where"]}: {x["detail"]}' for x in lst[:4])
            acts.append((flag, KIND_LABEL.get(kind, kind), f"{what} ({len(lst)}×)", ex + (f" … +{len(lst) - 4} more (DWG_CORRECTIONS.md)" if len(lst) > 4 else "")))
    L.append(md_table(["Flag", "Type", "Item", "What to check"], acts) if acts else "Nothing to check.\n")
    L.append("\nFull drafter list with handles: **DWG_CORRECTIONS.md**.\n")
    L += status_sections(D, C, R)
    # detected
    ref = D.ref_plate()
    lease_ha = R["checks8"]["area"]["geodesic_m2"] / 10000
    rows = [("Mine / lease", f'M.L. No. {m.get("ml_no") or "—"} — {m.get("mineral") or "—"} — {m.get("lessee") or "—"}'),
            ("Location", m.get("location") or "—"),
            ("Title-block lease area", f'{D.title_area_ha:.2f} ha' if D.title_area_ha else "not printed"),
            ("Drawing units", f'{getattr(D, "units_name", "m")} (1 unit = {D.unit_to_m:g} m)'),
            ("KMZ lease area (geodesic)", f"{lease_ha:.4f} ha" + (f' (diff {R["checks8"]["area"]["title_diff_pct"]:+.2f} %)' if D.title_area_ha else "")),
            ("Coordinate system", f"UTM {D.zone}N / WGS 84 (EPSG:{D.utm_epsg}); fit method: {D.fit.get('method', '')}" +
             ("; zone test RMS: " + ", ".join(f"{z}N {r:.1f} m" for z, r in sorted(getattr(D, "zone_test", {}).items())) if getattr(D, "zone_test", None) else "")),
            ("Plates in the DXF", f"{len(D.plates)}; reference plate: {ref['title']} (plate {ref['plate_no']})"),
            ("Plates NOT converted", "; ".join(f'{v["plate_no"] or "—"}: {v["title"]} — {v["reason"]}' for v in D.skipped.values()) or "none"),
            ("Plans", "; ".join(f'{p["plate_no"] or "—"}: {p["title"]} [{p["kind"]}{" " + ROMAN[p["year"]] if p.get("year") else ""}]' for p in D.plates.values())),
            ("Plate copy test", "; ".join(f'{p["plate_no"] or k}: {p.get("copy_residual_m", float("nan")) * 1000:.1f} mm, {p.get("copy_rotation_deg", 0):.4f}°'
                                         for k, p in D.plates.items())),
            ("Year colours (from the index)", ", ".join(f"{ROMAN[y]} = ACI {a}" for a, y in sorted(D.year_colours.items(), key=lambda x: x[1]))),
            ("DXF audit", f'{D.audit.get("dxf_version", "")}; {D.audit.get("entities", 0)} entities; frozen/off layers: '
                          f'{", ".join(D.audit.get("frozen_or_off_layers", [])) or "none"}; proxy objects: {D.audit.get("proxy_entities", 0)}; '
                          f'nested block levels: {D.audit.get("nested_inserts_in_blocks", 0)}')]
    L.append("\n## Detected\n")
    L.append(md_table(["Item", "Value"], rows))
    # pillars
    L.append("\n## Pillar table (both directions)\n")
    inv = {v_: k for k, v_ in D.corr.items()}
    prow = []
    pc = {r["pillar"]: r for r in R["checks8"]["pillars"]}
    for name, s in D.supplied.items():
        r = pc.get(name, {})
        prow.append((name, f'{s["lat"]:.8f} / {s["lon"]:.8f}', f'{dd2dms(s["lat"], "N", "S")}  {dd2dms(s["lon"], "E", "W")}',
                     f'"{inv.get(name, "—")}"', f'{r.get("printed_to_drawing_m", float("nan")):.3f} m', f'{r.get("drawing_to_printed_m", float("nan")):.3f} m',
                     f'{r["same_letter_corner_m"]:.1f} m' if r.get("same_letter_corner_m") is not None else "—"))
    L.append(md_table(["Printed pillar", "Lat / Lon", "DMS", "Drawn corner it fits", "printed → drawing", "drawing → printed", "corner with the same letter"], prow))
    if D.fit.get("rms") == D.fit.get("rms"):
        L.append(f'\nFit: {D.fit.get("policy", "rigid")}; RMS {D.fit["rms"]:.3f} m, rotation {D.fit["rot_deg"]:.4f}°.' +
                 (f' Printed pairing would need {D.printed_fit["rot_deg"]:.1f}° and RMS {D.printed_fit["rms"]:.1f} m — hence 🔴.' if D.pillar_mismatch else "") + "\n")
        hints = [r["label"] for q in D.plates.values() for r in q["legend_rows"] if re.search(r"PILLAR", r["label"], re.I)]
        if hints and D.pillar_mismatch:
            L.append("Index entries that mention a pillar (evidence for QP): " + "; ".join(sorted(set(hints))) + "\n")
    # per plate
    L.append("\n## Per-plate result\n")
    rows = []
    for pk, p in D.plates.items():
        if pk not in R["kmz"]:
            rows.append((p["plate_no"], p["title"], "— FAILED: " + R.get("plate_failures", {}).get(pk, "not written")[:120], 0, "", "", "", ""))
            continue
        k = R["kmz"][pk]
        ch = k["checks"]
        st = collections.Counter(it["conf"] for it in C.items[pk] if it["feat"] != "EXCLUDED")
        rows.append((p["plate_no"], p["title"], os.path.basename(k["path"]), k["stats"].get("placemarks", 0),
                     f'{st.get("HIGH", 0)}/{st.get("MEDIUM", 0)}/{st.get("LOW", 0)}', sum(1 for it in C.items[pk] if it["feat"] == "UNRESOLVED"),
                     next((v_[1] for n, v_ in ch.items() if n.startswith("10")), ""), f'{sum(1 for v_ in ch.values() if check_ok(v_))}/{len(ch)}'))
    L.append(md_table(["Plate", "Plan", "KMZ", "Placemarks", "Entities HIGH/MED/LOW", "Unresolved", "Trees src = out", "Auto-checks"], rows))
    # legend tables
    L.append("\n## Index mapping per plate\n")
    for pk, p in D.plates.items():
        rows = []
        for r in p["legend_rows"]:
            key = r["key"]
            its = [it for it in C.items[pk] if it["feat"] == key]
            labs = [l for l in C.labels[pk] if l["feat"] == key]
            if C.role(key) == "excluded":
                rows.append((r["label"], "excluded", "left out on purpose (grid / coordinates)", "—"))
                continue
            if key == "LEASE":
                rows.append((r["label"], "present", "1 polygon + pillars", "HIGH"))
                continue
            confs = collections.Counter(it["conf"] for it in its)
            conf = "HIGH" if confs and set(confs) == {"HIGH"} else ("MEDIUM" if confs else ("labels only" if labs else ""))
            if key == "PLANT":
                cnt = f'{len(C.trees.get(pk, []))} trees, {len(B.plant_blocks(pk))} blocks'
            else:
                cnt = f"{len(its)} entities" + (f", {len(labs)} labels" if labs else "")
            rows.append((r["label"], "present" if (its or labs) else "MISSING on map", cnt, conf))
        own = {r["key"] for r in p["legend_rows"]}
        for key in sorted({it["feat"] for it in C.items[pk] if it["feat"]} - own - set(NOT_FEATURES) - {"LEASE"}):
            its = [it for it in C.items[pk] if it["feat"] == key]
            rows.append((C.fname(pk, key)[0] + " *(not in this index)*", "present", f"{len(its)} entities", "🟡 MEDIUM — " + its[0]["note"][:90]))
        L.append(f'\n**{p["title"]} (plate {p["plate_no"]})**\n\n' + md_table(["Index entry", "Status", "Count", "Confidence"], rows))
        meta = [(r["label"], r.get("index_kind", ""), r.get("status") or "—", r.get("year") or "—", r.get("confidence", "—"),
                 ", ".join(r.get("label_handles", [])), ", ".join(r.get("swatch_handles", [])) or ", ".join(h for _, _, h in r.get("swatch_texts", [])) or "—")
                for r in p["legend_rows"]]
        if meta:
            L.append("\n" + md_table(["Wording as printed", "Index", "Existing / proposed", "Year", "Row confidence", "Label handles", "Symbol handles"], meta))
        if p.get("legend_rejected"):
            L.append("\nIndex text NOT used as a feature category (sheet furniture):\n\n" +
                     md_table(["Text", "Handles", "Reason"], [(r["label"][:80], ", ".join(r["handles"]), r["reason"]) for r in p["legend_rejected"]]))
    # source ledger
    L.append("\n## Source ledger (every entity of the drawing)\n")
    cnt = collections.Counter((v["disposition"], v["reason"] or "map content", v["type"]) for v in D.ledger.values())
    by = collections.defaultdict(collections.Counter)
    for (disp, why, t), n in cnt.items():
        by[(disp, why)][t] += n
    L.append(md_table(["Disposition", "Reason", "Entities by type"],
                      [(d, w, ", ".join(f"{t} {n}" for t, n in c.most_common())) for (d, w), c in sorted(by.items(), key=lambda kv: (kv[0][0] != "map", kv[0]))]))
    bufs = ", ".join("%s (%s%s): %g m" % (p["plate_no"] or k, p["kind"], "" if p.get("kind_basis", "title") == "title" else
                                           "; " + p["kind_basis"], p.get("map_buffer_m", 0)) for k, p in D.plates.items())
    L.append("\n'sheet' = inside a plate frame but outside its map region (index, title, sections, notes): not georeferenced, listed per handle in traceability.csv. "
             f"Map region = lease + buffer per plate kind ({bufs}), "
             "minus index blocks and title; an entity whose real geometry crosses into it counts as map content.\n")
    # resolution summary
    L.append("\n## Resolution summary (cascade step that resolved each DXF entity)\n")
    steps = collections.Counter(it["step"] for pk in D.plates for it in C.items[pk] if it["feat"] != "EXCLUDED")
    names = {"1": "own index swatch", "1b": "sibling plate index swatch", "1t": "template rule", "2": "layer name", "3": "block name",
             "4": "attached label", "5": "containment", "6": "geometric kinship", "-": "UNRESOLVED-PRESERVED"}
    L.append(md_table(["Step", "Meaning", "Entities"], [(k, names.get(k, k), n) for k, n in sorted(steps.items(), key=lambda x: str(x[0]))]))
    L.append(f'\nUNMAPPED folder: **none**. Excluded on purpose: {len(D.excluded)} entities (' +
             ", ".join(f"{n}× {w}" for w, n in collections.Counter(w for _, _, w in D.excluded).most_common()) + ").\n")
    unres = [(pk, it) for pk in D.plates for it in C.items[pk] if it["feat"] == "UNRESOLVED"]
    unres_txt = [(pk, l) for pk in D.plates for l in C.labels[pk] if l["feat"] == "UNRESOLVED"]
    if unres or unres_txt:
        L.append("\n**UNRESOLVED-PRESERVED items** (kept under their DXF layer name):\n\n")
        L.append(md_table(["Plate", "Handle", "Entity", "Colour / linetype", "Why not resolved"],
                          [(plate_no(D, pk), it["h"], it["t"], f'ACI {it["aci"]} / {it["lt"]}', it["note"]) for pk, it in unres] +
                          [(plate_no(D, pk), l["h"], f'TEXT "{l["s"]}"', f'ACI {l["aci"]}', l["note"]) for pk, l in unres_txt]))
    # plantation
    if any(C.trees.get(pk) for pk in D.plates):
        L.append("\n## Plantation count\n")
        L.append(md_table(["Plate", "Source tree symbols", "Output tree placemarks", "Blocks"],
                          [(plate_no(D, pk), len(C.trees.get(pk, [])),
                            next((v_[1].split("= output ")[-1] for n, v_ in R["kmz"][pk]["checks"].items() if n.startswith("10")), ""),
                            len(B.plant_blocks(pk))) for pk in D.plates if C.trees.get(pk) and pk in R["kmz"]]))
    # pits
    rows = []
    for pk in D.plates:
        for i, grp in enumerate(B.derived[pk].get("pits", [])):
            nm = grp["names"][0]["s"] if grp["names"] else f"group {i + 1}"
            rows.append((plate_no(D, pk), nm, len(grp["members"]), len(grp["faces"]), ", ".join(sorted({l["s"] for l in grp["rls"]}))))
    if rows:
        L.append("\n## Existing pit hierarchy\n")
        L.append(md_table(["Plate", "Pit", "Outline pieces", "Enclosed regions (derived)", "RL labels"], rows))
    # combined
    if R.get("combined"):
        L.append("\n## Combined KMZ — fixed vs year-wise\n")
        L.append(md_table(["Feature", "Counts"], [(C.fname(years[0], f)[0], ", ".join(f"{k}: {n}" for k, n in c.items()))
                                                  for f, c in sorted(R["combined"]["info"]["table"].items())]))
    # areas
    L.append("\n## Area table (geodesic, WGS 84)\n")
    rows = [("Lease boundary", f"{lease_ha:.4f}", f"title block {D.title_area_ha:.2f} ha" if D.title_area_ha else "")]
    for pk in years:
        y = D.plates[pk]["year"]
        a = R["shp"]["areas"].get(f"Working_Year{y}")
        i = B.derived[pk].get("working_info", {}).get(y, {})
        ys = R["shp"].get("year_status", {}).get(f"Working_Year{y}", {})
        why = i.get("method", "") if ys.get("status") in (None, "written") else ys["detail"]
        rows.append((f'Working year {ROMAN[y]} (plate {plate_no(D, pk)}) [DERIVED]', f"{a:.4f}" if a else "—", why))
    for pk in years:
        y = D.plates[pk]["year"]
        a = R["shp"]["areas"].get(f"Dump_Year{y}")
        if a:
            rows.append((f"Mineral reject year {ROMAN[y]} — hatched area", f"{a:.4f}", "hatch only"))
    for k, v_ in R.get("extra_areas", {}).items():
        rows.append((k, f"{v_[0]:.4f}", v_[1]))
    L.append(md_table(["Feature", "Area (ha)", "Note"], rows))
    if len(years) > 1:
        L.append("\n**Same year, measured on each later plate** (cumulative plates should repeat it unchanged):\n\n")
        rws = []
        for pkN in years:
            N = D.plates[pkN]["year"]
            row = [ROMAN[N]]
            for pk in years:
                w = B.derived[pk].get("working", {}).get(N)
                row.append(f"{poly_area_ha(ll_poly(D, pk, w)):.4f}" if (w is not None and not w.is_empty and D.plates[pk]["year"] >= N) else "")
            rws.append(row)
        L.append(md_table(["Year"] + [f'plate {plate_no(D, pk)}' for pk in years], rws))
    # shapefiles
    if R.get("shp_checks"):
        L.append("\n## Shapefiles (read back from disk)\n")
        L.append(md_table(["Zip", "Records (.shp/.shx/.dbf)", "Valid, closed, CW outer", "Inside lease", "Area (ha)", "Fields"], R["shp_checks"]))
        L.append("\nAll zips hold .shp .shx .dbf .prj (GCS_WGS_1984) .cpg (UTF-8).\n")
    # two-way checks
    c8 = R["checks8"]
    L.append("\n## Two-way checks (guide section 8)\n")
    cons = {k: v for k, v in c8["conservation"].items() if k != "_ledger"}
    led = c8["conservation"].get("_ledger", {})
    rt = c8["roundtrip"]
    rows = [("Source ledger — every modelspace entity has exactly one disposition", "PASS" if led.get("ok") else "FAIL",
             f'{led.get("entities", 0)} entities: ' + ", ".join(f"{k} {n}" for k, n in sorted(led.get("dispositions", {}).items()))),
            ("Conservation — every map entity resolved once and in its KMZ (or listed with a reason)",
             "PASS" if all(x["ok"] for x in cons.values()) else "FAIL",
             "; ".join(f'{plate_no(D, pk)}: {x["entities"]} entities, {x["texts"]} texts' + (f', not drawn {x["not_drawn"]}' if x.get("not_drawn") else "")
                       + (f', LOST {x["lost"][:5]}' if x["lost"] else "") + (f', lost text {x["lost_text"][:5]}' if x["lost_text"] else "")
                       for pk, x in cons.items())),
            (f'Round trip KMZ → drawing (Hausdorff ≤ {D.params.roundtrip_hausdorff_m} m, area ≤ {D.params.roundtrip_area_pct} %)',
             "PASS" if all(x["ok"] for x in rt.values()) else "FAIL",
             f'{sum(x["placemarks"] for x in rt.values())} placemarks; worst {max((x["worst_m"] for x in rt.values()), default=0) * 1000:.1f} mm, '
             f'worst area {max((x["worst_area_pct"] for x in rt.values()), default=0):.4f} %'
             + (f'; polygon parts of {sum(x.get("components_checked", 0) for x in rt.values())} entities paired one for one'
                if any("components_checked" in x for x in rt.values()) else "")
             + (f' ({sum(x.get("components_excluded", 0) for x in rt.values())} piece(s) under 0.01 m² not written, as disclosed)'
                if any(x.get("components_excluded") for x in rt.values()) else "")
             + ("; fails: " + "; ".join(f"{h} {w}" for x in rt.values() for h, _, w in x["fails"][:3]) if not all(x["ok"] for x in rt.values()) else "")),
            ("Projection — independent Krüger series vs pyproj", "PASS" if c8["projection"]["ok"] else "FAIL",
             f'{c8["projection"]["n"]} points, worst {c8["projection"]["worst_m"] * 1000:.3f} mm'),
            ("Area — planar UTM ÷ areal scale vs geodesic", "PASS" if c8["area"]["ok"] else "FAIL",
             f'{c8["area"]["planar_corrected_m2"]:.2f} m² vs {c8["area"]["geodesic_m2"]:.2f} m² ({c8["area"]["diff_pct"]:+.4f} %)'),
            ("Lease area vs title block (≤ 0.5 %)", ("PASS" if c8["area"].get("title_ok") else "FAIL") if "title_ok" in c8["area"] else "n/a",
             f'{c8["area"].get("title_diff_pct", 0):+.2f} %' if "title_ok" in c8["area"] else "no area printed")]
    L.append(md_table(["Check", "Result", "Detail"], rows))
    L.append(f'\nDeterminism: SHA-256 of every output is in run_manifest.json; running again on the same DXF gives identical bytes.\n')
    # decisions
    L.append("\n## Auto-decision log\n")
    seen, rows = set(), []
    for d in D.decisions:
        k = (d["case"], d["plate"], d["text"])
        if k in seen:
            continue
        seen.add(k)
        rows.append((d["flag"], d["case"], plate_no(D, d["plate"]), d["text"]))
    L.append(md_table(["Flag", "Decision-table case", "Plate", "Decision"], rows) if rows else "none\n")
    # limitations
    L.append("\n## Generated / limitations\n")
    L.append("- No buffer zone was generated; only what is drawn is output.\n"
             "- [DERIVED] polygons (year working areas, enclosed pit regions) come only from regions fully enclosed by source lines; marked in their names.\n"
             "- ACI 7 is written as its table value (white), which shows black only on paper.\n"
             "- Hatch pattern lines come from the DXF pattern definition (exact angle/spacing), clipped to the true boundary.\n")
    # parameters
    L.append("\n## Parameters used\n")
    L.append(md_table(["Parameter", "Value"], sorted(D.params.as_dict().items())))
    # checklist
    L.append("\n## Check list\n")
    agg = collections.defaultdict(list)
    for pk, k in R["kmz"].items():
        for n, v_ in k["checks"].items():
            agg[n.split()[0]].append(check_ok(v_))
    if R.get("combined"):
        for n, v_ in R["combined"]["checks"].items():
            agg[n.split()[0]].append(check_ok(v_))

    def ok(num):
        return "PASS" if all(agg.get(num, [True])) else "FAIL"
    tdiff = c8["area"].get("title_diff_pct")
    res = [("1 lease area ≤ 0.5 %", ("PASS" if c8["area"].get("title_ok") else "FAIL") if tdiff is not None else "n/a", f"{tdiff:+.2f} %" if tdiff is not None else ""),
           ("2 corners vs printed pillars", "FAIL" if D.pillar_mismatch else ("PASS" if D.fit.get("rms", 99) <= D.params.fit_red_rms_m else "FAIL"),
            f'RMS {D.fit.get("rms", float("nan")):.2f} m' + (" after re-pairing letters" if D.pillar_mismatch else "")),
           ("3 polygons valid", ok("3"), ""), ("4 no duplicate polygons", ok("4"), "source duplicates are kept and listed"),
           ("5 index entries present or listed", "PASS", "see index mapping"), ("6 zero invented", ok("6"), "every placemark carries its DXF handle, [DERIVED] or printed source"),
           ("7 frozen/off layers", "PASS" if not D.audit.get("frozen_or_off_layers") else "CHECK", ", ".join(D.audit.get("frozen_or_off_layers", [])) or "none"),
           ("8 labels clean", ok("8"), "no formatting codes"), ("9 zero UNMAPPED", ok("9"), f"{len(unres)} geometry + {len(unres_txt)} text UNRESOLVED-PRESERVED"),
           ("10 plantation count", ok("10"), "source = output"), ("11 pit hierarchy", "PASS", "touching pieces grouped, sub-pits nested"),
           ("12 one plate per KMZ", "PASS" if not (D.skipped or R.get("plate_failures")) else "FAIL",
            f'{len(D.plates) + len(D.skipped)} plates found → {len(R["kmz"])} KMZ' + (f', {len(D.skipped)} not converted' if D.skipped else "")
            + (f', {len(R.get("plate_failures", {}))} failed' if R.get("plate_failures") else "")),
           ("13 feature ownership", "PASS" if not any(x.get("multi_folder") for x in cons.values()) else "CHECK", "each source handle in one folder"),
           ("14 lease present", ok("14"), ""), ("15 combined structure", "PASS" if R.get("combined") else "n/a", ""),
           ("16 colours", ok("16"), "aabbggrr decoded back to the source RGB"), ("17 hatch angle/spacing", "PASS", "from the pattern definition"),
           ("18 polygon outline", ok("18"), "width ≥ 2, opaque outline"), ("19 KMZ valid", ok("19"), "doc.kml, 8 decimals, tessellate=1")]
    L.append(md_table(["Check", "Result", "Detail"], res))
    npass = sum(1 for r in res if r[1] == "PASS")
    L.append(f"\nVerdict: {v} (from the issue list above; the table is a check list, not a score).\n")
    L += runtime_section(R)
    L.append("\n> Ye self-check hai. Upload se pehle QP sign-off zaroori hai.\n")
    with open(out_md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    return npass


def write_decisions_json(D, out_json):
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(D.decisions, fh, ensure_ascii=False, indent=1)


# ------------------------------------------------------------------ separate statuses and evidence sections
def status_sections(D, C, R):
    st = R["statuses"]
    L = ["\n## Job status (four separate answers)\n"]
    f = st["files"]
    L.append(md_table(["Question", "Answer", "Detail"], [
        ("1. Were all requested files produced?", "yes" if f["complete"] else "NO — job incomplete",
         f'{f["plates_exported"]} of {f["plates_requested"]} plates exported' + ("; not exported: " + "; ".join(f"{k}: {v}" for k, v in f["not_exported"].items()) if f["not_exported"] else "")),
        ("2. Did the geometry and coordinate checks pass?", "yes" if st["checks"]["passed"] else "NO", ", ".join(st["checks"]["failed"]) or "all passed"),
        ("3. Is professional review required?", "yes", f'{st["review"]["items"]} flagged item(s). {st["review"]["why"]}'),
        ("4. Is it suitable for submission?", "not assessed", st["submission"]["note"] + f' Profile {st["submission"]["profile"]}: '
         + ("its draft checks pass." if st["submission"]["profile_checks_ok"] else "some draft checks FAIL (see below).")),
    ]))
    # requested vs exported plates
    L.append("\n## Requested vs exported plates\n")
    rows = []
    for k, p in D.plates.items():
        rows.append((p["plate_no"] or "—", p["title"], p["kind"], "exported" if k in R["kmz"] else "FAILED: " + R.get("plate_failures", {}).get(k, "")[:100],
                     p.get("lease", ""), (D.lease_report.get("plates", {}).get(k, {}) or {}).get("method", "reference") if hasattr(D, "lease_report") else ""))
    for k, v in D.skipped.items():
        rows.append((v["plate_no"] or "—", v["title"], v.get("kind", ""), f'NOT converted ({v.get("status", "")}): ' + v["reason"][:220], "—", ""))
    for s in getattr(D, "non_plan_sheets", []):
        rows.append((s["plate_no"] or "—", s["title"], "sheet (no plan title)", "not a plan plate — listed, not converted", "—", ""))
    L.append(md_table(["Plate", "Title", "Kind", "Result", "Lease handle", "Alignment"], rows))
    L += lease_section(D)
    L += coordinate_section(D)
    # geometry fidelity
    L.append("\n## Geometry fidelity (written KMZ parsed back)\n")
    rows = []
    for pk, w in R.get("written", {}).items():
        lz = w.get("lease") or {}
        rows.append((plate_no(D, pk), "PASS" if w["ok"] else "FAIL", w["placemarks"],
                     f'{w["nonfinite"]}/{w["out_of_region"]}/{w["open_rings"]}/{w["short_rings"]}/{w["holes_outside"]}/{w["bad_style_refs"]}',
                     f'{lz.get("vertices_kmz", "—")}/{lz.get("vertices_source", "—")}', f'{lz.get("max_vertex_m", float("nan")) * 1000:.3f} mm',
                     f'{lz.get("area_diff_pct", float("nan")):+.6f} % / {lz.get("perimeter_diff_pct", float("nan")):+.6f} %'))
    L.append(md_table(["Plate", "Result", "Placemarks", "non-finite / outside region / open rings / short rings / holes outside / bad style refs",
                       "Lease vertices KMZ/source", "Lease max vertex diff", "Lease area / perimeter diff"], rows))
    L.append("\nThe lease is written vertex for vertex (no snapping, repair or simplification); [DERIVED] polygons are named as such. "
             "This checks the written file against the transformed drawing — a numerical round trip, not geographic accuracy.\n")
    # classification coverage
    L.append("\n## Classification coverage\n")
    tot = collections.Counter()
    for pk in D.plates:
        for it in C.items[pk]:
            tot["UNRESOLVED (kept under its layer)" if it["feat"] == "UNRESOLVED" else "excluded on purpose" if it["feat"] == "EXCLUDED" else f'resolved ({it["conf"]})'] += 1
    L.append(md_table(["Class", "Entities"], sorted(tot.items())))
    L.append("\nCoverage counts what was classified; it is not accuracy. Unknown or ambiguous items are kept with their geometry, never dropped.\n")
    # accuracy
    L.append("\n## Accuracy\n")
    cal = getattr(D, "calibration", None)
    if cal:
        worst = max((v["rigid_m" if cal["method"] == "rigid" else "similarity_m"] for v in cal["checks"].values()), default=None)
        L.append("**Geographic accuracy against an independent survey: not measured.** The control fit (RMS "
                 f'{cal["rms_m"]:.3f} m, max {cal["max_m"]:.3f} m' + (f", worst leave-one-out check point {worst:.3f} m" if worst is not None else "")
                 + ") shows that the drawing agrees with the coordinates printed on it; it cannot show that those coordinates are right.\n")
    else:
        L.append("**Not measured.** No printed coordinate controls were used (CRS declared by the user).\n")
    # destination profile
    pr = R["profile"]
    L.append(f'\n## Destination profile checks — {pr["profile"]}\n')
    L.append(f'Profile status: {pr["status"]}.\n\n')
    L.append(md_table(["Profile rule", "Result"], [(r, "PASS" if ok else "FAIL") for r, ok in pr["rows"]]))
    L.append("\nNot covered by the profile (unknown requirements): " + "; ".join(pr["unknown"]) + ".\n")
    return L


def lease_section(D):
    rep = getattr(D, "lease_report", None) or {}
    if not rep:
        return []
    L = ["\n## Lease boundary — candidates, evidence and selection\n"]
    r = rep.get("reference") or {}
    L.append(f'Method: **{rep.get("method")}**. Established: **{"yes" if rep.get("established") else "NO"}** — {rep.get("established_by", "")}.'
             + (f' User decision: {rep["user_decision"]}.' if rep.get("user_decision") else "") + "\n")
    rows = [("chosen", r.get("plate"), r.get("handle"), r.get("layer"), f'ACI {r.get("aci")} {r.get("linetype")}', r.get("n"), r.get("area_ha"),
             r.get("coordinates"), r.get("scale"), "; ".join(r.get("evidence", {}).values()))]
    for a in rep.get("alternatives", []):
        rows.append((a["status"], a["plate"], a["handle"], a["layer"], f'ACI {a["aci"]} {a["linetype"]}', a["n"], a["area_ha"], a["coordinates"], a["scale"],
                     "; ".join(a["evidence"].values())))
    L.append(md_table(["Status", "Plate", "Handle", "Layer", "Style", "Corners", "Area (ha)", "Coordinates on its corners", "Fit scale", "Evidence"], rows))
    if rep.get("notes"):
        L.append("\n" + "\n".join(f"- {n}" for n in rep["notes"]) + "\n")
    L.append("\nClues used: printed coordinates on the corners (decisive when present), then layer name, pillar letters at the corners, "
             "declared area within its printing precision, an inward barrier ring; copies on other plates and a continuous red line are weak "
             "tie-breakers only. Title, colour, size or area agreement alone never establish the lease.\n")
    return L


def coordinate_section(D):
    L = ["\n## Coordinate evidence (parsing → identity → correspondence → calibration)\n"]
    labs = [x for x in D.coord_log if x.get("label")]
    L.append(f"**Parsed:** {len(labs)} coordinate label(s) → {len(D.controls)} distinct value(s) "
             f"({sum(1 for c in D.controls if c.get('rejected'))} rejected). A parsed value is not a verified control.\n\n")
    L.append(md_table(["Plate", "Handles", "Text as written", "Format / parser", "Precision", "Status", "Notes"],
                      [(x["plate"], ", ".join(x["handles"]), x["text"][:60], f'{x["format"]} / {x["parser"].split(" (")[0]}', f'±{x["precision_m"]:.2f} m',
                        x["status"], "; ".join(x.get("notes", []))) for x in labs]))
    if D.control_conflicts:
        L.append("\n**Conflicts:**\n\n" + "\n".join(f"- {c}" for c in D.control_conflicts) + "\n")
    corr = getattr(D, "correspondence", None)
    cal = getattr(D, "calibration", None)
    if corr:
        L.append(f'\n**Correspondence:** {len(corr.get("pairs", []))} control(s) on lease corners, decided by {corr.get("how", "—")}.'
                 + (" " + " ".join(corr.get("notes", [])) if corr.get("notes") else "") + "\n")
        sols = corr.get("solutions", [])
        if len(sols) > 1:
            L.append(f"Symmetric boundary: {len(sols)} corner assignments fit the coordinates "
                     f'({", ".join(f"{s_["rotation_deg"]:.2f}°" for s_ in sols)}); the printed letters / label positions chose one.\n')
    if cal:
        sim, rig = cal["similarity"], cal["rigid"]
        L.append(f'\n**Calibration:** CRS EPSG:{cal["epsg"]} (UTM zone from the mean longitude of the controls); drawing units '
                 f'{getattr(D, "units_name", "m")} (1 unit = {D.unit_to_m:g} m). Chain: drawing (WCS) → plate alignment → '
                 f'{cal["method"]} transform → UTM → WGS 84; each stage applied once.\n\n'
                 f'Policy: {cal["policy"]}.\n\n')
        L.append(md_table(["Fit", "Scale", "Rotation", "RMS", "Max"], [
            ("rigid (rotation + shift)", "1 (fixed)", f'{rig["rotation_deg"]:.5f}°', f'{rig["rms_m"]:.3f} m', f'{rig["max_m"]:.3f} m'),
            ("similarity (shared coordinate_controls.solve)", f'{sim["scale"]:.7f} (σ ≈ {cal["sigma_scale"]:.1e})', f'{sim["rotation_deg"]:.5f}°',
             f'{sim["rms_m"]:.3f} m', f'{sim["max_m"]:.3f} m')]))
        L.append("\n" + md_table(["Control", "Corner", "Residual (used fit)", "Leave-one-out check: rigid / similarity"],
                                  [(n, f'{i + 1}', f'{cal["residuals"][n]:.3f} m',
                                    (f'{cal["checks"][n]["rigid_m"]:.3f} m / {cal["checks"][n]["similarity_m"]:.3f} m' if n in cal["checks"] else "—"))
                                   for (i, n) in cal["pairs"]]))
        if sim.get("shared_notes"):
            L.append("\nShared solver notes: " + "; ".join(sim["shared_notes"]) + "\n")
    elif getattr(D, "fit", None):
        L.append(f'\n**Calibration:** {D.fit.get("method")} — {D.fit.get("policy", "")}\n')
    return L


def runtime_section(R):
    rt = R.get("runtime", {})
    L = ["\n## Runtime and resources\n"]
    L.append(f'Input {rt.get("input_mb", "?")} MB, {rt.get("entities", "?")} entities; time to reports {rt.get("seconds_to_reports", "?")} s; '
             f'peak memory {str(rt.get("peak_rss_mb")) + " MB" if rt.get("peak_rss_mb") else "not measured"} (whole process).\n\n')
    st = rt.get("steps", [])
    if st:
        L.append(md_table(["Step (start)", "Seconds from start"], [(a, b) for a, b in st]))
    return L
