"""Click/box-assisted outline proposals (milestone M2, first step). Weight-free and deterministic.

The reviewer drags a box around something (or clicks inside it). The box is read at a bounded working scale (at most
`max_side` pixels a side) from the original, a stored overview or the display overviews, and the crop/resize is
recorded as a survey.geo.Patch. Pixels whose colour is close to the seed's (the box centre or the clicked point) and
that are connected to it form the mask; transparent pixels (alpha/no-data/mask) never belong to it. Specks smaller
than `min_region_px` working pixels are removed (rasterio sieve), which also closes holes of that size; larger holes
are kept. The mask is vectorised with the patch transform straight to SOURCE pixel coordinates (no mask resampling)
and simplified by at most half a working pixel.

A proposal is a candidate shape, not a diagnosis: colour similarity says nothing about what the material is. It is
stored with its method, version, parameters, prompt, patch record, source identity and quality figures, and becomes a
feature only when the reviewer accepts it (as a draft, still to be named, categorised and accepted for export).

Model backends (compact segmentation models) are a later M2 step: they will produce the same record through the same
`propose` contract, with their weight hashes in `method_version`.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from survey.geo import Patch
from survey.raster import READ_ENV, SurveyError

METHOD = "colour-region"
METHOD_VERSION = "1"
DEFAULTS = {"tolerance": 22.0, "max_side": 768, "min_region_px": 12, "smooth": True}
MAX_DIRECT_PX = 64_000_000          # without any overview, a reduced read of the original may not exceed this area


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
    """(rgb (3, h, w), alpha (h, w), Patch, source text) of `box` (source pixels) read at a working scale with at most
    max_side pixels a side. Bounded: the finest overview that is coarse enough is used; without overviews a reduced
    read of the original is refused above MAX_DIRECT_PX."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import Window
    from survey.pixels import Stretch, read_rgba
    from survey.raster import open_read, thread_opts
    from survey.tiles import _LevelInfo
    c0, r0, c1, r1 = _box(info, box)
    w, h = c1 - c0, r1 - r0
    f = 1
    while math.ceil(w / f) > max_side or math.ceil(h / f) > max_side:
        f *= 2
    out_w, out_h = math.ceil(w / f), math.ceil(h / f)
    with rasterio.Env(GDAL_CACHEMAX=256 * 2 ** 20, **READ_ENV):
        level = pyramid.level_for(f) if (pyramid is not None and f > 1 and not info.stored_overviews) else None
        if level is not None:
            lf = level["factor"]
            with open_read(pyramid.path(level)) as ds:
                rgb, a = read_rgba(ds, _LevelInfo, Window(c0 / lf, r0 / lf, w / lf, h / lf), out_shape=(out_h, out_w),
                                   resampling=Resampling.average)
            source = f"display overview ×{lf}"
        else:
            if f > 1 and not info.stored_overviews and w * h > MAX_DIRECT_PX:
                raise AssistError("This box is too large to read without display overviews. Build them (Survey image "
                                  "step) or draw a smaller box.")
            with open_read(info.path, **thread_opts(info, 1)) as ds:
                st = Stretch.for_dataset(ds, info)
                rgb, a = read_rgba(ds, info, Window(c0, r0, w, h), out_shape=(out_h, out_w),
                                   resampling=Resampling.nearest if f == 1 else Resampling.average, stretch=st)
            source = "original, native pixels" if f == 1 else ("overview stored in the file" if info.stored_overviews
                                                                  else f"original reduced ×{f}")
    patch = Patch(info.fingerprint, c0, r0, w, h, out_w, out_h, halo=0,
                  resampling="nearest" if f == 1 else "average", level_factor=f)
    return rgb, a, patch, source


def _smooth(img):
    """3 × 3 box mean of each band (edge pixels use the pixels available)."""
    out = np.empty_like(img, dtype=np.float32)
    for i in range(img.shape[0]):
        b = np.pad(img[i].astype(np.float32), 1, mode="edge")
        c = b.cumsum(0).cumsum(1)
        c = np.pad(c, ((1, 0), (1, 0)))
        out[i] = (c[3:, 3:] - c[:-3, 3:] - c[3:, :-3] + c[:-3, :-3]) / 9.0
    return out


