"""Georeferencing from control points: the user clicks points on the image and states their coordinates.

Each control point pairs an image position (continuous pixel coordinates, survey.geo convention) with coordinates
the user states in a CRS they choose explicitly (from a surveyor's list, lease pillars, a GPS, or the file's own
ground control points). Nothing is taken from another image or drawing.

Two models, both an affine transform (what survey.geo.Georef applies):

* `similarity` (≥ 2 points): scale, rotation and shift for a north-up map frame (the image's y axis points down, so
  the map is the image reflected: X = p·x + q·y + c, Y = q·x − p·y + f). Square pixels, no shear — what an
  orthophoto or orthomosaic should need.
* `affine` (≥ 3 points, not on one line): also different x/y scales and shear, for scanned or resampled images.

The fit is least squares in a metric CRS: the points' CRS when it is projected; for geographic coordinates
(longitude/latitude) the WGS 84 UTM zone at their centre, so residuals are in metres and the positioning is
recorded in that UTM CRS (stated in its origin text). Each point's residual is reported, and with more points than
the minimum, its leave-one-out residual (where the point lands when the fit is made WITHOUT it), which shows a
wrong point better than a residual the point itself pulled down. With exactly the minimum number of points the
residuals are zero and say nothing; that is stated.

The result is a user-supplied, unverified positioning (kind `user-gcps`). Residuals measure how consistently the
points agree with each other and with an affine model; they are not independent survey accuracy (that needs
checkpoints not used in the fit).
"""
from __future__ import annotations

import math
import time
import uuid
from dataclasses import asdict, dataclass, field

import numpy as np

from survey.geo import Positioning, _crs_label, parse_crs
from survey.raster import SurveyError

MODELS = {"similarity": 2, "affine": 3}
COLLINEAR = 0.02           # affine: smallest / largest singular value of the centred pixel points below this → refused
SPREAD_WARN = 0.10         # points' convex hull under this share of the image → extrapolation warning
SHEAR_WARN_DEG = 2.0
ANISO_WARN = 0.05
OUTLIER_K = 3.0


@dataclass
class ControlPoint:
    x: float                    # image pixel (continuous, pixel-corner convention)
    y: float
    X: float                    # stated coordinate in the points' CRS (easting / longitude)
    Y: float                    # northing / latitude
    label: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: d[k] for k in ("x", "y", "X", "Y", "label", "enabled", "id") if k in d})


@dataclass
class Fit:
    model: str
    affine: tuple               # pixel → fit CRS, GDAL order a, b, c, d, e, f
    fit_crs_wkt: str
    fit_crs_label: str
    input_crs_label: str
    units: str
    used: list                  # ids of the points in the fit
    residuals: dict             # id → [dX, dY, distance] in fit-CRS units (all points; unused ones are checks)
    loo: dict                   # id → leave-one-out distance (used points, when there is redundancy)
    rmse: float
    max_residual: float
    pixel_size: tuple           # ground size of one pixel along x and y (fit-CRS units)
    warnings: list
    redundancy: int             # used points minus the minimum

    def summary(self):
        u = self.units
        head = (f"{self.model}: {len(self.used)} point(s) in {self.fit_crs_label}; pixel {self.pixel_size[0]:.4g} × "
                f"{self.pixel_size[1]:.4g} {u}")
        if self.redundancy == 0:
            return head + "; exactly the minimum number of points — no residuals to judge the fit by."
        worst = max(self.loo.values()) if self.loo else self.max_residual
        return (head + f"; RMSE {self.rmse:.3g} {u} ({self.rmse / max(self.pixel_size):.2g} px), largest residual "
                f"{self.max_residual:.3g} {u}" + (f", largest leave-one-out {worst:.3g} {u}" if self.loo else ""))


def _metric_crs(crs, X, Y):
    """(CRS to fit in, transformer input→fit or None). Geographic input → its WGS 84 UTM zone at the points' centre."""
    if crs.is_projected:
        return crs, None
    from pyproj import CRS, Transformer
    from pyproj.aoi import AreaOfInterest
    from pyproj.database import query_utm_crs_info
    lon, lat = float(np.mean(X)), float(np.mean(Y))
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise SurveyError("These coordinates are not longitude/latitude in degrees (out of range). Check the CRS and "
                          "the order: longitude (east) first, latitude second.")
    info = query_utm_crs_info(datum_name="WGS 84", area_of_interest=AreaOfInterest(lon, lat, lon, lat))
    if not info:
        raise SurveyError("No UTM zone covers these coordinates; enter them in a projected CRS instead.")
    utm = CRS.from_epsg(int(info[0].code))
    return utm, Transformer.from_crs(crs, utm, always_xy=True)


