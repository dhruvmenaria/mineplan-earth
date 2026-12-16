"""Read-only inspection of a survey image (GeoTIFF, JPEG, PNG… anything GDAL reads).

inspect(path) opens the file in read mode only and reports what the file itself declares: pixel size, bands and their
colour roles, data type, mask (alpha band, no-data value, mask band or none), CRS and affine transform, ground control
points / RPCs, stored overviews, tiling/striping and compression. It reads no pixel data.

"Declared" is the word used throughout: a CRS and transform in the file are the producer's statement of where the
pixels are, not a measurement of how accurately they are placed. Pixel spacing is not survey accuracy.

The original file is never written. Pixel reads elsewhere (survey.tiles, survey.pyramid) run with GDAL_PAM_ENABLED=NO
so GDAL cannot create an .aux.xml beside it; inspection keeps PAM reading enabled so an existing sidecar's CRS is
honoured, and performs no operation that would make GDAL write one (no statistics, no metadata changes).
"""
from __future__ import annotations

import hashlib
import math
import os
import warnings
from dataclasses import asdict, dataclass, field
from pathlib import Path

FINGERPRINT_KIND = "sampled-sha256-v1"
SAMPLE_BYTES = 4 << 20
# Configuration for every pixel read of an original: never write PAM (.aux.xml) sidecars beside it.
READ_ENV = {"GDAL_PAM_ENABLED": "NO"}


class SurveyError(Exception):
    """A survey image or project cannot be used as asked; the message says why, in words for the user."""


