"""Click/box-assisted outline proposals (milestone M2). Weight-free and deterministic.

The reviewer drags a box around something (or clicks inside it), optionally adding include points (Shift+click) and
exclude points (Ctrl+click). The box is read at a bounded working scale (at most `max_side` pixels a side) from the
original, a stored overview or the display overviews, and the crop/resize is recorded as a survey.geo.Patch.

Method `colour-region` version 2 (after the real-image trial of 16 December 2026):

* Colour distance in CIELAB (ΔE76, `tolerance` default 10). The optional shadow-tolerant mode weights lightness by
  0.5, so shadowed and lit parts of the same material stay closer while a green canopy and a grey shadow stay apart;
  it is not the default because neighbouring parcels of one crop also differ mostly in brightness (measured on the
  owner's images, 16 December 2026).
* A pixel can join when it is within the tolerance of an include colour, closer to it than to every exclude colour
  (judged on the smoothed and on its own colour), and not on an edge: a brightness gradient above `edge_k` × the
  median gradient is a barrier unless the colour is very close, so thin bunds and kerbs separate regions.
* Transparent pixels never join; unreadable rows are treated as transparent and named. In images WITHOUT any mask
  (a JPEG), large flat pure-white or pure-black areas are treated as fill, not image, and thin strongly red painted
  lines are bridged only where the same ground continues on both sides (the outline does not stop on an annotation).
* Specks under `min_region_px` (default scales with the patch) are removed; the component holding the first include
  point is kept; an exclude point that still shares it is cut off by eroding narrow connections (up to 3 working px);
  a one-pixel rim whose own colour matches is given back (sharp edges stay exact); holes smaller than `min_hole_pct` %
  of the outline are dropped (counted in the notes); the outline is simplified by `simplify_px` working pixels.

Method `grabcut` version 1 starts from the colour-region result (or, when that finds nothing, from colours near
the click) and refines it with OpenCV GrabCut: colour models of object and surroundings plus a smoothness term that
follows image edges, which suits textured objects (tree crowns, rough ground) better than one colour range. Include
points are definite object, exclude points definite background, transparent and fill pixels never join, painted
lines and unreadable rows are inpainted before GrabCut sees the patch. It is deterministic, local, weight-free and
needs the optional opencv-python-headless package. Which method suits which objects is measured with the Assist
scorecard (survey.scorecard), not assumed.

A proposal is a candidate shape, not a diagnosis: colour similarity says nothing about what the material is. It is
stored with its method, version, parameters, prompt, patch record, source identity and quality figures, and becomes a
feature only when the reviewer accepts it (as a draft, still to be named, categorised and accepted for export).
Rejections are remembered per method version: a version-2 proposal is a new request.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from survey.geo import Patch
from survey.raster import READ_ENV, SurveyError

METHOD = "colour-region"
METHOD_VERSION = "2"
GRABCUT = "grabcut"                 # colour-region start refined by OpenCV GrabCut (needs opencv-python-headless)
GRABCUT_VERSION = "1"
GRABCUT_ITERATIONS = 5
GRABCUT_MIN_START = 0.02            # a colour-region start below this share of the valid box is widened first
METHODS = (METHOD, GRABCUT)
METHOD_VERSIONS = {METHOD: METHOD_VERSION, GRABCUT: GRABCUT_VERSION}
DEFAULTS = {"tolerance": 10.0, "max_side": 768, "min_region_px": None, "smooth": True, "edge_k": 2.5,
            "lightness_weight": 1.0, "min_hole_pct": 2.0, "simplify_px": 1.0}
SHADOW_TOLERANT = 0.5               # lightness weight of the optional shadow-tolerant mode (vegetation and shadows)
MAX_DIRECT_PX = 64_000_000          # without any overview, a reduced read of the original may not exceed this area
MAX_DIRECT_DECODE = 512 << 20       # … nor decode more than this many bytes of whole rows (striped files)
FILL_MIN_PX = 400                   # a flat pure-white/black area at least this large (working px) is fill, not image
_PATCH_CACHE = {"key": None, "val": None}


class AssistError(SurveyError):
    """No proposal could be made (the message says why, for the reviewer)."""


def _box(info, box):
    x0, y0, x1, y1 = box
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    c0, r0 = max(0, int(math.floor(x0))), max(0, int(math.floor(y0)))
    c1, r1 = min(info.width, int(math.ceil(x1))), min(info.height, int(math.ceil(y1)))
    if c1 - c0 < 4 or r1 - r0 < 4:
        raise AssistError("The box is too small or outside the image.")
    return c0, r0, c1, r1


def read_patch(info, pyramid, box, max_side=DEFAULTS["max_side"]):
    """(rgb (3, h, w), alpha (h, w), Patch, source text, unreadable rows) of `box` (source pixels) read at a working
    scale with at most max_side pixels a side. Bounded: overviews the file stores are used only as far as they reach,
    then the finest display-overview level; a reduced read of the original is refused above MAX_DIRECT_PX or, for a
    striped file, above MAX_DIRECT_DECODE bytes of rows. Native boxes survive unreadable rows (alpha 0 there). The
    last patch is cached, so include/exclude clicks and similarity changes do not read the image again."""
    c0, r0, c1, r1 = _box(info, box)
    key = (info.fingerprint, info.path, (c0, r0, c1, r1), int(max_side), str(getattr(pyramid, "folder", "")))
    if _PATCH_CACHE["key"] == key:
        return _PATCH_CACHE["val"]
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import Window
    from survey.pixels import Stretch, read_rgba, read_rows_tolerant
    from survey.raster import open_read, thread_opts
    from survey.tiles import _LevelInfo, stored_reach
    w, h = c1 - c0, r1 - r0
    f = 1
    while math.ceil(w / f) > max_side or math.ceil(h / f) > max_side:
        f *= 2
    out_w, out_h = math.ceil(w / f), math.ceil(h / f)
    bad = []
    try:
        with rasterio.Env(**READ_ENV):           # no GDAL_CACHEMAX here: the block cache is shared with the viewer
            level = None
            if f > 1 and f > stored_reach(info) and pyramid is not None:
                level = pyramid.level_for(f)
            if level is not None:
                lf = level["factor"]
                with open_read(pyramid.path(level)) as ds:
                    rgb, a = read_rgba(ds, _LevelInfo, Window(c0 / lf, r0 / lf, w / lf, h / lf), out_shape=(out_h, out_w),
                                       resampling=Resampling.average)
                source = f"display overview ×{lf}"
            elif f == 1:
                with open_read(info.path, **thread_opts(info, 1)) as ds:
                    st = Stretch.for_dataset(ds, info)
                    rgb, a, bad, _retried = read_rows_tolerant(ds, info, c0, r0, w, h, stretch=st)
                source = f"{_pixel_source(info)}, native pixels"
            else:
                stored = f <= stored_reach(info)
                if not stored and (w * h > MAX_DIRECT_PX or (info.striped and h * info.row_bytes > MAX_DIRECT_DECODE)):
                    raise AssistError("This box is too large to read without display overviews. Build them (Survey image "
                                      "step) or draw a smaller box.")
                with open_read(info.path, **thread_opts(info, 1)) as ds:
                    st = Stretch.for_dataset(ds, info)
                    rgb, a = read_rgba(ds, info, Window(c0, r0, w, h), out_shape=(out_h, out_w),
                                       resampling=Resampling.average, stretch=st)
                bad = info.known_bad_rows(r0, h) if hasattr(info, "known_bad_rows") else []
                for b in bad:                    # recorded unreadable (zeros in a fast copy): not image
                    a[min(out_h - 1, (b - r0) // f)] = 0
                source = (f"overview stored in the {_pixel_source(info)}" if stored
                          else f"{_pixel_source(info)} reduced ×{f}")
    except AssistError:
        raise
    except Exception as exc:                     # rasterio / GDAL errors: say it in words
        raise AssistError(f"The image could not be read in this box ({str(exc).splitlines()[0][:160]}). Try a box "
                          "elsewhere, or a smaller one.") from exc
    patch = Patch(info.fingerprint, c0, r0, w, h, out_w, out_h, halo=0,
                  resampling="nearest" if f == 1 else "average", level_factor=f)
    val = (rgb, a, patch, source, bad)
    _PATCH_CACHE["key"], _PATCH_CACHE["val"] = key, val
    return val


def _pixel_source(info):
    return "fast copy" if getattr(info, "pixel_source", "original") == "fast copy" else "original"


# ---------------------------------------------------------------------------------------------- pixel helpers
def _smooth(img):
    """3 × 3 box mean of each band (edge pixels use the pixels available)."""
    out = np.empty(img.shape, dtype=np.float32)
    for i in range(img.shape[0]):
        b = np.pad(img[i].astype(np.float32), 1, mode="edge")
        c = b.cumsum(0).cumsum(1)
        c = np.pad(c, ((1, 0), (1, 0)))
        out[i] = (c[3:, 3:] - c[:-3, 3:] - c[3:, :-3] + c[:-3, :-3]) / 9.0
    return out


def to_lab(rgb):
    """CIELAB (D65) of 8-bit sRGB, (3, h, w) float32."""
    c = rgb.astype(np.float32) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = c[0], c[1], c[2]
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t):
        return np.where(t > 216 / 24389, np.cbrt(t), (24389 / 27 * t + 16) / 116)
    fx, fy, fz = f(x), f(y), f(z)
    return np.stack([116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)]).astype(np.float32)


def _dist(lab, col, wl):
    d = lab - col[:, None, None]
    return np.sqrt((wl * d[0]) ** 2 + d[1] ** 2 + d[2] ** 2)


def _shift_or(m, r=1):
    """m dilated by r pixels in the 8 directions (a (2r+1)² square)."""
    h, w = m.shape
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dy or dx:
                out[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)] |= \
                    m[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
    return out


def _erode(m, r=1):
    return ~_shift_or(~m, r)


def _component(mask, pts):
    """The pixels of `mask` 4-connected to any of `pts` (patch pixel coordinates). No scipy: vectorise, keep the
    polygons covering a point, rasterise back (exact for pixel-aligned polygons)."""
    import rasterio.features as RF
    from shapely.geometry import Point, shape
    keep = []
    u8 = mask.astype(np.uint8)
    if not u8.any():
        return np.zeros(mask.shape, bool)
    for g, v in RF.shapes(u8, mask=mask, connectivity=4):
        if v == 1:
            poly = shape(g)
            if any(poly.covers(Point(x, y)) for x, y in pts):
                keep.append((poly, 1))
    if not keep:
        return np.zeros(mask.shape, bool)
    return RF.rasterize(keep, out_shape=mask.shape, fill=0, dtype="uint8").astype(bool) & mask


def _snap(mask, px, py, r=4):
    """The click itself if it is in `mask`, else the nearest mask pixel within r working pixels (a click on an
    unreadable row or a speck boundary still starts from the object), else the click."""
    h, w = mask.shape
    ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
    if mask[iy, ix]:
        return ix, iy
    y0, x0 = max(0, iy - r), max(0, ix - r)
    ys, xs = np.nonzero(mask[y0:iy + r + 1, x0:ix + r + 1])
    if not len(ys):
        return ix, iy
    k = int(np.argmin((ys + y0 - iy) ** 2 + (xs + x0 - ix) ** 2))
    return int(xs[k] + x0), int(ys[k] + y0)


def _cut_necks(comp, px_seeds, excl_px):
    """When an exclude point is still connected to the region, cut the narrowest connections (eroding by 1–3 working
    pixels) so that the part holding the include points no longer reaches it. Returns (region, radius or None)."""
    h, w = comp.shape
    cut = None
    for px, py in excl_px:
        ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
        if not comp[max(0, iy - 2):iy + 3, max(0, ix - 2):ix + 3].any():
            continue
        for r in (1, 2, 3):
            core = _component(_erode(comp, r), [(sp[0] + 0.5, sp[1] + 0.5) for sp in px_seeds])
            if core.any() and not core[max(0, iy - 2):iy + 3, max(0, ix - 2):ix + 3].any():
                comp = _shift_or(core, r) & comp
                comp = _component(comp, [(px_seeds[0][0] + 0.5, px_seeds[0][1] + 0.5)])
                cut = r
                break
    return comp, cut


def _grabcut(rgb, valid, start, seed_px, excl_px, lines, iterations):
    """GrabCut (OpenCV) from a starting region: `start` is probable foreground, the rest of the valid box probable
    background, transparent/fill pixels definite background, 5 × 5 working pixels around include points definite
    foreground and around exclude points definite background. Painted lines and unreadable rows (`lines`) are
    inpainted in the copy GrabCut sees, so they are neither an edge nor a colour. Deterministic (fixed RNG seed)."""
    import cv2
    h, w = valid.shape
    m = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    m[start] = cv2.GC_PR_FGD
    m[~valid] = cv2.GC_BGD
    for pts, val in ((seed_px, cv2.GC_FGD), (excl_px, cv2.GC_BGD)):
        for px, py in pts:
            ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
            win = (slice(max(0, iy - 2), iy + 3), slice(max(0, ix - 2), ix + 3))
            m[win] = np.where(valid[win], val, cv2.GC_BGD)
    fg = (m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)
    bg = (m == cv2.GC_BGD) | (m == cv2.GC_PR_BGD)
    if fg.sum() < 8 or bg.sum() < 8:                   # GrabCut needs both: nothing to separate
        return start & valid
    img = np.ascontiguousarray(np.moveaxis(rgb, 0, -1))
    if lines.any():
        img = cv2.inpaint(img, lines.astype(np.uint8) * 255, 3, cv2.INPAINT_TELEA)
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.setRNGSeed(0)
    cv2.grabCut(img, m, None, bgd, fgd, int(iterations), cv2.GC_INIT_WITH_MASK)
    out = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD))
    return out & (valid | lines)


def key_of(info, params, box, seeds, exclude=()):
    """Identity of a proposal request: same method, version, parameters, image and prompt (box, include and exclude
    points) → same key."""
    m = params.get("method", METHOD)              # colour-region requests carry no method key (identity unchanged)
    rec = {"m": m, "v": METHOD_VERSIONS[m], "p": params, "src": info.fingerprint,
           "box": [round(v) for v in box], "seeds": [[round(x), round(y)] for x, y in seeds]}
    if exclude:
        rec["exclude"] = [[round(x), round(y)] for x, y in exclude]
    return hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest()


def _seed_colour(lab, ok, px, py, what, tol=10.0, wl=0.5):
    """The colour at a click: the median of the pixels of a 9 × 9 working-pixel window that are within the tolerance of
    the 3 × 3 centre's median — texture is smoothed, but a small object keeps its own colour (its surroundings do not
    outvote it)."""
    h, w = ok.shape
    ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
    core = (slice(max(0, iy - 1), iy + 2), slice(max(0, ix - 1), ix + 2))
    sel = ok[core]
    if not sel.any():
        raise AssistError(f"The {what} point is on a transparent (no-data) part of the image.")
    centre = np.array([np.median(lab[i][core][sel]) for i in range(3)], np.float32)
    win = (slice(max(0, iy - 4), iy + 5), slice(max(0, ix - 4), ix + 5))
    near = ok[win] & (_dist(lab[:, win[0], win[1]], centre, wl) <= tol)
    if near.sum() < 3:
        return centre, (ix, iy)
    return np.array([np.median(lab[i][win][near]) for i in range(3)], np.float32), (ix, iy)


# ---------------------------------------------------------------------------------------------- the method
def propose(info, pyramid, box, seeds=None, params=None, exclude=None):
    """A proposal record for `box` (source pixels x0, y0, x1, y1) grown from `seeds` — the include points (source
    pixels; default the box centre) — and kept away from the colours and places of `exclude` points. Raises
    AssistError when nothing usable is found."""
    import rasterio.features as RF
    from affine import Affine
    from shapely.geometry import Point, Polygon, shape
    from shapely.geometry import polygon as P
    prm = dict(DEFAULTS)
    prm.update({k: v for k, v in (params or {}).items() if k in DEFAULTS})
    method = (params or {}).get("method") or METHOD
    if method not in METHODS:
        raise AssistError(f"Unknown Assist method {method!r}.")
    if method == GRABCUT:
        try:
            import cv2  # noqa: F401
        except ImportError as exc:
            raise AssistError("The GrabCut method needs the optional package opencv-python-headless (see "
                              "requirements-survey.txt). The colour-region method works without it.") from exc
        prm["method"] = GRABCUT
        prm["gc_iterations"] = int((params or {}).get("gc_iterations", GRABCUT_ITERATIONS))
    c0, r0, c1, r1 = _box(info, box)
    seeds = [((c0 + c1) / 2.0, (r0 + r1) / 2.0)] if not seeds else [(float(x), float(y)) for x, y in seeds]
    exclude = [(float(x), float(y)) for x, y in (exclude or [])]
    for x, y in seeds + exclude:
        if not (c0 <= x < c1 and r0 <= y < r1):
            raise AssistError("Include and exclude points must lie inside the box.")
    rgb, alpha, patch, source, bad_rows = read_patch(info, pyramid, (c0, r0, c1, r1), int(prm["max_side"]))
    sx, sy = patch.scale
    h, w = alpha.shape
    tol, wl = float(prm["tolerance"]), float(prm["lightness_weight"])
    min_region = int(prm["min_region_px"]) if prm["min_region_px"] else max(64, int(round(0.0004 * h * w)))
    notes = []
    valid = alpha >= 128
    if bad_rows:
        notes.append(f"{len(bad_rows)} image row(s) could not be read here (from row {bad_rows[0]:,}); they are treated "
                     "as transparent.")
    raw = to_lab(rgb)
    lab = np.stack([c for c in _smooth(raw)]) if prm["smooth"] else raw
    seed_px = [patch.from_source_pixel(x, y) for x, y in seeds]
    excl_px = [patch.from_source_pixel(x, y) for x, y in exclude]
    # images without any mask: flat pure white/black areas are fill; thin saturated red lines are annotations
    fill = np.zeros((h, w), bool)
    ann = np.zeros((h, w), bool)
    if info.mask_kind == "none":
        flat = (rgb >= 253).all(axis=0) | (rgb <= 2).all(axis=0)
        if flat.any():
            big = RF.sieve(flat.astype(np.uint8), size=FILL_MIN_PX, connectivity=8).astype(bool)
            fill = big & flat
        for px, py in seed_px:
            ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
            if fill[iy, ix]:
                raise AssistError("The click is on a large flat pure white/black area, which looks like fill around or "
                                  "inside the photo, not image. If it is real material, draw it with the Polygon tool.")
        valid &= ~fill
        # red by hue (a* clearly above b*), strong enough to survive averaging into the sand at reduced scales
        red = (raw[1] > 25) & (raw[1] > raw[2] + 10) & valid
        ann = red & ~_shift_or(_erode(red, 2), 2)          # thin only: wider red areas are real ground (roofs, soil)
    ok = valid & ~ann
    cols, px_seeds = [], []
    for px, py in seed_px:
        col, at = _seed_colour(raw, ok, px, py, "include", tol, wl)
        cols.append(col)
        px_seeds.append(at)
    dist = np.min([_dist(lab, c, wl) for c in cols], axis=0)
    raw_dist = np.min([_dist(raw, c, wl) for c in cols], axis=0)
    ndist = nraw = np.full((h, w), np.inf, np.float32)
    ncols, unseparable = [], []
    for (x, y), (px, py) in zip(exclude, excl_px):
        col, _at = _seed_colour(raw, ok, px, py, "exclude", tol, wl)
        close = min(float(np.sqrt(((wl * (col - c)[0]) ** 2) + ((col - c)[1:] ** 2).sum())) for c in cols)
        if close < 0.5 * tol:                   # nearly the object's colour: cut connections there, not a colour
            unseparable.append(((x, y), close))
        else:
            ncols.append(col)
            ndist = np.minimum(ndist, _dist(lab, col, wl))
            nraw = np.minimum(nraw, _dist(raw, col, wl))
    # an edge barrier: the strongest colour-channel gradient of the SMOOTHED image (texture is damped, so bunds, kerbs
    # and field edges stand out against the median); only a pixel whose own full colour, brightness included, nearly
    # matches an include colour may sit on it (keeps sharp outlines exact without letting a dark bund through)
    sm = _smooth(rgb)
    grad = np.zeros((h, w), np.float32)
    for ch in sm:
        gx = np.zeros_like(ch)
        gy = np.zeros_like(ch)
        gx[:, 1:-1] = ch[:, 2:] - ch[:, :-2]
        gy[1:-1] = ch[2:] - ch[:-2]
        grad = np.maximum(grad, np.hypot(gx, gy))
    med = float(np.median(grad[valid])) if valid.any() else 0.0
    barrier = grad > float(prm["edge_k"]) * max(med, 4.0)       # at least a step of 12 in smoothed RGB
    exact = np.min([_dist(raw, c, 1.0) for c in cols], axis=0) <= max(1.0, 0.15 * tol)
    # a pixel qualifies by its smoothed colour (robust to noise) or by its own colour (exact at sharp edges); the
    # exclusion is always judged on its own colour
    by_raw = (raw_dist <= tol) & (raw_dist < nraw)
    by_smooth = (dist <= tol) & (dist < ndist) & (raw_dist < nraw)
    similar = (by_raw | by_smooth) & valid & ~ann & (~barrier | exact)
    bridged = 0
    gap_rows = np.zeros((h, w), bool)                       # unreadable rows: bridged like painted lines
    for b in bad_rows:
        y = int((b - patch.row_off) / sy)
        if 0 <= y < h:
            gap_rows[y] = True
    gaps = ann | gap_rows
    if gaps.any():                                          # a thin line crossing the same ground does not cut it
        zone = _shift_or(gaps, 2) & (valid | gap_rows) & ~similar
        both = np.zeros((h, w), bool)
        k = 5
        for dy, dx in ((0, k), (k, 0), (k, k), (k, -k)):
            a = np.zeros((h, w), bool)
            b = np.zeros((h, w), bool)
            a[max(0, dy):h, max(0, dx):w + min(0, dx)] = similar[:h - max(0, dy), max(0, -dx):w - max(0, dx)]
            b[:h - max(0, dy), max(0, -dx):w - max(0, dx)] = similar[max(0, dy):h, max(0, dx):w + min(0, dx)]
            both |= a & b
        bridge = zone & both
        bridged = int(bridge.sum())
        similar |= bridge
        valid = valid | (bridge & gap_rows)                 # an unreadable row inside the object belongs to it
    for px, py in excl_px:                                  # the clicked exclude pixels never belong
        ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
        similar[max(0, iy - 1):iy + 2, max(0, ix - 1):ix + 2] = False
    mask = similar.astype(np.uint8)
    if min_region > 1:
        mask = RF.sieve(mask, size=min_region, connectivity=4)
    mask = mask.astype(bool) & valid
    px_seeds = [_snap(mask, px, py) for px, py in px_seeds]
    comp = _component(mask, [(px + 0.5, py + 0.5) for px, py in px_seeds[:1]])
    if method == GRABCUT and comp.sum() < max(4 * min_region, GRABCUT_MIN_START * int(valid.sum())):
        # a speck is too little for GrabCut's colour model: start from the colours within 2 × the similarity that are
        # connected to the click (still refined, and still bounded by transparency and exclude points)
        wide = (dist <= 2 * tol) & (raw_dist < nraw) & valid & ~ann
        wide = _component(wide, [(px + 0.5, py + 0.5) for px, py in px_seeds[:1]])
        comp = comp | wide
    if not comp.any():
        raise AssistError("Nothing similar enough was found around the click. Raise the similarity, click on a more "
                          "typical spot of the object, or add include points.")
    # other include points add their colours; their pixels count only when connected to the first point's region
    left_out = sum(1 for px, py in px_seeds[1:] if not comp[int(py), int(px)])
    comp, cut = _cut_necks(comp, px_seeds, excl_px)
    if prm["smooth"]:                                       # give back the one-pixel rim the smoothing blurred
        rim = _shift_or(comp, 1) & ~comp & (raw_dist <= tol) & (raw_dist < nraw) & valid & ~ann
        for px, py in excl_px:
            ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
            rim[max(0, iy - 1):iy + 2, max(0, ix - 1):ix + 2] = False
        comp |= rim
    gc = None
    if method == GRABCUT:
        start = comp
        comp = _grabcut(rgb, valid, comp, px_seeds, excl_px, ann | gap_rows, prm["gc_iterations"])
        if min_region > 1:
            comp = RF.sieve(comp.astype(np.uint8), size=min_region, connectivity=4).astype(bool) & valid
        px_seeds = [_snap(comp, px, py) for px, py in px_seeds]
        comp = _component(comp, [(px_seeds[0][0] + 0.5, px_seeds[0][1] + 0.5)])
        comp, cut2 = _cut_necks(comp, px_seeds, excl_px)   # GrabCut can regrow through a neck the cut had closed
        cut = max(cut or 0, cut2 or 0) or None
        if not comp.any():
            raise AssistError("GrabCut found no object around the click. Try the colour-region method, click on a "
                              "more typical spot, or draw a tighter box.")
        left_out = sum(1 for px, py in px_seeds[1:] if not comp[int(py), int(px)])
        gc = {"start_px": int(start.sum()), "added_px": int((comp & ~start).sum()),
              "removed_px": int((start & ~comp).sum()), "iterations": prm["gc_iterations"]}
        notes.append(f"GrabCut refined the colour region: +{gc['added_px']:,} / −{gc['removed_px']:,} working pixels.")
    T = Affine(sx, 0, patch.col_off, 0, sy, patch.row_off)
    seed_pts = [Point(x, y) for x, y in seeds]
    geom = None
    for g, v in RF.shapes(comp.astype(np.uint8), mask=comp, connectivity=4, transform=T):
        if v == 1:
            poly = shape(g)
            geom = poly if geom is None else geom.union(poly)
    if geom is None or geom.is_empty:
        raise AssistError("Nothing similar enough was found around the click.")
    if geom.geom_type != "Polygon":                         # one part: the one holding the first include point
        parts = [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon"]
        geom = next((g for g in parts if g.covers(seed_pts[0])), max(parts, key=lambda g: g.area))
        left_out = max(left_out, sum(1 for pt in seed_pts[1:] if not geom.covers(pt)))
    hole_min = max(float(prm["min_hole_pct"]) / 100.0 * Polygon(geom.exterior).area, min_region * sx * sy)
    kept = [r for r in geom.interiors if Polygon(r).area >= hole_min]
    dropped = len(geom.interiors) - len(kept)
    geom = Polygon(geom.exterior, kept)
    simp = geom.simplify(float(prm["simplify_px"]) * max(sx, sy), preserve_topology=True)
    if simp.is_valid and not simp.is_empty and simp.geom_type == "Polygon":
        geom = simp
    geom = P.orient(geom, 1.0)
    outer = [[x, y] for x, y in list(geom.exterior.coords)[:-1]]
    holes = [[[x, y] for x, y in list(r.coords)[:-1]] for r in geom.interiors]
    # quality figures for the reviewer (not a confidence in what the object is)
    bw, bh = c1 - c0, r1 - r0
    frame = shape({"type": "Polygon", "coordinates": [[(c0, r0), (c1, r0), (c1, r1), (c0, r1), (c0, r0)]]})
    edge = geom.exterior.intersection(frame.exterior.buffer(0.75 * max(sx, sy)))
    edge_pct = 100.0 * edge.length / max(geom.exterior.length, 1e-9)
    region = RF.rasterize([(geom, 1)], out_shape=(h, w), transform=T, fill=0, dtype="uint8").astype(bool) & valid
    region_d = dist[region]
    vertices = len(outer) + sum(len(r) for r in holes)
    fill_pct = round(100.0 * float(fill.mean()), 1)
    metrics = {"area_px": round(geom.area, 2), "holes": len(holes), "holes_dropped": dropped, "vertices": vertices,
               "touches_box_edge_pct": round(edge_pct, 1), "box_fill_pct": round(100.0 * geom.area / (bw * bh), 1),
               "median_colour_distance": round(float(np.median(region_d)), 2) if region_d.size else None,
               "working_scale": [round(sx, 4), round(sy, 4)], "pixels_from": source,
               "seed_colours_lab": [[round(float(v), 1) for v in c] for c in cols],
               "exclude_colours_lab": [[round(float(v), 1) for v in c] for c in ncols],
               "min_region_px": min_region, "unreadable_rows": len(bad_rows), "fill_pct_of_box": fill_pct,
               "painted_pixels_bridged": bridged, "neck_cut_px": cut}
    if gc is not None:
        metrics["grabcut"] = gc
    if edge_pct > 10:
        notes.append(f"{edge_pct:.0f} % of the outline runs along the box edge: the region probably continues beyond "
                     "the box (draw a larger box) or the similarity is too high.")
    if max(sx, sy) > 1:
        notes.append(f"Made at 1:{max(sx, sy):g}: the outline is only as precise as {max(sx, sy):g} image pixels.")
    if metrics["box_fill_pct"] < 1 and edge_pct < 5:
        notes.append("The region is tiny: the click may be on a small speck. Click a more typical spot, add include "
                     "points, or raise the similarity.")
    if dropped:
        notes.append(f"{dropped} small hole(s) under {float(prm['min_hole_pct']):g} % of the outline were filled.")
    if vertices > 2000:
        notes.append(f"{vertices:,} vertices: hard to edit. Consider a smaller similarity or a tighter box.")
    if fill_pct >= 1:
        notes.append(f"{fill_pct:g} % of the box is flat pure white/black fill; it was treated as not image.")
    if gap_rows.any() and bridged:
        notes.append("The outline crosses the unreadable row(s); they are treated as the ground on both sides.")
    if bridged and ann.any() and region[_shift_or(ann, 1)].any():
        notes.append("The outline crosses a painted (red) line drawn on the image; the line was treated as the ground "
                     "under it. A painted line is not a surveyed boundary.")
    for (x, y), close in unseparable:
        notes.append(f"The exclude point at ({x:.0f}, {y:.0f}) has nearly the object's colour (within {close:.1f}): it "
                     "only cuts narrow connections there, it does not remove a colour.")
    for (x, y), (px, py) in zip(exclude, excl_px):
        if all((x, y) != u for u, _c in unseparable):
            cx, cy = patch.to_source_pixel(int(px) + 0.5, int(py) + 0.5)      # the exclude PIXEL's centre
            if geom.contains(Point(cx, cy)):
                notes.append(f"The exclude point at ({x:.0f}, {y:.0f}) is still inside the outline.")
    if cut:
        notes.append(f"A narrow connection (up to {cut} working px) to the excluded part was cut.")
    if left_out:
        notes.append(f"{left_out} include point(s) are in a separate part that is not joined to the first one: a "
                     "proposal has one part. Make a separate proposal for it.")
    metrics["notes"] = notes
    prompt = {"box": [c0, r0, c1, r1], "seeds": [[x, y] for x, y in seeds], "exclude": [[x, y] for x, y in exclude]}
    return {"method": method, "method_version": METHOD_VERSIONS[method], "params": prm, "prompt": prompt,
            "patch": patch.to_dict(), "source_fingerprint": info.fingerprint, "outer": outer, "holes": holes,
            "metrics": metrics, "key": key_of(info, prm, (c0, r0, c1, r1), seeds, exclude)}
