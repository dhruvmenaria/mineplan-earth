"""Lease-boundary detection: candidates, evidence, selection — before any plate alignment.

Every closed polyline inside a plate frame is a candidate. The lease is chosen in two ways:

  A. coordinate correspondence (when the drawing prints >= 2 usable coordinates): the ring whose corners
     coincide with the printed coordinates (>= 3 explained, or 2 when only 2 exist), preferring a fit at
     true scale. Rings that fit only with a scale factor (e.g. a safety barrier drawn 7.5 m inside the
     lease) are kept as rejected alternatives with that reason.
  B. evidence ranking (no usable coordinates): independent clues — lease/boundary layer, pillar letters at
     >= 75 % of the corners, declared area within its printed rounding, an inward offset ring (barrier)
     inside it — plus weak clues (copies on other plates, continuous red line). The lease is 'established'
     only with >= 2 independent clues and no rival with as many; otherwise the choice is reported as NOT
     established (red) with the alternatives. Title, colour, size or area agreement alone never decide.

Every other plate then takes the candidate congruent with the reference lease (align.match_rings, bounded).
A plate with no congruent ring is not converted; its status, reason, candidates and the review action are
recorded. A mapping-file lease handle is applied as a recorded user decision.
"""
from __future__ import annotations

import collections
from collections.abc import Sequence
import math
import re

import numpy as np
from pyproj import Transformer
from shapely.geometry import Point, Polygon

from . import align, controls as CT
from .util import hkey, linetype_class, linetype_of, resolve_aci

STRONG = ("layer", "letters", "area", "barrier")


def _area_tolerance_ha(raw, value):
    """Half a unit of the last printed digit (4.9728 -> 0.00005 ha), at least 0.05 % of the value."""
    dec = len(raw.partition(".")[2]) if raw and "." in raw else 0
    return max(0.5 * 10 ** -dec, 0.0005 * value)


COMPACT_RING = 5000


class CompactRing(Sequence):
    """The vertices of a large candidate ring in two float arrays — 16 bytes a vertex instead of ~100 for a list of
    tuples — read back as exactly the same floats (as (x, y) tuples). Used for rings over COMPACT_RING vertices
    (dense village / survey outlines), so global analysis memory grows by 16 bytes per candidate vertex."""
    __slots__ = ("xs", "ys")

    def __init__(self, pts):
        from array import array
        self.xs = array("d", (p[0] for p in pts))
        self.ys = array("d", (p[1] for p in pts))

    def __len__(self):
        return len(self.xs)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return list(zip(self.xs[i], self.ys[i]))
        return (self.xs[i], self.ys[i])

    def __iter__(self):
        return zip(self.xs, self.ys)

    def __array__(self, dtype=None, copy=None):
        import numpy as np
        a = np.column_stack([np.frombuffer(self.xs, dtype=float), np.frombuffer(self.ys, dtype=float)])
        return a.astype(dtype) if dtype is not None else a

    def __deepcopy__(self, memo):
        c = CompactRing.__new__(CompactRing)
        c.xs, c.ys = self.xs[:], self.ys[:]
        return c

    def __reduce__(self):
        return (CompactRing, (list(self),))


def _compact(ring):
    return CompactRing(ring) if len(ring) > COMPACT_RING else ring


def collect(D):
    """Candidates per plate, in one pass over the closed polylines. Sets p['cands']."""
    from .source import dedup_ring, poly_points
    u = D.unit_to_m
    for p in D.plates.values():
        p["cands"] = []
    keys = list(D.plates)
    for e in D.entities:
        if e.dxftype() not in ("LWPOLYLINE", "POLYLINE"):
            continue
        pts, closed = poly_points(e)
        if not pts or len(pts) < 3:
            continue
        key = D.plate_at(pts[0], keys)
        if key is None or e.dxf.handle == D.plates[key]["frame"]:
            continue
        ring, gap = dedup_ring(pts, D.params.vertex_dedup_m)
        if len(ring) < 3 or not (closed or gap <= 0.02 * D.unit_to_m_inv):
            continue
        ring = _compact(ring)
        poly = Polygon(ring)
        if not poly.is_valid or poly.area * u * u < 100:
            continue
        D.plates[key]["cands"].append({
            "handle": e.dxf.handle, "layer": e.dxf.layer, "aci": resolve_aci(e, D.doc), "linetype": linetype_class(linetype_of(e, D.doc)),
            "ring": ring, "gap": gap, "poly": poly, "n": len(ring), "area_m2": poly.area * u * u, "perim_m": poly.length * u,
            "fp": align.fingerprint(ring, 2 if D.unit_to_m >= 0.5 else 0)})


