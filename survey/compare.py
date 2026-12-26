"""Two surveys of one site compared: where the ground went down (dug) or up (dumped, filled) between two dates, how much by area, and how
that stands against the year-wise plan (survey.yearplan).

Both are measured elevation models (survey.terrain). How it is worked out:

* One grid: the project's own model, or cells as large as those of the coarser file. The other model is read at the same places.
* The shift. Two surveys never agree exactly in height. On ground the user says did NOT change (a road, a yard, rock) the difference is
  measured in blocks of 10 m, and its middle value is taken out everywhere. Without such ground nothing can be taken out, and it is said.
* What counts. The difference is averaged over about 2 m; a place counts when that average is more than the smallest change that counts
  and the place is at least 10 m² large. The limit comes from the scatter on the unchanged ground, or is typed. The volume of a place is
  the sum of its own differences, not of the averages.
* The uncertainty printed beside a volume is the changed area times the scatter of the shift between the blocks of unchanged ground:
  what the volume moves by if the shift at the working is out as much as it differs between those blocks. It is not a statement of the
  survey's accuracy, which needs independent checkpoints.

What it cannot see: what was dug and filled again between the two dates, trees and vehicles in a DSM, and why the ground changed.
"""
from __future__ import annotations

import datetime
import math
import re
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np

from survey.raster import SurveyError
from survey.terrain import MAX_CELLS, Surface, read_surface

WINDOW_M, PATCH_M2, BLOCK_M = 2.0, 10.0, 10.0
STRIP_M = 3.0                   # against the plan: the plan draws faces upright, so narrower strips along them mean nothing
LEAST = 0.02                    # metres: no elevation model says anything about less
SURE = 1.96                     # 95 of 100 differences of unchanged ground lie within this many times their scatter
DUG, PUT = 1, 2                 # in Change.code
BEHIND, EARLY, NEVER, AS_PLANNED = 1, 2, 3, 4                 # in Against.code