def _solve(model, px, py, X, Y):
    """Affine (a, b, c, d, e, f) by least squares on centred coordinates."""
    mx, my, mX, mY = px.mean(), py.mean(), X.mean(), Y.mean()
    x, y, U, V = px - mx, py - my, X - mX, Y - mY
    if model == "affine":
        A = np.column_stack([x, y])
        (a, b), *_ = np.linalg.lstsq(A, U, rcond=None)
        (d, e), *_ = np.linalg.lstsq(A, V, rcond=None)
    else:                                   # X = p x + q y, Y = q x − p y (reflected similarity: map north up)
        A = np.vstack([np.column_stack([x, y]), np.column_stack([-y, x])])
        rhs = np.concatenate([U, V])
        (p, q), *_ = np.linalg.lstsq(A, rhs, rcond=None)
        a, b, d, e = p, q, q, -p
    c = mX - a * mx - b * my
    f = mY - d * mx - e * my
    return (float(a), float(b), float(c), float(d), float(e), float(f))


def _apply(t, px, py):
    a, b, c, d, e, f = t
    return a * px + b * py + c, d * px + e * py + f


def fit(points, crs_text, model="affine", width=None, height=None):
    """Fit the enabled points. Raises SurveyError when the fit is impossible (too few, duplicate or collinear points,
    no CRS); otherwise returns a Fit with residuals and warnings."""
    if model not in MODELS:
        raise SurveyError(f"Unknown model {model!r} (similarity or affine).")
    crs = parse_crs(crs_text)
    pts = [p for p in points if p.enabled]
    need = MODELS[model]
    if len(pts) < need:
        raise SurveyError(f"The {model} model needs at least {need} control points in use; {len(pts)} given.")
    for i, p in enumerate(pts):
        for q in pts[i + 1:]:
            if math.hypot(p.x - q.x, p.y - q.y) < 1.0:
                raise SurveyError(f"Control points {p.label or p.id} and {q.label or q.id} are on the same image spot.")
            if p.X == q.X and p.Y == q.Y:
                raise SurveyError(f"Control points {p.label or p.id} and {q.label or q.id} have the same coordinates.")
    px = np.array([p.x for p in pts], float)
    py = np.array([p.y for p in pts], float)
    X0 = np.array([p.X for p in pts], float)
    Y0 = np.array([p.Y for p in pts], float)
    fcrs, tr = _metric_crs(crs, X0, Y0)
    allp = list(points)
    AX = np.array([p.X for p in allp], float)
    AY = np.array([p.Y for p in allp], float)
    if tr is not None:
        X, Y = tr.transform(X0, Y0, errcheck=True)
        AX, AY = tr.transform(AX, AY, errcheck=True)
        X, Y, AX, AY = (np.asarray(v, float) for v in (X, Y, AX, AY))
    else:
        X, Y = X0, Y0
    if model == "affine":
        sv = np.linalg.svd(np.column_stack([px - px.mean(), py - py.mean()]), compute_uv=False)
        if sv[0] == 0 or sv[-1] / sv[0] < COLLINEAR:
            raise SurveyError("The control points lie (almost) on one line in the image: an affine fit is undefined "
                              "across it. Add a point away from that line, or use the similarity model.")
    t = _solve(model, px, py, X, Y)
    a, b, c, d, e, f = t
    if a * e - b * d == 0:
        raise SurveyError("The fitted transform is degenerate.")
    ids = [p.id for p in pts]
    res = {}
    for p, ax, ay in zip(allp, AX, AY):
        fx, fy = _apply(t, p.x, p.y)
        res[p.id] = [float(ax - fx), float(ay - fy), float(math.hypot(ax - fx, ay - fy))]
    used_d = np.array([res[i][2] for i in ids])
    rmse = float(np.sqrt(np.mean(used_d ** 2)))
    loo = {}
    if len(pts) > need:
        for k in range(len(pts)):
            m = np.ones(len(pts), bool)
            m[k] = False
            if model == "affine":
                sv = np.linalg.svd(np.column_stack([px[m] - px[m].mean(), py[m] - py[m].mean()]), compute_uv=False)
                if sv[0] == 0 or sv[-1] / sv[0] < COLLINEAR:
                    continue
            tk = _solve(model, px[m], py[m], X[m], Y[m])
            fx, fy = _apply(tk, px[k], py[k])
            loo[ids[k]] = float(math.hypot(X[k] - fx, Y[k] - fy))
    sx, sy = math.hypot(a, d), math.hypot(b, e)
    units = (fcrs.axis_info[0].unit_name if fcrs.axis_info else "") or "units"
    units = {"metre": "m", "meter": "m"}.get(units, units)
    warn = []
    if len(pts) == need:
        warn.append(f"Exactly {need} points: the fit has no redundancy, so the residuals are zero and say nothing. Add "
                    "at least one more point (better: several, spread over the image).")
    if a * e - b * d > 0:
        warn.append("The fit mirrors the image (it is not north-up as a map). Usually easting and northing (or "
                    "longitude and latitude) were swapped, or a point was clicked in the wrong place.")
    if model == "affine":
        if abs(sx / sy - 1) > ANISO_WARN:
            warn.append(f"The fit stretches the image: pixels {sx:.4g} × {sy:.4g} {units}. An orthophoto should have "
                        "square pixels — check the points, or use the similarity model.")
        cosang = (a * b + d * e) / (sx * sy)
        shear = abs(90 - math.degrees(math.acos(max(-1.0, min(1.0, cosang)))))
        if shear > SHEAR_WARN_DEG:
            warn.append(f"The fit shears the image by {shear:.1f}°. An orthophoto should need no shear — check the "
                        "points, or use the similarity model.")
    if width and height and len(pts) >= 3:
        from shapely.geometry import MultiPoint
        hull = MultiPoint(list(zip(px, py))).convex_hull
        share = hull.area / float(width * height)
        if share < SPREAD_WARN:
            warn.append(f"The points cover only {share * 100:.0f} % of the image: positions far from them are "
                        "extrapolated and can be much worse than the residuals suggest. Add points near the edges.")
    elif width and height and len(pts) == 2:
        warn.append("Two points: rotation and scale come from one baseline; positions away from it are extrapolated.")
    if len(pts) > need + 1:
        # a wrong point pulls the fit towards itself, so judge it against the OTHER points: its residual against their
        # median, or its leave-one-out distance against theirs
        r = {i: res[i][2] for i in ids}
        worst = max(r, key=r.get)
        others = [v for k, v in r.items() if k != worst]
        lo_others = [v for k, v in loo.items() if k != worst]
        by_res = r[worst] > OUTLIER_K * max(float(np.median(others)), 1e-12) and r[worst] > 2 * max(sx, sy)
        by_loo = worst in loo and lo_others and loo[worst] > OUTLIER_K * max(float(np.median(lo_others)), max(sx, sy))
        if by_res or by_loo:
            p = next(p for p in pts if p.id == worst)
            warn.append(f"Point {p.label or p.id} disagrees with the others (residual {r[worst]:.3g} {units}, others "
                        f"median {float(np.median(others)):.3g}" + (f"; leave-one-out {loo[worst]:.3g}" if worst in loo
                                                                    else "") +
                        "): check its coordinates and where it was clicked, or switch it off and compare.")
    return Fit(model=model, affine=t, fit_crs_wkt=fcrs.to_wkt(), fit_crs_label=_crs_label(fcrs),
               input_crs_label=_crs_label(crs), units=units, used=ids, residuals=res, loo=loo, rmse=rmse,
               max_residual=float(used_d.max()), pixel_size=(sx, sy), warnings=warn, redundancy=len(pts) - need)


