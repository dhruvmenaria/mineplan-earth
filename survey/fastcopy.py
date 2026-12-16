"""Fast copy: a lossless, tiled GeoTIFF with internal overviews, used in place of a slow original for reading pixels.

Striped originals (one row per strip, as some photogrammetry tools write them) must decode whole rows for every view,
and images without stored overviews must be decoded at full resolution to be shown zoomed out. A fast copy holds the
SAME pixels — every band, value and data type unchanged — in tiles of 512 (or 256 for very wide images) with
ZSTD compression and horizontal predictor (lossless), plus overviews built inside the file. GIS software (QGIS, GDAL)
opens it like any GeoTIFF.

The original is only read. The copy is written beside nothing of the original: to a folder the user chooses, under a
temporary name, and kept only when it has been read back completely and every full-resolution pixel matched what was
read from the original (SHA-256 of all band data in the same order). A manifest (<copy>.fastcopy.json) records the
original's identity, the copy's identity, the check and any rows of the original that could not be decoded: those rows
are written as zeros and the app treats them as unreadable (hatched, never shown as image).

The copy only replaces where pixels are READ from. The project, its positioning and its features stay tied to the
original (same identity); a copy whose manifest does not match the original, or that was changed since its check, is
not used.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import shutil
import time
from pathlib import Path

import numpy as np

from survey import SURVEY_VERSION
from survey.raster import READ_ENV, SurveyError

FORMAT = "mineplan-fast-copy-1"
LOSSLESS_SOURCE = {"LZW", "DEFLATE", "ZSTD", "PACKBITS", "LZMA", "LERC_ZSTD", "LERC_DEFLATE", "ADOBE_DEFLATE"}
BAND_BYTES_FOR_512 = 256 << 20     # use 512-pixel tiles while a band of 512 rows stays under this; else 256
ZSTD_LEVEL = 9


def copy_name(info):
    stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in Path(info.name).stem)[:60]
    return f"{stem}_fast.tif"


def manifest_path(copy_path):
    p = Path(copy_path)
    return p.with_name(p.stem + ".fastcopy.json")


def tile_size(info):
    return 512 if 512 * info.row_bytes <= BAND_BYTES_FOR_512 else 256


def overview_factors(width, height, tile=None):
    """2, 4, 8 … until the smallest overview fits in one display tile (the rule survey.pyramid uses), so a copy
    never needs display overviews. `tile` (the copy's block size) does not change the levels."""
    from survey.pyramid import level_factors
    return level_factors(width, height)


def estimate(info):
    """Rough size of the copy (full resolution + overviews ≈ ×1.33) and the work involved. An estimate, not a
    promise: lossless compression depends on the image."""
    decoded = info.width * info.height * sum(np.dtype(d).itemsize for d in info.dtypes)
    comp = (info.compression or "").upper()
    if comp in LOSSLESS_SOURCE:
        base = info.size * 0.95          # ZSTD + predictor is usually a little smaller than LZW
    else:                                # uncompressed or lossy (JPEG/WEBP) source: lossless costs more than it
        base = decoded * 0.55
    est = int(base * 1.34)
    return {"disk_bytes_estimate": est, "read_bytes": info.size, "decoded_bytes": decoded,
            "need_free_bytes": int(est * 1.25) + (1 << 30), "tile": tile_size(info),
            "lossy_source": comp in ("JPEG", "WEBP", "JXL") or info.driver in ("JPEG", "WEBP")}


def suggest_folder(info, project_folder):
    """The project folder's fast_copy subfolder when its drive has room; otherwise a folder on the fixed drive with
    the most free space. The user confirms or chooses another."""
    need = estimate(info)["need_free_bytes"]
    first = Path(project_folder) / "fast_copy"
    try:
        if shutil.disk_usage(_existing(first)).free >= need:
            return first
    except OSError:
        pass
    best, free = first, -1
    if os.name == "nt":
        import string
        for d in string.ascii_uppercase[2:]:
            root = Path(f"{d}:/")
            try:
                if root.exists():
                    f = shutil.disk_usage(root).free
                    if f > free:
                        best, free = root / "MinePlan fast copies", f
            except OSError:
                continue
    return best


def _existing(p):
    p = Path(p)
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


class FastCopy:
    def __init__(self, path, manifest):
        self.path = Path(path)
        self.manifest = manifest
        self._read_info = None

    @property
    def unreadable_rows(self):
        return self.manifest.get("unreadable_rows") or []

    @classmethod
    def load(cls, copy_path, info):
        """The FastCopy at copy_path when its manifest is complete, made from THIS original (same identity) and the
        copy is unchanged since its check. Raises SurveyError with the reason otherwise."""
        p = Path(copy_path)
        if not p.is_file():
            raise SurveyError(f"The fast copy is not at {p}.")
        try:
            man = json.loads(manifest_path(p).read_text(encoding="utf-8"))
            src, cp = man["source"], man["copy"]
            if man.get("format") != FORMAT or man.get("complete") is not True or man.get("pixels_identical") is not True:
                raise SurveyError(f"The fast copy {p.name} was not completed and checked.")
        except SurveyError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SurveyError(f"The fast copy {p.name} has no readable manifest ({manifest_path(p).name}).") from exc
        if src.get("fingerprint") != info.fingerprint or src.get("size") != info.size \
                or src.get("width") != info.width or src.get("height") != info.height:
            raise SurveyError(f"The fast copy {p.name} was made from another image.")
        from survey.raster import fingerprint
        st = p.stat()
        if st.st_size != cp.get("size") or fingerprint(p) != cp.get("fingerprint"):
            raise SurveyError(f"The fast copy {p.name} changed after it was checked; it is not used. Make it again.")
        return cls(p, man)

    def read_info(self, info):
        """A SourceInfo for READING pixels: the original's identity, size, bands and transparency model, with the
        copy's path, layout and stored overviews, and the original's unreadable rows."""
        if self._read_info is None or self._read_info.fingerprint != info.fingerprint:
            from survey.raster import inspect
            c = inspect(self.path, with_fingerprint=False)
            if (c.width, c.height, c.count, c.dtypes) != (info.width, info.height, info.count, info.dtypes):
                raise SurveyError(f"The fast copy {self.path.name} does not have the original's size or bands.")
            self._read_info = dataclasses.replace(
                info, path=c.path, files=c.files, stored_overviews=c.stored_overviews, implicit_overviews=[],
                block_shape=c.block_shape, tiled=c.tiled, compression=c.compression, predictor=c.predictor,
                interleave=c.interleave, unreadable_rows=[list(g) for g in self.unreadable_rows],
                pixel_source="fast copy")
        return self._read_info

    def describe(self):
        m = self.manifest
        return (f"{self.path} — lossless {m['settings']['compress']}, tiles {m['settings']['tile']}, "
                f"{len(m['overviews'])} overview level(s); every full-resolution pixel matched the original "
                f"(checked {m['created']}).")


def make(info, folder, cancel=None, progress=None, log=None, threads=2, gdal_cache_mb=512, compress="ZSTD",
         tile=None, overviews=True):
    """Write and check a fast copy of `info` in `folder`. Returns the FastCopy. cancel() raises to stop (the
    unfinished file is removed); progress(fraction, text) and log(text) are told what happens."""
    import rasterio
    from affine import Affine
    from rasterio.enums import Resampling
    from rasterio.windows import Window
    from survey.raster import fingerprint, open_read, thread_opts

    if len(set(info.dtypes)) != 1:
        raise SurveyError("This image mixes data types between bands; a fast copy cannot be made of it.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    est = estimate(info)
    free = shutil.disk_usage(folder).free
    if free < est["need_free_bytes"]:
        raise SurveyError(f"Not enough free space in {folder}: the copy needs about {_gb(est['disk_bytes_estimate'])} "
                          f"(with margin {_gb(est['need_free_bytes'])}); {_gb(free)} free. Choose a folder on a drive "
                          "with more space.")
    final = folder / copy_name(info)
    if Path(info.path).resolve() == final.resolve():
        raise SurveyError("The fast copy would replace the original; choose another folder.")
    tmp = folder / f"{final.stem}.partial-{os.getpid()}-{int(time.time())}.tif"
    say = log or (lambda s: None)
    step = cancel or (lambda: None)
    tell = progress or (lambda f, t: None)
    tile = int(tile or est["tile"])
    band_rows = tile
    band_bytes = band_rows * info.row_bytes
    cache_mb = int(max(256, min(max(gdal_cache_mb, 256) * 2, math.ceil(band_bytes * 2.5 / 2 ** 20) + 64)))
    dtype = info.dtypes[0]
    pal = getattr(info, "palette", None)
    pred = "2" if np.dtype(dtype).kind in "iu" else "3" if np.dtype(dtype).kind == "f" else "1"
    prof = dict(driver="GTiff", width=info.width, height=info.height, count=info.count, dtype=dtype, tiled=True,
                blockxsize=tile, blockysize=tile, compress=compress, predictor=pred, interleave="pixel",
                bigtiff="IF_SAFER", num_threads=str(threads))
    if compress == "ZSTD":
        prof["zstd_level"] = ZSTD_LEVEL
    if info.has_transform:
        prof["transform"] = Affine(*info.transform[:6])
    if info.crs_wkt:
        prof["crs"] = info.crs_wkt
    nod = [v for v in info.nodata if v is not None]
    if info.mask_kind == "nodata" and nod and len(set(nod)) == 1:
        prof["nodata"] = nod[0]
    ci = info.colorinterp
    if info.count >= 3 and ci[:3] == ["red", "green", "blue"] and not pal:
        prof["photometric"] = "RGB"
    if info.mask_kind == "alpha" and info.alpha_band and info.alpha_band == info.count and info.count in (2, 4):
        prof["alpha"] = "YES" if info.count == 4 else "UNSPECIFIED"
    copy_mask = info.mask_kind == "mask"
    t0 = time.perf_counter()
    h_src, h_copy = hashlib.sha256(), hashlib.sha256()
    bad, transient = [], 0
    ok = False
    try:
        env = dict(GDAL_CACHEMAX=cache_mb * 2 ** 20, GDAL_NUM_THREADS=str(threads), GDAL_TIFF_INTERNAL_MASK="YES",
                   COMPRESS_OVERVIEW=compress, PREDICTOR_OVERVIEW=pred, ZSTD_LEVEL_OVERVIEW=str(ZSTD_LEVEL),
                   INTERLEAVE_OVERVIEW="PIXEL", BIGTIFF_OVERVIEW="IF_SAFER", **READ_ENV)
        with rasterio.Env(**env):
            say(f"Fast copy of {info.name}: {info.width:,} × {info.height:,}, {info.count} band(s) {dtype}; "
                f"lossless {compress} + predictor {pred}, tiles {tile}, bands of {band_rows} rows "
                f"({band_bytes / 2 ** 20:.0f} MB), block cache {cache_mb} MB, {threads} thread(s) → {final}")
            src = open_read(info.path, **thread_opts(info, threads))
            src1 = open_read(info.path, **thread_opts(info, 1))
            try:
                with rasterio.open(tmp, "w", **prof) as dst:
                    try:
                        dst.colorinterp = [_ci(c) for c in ci]
                    except Exception:
                        pass
                    if pal:
                        try:
                            dst.write_colormap(1, src.colormap(1))
                        except Exception:
                            pass
                    H, W = info.height, info.width
                    r = 0
                    while r < H:
                        step()
                        h = min(band_rows, H - r)
                        data, rows_bad, retried = _read_tolerant(src, src1, info, r, h)
                        transient += int(retried)
                        bad.extend(rows_bad)
                        w = Window(0, r, W, h)
                        dst.write(data, window=w)
                        h_src.update(data.tobytes())
                        if copy_mask:
                            m = _read_mask(src1, r, h, W, rows_bad)
                            dst.write_mask(m, window=w)
                            h_src.update(m.tobytes())
                        r += h
                        tell(0.62 * r / H, f"Fast copy: writing rows {r:,} of {H:,}")
            finally:
                src.close()
                src1.close()
            factors = overview_factors(info.width, info.height, tile) if overviews else []
            if factors:
                step()
                tell(0.62, f"Fast copy: building {len(factors)} overview level(s) inside the copy…")
                rs = Resampling.nearest if pal else Resampling.average
                with rasterio.open(tmp, "r+") as dst:
                    dst.build_overviews(factors, rs)
                    dst.update_tags(ns="rio_overview", resampling=rs.name)
            step()
            tag_rows = json.dumps(_groups(sorted(set(bad))))
            with rasterio.open(tmp, "r+") as dst:
                dst.update_tags(MINEPLAN_FAST_COPY_OF=info.name, MINEPLAN_SOURCE_IDENTITY=info.fingerprint,
                                MINEPLAN_UNREADABLE_ROWS=tag_rows)
            # read everything back and compare with what was read from the original
            with open_read(tmp) as chk:
                diffs = _compare_meta(chk, info, prof)
                r = 0
                while r < info.height:
                    step()
                    h = min(band_rows, info.height - r)
                    w = Window(0, r, info.width, h)
                    h_copy.update(chk.read(window=w).tobytes())
                    if copy_mask:
                        h_copy.update(chk.dataset_mask(window=w).tobytes())
                    r += h
                    tell(0.8 + 0.2 * r / info.height, f"Fast copy: checking rows {r:,} of {info.height:,}")
                ovr = list(chk.overviews(1))
        identical = h_src.hexdigest() == h_copy.hexdigest()
        if not identical:
            raise SurveyError("The fast copy did not read back identical to the original; it was removed. Nothing "
                              "else changed. (This can indicate a memory or disk fault on this PC.)")
        if diffs:
            raise SurveyError("The fast copy does not declare the same " + "; ".join(diffs) + " as the original; it "
                              "was removed.")
        groups = _groups(sorted(set(bad)))
        man = {"format": FORMAT, "complete": True, "pixels_identical": True, "survey_version": SURVEY_VERSION,
               "source": {"path": info.path, "name": info.name, "size": info.size, "mtime_ns": info.mtime_ns,
                          "fingerprint": info.fingerprint, "width": info.width, "height": info.height,
                          "count": info.count, "dtype": dtype, "layout": info.layout,
                          "compression": info.compression},
               "copy": {"name": final.name, "size": None, "fingerprint": None},
               "check": {"method": "SHA-256 of all full-resolution band data" + (" and mask" if copy_mask else "")
                         + ", read from the original while writing and read back from the copy",
                         "sha256": h_copy.hexdigest()},
               "overviews": ovr, "unreadable_rows": groups, "transient_read_failures": transient,
               "settings": {"compress": compress, "predictor": pred, "zstd_level": ZSTD_LEVEL if compress == "ZSTD" else None,
                            "tile": tile, "band_rows": band_rows, "gdal_cache_mb": cache_mb, "threads": str(threads)},
               "seconds": round(time.perf_counter() - t0, 1), "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "note": ("Lossless copy for fast reading. Every readable pixel equals the original. "
                        + ("Rows of the original that could not be decoded are zeros here and are listed in "
                           "unreadable_rows; treat them as no data." if groups else "")).strip()}
        if final.exists():
            final.unlink()
        for attempt in range(6):
            try:
                os.replace(tmp, final)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.5 * (attempt + 1))
        st = final.stat()
        man["copy"].update(size=st.st_size, fingerprint=fingerprint(final))
        mp = manifest_path(final)
        part = mp.with_name(mp.name + ".partial")
        part.write_text(json.dumps(man, indent=1), encoding="utf-8")
        os.replace(part, mp)
        ok = True
        say(f"Fast copy ready in {man['seconds']} s: {final} ({_gb(st.st_size)}; original {_gb(info.size)}); every "
            "full-resolution pixel matched." + (f" UNREADABLE rows of the original: {groups}." if groups else "")
            + (f" {transient} read(s) failed once and succeeded on retry." if transient else ""))
        return FastCopy(final, man)
    finally:
        if not ok:
            for p in (tmp,):
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass


