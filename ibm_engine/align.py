"""Bounded, staged matching of two closed boundary rings (plate copy test, lease congruence).

Stages (each only when the previous one did not decide):
  1. translation  — canonical vertex fingerprints are equal (rounded to `fingerprint_m`): pure shift.
  2. corner       — same vertex count: every cyclic / reversed correspondence, rigid (Kabsch) fit.
  3. simplified   — collinear vertices removed FOR MATCHING ONLY (each removed vertex lies within
                    `simplify_m` of the straight line between its kept neighbours, so the simplified
                    ring differs from the original by at most `simplify_m`); then stage 1-2 again.
                    The source geometry is never changed.
  4. shape        — rigid registration from edge pairs of similar length (only the `max_edges`
                    longest edges of each ring), scored by the symmetric vertex-to-segment Hausdorff
                    distance (STRtree), refined on coinciding vertices.

Work is bounded: a Budget counts candidate evaluations and wall time and checks a cancel callback;
when the limit is reached the result is status 'work_limit', never a guessed transform.

Ambiguity: a boundary with symmetry (a square lease) fits in several rotations. Solutions within
tolerance that differ by more than `ambiguity_deg` / `ambiguity_m` are listed. If exactly one of
them is a pure translation (|rotation| < `ambiguity_deg`) it is chosen under the stated plate-copy rule
(plates are drawn in the same orientation) and the alternatives are reported; otherwise the status is
'ambiguous' and no transform is returned.
"""
from __future__ import annotations

import math
import time

import numpy as np
import shapely
from shapely import STRtree

from .util import fit_rigid, rot_deg


class WorkLimit(Exception):
    pass


class Cancelled(Exception):
    pass


class Budget:
    def __init__(self, max_evals=20000, max_seconds=20.0, cancel=None):
        self.max_evals, self.max_seconds, self.cancel = max_evals, max_seconds, cancel
        self.evals = 0
        self.t0 = time.monotonic()

    def tick(self, n=1):
        self.evals += n
        if self.cancel is not None:
            self.cancel()                       # raises its own cancellation error
        if self.evals > self.max_evals:
            raise WorkLimit(f"more than {self.max_evals} candidate evaluations")
        if time.monotonic() - self.t0 > self.max_seconds:
            raise WorkLimit(f"more than {self.max_seconds:g} s")

    @property
    def seconds(self):
        return time.monotonic() - self.t0


FP_DIGEST_ABOVE = 5000


def fingerprint(ring, digits):
    """Translation-canonical form of a closed ring: vertices relative to its lowest-left vertex, rounded,
    starting there, in the lexicographically smaller direction. O(n). Used to recognise exact copies."""
    A = np.asarray(ring, float)
    if len(A) == 0:
        return ()
    rel = np.round(A - A.min(axis=0), digits)
    i0 = int(np.lexsort((rel[:, 1], rel[:, 0]))[0])
    R = np.round(A - A[i0], digits) + 0.0
    fwd = np.roll(R, -i0, axis=0)
    bwd = np.roll(R[::-1], -(len(R) - 1 - i0), axis=0)
    if len(R) > FP_DIGEST_ABOVE:
        # a large ring: the same canonical form, kept as a digest (a tuple of 200 000 vertex tuples is ~20 MB);
        # equal digests <=> equal canonical forms. Lexicographic choice of direction as min() of the tuples would make.
        diff = np.flatnonzero(fwd.ravel() != bwd.ravel())
        pick = fwd if not len(diff) or fwd.ravel()[diff[0]] < bwd.ravel()[diff[0]] else bwd
        import hashlib
        return ("sha256", len(R), hashlib.sha256(np.ascontiguousarray(pick).tobytes()).hexdigest())
    f, b = tuple(map(tuple, fwd.tolist())), tuple(map(tuple, bwd.tolist()))
    return min(f, b)