def positioning(f, points, crs_input):
    """The user-supplied Positioning of a fit (kind user-gcps), with the points and figures recorded."""
    origin = (f"user-supplied control points: {len(f.used)} point(s), {f.model} fit in {f.fit_crs_label}"
              + (f" (from {f.input_crs_label})" if f.input_crs_label != f.fit_crs_label else "")
              + (f", RMSE {f.rmse:.3g} {f.units}" if f.redundancy else ", no redundancy") + " (not verified)")
    return Positioning("user-gcps", tuple(f.affine), f.fit_crs_wkt, origin, {
        "points": [p.to_dict() for p in points], "model": f.model, "crs_input": crs_input.strip(),
        "fit_crs": f.fit_crs_label, "rmse": f.rmse, "max_residual": f.max_residual, "units": f.units,
        "residuals": f.residuals, "leave_one_out": f.loo, "warnings": f.warnings,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def file_gcps(info):
    """The ground control points the image file itself carries: (points, CRS text) or ([], None)."""
    import rasterio
    from survey.raster import READ_ENV, open_read
    with rasterio.Env(**READ_ENV):
        with open_read(info.path) as ds:
            g, crs = ds.gcps
    if not g:
        return [], None
    pts = [ControlPoint(float(p.col), float(p.row), float(p.x), float(p.y), label=str(p.id or p.info or i + 1))
           for i, p in enumerate(g)]
    return pts, (crs.to_wkt() if crs else None)


def world_file_extension(image_name):
    ext = image_name.rsplit(".", 1)[-1].lower() if "." in image_name else ""
    return {"jpg": ".jgw", "jpeg": ".jgw", "tif": ".tfw", "tiff": ".tfw", "png": ".pgw", "gif": ".gfw",
            "bmp": ".bpw"}.get(ext, ".wld")


def write_world_file(affine, crs_wkt, path):
    """A world file (pixel-centre convention) and a .prj with the CRS beside it. Returns (world path, prj path)."""
    from pathlib import Path
    from pyproj import CRS
    from survey.geo import world_file_text
    p = Path(path)
    prj = p.with_suffix(".prj")
    tmp = p.with_name(p.name + ".partial")
    tmp.write_text(world_file_text(affine), encoding="ascii")
    tmp.replace(p)
    tmp = prj.with_name(prj.name + ".partial")
    tmp.write_text(CRS.from_wkt(crs_wkt).to_wkt("WKT1_ESRI"), encoding="ascii")
    tmp.replace(prj)
    return p, prj


_DMS = None


def parse_coordinate(text, geographic, axis):
    """A number typed by the user. Projected: plain decimal (spaces and thousands commas allowed; a lone comma is a
    decimal comma). Geographic (axis 'x' = longitude, 'y' = latitude): decimal degrees, or degrees-minutes-seconds
    such as 26°55'30.5"N, 26 55 30.5 N or -74d0m21s; S and W are negative, and a hemisphere letter must suit the
    axis. Raises SurveyError with the reason."""
    import re
    global _DMS
    t = (text or "").strip()
    if not t:
        raise SurveyError("Enter both coordinates.")
    plain = t.replace(" ", "").replace("_", "")
    if "," in plain:                     # only as thousands separators (1,234,567.8); never guessed as a decimal mark
        if not re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", plain):
            raise SurveyError(f"'{text}': use a dot for decimals (commas only between thousands).")
        plain = plain.replace(",", "")
    try:
        v = float(plain)
    except ValueError:
        v = None
    if v is None and geographic:
        if _DMS is None:
            _DMS = re.compile(r"""^\s*([-+])?\s*(\d+(?:[.,]\d+)?)\s*(?:°|º|d|deg|\s)\s*
                                 (?:(\d+(?:[.,]\d+)?)\s*(?:'|′|m|min|\s)\s*)?
                                 (?:(\d+(?:[.,]\d+)?)\s*(?:"|″|''|s|sec)?\s*)?
                                 ([NSEWnsew])?\s*$""", re.X)
        m = _DMS.match(t)
        if not m:
            raise SurveyError(f"'{text}' is not a coordinate (decimal degrees, or degrees minutes seconds).")
        sign, dg, mn, sc, hemi = m.groups()
        num = lambda g: float(g.replace(",", ".")) if g else 0.0
        d, mi, se = num(dg), num(mn), num(sc)
        if mi >= 60 or se >= 60:
            raise SurveyError(f"'{text}': minutes and seconds must be under 60.")
        v = d + mi / 60 + se / 3600
        if hemi:
            h = hemi.upper()
            if (axis == "x" and h in "NS") or (axis == "y" and h in "EW"):
                raise SurveyError(f"'{text}' is a {'latitude' if h in 'NS' else 'longitude'} but the "
                                  f"{'longitude' if axis == 'x' else 'latitude'} is asked here.")
            if h in "SW":
                v = -v
        if sign == "-":
            v = -v
    if v is None:
        raise SurveyError(f"'{text}' is not a number.")
    if not math.isfinite(v):
        raise SurveyError(f"'{text}' is not a finite number.")
    if geographic and abs(v) > (180 if axis == "x" else 90):
        raise SurveyError(f"'{text}' is out of range for a {'longitude' if axis == 'x' else 'latitude'}.")
    return v