def _letters_at(D, p, ring):
    S = D.rules["structural"]
    rx = re.compile(S.get("pillar_name_re", r"^[A-Z]$"))
    letters = [t for t in p["texts"] if rx.match(D.tstr(t))]
    lim = D.params.pillar_letter_to_vertex_m * 2
    if len(ring) * len(letters) > 20000:
        return _letters_at_large(D, ring, letters, lim)
    vl = []
    for v in ring:
        best = None
        for t in letters:
            d = math.dist(v, D.tpos(t)) * D.unit_to_m
            if d <= lim and (best is None or d < best[0]):
                best = (d, D.tstr(t))
        vl.append(best[1] if best else None)
    return vl


def _letters_at_large(D, ring, letters, lim):
    """The same answer as the loop above for rings with many vertices: numpy finds, block by block, the letters that
    can be within the limit (with a small margin); the exact loop then runs over those letters only, in the same
    order, so distances, ties and the limit are decided exactly as before. Memory per block stays ~16 MB."""
    import numpy as np
    pos = [D.tpos(t) for t in letters]
    L = np.asarray(pos, float).reshape(-1, 2)
    names = [D.tstr(t) for t in letters]
    u = D.unit_to_m
    reach = (lim / u) * (1 + 1e-6) + 1e-9
    R = np.asarray(ring, float).reshape(-1, 2)
    step = max(1, 2_000_000 // max(1, len(letters)))
    vl = []
    for a in range(0, len(R), step):
        blk = R[a:a + step]
        near = (np.abs(blk[:, None, 0] - L[None, :, 0]) <= reach) & (np.abs(blk[:, None, 1] - L[None, :, 1]) <= reach)
        for i in range(len(blk)):
            idx = np.flatnonzero(near[i])
            if not len(idx):
                vl.append(None)
                continue
            v = ring[a + i]
            best = None
            for j in idx:
                d = math.dist(v, pos[j]) * u
                if d <= lim and (best is None or d < best[0]):
                    best = (d, names[j])
            vl.append(best[1] if best else None)
    return vl


def _evidence(D):
    """Clues for every candidate (recorded whether or not they are used)."""
    S = D.rules["structural"]
    layer_rx = re.compile(S.get("lease_layer_re", r"LEASE|M\.?L\.?\s*BOUND|ML_?BOUND|BOUNDARY"), re.I)
    title = getattr(D, "title_area_ha", None)
    raw = getattr(D, "title_area_raw", None)
    tol = _area_tolerance_ha(raw, title) if title else None
    groups = collections.defaultdict(set)
    D.lease_barrier_skipped = []
    for k, p in D.plates.items():
        for c in p["cands"]:
            c["shape_key"] = (c["n"], round(c["area_m2"]), round(c["perim_m"], 1))
            groups[c["shape_key"]].add(k)
    for k, p in D.plates.items():
        cs = p["cands"]
        big = [c for c in cs if c["area_m2"] >= 1000]
        for c in cs:
            vl = _letters_at(D, p, c["ring"])
            c["vertex_letters"] = vl
            ev = {}
            if layer_rx.search(c["layer"] or ""):
                ev["layer"] = f'layer "{c["layer"]}"'
            hits = sum(1 for x in vl if x)
            if c["n"] and hits / c["n"] >= 0.75:
                ev["letters"] = f"pillar letters at {hits}/{c['n']} corners"
            if title and abs(c["area_m2"] / 10000 - title) <= tol:
                ev["area"] = f"{c['area_m2'] / 10000:.4f} ha = declared {raw or title} ha (±{tol:g} ha rounding)"
            copies = len(groups[c["shape_key"]]) - 1
            if copies >= 1:
                ev["copies"] = f"same ring on {copies} other plate(s)"
            if c["linetype"] == "CONT" and c["aci"] == 1:
                ev["style"] = "continuous red line"
            c["evidence"] = ev
            c["hits"] = hits
        # barrier: a ring drawn at a constant distance inside another one. The inward offset of a ring with very
        # many vertices costs memory far beyond its size (GEOS mitre buffer: ~400 MB at 10 000 vertices), and a
        # lease boundary is not such a ring: rings over lease_barrier_max_vertices are not offset (recorded).
        cap = D.params.lease_barrier_max_vertices
        for a in big:
            if a["n"] > cap:
                if any(b is not a and b["area_m2"] < a["area_m2"] for b in big):
                    D.lease_barrier_skipped.append((k, a["handle"], a["n"]))
                continue
            ab = a["poly"].bounds
            m = 0.5 * D.unit_to_m_inv
            abuf = None
            for b in big:
                if a is b or b["area_m2"] >= a["area_m2"]:
                    continue
                bb = b["poly"].bounds                      # necessary for containment: a cheap test first
                if bb[0] < ab[0] - m or bb[1] < ab[1] - m or bb[2] > ab[2] + m or bb[3] > ab[3] + m:
                    continue
                if abuf is None:
                    abuf = a["poly"].buffer(m)
                if not abuf.contains(b["poly"]):
                    continue
                dmin = a["poly"].exterior.distance(b["poly"].exterior) * D.unit_to_m
                if not 2.0 <= dmin <= 60:
                    continue
                off = a["poly"].buffer(-dmin * D.unit_to_m_inv, join_style=2)
                if off.is_empty or off.geom_type != "Polygon":
                    continue
                if off.exterior.hausdorff_distance(b["poly"].exterior) * D.unit_to_m <= 0.5:
                    a["evidence"]["barrier"] = f"ring {b['handle']} runs {dmin:.1f} m inside it (safety barrier)"
                    b.setdefault("inner_of", []).append((a["handle"], round(dmin, 2)))


def _score(c):
    ev = c["evidence"]
    strong = sum(1 for k in STRONG if k in ev)
    return (strong, 0.5 * ("copies" in ev) + 0.1 * ("style" in ev), c["hits"], -len(c.get("inner_of", [])), c["area_m2"])


def select(D, cancel=None):
    """Choose the reference lease and the lease on every plate. Fills D.lease_report."""
    rep = {"controls": [], "conflicts": [], "method": None, "established": False, "reference": None, "alternatives": [],
           "plates": {}, "notes": []}
    D.lease_report = rep
    collect(D)
    _evidence(D)
    if D.lease_barrier_skipped:
        sk = D.lease_barrier_skipped
        rep["notes"].append(f"{len(sk)} ring(s) with more than {D.params.lease_barrier_max_vertices} vertices were not tested for an inner "
                            f"barrier ring (largest: {max(n for _, _, n in sk)} vertices, handle {max(sk, key=lambda r: r[2])[1]}); "
                            "every other clue was evaluated for them")
    overrides = _overrides(D)
    # ---------------------------------------------------------------- coordinates (parsing / identity)
    labels = CT.read_labels(D)
    labels = _add_tables_and_mapping(D, labels)
    ctrls, conflicts = CT.identities(labels)
    D.labels, D.controls, D.control_conflicts = labels, ctrls, conflicts
    usable = [c for c in ctrls if not c.get("rejected")]
    rep["conflicts"] = conflicts
    best = None
    ranked = []
    if len(usable) >= 2:
        zone, epsg = CT.utm_of(usable)
        to_utm = Transformer.from_crs(4326, epsg, always_xy=True)
        utm = {c["id"]: to_utm.transform(c["lon"], c["lat"]) for c in usable}
        D.ctrl_epsg, D.ctrl_utm = epsg, utm
        geo_cache = {}
        need = min(3, len(usable))
        total = align.Budget(max_evals=D.params.lease_search_evals, max_seconds=D.params.lease_search_seconds, cancel=cancel)

        def evaluate(k, c):
            pr, _ = CT.printed_pairs(D, c["ring"], k, labels, usable)
            key = (c["fp"], c["n"])
            if key not in geo_cache:
                total.tick(0)
                b = align.Budget(max_evals=6000, max_seconds=5.0, cancel=cancel)
                geo_cache[key] = CT.geometric(c["ring"], D.unit_to_m, usable, utm, budget=b)
                total.tick(b.evals)
            r = CT.decide(geo_cache[key], pr)
            c["corr"] = r
            c["printed"] = pr
            c["unit_at_corr"] = D.unit_to_m
            if r["status"] in ("geometry", "printed_only") and len(r["pairs"]) >= 2:
                sol = r.get("chosen") or {}
                scale_ok = abs(sol.get("scale", 1.0) - 1) <= 0.01
                cover = len(r["pairs"]) / c["n"]
                ranked.append(((-len(r["pairs"]), not scale_ok, -_score(c)[0], -round(cover, 3), -(r.get("printed_agree") or 0),
                                sol.get("sim_rms_m", 99), k != _ref_pref(D, k)), k, c))

        try:
            # tier 1: rings with printed coordinates beside >= 2 of their corners
            for k, p in D.plates.items():
                for c in p["cands"]:
                    pr, _ = CT.printed_pairs(D, c["ring"], k, labels, usable)
                    if len(pr) >= 2:
                        evaluate(k, c)
            if not any(-r[0][0] >= need for r in ranked):
                rep["notes"].append("no ring with printed coordinates beside its corners explains the coordinates — searching every ring")
                for k, p in D.plates.items():
                    for c in sorted(p["cands"], key=lambda c: -c["area_m2"]):
                        if "corr" not in c and c["n"] <= 200:
                            evaluate(k, c)
        except align.WorkLimit as exc:
            rep["notes"].append(f"coordinate search stopped at the work limit ({exc}); rings not tested are listed as untested")
            rep["work_limit"] = True
        ranked.sort(key=lambda r: r[0])
        if ranked and -ranked[0][0][0] >= need:
            _, k, c = ranked[0]
            best = (k, c)
            sol = c["corr"].get("chosen") or {}
            rep["method"] = "coordinate correspondence"
            rep["established"] = True
            rep["established_by"] = (f'{len(c["corr"]["pairs"])} of {len(usable)} printed coordinates fall on its corners '
                                     f'(similarity scale {sol.get("scale", float("nan")):.6f}, rms {sol.get("sim_rms_m", float("nan")):.3f} m; '
                                     f'corner assignment by {c["corr"].get("how", "")})')
            seen = {c["shape_key"]}
            for key_, k2, c2 in ranked[1:]:
                if c2["shape_key"] in seen:
                    continue
                seen.add(c2["shape_key"])
                s2 = c2["corr"].get("chosen") or {}
                why = []
                if len(c2["corr"]["pairs"]) < len(c["corr"]["pairs"]):
                    why.append(f'explains {len(c2["corr"]["pairs"])} coordinates, the lease {len(c["corr"]["pairs"])}')
                if abs(s2.get("scale", 1) - 1) > 0.01:
                    why.append(f'fits the coordinates only with scale {s2.get("scale", float("nan")):.6f}')
                if c2.get("inner_of"):
                    why.append("runs " + ", ".join(f"{d} m inside {h}" for h, d in c2["inner_of"]))
                if _score(c2)[0] < _score(c)[0]:
                    why.append(f'{_score(c2)[0]} independent clue(s) against {_score(c)[0]} ('
                               + ", ".join(c["evidence"].get(x) for x in STRONG if x in c["evidence"]) + ")")
                if len(c2["corr"]["pairs"]) / c2["n"] < len(c["corr"]["pairs"]) / c["n"]:
                    why.append(f'{c2["n"] - len(c2["corr"]["pairs"])} of its {c2["n"]} corners are not at any printed coordinate')
                rep["alternatives"].append(_cand_row(D, k2, c2, "rejected: " + ("; ".join(why) or "weaker fit")))
                if len(rep["alternatives"]) >= 8:
                    break
    # ---------------------------------------------------------------- evidence ranking
    if best is None:
        allc = [(k, c) for k, p in D.plates.items() for c in p["cands"]]
        if not allc:
            rep["method"] = "none: no closed ring inside any plate frame"
            for k in list(D.plates):
                D.plates[k]["lease"] = None
                rep["plates"][k] = {"status": "unaligned", "outcome": "no_candidate", "reason": "no closed ring inside the plate frame"}
                D.skipped[k] = {"title": D.plates[k]["title"], "plate_no": D.plates[k].get("plate_no", ""), "box": D.plates[k].get("box"),
                                "reason": "no closed lease boundary found inside the plate frame", "status": "no_candidate",
                                "fix": "Mapping file mein plates.<title>.lease = <handle> de kar is plate ka lease ring batayein.",
                                "frame": D.plates[k].get("frame"), "kind": D.plates[k].get("kind")}
                D.decide(24, k, f'Plate "{D.plates[k]["title"]}" not converted: no closed lease boundary found inside the plate frame', "🔴")
                del D.plates[k]
            return rep
        allc.sort(key=lambda kc: (_score(kc[1]), kc[0] == _ref_pref(D, kc[0]), -hkey(kc[1]["handle"])), reverse=True)
        k, c = allc[0]
        best = (k, c)
        rep["method"] = "evidence ranking (no usable printed coordinates)"
        s0 = _score(c)[0]
        rival = next(((k2, c2) for k2, c2 in allc[1:] if c2["shape_key"] != c["shape_key"]), None)
        rep["established"] = s0 >= 2 and (rival is None or _score(rival[1])[0] < s0)
        rep["established_by"] = ", ".join(c["evidence"].get(x) for x in STRONG if x in c["evidence"]) or "no independent clue"
        for k2, c2 in allc[1:]:
            if c2["shape_key"] == c["shape_key"] or len(rep["alternatives"]) >= 6:
                continue
            if _score(c2)[0] >= 1 or c2["area_m2"] >= 0.5 * c["area_m2"]:
                rep["alternatives"].append(_cand_row(D, k2, c2, f'{_score(c2)[0]} independent clue(s)'))
    # mapping override of the reference plate's lease
    k, c = best
    if k in overrides:
        oc = overrides[k]
        rep["user_decision"] = f'mapping file: plate "{D.plates[k]["title"]}" lease = {oc["handle"]} (was {c["handle"]})'
        D.decide(23, k, "Lease boundary set by the mapping file (user decision): " + rep["user_decision"], "🟡", oc["handle"])
        c = oc
        rep["method"] += " + user decision"
    # reference plate = the plate carrying the chosen ring with the most printed coordinates at its corners
    holders = [(k2, c2) for k2, p2 in D.plates.items() for c2 in p2["cands"] if c2["fp"] == c["fp"] and c2["n"] == c["n"]
               and (c2.get("corr") or {}).get("status") == "geometry"] or [(k, c)]
    k, c = max(holders, key=lambda kc: (len(kc[1].get("printed", [])), kc[1] is c, D.plates[kc[0]]["kind"] == "surface",
                                        -list(D.plates).index(kc[0])))
    D.reference = k
    _set_lease(D, k, c, "reference lease")
    rep["reference"] = _cand_row(D, k, c, "chosen")
    if not rep["established"]:
        D.decide(23, k, f'Lease boundary NOT established: {rep["method"]} found only "{rep["established_by"]}"; alternatives: '
                 + "; ".join(f'{a["handle"]} ({a["area_ha"]} ha, {a["n"]} corners) on {a["plate"]}' for a in rep["alternatives"][:4])
                 + ". Set plates.<title>.lease in the mapping file after checking the drawing.", "🔴", c["handle"])
    # ---------------------------------------------------------------- every plate: congruent ring
    rv = c["ring"]
    for k2, p in list(D.plates.items()):
        D.check_cancel()
        D.log(f"   aligning plate {list(D.plates).index(k2) + 1}/{len(D.plates)}: {p['title']}")
        if k2 == D.reference:
            p["align"] = {"status": "aligned", "R": np.eye(2), "t": np.zeros(2), "residual_m": 0.0, "method": "reference plate", "rule": "", "note": "", "alternatives": []}
            rep["plates"][k2] = {"status": "reference", "lease": c["handle"]}
            continue
        if k2 in overrides:
            cands = [overrides[k2]]
        else:
            cands = [x for x in p["cands"] if abs(x["area_m2"] - c["area_m2"]) <= 0.01 * c["area_m2"] + 1.0
                     and abs(x["perim_m"] - c["perim_m"]) <= 0.01 * c["perim_m"] + 0.5]
        results = []
        for x in cands:
            r = align.match_rings(x["ring"], rv, D.params.plate_copy_fail_m, D.unit_to_m_inv,
                                  budget=align.Budget(D.params.align_evals, D.params.align_seconds, cancel=cancel),
                                  ref_letters=c.get("vertex_letters"), src_letters=x.get("vertex_letters"))
            results.append((x, r))
        ok = [(x, r) for x, r in results if r["status"] == "aligned"]
        top = max(p["cands"], key=_score) if p["cands"] else None
        if ok:
            x, r = min(ok, key=lambda xr: (xr[1]["residual_m"], -_score(xr[0])[0], hkey(xr[0]["handle"])))
            _set_lease(D, k2, x, "congruent with the reference lease")
            p["align"] = r
            row = {"status": "aligned", "lease": x["handle"], "method": r["method"], "residual_m": r["residual_m"], "note": r.get("note", "")}
            if len(ok) > 1:
                row["other_congruent"] = [y["handle"] for y, _ in ok if y is not x]
            if k2 in overrides:
                row["user_decision"] = True
            if top is not None and top is not x and _score(top)[0] > _score(x)[0]:
                row["rejected"] = f'{top["handle"]} ({top["area_m2"] / 10000:.4f} ha, {top["n"]} corners; {", ".join(top["evidence"].values())}) is not congruent with the reference lease'
                D.decide(21, k2, f'Lease boundary on this plate chosen by congruence with the reference lease ({x["handle"]}); '
                         f'{row["rejected"]} — rejected', "🟡", x["handle"])
            rep["plates"][k2] = row
            continue
        status = next((r["status"] for _, r in results if r["status"] in ("cancelled", "work_limit", "ambiguous")), "no_match")
        if status == "cancelled":
            D.check_cancel()
            raise D.Cancelled("Run cancelled by the user.")
        reason = {
            "no_match": "no ring on this plate is congruent with the reference lease" if cands else
                        f'no closed ring with the reference lease area ({c["area_m2"] / 10000:.4f} ha) and perimeter on this plate',
            "ambiguous": "a congruent ring fits in several orientations and nothing decides between them",
            "work_limit": "alignment stopped at the work limit before a result",
        }[status]
        detail = "; ".join(f'{x["handle"]}: {r["status"]} ({r.get("reason", "")})' for x, r in results)
        listing = ", ".join(f'{x["handle"]} {x["area_m2"] / 10000:.4f} ha/{x["n"]} corners' for x in sorted(p["cands"], key=_score, reverse=True)[:4])
        p["lease"] = None
        p["align"] = {"status": status}
        rep["plates"][k2] = {"status": "unaligned", "outcome": status, "reason": reason, "tested": detail, "candidates": listing}
        D._skip_plate(k2, f"cannot be aligned to the reference plate — {reason}" + (f" [{detail}]" if detail else "") +
                      (f"; closed rings here: {listing}" if listing else ""),
                      "Review: is the lease drawn on this plate as the same closed polyline as on the reference plate? If yes, set "
                      "plates.<title>.lease = <handle> in the mapping file (recorded as your decision).", status="unaligned")
    return rep


def _ref_pref(D, k):
    return k if D.plates[k]["kind"] == "surface" else None


def _set_lease(D, k, c, why):
    p = D.plates[k]
    p.update({"lease": c["handle"], "lease_ring": c["ring"], "lease_gap": c["gap"], "lease_poly": Polygon(c["ring"]),
              "lease_letter_hits": c.get("hits", 0), "lease_cand": c, "lease_why": why})


def _cand_row(D, k, c, status):
    return {"plate": D.plates[k]["title"], "handle": c["handle"], "layer": c["layer"], "aci": c["aci"], "linetype": c["linetype"],
            "n": c["n"], "area_ha": round(c["area_m2"] / 10000, 4), "evidence": dict(c.get("evidence", {})),
            "coordinates": (len(c["corr"]["pairs"]) if c.get("corr") else None),
            "scale": (round(c["corr"]["chosen"]["scale"], 6) if c.get("corr", {}).get("chosen") else None),
            "status": status}


def _overrides(D):
    from .source import dedup_ring, poly_points
    out = {}
    ov = D.mapping.get("plates", {})
    for k, p in D.plates.items():
        o = ov.get(p["title"]) or ov.get(k)
        if not o or not o.get("lease"):
            continue
        e = D.doc.entitydb.get(o["lease"])
        if e is None:
            D.decide(23, k, f'Mapping file lease handle {o["lease"]} does not exist in this drawing — ignored', "🔴")
            continue
        pts, _ = poly_points(e)
        ring, gap = dedup_ring(pts, D.params.vertex_dedup_m)
        poly = Polygon(ring)
        u = D.unit_to_m
        c = next((x for x in p["cands"] if x["handle"] == o["lease"]), None) or {
            "handle": o["lease"], "layer": e.dxf.layer, "aci": resolve_aci(e, D.doc), "linetype": linetype_class(linetype_of(e, D.doc)),
            "ring": ring, "gap": gap, "poly": poly, "n": len(ring), "area_m2": poly.area * u * u, "perim_m": poly.length * u,
            "fp": align.fingerprint(ring, 2), "evidence": {}, "hits": 0, "vertex_letters": _letters_at(D, p, ring), "shape_key": None}
        c = dict(c, user_decision=True)
        out[k] = c
    return out


def _add_tables_and_mapping(D, labels):
    """Coordinate-table rows (name = pillar letter, position not used) and mapping-file pillars."""
    tab = D._coordinate_tables()
    if tab:
        tk, rows = tab
        # a "row" whose coordinate is one complete label already read (a pillar letter with its lat/lon text
        # beside it on the map) is not a table row: the label keeps its own position and gets the letter
        single = {lab["handles"][0]: lab for lab in labels if len(lab["handles"]) == 1}
        for name in list(rows):
            hit = [single[h] for h in rows[name]["handles"] if h in single]
            if hit:
                for lab in hit:
                    lab["letter"] = lab.get("letter") or name
                del rows[name]
        if len(rows) < 2:
            rows = {}
        handles = {h for r in rows.values() for h in r["handles"]}
        labels = [lab for lab in labels if not set(lab["handles"]) & handles]
        for name, r in rows.items():
            labels.append({"lat": r["lat"], "lon": r["lon"], "x": r["pos"][0], "y": r["pos"][1], "handles": r["handles"],
                           "handle": r["handles"][0], "raw": f'{name}: {r["raw"]}', "format": "coordinate table row",
                           "parser": "engine coordinate-table reader", "precision_m": CT._precision(r["raw"]), "notes": [],
                           "plate": tk, "letter": name, "letter_handle": r.get("letter_handle"), "from_table": True})
        if rows:
            D.decide(21, tk, f"Pillar coordinates read from the coordinate table on this plate ({len(rows)} rows: {', '.join(sorted(rows))})", "🟡")
    mo = D.mapping.get("pillars")
    if mo:
        from .util import parse_coord_row
        rows, empty = [], []
        for n, v in mo.items():
            if isinstance(v, dict) and isinstance(v.get("lat"), str) and isinstance(v.get("lon"), str):
                got = parse_coord_row([v["lat"], v["lon"]])
                v = dict(v, lat=got["lat"], lon=got["lon"]) if got and "lat" in got else dict(v, lat=None, lon=None)
            if not isinstance(v, dict) or v.get("lat") is None or v.get("lon") is None:
                empty.append(n)
                continue
            rows.append({"lat": float(v["lat"]), "lon": float(v["lon"]), "x": float("nan"), "y": float("nan"), "handles": [],
                         "handle": "", "raw": v.get("raw", "mapping file"), "format": "mapping file", "parser": "mapping file",
                         "precision_m": 0.0, "notes": [], "plate": None, "letter": n, "letter_handle": "", "from_mapping": True})
        if empty:
            D.decide(21, "ALL", f"Mapping file pillars without lat/lon ignored: {', '.join(empty)}", "🟡")
        if rows:
            D.decide(21, "ALL", "Pillar coordinates taken from the mapping file (they override the plate text)", "🟡")
            return rows
    return labels
