"""Two surveys of one site compared: where the ground went down (dug) or up (dumped, filled) between two dates, how much by area, and how
that stands against the year-wise plan (survey.yearplan).

Both are measured elevation models (survey.terrain). How it is worked out:

* One grid: the project's own model, or cells as large as those of the coarser file. The other model is read at the same places.
* The shift. Two surveys never agree exactly in height. On ground the user says did NOT change (a road, a yard, rock) the difference is
  measured in blocks of 10 m, and its middle value is taken out everywhere. Without such ground nothing can be taken out, and it is said.
  It is read at the files' own cell size whatever the size of the site. Blocks whose heights jump from cell to cell (trees, water, the edge
  of a survey) and blocks that moved against the others are left out and named; with too little left, nothing is compared.
* Water and trees. Heights on water are not ground, and trees grow. Polygons given to leave out count nowhere; what was seen there is said.
* What counts. The difference is averaged over about 2 m; a place counts when that average is more than the smallest change that counts
  and the place is at least 10 m² large. The limit comes from the scatter on the unchanged ground, or is typed. The volume of a place is
  the sum of its own differences, not of the averages.
* The uncertainty printed beside a volume is what the volume moves by if the shift at the working is out as much as it differs between the
  blocks of unchanged ground, with the places that then come in or drop out at the smallest change that counts. It is not a statement of the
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
from survey.terrain import MAX_CELLS, Surface, coarse, read_surface

WINDOW_M, PATCH_M2, BLOCK_M = 2.0, 10.0, 10.0
STRIP_M = 3.0                   # against the plan: the plan draws faces upright, so narrower strips along them mean nothing
LEAST = 0.02                    # metres: no elevation model says anything about less
JUMPY = (0.15, 0.5)             # metres: scatter inside a block of 10 m that steady ground may always have, and may never have
COARSE = 0.5                    # metres: a smallest change that counts above this hides real work, so it is said first
SURE = 1.96                     # 95 of 100 differences of unchanged ground lie within this many times their scatter
LEAVE = ("water (candidate)", "vegetation")       # categories whose heights are not ground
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


def _name(dem):
    from pyproj import CRS
    return CRS.from_wkt(dem.crs_wkt).name


def _overlap(base, other):
    """The bounds both files cover, in the base file's coordinates; and the way from there to the other file's."""
    from pyproj import CRS, Transformer
    a, b = CRS.from_wkt(base.crs_wkt), CRS.from_wkt(other.crs_wkt)
    there = None if a.equals(b) else Transformer.from_crs(a, b, always_xy=True)
    if there is not None:                   # one system written in two ways is one system
        dx, _b, x, _d, dy, y = base.transform
        X, Y = np.meshgrid(x + np.linspace(0, base.width, 5) * dx, y + np.linspace(0, base.height, 5) * dy)
        P, Q = there.transform(X, Y)
        if np.hypot(P - X, Q - Y).max() < 1e-3:
            there = None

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


def _levels(base, other, there, bounds, cell, margin=0, tick=None):
    """(the base file's Surface over the bounds, the other file's Surface, its levels at the cells of the first)."""
    a = _read(base, bounds, cell, margin)
    if tick:
        tick(0.2)
    x, y = a.centres()
    q = x[0] - a.dx / 2, y[-1] - a.dy / 2, x[-1] + a.dx / 2, y[0] + a.dy / 2
    b = _read(other, q if there is None else there.transform_bounds(*q, densify_pts=21), max(a.dx, a.dy), margin=3)
    if tick:
        tick(0.4)
    z = np.empty(a.z.shape)
    for i in range(0, len(y), 256):                                           # in strips: a large site is 4 million points
        X, Y = np.meshgrid(x, y[i:i + 256])
        z[i:i + 256] = b.sample(*((X, Y) if there is None else there.transform(X, Y)))
    return a, b, z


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
    pieces: list = field(default_factory=list)            # [{'name', 'm2', 'used_m2', 'shift_m', 'scatter_m'}]
    warnings: list = field(default_factory=list)


def _ground(base, other, there, base_is_earlier, bounds, geoms, max_cells):
    """The cells of the unchanged polygons at the files' own cell size (a path 3 m wide is lost among the trees beside it on the cells of 2 m
    a large site is compared on): {'v' later - earlier, 'X', 'Y', 'gx', 'gy' the slope of the earlier ground, 'm2', 'piece'}."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    both, seen, out = box(*bounds), [], []
    near = [g.intersection(both) for g in geoms]
    size = sum((g.bounds[2] - g.bounds[0]) * (g.bounds[3] - g.bounds[1]) for g in near if g.area > 0)
    cell = max(*base.cell, *other.cell, math.sqrt(size / max_cells))
    for i, g in enumerate(near):
        g = g.difference(unary_union(seen)) if seen else g
        if g.area <= 0:
            continue
        seen.append(g)
        try:
            a, _b, z = _levels(base, other, there, g.bounds, cell, margin=2)
        except SurveyError:                                                   # a corner of the files: nothing to read
            continue
        d, first = (z - a.z, a.z) if base_is_earlier else (a.z - z, z)
        on = _inside(a, [g]) & np.isfinite(d)
        if not on.any():
            continue
        r, c = np.nonzero(on)
        if min(d.shape) > 1:
            gy, gx = np.gradient(_blur(first, 3), -a.dy, a.dx)
        else:
            gy = gx = np.full(d.shape, np.nan)
        out.append((d[r, c], a.x0 + (c + 0.5) * a.dx, a.y0 - (r + 0.5) * a.dy, gx[r, c], gy[r, c], np.full(len(r), a.cell_area), np.full(len(r), i)))
    return dict(zip(("v", "X", "Y", "gx", "gy", "m2", "piece"), map(np.concatenate, zip(*out)))) if out else None


