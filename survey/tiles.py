"""Viewport tiles of a survey image and the background worker that reads them. No Tk here.

Zoom z is an integer: one screen pixel shows 2^-z source pixels (z < 0 zoomed out, z > 0 magnified). A tile is
always TILE × TILE screen pixels and covers a square of TILE·2^-z source pixels; tile (tx, ty) at zoom z starts at
source pixel (tx·span, ty·span). Every tile read is bounded: at most one tile's worth of source pixels at native
resolution, or the matching window of an overview.

Where pixels come from, per zoom:
* z >= 0: the original, native resolution.
* z < 0 with overviews stored in the file: the original, GDAL picks the overview.
* z < 0 with a display-overview cache (survey.pyramid): the finest cached level not finer than needed.
* z < 0 otherwise: the original directly only while the reduction is small (DIRECT_MAX_FACTOR); further out the tile
  says it needs display overviews instead of decoding the whole file.

TileWorker runs those reads on its own thread with its own read-only dataset handles (GDAL handles are not shared
between threads), inside a rasterio.Env with a bounded GDAL block cache. Requests carry the set of tiles the view
wants now; tiles no longer wanted are skipped. Results go to a queue tagged with the worker's session id so a result
from a previously opened image can never be drawn on a newly opened one. Decoded tiles are kept in an LRU cache
bounded in bytes. A failed read is retried once; a tile that still fails is returned as an error (hatched), never
hidden.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from survey.raster import READ_ENV

TILE = 256
MAX_ZOOM = 4                      # 16 screen pixels per source pixel
DIRECT_MAX_FACTOR = 2             # without overviews, read the original zoomed out by at most this factor


def span(z):
    """Source pixels covered by one tile edge at zoom z."""
    return TILE * 2.0 ** -z


def min_zoom(width, height):
    """The zoom at which the whole image fits in one tile."""
    return -max(0, math.ceil(math.log2(max(width, height, 1) / TILE)))


def fit_zoom(width, height, view_w, view_h):
    """The largest zoom showing the whole image in a view of view_w × view_h screen pixels."""
    z = min_zoom(width, height)
    while z < MAX_ZOOM and width * 2.0 ** (z + 1) <= view_w and height * 2.0 ** (z + 1) <= view_h:
        z += 1
    return z


def visible_tiles(z, ox, oy, view_w, view_h, width, height, margin=0):
    """Tiles (tx, ty) covering the view whose top-left screen pixel shows source pixel (ox, oy), centre first;
    `margin` extra tiles around the view."""
    s = span(z)
    tx0 = max(0, math.floor(ox / s) - margin)
    ty0 = max(0, math.floor(oy / s) - margin)
    tx1 = min(math.ceil(width / s) - 1, math.floor((ox + view_w * 2.0 ** -z) / s) + margin)
    ty1 = min(math.ceil(height / s) - 1, math.floor((oy + view_h * 2.0 ** -z) / s) + margin)
    if tx1 < tx0 or ty1 < ty0:
        return []
    cx, cy = (ox + view_w * 2.0 ** -z / 2) / s, (oy + view_h * 2.0 ** -z / 2) / s
    tiles = [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]
    return sorted(tiles, key=lambda t: (t[0] + 0.5 - cx) ** 2 + (t[1] + 0.5 - cy) ** 2)


def stored_reach(info):
    """The largest reduction factor the file's own overviews serve well: their coarsest factor × DIRECT_MAX_FACTOR
    (0 without stored overviews). Further out, a read would decode a large part of the coarsest overview."""
    return max(info.stored_overviews) * DIRECT_MAX_FACTOR if info.stored_overviews else 0


def plan_for(info, pyramid, z):
    """Where tile pixels at zoom z come from: ('native', 1), ('stored', f), ('level', level dict), ('direct', f) or
    ('needs-overviews', f). The same answer the worker uses, for the UI to explain the view."""
    if z >= 0:
        return "native", 1
    f = 2 ** -z
    if f <= stored_reach(info):
        return "stored", f
    if pyramid is not None and pyramid.level_for(f) is not None:
        return "level", pyramid.level_for(f)
    if f <= DIRECT_MAX_FACTOR:
        return "direct", f
    return "needs-overviews", f


def tile_window(z, tx, ty, width, height):
    """(c0, r0, c1, r1) of source pixels in tile (tx, ty) clipped to the image, or None."""
    s = span(z)
    c0, r0 = tx * s, ty * s
    c1, r1 = min(width, c0 + s), min(height, r0 + s)
    if c0 >= width or r0 >= height or c1 <= c0 or r1 <= r0:
        return None
    return c0, r0, c1, r1


@dataclass
class TileResult:
    key: tuple                    # (z, tx, ty)
    rgb: np.ndarray | None        # (TILE, TILE, 3) uint8 composited for display, or None (outside the image)
    status: str                   # ok | error | needs-overviews | empty
    message: str = ""
    source: str = ""              # native | stored overview | display overview xN | native reduced
    ms: float = 0.0
    retried: bool = False

    @property
    def nbytes(self):
        return 0 if self.rgb is None else self.rgb.nbytes


class TileSource:
    """Reads tiles of one image. Owns its dataset handles: create, use and close it on one thread."""

    def __init__(self, info, pyramid=None, threads=2):
        from survey.raster import open_read, thread_opts
        from survey.pixels import Stretch
        self.info, self.pyramid = info, pyramid
        self.ds = open_read(info.path, **thread_opts(info, threads))
        self.ds1 = None
        self.levels = {}
        self.threads = threads
        self.stretch = Stretch.for_dataset(self.ds, info)

    def close(self):
        for d in [self.ds, self.ds1, *self.levels.values()]:
            if d is not None:
                try:
                    d.close()
                except Exception:
                    pass
        self.levels.clear()

    def _single(self):
        if self.ds1 is None:
            from survey.raster import open_read, thread_opts
            self.ds1 = open_read(self.info.path, **thread_opts(self.info, 1))
        return self.ds1

    def _level(self, level):
        d = self.levels.get(level["factor"])
        if d is None:
            from survey.raster import open_read
            d = self.levels[level["factor"]] = open_read(self.pyramid.path(level))
        return d

    def plan(self, z):
        return plan_for(self.info, self.pyramid, z)

    def _tolerant(self, *args):
        return _tolerant_tile(self, *args)

    def read(self, key):
        from rasterio.enums import Resampling
        from rasterio.windows import Window
        from survey.pixels import composite, hatch, read_rgba
        z, tx, ty = key
        t0 = time.perf_counter()
        win = tile_window(z, tx, ty, self.info.width, self.info.height)
        if win is None:
            return TileResult(key, None, "empty")
        c0, r0, c1, r1 = win
        sc = 2.0 ** z                                     # screen pixels per source pixel
        out_w, out_h = max(1, math.ceil((c1 - c0) * sc - 1e-9)), max(1, math.ceil((r1 - r0) * sc - 1e-9))
        how, arg = self.plan(z)
        if how == "needs-overviews":
            return TileResult(key, None, "needs-overviews",
                              "Zoomed out this far, this image needs display overviews (it stores none).")
        attempts, last = 0, None
        while attempts < 2:
            ds = self.ds if attempts == 0 else self._single()
            try:
                if how == "level":
                    lv = arg
                    f = lv["factor"]
                    lds = self._level(lv)
                    w = Window(c0 / f, r0 / f, (c1 - c0) / f, (r1 - r0) / f)
                    rgb, a = read_rgba(lds, _LevelInfo, w, out_shape=(out_h, out_w), resampling=Resampling.average)
                    source = f"display overview ×{f}"
                elif how == "native":
                    w = Window(c0, r0, c1 - c0, r1 - r0)
                    rgb, a = read_rgba(ds, self.info, w, out_shape=(out_h, out_w), resampling=Resampling.nearest,
                                       stretch=self.stretch)
                    source = "native"
                else:                                      # stored overviews or a small direct reduction
                    w = Window(c0, r0, c1 - c0, r1 - r0)
                    rgb, a = read_rgba(ds, self.info, w, out_shape=(out_h, out_w), resampling=Resampling.average,
                                       stretch=self.stretch)
                    source = "stored overview" if how == "stored" else f"native reduced ×{arg}"
                tile = composite(rgb, a, y0=int(r0 * sc), x0=int(c0 * sc))
                known = self.info.known_bad_rows(int(r0), int(r1 - r0)) if how != "level" else []
                if known:                                  # recorded unreadable in the original (a fast copy)
                    _hatch_rows(tile, known, r0, sc, out_h)
                full = np.empty((TILE, TILE, 3), np.uint8)
                full[:] = (220, 226, 229)                  # outside the image: the canvas colour
                full[:out_h, :out_w] = tile[:TILE, :TILE]
                if known:
                    return TileResult(key, full, "partial", "Unreadable image data in source row(s) "
                                      f"{_row_text(known)} of the original (hatched); the rest of the tile is shown.",
                                      source=source, ms=(time.perf_counter() - t0) * 1000)
                return TileResult(key, full, "ok", source=source, ms=(time.perf_counter() - t0) * 1000,
                                  retried=attempts > 0)
            except Exception as exc:                       # RasterioIOError: corrupt or unreadable data
                last = exc
                attempts += 1
        if how in ("native", "direct"):                    # row by row: hatch only the rows that cannot be read
            part = self._tolerant(key, c0, r0, c1, r1, sc, out_w, out_h, how, arg, t0)
            if part is not None:
                return part
        msg = str(getattr(last, "__cause__", None) or last).splitlines()[0][:200]
        full = np.empty((TILE, TILE, 3), np.uint8)
        full[:] = (220, 226, 229)
        full[:out_h, :out_w] = hatch(out_h, out_w)
        return TileResult(key, full, "error", f"Unreadable image data in source rows {int(r0):,}–{int(r1) - 1:,}: {msg}",
                          source=how, ms=(time.perf_counter() - t0) * 1000)


def _tolerant_tile(src, key, c0, r0, c1, r1, sc, out_w, out_h, how, arg, t0):
    """Native rows of the tile window read one by one; rows that cannot be decoded are hatched and named."""
    from survey.pixels import composite, down2, hatch, read_rows_tolerant
    c0, r0, c1, r1 = int(c0), int(r0), int(c1), int(r1)
    try:
        rgb, a, bad, _r = read_rows_tolerant(src._single(), src.info, c0, r0, c1 - c0, r1 - r0, stretch=src.stretch)
    except Exception:
        return None
    if how == "direct":
        f = int(arg)
        while f > 1:
            rgb, a = down2(rgb, a)
            f //= 2
    elif sc > 1:
        k = int(sc)
        rgb, a = rgb.repeat(k, axis=1).repeat(k, axis=2), a.repeat(k, axis=0).repeat(k, axis=1)
    tile = composite(rgb[:, :out_h, :out_w], a[:out_h, :out_w], y0=int(r0 * sc), x0=int(c0 * sc))
    _hatch_rows(tile, bad, r0, sc, out_h)          # the bad rows (in screen pixels) get the hatch, the rest stays
    full = np.empty((TILE, TILE, 3), np.uint8)
    full[:] = (220, 226, 229)
    full[:tile.shape[0], :tile.shape[1]] = tile[:TILE, :TILE]
    if not bad:
        return TileResult(key, full, "ok", source="native (row by row)", ms=(time.perf_counter() - t0) * 1000,
                          retried=True)
    return TileResult(key, full, "partial", f"Unreadable image data in source row(s) {_row_text(bad)} (hatched); the "
                      "rest of the tile is shown.", source=how, ms=(time.perf_counter() - t0) * 1000)


def _hatch_rows(tile, rows, r0, sc, out_h):
    """Paint the hatch over source rows `rows` of a tile whose first source row is r0 (at least one screen pixel)."""
    from survey.pixels import hatch
    for r in rows:
        y0, y1 = int((r - r0) * sc), max(int((r - r0) * sc) + 1, int((r + 1 - r0) * sc))
        y0, y1 = max(0, min(out_h, y0)), max(0, min(out_h, y1))
        if y1 > y0:
            tile[y0:y1] = hatch(y1 - y0, tile.shape[1])


def _row_text(rows):
    groups = []
    for r in sorted(rows):
        if groups and r == groups[-1][1] + 1:
            groups[-1][1] = r
        else:
            groups.append([r, r])
    return ", ".join(f"{g0:,}" if g0 == g1 else f"{g0:,}–{g1:,}" for g0, g1 in groups)


class _LevelInfoType:
    """Band layout of a display-overview level: RGB bands 1–3 and an internal mask."""
    rgb_bands = (1, 2, 3)
    mask_kind = "mask"
    alpha_band = None


_LevelInfo = _LevelInfoType()


class TileWorker:
    """One background thread that reads tiles for one opened image (session_id)."""

    def __init__(self, info, pyramid=None, session_id=0, gdal_cache_mb=512, tile_cache_mb=192, threads=2):
        self.info, self.pyramid, self.session_id = info, pyramid, session_id
        self.gdal_cache_mb, self.threads = int(gdal_cache_mb), threads
        self.cache_budget = int(tile_cache_mb) * 2 ** 20
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.results = queue.Queue()
        self._wanted = []
        self._cv = threading.Condition()
        self._stop = False
        self.stats = {"reads": 0, "hits": 0, "errors": 0, "retried": 0, "skipped": 0, "read_ms": 0.0,
                      "max_read_ms": 0.0}
        self.error = None
        self._thread = threading.Thread(target=self._run, name=f"survey-tiles-{session_id}", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ called from the UI thread
    def want(self, keys):
        """Replace the wanted tiles (in priority order). Cached ones are answered at once."""
        fresh = []
        with self._cv:
            for k in keys:
                hit = self.cache.get(k)
                if hit is not None:
                    self.cache.move_to_end(k)
                    self.stats["hits"] += 1
                    self.results.put((self.session_id, hit))
                else:
                    fresh.append(k)
            self.stats["skipped"] += len([k for k in self._wanted if k not in fresh])
            self._wanted = fresh
            self._cv.notify()

    def stop(self, timeout=10.0):
        """Stop reading and close the handles (on the worker thread). Returns True when the thread ended."""
        with self._cv:
            self._stop = True
            self._wanted = []
            self._cv.notify()
        self._thread.join(timeout)
        return not self._thread.is_alive()

    @property
    def alive(self):
        return self._thread.is_alive()

    # ------------------------------------------------------------------ the worker thread
    def _next(self):
        with self._cv:
            while not self._stop and not self._wanted:
                self._cv.wait(0.5)
            if self._stop:
                return None
            # striped originals decode whole rows: finish a tile row before moving to the next
            if self.info.striped:
                self._wanted.sort(key=lambda k: (k[0], k[2], k[1]))
            return self._wanted.pop(0)

    def _run(self):
        import rasterio
        src = None
        try:
            with rasterio.Env(GDAL_CACHEMAX=self.gdal_cache_mb * 2 ** 20, GDAL_NUM_THREADS=str(self.threads), **READ_ENV):
                src = TileSource(self.info, self.pyramid, self.threads)
                while True:
                    key = self._next()
                    if key is None:
                        break
                    res = src.read(key)
                    with self._cv:
                        self.stats["reads"] += 1
                        self.stats["read_ms"] += res.ms
                        self.stats["max_read_ms"] = max(self.stats["max_read_ms"], res.ms)
                        self.stats["errors"] += res.status == "error"
                        self.stats["retried"] += res.retried
                        self.stats["errors"] += res.status == "partial"
                        if res.status in ("ok", "empty", "partial"):     # a bad strip stays bad: keep the result
                            self._remember(key, res)
                        if self._stop:
                            break
                    self.results.put((self.session_id, res))
        except Exception as exc:                            # the image could not be opened on this thread
            self.error = f"{type(exc).__name__}: {exc}"
            self.results.put((self.session_id, TileResult(("worker",), None, "error", self.error)))
        finally:
            if src is not None:
                src.close()

    def _remember(self, key, res):
        old = self.cache.pop(key, None)
        if old is not None:
            self.cache_bytes -= old.nbytes
        self.cache[key] = res
        self.cache_bytes += res.nbytes
        while self.cache_bytes > self.cache_budget and self.cache:
            _, ev = self.cache.popitem(last=False)
            self.cache_bytes -= ev.nbytes