def simplify_collinear(ring, tol):
    """Matching-only simplification: drop vertices within `tol` of the line through their neighbours."""
    pts = [tuple(p) for p in ring]
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = np.asarray(pts[i - 1]), np.asarray(pts[i]), np.asarray(pts[(i + 1) % len(pts)])
            ac = c - a
            L = float(np.hypot(*ac))
            d = float(np.hypot(*(b - a))) if L < 1e-12 else abs(float(ac[0] * (b - a)[1] - ac[1] * (b - a)[0])) / L
            if d < tol:
                del pts[i]
                changed = True
                break
    return pts


def _segments_tree(ring):
    c = np.asarray(list(ring) + [ring[0]], float)
    segs = shapely.linestrings(np.stack([c[:-1], c[1:]], axis=1))
    return STRtree(segs)


def _directed(pts, tree):
    _, d = tree.query_nearest(shapely.points(np.asarray(pts, float)), return_distance=True, all_matches=False)
    return float(d.max()) if len(d) else 0.0


def _apply(R, t, pts):
    return (np.asarray(pts, float) @ np.asarray(R).T) + np.asarray(t)


class Result(dict):
    """status: aligned | ambiguous | no_match | work_limit | cancelled."""


def match_rings(src, ref, tol, unit_inv=1.0, budget=None, simplify_m=0.05, fingerprint_m=0.01,
                ambiguity_deg=0.5, ambiguity_m=0.5, max_edges=8, ref_letters=None, src_letters=None):
    """Find the rigid transform (rotation + shift, no scale, no mirror) taking `src` onto `ref`.
    tol and the *_m arguments are in metres; unit_inv converts metres to drawing units.
    ref_letters / src_letters: optional vertex labels (pillar letters) used to break symmetry."""
    budget = budget or Budget()
    tol_du = tol * unit_inv
    alts = []                               # (residual, R, t, stage)

    def consider(R, t, res, stage):
        alts.append((res, np.asarray(R), np.asarray(t), stage))

    def corner_stage(a, b, stage):
        n = len(a)
        for rev in (False, True):
            aa = a[::-1] if rev else a
            for s in range(n):
                budget.tick()
                cand = aa[s:] + aa[:s]
                R, t, res = fit_rigid(cand, b)
                r = max(res)
                if r <= tol_du:
                    consider(R, t, r, stage)

    try:
        digits = max(0, int(round(-math.log10(fingerprint_m * unit_inv)))) if fingerprint_m * unit_inv < 1 else 0
        same = len(src) == len(ref) and fingerprint(src, digits) == fingerprint(ref, digits)
        if len(src) == len(ref):
            corner_stage(list(src), list(ref), "translation copy (identical vertex fingerprint)" if same else "corner-to-corner")
        if not alts:
            ss, rs = simplify_collinear(src, simplify_m * unit_inv), simplify_collinear(ref, simplify_m * unit_inv)
            if (len(ss), len(rs)) != (len(src), len(ref)) and len(ss) == len(rs):
                corner_stage(ss, rs, f"corner-to-corner after matching-only simplification ({len(src)}→{len(ss)} / "
                                     f"{len(ref)}→{len(rs)} vertices, bound {simplify_m} m)")
        if not alts:
            _shape_stage(src, ref, tol_du, budget, max_edges, consider)
    except WorkLimit as exc:
        return Result(status="work_limit", reason=f"matching stopped: {exc}", evals=budget.evals, seconds=round(budget.seconds, 2))
    except Exception as exc:
        if type(exc).__name__ in ("CancelledError", "Cancelled"):
            return Result(status="cancelled", reason="cancelled by the user", evals=budget.evals)
        raise
    if not alts:
        return Result(status="no_match", reason="no rigid transform brings the boundaries within %g m" % tol, evals=budget.evals,
                      seconds=round(budget.seconds, 2))
    # distinct solutions
    alts.sort(key=lambda a: a[0])
    distinct = []
    for a in alts:
        if not any(abs(_angdiff(rot_deg(a[1]), rot_deg(d[1]))) < ambiguity_deg and np.hypot(*(a[2] - d[2])) < ambiguity_m * unit_inv for d in distinct):
            distinct.append(a)
    chosen, rule = distinct[0], "best fit"
    note = ""
    if len(distinct) > 1:
        # symmetry: use pillar letters when both rings have them, else the plate-copy (same orientation) rule
        if ref_letters and src_letters:
            ok = [d for d in distinct if _letters_agree(d, src, ref, src_letters, ref_letters, tol_du)]
            if len(ok) == 1:
                chosen, rule = ok[0], "pillar letters"
        if rule == "best fit":
            trans = [d for d in distinct if abs(rot_deg(d[1])) < ambiguity_deg]
            if len(trans) == 1:
                chosen, rule = trans[0], "plate-copy rule (same orientation as the reference plate)"
            else:
                return Result(status="ambiguous", evals=budget.evals, seconds=round(budget.seconds, 2),
                              reason=f"{len(distinct)} different transforms fit within {tol} m and nothing decides between them",
                              alternatives=[{"rotation_deg": round(rot_deg(d[1]), 4), "residual_m": d[0] / unit_inv, "stage": d[3]} for d in distinct])
        note = (f"symmetric boundary: {len(distinct)} transforms fit; chosen by {rule}; others: "
                + ", ".join(f"{rot_deg(d[1]):.1f}°" for d in distinct if d is not chosen))
    res, R, t, stage = chosen
    return Result(status="aligned", R=R, t=t, residual_m=res / unit_inv, method=stage, rule=rule, note=note,
                  alternatives=[{"rotation_deg": round(rot_deg(d[1]), 4), "residual_m": d[0] / unit_inv} for d in distinct if d is not chosen],
                  evals=budget.evals, seconds=round(budget.seconds, 2))


