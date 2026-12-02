"""Step 11b: the PROPOSED ALL YEAR COMBINED KMZ.

Root: lease + pillars, proposed features identical on every year plate (FIXED, Hausdorff <= 0.5 m),
existing features from the first year plate (start of the plan period). Each YEAR folder holds only
that year's own working / reject / plantation block (from that year's plate, by year colour) plus
development first drawn on that plate. Year plates are cumulative, so earlier items are not repeated.
"""
from __future__ import annotations

import collections
import re

from shapely.affinity import affine_transform

from .features import F
from .util import ROMAN, BoundedCache


def _to_ref(D, pk, shp):
    Rp, tp = D.plates[pk]["to_ref"]
    return affine_transform(shp, [Rp[0][0], Rp[0][1], Rp[1][0], Rp[1][1], tp[0], tp[1]])


def build_combined(D, C, B, params, skip=frozenset()):
    years = sorted([k for k, p in D.plates.items() if p["kind"] == "year" and p.get("year") and p.get("to_ref") is not None and k not in skip],
                   key=lambda k: D.plates[k]["year"])
    if not years:
        return None, None
    u = D.unit_to_m_inv
    N = len(years)
    first = years[0]
    skip = {"LEASE", "PILLARPT", "EXCLUDED", "GRID", "GEOCOORD", None}
    # every item's shape in reference coordinates is needed for its length (the prefilter) and, for the few pairs
    # that pass it, for the Hausdorff test. Lengths are kept for all items; shapes are rebuilt on demand in a bounded
    # cache (the same transform of the same geometry: identical values) instead of keeping every year plate at once.
    def ref_shape(pk, it):
        shp = it["hpoly"].boundary if it["t"] == "HATCH" and it.get("hpoly") is not None else it["shape"]
        return _to_ref(D, pk, shp)
    shapes = BoundedCache(2048)
    lens = {}
    for pk in years:
        for it in C.items[pk]:
            lens[(pk, it["h"])] = ref_shape(pk, it).length

    def match(pk_a, it, pk_b):
        la = lens[(pk_a, it["h"])]
        sa = None
        for o in C.items[pk_b]:
            if o["feat"] != it["feat"] or o["t"] != it["t"]:
                continue
            if abs(la - lens[(pk_b, o["h"])]) > params.same_feature_length_m * u:
                continue
            sa = sa if sa is not None else shapes.get((pk_a, it["h"]), lambda: ref_shape(pk_a, it))
            sb = shapes.get((pk_b, o["h"]), lambda: ref_shape(pk_b, o))
            try:
                if sa.hausdorff_distance(sb) <= params.same_feature_hausdorff_m * u:
                    return o
            except Exception:
                continue
        return None
    table = collections.defaultdict(collections.Counter)
    fixed, yearwise = [], collections.defaultdict(list)
    for yi, pk in enumerate(years):
        for it in C.items[pk]:
            f = it["feat"]
            if f in skip or C.role(f) in ("existing", "year", "excluded"):
                continue
            if any(match(pk, it, pj) is not None for pj in years[:yi]):
                continue                     # introduced on an earlier plate
            chain, cur_pk, cur = True, pk, it
            for pk2 in years[yi + 1:]:
                m = match(cur_pk, cur, pk2)
                if m is None:
                    chain = False
                    break
                cur_pk, cur = pk2, m
            if yi == 0 and chain:
                fixed.append((pk, it))
                table[f]["FIXED"] += 1
            else:
                yearwise[yi + 1].append((pk, it))
                table[f][f"introduced Y{yi + 1}"] += 1
    root = F("PROPOSED ALL YEAR COMBINED",
             [("Plan", "Proposed all-year combined (built from plates " + ", ".join(D.plates[k]["plate_no"] or k for k in years) + ")"),
              ("Rule", "fixed and existing features once at top; each year folder holds only that year's own working and development, taken from that year's plate")],
             open_=1)
    t1 = B.plate_tree(first)
    root["children"].append(t1["children"][0])            # lease + pillars
    grp = collections.OrderedDict()
    for pk, it in fixed:
        name = it["layer"] if it["feat"] == "UNRESOLVED" else C.fname(pk, it["feat"])[0]
        grp.setdefault(name, F(name, [("Status", f"FIXED — identical (≤{params.same_feature_hausdorff_m} m) on all {N} year plates")]))
        nm = name if it["feat"] != "UNRESOLVED" else f'[UNRESOLVED — source layer: {it["layer"]}, entity: {it["t"]}, resolution cascade exhausted]'
        grp[name]["pms"] += B.item_pms(pk, it, nm)
    root["children"] += list(grp.values())
    for fol in t1["children"][1:]:
        if C.role(fol.get("_key")) == "existing":
            fol["desc"] = [("Status", f'EXISTING — taken from plate {D.plates[first]["plate_no"] or first} (start of the plan period); not repeated in year folders')]
            root["children"].append(fol)
    for yi, pk in enumerate(years):
        y = D.plates[pk]["year"]
        yf = F(f"YEAR_{y} ({ROMAN[y]} YEAR)", [("Source plate", f'{D.plates[pk]["title"]} — plate {D.plates[pk]["plate_no"]}'),
                                               ("Financial year", "not stated on the plates — not invented")])
        tree = B.plate_tree(pk)
        for fol in tree["children"][1:]:
            key = fol.get("_key")
            n0, in0 = C.fname(first, key) if key else (fol["name"], False)
            cname = n0 if in0 else fol["name"]
            if key in ("WORKING", "REJECT", "YWPL", "BACKFILL"):
                sub = [c for c in fol["children"] if c["name"] in (ROMAN[y], f"{ROMAN[y]} YEAR")]
                if sub:
                    yf["children"].append(F(cname, children=sub))
            elif key == "PLANT":
                sub = [c for c in fol["children"] if c.get("_year") == y]
                if sub:
                    yf["children"].append(F(cname, children=sub))
        grp = collections.OrderedDict()
        for pk2, it in yearwise[yi + 1]:
            if it["feat"] == "UNRESOLVED":
                name = it["layer"]
            else:
                n0, in0 = C.fname(first, it["feat"])
                name = n0 if in0 else C.fname(pk2, it["feat"])[0]
            grp.setdefault(name, F(name, [("Status", f'first appears on plate {D.plates[pk2]["plate_no"] or pk2}')]))
            nm = name if it["feat"] != "UNRESOLVED" else f'[UNRESOLVED — source layer: {it["layer"]}, entity: {it["t"]}, resolution cascade exhausted]'
            grp[name]["pms"] += B.item_pms(pk2, it, nm)
        yf["children"] += list(grp.values())
        root["children"].append(yf)
    return root, {"fixed": fixed, "yearwise": yearwise, "table": table, "years": years}
