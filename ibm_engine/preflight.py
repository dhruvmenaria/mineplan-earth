"""Guide 8.1 / 9: drafting-standard pre-flight checker. Runs on steps 1-9 only (no KMZ is written)
and lists violations by handle so the drafter can fix the DWG before conversion."""
from __future__ import annotations

import collections
import math
import re

from .util import ROMAN, hkey


def duplicates(D, C):
    """Entities drawn twice: same type and the same vertices (1 mm) on the same plate."""
    out = []
    for pk in D.plates:
        seen = collections.defaultdict(list)
        for it in C.items[pk]:
            if not it["geoms"] or it["feat"] in ("EXCLUDED",):
                continue
            key = [it["t"], it["aci"]]
            for k, g in it["geoms"]:
                pts = g["rings"] if k == "hatch" else [g]
                for r in pts:
                    q = [(round(x * D.unit_to_m, 3), round(y * D.unit_to_m, 3)) for x, y in r]
                    if len(q) > 2 and q[0] == q[-1]:
                        q = q[:-1]
                        i = q.index(min(q))
                        q = q[i:] + q[:i]
                    elif q and q[-1] < q[0]:
                        q = q[::-1]
                    key.append(tuple(q))
            seen[tuple(key)].append(it)
        for lst in seen.values():
            if len(lst) > 1:
                out.append((pk, sorted((x["h"] for x in lst), key=hkey), lst[0]))
    return out


def same_swatch_different_names(D):
    """The same swatch (all its main parts) listed under different features on different plates,
    e.g. one dashed road called PROP. ROAD on some plates and PROP. HAULAGE ROAD on others."""
    by = collections.defaultdict(lambda: collections.defaultdict(set))
    for pk, p in D.legend_plates():
        for r in p["legend_rows"]:
            parts = frozenset((sw["family"], tuple(sw["rgb"]), sw.get("lt_class"), sw.get("pattern"), sw.get("block"))
                              for sw in r["swatch"] if not (sw.get("frame") or sw.get("minor")))
            if not parts or r["key"] in ("GRID", "GEOCOORD"):
                continue
            by[parts][r["key"]].add((r["label"], p["plate_no"] or pk))
    out = []
    for parts, keys in by.items():
        if len(keys) > 1:
            names = {}
            for k, lst in keys.items():
                for lab, pl in lst:
                    names.setdefault(lab, set()).add(pl)
            out.append((sorted(parts, key=str)[0], {l: sorted(v) for l, v in sorted(names.items())}))
    return out


FINANCIAL_YEAR = re.compile(r"20\d\d\s*[-–]\s*\d\d")


def _map_entities(D):
    """(plate key, handle, layer) of every non-text map entity of the plates converted here, from the source ledger.
    The ledger also holds the entities read in tiles (batched mode), which a plate's raw list does not."""
    order = {k: i for i, k in enumerate(D.plates)}
    rows = [(v["plate"], h, v["layer"]) for h, v in D.ledger.items()
            if v["disposition"] == "map" and v["plate"] in order and v["type"] not in ("TEXT", "MTEXT")]
    return sorted(rows, key=lambda r: (order[r[0]], hkey(r[1])))


def drawing_facts(D):
    """Facts behind the whole-drawing drafting items, from one drawing or from one batch of a large drawing.
    A batch holds only part of the drawing, so batched callers combine every batch's facts (merge_facts) and list
    these items once (whole_drawing_issues) instead of reporting each batch's share as the whole drawing."""
    ents = _map_entities(D)
    return {"map_entities": len(ents), "on_layer0": sum(1 for _, _, layer in ents if layer == "0"),
            "pillar_block": any(e.dxftype() == "INSERT" and {a.dxf.tag.upper() for a in e.attribs} >= {"NAME", "LAT", "LON"}
                                for e in D.entities),
            "legend_block": any(e.dxftype() == "INSERT" and re.search(r"LEGEND|INDEX", e.dxf.name, re.I) for e in D.entities),
            "financial_years": any(FINANCIAL_YEAR.search(D.tstr(t)) for t in D.texts),
            "year_plates": any(p["kind"] == "year" for _, p in D.legend_plates())}