def _shift(q, names):
    """The Shift from the cells of the unchanged ground (see _ground); names: of its polygons."""
    if q is None or q["m2"].sum() < 25:
        raise SurveyError("The two files hold less than 25 m² of the ground marked as unchanged. Choose a larger or another piece.")
    v, X, Y, piece = q["v"], q["X"], q["Y"], q["piece"].astype(int)
    key = np.stack([piece, np.floor(X / BLOCK_M), np.floor(Y / BLOCK_M)])
    _u, at, count = np.unique(key, axis=1, return_inverse=True, return_counts=True)
    at = at.ravel()
    order = np.argsort(at, kind="stable")
    parts = np.split(order, np.cumsum(count)[:-1])
    m2 = np.array([q["m2"][p].sum() for p in parts])
    full = m2 >= 0.25 * BLOCK_M ** 2
    if not full.any():
        full[:] = True
    mids = np.array([np.median(v[p]) for p in parts])
    rough = np.array([1.4826 * np.median(np.abs(v[p] - m)) for p, m in zip(parts, mids)])
    of = np.array([piece[p[0]] for p in parts])
    bx, by = (np.bincount(at, w) / count for w in (X, Y))
    out = Shift()
    area = lambda on: float(m2[on].sum())

    # 1. blocks that jump from cell to cell are no ground at all
    steady = full & (rough <= np.clip(3 * np.quantile(rough[full], 0.25), *JUMPY))
    if not steady.any() or area(steady) < 25:
        raise SurveyError(f"The ground marked as unchanged is not steady: between the two surveys its heights jump by about {np.median(rough[full]):.1f} m from cell to "
                          "cell, as on trees, water or the edge of a survey. Mark bare, hard ground instead: a road, a yard, rock.")
    for i in np.unique(of[full & ~steady]):
        bad = full & ~steady & (of == i)
        out.warnings.append(f"Unchanged ground '{names[i]}': {area(bad):,.0f} of {area(of == i):,.0f} m² were left out, because the heights there jump by about "
                            f"{np.median(rough[bad]):.1f} m from cell to cell, as on trees, water or the edge of a survey. Draw it on bare ground only.")

    # 2. a sideways offset shows on slopes: down on one side, up on the other
    noise, middle, sideways = max(1e-9, float(np.median(rough[steady]))), float(np.median(mids[steady])), False
    G = np.column_stack([q["gx"], q["gy"]])
    ok = steady[at] & np.isfinite(G).all(axis=1) & (np.abs(v - middle) < 5 * max(noise, 0.02) + 1)
    if ok.sum() > 200:
        A = np.column_stack([G[ok], np.ones(ok.sum())])
        w = v[ok] - middle
        co = np.linalg.lstsq(A, w, rcond=None)[0]
        left = float(np.std(w - A @ co))
        sd = np.sqrt(np.clip(np.diag(np.linalg.pinv(A.T @ A)), 0, None))[:2] * max(left, 1e-3) * 5
        off = float(np.hypot(*co[:2]))
        if G[ok].std(axis=0).min() > 0.02 and sd.max() < 0.3 and off > max(0.3, math.sqrt(q["m2"][0])) and left < 0.8 * float(np.std(w)):
            sideways = True
            out.warnings.append(f"The two surveys lie about {off:.1f} m apart sideways. On steep faces this looks like digging and filling side by side. Have "
                                "one of them moved onto the other (the same ground control points for both).")
    # 3. a tilt goes through all of the blocks; without one, blocks far from the rest did change
    use, reach = steady.copy(), max(0.15, 4 * noise)
    tilt = _tilt(bx[steady], by[steady], mids[steady], reach)
    if tilt is None and not sideways:
        far = steady & (np.abs(mids - middle) > reach)
        if far.sum() > 0.4 * steady.sum():
            each = "; ".join(f"'{names[i]}' {np.median(mids[steady & (of == i)]):+.2f} m" for i in np.unique(of[steady]))
            raise SurveyError(f"The pieces of unchanged ground do not agree on the height difference between the surveys ({each}), so some of it did change. Keep only the "
                              "pieces that are sure.")
        use &= ~far
        if far.any():
            i = int(np.where(far, np.abs(mids - middle), -1).argmax())
            out.warnings.append(f"Part of the ground marked as unchanged did change: by {mids[i] - np.median(mids[use]):+.2f} m near {bx[i]:.0f} E, {by[i]:.0f} N, in "
                                f"'{names[of[i]]}'. {area(far):,.0f} m² like that were left out.")
    elif tilt and tilt[1]:
        out.warnings.append(f"The shift changes by about {100 * tilt[0]:.0f} cm every 100 m, so one of the surveys is tilted. The volumes far from the "
                            "unchanged ground are less sure: choose unchanged ground on every side of the working.")
    out.metres, out.blocks, out.area_m2 = float(np.median(mids[use])), int(use.sum()), area(use)
    out.noise = float(np.median(rough[use]))
    out.spread = float(np.std(mids[use], ddof=1)) if use.sum() >= 3 else None
    out.pieces = [{"name": names[i], "m2": area(of == i), "used_m2": area(use & (of == i)), "shift_m": float(np.median(v[piece == i])),
                   "scatter_m": float(np.median(rough[full & (of == i)])) if (full & (of == i)).any() else None} for i in np.unique(piece)]
    return out


