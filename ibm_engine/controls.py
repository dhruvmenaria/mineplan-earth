"""Coordinate controls, in three separate steps.

  1. parsing        read_labels()   — every latitude/longitude written in the drawing, with its source
                                       (shared parser plan_sheets.coordinate_labels, plus formats only
                                       the engine reads: hemisphere after the value, decimal degrees,
                                       latitude and longitude in two separate texts, coordinate tables).
  2. identity       identities()    — labels with the same value are one control (repeated on several
                                       plates, or the closing corner printed twice); near-equal values,
                                       one letter with two values and regional outliers are recorded as
                                       conflicts. A parsed value is NOT a verified control.
  3. correspondence correspond()    — which lease vertex each control belongs to: by pillar letter, by
                                       label position, and by geometry (hypothesis-and-verify, bounded).
                                       Symmetric boundaries (a square fits in four rotations) are detected;
                                       label positions or letters decide, otherwise the result is ambiguous.
  4. calibration    calibrate()     — rigid and similarity least-squares fits (shared
                                       coordinate_controls.solve), residuals, leave-one-out check points,
                                       and the transformation policy (rigid only when the fitted scale is
                                       1 within AUTO_SCALE_TOLERANCE; otherwise similarity + review).
"""
from __future__ import annotations

import itertools
import math
import re

import numpy as np
from pyproj import Transformer

import coordinate_controls as cc
import plan_sheets
from plan_sheets import AUTO_SCALE_TOLERANCE, coordinate_labels

from .align import Budget, WorkLimit
from .util import fit_rigid, hkey, parse_latlon, rms, rot_deg

UNIT_FACTORS = (("m", 1.0), ("mm", 0.001), ("cm", 0.01), ("ft", 0.3048))
LAT_RANGE, LON_RANGE = plan_sheets.INDIA_LAT_RANGE, plan_sheets.INDIA_LON_RANGE


def _ground_m(a, b):
    """Approximate ground distance (m) between two lat/lon dicts (for grouping only)."""
    k = 111320.0
    return math.hypot((a["lat"] - b["lat"]) * k, (a["lon"] - b["lon"]) * k * math.cos(math.radians(a["lat"])))


# ------------------------------------------------------------------ 1. parsing
def read_labels(D):
    """-> list of label dicts: lat, lon, x, y, handles, raw, format, parser, precision_m, plate, notes."""
    S = D.rules["structural"]
    name_rx = re.compile(S.get("pillar_name_re", r"^[A-Z]$"))
    entries = [(*D.tpos(t), D.tstr(t), t.dxf.handle, D.theight(t)) for t in D.texts]
    labels = []
    for lab in coordinate_labels(entries, spaced_dms=True):
        lab = dict(lab, handles=[lab["handle"]], parser="shared parser (plan_sheets.coordinate_labels)", notes=[])
        if re.search(r"['’′]\s*\.\d", lab["raw"]):
            lab["notes"].append("seconds written without a leading digit (e.g. 08'.03\") — read as 0.03 seconds")
        labels.append(lab)
    done = {h for lab in labels for h in lab["handles"]}
    # engine-only formats (hemisphere after the value, decimal degrees, split lat / lon texts)
    parsed = []
    for t in D.texts:
        if t.dxf.handle in done:
            continue
        lat, lon, rl, ro = parse_latlon(D.tstr(t))
        if lat is not None or lon is not None:
            parsed.append((t, lat, lon))
    used = set()
    for t, lat, lon in parsed:
        if t.dxf.handle in used:
            continue
        x, y = D.tpos(t)
        if lat is not None and lon is not None:
            labels.append({"lat": lat, "lon": lon, "x": x, "y": y, "handles": [t.dxf.handle], "handle": t.dxf.handle,
                           "height": D.theight(t), "raw": D.tstr(t), "format": "hemisphere after value / decimal degrees",
                           "parser": "engine parser (util.parse_latlon)", "precision_m": _precision(D.tstr(t)), "notes": []})
            used.add(t.dxf.handle)
            continue
        other = [q for q in parsed if q[0].dxf.handle not in used and q[0] is not t and
                 ((lat is not None and q[2] is not None and q[1] is None) or (lon is not None and q[1] is not None and q[2] is None))]
        if not other:
            continue
        q = min(other, key=lambda q: (math.dist(D.tpos(t), D.tpos(q[0])), hkey(q[0].dxf.handle)))
        if math.dist(D.tpos(t), D.tpos(q[0])) > 4 * max(D.theight(t), 1.0):
            continue
        labels.append({"lat": lat if lat is not None else q[1], "lon": lon if lon is not None else q[2], "x": x, "y": y,
                       "handles": [t.dxf.handle, q[0].dxf.handle], "handle": t.dxf.handle, "height": D.theight(t),
                       "raw": D.tstr(t) + " / " + D.tstr(q[0]), "format": "latitude and longitude in two texts",
                       "parser": "engine parser (util.parse_latlon)",
                       "precision_m": max(_precision(D.tstr(t)), _precision(D.tstr(q[0]))), "notes": []})
        used.update({t.dxf.handle, q[0].dxf.handle})
    for lab in labels:
        if not (LAT_RANGE[0] <= lab["lat"] <= LAT_RANGE[1] and LON_RANGE[0] <= lab["lon"] <= LON_RANGE[1]):
            lab["rejected"] = f"outside the regional range (lat {LAT_RANGE}, lon {LON_RANGE})"
    # plate and nearest pillar letter
    letters = [t for t in D.texts if name_rx.match(D.tstr(t))]
    for lab in labels:
        lab["plate"] = D.plate_at((lab["x"], lab["y"]))
        best = None
        for t in letters:
            d = math.dist((lab["x"], lab["y"]), D.tpos(t)) * D.unit_to_m
            if d <= D.params.pillar_text_to_letter_m and (best is None or d < best[0]):
                best = (d, t)
        lab["letter"] = D.tstr(best[1]) if best else None
        lab["letter_handle"] = best[1].dxf.handle if best else None
    labels.sort(key=lambda lab: hkey(lab["handles"][0]))
    return labels