def _read_tolerant(src, src1, info, row, height):
    """All bands of `height` rows from `row`, full width, as stored (no conversion). Returns (data, bad_rows,
    retried). An unreadable row is zeros and named."""
    from rasterio.windows import Window
    w = Window(0, row, info.width, height)
    try:
        return src.read(window=w), [], False
    except Exception:
        pass
    try:
        return src1.read(window=w), [], True
    except Exception:
        pass
    data = np.zeros((info.count, height, info.width), info.dtypes[0])
    bad = []
    for i in range(height):
        try:
            data[:, i] = src1.read(window=Window(0, row + i, info.width, 1))[:, 0]
        except Exception:
            bad.append(row + i)
    return data, bad, False


def _read_mask(src, row, height, width, bad_rows):
    from rasterio.windows import Window
    try:
        m = src.dataset_mask(window=Window(0, row, width, height))
    except Exception:
        m = np.zeros((height, width), np.uint8)
        for i in range(height):
            try:
                m[i] = src.dataset_mask(window=Window(0, row + i, width, 1))[0]
            except Exception:
                pass
    for b in bad_rows:
        m[b - row] = 0
    return m


def _ci(name):
    from rasterio.enums import ColorInterp
    return getattr(ColorInterp, name, ColorInterp.undefined)


