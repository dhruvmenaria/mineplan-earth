"""Small synthetic survey images for the survey tests. Every colour encodes its own position: red = column % 256,
green = row % 256, blue = (column // 256 + 3 · row // 256) % 256, so a read can be checked pixel by pixel. No real
survey data is committed."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

UTM43 = "EPSG:32643"
ORIGIN = (500000.0, 2700000.0)
PIXEL = 0.05


def pattern(width, height, col0=0, row0=0):
    cols = np.arange(col0, col0 + width)[None, :]
    rows = np.arange(row0, row0 + height)[:, None]
    r = np.broadcast_to(cols % 256, (height, width))
    g = np.broadcast_to(rows % 256, (height, width))
    b = (cols // 256 + 3 * (rows // 256)) % 256
    return np.stack([r, g, np.broadcast_to(b, (height, width))]).astype(np.uint8)


def alpha_mask(width, height, transparent_cols=0):
    a = np.full((height, width), 255, np.uint8)
    if transparent_cols:
        a[:, :transparent_cols] = 0
    return a


def geotiff(path, width=1000, height=700, crs=UTM43, transform=None, striped=True, overviews=None, alpha=True,
            transparent_cols=0, nodata=None, compress="lzw", dtype="uint8", count=None):
    """A GeoTIFF (striped one row per strip by default, like a Pix4D export) with the position pattern."""
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.enums import Resampling
    t = transform if transform is not None else from_origin(ORIGIN[0], ORIGIN[1], PIXEL, PIXEL)
    rgb = pattern(width, height)
    prof = dict(driver="GTiff", width=width, height=height, dtype=dtype, compress=compress)
    if crs:
        prof["crs"] = crs
    if t is not False:
        prof["transform"] = t
    if striped:
        prof.update(tiled=False, blockysize=1)
    else:
        prof.update(tiled=True, blockxsize=256, blockysize=256)
    if nodata is not None:
        data = rgb[:1].astype(dtype)
        data[0, :, :max(1, transparent_cols)] = nodata
        prof.update(count=1, nodata=nodata)
    elif alpha:
        data = np.concatenate([rgb, alpha_mask(width, height, transparent_cols)[None]]).astype(dtype)
        prof.update(count=4, photometric="RGB")
    else:
        data = rgb.astype(dtype)
        prof.update(count=3, photometric="RGB")
    if dtype == "uint16":
        data = data.astype(np.uint16) * 200
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path, "w", **prof, **({"alpha": "YES"} if (alpha and nodata is None) else {})) as ds:
            ds.write(data)
            if alpha and nodata is None:
                from rasterio.enums import ColorInterp
                ds.colorinterp = [ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha]
            if overviews:
                ds.build_overviews(overviews, Resampling.average)
    return Path(path)


def jpeg(path, width=900, height=600, world=None):
    """A JPEG without georeferencing (optionally with a world file text written beside it)."""
    from PIL import Image
    rgb = pattern(width, height)
    Image.fromarray(np.moveaxis(rgb, 0, -1), "RGB").save(path, quality=95)
    if world is not None:
        Path(path).with_suffix(".jgw").write_text(world, encoding="ascii")
    return Path(path)


def corrupt_strip(path, row):
    """Overwrite the middle of the compressed strip of `row` with garbage (an unreadable strip, as in a damaged
    file). Returns (offset, size)."""
    import rasterio
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path) as ds:
            off = int(ds.get_tag_item(f"BLOCK_OFFSET_0_{row}", "TIFF", bidx=1))
            size = int(ds.get_tag_item(f"BLOCK_SIZE_0_{row}", "TIFF", bidx=1))
    with open(path, "r+b") as fh:
        fh.seek(off + 2)
        fh.write(bytes([0xFF, 0xFE, 0x00, 0x13] * max(1, (size - 4) // 4))[: max(1, size - 4)])
    return off, size


def folder_state(folder):
    """{name: (size, mtime_ns)} of a folder, to prove nothing was written beside an original."""
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in Path(folder).iterdir()}


def release(path):
    """True when the file can be renamed (on Windows: no open handle remains)."""
    p = Path(path)
    q = p.with_name(p.name + ".moved")
    try:
        os.replace(p, q)
        os.replace(q, p)
        return True
    except OSError:
        return False


RED, GREY = (200, 40, 40), (120, 120, 120)


def scene(path, width=800, height=600, sq=(300, 200, 500, 400), hole=(375, 275, 425, 325), clear=(500, 200, 560, 400),
          noise=0):
    """RGBA GeoTIFF: grey background, red square `sq` with a grey `hole`, and a transparent strip `clear` that has the
    same red colour (only the alpha says it is not image). Boxes are (x0, y0, x1, y1) in pixels."""
    import rasterio
    from rasterio.transform import from_origin
    rgb = np.empty((3, height, width), np.uint8)
    rgb[:] = np.array(GREY, np.uint8)[:, None, None]
    for box, col in ((sq, RED), (hole, GREY), (clear, RED)):
        x0, y0, x1, y1 = box
        rgb[:, y0:y1, x0:x1] = np.array(col, np.uint8)[:, None, None]
    if noise:
        rng = np.random.default_rng(1)
        rgb = np.clip(rgb.astype(int) + rng.integers(-noise, noise + 1, rgb.shape), 0, 255).astype(np.uint8)
    a = np.full((height, width), 255, np.uint8)
    x0, y0, x1, y1 = clear
    a[y0:y1, x0:x1] = 0
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):
        with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=4, dtype="uint8",
                           crs="EPSG:32643", transform=from_origin(500000, 2700000, 0.05, 0.05), photometric="RGB",
                           alpha="YES", tiled=True, blockxsize=256, blockysize=256, compress="deflate") as ds:
            ds.write(np.concatenate([rgb, a[None]]))
    return Path(path)
