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


def run_checks(D, C, B=None):
    """-> list of issue dicts (flag, what, where, detail, fix)."""
    out = []
    ents = [e for p in D.plates.values() for e in p["raw"]]
    on0 = sum(1 for e in ents if e.dxf.layer == "0")
    std = D.rules.get("drafting_standard", {})
    allowed = std.get("allowed_layers")
    if ents and on0 / len(ents) > 0.5:
        out.append({"flag": "🟡", "what": "Drafting standard: features are not on named layers", "where": "all plates",
                    "detail": f"{on0} of {len(ents)} map entities are on layer \"0\" — the tool has to read colours and the index instead of layer names",
                    "fix": "Har index item ki apni layer banayein (LEASE_BDY, BARRIER_7_5, PIT_EXIST, WORK_Y1 … WORK_Y5, DUMP_Y1 …)."})
    if allowed:
        rx = [re.compile(a, re.I) for a in allowed]
        bad = [(pk, e) for pk, p in D.plates.items() for e in p["raw"] if not any(r.fullmatch(e.dxf.layer) for r in rx)]
        for pk, e in bad[:200]:
            out.append({"flag": "🟡", "what": "Entity on a layer outside the drafting standard", "where": f'plate {D.plates[pk]["plate_no"]}, handle {e.dxf.handle}',
                        "detail": f'layer "{e.dxf.layer}"', "fix": "Entity ko standard layer par le jaayein."})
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
    # pillars as a block with NAME / LAT / LON attributes
    has_pillar_block = any(e.dxftype() == "INSERT" and {a.dxf.tag.upper() for a in e.attribs} >= {"NAME", "LAT", "LON"} for e in D.entities)
    if not has_pillar_block:
        out.append({"flag": "🟡", "what": "Drafting standard: pillars are loose texts", "where": "reference plate",
                    "detail": "no pillar block with NAME / LAT / LON attributes was found; letters and coordinates are paired by distance",
                    "fix": "Pillar ko block banayein jisme NAME, LAT, LON attributes hon — letter/coordinate mix-up nahi hoga."})
    # legend as block
    if not any(e.dxftype() == "INSERT" and re.search(r"LEGEND|INDEX", e.dxf.name, re.I) for e in D.entities):
        out.append({"flag": "🟡", "what": "Drafting standard: index is loose entities", "where": "all plates",
                    "detail": "the index is read by position (swatch left of label)", "fix": "Index ko block banayein (label attribute + swatch andar)."})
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
    # plate numbering
    nums = sorted({int(m.group(1)) for p in D.plates.values() for m in [re.match(r"(\d+)", p["plate_no"] or "")] if m})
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