def _compare_meta(ds, info, prof):
    """What the copy declares differently from the original (empty when the same)."""
    out = []
    if (ds.width, ds.height, ds.count) != (info.width, info.height, info.count):
        out.append("size or band count")
    if list(ds.dtypes) != list(info.dtypes):
        out.append("data type")
    if [c.name for c in ds.colorinterp] != list(info.colorinterp):
        out.append(f"band roles ({[c.name for c in ds.colorinterp]} vs {info.colorinterp})")
    if info.has_transform and tuple(ds.transform)[:6] != tuple(info.transform[:6]):
        out.append("transform")
    if info.crs_wkt:
        from rasterio.crs import CRS
        if ds.crs is None or ds.crs != CRS.from_wkt(info.crs_wkt):
            out.append("coordinate reference system")
    elif ds.crs is not None:
        out.append("coordinate reference system (the copy has one, the original none)")
    if info.mask_kind == "nodata" and list(ds.nodatavals) != list(info.nodata):
        out.append("no-data value")
    return out


def _groups(rows):
    out = []
    for r in rows:
        if out and r == out[-1][1] + 1:
            out[-1][1] = r
        else:
            out.append([r, r])
    return out


def _gb(n):
    return f"{n / 2 ** 30:.2f} GB" if n >= 2 ** 30 else f"{n / 2 ** 20:.1f} MB"
