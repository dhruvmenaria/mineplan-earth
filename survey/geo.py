"""Positioning of a survey image: pixel <-> source CRS <-> WGS84, patch transforms and measurements.

Pixel coordinates are continuous (x = column, y = row) with (0, 0) at the top-left CORNER of the top-left pixel, the
GDAL convention; the centre of pixel (i, j) is (i + 0.5, j + 0.5). The full affine transform maps them to the source
CRS, rotation terms included. KML needs WGS84 longitude, latitude: pyproj transformers are built with always_xy=True
so the order is longitude/easting first whatever the CRS's own axis order, matching GDAL's traditional GIS order.

A Positioning says where the georeferencing came from: declared by the file (GeoTIFF tags or a sidecar GDAL read), or
supplied by the user (a world file plus an explicitly chosen CRS, the file's transform plus a chosen CRS, or a fit to
control points the user clicked and stated coordinates for — survey.gcp). Nothing
is ever taken from another image or the previous drawing. An unpositioned image has no Georef: geographic export and
metric measurement raise PositioningRequired instead of producing coordinates that only look geographic.

Numerical precision of these transforms is not physical survey accuracy; a declared CRS is not proof of ground
accuracy.
"""
from __future__ import annotations

import hashlib
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from survey.raster import SurveyError

USABLE = ("declared", "user-world-file", "user-crs", "user-gcps")


class PositioningRequired(SurveyError):
    """Geographic output or a metric measurement was asked of an image that is not positioned."""


@dataclass
class Positioning:
    kind: str                       # declared | user-world-file | user-crs | none | transform-without-crs | ...
    transform: tuple | None         # GDAL affine a, b, c, d, e, f (pixel-corner convention)
    crs_wkt: str | None
    origin: str                     # where it came from, in words
    supplied: dict = field(default_factory=dict)

    @property
    def usable(self):
        return self.kind in USABLE and bool(self.transform) and bool(self.crs_wkt)

    @property
    def user_supplied(self):
        return self.kind.startswith("user-")

    def reason(self):
        """Why geographic output is unavailable ('' when it is available)."""
        if self.usable:
            return ""
        return {
            "none": "This image has no georeferencing. It is shown in image space (pixel coordinates); geographic export "
                    "and measurements in metres are unavailable until positioning is supplied (a matching world file "
                    "and its CRS, or the original georeferenced file).",
            "transform-without-crs": "The image has a transform but no coordinate reference system. Choose the CRS the "
                                     "transform is in before geographic export or measurement.",
            "crs-without-transform": "The image names a CRS but has no transform; it cannot be placed.",
            "gcps-only": "The image has only ground control points and no transform. Load them under Control points "
                         "(Survey image step), check them and apply a fit; until then it is treated as unpositioned.",
            "rpcs-only": "The image has only RPC sensor coefficients; they are not used in this milestone. It is treated as "
                         "unpositioned.",
        }.get(self.kind, f"Positioning '{self.kind}' cannot be used.")

    def to_dict(self):
        d = asdict(self)
        d["transform"] = list(self.transform) if self.transform else None
        return d

    @classmethod
    def from_dict(cls, d):
        return cls(kind=d["kind"], transform=tuple(d["transform"]) if d.get("transform") else None,
                   crs_wkt=d.get("crs_wkt"), origin=d.get("origin", ""), supplied=dict(d.get("supplied") or {}))


def from_source(info):
    """The positioning the file itself declares (possibly none)."""
    if info.positioning == "declared":
        side = [Path(f).name for f in info.sidecars]
        origin = f"declared by {info.name}" + (f" with sidecar file(s) {', '.join(side)}" if side else " (embedded)")
        return Positioning("declared", tuple(info.transform), info.crs_wkt, origin)
    return Positioning(info.positioning, tuple(info.transform) if info.has_transform else None,
                       info.crs_wkt, info.positioning_text())


def parse_crs(text):
    """A pyproj CRS from an explicit user entry (EPSG:xxxx, a bare EPSG number, WKT or PROJ). Raises SurveyError."""
    from pyproj import CRS
    from pyproj.exceptions import CRSError
    t = (text or "").strip()
    if not t:
        raise SurveyError("Choose the coordinate reference system explicitly (for example EPSG:32643). It is never "
                          "taken from another image or drawing.")
    if t.isdigit():
        t = f"EPSG:{t}"
    try:
        crs = CRS.from_user_input(t)
    except CRSError as exc:
        raise SurveyError(f"'{text}' is not a coordinate reference system pyproj recognises: {exc}") from exc
    if not (crs.is_projected or crs.is_geographic):
        raise SurveyError(f"{crs.name} is neither projected nor geographic; it cannot position an image.")
    return crs