def _angdiff(a, b):
    return (a - b + 180) % 360 - 180


def _letters_agree(d, src, ref, sl, rl, tol_du):
    _, R, t, _ = d
    P = _apply(R, t, src)
    for i, q in enumerate(P):
        if not sl[i]:
            continue
        j = min(range(len(ref)), key=lambda jj: math.dist(q, ref[jj]))
        if math.dist(q, ref[j]) <= tol_du * 4 and rl[j] and rl[j] != sl[i]:
            return False
    return True


def _shape_stage(src, ref, tol_du, budget, max_edges, consider):
    def edges(r):
        e = [(math.dist(r[i], r[(i + 1) % len(r)]), i) for i in range(len(r))]
        return sorted(e, reverse=True)[:max_edges]
    ref_tree = _segments_tree(ref)
    src_arr = np.asarray(src, float)
    ref_arr = np.asarray(ref, float)
    for la, i in edges(src):
        a0, a1 = src[i], src[(i + 1) % len(src)]
        for lb, j in edges(ref):
            if abs(la - lb) > max(4 * tol_du, 0.02 * lb):
                continue
            b0, b1 = ref[j], ref[(j + 1) % len(ref)]
            for p0, p1 in ((a0, a1), (a1, a0)):
                budget.tick()
                R, t, _ = fit_rigid([p0, p1], [b0, b1])
                P = _apply(R, t, src_arr)
                d1 = _directed(P, ref_tree)
                if d1 > tol_du * 3:
                    continue
                d2 = _directed(ref_arr, _segments_tree([tuple(q) for q in P]))
                hd = max(d1, d2)
                if hd <= tol_du * 3:
                    # refine on vertices that coincide
                    pairs = []
                    for k, q in enumerate(P):
                        jj = int(np.argmin(np.hypot(*(ref_arr - q).T)))
                        if math.dist(q, ref[jj]) < max(hd * 2, tol_du):
                            pairs.append((src[k], ref[jj]))
                    if len(pairs) >= 2:
                        R2, t2, _ = fit_rigid([a for a, _ in pairs], [b for _, b in pairs])
                        P2 = _apply(R2, t2, src_arr)
                        hd2 = max(_directed(P2, ref_tree), _directed(ref_arr, _segments_tree([tuple(q) for q in P2])))
                        if hd2 <= hd:
                            R, t, hd = R2, t2, hd2
                    if hd <= tol_du:
                        consider(R, t, hd, "shape registration (boundary Hausdorff)")