def _rough_shift(q, names):
    """The Shift when one of the files is a coarse model: its own error, metres that change from place to place, is what the pieces of unchanged ground
    disagree by. Each piece counts once, none is taken for ground that changed, and the ± is as wide as they differ."""
    piece = q["piece"].astype(int) if q is not None else np.zeros(0, int)
    of = [i for i in np.unique(piece) if q["m2"][piece == i].sum() >= 25]
    if len(of) < 3:
        raise SurveyError("With such a file only a rough total can be worked out, and the unchanged ground must show how rough: mark at least three pieces of 25 m² or "
                          "more, on different sides of the working.")
    mids = np.array([np.median(q["v"][piece == i]) for i in of])
    scatter = [float(1.4826 * np.median(np.abs(q["v"][piece == i] - m))) for i, m in zip(of, mids)]
    m2 = [float(q["m2"][piece == i].sum()) for i in of]
    out = Shift(metres=float(mids.mean()), blocks=len(of), area_m2=sum(m2), noise=max(1e-9, float(np.median(scatter))),
                spread=float(np.std(mids, ddof=1) * math.sqrt(1 + 1 / len(of))))
    out.pieces = [{"name": names[i], "m2": a, "used_m2": a, "shift_m": float(m), "scatter_m": s} for i, a, m, s in zip(of, m2, mids, scatter)]
    out.warnings.append(f"A ROUGH TOTAL ONLY: the {len(of)} pieces of unchanged ground differ by up to {np.ptp(mids):.1f} m from one another, because of the coarse file. Each "
                        "counts once, and the ± is that wide. It is no limit: about one time in five the true volume lies outside it.")
    return out