def parse_date(text, what="survey date"):
    """A date typed as 26-12-2026 (also with / or .)."""
    m = re.fullmatch(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\s*", text or "")
    if not m:
        raise SurveyError(f"Type the {what} as day-month-year, like 26-12-2026.")
    try:
        d = datetime.date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        raise SurveyError(f"The {what} {text.strip()} is not a date.") from None
    if d > datetime.date.today():
        raise SurveyError(f"The {what} {text.strip()} lies in the future.")
    return d


def _overlap(base, other):
    """The bounds both files cover, in the base file's coordinates; and the way from there to the other file's."""
    from pyproj import CRS, Transformer
    a, b = CRS.from_wkt(base.crs_wkt), CRS.from_wkt(other.crs_wkt)
    there = None if a.equals(b) else Transformer.from_crs(a, b, always_xy=True)

    def bounds(i):
        dx, _b, x, _d, dy, y = i.transform
        return min(x, x + i.width * dx), min(y, y + i.height * dy), max(x, x + i.width * dx), max(y, y + i.height * dy)
    p, q = bounds(base), bounds(other)
    if there is not None:
        q = there.transform_bounds(*q, densify_pts=21, direction="INVERSE")
    out = max(p[0], q[0]), max(p[1], q[1]), min(p[2], q[2]), min(p[3], q[3])
    if not all(math.isfinite(v) for v in out) or out[2] - out[0] < 2 * max(base.cell) or out[3] - out[1] < 2 * max(base.cell):
        raise SurveyError(f"{base.name} and {other.name} do not cover the same ground. They are of two sites, or one of them is in the wrong "
                          "coordinate system.")
    return out, there


def _read(dem, bounds, cell, margin=0):
    """The Surface over the bounds with cells of about `cell` metres (never finer than the file's own)."""
    k = max(1, int(cell / min(dem.cell) + 0.01))
    w, h = (bounds[2] - bounds[0]) / dem.cell[0] + 2 * margin + 2, (bounds[3] - bounds[1]) / dem.cell[1] + 2 * margin + 2
    return read_surface(dem, bounds, margin, max_cells=w * h * 1.01 if k == 1 else w * h / (k - 0.5) ** 2)


def _blur(z, n):
    """The mean over n × n cells of those that have data; NaN where less than a quarter have."""
    import cv2
    ok = np.isfinite(z)
    a = cv2.blur(np.where(ok, z, 0.0), (n, n), borderType=cv2.BORDER_CONSTANT)
    b = cv2.blur(ok.astype(np.float64), (n, n), borderType=cv2.BORDER_CONSTANT)
    return np.where(ok & (b > 0.25), a / np.maximum(b, 1e-9), np.nan)


def _part(surf, geom):
    """(slices, share of each cell inside) of the part of the grid round a polygon; None when it lies off the grid."""
    h, w = surf.z.shape
    x0, y0, x1, y1 = geom.bounds
    c0, c1 = max(0, math.floor((x0 - surf.x0) / surf.dx)), min(w, math.ceil((x1 - surf.x0) / surf.dx))
    r0, r1 = max(0, math.floor((surf.y0 - y1) / surf.dy)), min(h, math.ceil((surf.y0 - y0) / surf.dy))
    if c1 <= c0 or r1 <= r0:
        return None
    q = Surface(surf.z[r0:r1, c0:c1], surf.x0 + c0 * surf.dx, surf.y0 - r0 * surf.dy, surf.dx, surf.dy, surf.native)
    return (slice(r0, r1), slice(c0, c1)), q.share_inside(geom)


def _inside(surf, geoms):
    """The cells more than half inside any of the polygons."""
    out = np.zeros(surf.z.shape, bool)
    for g in geoms:
        got = _part(surf, g)
        if got:
            out[got[0]] |= got[1] >= 0.5
    return out


@dataclass
class Shift:
    """What the unchanged ground shows. metres: later minus earlier; None: no such ground was given."""
    metres: float | None = None
    noise: float | None = None           # scatter of single cells
    spread: float | None = None          # scatter between the 10 m blocks; None with fewer than three
    blocks: int = 0
    area_m2: float = 0.0
    warnings: list = field(default_factory=list)


def _shift(d, ground, geoms):
    """The Shift from the raw difference d (a Surface) on the unchanged polygons. ground: the earlier levels, to see a sideways offset."""
    on = _inside(d, geoms) & np.isfinite(d.z)
    if on.sum() * d.cell_area < 25:
        raise SurveyError("The two files hold less than 25 m² of the ground marked as unchanged. Choose a larger or another piece.")
    r, c = np.nonzero(on)
    v, X, Y = d.z[r, c], d.x0 + (c + 0.5) * d.dx, d.y0 - (r + 0.5) * d.dy
    key = np.stack([np.floor(X / BLOCK_M), np.floor(Y / BLOCK_M)])
    _u, at, count = np.unique(key, axis=1, return_inverse=True, return_counts=True)
    at = at.ravel()
    order = np.argsort(at, kind="stable")
    parts = np.split(v[order], np.cumsum(count)[:-1])
    full = count * d.cell_area >= 0.25 * BLOCK_M ** 2
    if not full.any():
        full[:] = True
    mids = np.array([np.median(q) for q in parts])[full]
    shift = float(np.median(mids))
    noise = float(1.4826 * np.median(np.abs(v - np.median(v))))
    out = Shift(shift, noise, float(np.std(mids, ddof=1)) if len(mids) >= 3 else None, int(len(mids)), float(on.sum() * d.cell_area))
    bx, by = (np.bincount(at, q)[full] / count[full] for q in (X, Y))
    far = np.abs(mids - shift)
    if far.max() > max(0.15, 4 * noise):
        i = int(far.argmax())
        out.warnings.append(f"Part of the ground marked as unchanged did change: by {mids[i] - shift:+.2f} m near {bx[i]:.0f} E, {by[i]:.0f} N. Leave that "
                            "part out.")
    if len(mids) >= 6 and out.spread:
        A = np.column_stack([bx - bx.mean(), by - by.mean(), np.ones(len(mids))])
        if np.linalg.matrix_rank(A, tol=1e-6 * len(mids) * np.ptp(A, axis=0).max()) == 3:
            co = np.linalg.lstsq(A, mids, rcond=None)[0]
            left = np.std(mids - A @ co, ddof=3)
            tilt = float(np.hypot(*co[:2])) * 100
            if tilt > 0.03 and left < 0.6 * out.spread:
                out.warnings.append(f"The shift changes by about {100 * tilt:.0f} cm every 100 m, so one of the surveys is tilted. The volumes far from the "
                                    "unchanged ground are less sure: choose unchanged ground on every side of the working.")
    s = _blur(ground, 3)
    gy, gx = np.gradient(s, -d.dy, d.dx)
    G = np.column_stack([gx[r, c], gy[r, c]])
    ok = np.isfinite(G).all(axis=1) & (np.abs(v - shift) < 5 * max(noise, 0.02) + 1)
    if ok.sum() > 200:                                       # a sideways offset shows on slopes: down on one side, up on the other
        A = np.column_stack([G[ok], np.ones(ok.sum())])
        w = v[ok] - shift
        co = np.linalg.lstsq(A, w, rcond=None)[0]
        left = float(np.std(w - A @ co))
        sd = np.sqrt(np.clip(np.diag(np.linalg.pinv(A.T @ A)), 0, None))[:2] * max(left, 1e-3) * 5
        off = float(np.hypot(*co[:2]))
        if G[ok].std(axis=0).min() > 0.02 and sd.max() < 0.3 and off > max(0.3, d.dx) and left < 0.8 * float(np.std(w)):
            out.warnings.append(f"The two surveys lie about {off:.1f} m apart sideways. On steep faces this looks like digging and filling side by side. Have "
                                "one of them moved onto the other (the same ground control points for both).")
    return out


class Change:
    """The difference later − earlier with the shift taken out, and the places that count."""

    def __init__(self, base, other, base_is_earlier, unchanged=(), limit=None, max_cells=MAX_CELLS, tick=None):
        """base: the project's own DemInfo (its coordinates are used); other: the second file. unchanged: polygons. limit: the smallest change
        that counts, in metres; None: from the unchanged ground."""
        import cv2
        tick = tick or (lambda f: None)
        if base.fingerprint == other.fingerprint and base.size == other.size:
            raise SurveyError("Both files are the same. Choose the elevation file of the other survey.")
        self.base, self.other, self.base_is_earlier, self.warnings = base, other, base_is_earlier, []
        self.mixed = not (base.datum and other.datum) or base.datum.strip().lower() != other.datum.strip().lower()
        if self.mixed and not unchanged:
            raise SurveyError("The height reference is not the same for both files, or not stated. Then the two can only be compared when you mark some "
                              "ground that did not change.")
        if not unchanged and limit is None:
            raise SurveyError("Mark some ground that did not change, or type the smallest change that counts (m).")
        if limit is not None and not LEAST <= limit <= 10:
            raise SurveyError(f"The smallest change that counts must be between {LEAST:g} and 10 m.")
        self.bounds, there = _overlap(base, other)
        cell = max(*base.cell, *other.cell)
        cell = max(cell, math.sqrt((self.bounds[2] - self.bounds[0]) * (self.bounds[3] - self.bounds[1]) / max_cells))
        if cell > max(*base.cell, *other.cell):
            cell = min(base.cell) * math.ceil(cell / min(base.cell))
        a = _read(base, self.bounds, cell)
        tick(0.2)
        q = self.bounds if there is None else there.transform_bounds(*self.bounds, densify_pts=21)
        b = _read(other, q, max(a.dx, a.dy), margin=3)
        tick(0.4)
        x, y = a.centres()
        z = np.empty(a.z.shape)
        for i in range(0, len(y), 256):                                       # in strips: a large site is 4 million points
            X, Y = np.meshgrid(x, y[i:i + 256])
            z[i:i + 256] = b.sample(*((X, Y) if there is None else there.transform(X, Y)))
        tick(0.6)
        raw = (z - a.z) if base_is_earlier else (a.z - z)
        if not np.isfinite(raw).any():
            raise SurveyError("There is no place where both files have heights.")
        self.surf = Surface(raw, a.x0, a.y0, a.dx, a.dy, a.native and b.native)
        self.cell, self.area = (a.dx + a.dy) / 2, a.cell_area
        self.shift = _shift(self.surf, a.z if base_is_earlier else z, unchanged) if unchanged else Shift()
        s = self.shift
        self.limit = float(limit if limit is not None else max(LEAST, SURE * math.hypot(s.noise, s.spread or 0.0)))
        self.typed_limit = limit is not None
        d = self.surf.z = raw - (s.metres or 0.0)
        self.ok = np.isfinite(d)
        self.mean, near = _blur(d, max(3, round(WINDOW_M / self.cell) | 1)), np.nan_to_num(_blur(d, 3))      # near: keeps the edges in place
        self.clear = self.ok & (np.abs(np.where(self.ok, d, 0.0)) > self.limit)
        tick(0.75)
        self.code, self.label = np.zeros(d.shape, np.uint8), np.zeros(d.shape, np.int32)
        self.places, n = [], 0
        val = np.where(self.ok, d, 0.0)
        m = np.where(np.isfinite(self.mean), self.mean, 0.0)
        for what, hit in ((DUG, (m < -self.limit) & (near < -self.limit)), (PUT, (m > self.limit) & (near > self.limit))):
            count, lab, stats, _mid = cv2.connectedComponentsWithStats(hit.astype(np.uint8), connectivity=4)
            if count < 2:
                continue
            keep = stats[:, cv2.CC_STAT_AREA] * self.area >= PATCH_M2
            keep[0] = False
            vol = np.bincount(lab.ravel(), val.ravel(), minlength=count) * self.area
            keep &= (vol < 0) if what == DUG else (vol > 0)
            wide = np.bincount(lab.ravel(), self.clear.ravel(), minlength=count) * self.area
            new = np.zeros(count, np.int32)
            new[keep] = np.arange(n + 1, n + 1 + keep.sum())
            here = new[lab]
            self.code[here > 0], self.label = what, np.where(here > 0, here, self.label)
            for i in np.nonzero(keep)[0]:
                x0, y0, w, h = stats[i, :4]
                box = (slice(y0, y0 + h), slice(x0, x0 + w))
                peak = np.where(lab[box] == i, np.abs(m[box]), -1)
                r, c = np.unravel_index(int(peak.argmax()), peak.shape)
                self.places.append({"id": int(new[i]), "what": what, "m3": float(abs(vol[i])), "m2": float(wide[i]),
                                    "most_m": float(peak.max()), "x": float(a.x0 + (x0 + c + 0.5) * a.dx), "y": float(a.y0 - (y0 + r + 0.5) * a.dy),
                                    "box": [float(a.x0 + x0 * a.dx), float(a.y0 - (y0 + h) * a.dy), float(a.x0 + (x0 + w) * a.dx), float(a.y0 - y0 * a.dy)]})
            n += int(keep.sum())
        self.places.sort(key=lambda q: -q["m3"])
        tick(0.85)
        self._warn()

    def _warn(self):
        w, s, b, o = self.warnings, self.shift, self.base, self.other
        if s.metres is None:
            w.append("No unchanged ground was marked, so a difference in height between the two surveys is NOT found or taken out: every 10 cm of it "
                     f"moves the volumes by about {0.1 * float((self.clear & (self.code > 0)).sum()) * self.area:,.0f} m³ in all.")
        else:
            w.append(f"On the unchanged ground ({s.area_m2:,.0f} m²) the later survey lies {abs(s.metres):.2f} m {'higher' if s.metres > 0 else 'lower'} than the earlier "
                     "one. This shift is taken out everywhere.")
            if abs(s.metres) > 0.5 and not self.mixed:
                w.append("That is a large shift for two surveys with the same height reference. Check both references before using the figures.")
            if s.spread is None:
                w.append("The unchanged ground is too small to say how sure the volumes are: mark more of it, on several sides of the working.")
            w += s.warnings
            if self.typed_limit and self.limit < SURE * s.noise:
                w.append(f"The smallest change you typed ({self.limit:g} m) is less than the scatter on the unchanged ground ({SURE * s.noise:.2f} m): some of "
                         "what is counted is not real.")
        if self.mixed:
            w.append(f"The height references are {b.datum or 'NOT STATED'} and {o.datum or 'NOT STATED'}: the two are only brought together by the unchanged ground.")
        kinds = {b.kind, o.kind}
        if kinds != {"DTM"}:
            w.append("One file is a DSM and the other a DTM: trees, sheds and vehicles appear as changes." if kinds == {"DSM", "DTM"} else
                     "The heights are of the top of everything: growing or cut trees, vehicles and sheds appear as changes.")
        if b.crs_wkt != o.crs_wkt:
            w.append(f"The files are in two coordinate systems ({b.crs_label}, {o.crs_label}); the other file was brought into the first.")
        if not self.surf.native:
            w.append(f"Worked out on cells of {self.surf.dx:.2f} m averaged from the files.")

    # ------------------------------------------------------------------------------------------------ figures
    def _sum(self, share):
        """The figures of a share (0..1) of every cell of the whole grid or of a part of it, given as (slices, share)."""
        at, share = share
        d, code, ok = self.surf.z[at], self.code[at], self.ok[at]
        v = np.where(ok, d, 0.0) * share * self.area
        have = float(share[ok].sum()) * self.area
        changed = float(share[(code > 0) & self.clear[at]].sum()) * self.area
        m = np.where(share > 0.5, np.nan_to_num(self.mean[at]), 0.0)
        down, up = m[code == DUG], m[code == PUT]
        return {"dug_m3": max(0.0, -float(v[code == DUG].sum())), "put_m3": max(0.0, float(v[code == PUT].sum())), "all_net_m3": float(v.sum()), "have_m2": have,
                "changed_m2": changed, "sure_m3": None if self.shift.spread is None else self.shift.spread * changed,
                "deepest_m": max(0.0, -float(down.min())) if down.size else 0.0, "highest_m": max(0.0, float(up.max())) if up.size else 0.0}

    def of(self, geom):
        """What happened inside a polygon. None when it lies outside the ground both files cover."""
        got = _part(self.surf, geom)
        if got is None:
            return None
        out = self._sum(got)
        if out["have_m2"] <= 0:
            return None
        gone = max(0.0, geom.area - out["have_m2"])
        return dict(out, area_m2=float(geom.area), missing_m2=gone if gone > 0.005 * geom.area + 2 * self.area else 0.0)

    def whole(self):
        every = (slice(None), slice(None))
        out = self._sum((every, np.ones(self.surf.z.shape, np.float32)))
        return dict(out, area_m2=out["have_m2"], missing_m2=0.0)

    def outside(self, geoms):
        """What happened outside all of the polygons."""
        out = self._sum(((slice(None), slice(None)), (~_inside(self.surf, geoms)).astype(np.float32)))
        return dict(out, area_m2=out["have_m2"], missing_m2=0.0)

    def shapes(self, most=400):
        """The outlines of the largest places: [(place, polygon)]."""
        from survey.yearplan import _outlines
        big = {q["id"]: q for q in self.places[:most]}
        code = np.where(np.isin(self.label, list(big)), self.label, 0) if big else np.zeros(self.label.shape, np.int32)
        return [(big[v], g) for v, g in _outlines(SimpleNamespace(surf=self.surf, cell=self.cell), code)]


# ------------------------------------------------------------------------------------------------ against the year plan
class Against:
    """The later survey against the pit the plan asks for at the end of one of its years. The plan must start from the earlier survey."""

    def __init__(self, change, plan, year):
        """plan: the result of survey.yearplan.plan with its grids; year: index of the year whose end is compared."""
        import cv2
        from survey.yearplan import EPS, Design, surface
        if not change.base_is_earlier:
            raise SurveyError("The plan starts from the later survey, so nothing of it can have been dug yet. To compare, keep the elevation file the plan was "
                              "made from in step 5 and choose the newer survey here.")
        g, d = plan["grid"]["ground"], Design(**plan["design"])
        rows, ends, fills = plan["years"], plan["grid"]["ends"], plan["grid"]["fills"]
        s, (h, w) = g.surf, g.z.shape
        X, Y = np.meshgrid(*s.centres())
        dz = change.surf.sample(X, Y)
        r, c = np.floor((change.surf.y0 - Y) / change.surf.dy).astype(int), np.floor((X - change.surf.x0) / change.surf.dx).astype(int)
        on = (r >= 0) & (c >= 0) & (r < change.code.shape[0]) & (c < change.code.shape[1])
        counted = np.zeros((h, w), bool)
        counted[on] = change.code[r[on], c[on]] > 0
        ok = np.isfinite(g.z) & g.inside & np.isfinite(dz)
        z = np.where(np.isfinite(g.z), g.z, 0.0)
        now = z + np.where(counted & np.isfinite(dz), dz, 0.0)
        due = np.where(ok, z - np.where(ok, surface(g, d, *ends[year]), 0.0), 0.0)                       # metres the plan digs by then
        ever = np.where(ok, z - np.where(ok, surface(g, d, *ends[-1]), 0.0), 0.0)
        done = np.where(ok, np.clip(z - now, 0, None), 0.0)
        under = np.zeros((h, w), bool)
        if fills is not None:                                                                            # filled back by then: the digging is out of sight
            under = ok & (fills[year] > 0.05) & (now <= z - due + fills[year] + max(change.limit, 0.3))
            done = np.where(under, np.maximum(done, due), done)
        n = max(1, int(round(STRIP_M / 2 / g.cell)))
        yy, xx = np.mgrid[-n:n + 1, -n:n + 1]
        disc = (xx ** 2 + yy ** 2 <= (n + 0.25) ** 2).astype(np.uint8)

        def wide(a):
            """The depths of a in places that are wide and large enough to mean something."""
            hit = cv2.morphologyEx((a > change.limit).astype(np.uint8), cv2.MORPH_OPEN, disc)
            count, lab, stats, _m = cv2.connectedComponentsWithStats(hit, connectivity=4)
            keep = stats[:, cv2.CC_STAT_AREA] * g.area >= PATCH_M2
            keep[0] = False
            return np.where((cv2.dilate(keep[lab].astype(np.uint8), disc) > 0) & (a > change.limit), a, 0.0)       # with their corners
        behind, early, never = wide(due - done), wide(np.minimum(done, ever) - due), wide(done - np.maximum(ever, due))
        self.code = np.zeros((h, w), np.int32)
        self.code[done > change.limit] = AS_PLANNED
        for v, a in ((BEHIND, behind), (EARLY, early), (NEVER, never)):
            self.code[a > 0] = v
        self.ground = g
        head = plan["grid"]["head"]
        rock = np.where(ok, np.clip(np.where(ok, head, 0.0) - (z - done), 0, None), 0.0)
        vol = lambda a: float(a.sum() * g.area)
        done_t, reached = vol(rock) * d.density, 0.0
        cum = np.cumsum([y["rom_t"] for y in rows])
        i = int(np.searchsorted(cum, done_t))
        if i < len(rows):
            reached = (done_t - (cum[i - 1] if i else 0.0)) / max(rows[i]["rom_t"], EPS)
        put = rows[year].get("dump_m3") is not None
        self.figures = {
            "year": rows[year]["year"], "due_m3": vol(due), "done_m3": vol(done), "behind_m3": vol(behind), "early_m3": vol(early), "never_m3": vol(never),
            "rom_due_t": float(cum[year]), "rom_done_t": done_t, "rom_all_t": float(cum[-1]), "cover_due_m3": float(sum(y["cover_m3"] for y in rows[:year + 1])),
            "cover_done_m3": vol(done - rock), "reached_year": rows[i]["year"] if i < len(rows) else None, "reached": float(reached),
            "raised_m3": vol(np.where(ok & ~under, np.clip(now - z, 0, None), 0.0)), "under_m2": float(under.sum() * g.area),
            "unseen_m2": float((g.inside & np.isfinite(g.z) & ~np.isfinite(dz)).sum() * g.area),
            "dump_due_m3": float(sum(y["dump_m3"] for y in rows[:year + 1])) if put else None}

    def shapes(self):
        """[(BEHIND | EARLY | NEVER | AS_PLANNED, polygon)]"""
        from survey.yearplan import _outlines
        return _outlines(self.ground, self.code)

    def words(self, d):
        """What the figures say, in plain sentences. d: the plan's design."""
        f, out = self.figures, []
        if f["reached_year"] is None:
            out.append(f"{f['rom_done_t']:,.0f} t ROM are dug; the whole plan has {f['rom_all_t']:,.0f} t.")
        else:
            out.append(f"By tonnes the digging stands at {100 * f['reached']:.0f} % of {f['reached_year']}: {f['rom_done_t']:,.0f} t ROM are dug, and the plan asks for "
                       f"{f['rom_due_t']:,.0f} t by the end of {f['year']}.")
        for k, t in (("behind_m3", "planned by then and NOT dug yet"), ("early_m3", "dug early: the plan digs it in a later year"),
                     ("never_m3", "dug where the plan NEVER digs (walls, berms, the road or below the floor)")):
            if f[k] >= 1:
                out.append(f"{f[k]:,.0f} m³ {t}.")
        if f["behind_m3"] < 1 and f["early_m3"] < 1 and f["never_m3"] < 1:
            out.append("The pit is as the plan has it at that date.")
        if f["raised_m3"] > max(100.0, 0.02 * f["done_m3"]):
            out.append(f"{f['raised_m3']:,.0f} m³ lies on top of the old ground inside the pit limit.")
        if f["under_m2"] > 0:
            out.append(f"On {f['under_m2']:,.0f} m² the plan has filled waste back by then. The digging under it cannot be seen and is taken as planned.")
        if f["unseen_m2"] > 0.01 * self.ground.limit.area:
            out.append(f"{f['unseen_m2']:,.0f} m² of the pit are not in both files: nothing is known there.")
        out.append(f"Mineral and cover are told apart by the cover of {d['cover_m']:g} m stated in the plan. Strips narrower than {STRIP_M:g} m along the faces are "
                   "not counted as differences.")
        return out


# ------------------------------------------------------------------------------------------------ the whole comparison
def compare(base, other, base_date, other_date, areas=(), unchanged=(), limit=None, lease=None, plan=None, year=None, max_cells=MAX_CELLS, tick=None):
    """Everything about two surveys. areas: [{'uid', 'name', 'category', 'geom'}]; unchanged: polygons; lease: polygon or None; plan, year: see
    Against (None: not compared). Returns {'record': figures to keep, 'change': Change, 'against': Against or None}."""
    a, b = parse_date(base_date, "date of the survey in step 5"), parse_date(other_date, "date of the other survey")
    if a == b:
        raise SurveyError("Both surveys have the same date. Type the date of each survey.")
    c = Change(base, other, a < b, unchanged, limit, max_cells, tick)
    rows = []
    for q in areas:
        f = c.of(q["geom"])
        if f is not None:
            rows.append(dict(f, uid=q["uid"], name=q["name"], category=q["category"]))
    whole, rest = c.whole(), c.outside([q["geom"] for q in areas])
    notes, days = [], abs((b - a).days)
    for p in c.places:
        inside = [q["name"] for q in areas if _holds(q["geom"], p)]
        p["where"] = ", ".join(inside) or "outside the areas"
    if lease is not None:
        out = c.outside([lease])
        for k, t in (("dug_m3", "dug"), ("put_m3", "put down")):
            if out[k] >= 1:
                notes.append(f"{out[k]:,.0f} m³ was {t} OUTSIDE the lease boundary.")
    if areas and max(rest["dug_m3"], rest["put_m3"]) > max(20.0, 0.02 * (whole["dug_m3"] + whole["put_m3"])):
        notes.append(f"Outside all the drawn areas {rest['dug_m3']:,.0f} m³ was dug and {rest['put_m3']:,.0f} m³ put down: see the list of places.")
    lost = [r for r in rows if r["missing_m2"] > 0]
    if lost:
        notes.append("Not all of these areas is in both files, and what is missing is not counted: " + ", ".join(
            f"{r['name']} ({r['missing_m2']:,.0f} m²)" for r in lost[:6]) + ("…" if len(lost) > 6 else "") + ".")
    for r in rows:
        counted = r["put_m3"] - r["dug_m3"]
        if abs(r["all_net_m3"] - counted) > max(50.0, 0.05 * (r["put_m3"] + r["dug_m3"])):
            notes.append(f"{r['name']}: with every small change counted too, the net change is {r['all_net_m3']:+,.0f} m³ instead of {counted:+,.0f} m³.".replace("+0 m³", "0 m³"))
    if not c.places:
        notes.append("No place changed by more than the smallest change that counts.")
    if tick:
        tick(0.9)
    against = None
    if plan is not None and year is not None:
        against = Against(c, plan, year)
    first, last = (base, other) if a < b else (other, base)
    s = c.shift
    record = {"earlier": {"name": first.name, "kind": first.kind, "datum": first.datum, "date": f"{min(a, b):%d-%m-%Y}"},
              "later": {"name": last.name, "kind": last.kind, "datum": last.datum, "date": f"{max(a, b):%d-%m-%Y}"}, "days": days,
              "cell_m": c.cell, "limit_m": c.limit, "typed_limit": c.typed_limit, "shift_m": s.metres, "noise_m": s.noise, "spread_m": s.spread, "blocks": s.blocks,
              "unchanged_m2": s.area_m2, "rows": rows, "whole": whole, "rest": rest if areas else None, "places": c.places[:12], "place_count": len(c.places),
              "notes": notes + c.warnings, "plan": against.figures if against else None,
              "plan_words": against.words(plan["design"]) if against else []}
    return {"record": record, "change": c, "against": against}


def _holds(geom, p):
    from shapely.geometry import Point
    return geom.contains(Point(p["x"], p["y"]))


__all__ = ["compare", "Change", "Against", "Shift", "parse_date", "DUG", "PUT", "BEHIND", "EARLY", "NEVER", "AS_PLANNED"]
