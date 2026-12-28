"""Heights and volumes from a MEASURED elevation model (DSM or DTM GeoTIFF). Nothing here reads heights from colours.

The elevation file is only read, in bounded windows: at its own cell size while the area holds at most MAX_CELLS
cells, otherwise averaged to a coarser cell (the cell used is always reported). The average is always made from the
file's own cells, never from the small copies (overviews) stored in it for display: those are often single cells picked
out, and put a real beach 1 to 8 cm too high. It must be a single band of real
values in metres; a picture of a DSM (8-bit colours) is refused. A file in degrees (latitude and longitude, as some drone
software saves it) is read in the UTM zone of its middle, on the same datum; no copy is made (_open). The height reference (datum) is
what the user states: a GeoTIFF seldom says it, and levels from two references must not be mixed.

* volume(): material above and below a base surface inside a polygon. Bases: a level (RL), the plane that best fits
  the ground along the polygon's edge, or the edge surface (the edge levels joined by triangles). The choice of base
  is often the largest difference between two volume figures, so both edge bases are worked out and their
  difference is reported beside the answer.
* cut(): digging down to a floor RL, with the cover (soil, kankar, overburden) kept APART from the mineral: the cover
  is the first `cover_m` below the ground, except where the ground is already worked. One recovery applied to
  everything dug would count soil as mineral.
* profile(), sample_line(): ground levels along a line.

Cells partly inside a polygon count by the share inside. Cells without data are never filled: their area is reported
and their volume is left out. The survey software may have filled them already: filled() finds such ground, because it is far
smoother than measured ground, and it is said wherever heights are used. `m3_per_10cm` says how much the volume moves if the surface is 10 cm too high or low
against the base; it is a sensitivity, not a statement of the survey's accuracy (that needs independent checkpoints).
"""
from __future__ import annotations

import math
import warnings
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from survey.raster import READ_ENV, SurveyError

MAX_CELLS = 4_000_000
MISSING_WARN = 0.01             # share of the area without data that is worth a warning
SENTINEL = -9000.0              # undeclared "no data" markers (-9999, -10000, -32767) lie below any real level
OUTSIDE_SLOPE = 0.12            # mean slope across the outline above which it is not at the toe / rim (about 7°)
EDGE_UNEVEN = 0.2               # edge unevenness × area above this share of the volume → warning
BASES = ("level", "edge plane", "edge surface")
ROUGH_M = 2.0                   # heights without any detail finer than this are not a close survey of the ground
STEP_M = 0.2                    # nor are heights rounded to steps of this or more
FILLED = 0.05                   # share of an area far smoother than the rest of the file that is worth a warning
PATCH_M = 1.5                   # metres, and at least nine cells: smaller smooth places are found on any ground


@dataclass
class DemInfo:
    path: str
    name: str
    size: int
    fingerprint: str
    width: int
    height: int
    crs_wkt: str
    crs_label: str
    transform: tuple
    cell: tuple                 # metres along x and y
    nodata: float | None
    kind: str                   # DSM | DTM | unknown, as stated by the user
    datum: str                  # height reference as stated by the user ('' = not stated)
    detail_m: float | None = None   # no detail finer than about this is in the heights (None: not known)
    step_m: float | None = None     # the heights are rounded to steps of this (None: not seen)
    filled: float | None = None     # share of the file that was probably never measured (None: not looked at)
    degrees: str = ""               # the file's own coordinate system when that is in degrees; crs, transform and cell are then those it is read in

    def to_dict(self):
        return dict(asdict(self), transform=list(self.transform), cell=list(self.cell))

    @classmethod
    def from_dict(cls, d):
        return cls(**dict(d, transform=tuple(d["transform"]), cell=tuple(d["cell"])))


