"""Display overviews for survey images that store none.

An image without overviews (for example a striped Pix4D GeoTIFF, or a JPEG) can only be shown zoomed out by decoding
the whole file. This builds REDUCED-resolution levels once — factors 2, 4, 8 … down to one tile — in a cache folder
chosen by the user (by default inside the survey project, never beside the original). Native-resolution views always
read the original; no full-resolution copy or COG is written.

The build reads the original in row bands of bounded height (column chunks inside a band), so memory is bounded by
the band height × image width rather than the image size. Each level is a tiled JPEG GeoTIFF with an internal mask,
carrying the source CRS and the level's transform (source transform scaled by the factor). Colours are averaged over
visible pixels only (pixels.down2). Rows that cannot be decoded are recorded in the manifest and stay transparent in
the levels; a read that failed once and then succeeded is counted as a transient failure.

The folder is built under a temporary name and renamed when complete; a cancelled or failed build removes it. A cache
is used only when its manifest's source identity (size, modification time, sampled fingerprint, dimensions) matches.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import time
from pathlib import Path

import numpy as np

from survey import SURVEY_VERSION
from survey.pixels import down2
from survey.raster import READ_ENV, SurveyError

FORMAT = "mineplan-display-overviews-1"
TILE = 256
MANIFEST = "manifest.json"
JPEG_QUALITY = 85
EST_BYTES_PER_PIXEL = 0.28          # JPEG Q85 YCbCr aerial imagery + 1-bit mask, measured order of magnitude


def needs_overviews(info):
    """True when the file's own overviews (if any) do not reach down to one tile, so zooming out further would decode
    a large part of the image every time."""
    if not info.stored_overviews:
        return True
    f = max(info.stored_overviews)
    return max(math.ceil(info.width / f), math.ceil(info.height / f)) > TILE


def level_factors(width, height):
    """2, 4, 8 … until the level fits in one tile."""
    out, f = [], 2
    while True:
        out.append(f)
        if max(math.ceil(width / f), math.ceil(height / f)) <= TILE:
            return out
        f *= 2


def estimate(info):
    """Size and work of a build: level pixel count, estimated bytes on disk (an estimate, not a promise), bytes of
    the original read and decoded."""
    px = sum(math.ceil(info.width / f) * math.ceil(info.height / f) for f in level_factors(info.width, info.height))
    return {"levels": level_factors(info.width, info.height), "level_pixels": px,
            "disk_bytes_estimate": int(px * EST_BYTES_PER_PIXEL), "read_bytes": info.size,
            "decoded_bytes": info.width * info.height * info.count}


def cache_key(info):
    stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in Path(info.name).stem)[:40]
    return f"{stem}-{info.fingerprint.rsplit(':', 1)[-1][:16]}"


class Pyramid:
    """A complete display-overview cache for one source."""

    def __init__(self, folder, manifest):
        self.folder = Path(folder)
        self.manifest = manifest
        self.levels = sorted(manifest["levels"], key=lambda l: l["factor"])

    @classmethod
    def find(cls, cache_root, info):
        """The matching complete cache under cache_root, or None (missing, incomplete or for another file)."""
        if not cache_root:
            return None
        root = Path(cache_root)
        found = cls._check(root / cache_key(info), info)
        if found is not None:
            return found
        # a finished build whose final rename failed (a file briefly locked by another program) is adopted
        for d in sorted(root.glob(f"{cache_key(info)}.building-*")):
            found = cls._check(d, info)
            if found is not None:
                try:
                    os.replace(d, root / cache_key(info))
                    return cls._check(root / cache_key(info), info)
                except OSError:
                    return found
        return None

    @classmethod
    def _check(cls, folder, info):
        """The Pyramid in `folder` when its manifest is well formed, complete and for this exact file, else None
        (a damaged or foreign manifest is ignored, never an error)."""
        try:
            man = json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
            src = man["source"]
            levels = man["levels"]
            if not (isinstance(man, dict) and isinstance(src, dict) and isinstance(levels, list) and levels):
                return None
            if (man.get("format") != FORMAT or man.get("complete") is not True
                    or src.get("fingerprint") != info.fingerprint or src.get("size") != info.size
                    or src.get("mtime_ns") != info.mtime_ns
                    or src.get("width") != info.width or src.get("height") != info.height):
                return None
            for l in levels:
                if not (isinstance(l, dict) and all(isinstance(l.get(k), int) for k in ("factor", "width", "height"))
                        and isinstance(l.get("file"), str) and l["file"] == Path(l["file"]).name
                        and (Path(folder) / l["file"]).is_file()):
                    return None
            return cls(folder, man)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def level_for(self, factor):
        """The finest level whose factor does not exceed `factor` (None below the first level)."""
        best = None
        for l in self.levels:
            if l["factor"] <= factor:
                best = l
        return best

    def path(self, level):
        return self.folder / level["file"]

    @property
    def bad_rows(self):
        return self.manifest.get("unreadable_rows") or []

    def disk_bytes(self):
        return sum((self.folder / l["file"]).stat().st_size for l in self.levels if (self.folder / l["file"]).is_file())


class _Level:
    """One output level: a write buffer of rows that is flushed in whole tile rows and forwarded (after halving) to
    the next level."""

    def __init__(self, index, factor, width, height, path, profile):
        import rasterio
        self.index, self.factor, self.width, self.height, self.path = index, factor, width, height, path
        self.ds = rasterio.open(path, "w", width=width, height=height, **profile)
        self.rgb = np.zeros((3, 0, width), np.uint8)
        self.alpha = np.zeros((0, width), np.uint8)
        self.written = 0

    def append(self, rgb, alpha):
        self.rgb = np.concatenate([self.rgb, rgb], axis=1) if self.rgb.shape[1] else rgb
        self.alpha = np.concatenate([self.alpha, alpha], axis=0) if self.alpha.shape[0] else alpha

    def take(self, final=False):
        """Rows ready to write: one tile row, or (final) everything left. Returns (rgb, alpha) or None."""
        n = self.alpha.shape[0]
        if n >= TILE or (final and n):
            k = min(n, TILE) if not final else n
            rgb, alpha = self.rgb[:, :k], self.alpha[:k]
            self.rgb, self.alpha = self.rgb[:, k:], self.alpha[k:]
            return rgb, alpha
        return None

    def write(self, rgb, alpha):
        from rasterio.windows import Window
        rows = min(alpha.shape[0], self.height - self.written)
        if rows <= 0:
            return
        w = Window(0, self.written, self.width, rows)
        rgb = rgb[:, :rows, :self.width].copy()
        rgb[:, alpha[:rows, :self.width] == 0] = 0       # under transparency: a constant (compresses, no ringing)
        self.ds.write(rgb, window=w)
        self.ds.write_mask(np.where(alpha[:rows, :self.width] >= 128, 255, 0).astype(np.uint8), window=w)
        self.written += rows

    def close(self):
        self.ds.close()


def build(info, cache_root, cancel=None, progress=None, log=None, gdal_cache_mb=512, threads=2,
          band_rows=256, chunk_cols=8192, quality=JPEG_QUALITY, compress="JPEG"):
    """Build (or reuse) the display overviews of `info` under cache_root. Returns the Pyramid. cancel() raises to
    stop: the unfinished folder is removed. progress(fraction, text) and log(text) are told what happens.
    compress="DEFLATE" writes lossless levels (for checks); the default JPEG keeps the cache small."""
    import rasterio
    from rasterio.windows import Window
    from affine import Affine
    from survey.raster import open_read
    from survey.pixels import Stretch, read_rows_tolerant

    found = Pyramid.find(cache_root, info)
    if found is not None:
        return found
    root = Path(cache_root)
    root.mkdir(parents=True, exist_ok=True)
    est = estimate(info)
    free = shutil.disk_usage(root).free
    need = int(est["disk_bytes_estimate"] * 2) + (512 << 20)
    if free < need:
        raise SurveyError(f"Not enough free space for display overviews in {root}: about "
                          f"{est['disk_bytes_estimate'] / 2 ** 30:.2f} GB estimated, {free / 2 ** 30:.1f} GB free. "
                          "Choose a survey project folder on a drive with more space.")
    final = root / cache_key(info)
    _remove_abandoned(root, cache_key(info))  # a build cut short by closing the app (its thread ended with the process)
    tmp = root / f"{cache_key(info)}.building-{os.getpid()}-{int(time.time())}"
    tmp.mkdir(parents=True)
    say = log or (lambda s: None)
    t0 = time.perf_counter()
    rowbytes = info.row_bytes
    # keep one band of the original in GDAL's block cache across its column chunks (striped files decode whole rows)
    band_rows = max(2, band_rows - band_rows % 2)
    while band_rows > 2 and band_rows * rowbytes * 1.3 > gdal_cache_mb * 2 ** 20:
        band_rows //= 2
        band_rows -= band_rows % 2
    chunk_cols = max(2, chunk_cols - chunk_cols % 2)
    # one sequential pass: the block cache only has to keep the current band (×1.5) across its column chunks
    cache_mb = int(max(64, min(gdal_cache_mb, math.ceil(band_rows * rowbytes * 1.5 / 2 ** 20) + 32)))
    factors = est["levels"]
    base = Affine(*info.transform[:6]) if info.has_transform else Affine.identity()
    profile_base = dict(driver="GTiff", count=3, dtype="uint8", tiled=True, blockxsize=TILE, blockysize=TILE,
                        interleave="pixel", num_threads=str(threads), bigtiff="IF_SAFER",
                        **(dict(compress="JPEG", jpeg_quality=quality, photometric="YCBCR") if compress == "JPEG"
                           else dict(compress=compress, photometric="RGB")))
    if info.crs_wkt and info.has_transform:
        profile_base["crs"] = info.crs_wkt
    bad_rows, transient = [], 0
    levels = []
    ok = False
    try:
        with rasterio.Env(GDAL_CACHEMAX=cache_mb * 2 ** 20, GDAL_NUM_THREADS=str(threads),
                          GDAL_TIFF_INTERNAL_MASK="YES", **READ_ENV):
            from survey.raster import thread_opts
            src = open_read(info.path, **thread_opts(info, threads))
            src1 = open_read(info.path, **thread_opts(info, 1))
            try:
                stretch = Stretch.for_dataset(src, info)
                for i, f in enumerate(factors):
                    prof = dict(profile_base, transform=base @ Affine.scale(f))
                    levels.append(_Level(i, f, math.ceil(info.width / f), math.ceil(info.height / f),
                                         str(tmp / f"L{i + 1:02d}_x{f}.tif"), prof))
                say(f"Display overviews: {len(factors)} level(s) (factors {factors[0]}–{factors[-1]}), "
                    f"bands of {band_rows} rows, block cache {cache_mb} MB (budget {gdal_cache_mb} MB), {threads} decode thread(s)")
                H, W = info.height, info.width
                r = 0
                while r < H:
                    h = min(band_rows, H - r)
                    lw = levels[0].width
                    band_rgb = np.zeros((3, math.ceil(h / 2), lw), np.uint8)
                    band_a = np.zeros((math.ceil(h / 2), lw), np.uint8)
                    c = 0
                    while c < W:
                        if cancel is not None:
                            cancel()
                        cw = min(chunk_cols, W - c)
                        rgb, a, bad, retried = read_rows_tolerant(src, info, c, r, cw, h, fallback_ds=src1, stretch=stretch)
                        transient += int(retried)
                        bad_rows.extend(b for b in bad if b not in bad_rows)
                        d_rgb, d_a = down2(rgb, a)
                        band_rgb[:, :, c // 2:c // 2 + d_a.shape[1]] = d_rgb[:, :, :lw - c // 2]
                        band_a[:, c // 2:c // 2 + d_a.shape[1]] = d_a[:, :lw - c // 2]
                        c += cw
                    _feed(levels, 0, band_rgb, band_a, final=False)
                    r += h
                    if progress is not None:
                        progress(r / H, f"Display overviews: rows {r:,} of {H:,}")
                _feed(levels, 0, None, None, final=True)
            finally:
                for l in levels:
                    l.close()
                src.close()
                src1.close()
        groups = _groups(sorted(bad_rows))
        man = {"format": FORMAT, "complete": True, "survey_version": SURVEY_VERSION,
               "source": {"path": info.path, "name": info.name, "size": info.size, "mtime_ns": info.mtime_ns,
                          "fingerprint": info.fingerprint, "width": info.width, "height": info.height},
               "levels": [{"factor": l.factor, "width": l.width, "height": l.height, "file": Path(l.path).name}
                          for l in levels],
               "unreadable_rows": groups, "transient_read_failures": transient,
               "settings": {"band_rows": band_rows, "chunk_cols": chunk_cols, "compress": compress, "jpeg_quality": quality,
                            "gdal_cache_mb": cache_mb, "gdal_cache_budget_mb": gdal_cache_mb, "threads": str(threads)},
               "seconds": round(time.perf_counter() - t0, 1), "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "note": "Reduced-resolution display levels only; native pixels are always read from the original."}
        (tmp / MANIFEST).write_text(json.dumps(man, indent=1), encoding="utf-8")
        ok = True                                   # complete: from here on the folder is kept whatever happens
        if final.exists():
            shutil.rmtree(final, ignore_errors=True)
        for attempt in range(6):                    # another program may hold a file briefly (antivirus, indexer)
            try:
                os.replace(tmp, final)
                break
            except PermissionError:
                if attempt == 5:
                    say(f"Display overviews finished but the folder could not be renamed now; they are used from {tmp} "
                        "and renamed later.")
                    return Pyramid(tmp, man)
                time.sleep(0.5 * (attempt + 1))
        say(f"Display overviews ready in {man['seconds']} s: {final}"
            + (f"; UNREADABLE rows {groups}" if groups else "") + (f"; {transient} transient read failure(s) retried" if transient else ""))
        return Pyramid(final, man)
    finally:
        if not ok:
            shutil.rmtree(tmp, ignore_errors=True)


def _feed(levels, i, rgb, alpha, final):
    """Give rows to level i; write whole tile rows and pass each written block (halved) to level i + 1."""
    lvl = levels[i]
    if rgb is not None:
        lvl.append(rgb, alpha)
    while True:
        part = lvl.take(final=final)
        if part is None:
            break
        lvl.write(*part)
        if i + 1 < len(levels):
            _feed(levels, i + 1, *down2(*part), final=False)
        if final and lvl.alpha.shape[0] == 0:
            break
    if final and i + 1 < len(levels):
        _feed(levels, i + 1, None, None, final=True)


def _pid_alive(pid):
    """Whether a process exists, without signalling it (os.kill(pid, 0) would terminate it on Windows)."""
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5               # access denied: it exists
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259                              # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _remove_abandoned(root, key):
    """Remove unfinished build folders of this cache key left by a process that no longer runs."""
    for d in Path(root).glob(f"{key}.building-*"):
        try:
            pid = int(d.name.rsplit(".building-", 1)[1].split("-")[0])
        except (IndexError, ValueError):
            continue
        if not _pid_alive(pid) and not (d / MANIFEST).is_file():   # a complete one is adopted by find()
            shutil.rmtree(d, ignore_errors=True)


def _groups(rows):
    out = []
    for r in rows:
        if out and r == out[-1][1] + 1:
            out[-1][1] = r
        else:
            out.append([r, r])
    return out