def _coarse_shift(q, names):
    """(Shift, whether it is a rough one) for a file that shows no fine detail. Smooth ground that agrees closely on the unchanged pieces is measured as for any
    survey. Where it does not agree, the file itself is the reason: no piece is left out, and the ± is as wide as they differ."""
    try:
        fine = _shift(q, names)
        if SURE * math.hypot(fine.noise, fine.spread or 0.0) <= COARSE and all(p["used_m2"] > 0 for p in fine.pieces):
            if len(fine.pieces) < 3:
                fine.warnings.append("FEWER THAN THREE PIECES OF UNCHANGED GROUND: with a file that shows no fine detail they do not prove that its heights are right elsewhere, and the "
                                     "± may be too small. Mark at least three, on different sides of the working.")
            return fine, False
    except SurveyError as exc:
        try:
            return _rough_shift(q, names), True
        except SurveyError as why:
            raise SurveyError(f"{exc} {why}") from why
    return _rough_shift(q, names), True


def _tilt(x, y, mids, near):
    """(metres per 100 m, whether it is worth saying) when a plane explains the differences between the blocks, every one of them within
    `near` metres; None when it does not."""
    if len(mids) < 6 or np.std(mids) == 0:
        return None
    A = np.column_stack([x - x.mean(), y - y.mean(), np.ones(len(mids))])
    if np.linalg.matrix_rank(A, tol=1e-6 * len(mids) * np.ptp(A, axis=0).max()) < 3:
        return None
    co = np.linalg.lstsq(A, mids, rcond=None)[0]
    metres = float(np.hypot(*co[:2])) * 100
    left = mids - A @ co
    return (metres, metres > 0.03) if np.std(left, ddof=3) < 0.6 * np.std(mids, ddof=1) and np.abs(left).max() <= near else None


