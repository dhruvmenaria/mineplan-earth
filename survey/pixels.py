"""Pixel reads for display, shared by the tile worker and the display-overview builder.

read_rgba() returns 8-bit RGB plus an 8-bit alpha for any window of an original, whatever its transparency model:
an alpha band (read in the same call as the colour bands, so a striped file is decoded once), a no-data value or mask
band (GDAL's mask for the same window), or none (fully opaque). Nothing is inferred from colour: white or black
pixels are image content unless the file's own mask says otherwise — white quarry material is not background, and a
dark shadow is not transparency.

Images that are not 8-bit are stretched linearly for display only (Stretch); the stored data are never changed.

A read that fails is retried once on a single-threaded handle (a transient failure); if it still fails the window is
read row by row so that the unreadable rows are named and the rest is kept (read_rows_tolerant). Unreadable rows are
reported to the caller, never filled in silently.
"""
from __future__ import annotations

import numpy as np

CHECKER = (205, 205, 205), (170, 170, 170)        # transparency shown as a checkerboard (not white, not black)


class Stretch:
    """Per-band linear mapping of non-8-bit data to 0..255 for display, from 2nd/98th percentiles of a bounded
    sample. Identity for uint8."""

    def __init__(self, lows=None, highs=None):
        self.lows, self.highs = lows, highs

    @property
    def identity(self):
        return self.lows is None

    def apply(self, data):
        if self.identity:
            return data if data.dtype == np.uint8 else np.clip(data, 0, 255).astype(np.uint8)
        out = np.empty(data.shape, np.uint8)
        for i in range(data.shape[0]):
            lo, hi = self.lows[i], self.highs[i]
            scale = 255.0 / (hi - lo) if hi > lo else 0.0
            out[i] = np.clip((data[i].astype(np.float32) - lo) * scale, 0, 255).astype(np.uint8)
        return out

    @classmethod
    def for_dataset(cls, ds, info, sample_rows=48):
        """Identity for 8-bit data; otherwise percentiles of a bounded sample: the smallest stored overview, or
        `sample_rows` evenly spaced full rows (bounded by sample_rows × one row)."""
        if all(d == "uint8" for d in info.dtypes):
            return cls()
        from rasterio.windows import Window
        bands = info.rgb_bands
        if info.stored_overviews:
            f = info.stored_overviews[-1]
            data = ds.read(bands, out_shape=(3, max(1, info.height // f), max(1, info.width // f)))
            valid = ds.dataset_mask(out_shape=(max(1, info.height // f), max(1, info.width // f))) > 0
        else:
            rows = np.linspace(0, info.height - 1, min(sample_rows, info.height)).astype(int)
            parts, masks = [], []
            for r in rows:
                try:
                    parts.append(ds.read(bands, window=Window(0, int(r), info.width, 1)))
                    masks.append(ds.dataset_mask(window=Window(0, int(r), info.width, 1)) > 0)
                except Exception:
                    continue
            if not parts:
                return cls([0.0] * 3, [255.0] * 3)
            data, valid = np.concatenate(parts, axis=1), np.concatenate(masks, axis=0)
        lows, highs = [], []
        for i in range(3):
            v = data[i][valid] if valid.any() else data[i].ravel()
            v = v[np.isfinite(v)] if v.dtype.kind == "f" else v
            lo, hi = (np.percentile(v, 2), np.percentile(v, 98)) if v.size else (0.0, 255.0)
            lows.append(float(lo))
            highs.append(float(hi))
        return cls(lows, highs)


def read_rgba(ds, info, window, out_shape=None, resampling=None, stretch=None):
    """(rgb uint8 (3, h, w), alpha uint8 (h, w)) of `window` of the original, optionally resampled to out_shape (h, w).
    The alpha band, if any, is read in the same call as the colour bands."""
    from rasterio.enums import Resampling
    rs = resampling if resampling is not None else Resampling.nearest
    shape = None if out_shape is None else tuple(int(v) for v in out_shape)
    palette = getattr(info, "palette", None)
    if palette:                                    # colour-map image: expand indices (never average them)
        idx = ds.read(1, window=window, out_shape=shape, resampling=Resampling.nearest)
        lut = np.asarray(palette, np.uint8)
        px = lut[np.clip(idx, 0, len(lut) - 1).astype(np.intp)]
        rgb, alpha = np.ascontiguousarray(np.moveaxis(px[..., :3], -1, 0)), np.ascontiguousarray(px[..., 3])
        if any(v is not None for v in (getattr(info, "nodata", None) or [])):
            alpha = np.minimum(alpha, ds.dataset_mask(window=window, out_shape=shape))
        return rgb, alpha
    if info.mask_kind == "alpha" and info.alpha_band:
        idx = list(info.rgb_bands) + [info.alpha_band]
        data = ds.read(idx, window=window, out_shape=None if shape is None else (4,) + shape, resampling=rs)
        rgb, alpha = data[:3], data[3]
        if alpha.dtype.kind == "f":                # float alpha: 0..1 when it never exceeds 1, else 0..255
            a = np.nan_to_num(alpha.astype(np.float64), nan=0.0)
            alpha = np.clip(a * 255.0 if (a.size and a.max() <= 1.0) else a, 0, 255).astype(np.uint8)
        elif alpha.dtype != np.uint8:              # a 16-bit alpha: full scale is the type's maximum
            alpha = (alpha.astype(np.float64) * 255.0 / np.iinfo(alpha.dtype).max).astype(np.uint8)
    else:
        rgb = ds.read(list(info.rgb_bands), window=window, out_shape=None if shape is None else (3,) + shape,
                      resampling=rs)
        if info.mask_kind in ("nodata", "mask"):   # the DATASET mask: a pixel is image if any band has data
            alpha = ds.dataset_mask(window=window, out_shape=shape)
        else:
            alpha = np.full(rgb.shape[1:], 255, np.uint8)
    if rgb.dtype != np.uint8:
        rgb = (stretch or Stretch()).apply(rgb)
    return rgb, alpha


def read_rows_tolerant(ds, info, col, row, width, height, fallback_ds=None, stretch=None):
    """Native-resolution read of a window that survives unreadable rows. Returns (rgb, alpha, bad_rows, retried):
    bad_rows are absolute row numbers that could not be decoded (alpha 0 there); retried is True when the first
    attempt failed and a retry succeeded (a transient failure)."""
    from rasterio.windows import Window
    w = Window(col, row, width, height)
    known = info.known_bad_rows(row, height) if hasattr(info, "known_bad_rows") else []

    def mark(rgb, a):
        for r in known:                            # recorded unreadable in the original (zeros in a fast copy)
            rgb[:, r - row] = 0
            a[r - row] = 0
        return rgb, a

    try:
        rgb, a = read_rgba(ds, info, w, stretch=stretch)
        return (*mark(rgb, a), known, False)
    except Exception:
        pass
    alt = fallback_ds or ds
    try:
        rgb, a = read_rgba(alt, info, w, stretch=stretch)
        return (*mark(rgb, a), known, True)
    except Exception:
        pass
    rgb = np.zeros((3, height, width), np.uint8)
    alpha = np.zeros((height, width), np.uint8)
    bad = []
    for r in range(height):
        try:
            c, al = read_rgba(alt, info, Window(col, row + r, width, 1), stretch=stretch)
            rgb[:, r] = c[:, 0]
            alpha[r] = al[0]
        except Exception:
            bad.append(row + r)
    mark(rgb, alpha)
    bad = sorted(set(bad) | set(known))
    return rgb, alpha, bad, False


def down2(rgb, alpha):
    """Halve both dimensions with an alpha-weighted 2×2 box filter: colours are averaged over visible pixels only (so
    transparent edges do not darken), alpha is the mean of the four. Odd sizes are padded with transparent pixels."""
    h, w = alpha.shape
    if h % 2 or w % 2:
        ph, pw = h + h % 2, w + w % 2
        rgb2 = np.zeros((3, ph, pw), np.uint8)
        a2 = np.zeros((ph, pw), np.uint8)
        rgb2[:, :h, :w] = rgb
        a2[:h, :w] = alpha
        rgb, alpha, h, w = rgb2, a2, ph, pw
    if not alpha.any():
        return np.zeros((3, h // 2, w // 2), np.uint8), np.zeros((h // 2, w // 2), np.uint8)
    asum = alpha.reshape(h // 2, 2, w // 2, 2).sum(axis=(1, 3), dtype=np.uint16)
    if alpha.min() == 255:                          # opaque: a plain mean (the common interior case, fast)
        s = rgb.reshape(3, h // 2, 2, w // 2, 2).sum(axis=(2, 4), dtype=np.uint16)
        return ((s + 2) >> 2).astype(np.uint8), np.full((h // 2, w // 2), 255, np.uint8)
    wsum = (rgb.astype(np.uint32) * alpha.astype(np.uint32)).reshape(3, h // 2, 2, w // 2, 2).sum(axis=(2, 4))
    den = np.maximum(asum, 1).astype(np.uint32)
    out = ((wsum + den // 2) // den).astype(np.uint8)
    out[:, asum == 0] = 0
    return out, ((asum + 2) // 4).astype(np.uint8)


def checker(h, w, y0=0, x0=0, cell=8):
    yy, xx = np.mgrid[y0:y0 + h, x0:x0 + w]
    on = ((yy // cell + xx // cell) % 2) == 0
    out = np.empty((h, w, 3), np.uint8)
    out[on] = CHECKER[0]
    out[~on] = CHECKER[1]
    return out


def composite(rgb, alpha, y0=0, x0=0):
    """(h, w, 3) uint8 for display: the image over a checkerboard where it is (partly) transparent."""
    img = np.moveaxis(rgb, 0, -1)
    if alpha.min() == 255:
        return np.ascontiguousarray(img)
    bg = checker(alpha.shape[0], alpha.shape[1], y0, x0)
    a = alpha.astype(np.uint16)[..., None]
    return ((img.astype(np.uint16) * a + bg.astype(np.uint16) * (255 - a) + 127) // 255).astype(np.uint8)


def hatch(h, w, colour=(196, 40, 40), back=(255, 236, 236), step=10):
    """A diagonal hatch: the pattern for pixels that could not be read (shown, never hidden)."""
    yy, xx = np.mgrid[0:h, 0:w]
    out = np.empty((h, w, 3), np.uint8)
    on = ((xx + yy) % step) < 3
    out[on] = colour
    out[~on] = back
    return out