def key_of(info, params, box, seeds, exclude=()):
    """Identity of a proposal request: same method, version, parameters, image and prompt (box, include and exclude
    points) → same key."""
    rec = {"m": METHOD, "v": METHOD_VERSION, "p": params, "src": info.fingerprint,
           "box": [round(v) for v in box], "seeds": [[round(x), round(y)] for x, y in seeds]}
    if exclude:
        rec["exclude"] = [[round(x), round(y)] for x, y in exclude]
    return hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest()


def _colours(raw, img, valid, patch, pts, what):
    """(distance to the nearest of the points' colours in the smoothed image, the same in the raw image, the colours)
    for `pts` (source pixels). Each point's colour is the median of the 5 × 5 raw pixels around it."""
    h, w = valid.shape
    dist = np.full((h, w), np.inf, np.float32)
    raw_dist = np.full((h, w), np.inf, np.float32)
    cols = []
    for x, y in pts:
        px, py = patch.from_source_pixel(x, y)
        ix, iy = min(w - 1, max(0, int(px))), min(h - 1, max(0, int(py)))
        win = (slice(max(0, iy - 2), iy + 3), slice(max(0, ix - 2), ix + 3))
        ok = valid[win]
        if not ok.any():
            raise AssistError(f"The {what} point is on a transparent (no-data) part of the image.")
        col = np.array([np.median(raw[i][win][ok]) for i in range(3)], np.float32)
        cols.append(col)
        dist = np.minimum(dist, np.sqrt(((img - col[:, None, None]) ** 2).sum(axis=0)))
        raw_dist = np.minimum(raw_dist, np.sqrt(((raw - col[:, None, None]) ** 2).sum(axis=0)))
    return dist, raw_dist, cols