def _utm(crs, bounds):
    """The UTM zone, on the same datum, for a file whose coordinate system is in degrees; None when its corners are no degrees."""
    from pyproj import CRS
    from pyproj.crs import ProjectedCRS
    from pyproj.crs.coordinate_operation import UTMConversion
    x, y = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    if not (-180 <= bounds[0] < bounds[2] <= 180 and -80 <= bounds[1] < bounds[3] <= 84):
        return None
    while crs.is_bound:                                      # wrapped together with a way to WGS 84
        crs = crs.source_crs
    zone, south = min(60, int((x + 180) // 6) + 1), y < 0
    if crs.equals(CRS.from_epsg(4326), ignore_axis_order=True):
        return CRS.from_epsg((32700 if south else 32600) + zone)
    return ProjectedCRS(UTMConversion(zone, "S" if south else "N"), f"{crs.name} / UTM zone {zone}{'S' if south else 'N'}", geodetic_crs=crs)


@contextmanager
def _open(source, **opts):
    """The height file as everything here reads it, in metres. source: a path, or a DemInfo, whose grid is then kept to. A file in degrees is seen through a
    view in its UTM zone, worked out while it is read."""
    import rasterio
    from pyproj import CRS
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from survey.raster import open_read
    dem = source if isinstance(source, DemInfo) else None
    with open_read(dem.path if dem else source, OVERVIEW_LEVEL="NONE", **opts) as ds:
        own = CRS.from_wkt(ds.crs.to_wkt()).to_2d() if ds.crs else None
        to = _utm(own, ds.bounds) if own is not None and own.is_geographic and not ds.transform.is_identity else None
        if to is None:
            yield ds
            return
        # between a height and an unmarked "no data" number lies nothing real: then only whole cells are taken over
        how = dict(resampling=Resampling.bilinear, nodata=ds.nodata) if ds.nodata is not None else dict(
            resampling=Resampling.nearest, nodata=-32767.0, **({} if ds.dtypes[0] in ("int16", "int32", "float32", "float64") else {"dtype": "float32"}))
        grid = dict(transform=rasterio.Affine(*dem.transform), width=dem.width, height=dem.height) if dem else {}
        with WarpedVRT(ds, crs=rasterio.crs.CRS.from_wkt(to.to_wkt()), **how, **grid) as view:
            yield view


def inspect_dem(path, kind="unknown", datum=""):
    """DemInfo of an elevation GeoTIFF. Raises SurveyError, in words, for anything that cannot give metres."""
    import rasterio
    from pyproj import CRS
    from survey.geo import _crs_label
    from survey.raster import fingerprint, open_read
    p = Path(path)
    if not p.is_file():
        raise SurveyError(f"No file at {p}.")
    try:
        with rasterio.Env(**READ_ENV), open_read(p) as ds:
            count, dtype, crs, t = ds.count, ds.dtypes[0], ds.crs, ds.transform
            w, h, nodata, unit = ds.width, ds.height, ds.nodata, (ds.units[0] or "").strip().lower()
            corners = tuple(ds.bounds)
    except rasterio.errors.RasterioIOError as exc:
        raise SurveyError(f"{p.name} is not a raster GDAL can read: {str(exc).splitlines()[0]}") from exc
    if count != 1 or dtype in ("uint8", "int8"):
        raise SurveyError(f"{p.name} is a picture ({count} band(s), {dtype}), not an elevation model. Ask for the DSM or "
                          "DTM GeoTIFF with real height values (one band, usually float32).")
    if unit and unit not in ("m", "metre", "metres", "meter", "meters"):
        raise SurveyError(f"{p.name} states its heights in '{unit}', not metres. Convert it first.")
    if crs is None or t.is_identity:
        raise SurveyError(f"{p.name} has no position (coordinate system or transform); it cannot be used.")
    c, own = CRS.from_wkt(crs.to_wkt()).to_2d(), ""
    if t.b or t.d:
        raise SurveyError(f"{p.name} is a rotated raster; export it north-up.")
    if c.is_geographic and (to := _utm(c, corners)) is not None:
        c, own = to, _crs_label(c)
    elif not c.is_projected or c.axis_info[0].unit_name not in ("metre", "meter"):
        raise SurveyError(f"{p.name} is in {c.name}, which is not in metres. Export it in the site's UTM zone.")
    try:
        with rasterio.Env(**READ_ENV), _open(p) as ds:
            t, w, h, nodata = ds.transform, ds.width, ds.height, ds.nodata if own else nodata
        with rasterio.Env(**READ_ENV), open_read(p, OVERVIEW_LEVEL="NONE") as ds:               # its own cells: a view in between would hide steps and blocks
            fine, step = _detail(ds, abs(t.a))
    except rasterio.errors.RasterioError as exc:
        raise SurveyError(f"{p.name} could not be read: {str(exc).splitlines()[0]}") from exc
    info = DemInfo(str(p.resolve()), p.name, p.stat().st_size, fingerprint(p), w, h, c.to_wkt(), _crs_label(c),
                   tuple(t)[:6], (abs(t.a), abs(t.e)), nodata, kind, datum.strip(), fine, step, degrees=own)
    try:
        info.filled = filled(info)[1]
    except (OSError, ValueError):                           # a damaged place is reported where it is used
        pass
    return info


def _detail(ds, cell):
    """(the size, in metres, below which the heights show no detail of their own; the step they are rounded to). None for what cannot
    be told, or for a step too small to matter. cell: metres.

    Measured ground is rough at every size: the bend between three points s apart grows about in step with s, or slower. A coarse model spread over
    small cells is straight or evenly curved in between, so its bends grow with the square of s up to the size of the true cells, or it stands in blocks.
    Rounded heights (satellite models come in whole metres) make steps that look like roughness: bends no larger than the step say nothing."""
    from rasterio.windows import Window
    w, h = min(ds.width, 4096), min(ds.height, 64)
    steps = [2 ** k for k in range(12) if 2 ** (k + 2) < w]
    if len(steps) < 2 or h < 2:
        return None, None
    across, bends, still, levels = min(3, math.ceil(ds.width / w)), [], [], []
    for i in range(12):
        for j in range(across):
            z = ds.read(1, window=Window(int((ds.width - w) * (j + 0.5) / across), int((ds.height - h) * (i + 0.5) / 12), w, h), masked=True)
            z = z.astype(np.float64).filled(np.nan)
            z[~np.isfinite(z) | (z <= SENTINEL)] = np.nan
            if np.isfinite(z).sum() < 2000 or np.nanmax(z) - np.nanmin(z) < 0.05:
                continue
            levels.append(np.unique(np.round(z[np.isfinite(z)], 4)))
            row = []
            for s in steps:
                b = np.abs(z[:, :-2 * s] - 2 * z[:, s:-s] + z[:, 2 * s:])
                b = b[np.isfinite(b)]
                row.append(b.mean() if b.size > 500 else np.nan)
            bends.append(row)
            d = np.diff(z, axis=1)
            seen = np.isfinite(d).sum(axis=0) >= h / 2
            if seen.sum() > 50:
                still.append(float((np.nan_to_num(d[:, seen]) == 0).all(axis=0).mean()))
    if not bends:
        return None, None
    levels = np.unique(np.concatenate(levels))
    step = float(np.diff(levels).min()) if len(levels) > 5 else 0.0
    if step < STEP_M or np.abs((levels - levels[0]) / step - np.round((levels - levels[0]) / step)).max() > 0.02:
        step = 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)     # a step for which no place had enough
        b = np.nanmedian(np.array(bends), axis=0)
    size = None
    for s, one, two in zip(steps, b, b[1:]):
        if not (np.isfinite(one) and np.isfinite(two)):
            break
        size = s
        if one > max(0.001, step) and two < 2 ** 1.7 * one:             # rough at this size, by more than the file's rounding
            break
    if size is None:
        return None, step or None
    block = 1 / max(1e-3, 1 - np.median(still)) if still and np.median(still) > 0.6 else 1
    return float(max(size, block) * cell), step or None


def _bends(z):
    """How far each cell stands off the straight line between its neighbours (m), across or along, whichever is more; NaN where neither is known."""
    out = np.full(z.shape, np.nan)
    mid = 2 * z[1:-1, 1:-1]
    out[1:-1, 1:-1] = np.fmax(np.abs(z[1:-1, :-2] - mid + z[1:-1, 2:]), np.abs(z[:-2, 1:-1] - mid + z[2:, 1:-1]))
    return out


def _heights(ds, c, r, w, h):
    from rasterio.windows import Window
    z = ds.read(1, window=Window(c, r, w, h), masked=True).astype(np.float64).filled(np.nan)
    z[~np.isfinite(z) | (z <= SENTINEL)] = np.nan
    return z


def _patches(b, limit, k):
    """The cells of patches k cells wide in which hardly one cell bends more than limit."""
    import cv2
    core = cv2.blur((np.isfinite(b) & (b <= limit)).astype(np.float32), (k, k)) > 0.95
    return cv2.dilate(core.astype(np.uint8), np.ones((k, k), np.uint8)) > 0


def _patch(cell):
    return min(61, max(9, 2 * round(PATCH_M / cell / 2) + 1))


@lru_cache(maxsize=16)
def _too_smooth(path, size, changed, cell):
    """(the bend (m) below which a cell of this file is far smoother than its measured ground, the share of the file that is). The bend is 0.0 when the file
    cannot tell, because it is smooth all over or its heights are rounded too much."""
    import rasterio
    from survey.raster import READ_ENV, open_read
    n, found, level = 14, [], 0.0
    with rasterio.Env(**READ_ENV), open_read(path, OVERVIEW_LEVEL="NONE") as ds:
        w, h = min(128, ds.width), min(128, ds.height)
        spread = lambda size, one: (size - one) * (np.arange(n) + 0.5) / n if size > n * one else np.linspace(0, size - one, math.ceil(size / one))
        for r in spread(ds.height, h):
            for c in spread(ds.width, w):
                z = _heights(ds, int(c), int(r), w, h)
                b = _bends(z)
                if np.isfinite(b).any():
                    found.append(b.astype(np.float32))
                    level = max(level, float(np.nanmax(np.abs(z))))
    b = np.concatenate([q[np.isfinite(q)] for q in found]) if found else np.zeros(0)
    if b.size < 2000:
        return 0.0, 0.0
    limit, grain = 0.04 * float(np.quantile(b, 0.75)), float(np.spacing(np.float32(level)))        # the finest step such a number can show
    near = max(1e-4, 2 * grain)
    for step in (0.1, 0.05, 0.02, 0.01, 0.005, 0.002):                                             # heights written with two decimals, for example
        if step > 8 * near and (np.abs(b / step - np.round(b / step)) * step <= near).mean() > 0.95:
            grain = step
            break
    if limit <= 2 * grain:
        return 0.0, 0.0
    return limit, sum(int((_patches(q, limit, _patch(cell)) & np.isfinite(q)).sum()) for q in found) / b.size


def filled(dem, geom=None, most=64):
    """(m², share) of the ground in geom (None: of the whole file) whose heights are far smoother than the rest of the file: still water, or a gap that the
    survey software filled with heights of its own. A large area is judged from `most` places spread over it. (0, 0) for a file without fine detail,
    of which coarse() speaks."""
    import rasterio
    from rasterio.features import geometry_mask
    from shapely.geometry import box
    from shapely.prepared import prep
    st = Path(dem.path).stat()
    limit, share = (0.0, 0.0) if coarse(dem) else _too_smooth(dem.path, st.st_size, st.st_mtime_ns, max(dem.cell))
    a, _b, x0, _d, e, y0 = dem.transform
    if not limit or geom is None:
        return share * dem.width * dem.height * abs(a * e), share
    lo_x, lo_y, hi_x, hi_y = geom.bounds
    c0, c1 = max(0, math.floor((lo_x - x0) / a)), min(dem.width, math.ceil((hi_x - x0) / a))
    r0, r1 = max(0, math.floor((hi_y - y0) / e)), min(dem.height, math.ceil((lo_y - y0) / e))
    if c1 <= c0 or r1 <= r0:
        return 0.0, 0.0
    n, k = 256, _patch(max(dem.cell))
    far = max(1, math.ceil(math.sqrt((c1 - c0) * (r1 - r0) / n ** 2 / 4000)))
    places = [(c, r) for r in range(r0, r1, n * far) for c in range(c0, c1, n * far)]
    near = prep(geom)
    places = [(c, r) for c, r in places if near.intersects(box(x0 + c * a, y0 + (r + n) * e, x0 + (c + n) * a, y0 + r * e))]
    places = [places[i] for i in np.unique(np.linspace(0, len(places) - 1, min(most, len(places))).astype(int))] if places else []
    have = smooth = 0
    with rasterio.Env(**READ_ENV), _open(dem) as ds:
        for c, r in places:
            left, top = max(0, c - k), max(0, r - k)
            w, h = min(dem.width, c + n + k) - left, min(dem.height, r + n + k) - top
            if min(w, h) < 3:
                continue
            b = _bends(_heights(ds, left, top, w, h))
            ok = np.isfinite(b)
            soft = _patches(b, limit, k)
            on = np.zeros(b.shape, bool)
            on[max(r, r0) - top:min(r + n, r1) - top, max(c, c0) - left:min(c + n, c1) - left] = True
            on &= geometry_mask([geom], b.shape, rasterio.Affine(a, 0, x0 + left * a, 0, e, y0 + top * e), all_touched=True, invert=True)
            have, smooth = have + int((on & ok).sum()), smooth + int((on & ok & soft).sum())
    share = smooth / have if have else 0.0
    return share * geom.area, share


def filled_note(dem, geom=None, what="this area"):
    """A sentence when a good part of an area is probably not measured at all; otherwise ''."""
    try:
        m2, share = filled(dem, geom) if geom is not None else (0.0, dem.filled or 0.0)
    except (OSError, ValueError):
        return ""
    if share < FILLED:
        return ""
    return (f"About {100 * share:.0f} % of {what}{f' ({m2:,.0f} m²)' if geom is not None else ''} is far smoother in {dem.name} than the rest of the file, as over still water, or in a "
            "gap that the survey software filled with heights of its own. Heights there are probably NOT MEASURED: look at the photo, and do not use figures from such ground.")


def coarse(dem):
    """A sentence when the heights are much coarser than a close survey, whatever the size of the file's cells; otherwise ''."""
    cell, say, why = max(dem.cell), [], ""
    if cell >= ROUGH_M:
        say.append(f"has cells of {cell:.3g} m")
    elif (dem.detail_m or 0) >= ROUGH_M:
        say.append(f"shows NO DETAIL FINER THAN ROUGHLY {dem.detail_m:.0f} m, although its cells are {cell:.2g} m")
        why = "It was made from a coarser model (from a satellite, or from contours) or smoothed strongly. "
    if (dem.step_m or 0) >= STEP_M:
        say.append("gives its heights in WHOLE METRES only" if dem.step_m == 1 else f"gives its heights only in STEPS OF {dem.step_m:.2g} m")
    return f"{dem.name} {', and '.join(say)}. {why}It is not a close survey of this ground: volumes and contours from it are rough." if say else ""



class Surface:
    """Ground levels on a regular grid over a window of the elevation model."""

    def __init__(self, z, x0, y0, dx, dy, native):
        self.z, self.x0, self.y0, self.dx, self.dy, self.native = z, x0, y0, dx, dy, native

    @property
    def cell_area(self):
        return self.dx * self.dy

    def centres(self):
        h, w = self.z.shape
        return self.x0 + (np.arange(w) + 0.5) * self.dx, self.y0 - (np.arange(h) + 0.5) * self.dy

    def share_inside(self, geom):
        """Share (0..1) of every cell that lies inside the geometry."""
        import rasterio.features as RF
        from affine import Affine
        h, w = self.z.shape
        sub = 8 if h * w <= 250_000 else 4 if h * w <= 1_000_000 else 2
        t = Affine(self.dx / sub, 0, self.x0, 0, -self.dy / sub, self.y0)
        m = RF.rasterize([(geom, 1)], out_shape=(h * sub, w * sub), transform=t, fill=0, dtype="uint8")
        return m.reshape(h, sub, w, sub).mean(axis=(1, 3), dtype=np.float32)

    def sample(self, x, y):
        """Bilinear levels at points; NaN where any of the four cells around has no data or lies outside."""
        h, w = self.z.shape
        c = (np.asarray(x, float) - self.x0) / self.dx - 0.5
        r = (self.y0 - np.asarray(y, float)) / self.dy - 0.5
        c0, r0 = np.floor(c).astype(int), np.floor(r).astype(int)
        ok = (c0 >= 0) & (r0 >= 0) & (c0 + 1 < w) & (r0 + 1 < h)
        out = np.full(c.shape, np.nan)
        a, b, fc, fr = c0[ok], r0[ok], (c - c0)[ok], (r - r0)[ok]
        z = self.z
        out[ok] = ((z[b, a] * (1 - fc) + z[b, a + 1] * fc) * (1 - fr)
                   + (z[b + 1, a] * (1 - fc) + z[b + 1, a + 1] * fc) * fr)
        return out


def read_surface(dem, bounds, margin=3, max_cells=MAX_CELLS):
    """The Surface over bounds (minx, miny, maxx, maxy in the model's CRS) plus a few cells, NaN without data."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import Window
    a, _b, c, _d, e, f = dem.transform
    if a < 0 or e > 0:
        raise SurveyError(f"{dem.name} is stored flipped; export it north-up.")
    c0 = max(0, math.floor((bounds[0] - c) / a) - margin)
    r0 = max(0, math.floor((bounds[3] - f) / e) - margin)
    c1 = min(dem.width, math.ceil((bounds[2] - c) / a) + margin)
    r1 = min(dem.height, math.ceil((bounds[1] - f) / e) + margin)
    if c1 - c0 < 2 or r1 - r0 < 2:
        raise SurveyError(f"This place is outside {dem.name}.")
    w, h = c1 - c0, r1 - r0
    k = max(1, math.ceil(math.sqrt(w * h / max_cells)))
    ow, oh = max(2, w // k), max(2, h // k)
    how = dict(window=Window(c0, r0, w, h), out_shape=(oh, ow), resampling=Resampling.average if k > 1 else Resampling.nearest)
    try:
        with rasterio.Env(**READ_ENV), _open(dem) as ds:
            if ds.nodata is None:
                z = ds.read(1, masked=True, **how).astype(np.float64).filled(np.nan)
            else:                                       # the mask of an averaged read is that of single cells: the marker itself is sure
                z = ds.read(1, **how)
                gone = z == np.asarray(ds.nodata, z.dtype)
                z = np.where(gone, np.nan, z.astype(np.float64))
    except rasterio.errors.RasterioError as exc:
        raise SurveyError(f"{dem.name} could not be read here: {str(exc).splitlines()[0][:200]}") from exc
    z[~np.isfinite(z) | (z <= SENTINEL)] = np.nan
    return Surface(z, c + c0 * a, f + r0 * e, a * w / ow, -e * h / oh, k == 1)


def _edge(surf, geom):
    """(x, y, z) along the outer edge, about one point per cell; points without data are left out."""
    ring = geom.exterior
    n = int(np.clip(math.ceil(ring.length / max(surf.dx, surf.dy)), 12, 1500))
    pts = [ring.interpolate(i / n, normalized=True) for i in range(n)]
    x, y = np.array([p.x for p in pts]), np.array([p.y for p in pts])
    z = surf.sample(x, y)
    ok = np.isfinite(z)
    if ok.sum() < max(6, 0.8 * n):
        raise SurveyError("The elevation model has no data along more than a fifth of this outline's edge, so a base "
                          "cannot be taken from it. Give a base level, or redraw the edge.")
    return x[ok], y[ok], z[ok]


def _slope_outside(surf, geom):
    """Mean slope of the ground just outside the outline, seen going outwards (+ rising, − falling). A site that
    slopes one way cancels out round the outline; a heap outlined above its toe does not."""
    step = max(1.0, 2 * surf.dx, 2 * surf.dy)
    outer = geom.buffer(step, join_style="mitre").exterior
    n = int(np.clip(math.ceil(outer.length / step), 24, 1000))
    from shapely.ops import nearest_points
    from shapely.geometry import Polygon
    solid = Polygon(geom.exterior)
    out = [outer.interpolate(i / n, normalized=True) for i in range(n)]
    inn = [nearest_points(solid, q)[0] for q in out]
    dist = np.array([a.distance(b) for a, b in zip(out, inn)])
    dz = surf.sample([q.x for q in out], [q.y for q in out]) - surf.sample([q.x for q in inn], [q.y for q in inn])
    ok = np.isfinite(dz) & (dist > 0)
    return float(np.mean(dz[ok] / dist[ok])) if ok.sum() >= 0.5 * n else None


def _base(surf, geom, base, level):
    X, Y = np.meshgrid(*surf.centres())
    if base == "level":
        if level is None or not math.isfinite(level):
            raise SurveyError("Give the base level (RL in metres).")
        return np.full(surf.z.shape, float(level)), None
    x, y, z = _edge(surf, geom)
    mx, my = x.mean(), y.mean()
    co, *_ = np.linalg.lstsq(np.column_stack([x - mx, y - my, np.ones(len(x))]), z, rcond=None)
    plane = co[0] * (X - mx) + co[1] * (Y - my) + co[2]
    rms = float(np.sqrt(np.mean((co[0] * (x - mx) + co[1] * (y - my) + co[2] - z) ** 2)))
    if base == "edge plane":
        return plane, rms
    from matplotlib.tri import LinearTriInterpolator, Triangulation
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        t = Triangulation(x - mx, y - my)
        p = np.column_stack([t.x, t.y])[t.triangles]
        u, v = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
        longest = np.sqrt(np.max([(u ** 2).sum(1), (v ** 2).sum(1), ((u - v) ** 2).sum(1)], axis=0))
        t.set_mask(np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) < 1e-6 * longest)      # points along a straight edge: triangles without height
        s = LinearTriInterpolator(t, z)(X - mx, Y - my)
    s = np.ma.filled(s, np.nan)
    return np.where(np.isfinite(s), s, plane), rms          # half cells just outside the triangles: the plane


def _polygon(geom):
    if geom.geom_type != "Polygon" or geom.is_empty or not geom.is_valid:
        raise SurveyError("Volumes need one valid polygon.")
    return geom


def _covered(surf, geom, dem=None):
    """(share of each cell counted, area with data, area without data, warnings)."""
    share = surf.share_inside(geom)
    valid = np.isfinite(surf.z)
    have = float(share[valid].sum()) * surf.cell_area
    missing = max(0.0, geom.area - have)
    if have <= 0:
        raise SurveyError("The elevation model has no data inside this outline.")
    if missing < 0.002 * geom.area:                         # rasterising a sloping edge: not missing data
        missing = 0.0
    warn = [t for t in (coarse(dem), filled_note(dem, geom)) if t] if dem else []
    if missing > MISSING_WARN * geom.area:
        warn.append(f"No height data over {missing:,.0f} m² ({100 * missing / geom.area:.0f} %) of this area: its volume "
                    "is NOT included.")
    if not surf.native:
        warn.append(f"Large area: worked out on {surf.dx:.2f} m cells averaged from the elevation model.")
    return np.where(valid, share, 0.0), have, missing, warn


def volume(dem, geom, base="edge surface", level=None, max_cells=MAX_CELLS):
    """Material above and below a base surface inside a polygon (geometry in the elevation model's CRS)."""
    if base not in BASES:
        raise SurveyError(f"Unknown base {base!r}.")
    _polygon(geom)
    surf = read_surface(dem, geom.bounds, margin=3 + math.ceil(max(2.0, 1.0 / min(dem.cell))), max_cells=max_cells)
    share, area, missing, warn = _covered(surf, geom, dem)
    z = np.nan_to_num(surf.z)

    def against(b):
        d = (z - b) * share * surf.cell_area
        return float(d[d > 0].sum()), float(-d[d < 0].sum())
    b, rms = _base(surf, geom, base, level)
    above, below = against(b)
    out = {"base": base, "level": level if base == "level" else None, "above_m3": above, "below_m3": below,
           "net_m3": above - below, "area_m2": area, "missing_m2": missing, "cell_m": [surf.dx, surf.dy],
           "min_rl": float(surf.z[share > 0].min()), "max_rl": float(surf.z[share > 0].max()),
           "m3_per_10cm": 0.1 * area, "edge_rms_m": rms, "other_base": None}
    if base != "level":
        other = "edge plane" if base == "edge surface" else "edge surface"
        oa, ob = against(_base(surf, geom, other, None)[0])
        out["other_base"] = {"base": other, "above_m3": oa, "below_m3": ob}
        main, alt = (above, oa) if above >= below else (below, ob)
        if main > 0 and abs(main - alt) > 0.05 * main:
            warn.append(f"The base matters here: {main:,.0f} m³ with the {base}, {alt:,.0f} m³ with the {other}. Check "
                        "that the outline follows the toe (or the rim), or give a known base level.")
        if main > 0 and rms * area > EDGE_UNEVEN * main:
            warn.append(f"The ground along the outline is uneven (about {rms:.1f} m either way from a plane), which is much "
                        "for this volume. Check that the outline does not run over another heap, wall or vehicle.")
        s = _slope_outside(surf, geom)
        out["slope_outside"] = s
        if s is not None and above >= below and s < -OUTSIDE_SLOPE:
            warn.append("The ground keeps FALLING outside this outline: it is drawn above the toe of the heap, so the volume "
                        "is too small. Draw it at the foot of the slope.")
        elif s is not None and below > above and s > OUTSIDE_SLOPE:
            warn.append("The ground keeps RISING outside this outline: it is drawn below the rim of the pit, so the volume "
                        "is too small. Draw it along the top edge.")
    out["warnings"] = warn
    return out


def cut(dem, geom, floor_rl, cover_m=None, worked=(), density=None, recovery_pct=None, swell=None,
        max_cells=MAX_CELLS):
    """Digging a polygon down to floor_rl, cover and mineral kept apart. `worked`: polygons where the cover is already
    gone (existing pits). cover_m must be stated (0 for none). Tonnes need density (t/m³) and recovery (%); dump
    room needs the swell factor. Nothing is assumed when a value is not given: that figure is None."""
    _polygon(geom)
    if floor_rl is None or not math.isfinite(floor_rl):
        raise SurveyError("Give the floor level (RL in metres).")
    if cover_m is None or not (0 <= cover_m < 500):
        raise SurveyError("State the thickness of the cover (soil, kankar, overburden) in metres; enter 0 if there is "
                          "none. Without it, soil would be counted as mineral.")
    for v, name, lo, hi in ((density, "Density", 0.5, 6), (recovery_pct, "Recovery", 0, 100), (swell, "Swell factor", 1, 3)):
        if v is not None and not (lo <= v <= hi):
            raise SurveyError(f"{name} {v:g} is outside {lo:g} to {hi:g}.")
    surf = read_surface(dem, geom.bounds, max_cells=max_cells)
    share, area, missing, warn = _covered(surf, geom, dem)
    depth = np.clip(np.nan_to_num(surf.z, nan=floor_rl) - floor_rl, 0, None)
    fresh = np.ones(depth.shape, np.float32)
    for g in worked:
        if g.intersects(geom):
            fresh = np.minimum(fresh, 1 - surf.share_inside(g))
    cover = np.minimum(depth, cover_m) * fresh
    A = share * surf.cell_area
    total, cov = float((depth * A).sum()), float((cover * A).sum())
    mineral = total - cov
    out = {"floor_rl": floor_rl, "cover_m": cover_m, "total_m3": total, "cover_m3": cov, "mineral_ground_m3": mineral,
           "area_m2": area, "missing_m2": missing, "max_depth_m": float((depth * (share > 0)).max()),
           "cell_m": [surf.dx, surf.dy], "m3_per_10cm": 0.1 * float(A[depth > 0].sum()), "rom_t": None,
           "saleable_t": None, "reject_m3": None, "dump_room_m3": None, "if_cover_ignored_t": None}
    if total <= 0:
        warn.append(f"The ground is already at or below RL {floor_rl:g}: nothing to dig.")
    if density is not None:
        out["rom_t"] = mineral * density
    if recovery_pct is not None:
        out["reject_m3"] = mineral * (1 - recovery_pct / 100)
        if density is not None:
            out["saleable_t"] = mineral * density * recovery_pct / 100
            out["if_cover_ignored_t"] = total * density * recovery_pct / 100
        if swell is not None:
            out["dump_room_m3"] = (cov + out["reject_m3"]) * swell
    out["warnings"] = warn
    return out


def sample_line(dem, line, at=(), max_points=4000):
    """(chainages, x, y, levels) along a line, NaN without data: evenly spaced (about one point per cell, at most
    max_points) plus the chainages in `at`. Read piece by piece, so a long line keeps the model's own cell size."""
    import shapely
    if line.geom_type != "LineString" or line.length <= 0:
        raise SurveyError("A height profile needs a line.")
    n = int(np.clip(math.ceil(line.length / min(dem.cell)), 2, max_points))
    extra = np.asarray(at, float)
    d = np.unique(np.concatenate([np.linspace(0, line.length, n + 1), extra[(extra >= 0) & (extra <= line.length)]]))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(line, d))
    x, y, z = xy[:, 0], xy[:, 1], np.full(len(d), np.nan)
    a, _b, c, _d, e, f = dem.transform
    X1, Y1 = c + dem.width * a, f + dem.height * e
    i, reach, touched = 0, 700 * min(dem.cell), False
    while i < len(d):
        j = max(i + 1, int(np.searchsorted(d, d[i] + reach, "right")))
        bx = (x[i:j].min(), y[i:j].min(), x[i:j].max(), y[i:j].max())
        if bx[2] >= c and bx[0] <= X1 and bx[3] >= Y1 and bx[1] <= f:
            touched = True
            z[i:j] = read_surface(dem, bx).sample(x[i:j], y[i:j])
        i = j
    if not touched:
        raise SurveyError(f"This place is outside {dem.name}.")
    if not np.isfinite(z).any():
        raise SurveyError("The elevation model has no data along this line.")
    return d, x, y, z


def profile(dem, line, max_points=4000):
    """Ground levels along a line: {'chainage_m', 'rl', 'length_m', 'min_rl', 'max_rl', 'missing_points'}; None where
    there is no data."""
    d, _x, _y, z = sample_line(dem, line, max_points=max_points)
    ok = np.isfinite(z)
    return {"chainage_m": [float(v) for v in d], "rl": [float(v) if k else None for v, k in zip(z, ok)],
            "length_m": float(line.length), "min_rl": float(z[ok].min()), "max_rl": float(z[ok].max()),
            "missing_points": int((~ok).sum())}


__all__ = ["BASES", "DemInfo", "coarse", "inspect_dem", "read_surface", "volume", "cut", "profile", "sample_line"]