def merge_facts(facts):
    facts = list(facts)
    return {"map_entities": sum(f["map_entities"] for f in facts), "on_layer0": sum(f["on_layer0"] for f in facts),
            **{k: any(f[k] for f in facts) for k in ("pillar_block", "legend_block", "financial_years", "year_plates")}}


def layer0_issue(f):
    if f["map_entities"] and f["on_layer0"] / f["map_entities"] > 0.5:
        return [{"flag": "🟡", "what": "Drafting standard: features are not on named layers", "where": "all plates",
                 "detail": f'{f["on_layer0"]} of {f["map_entities"]} map entities are on layer "0" — the tool has to read colours and the index instead of layer names',
                 "fix": "Har index item ki apni layer banayein (LEASE_BDY, BARRIER_7_5, PIT_EXIST, WORK_Y1 … WORK_Y5, DUMP_Y1 …)."}]
    return []


def pillar_block_issue(f):
    if f["pillar_block"]:
        return []
    return [{"flag": "🟡", "what": "Drafting standard: pillars are loose texts", "where": "reference plate",
             "detail": "no pillar block with NAME / LAT / LON attributes was found; letters and coordinates are paired by distance",
             "fix": "Pillar ko block banayein jisme NAME, LAT, LON attributes hon — letter/coordinate mix-up nahi hoga."}]


def legend_block_issue(f):
    if f["legend_block"]:
        return []
    return [{"flag": "🟡", "what": "Drafting standard: index is loose entities", "where": "all plates",
             "detail": "the index is read by position (swatch left of label)", "fix": "Index ko block banayein (label attribute + swatch andar)."}]


def financial_years_issue(f):
    if not f["year_plates"] or f["financial_years"]:
        return []
    return [{"flag": "🟡", "what": "No financial years on the plates", "where": "year plates",  # guide 9
             "detail": "year folders are YEAR_1 … YEAR_N (I–N); financial years were not invented", "fix": "Year plates par 2026-27 jaisa financial year likhein."}]


def whole_drawing_issues(f):
    """The whole-drawing drafting items from combined facts (batched mode), in the single pass's order."""
    return layer0_issue(f) + pillar_block_issue(f) + legend_block_issue(f) + financial_years_issue(f)