def propose(info, pyramid, box, seeds=None, params=None, exclude=None):
    """A proposal record for `box` (source pixels x0, y0, x1, y1) grown from `seeds` — the include points (source
    pixels; default the box centre) — and kept away from the colours at `exclude` points: a pixel belongs only when
    its colour is within the tolerance of an include colour AND closer to that than to every exclude colour. Raises
    AssistError when nothing usable is found."""
    import rasterio.features as RF
    from affine import Affine
    from shapely.geometry import Point, shape
    from shapely.geometry import polygon as P
    prm = dict(DEFAULTS)
    prm.update({k: v for k, v in (params or {}).items() if k in DEFAULTS})
    c0, r0, c1, r1 = _box(info, box)
    seeds = [((c0 + c1) / 2.0, (r0 + r1) / 2.0)] if not seeds else [(float(x), float(y)) for x, y in seeds]
    exclude = [(float(x), float(y)) for x, y in (exclude or [])]
    for x, y in seeds + exclude:
        if not (c0 <= x < c1 and r0 <= y < r1):
            raise AssistError("Include and exclude points must lie inside the box.")
    rgb, alpha, patch, source = read_patch(info, pyramid, (c0, r0, c1, r1), int(prm["max_side"]))
    sx, sy = patch.scale
    raw = rgb.astype(np.float32)
    img = _smooth(rgb) if prm["smooth"] else raw
    valid = alpha >= 128
    h, w = valid.shape
    dist, raw_dist, cols = _colours(raw, img, valid, patch, seeds, "include")
    ref = [c.tolist() for c in cols]
    tol = float(prm["tolerance"])
    ndist = nraw = np.full((h, w), np.inf, np.float32)
    ncols, unseparable = [], []
    for x, y in exclude:                              # an exclude colour too close to an include colour cannot help
        _d, _r, (col,) = _colours(raw, img, valid, patch, [(x, y)], "exclude")
        close = min(float(np.sqrt(((col - c) ** 2).sum())) for c in cols)
        if close <= tol / 2:
            unseparable.append(((x, y), close))
        else:
            ncols.append(col)
            ndist, nraw = np.minimum(ndist, _d), np.minimum(nraw, _r)
    # exclusion is judged on the smoothed AND the pixel's own colour, so smoothing cannot pull an excluded pixel back in
    similar = (dist <= tol) & (dist < ndist) & (raw_dist < nraw) & valid
    if prm["smooth"]:
        # smoothing blurs a sharp edge by one pixel: give back the edge pixels whose own colour matches
        near = similar.copy()                   # one pixel in all 8 directions (corners included)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy or dx:
                    near[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)] |= \
                        similar[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
        similar |= near & (raw_dist <= tol) & (raw_dist < nraw) & valid
    mask = similar.astype(np.uint8)
    if int(prm["min_region_px"]) > 1:
        mask = RF.sieve(mask, size=int(prm["min_region_px"]), connectivity=4)
    mask = mask & valid.astype(np.uint8)              # the sieve must not turn transparent pixels into the object
    T = Affine(sx, 0, patch.col_off, 0, sy, patch.row_off)
    seed_pts = [Point(x, y) for x, y in seeds]
    geom = None
    for g, v in RF.shapes(mask, mask=mask.astype(bool), connectivity=4, transform=T):
        if v != 1:
            continue
        poly = shape(g)
        if any(poly.covers(pt) for pt in seed_pts):
            geom = poly if geom is None else geom.union(poly)
    if geom is None or geom.is_empty:
        raise AssistError("Nothing similar enough was found around the seed. Increase the similarity tolerance or click "
                          "on a more uniform part of the object.")
    simp = geom.simplify(0.5 * max(sx, sy), preserve_topology=True)
    if simp.is_valid and not simp.is_empty:
        geom = simp
    left_out = 0
    if geom.geom_type != "Polygon":                   # one part only: the one holding the (first) include point
        parts = [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon"]
        geom = next((g for g in parts if g.covers(seed_pts[0])), max(parts, key=lambda g: g.area))
        left_out = sum(1 for pt in seed_pts if not geom.covers(pt))
    geom = P.orient(geom, 1.0)
    outer = [[x, y] for x, y in list(geom.exterior.coords)[:-1]]
    holes = [[[x, y] for x, y in list(r.coords)[:-1]] for r in geom.interiors]
    # quality figures for the reviewer (not a confidence in what the object is)
    bw, bh = c1 - c0, r1 - r0
    edge = geom.exterior.intersection(
        shape({"type": "Polygon", "coordinates": [[(c0, r0), (c1, r0), (c1, r1), (c0, r1), (c0, r0)]]}).exterior.buffer(
            0.75 * max(sx, sy)))
    edge_pct = 100.0 * edge.length / max(geom.exterior.length, 1e-9)
    region = RF.rasterize([(geom, 1)], out_shape=(h, w), transform=T, fill=0, dtype="uint8").astype(bool) & valid
    region_d = dist[region]
    metrics = {"area_px": round(geom.area, 2), "holes": len(holes), "vertices": len(outer) + sum(len(r) for r in holes),
               "touches_box_edge_pct": round(edge_pct, 1), "box_fill_pct": round(100.0 * geom.area / (bw * bh), 1),
               "median_colour_distance": round(float(np.median(region_d)), 2) if region_d.size else None,
               "working_scale": [round(sx, 4), round(sy, 4)], "pixels_from": source, "seed_colours": ref,
               "exclude_colours": [c.tolist() for c in ncols]}
    notes = []
    for (x, y), close in unseparable:
        notes.append(f"The exclude point at ({x:.0f}, {y:.0f}) was not used: its colour is within {close:.0f} of an include "
                     "colour, so colour alone cannot separate it. Draw a tighter box or edit the shape.")
    for x, y in exclude:
        if geom.covers(Point(x, y)) and all((x, y) != u for u, _c in unseparable):
            notes.append(f"The exclude point at ({x:.0f}, {y:.0f}) is still inside the outline.")
    if left_out:
        notes.append(f"{left_out} include point(s) are in a separate part that is not joined to the first one: a "
                     "proposal has one part. Make a separate proposal for it.")
    if edge_pct > 10:
        notes.append(f"{edge_pct:.0f} % of the outline runs along the box edge: the region probably continues beyond "
                     "the box (draw a larger box) or the tolerance is too high.")
    if max(sx, sy) > 1:
        notes.append(f"Made at 1:{max(sx, sy):g}: the outline is only as precise as {max(sx, sy):g} image pixels.")
    metrics["notes"] = notes
    prompt = {"box": [c0, r0, c1, r1], "seeds": [[x, y] for x, y in seeds], "exclude": [[x, y] for x, y in exclude]}
    return {"method": METHOD, "method_version": METHOD_VERSION, "params": prm, "prompt": prompt,
            "patch": patch.to_dict(), "source_fingerprint": info.fingerprint, "outer": outer, "holes": holes,
            "metrics": metrics, "key": key_of(info, prm, (c0, r0, c1, r1), seeds, exclude)}