class Change:
    """The difference later − earlier with the shift taken out, and the places that count."""

    def __init__(self, base, other, base_is_earlier, unchanged=(), limit=None, max_cells=MAX_CELLS, tick=None, names=(), leave_out=()):
        """base: the project's own DemInfo (its coordinates are used); other: the second file. unchanged: polygons, names: theirs. limit: the
        smallest change that counts, in metres; None: from the unchanged ground. leave_out: [{'name', 'geom'}] of water and trees."""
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
        self.there, self.moved, self.rough = there, there is not None, [t for t in (coarse(base), coarse(other)) if t]
        cell = max(*base.cell, *other.cell)
        cell = max(cell, math.sqrt((self.bounds[2] - self.bounds[0]) * (self.bounds[3] - self.bounds[1]) / max_cells))
        if cell > max(*base.cell, *other.cell):
            cell = min(base.cell) * math.ceil(cell / min(base.cell))
        a, b, z = _levels(base, other, there, self.bounds, cell, tick=tick)
        tick(0.6)
        raw = (z - a.z) if base_is_earlier else (a.z - z)
        if not np.isfinite(raw).any():
            raise SurveyError("There is no place where both files have heights.")
        self.surf = Surface(raw, a.x0, a.y0, a.dx, a.dy, a.native and b.native)
        self.cell, self.area = (a.dx + a.dy) / 2, a.cell_area
        if unchanged:
            names = [n or f"piece {i}" for i, n in enumerate([*names, *[""] * len(unchanged)][:len(unchanged)], 1)]
            unchanged = [g if g.is_valid else g.buffer(0) for g in unchanged]
        try:
            q = _ground(base, other, there, base_is_earlier, self.bounds, unchanged, max_cells) if unchanged else None
            self.shift, self.rough_total = Shift(), False
            if unchanged:
                self.shift, self.rough_total = _coarse_shift(q, names) if self.rough else (_shift(q, names), False)
        except SurveyError as exc:
            raise SurveyError(f"{' '.join(self.rough)} {exc}") from exc if self.rough else exc
        s = self.shift
        self.limit = float(limit if limit is not None else max(LEAST, SURE * math.hypot(s.noise, s.spread or 0.0)))
        self.typed_limit = limit is not None
        d = self.surf.z = raw - (s.metres or 0.0)
        self.skip, self.left_out = np.zeros(d.shape, bool), None
        if leave_out:
            self.skip = _inside(self.surf, [q["geom"] for q in leave_out])
            v = d[self.skip & np.isfinite(d)]
            seen = v.size * self.area
            v = v[np.abs(v) > self.limit]
            self.left_out = {"names": [q["name"] for q in leave_out], "m2": float(seen), "down_m3": float(-v[v < 0].sum()) * self.area,
                             "up_m3": float(v[v > 0].sum()) * self.area}
            d[self.skip] = np.nan
            if not np.isfinite(d).any():
                raise SurveyError("Everything both files cover is drawn as water or vegetation, so nothing is left to compare.")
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
        w += self.rough
        if not self.typed_limit and self.limit > COARSE:
            w.append(f"ONLY CHANGES OF MORE THAN {self.limit:.2f} m ARE COUNTED, because the unchanged ground itself differs by that much between the surveys. Whatever was dug "
                     "or put down in a thinner layer is not in the figures. Mark better unchanged ground, or type the smallest change that counts.")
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
        if self.left_out:
            q = self.left_out
            w.append(f"Left out, as water or vegetation drawn on the map: {', '.join(q['names'][:6])}{' …' if len(q['names']) > 6 else ''} ({q['m2']:,.0f} m²). The heights there went "
                     f"down by {q['down_m3']:,.0f} m³ and up by {q['up_m3']:,.0f} m³. That is not counted: heights on water and on trees are not ground.")
        kinds = {b.kind, o.kind}
        if kinds != {"DTM"}:
            w.append("One file is a DSM and the other a DTM: trees, sheds and vehicles appear as changes." if kinds == {"DSM", "DTM"} else
                     "The heights are of the top of everything: growing or cut trees, vehicles and sheds appear as changes.")
        if self.moved:
            w.append(f"The files are in two coordinate systems ({b.crs_label}, {o.crs_label}); the other file was brought into the first.")
        elif _name(b) != _name(o):
            w.append(f"The files name two coordinate systems ({b.crs_label}, {o.crs_label}). No difference between the two is known here, so they were taken as one. Ask the "
                     "survey team whether both surveys used the same base.")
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
        sure = self.shift.spread
        if sure is not None:                    # a thin layer near the limit comes in or drops out as a whole when the shift is out
            hold, w = np.nan_to_num(self.mean[at]), share * self.area
            far = np.abs(hold) > self.limit - sure
            hold, x, w = hold[far & ok], d[far & ok], w[far & ok]
            vol = lambda e: np.array([((x + e) * w)[hold + e > self.limit].sum(), ((x + e) * w)[hold + e < -self.limit].sum()])
            now = vol(0.0)
            sure = max(sure * changed, *(float(np.abs(vol(e) - now).max()) for e in (sure, -sure)))
        return {"dug_m3": max(0.0, -float(v[code == DUG].sum())), "put_m3": max(0.0, float(v[code == PUT].sum())), "all_net_m3": float(v.sum()), "have_m2": have,
                "changed_m2": changed, "sure_m3": sure,
                "deepest_m": max(0.0, -float(down.min())) if down.size else 0.0, "highest_m": max(0.0, float(up.max())) if up.size else 0.0}

    def of(self, geom):
        """What happened inside a polygon. None when it lies outside the ground both files cover."""
        got = _part(self.surf, geom)
        if got is None:
            return None
        out = self._sum(got)
        if out["have_m2"] <= 0:
            return None
        at, share = got
        skip = float(share[self.skip[at]].sum()) * self.area
        gone = max(0.0, geom.area - out["have_m2"] - skip)
        return dict(out, area_m2=float(geom.area), missing_m2=gone if gone > 0.005 * geom.area + 2 * self.area else 0.0, left_out_m2=skip)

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
            "skipped": True if change.left_out else None, "unseen_m2": float((g.inside & np.isfinite(g.z) & ~np.isfinite(dz)).sum() * g.area),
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
            out.append(f"{f['unseen_m2']:,.0f} m² of the pit are not in both files" + (", or are water or vegetation that is left out" if f.get("skipped") else "") +
                       ": nothing is known there, and what was dug there is missing above.")
        out.append(f"Mineral and cover are told apart by the cover of {d['cover_m']:g} m stated in the plan. Strips narrower than {STRIP_M:g} m along the faces are "
                   "not counted as differences.")
        return out


