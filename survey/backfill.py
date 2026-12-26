"""Simultaneous backfilling for the year-wise plan (survey.yearplan): waste of a year goes into the part of the pit that is worked out.

MCDR 2017 rule 37(4) asks that waste rock and overburden be filled back into the excavation wherever possible, and RMMCR 2017 rule
29(23) allows dumping inside the ultimate pit only as simultaneous backfilling. How it is worked out here:

* In a year, waste can go only where the pit had its final shape before that year began, at least `keep_m` behind any place
  that is still to be dug, and never on the haul road.
* The fill lies against the pit's walls; towards the open pit, the working and the road it slopes at `slope_deg` from the floor
  there. Its top is level, at most `top_rl`, and never above the ground that was there before.
* Strips of fill narrower than NARROW_M are left out: nothing can be tipped there.
* Each year's cover (without the topsoil, which is stored apart) and rejects, loosened by the swell factor, are put in as far as
  there is room, from the bottom up; the rest goes to the dump. Fill is never moved again.

Not in it: settling, compaction, water, the stability of the fill, and whether mineral lies beneath the floor.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from survey.raster import SurveyError
from survey.yearplan import EPS, _edge_distance, _far, surface


NARROW_M = 4.0


@dataclass(frozen=True)
class Fill:
    top_rl: float
    slope_deg: float
    keep_m: float

    def check(self, d):
        for v, name, lo, hi in ((self.top_rl, "top of the fill (RL)", -500, 9000), (self.slope_deg, "side slope of the fill (degrees)", 10, 45),
                                (self.keep_m, "distance the fill is kept behind the digging (m)", 1, 500)):
            if v is None or not math.isfinite(v):
                raise SurveyError(f"State the {name}, or leave all the backfilling fields blank for none.")
            if not lo <= v <= hi:
                raise SurveyError(f"The {name} must be between {lo:g} and {hi:g}, not {v:g}.")
        if d.swell is None:
            raise SurveyError("State the swell factor: without it the room the waste takes in the pit is not known.")
        if self.top_rl <= d.floor_rl:
            raise SurveyError("The top of the fill is not above the deepest floor.")
        return self


def _room(g, last, ok, open_, f):
    """Metres of fill that fit on each cell of `ok`: under the top level, the old ground, and a slope from every open floor."""
    cap = np.where(g.worked, f.top_rl, np.minimum(f.top_rl, np.where(np.isfinite(g.z), g.z, 0)))
    if open_.any() and ok.any():
        lv = last[open_]
        bin_m = max(0.5, float(lv.max() - lv.min()) / 40)
        k = np.floor((last - lv.min()) / bin_m + 1e-6)                # floors in steps, each taken at its lowest
        t = math.tan(math.radians(f.slope_deg))
        for i in np.unique(k[open_]):
            here = open_ & (k == i)
            cap = np.minimum(cap, float(last[here].min()) + t * _edge_distance(here, g.cell))
    return np.where(ok, np.clip(cap - np.where(ok, last, 0), 0, None), 0.0)


def place(g, d, ends, rows, road, f):
    """Put each year's waste into the pit. Adds 'waste_loose_m3', 'backfill_m3' and 'dump_room_m3' (what is left for the dump) to the
    rows; returns the metres of fill on the grid at the end of each year."""
    import cv2
    f.check(d)
    r = max(1, int(round(NARROW_M / 2 / g.cell)))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    disc = (xx ** 2 + yy ** 2 <= (r + 0.25) ** 2).astype(np.uint8)
    fin = np.isfinite(g.z)
    was = np.where(fin, g.z, 0.0)                                      # the surface when the year begins
    last = np.where(fin, surface(g, d, *ends[-1]), 0.0)
    on = np.zeros(g.z.shape, bool) if road is None else road.on
    thick, out = np.zeros(g.z.shape), []
    for row, (rock, cov) in zip(rows, ends):
        todo = g.inside & fin & (was - last > EPS)
        hole = g.inside & fin & ((np.where(fin, g.z, 0) - was > EPS) | g.worked)
        ok = hole & ~todo & ~on & _far(todo, f.keep_m, g.cell)
        most = np.maximum(thick, _room(g, last, ok, (hole | todo | (on & g.inside)) & fin & ~ok, f))
        most = np.where(cv2.morphologyEx((most > 0.05).astype(np.uint8), cv2.MORPH_OPEN, disc) > 0, most, thick)
        waste, before = row["dump_room_m3"], float(thick.sum() * g.area)
        volume = lambda a: float(a.sum() * g.area)
        if volume(most) - before <= waste:
            now = most
        else:                                                          # level, from the bottom up
            lo, hi = float(last[ok].min()), f.top_rl
            for _i in range(50):
                mid = (lo + hi) / 2
                now = np.maximum(thick, np.where(ok, np.minimum(most, np.clip(mid - last, 0, None)), 0))
                lo, hi = (mid, hi) if volume(now) - before <= waste else (lo, mid)
            now = np.maximum(thick, np.where(ok, np.minimum(most, np.clip(lo - last, 0, None)), 0))
        put = volume(now) - before
        row.update(waste_loose_m3=waste, backfill_m3=put, dump_room_m3=max(0.0, waste - put))
        out.append(now)
        thick, was = now, np.where(fin, surface(g, d, rock, cov), 0.0)
    return out


def findings(g, d, rows, fills, f):
    waste, put = sum(r["waste_loose_m3"] for r in rows), sum(r["backfill_m3"] for r in rows)
    if put < 1:
        return ["Nothing can be filled back within these years: no worked-out part lies far enough behind the digging. A working that starts from "
                "one side leaves worked-out ground sooner."]
    first = next(r["year"] for r in rows if r["backfill_m3"] >= 1)
    area = float((fills[-1] > 0.05).sum() * g.area)
    out = [f"From {first}, {put:,.0f} m³ of the waste ({100 * put / waste:.0f} %) goes back into the worked-out pit over {area:,.0f} m²; "
           f"{waste - put:,.0f} m³ is left for the dump."]
    top = sum(r["topsoil_room_m3"] or 0 for r in rows)
    if top > 0:
        out.append(f"The stored topsoil would cover the filled ground {top / area:.2f} m thick (MCDR 2017 rule 36(2): it is for restoring the land).")
    out.append("Before filling, the ground under the floor must be proved free of mineral (MCDR 2017 rule 14(4)). The fill's stability, settling and "
               "water are not checked.")
    return out


__all__ = ["Fill", "place", "findings"]