def run_checks(D, C, B=None, whole=True):
    """-> list of issue dicts (flag, what, where, detail, fix).
    whole=False (one batch of a large drawing): the items that need the whole drawing's facts are left to the
    caller (drawing_facts / merge_facts / whole_drawing_issues)."""
    out = []
    facts = drawing_facts(D) if whole else None
    std = D.rules.get("drafting_standard", {})
    allowed = std.get("allowed_layers")
    if whole:
        out += layer0_issue(facts)
    if allowed:
        rx = [re.compile(a, re.I) for a in allowed]
        bad = [(pk, h, layer) for pk, h, layer in _map_entities(D) if not any(r.fullmatch(layer) for r in rx)]
        for pk, h, layer in bad[:200]:
            out.append({"flag": "🟡", "what": "Entity on a layer outside the drafting standard", "where": f'plate {D.plates[pk]["plate_no"]}, handle {h}',
                        "detail": f'layer "{layer}"', "fix": "Entity ko standard layer par le jaayein."})
    # each year's working as one closed polyline
    for pk, p in D.plates.items():
        if p["kind"] != "year" or not p.get("year"):
            continue
        y = p["year"]
        own = [it for it in C.items[pk] if it["feat"] == "WORKING" and it["year"] == y]
        open_ = [it for it in own if not it.get("closed")]
        if own and open_:
            out.append({"flag": "🟡", "what": f"Year {ROMAN[y]} working is not one closed polyline", "where": f'plate {p["plate_no"]}',
                        "detail": f"{len(open_)} open piece(s) of {len(own)}: " + ", ".join(it["h"] for it in open_[:12]) + (" …" if len(open_) > 12 else ""),
                        "fix": f"Year {ROMAN[y]} ki working ko ek closed polyline banayein (apni layer par) — derived area ki uncertainty khatam ho jaayegi."})
    # pillars as a block with NAME / LAT / LON attributes; legend as block
    if whole:
        out += pillar_block_issue(facts) + legend_block_issue(facts)
    # duplicates
    for pk, hs, it in duplicates(D, C):
        out.append({"flag": "🟡", "what": "Same entity drawn twice", "where": f'plate {D.plates[pk]["plate_no"]}',
                    "detail": f'{C.fname(pk, it["feat"])[0] if it["feat"] else it["t"]}: handles {" = ".join(hs)}', "fix": "OVERKILL chalayein / duplicate delete karein."})
    # same swatch, different names
    for sig, names in same_swatch_different_names(D):
        out.append({"flag": "🟡", "what": "Same symbol has different names on different plates", "where": "index",
                    "detail": "; ".join(f'"{n}" on plate(s) {", ".join(pl)}' for n, pl in names.items()) + f" (same swatch: {sig[0]}, RGB {sig[1]}, {sig[2]})",
                    "fix": "Ek feature = ek naam = ek layer, sab plates par."})
    # index entries with labels only (e.g. contours as RL text)
    for pk, p in D.plates.items():
        for r in p["legend_rows"]:
            if C.role(r["key"]) == "excluded" or r["key"] == "LEASE":
                continue
            n_it = sum(1 for it in C.items[pk] if it["feat"] == r["key"])
            n_lab = sum(1 for l in C.labels[pk] if l["feat"] == r["key"])
            if n_it == 0 and n_lab:
                out.append({"flag": "🟡", "what": "Index entry has only labels on the map", "where": f'plate {p["plate_no"]}',
                            "detail": f'{r["label"]}: 0 lines, {n_lab} labels', "fix": "Feature ki lines draw karein (contour ho to elevation ke saath)."})
            elif n_it == 0 and r["key"] != "PLANT":
                out.append({"flag": "🟡", "what": "Index entry not found on the map", "where": f'plate {p["plate_no"]}',
                            "detail": r["label"], "fix": "Feature draw karein ya index se hata dein."})
    # plate numbering: every converted plate (in batched mode this batch's and the context plates)
    nums = sorted({int(m.group(1)) for _, p in D.legend_plates() for m in [re.match(r"(\d+)", p["plate_no"] or "")] if m})
    gaps = [n for n in range(nums[0], nums[-1] + 1) if n not in nums] if nums else []
    if gaps:
        out.append({"flag": "🟡", "what": "Plate numbering has gaps", "where": "—", "detail": f'no plate {", ".join(map(str, gaps))}; plans were identified from their titles',
                    "fix": "Plate numbers check karein."})
    # year areas: deepening and redrawn years (needs the builder)
    if B is not None:
        years = sorted([k for k, p in D.plates.items() if p["kind"] == "year" and p.get("year")], key=lambda k: D.plates[k]["year"])
        from .shp import ll_poly
        from .util import poly_area_ha
        for pk in years:
            y = D.plates[pk]["year"]
            info = B.working_polygons(pk) and B.derived[pk]["working_info"].get(y)
            if info and info["method"].startswith("own closed ring"):
                out.append({"flag": "🟡", "what": f"Year {ROMAN[y]} lies inside an earlier year (deepening)", "where": f'plate {D.plates[pk]["plate_no"]}',
                            "detail": "it adds almost no new plan area, so its own closed ring is used and overlaps the earlier year",
                            "fix": "Layer naam / note mein deepening likhein."})
        for pkN in years:
            N = D.plates[pkN]["year"]
            a0 = None
            vals = []
            for pk in years:
                if D.plates[pk]["year"] < N:
                    continue
                w = B.working_polygons(pk).get(N)
                if w is None or w.is_empty:
                    continue
                a = poly_area_ha(ll_poly(D, pk, w))
                vals.append((D.plates[pk]["plate_no"] or pk, a))
            if len(vals) > 1 and max(a for _, a in vals) - min(a for _, a in vals) > max(0.001, 0.01 * vals[0][1]):
                out.append({"flag": "🟡", "what": f"Year {ROMAN[N]} lines redrawn on later plates", "where": "year plates",
                            "detail": ", ".join(f"plate {pl}: {a:.4f} ha" for pl, a in vals),
                            "fix": "Pehle ke years ki layers baad ki plates par bina badle copy karein."})
    return out
