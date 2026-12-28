"""Distance checks of a planned or existing working against roads, buildings, water, railways and the lease boundary.

The distances are those of the published rules, with the clause named on every line:

* RMMCR 2017 rule 28(1)(xvi) and (xvii) - Rajasthan, minor minerals; read in the gazette of 1 March 2017 (later
  amendments were not read);
* MCR 2016 rule 12(1)(d) and (e) - major minerals; read in IBM's copy amended up to 30 March 2026.

Both allow less with a written permission, which the app cannot know. A finding is therefore a question for the
Qualified Person, and no finding is not an approval. The checks see only ACCEPTED features: what nobody drew is not
checked, and the page says when the image ends before the distance does.

A kind that is not stated is never guessed: the line is OK only when the working is far enough for every kind it
could be. A road drawn as a line has no edge, so without its width the line is OK only when no ordinary width could
matter. Distances are horizontal, in the grid of the positioning (or the UTM zone).
"""
from __future__ import annotations

from dataclasses import dataclass

from survey.raster import SurveyError

TOO_CLOSE, CONFIRM, NO_RULE, OK = "TOO CLOSE", "TO CONFIRM", "NO RULE READ", "OK"
ORDER = {TOO_CLOSE: 0, CONFIRM: 1, NO_RULE: 2, OK: 3}
SPARE = 30.0                   # metres: half a very wide road, or the reach of a building marked as one point
LEASE = "lease boundary"
IGNORE = "not a protected feature"


@dataclass(frozen=True)
class Rule:
    distance: float
    clause: str
    doubt: str = ""            # why a shortfall is a question and not a finding


_R16, _R17 = "RMMCR 2017 rule 28(1)(xvi)", "RMMCR 2017 rule 28(1)(xvii)"
_MD, _ME = "MCR 2016 rule 12(1)(d)", "MCR 2016 rule 12(1)(e)"
_OWN = "the text says 'buildings'; whether it covers the lessee's own is for the Qualified Person"
_TRACK = "applies when the revenue record shows the track as a village road"
_WORKS = "read as 'other public works'"
RAJASTHAN = "Rajasthan minor mineral (RMMCR 2017)"
CENTRAL = "Major mineral (MCR 2016)"
RULES = {
    RAJASTHAN: {
        "public road": Rule(45, _R16), "village road": Rule(10, _R17), "mines approach road": Rule(10, _R17),
        "cart track": Rule(10, _R17, _TRACK), "railway line": Rule(45, _R16), "ropeway (under it)": Rule(0, _R16),
        "reservoir or canal": Rule(45, _R16), "public building or place": Rule(45, _R16),
        "inhabited site": Rule(45, _R16), "bridge pillar": Rule(45, _R16), "lessee's own building": Rule(45, _R16, _OWN)},
    CENTRAL: {
        "public road": Rule(50, _MD, _WORKS), "village road": Rule(10, _ME), "cart track": Rule(10, _ME, _TRACK),
        "railway line": Rule(50, _MD), "ropeway (under it)": Rule(0, _MD), "reservoir or canal": Rule(50, _MD),
        "public building or place": Rule(50, _MD), "inhabited site": Rule(50, _MD, "read as 'buildings'"),
        "bridge pillar": Rule(50, _MD, _WORKS), "lessee's own building": Rule(50, _MD, _OWN)}}
KINDS = ("public road", "village road", "mines approach road", "lessee's own haul road", "cart track", "railway line",
         "ropeway (under it)", "public building or place", "inhabited site", "lessee's own building", "bridge pillar",
         "reservoir or canal", "nala or drain", "power line", LEASE, IGNORE)
# what a feature may be while its kind is not stated, by its category
UNSTATED = {"road / track": ("public road", "village road", "mines approach road", "cart track", "lessee's own haul road"),
            "structure": ("public building or place", "inhabited site", "lessee's own building"),
            "water (candidate)": ("reservoir or canal", "nala or drain")}


def longest(rules):
    return max(r.distance for r in RULES[rules].values())


def _judge(gap, need, spare, margin, what):
    """(status, words). gap: metres to what was drawn; spare: None when its edge was drawn, else why the edge is not
    known (then the true gap can only be smaller)."""
    if gap < need - margin:
        return TOO_CLOSE, f"{need - gap:.1f} m short"
    if gap < need + margin:
        return CONFIRM, f"within {margin:g} m of the limit: measure it on the ground"
    if spare and gap - need < SPARE:
        return CONFIRM, f"{spare}: OK only if {what} reaches less than {gap - need:.1f} m from what was drawn"
    return OK, ""


def check_one(working, geom, kind, category, rules, width=None, margin=1.0):
    """One neighbour of the working (both in metres). Returns None when it is not a protected feature."""
    table = RULES[rules]
    if kind == IGNORE or (not kind and category not in UNSTATED):
        return None
    spare = None
    if geom.geom_type in ("LineString", "MultiLineString"):
        if width:
            geom = geom.buffer(width / 2, cap_style="flat")
        else:
            spare = "its width is not stated"
    elif geom.geom_type == "Point":
        spare = "it is marked as a point"
    gap = float(working.distance(geom))
    row = {"gap_m": gap, "need_m": None, "clause": "", "status": NO_RULE, "why": "", "zone": None}
    if kind:
        r = table.get(kind)
        if r is None:
            row["why"] = f"no distance for '{kind}' was found in the rules read; take it from the authority concerned"
            if working.intersects(geom):
                row.update(status=CONFIRM, why="the working runs over it; " + row["why"])
            return row
        need, clause = r.distance, r.clause
        if need == 0:
            hit = working.intersects(geom)
            status, why = (TOO_CLOSE, "the working runs under it") if hit else (OK, "")
        else:
            status, why = _judge(gap, need, spare, margin, "it")
        if status == TOO_CLOSE and r.doubt:
            status, why = CONFIRM, f"{why}; {r.doubt}"
    else:
        may = [(k, table[k]) for k in UNSTATED[category] if k in table]
        need, clause = max(((r.distance, r.clause) for _k, r in may))
        status, why = _judge(gap, need, spare, margin, "it")
        if status != OK:
            short = [f"{r.distance:g} m if it is {'an' if k[0] in 'aeiou' else 'a'} {k}" for k, r in may if gap < r.distance + margin]
            status, why = CONFIRM, "state its kind: " + (", ".join(short) if short else why)
    row.update(need_m=float(need), clause=clause, status=status, why=why)
    if gap < need:
        zone = working.intersection(geom.buffer(need, quad_segs=32))
        row["zone"] = zone if zone.area > 0 else None
    return row