# ------------------------------------------------------------------------------------------------ the whole comparison
def compare(base, other, base_date, other_date, areas=(), unchanged=(), limit=None, lease=None, plan=None, year=None, max_cells=MAX_CELLS, tick=None,
            names=(), leave_out=()):
    """Everything about two surveys. areas: [{'uid', 'name', 'category', 'geom'}]; unchanged: polygons, names: theirs; leave_out: water and trees, like
    areas; lease: polygon or None; plan, year: see Against (None: not compared). Returns {'record': figures to keep, 'change': Change, 'against': Against or None}."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    a, b = parse_date(base_date, "date of the survey in step 5"), parse_date(other_date, "date of the other survey")
    if a == b:
        raise SurveyError("Both surveys have the same date. Type the date of each survey.")
    c = Change(base, other, a < b, unchanged, limit, max_cells, tick, names, leave_out)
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
        notes.append(f"Outside all the drawn areas {rest['dug_m3']:,.0f} m³ was dug and {rest['put_m3']:,.0f} m³ put down: see the list of places."
                     + (" That is more than inside them. If it is water, trees or the edge of a survey, draw it in Map & review as water or vegetation and accept it: it is then "
                        "left out." if rest["dug_m3"] + rest["put_m3"] > 0.5 * (whole["dug_m3"] + whole["put_m3"]) else ""))
    lost = [r for r in rows if r["missing_m2"] > 0]
    if lost:
        notes.append("Not all of these areas is in both files, and what is missing is not counted: " + ", ".join(
            f"{r['name']} ({r['missing_m2']:,.0f} m²)" for r in lost[:6]) + ("…" if len(lost) > 6 else "") + ".")
    ground = box(*c.bounds).difference(unary_union([q["geom"] for q in leave_out]))
    soft = _not_measured(base, other, c.there, [("all the ground compared", ground), *((q["name"], q["geom"]) for q in areas),
                                                *((n or "unchanged ground", g) for n, g in zip([*names, *[""] * len(unchanged)], unchanged))])
    if soft:
        notes.insert(0, "PROBABLY NOT MEASURED: " + "; ".join(f"{100 * share:.0f} % of {name} in {file}" for name, share, file in soft[:6]) + ("; …" if len(soft) > 6 else "")
                     + ". The heights there are far smoother than the rest of the file, as over still water, or in a gap that the survey software filled with heights of its own. "
                     "What was dug or put down there is not known, but it is in the figures. Draw such ground in Map & review as water and accept it: it is then left out.")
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
              "cell_m": c.cell, "limit_m": c.limit, "typed_limit": c.typed_limit, "shift_m": s.metres, "noise_m": s.noise, "spread_m": s.spread, "blocks": s.blocks, "rough": c.rough_total,
              "unchanged_m2": s.area_m2, "pieces": s.pieces, "left_out": c.left_out, "rows": rows, "whole": whole, "rest": rest if areas else None,
              "places": c.places[:12], "place_count": len(c.places), "soft": max((share for name, share, _f in soft if name == "all the ground compared"), default=0.0),
              "notes": notes + c.warnings, "plan": against.figures if against else None,
              "plan_words": against.words(plan["design"]) if against else []}
    return {"record": record, "change": c, "against": against}


def _not_measured(base, other, there, shapes):
    """[(name, share, file)] of the shapes a good part of which is too smooth in one of the files to be measured ground."""
    from shapely.ops import transform
    from survey.terrain import FILLED, filled
    out = []
    for name, g in shapes:
        for dem, way in ((base, None), (other, there)):
            try:
                share = filled(dem, transform(way.transform, g) if way is not None else g, most=36)[1]
            except (OSError, ValueError):
                continue
            if share >= FILLED:
                out.append((name, share, dem.name))
    return out


def doubt(record):
    """A sentence to stand beside the totals when a good part of the ground was probably never measured; otherwise ''."""
    share = record.get("soft") or 0.0                       # not in comparisons kept before 28-12-2026
    return f"About {100 * share:.0f} % of this ground was probably NOT MEASURED in one of the files. Settle that before using these totals." if share else ""


def _holds(geom, p):
    from shapely.geometry import Point
    return geom.contains(Point(p["x"], p["y"]))


__all__ = ["compare", "doubt", "LEAVE", "Change", "Against", "Shift", "parse_date", "DUG", "PUT", "BEHIND", "EARLY", "NEVER", "AS_PLANNED"]