def fingerprint(path, sample=SAMPLE_BYTES):
    """Identity of a large file without reading all of it: SHA-256 of its size and its first, middle and last
    `sample` bytes. Enough to notice a different or modified file at the recorded path; not a full content hash
    (full_sha256 gives that when needed)."""
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha256(f"{FINGERPRINT_KIND}:{size}:".encode())
    with open(p, "rb") as fh:
        for off in sorted({0, max(0, size // 2 - sample // 2), max(0, size - sample)}):
            fh.seek(off)
            h.update(fh.read(sample))
    return f"{FINGERPRINT_KIND}:{h.hexdigest()}"


def full_sha256(path, cancel=None, progress=None, chunk=8 << 20):
    """SHA-256 of the whole file, streamed. cancel() may raise to stop; progress(fraction) is told how far it got."""
    p = Path(path)
    size = p.stat().st_size or 1
    h = hashlib.sha256()
    done = 0
    with open(p, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
            done += len(b)
            if cancel is not None:
                cancel()
            if progress is not None:
                progress(done / size)
    return h.hexdigest()


@dataclass
class SourceInfo:
    path: str
    name: str
    size: int
    mtime_ns: int
    fingerprint: str
    driver: str
    width: int
    height: int
    count: int
    dtypes: list
    colorinterp: list
    nodata: list
    mask_kind: str                    # alpha | nodata | mask | none
    alpha_band: int | None            # 1-based band index of the alpha band
    rgb_bands: list                   # 1-based indexes shown as red, green, blue (grey repeated for one band)
    crs_wkt: str | None
    crs_epsg: int | None
    crs_name: str | None
    crs_kind: str | None              # projected | geographic | other
    crs_units: str | None
    transform: tuple                  # GDAL affine a, b, c, d, e, f (pixel-corner convention)
    has_transform: bool
    rotated: bool
    pixel_size: tuple | None          # (along a row, down a column) in CRS units
    area_or_point: str | None
    gcps: int
    rpcs: bool
    positioning: str                  # declared | transform-without-crs | crs-without-transform | gcps-only | rpcs-only | none
    stored_overviews: list            # factors of overviews stored in the file or an .ovr (not JPEG's implicit ones)
    implicit_overviews: list
    block_shape: tuple
    tiled: bool
    compression: str | None
    interleave: str | None
    photometric: str | None
    predictor: str | None
    files: list                       # main file first, then sidecars GDAL used (.jgw, .aux.xml, .ovr…)
    software: str | None
    tags: dict = field(default_factory=dict)
    palette: list | None = None       # colour map of a palette image: 256 × [r, g, b, a]
    # Set only on the reading view of a fast copy (survey.fastcopy), never on a project's stored source:
    unreadable_rows: list = field(default_factory=list)   # [first, last] rows of the original that cannot be decoded
    pixel_source: str = "original"                        # original | fast copy

    # ------------------------------------------------------------------ derived
    @property
    def georeferenced(self):
        return self.positioning == "declared"

    @property
    def sidecars(self):
        return [f for f in self.files[1:]]

    @property
    def row_bytes(self):
        """Decoded bytes of one full image row over all bands (what a striped file must decode per row)."""
        import numpy as np
        return self.width * sum(np.dtype(d).itemsize for d in self.dtypes)

    @property
    def layout(self):
        r, c = self.block_shape
        if self.tiled:
            return f"tiled {c}×{r}"
        if c == self.width:
            return f"striped, {r} row{'s' if r != 1 else ''} per strip"
        return f"blocks {c}×{r}"

    def known_bad_rows(self, row, height):
        """Rows in [row, row + height) recorded as unreadable in the original (a fast copy stores zeros there)."""
        out = []
        for g0, g1 in self.unreadable_rows or []:
            a, b = max(row, g0), min(row + height - 1, g1)
            out.extend(range(a, b + 1))
        return out

    @property
    def striped(self):
        return (not self.tiled) and self.block_shape[1] == self.width

    def pixel_spacing_m(self):
        """Approximate ground spacing of one pixel in metres as declared by the file (None when unknown). For a
        geographic CRS this is converted at the image centre. It is spacing, not accuracy."""
        if not self.has_transform or self.pixel_size is None or not self.crs_wkt:
            return None
        if self.crs_kind == "projected" and self.crs_units in ("metre", "meter", "m"):
            return self.pixel_size
        if self.crs_kind == "geographic":
            from pyproj import Geod
            a, b, c, d, e, f = self.transform
            cx, cy = self.width / 2, self.height / 2
            lon0, lat0 = a * cx + b * cy + c, d * cx + e * cy + f
            g = Geod(ellps="WGS84")
            _, _, dx = g.inv(lon0, lat0, lon0 + a, lat0 + d)
            _, _, dy = g.inv(lon0, lat0, lon0 + b, lat0 + e)
            return (abs(dx), abs(dy))
        return None

    def to_dict(self):
        d = asdict(self)
        d["transform"] = list(self.transform)
        d["block_shape"] = list(self.block_shape)
        d["pixel_size"] = list(self.pixel_size) if self.pixel_size else None
        return d

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        d["transform"] = tuple(d["transform"])
        d["block_shape"] = tuple(d["block_shape"])
        d["pixel_size"] = tuple(d["pixel_size"]) if d.get("pixel_size") else None
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})

    def positioning_text(self):
        return {
            "declared": "Declared by the file: CRS and affine transform" + (f" (from {', '.join(Path(f).name for f in self.sidecars)})" if self.sidecars else ""),
            "transform-without-crs": "The file has a transform but NO coordinate reference system: not positioned until a CRS is supplied",
            "crs-without-transform": "The file names a CRS but has NO transform: not positioned",
            "gcps-only": f"Only {self.gcps} ground control point(s), no transform: not positioned until they are fitted "
                         "(Control points)",
            "rpcs-only": "Only RPC sensor coefficients, no transform: not used in M1 (not positioned)",
            "none": "None: image-space mode (pixel coordinates only)",
        }[self.positioning]

    def summary_rows(self):
        """(label, value) rows for the UI and the inspection report."""
        sp = self.pixel_spacing_m()
        crs = (f"EPSG:{self.crs_epsg} — {self.crs_name}" if self.crs_epsg else (self.crs_name or "—")) if self.crs_wkt else "none"
        ovr = (", ".join(str(f) for f in self.stored_overviews) if self.stored_overviews else "none stored")
        if self.implicit_overviews and not self.stored_overviews:
            ovr += f" (JPEG decoder scales {', '.join(str(f) for f in self.implicit_overviews)} only)"
        mask = {"alpha": f"alpha band {self.alpha_band}", "nodata": f"no-data value {self.nodata[0]}",
                "mask": "mask band", "palette": "transparent colour-map entries",
                "none": "none (every pixel counted as image)"}[self.mask_kind]
        if self.palette and self.mask_kind != "palette":
            mask += " (colour-map image)"
        rows = [("File", self.path), ("Size on disk", _size(self.size)),
                ("Pixels", f"{self.width:,} × {self.height:,}  ({self.width * self.height / 1e6:,.0f} Mpx)"),
                ("Bands", f"{self.count}: " + ", ".join(f"{ci} {dt}" for ci, dt in zip(self.colorinterp, self.dtypes))),
                ("Transparency", mask), ("Positioning", self.positioning_text()), ("CRS", crs)]
        if self.has_transform:
            a, b, c, d, e, f = self.transform
            rows.append(("Transform", f"origin {c:.4f}, {f:.4f}; pixel {a:.8g}, {e:.8g}" + (f"; rotation terms {b:.3g}, {d:.3g}" if self.rotated else "")))
        rows.append(("Pixel spacing", f"{sp[0]:.4f} × {sp[1]:.4f} m declared (spacing, not survey accuracy)" if sp else "—"))
        rows += [("Overviews", ovr), ("Layout", f"{self.layout}; {self.compression or 'uncompressed'}"
                                                 + (f", predictor {self.predictor}" if self.predictor else "")),
                 ("Producer", self.software or "—"), ("Identity", self.fingerprint)]
        return rows


def _size(n):
    return f"{n / 2 ** 30:.2f} GB" if n >= 2 ** 30 else f"{n / 2 ** 20:.1f} MB" if n >= 2 ** 20 else f"{n / 1024:.0f} KB"


def thread_opts(info, threads):
    """Open options for decoding with `threads` threads: GeoTIFF supports it; other drivers (JPEG…) do not."""
    return {"NUM_THREADS": str(threads)} if info.driver == "GTiff" else {}


def open_read(path, **opts):
    """A rasterio dataset of the original in read-only mode, opened inside the caller's rasterio.Env."""
    import rasterio
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=getattr(rasterio.errors, "NotGeoreferencedWarning", Warning))
        return rasterio.open(str(path), "r", **opts)


def inspect(path, with_fingerprint=True):
    """SourceInfo of an image file, read-only. Raises SurveyError when it cannot be opened as a raster."""
    import rasterio
    from rasterio.enums import MaskFlags
    p = Path(path)
    try:
        st = p.stat()
    except OSError as exc:
        raise SurveyError(f"The image cannot be read: {exc}") from exc
    try:
        with rasterio.Env():
            with open_read(p) as ds:
                return _describe(ds, p, st, with_fingerprint, MaskFlags)
    except rasterio.errors.RasterioIOError as exc:
        raise SurveyError(f"{p.name} is not an image GDAL can read: {str(exc).splitlines()[0]}") from exc


def _describe(ds, p, st, with_fingerprint, MaskFlags):
    ci = [c.name for c in ds.colorinterp]
    flags = ds.mask_flag_enums[0] if ds.count else []
    alpha = ci.index("alpha") + 1 if "alpha" in ci else None
    if MaskFlags.alpha in flags or alpha:
        mask_kind = "alpha"
    elif MaskFlags.nodata in flags:
        mask_kind = "nodata"
    elif MaskFlags.per_dataset in flags or (MaskFlags.all_valid not in flags and flags):
        mask_kind = "mask"
    else:
        mask_kind = "none"
    palette = None
    if ds.count == 1 and ci and ci[0] == "palette":
        try:
            cmap = ds.colormap(1)
            palette = [list(cmap.get(i, (0, 0, 0, 255)))[:4] for i in range(max(256, max(cmap) + 1 if cmap else 0))][:65536]
        except Exception:
            palette = None
        if palette and any(e[3] < 255 for e in palette) and mask_kind in ("none", "mask"):
            mask_kind = "palette"
    colour = [i + 1 for i, c in enumerate(ci) if c != "alpha"]
    rgb = []
    for role in ("red", "green", "blue"):
        if role in ci:
            rgb.append(ci.index(role) + 1)
    if len(rgb) != 3:
        rgb = (colour[:3] if len(colour) >= 3 else [colour[0]] * 3) if colour else [1, 1, 1]
    t = ds.transform
    has_t = not t.is_identity
    crs = ds.crs
    crs_wkt = crs.to_wkt() if crs else None
    crs_epsg = crs_name = crs_kind = units = None
    if crs:
        try:
            crs_epsg = crs.to_epsg()
        except Exception:
            crs_epsg = None
        from pyproj import CRS
        pc = CRS.from_wkt(crs_wkt)
        crs_name = pc.name
        crs_kind = "projected" if pc.is_projected else "geographic" if pc.is_geographic else "other"
        try:
            units = pc.axis_info[0].unit_name if pc.axis_info else None
        except Exception:
            units = None
    gcps = len(ds.gcps[0]) if ds.gcps and ds.gcps[0] else 0
    rpcs = ds.rpcs is not None
    if has_t and crs_wkt:
        positioning = "declared"
    elif has_t:
        positioning = "transform-without-crs"
    elif gcps:
        positioning = "gcps-only"
    elif rpcs:
        positioning = "rpcs-only"
    elif crs_wkt:
        positioning = "crs-without-transform"
    else:
        positioning = "none"
    files = [str(f) for f in ds.files] or [str(p)]
    ovr_file = any(str(f).lower().endswith(".ovr") for f in files)
    ovr = list(ds.overviews(1)) if ds.count else []
    stored = ovr if (ds.driver != "JPEG" or ovr_file) else []
    implicit = ovr if (ds.driver == "JPEG" and not ovr_file) else []
    ist = ds.tags(ns="IMAGE_STRUCTURE")
    tags = ds.tags()
    return SourceInfo(
        path=str(p.resolve()), name=p.name, size=st.st_size, mtime_ns=st.st_mtime_ns,
        fingerprint=fingerprint(p) if with_fingerprint else "",
        driver=ds.driver, width=ds.width, height=ds.height, count=ds.count, dtypes=list(ds.dtypes), colorinterp=ci,
        nodata=list(ds.nodatavals), mask_kind=mask_kind, alpha_band=alpha, rgb_bands=rgb,
        crs_wkt=crs_wkt, crs_epsg=crs_epsg, crs_name=crs_name, crs_kind=crs_kind, crs_units=units,
        transform=tuple(t)[:6], has_transform=has_t, rotated=bool(t.b or t.d),
        pixel_size=(math.hypot(t.a, t.d), math.hypot(t.b, t.e)) if has_t else None,
        area_or_point=tags.get("AREA_OR_POINT"), gcps=gcps, rpcs=rpcs, positioning=positioning,
        stored_overviews=stored, implicit_overviews=implicit, block_shape=tuple(ds.block_shapes[0]) if ds.count else (0, 0),
        tiled=bool(ds.count) and ds.block_shapes[0][1] != ds.width and ds.block_shapes[0][0] > 1,
        compression=ist.get("COMPRESSION") or (ds.compression.name if ds.compression else None),
        interleave=ist.get("INTERLEAVE"), photometric=ds.photometric.name if ds.photometric else ist.get("SOURCE_COLOR_SPACE"),
        predictor=ist.get("PREDICTOR"), files=files, software=tags.get("TIFFTAG_SOFTWARE"),
        tags={k: v for k, v in tags.items() if len(str(v)) < 200}, palette=palette)


def same_source(info, path):
    """(True, '') when the file at `path` is the same image as `info` (size and sampled fingerprint), else (False,
    the reason in words)."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return False, f"{p} is not available"
    if st.st_size != info.size:
        return False, f"its size changed ({_size(info.size)} recorded, {_size(st.st_size)} now)"
    fp = fingerprint(p)
    if fp != info.fingerprint:
        return False, "its content differs from the recorded image (identity check failed)"
    return True, ""


def suppress_georef_warning():
    """Context manager that hides rasterio's NotGeoreferencedWarning (an unpositioned image is a supported state)."""
    import rasterio
    cm = warnings.catch_warnings()
    cm.__enter__()
    warnings.simplefilter("ignore", category=getattr(rasterio.errors, "NotGeoreferencedWarning", Warning))
    return cm


def default_cache_mb():
    """A GDAL block-cache budget for this PC: 6 % of physical memory, between 256 and 1024 MB. Configurable; 16 GB
    gives about 980 MB. Not a capacity guarantee."""
    total = physical_memory_mb()
    if not total:
        return 512
    return int(max(256, min(1024, total * 0.06)))


def physical_memory_mb():
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.ullTotalPhys / 2 ** 20
            return None
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 20
    except Exception:
        return None