def check(working, neighbours, rules, frame=None, margin=1.0, barrier=None, barrier_source=""):
    """Check one working polygon. neighbours: dicts with uid, name, geom, kind ('' = not stated), category, width_m,
    status. Returns {'rows', 'warnings', 'counts', 'rules'}; the geometry of the part that is too close is in 'zone'."""
    if rules not in RULES:
        raise SurveyError(f"Unknown rules {rules!r}.")
    if working.geom_type != "Polygon" or not working.is_valid:
        raise SurveyError("The working must be one valid polygon.")
    if not 0 <= margin <= 10:
        raise SurveyError("The doubt margin must be between 0 and 10 m.")
    if barrier is not None and (not 0 < barrier <= 200 or not barrier_source.strip()):
        raise SurveyError("A lease barrier needs its width in metres and where the figure comes from: no such distance was "
                          "found in the rules read.")
    rows, warn, lease, drafts = [], [], False, 0
    reach = longest(rules)
    for n in neighbours:
        base = {"uid": n["uid"], "name": n["name"], "kind": n["kind"] or "kind not stated"}
        if n["status"] != "accepted":
            drafts += n["status"] == "draft" and (bool(n["kind"]) or n["category"] in UNSTATED) and \
                working.distance(n["geom"]) < reach
            continue
        if n["kind"] == LEASE:
            if n["geom"].geom_type != "Polygon":
                raise SurveyError(f"{n['name']} is marked as the lease boundary but is not a polygon.")
            lease = True
            rows.append(dict(base, **_lease(working, n["geom"], margin, barrier, barrier_source)))
            continue
        r = check_one(working, n["geom"], n["kind"], n["category"], rules, n.get("width_m"), margin)
        if r:
            rows.append(dict(base, **r))
    rows.sort(key=lambda r: (ORDER[r["status"]], r["gap_m"] - (r["need_m"] or 0)))
    if not lease:
        warn.append("No lease boundary is marked, so working outside the lease is NOT checked.")
    if frame is not None:
        edge = float(frame.exterior.distance(working)) if frame.contains(working) else 0.0
        if edge < reach:
            warn.append(f"The image ends {edge:.0f} m from this working: anything beyond it within {reach:g} m cannot be seen or "
                        "checked here.")
    if drafts:
        warn.append(f"{drafts} draft feature(s) nearby were NOT checked: review them first.")
    warn.append(f"Only the {len(rows)} drawn and accepted feature(s) listed here were checked.")
    counts = {s: sum(r["status"] == s for r in rows) for s in ORDER}
    return {"rows": rows, "warnings": warn, "counts": counts, "rules": rules}


def plan_notes(c):
    """What a plan of this working says about its distances. c: the result of check(), or None when no rules were chosen."""
    if c is None:
        return ["The distances to roads, buildings and the lease boundary are not checked: do step 6 for this pit limit."]
    n = c["counts"]
    out = [f"This pit limit is TOO CLOSE to {n[TOO_CLOSE]} feature(s): see step 6 before using the plan."] if n[TOO_CLOSE] else []
    if n[CONFIRM] + n[NO_RULE]:
        out.append(f"{n[CONFIRM] + n[NO_RULE]} distance(s) are still to be confirmed in step 6.")
    if not any(q["kind"] == LEASE for q in c["rows"]):
        out.append("No lease boundary is marked in step 6, so digging outside the lease is not checked.")
    return out


def is_plan_note(text):
    """True for a line of plan_notes(): the plan keeps them as they were when it was worked out, a report checks again."""
    return "step 6" in text


def _lease(working, lease, margin, barrier, source):
    out = working.difference(lease)
    if out.area > 0.01:
        far = max(lease.distance(p) for p in _points(out))
        sure = far > margin
        return {"gap_m": -float(far), "need_m": 0.0, "clause": "lease area", "status": TOO_CLOSE if sure else CONFIRM,
                "why": f"{out.area:,.0f} m² lies outside the lease, up to {far:.1f} m", "zone": out}
    gap = float(lease.boundary.distance(working))
    if barrier is None:
        return {"gap_m": gap, "need_m": None, "clause": "lease area", "status": OK,
                "why": "inside the lease; no barrier width was stated, so none was checked", "zone": None}
    status, why = _judge(gap, barrier, None, margin, "")
    zone = working.difference(lease.buffer(-barrier)) if gap < barrier else None
    return {"gap_m": gap, "need_m": float(barrier), "clause": f"barrier: {source.strip()}", "status": status, "why": why,
            "zone": zone}


def _points(geom):
    from shapely import get_coordinates, points
    return list(points(get_coordinates(geom)))


__all__ = ["RULES", "KINDS", "RAJASTHAN", "CENTRAL", "LEASE", "IGNORE", "TOO_CLOSE", "CONFIRM", "NO_RULE", "OK", "check", "plan_notes", "is_plan_note",
           "check_one", "longest"]