def _precision(text):
    m = re.findall(r"\d+\.(\d+)", text)
    digits = min((len(x.rstrip("0")) for x in m), default=0)
    return 30.92 * 10 ** -digits


# ------------------------------------------------------------------ 2. identity
def identities(labels, same_m=0.05, near_m=2.0, cluster_km=5.0):
    """Group labels into control identities. -> (controls, conflicts)."""
    controls, conflicts = [], []
    for lab in labels:
        if lab.get("rejected"):
            continue
        for c in controls:
            if _ground_m(c, lab) <= same_m:
                c["labels"].append(lab)
                break
        else:
            controls.append({"id": f"C{len(controls) + 1}", "lat": lab["lat"], "lon": lab["lon"], "labels": [lab]})
    for c in controls:
        c["letters"] = sorted({lab["letter"] for lab in c["labels"] if lab.get("letter")})
        c["plates"] = sorted({lab["plate"] for lab in c["labels"] if lab.get("plate")})
        c["precision_m"] = max(lab["precision_m"] for lab in c["labels"])
        if len(c["letters"]) > 1:
            conflicts.append(f'{c["id"]} ({_fmt(c)}) is printed beside different pillar letters {c["letters"]}')
    for a, b in itertools.combinations(controls, 2):
        d = _ground_m(a, b)
        if d <= near_m:
            conflicts.append(f'{a["id"]} and {b["id"]} differ by only {d:.2f} m ({_fmt(a)} / {_fmt(b)}) — the same pillar '
                             "re-rounded, or two pillars? Both kept; the fit decides which one matches a corner")
        if set(a["letters"]) & set(b["letters"]) and d > same_m:
            conflicts.append(f'Pillar {sorted(set(a["letters"]) & set(b["letters"]))} is printed with two values: '
                             f'{a["id"]} {_fmt(a)} and {b["id"]} {_fmt(b)} ({d:.1f} m apart)')
    # regional cluster: a value far from the others is a typing error or belongs to another lease
    if len(controls) >= 3:
        lat0 = float(np.median([c["lat"] for c in controls]))
        lon0 = float(np.median([c["lon"] for c in controls]))
        for c in controls:
            d = _ground_m(c, {"lat": lat0, "lon": lon0}) / 1000
            if d > cluster_km:
                c["rejected"] = f"{d:.1f} km from the other coordinates (regional cluster check)"
                conflicts.append(f'{c["id"]} {_fmt(c)} rejected: {c["rejected"]}')
    return controls, conflicts


def _fmt(c):
    return f'{c["lat"]:.6f}N {c["lon"]:.6f}E'