def parse_world_file(path):
    """The pixel-corner affine of a world file (.jgw/.tfw/.pgw/.wld). A world file's six lines are A (x size), D, B,
    E (y size), C, F where C, F are the CENTRE of the top-left pixel; GDAL's transform uses its corner, half a pixel
    up and left along both pixel axes."""
    from affine import Affine
    try:
        vals = [float(v) for v in Path(path).read_text(encoding="ascii", errors="strict").split()]
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise SurveyError(f"{Path(path).name} is not a readable world file: {exc}") from exc
    if len(vals) != 6:
        raise SurveyError(f"{Path(path).name} has {len(vals)} numbers; a world file has exactly 6.")
    A, D, B, E, C, F = vals
    if A * E - B * D == 0:
        raise SurveyError(f"{Path(path).name} describes a degenerate (non-invertible) transform.")
    return Affine(A, B, C - A / 2 - B / 2, D, E, F - D / 2 - E / 2)


def world_file_text(affine):
    """The world-file lines of a pixel-corner affine (inverse of parse_world_file)."""
    a, b, c, d, e, f = tuple(affine)[:6]
    return "\n".join(repr(v) for v in (a, d, b, e, c + a / 2 + b / 2, f + d / 2 + e / 2)) + "\n"


def from_world_file(info, world_path, crs_text):
    """User-supplied positioning: a world file chosen by the user and a CRS they state explicitly. Recorded with the
    world file's SHA-256 so a later change is noticed. Unverified: it is the user's statement, not a measurement."""
    aff = parse_world_file(world_path)
    crs = parse_crs(crs_text)
    data = Path(world_path).read_bytes()
    return Positioning("user-world-file", tuple(aff)[:6], crs.to_wkt(),
                       f"user-supplied world file {Path(world_path).name} + {_crs_label(crs)} (not verified)",
                       {"world_file": str(Path(world_path).resolve()), "world_file_sha256": hashlib.sha256(data).hexdigest(),
                        "crs_input": crs_text.strip(), "at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def with_user_crs(info, crs_text):
    """The file's own transform plus a CRS the user states explicitly (for an image with a transform and no CRS)."""
    if not info.has_transform:
        raise SurveyError("This image has no transform; supply a world file with its CRS instead.")
    crs = parse_crs(crs_text)
    return Positioning("user-crs", tuple(info.transform), crs.to_wkt(),
                       f"transform of {info.name} + {_crs_label(crs)} chosen by the user (not verified)",
                       {"crs_input": crs_text.strip(), "at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def _crs_label(crs):
    epsg = crs.to_epsg()
    return f"EPSG:{epsg} ({crs.name})" if epsg else crs.name


class Georef:
    """Coordinate conversions for a usable Positioning. Construct only through georef(); an unusable positioning
    raises PositioningRequired with the reason."""

    def __init__(self, positioning):
        from affine import Affine
        from pyproj import CRS, Transformer
        if not positioning.usable:
            raise PositioningRequired(positioning.reason())
        self.positioning = positioning
        self.affine = Affine(*positioning.transform[:6])
        if self.affine.determinant == 0:
            raise PositioningRequired("The image's transform is degenerate (not invertible).")
        self.inverse = ~self.affine
        self.crs = CRS.from_wkt(positioning.crs_wkt)
        wgs = CRS.from_epsg(4326)
        self._fwd = Transformer.from_crs(self.crs, wgs, always_xy=True)
        self._inv = Transformer.from_crs(wgs, self.crs, always_xy=True)
        unit = (self.crs.axis_info[0].unit_name if self.crs.axis_info else "") or ""
        self.planar_metric = bool(self.crs.is_projected and unit in ("metre", "meter", "m"))

    @property
    def crs_label(self):
        return _crs_label(self.crs)

    # ------------------------------------------------------------------ points
    def pixel_to_crs(self, x, y):
        a = self.affine
        return a.a * x + a.b * y + a.c, a.d * x + a.e * y + a.f

    def crs_to_pixel(self, X, Y):
        i = self.inverse
        return i.a * X + i.b * Y + i.c, i.d * X + i.e * Y + i.f

    def pixel_to_lonlat(self, x, y):
        X, Y = self.pixel_to_crs(x, y)
        return self._fwd.transform(X, Y, errcheck=True)

    def lonlat_to_pixel(self, lon, lat):
        X, Y = self._inv.transform(lon, lat, errcheck=True)
        return self.crs_to_pixel(X, Y)

    # ------------------------------------------------------------------ geometries (shapely, pixel space in)
    def to_crs(self, geom):
        import shapely
        return shapely.transform(geom, lambda c: _stack(*self.pixel_to_crs(c[:, 0], c[:, 1])))

    def to_lonlat(self, geom):
        import shapely
        return shapely.transform(geom, lambda c: _stack(*self.pixel_to_lonlat(c[:, 0], c[:, 1])))

    def measure(self, geom):
        """Length (m) of a line, area (m²) and perimeter (m) of a polygon, on the WGS84 ellipsoid (geodesic), and
        also planar grid values when the CRS is projected in metres. Spacing/precision is not accuracy."""
        from pyproj import Geod
        g = Geod(ellps="WGS84")
        from shapely.geometry import polygon as P
        ll = self.to_lonlat(geom)
        if ll.geom_type == "Polygon":              # Geod sums signed ring areas: holes must wind against the outer ring
            ll = P.orient(ll, 1.0)
        elif ll.geom_type == "MultiPolygon":
            from shapely.geometry import MultiPolygon
            ll = MultiPolygon([P.orient(x, 1.0) for x in ll.geoms])
        out = {"method": "geodesic on the WGS84 ellipsoid"}
        if geom.geom_type in ("LineString", "MultiLineString"):
            out["length_m"] = g.geometry_length(ll)
        elif geom.geom_type in ("Polygon", "MultiPolygon"):
            area, perim = g.geometry_area_perimeter(ll)
            out["area_m2"], out["perimeter_m"] = abs(area), perim
        if self.planar_metric:
            p = self.to_crs(geom)
            out["planar_crs"] = self.crs_label
            if "length_m" in out:
                out["planar_length_m"] = p.length
            if "area_m2" in out:
                out["planar_area_m2"], out["planar_perimeter_m"] = p.area, p.length
        return out


def _stack(x, y):
    import numpy as np
    return np.column_stack([np.asarray(x, dtype="float64"), np.asarray(y, dtype="float64")])


def georef(positioning):
    """A Georef, or PositioningRequired with the reason."""
    return Georef(positioning)


# ---------------------------------------------------------------------- patches (crop / resize / halo)
def window_transform(transform, col_off, row_off):
    """Affine of a crop whose top-left corner is source pixel (col_off, row_off): T · translate(col_off, row_off)."""
    from affine import Affine
    return Affine(*tuple(transform)[:6]) @ Affine.translation(col_off, row_off)


def resized_transform(transform, src_w, src_h, out_w, out_h):
    """Affine of a patch of src_w × src_h source pixels resampled to out_w × out_h: each output pixel spans
    src_w/out_w by src_h/out_h input pixels, so the transform is scaled — resizing changes the transform."""
    from affine import Affine
    return Affine(*tuple(transform)[:6]) @ Affine.scale(src_w / out_w, src_h / out_h)


@dataclass
class Patch:
    """Record of one view/inference patch: what part of which source it shows and how it was resampled. Mapping a
    patch pixel back to the source uses only this record."""
    source_fingerprint: str
    col_off: float
    row_off: float
    width: float                    # source pixels covered (including halo)
    height: float
    out_width: int
    out_height: int
    halo: int = 0                   # source pixels of padding on each side, already included in the window
    resampling: str = "nearest"
    level_factor: int = 1           # overview factor the pixels were read from (1 = native)

    @property
    def scale(self):
        return self.width / self.out_width, self.height / self.out_height

    def to_source_pixel(self, px, py):
        sx, sy = self.scale
        return self.col_off + px * sx, self.row_off + py * sy

    def from_source_pixel(self, x, y):
        sx, sy = self.scale
        return (x - self.col_off) / sx, (y - self.row_off) / sy

    def transform(self, source_transform):
        """Affine from patch pixel to source CRS (the patch's own georeferencing)."""
        return resized_transform(window_transform(source_transform, self.col_off, self.row_off),
                                 self.width, self.height, self.out_width, self.out_height)

    def to_dict(self):
        return asdict(self)


def distance_px(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])