def utm_of(controls):
    usable = [c for c in controls if not c.get("rejected")]
    lon0 = sum(c["lon"] for c in usable) / len(usable)
    lat0 = sum(c["lat"] for c in usable) / len(usable)
    zone = int((lon0 + 180) // 6) + 1
    return zone, (32600 if lat0 >= 0 else 32700) + zone


# ------------------------------------------------------------------ 3. correspondence
def _sim2(p0, p1, q0, q1):
    zv = complex(*(np.asarray(p1) - p0))
    zc = complex(*(np.asarray(q1) - q0))
    if abs(zv) < 1e-12:
        return None
    return zc / zv


def _lsq_similarity(P, Q):
    P, Q = np.asarray(P, float), np.asarray(Q, float)
    pc, qc = P.mean(0), Q.mean(0)
    zp = (P - pc) @ np.array([1, 1j])
    zq = (Q - qc) @ np.array([1, 1j])
    z = np.vdot(zp, zq) / np.vdot(zp, zp)
    W = zp * z
    res = np.abs(W - zq)
    return z, res


def correspond(ring_du, unit_to_m, controls, utm, printed=(), **kw):
    """geometric() followed by decide(): which ring vertex is which control."""
    return decide(geometric(ring_du, unit_to_m, controls, utm, **kw), printed)


def geometric(ring_du, unit_to_m, controls, utm, tol_m=2.0, scale_window=0.10, budget=None, max_pairs=15):
    """Every corner assignment that explains >= 3 controls (2 when only 2 exist), independent of label positions.

    ring_du: ring vertices (drawing units); utm: {control id: (E, N)}. Hypotheses: each control pair (longest
    first, at most max_pairs) against each vertex pair of the same length (unit factors m/mm/cm/ft,
    ±scale_window), verified by counting controls within tol_m of a transformed vertex (one-to-one).
    Assignments with the same number of controls but a different rotation are distinct solutions
    (a symmetric boundary). Bounded by `budget`. -> dict(solutions, notes, work_limit, evals)."""
    budget = budget or Budget(max_evals=6000, max_seconds=5.0)
    ids = [c["id"] for c in controls if not c.get("rejected")]
    C = np.asarray([utm[i] for i in ids], float)
    V = np.asarray(ring_du, float)
    n, m = len(V), len(C)
    out = {"solutions": [], "notes": [], "evals": 0}
    sols = {}
    if m >= 2 and 2 <= n <= 200:
        iu = np.triu_indices(n, 1)
        dv = np.hypot(*(V[iu[0]] - V[iu[1]]).T)
        order = np.argsort(dv, kind="stable")
        dvs = dv[order]
        Cz = C @ np.array([1, 1j])
        cp = sorted(((float(np.hypot(*(C[a] - C[b]))), a, b) for a, b in itertools.combinations(range(m), 2)), reverse=True)
        try:
            for dc, a, b in cp[:max_pairs]:
                if dc < 5 * tol_m:
                    continue
                for uname, f in UNIT_FACTORS:
                    lo = np.searchsorted(dvs, dc / f / (1 + scale_window))
                    hi = np.searchsorted(dvs, dc / f / (1 - scale_window), side="right")
                    for k in order[lo:hi]:
                        i, j = int(iu[0][k]), int(iu[1][k])
                        for p, q in ((i, j), (j, i)):
                            budget.tick()
                            z = _sim2(V[p], V[q], C[a], C[b])
                            if z is None:
                                continue
                            W = ((V - V[p]) @ np.array([1, 1j])) * z + Cz[a]
                            pairs = _one_to_one(np.abs(W[:, None] - Cz[None, :]), tol_m)
                            if len(pairs) < min(3, m):
                                continue
                            key = tuple(sorted(pairs))
                            if key not in sols:
                                z2, res = _lsq_similarity([V[i_] for i_, _ in key], [C[j_] for _, j_ in key])
                                sols[key] = {"pairs": [(i_, ids[j_]) for i_, j_ in key], "scale": abs(z2) / f,
                                             "unit": uname, "unit_factor": f, "rotation_deg": math.degrees(np.angle(z2)),
                                             "sim_rms_m": float(np.sqrt(np.mean(res ** 2))), "n": len(key)}
        except WorkLimit as exc:
            out["notes"].append(f"geometric search stopped ({exc}); result based on the hypotheses tested so far")
            out["work_limit"] = True
    elif n > 200:
        out["notes"].append(f"ring has {n} vertices (> 200): geometric search not run")
    out["evals"] = budget.evals
    sl = sorted(sols.values(), key=lambda s: (-s["n"], abs(s["scale"] - 1) > 0.01, s["sim_rms_m"]))
    if sl:
        top = [s for s in sl if s["n"] == sl[0]["n"]]
        for s in top:
            if not any(abs(((s["rotation_deg"] - d["rotation_deg"] + 180) % 360) - 180) < 1.0 and s["unit"] == d["unit"]
                       for d in out["solutions"]):
                out["solutions"].append(s)
    return out


def decide(geo, printed):
    """Choose among geometric solutions with the printed pairs (pillar letters / label positions).
    -> dict(status geometry|printed_only|ambiguous|none, pairs, chosen, how, printed_agree, printed_conflict, notes)."""
    out = {"notes": list(geo.get("notes", [])), "evals": geo.get("evals", 0), "work_limit": geo.get("work_limit", False),
           "solutions": geo.get("solutions", [])}
    sols = out["solutions"]
    pr = {(i, cid) for i, cid, _ in printed}
    if sols:
        if len(sols) == 1:
            chosen, how = sols[0], "geometry (unique)"
        else:
            score = [len(pr & set(s["pairs"])) for s in sols]
            mx = max(score)
            if mx > 0 and score.count(mx) == 1:
                chosen = sols[score.index(mx)]
                how = f"label positions / pillar letters (symmetric boundary: {len(sols)} corner assignments fit the coordinates)"
            else:
                out.update(status="ambiguous", pairs=[])
                out["notes"].append(f"{len(sols)} corner assignments fit the coordinates equally (symmetric boundary); "
                                    "neither pillar letters nor label positions decide between them")
                return out
        out.update(status="geometry", pairs=chosen["pairs"], chosen=chosen, how=how)
        if pr:
            out["printed_agree"] = len(pr & set(chosen["pairs"]))
            out["printed_total"] = len(pr)
            if out["printed_agree"] < len(pr):
                out["printed_conflict"] = sorted(pr - set(chosen["pairs"]))
        return out
    if len(printed) >= 2:
        out.update(status="printed_only", pairs=[(i, cid) for i, cid, _ in printed], how="pillar letters / label positions only")
        out["notes"].append("no corner assignment explains three or more coordinates geometrically; printed pairing used as read")
        return out
    out.update(status="none", pairs=[])
    return out


def _one_to_one(Dm, tol):
    pairs = []
    cand = sorted((float(Dm[i, j]), i, j) for i, j in zip(*np.nonzero(Dm <= tol)))
    ui, uj = set(), set()
    for _, i, j in cand:
        if i in ui or j in uj:
            continue
        ui.add(i)
        uj.add(j)
        pairs.append((int(i), int(j)))
    return pairs


def printed_pairs(D, ring_du, plate_key, labels, controls, near_m=40.0):
    """Pairs (vertex, control id, how) read from the drawing: a label beside a pillar letter that stands at a
    vertex, else a label within near_m of a vertex (nearest label per vertex wins)."""
    S = D.rules["structural"]
    name_rx = re.compile(S.get("pillar_name_re", r"^[A-Z]$"))
    p = D.plates.get(plate_key) or {}
    letters = [t for t in p.get("texts", []) if name_rx.match(D.tstr(t))]
    vl = []
    for v in ring_du:
        best = None
        for t in letters:
            d = math.dist(v, D.tpos(t)) * D.unit_to_m
            if d <= D.params.pillar_letter_to_vertex_m * 2 and (best is None or d < best[0]):
                best = (d, D.tstr(t))
        vl.append(best[1] if best else None)
    cid = {id(lab): c["id"] for c in controls if not c.get("rejected") for lab in c["labels"]}
    got = {}
    for lab in labels:
        if id(lab) not in cid:
            continue
        positional = not (lab.get("from_table") or lab.get("from_mapping"))
        if positional and lab.get("plate") != plate_key:
            continue
        if lab.get("letter") and lab["letter"] in vl and vl.count(lab["letter"]) == 1:
            i, d, how = vl.index(lab["letter"]), 0.0, f'pillar letter {lab["letter"]}'
        elif not positional:
            continue
        else:
            ds = [math.dist((lab["x"], lab["y"]), v) * D.unit_to_m for v in ring_du]
            i = int(np.argmin(ds))
            d, how = ds[i], f"label position ({ds[i]:.1f} m from the corner)"
            if d > near_m:
                continue
        if i not in got or d < got[i][0]:
            got[i] = (d, cid[id(lab)], how)
    # one control per vertex and one vertex per control
    seen, out = set(), []
    for i, (d, c, how) in sorted(got.items(), key=lambda kv: kv[1][0]):
        if c in seen:
            continue
        seen.add(c)
        out.append((i, c, how))
    return sorted(out), vl


# ------------------------------------------------------------------ 4. calibration
def calibrate(ring_du, unit_to_m, pairs, controls, epsg):
    """Least-squares fits for the corresponding (vertex, control) pairs.
    -> dict with rigid and similarity fits, chosen method, residuals, check points and the policy note."""
    byid = {c["id"]: c for c in controls}
    names = [cid for _, cid in pairs]
    src = [(ring_du[i][0] * unit_to_m, ring_du[i][1] * unit_to_m) for i, _ in pairs]
    to_utm = Transformer.from_crs(4326, epsg, always_xy=True)
    tgt = [to_utm.transform(byid[c]["lon"], byid[c]["lat"]) for c in names]
    R, t, res_r = fit_rigid(src, tgt)
    rigid = {"R": R, "t": t, "rms_m": rms(res_r), "max_m": max(res_r), "residuals": dict(zip(names, res_r)), "rotation_deg": rot_deg(R)}
    pts = [cc.ControlPoint(name=c, source_x=s[0], source_y=s[1], latitude=byid[c]["lat"], longitude=byid[c]["lon"],
                           precision_metres=byid[c]["precision_m"]) for c, s in zip(names, src)]
    sim = cc.solve(pts, f"EPSG:{epsg}")
    scale, rot = float(sim["scale"]), float(sim["rotation_degrees"])
    a = math.radians(rot)
    Rs = scale * np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    ts = np.array([float(sim["offset_x"]), float(sim["offset_y"])])
    res_s = [float(np.hypot(*(Rs @ np.asarray(s) + ts - np.asarray(q)))) for s, q in zip(src, tgt)]
    similarity = {"R": Rs, "t": ts, "scale": scale, "rotation_deg": rot, "rms_m": rms(res_s), "max_m": max(res_s),
                  "residuals": dict(zip(names, res_s)), "shared_status": sim.get("status"), "suspected_outlier": sim.get("suspected_outlier"),
                  "shared_notes": list(sim.get("quality_notes", [])) + list(sim.get("plausibility_warnings", []))}
    # leave-one-out check points (each control predicted by a fit on the others)
    checks = {}
    if len(pairs) >= 3:
        for k, c in enumerate(names):
            s2 = [s for j, s in enumerate(src) if j != k]
            t2 = [q for j, q in enumerate(tgt) if j != k]
            Rk, tk, _ = fit_rigid(s2, t2)
            pr = Rk @ np.asarray(src[k]) + tk
            zk, _ = _lsq_similarity(s2, t2)
            pc, qc = np.mean(s2, 0), np.mean(t2, 0)
            ps = (complex(*(np.asarray(src[k]) - pc)) * zk) + complex(*qc)
            checks[c] = {"rigid_m": float(np.hypot(*(pr - tgt[k]))), "similarity_m": float(abs(ps - complex(*tgt[k])))}
    spread = float(np.sqrt(np.sum((np.asarray(src) - np.mean(src, 0)) ** 2)))
    sigma_scale = similarity["rms_m"] / spread if spread > 0 else float("inf")
    tol = max(AUTO_SCALE_TOLERANCE, 3 * sigma_scale)
    if abs(scale - 1) <= tol:
        method = "rigid"
        policy = (f"rigid (rotation + shift): fitted scale {scale:.6f} is 1 within {tol:.4f} "
                  f"(max of AUTO_SCALE_TOLERANCE {AUTO_SCALE_TOLERANCE} and 3σ of the scale estimate)")
        use = rigid
    else:
        method = "similarity"
        policy = (f"similarity (scale {scale:.6f}, rotation, shift): the scale differs from 1 by {abs(scale - 1) * 100:.3f} % "
                  f"(> {tol:.4f}) — REVIEW: the drawing is not at true scale against its own coordinates, or the ring is not the lease")
        use = similarity
    return {"pairs": list(pairs), "names": names, "src_m": src, "tgt": tgt, "rigid": rigid, "similarity": similarity,
            "checks": checks, "method": method, "policy": policy, "R": use["R"], "t": use["t"], "rms_m": use["rms_m"],
            "max_m": use["max_m"], "residuals": use["residuals"], "scale": scale, "sigma_scale": sigma_scale, "epsg": epsg}
