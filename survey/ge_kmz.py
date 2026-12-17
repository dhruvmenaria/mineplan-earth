"""The survey image as a Google Earth KMZ: a tiled, zoom-dependent image layer, with the accepted features on top.

A super-overlay: a pyramid of 512 × 512 image tiles, from one tile holding the whole image down to the chosen
detail. Each tile is a GroundOverlay placed by its four corners (gx:LatLonQuad) computed through the project's
positioning — the image is not re-warped, so a UTM image keeps its pixels and every tile lands where the positioning
puts it (between its corners Google Earth interpolates linearly; over one tile the difference from the exact
projection is far below the tile's pixel size). Each tile has a Region, so Google Earth loads only the tiles in view
at a useful resolution; children are linked with NetworkLinks inside the KMZ. Every file sits at the archive's root
(t<level>_<column>_<row>.kml / .jpg / .png), so a relative link means the same whether a viewer resolves it from the
archive root or from the linking file.

Detail is a budget of pixels at the finest level (the finest power-of-two reduction of the image that fits it);
full resolution is possible but large. Tiles are read only through bounded reads — the original at full resolution
or reduced by at most 2, overviews stored in the file (or its fast copy), or the display overviews — and the export
refuses before writing anything if a level would need the whole original decoded (build display overviews or a fast
copy first). Tiles that are fully transparent are left out; tiles with transparency are PNG, the others JPEG.

The KMZ is written under a temporary name and READ BACK: every link resolves to a file inside it, every tile image
opens with the size its overlay implies, and sample tile corners equal the positioning's — only then is it renamed.
It is a picture for looking at, not survey data: positions are as good as the image's positioning.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

import numpy as np

from survey import SURVEY_VERSION
from survey.raster import READ_ENV, SurveyError

TS = 512
DETAILS = {"overview": 16_000_000, "standard": 64_000_000, "high": 256_000_000, "full": None}
JPEG_QUALITY = 82
EST_BYTES_PER_PX = 0.22
KML = "http://www.opengis.net/kml/2.2"
GX = "http://www.google.com/kml/ext/2.2"


def levels(width, height, detail="standard"):
    """Reduction factors from the top (one tile) down to the finest allowed by the detail budget."""
    budget = DETAILS[detail]
    fmin = 1
    if budget:
        while (width / fmin) * (height / fmin) > budget:
            fmin *= 2
    out, f = [], fmin
    while True:
        out.append(f)
        if max(math.ceil(width / f), math.ceil(height / f)) <= TS:
            break
        f *= 2
    return list(reversed(out))                 # coarse → fine


def plan(info, pyramid, detail="standard"):
    """{'levels', 'tiles', 'finest_factor', 'pixels', 'bytes_estimate', 'sources', 'refused'} without reading pixels.
    `refused` names the levels that would need the whole original decoded."""
    from survey.tiles import plan_for
    fs = levels(info.width, info.height, detail)
    tiles = sum(math.ceil(info.width / (f * TS)) * math.ceil(info.height / (f * TS)) for f in fs)
    px = sum(math.ceil(info.width / f) * math.ceil(info.height / f) for f in fs)
    sources, refused = {}, []
    for f in fs:
        how, arg = plan_for(info, pyramid, -int(round(math.log2(f))))
        sources[f] = how if how != "level" else f"display overview ×{arg['factor']}"
        if how == "needs-overviews":
            refused.append(f)
    return {"levels": fs, "tiles": tiles, "finest_factor": fs[-1], "pixels": px,
            "bytes_estimate": int(px * EST_BYTES_PER_PX), "sources": sources, "refused": refused}


class _Reader:
    """Bounded reads of a window of the image at reduction f (one handle per source, closed by close())."""

    def __init__(self, info, pyramid):
        from survey.pixels import Stretch
        from survey.raster import open_read, thread_opts
        self.info, self.pyramid = info, pyramid
        self.ds = open_read(info.path, **thread_opts(info, 1))
        self.stretch = Stretch.for_dataset(self.ds, info)
        self.levels = {}
        self.bad = 0

    def close(self):
        for d in [self.ds, *self.levels.values()]:
            try:
                d.close()
            except Exception:
                pass

    def read(self, f, c0, r0, c1, r1, out_w, out_h):
        from rasterio.enums import Resampling
        from rasterio.windows import Window
        from survey.pixels import read_rgba, read_rows_tolerant
        from survey.raster import open_read
        from survey.tiles import _LevelInfo, plan_for
        how, arg = plan_for(self.info, self.pyramid, -int(round(math.log2(f))))
        if how == "level":
            lf = arg["factor"]
            d = self.levels.get(lf)
            if d is None:
                d = self.levels[lf] = open_read(self.pyramid.path(arg))
            return read_rgba(d, _LevelInfo, Window(c0 / lf, r0 / lf, (c1 - c0) / lf, (r1 - r0) / lf),
                             out_shape=(out_h, out_w), resampling=Resampling.average)
        if how == "native":
            rgb, a, bad, _r = read_rows_tolerant(self.ds, self.info, c0, r0, c1 - c0, r1 - r0, stretch=self.stretch)
            self.bad += len(bad)
            return rgb, a
        if how in ("stored", "direct"):
            try:
                return read_rgba(self.ds, self.info, Window(c0, r0, c1 - c0, r1 - r0), out_shape=(out_h, out_w),
                                 resampling=Resampling.average, stretch=self.stretch)
            except Exception:                     # an unreadable part: this tile is left transparent, counted
                self.bad += 1
                return np.zeros((3, out_h, out_w), np.uint8), np.zeros((out_h, out_w), np.uint8)
        raise SurveyError("This level needs display overviews or a fast copy.")


def _encode(rgb, alpha):
    """(bytes, extension) of a tile: None when fully transparent; JPEG when opaque; PNG with alpha otherwise."""
    from PIL import Image
    if not alpha.any():
        return None, None
    img = Image.fromarray(np.ascontiguousarray(np.moveaxis(rgb, 0, -1)), "RGB")
    buf = io.BytesIO()
    if alpha.min() == 255:
        img.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
        return buf.getvalue(), "jpg"
    a = np.where(alpha >= 128, 255, 0).astype(np.uint8)
    Image.merge("RGBA", (*img.split(), Image.fromarray(a))).save(buf, "PNG", optimize=True)
    return buf.getvalue(), "png"


def _corners(g, c0, r0, c1, r1):
    """[(lon, lat)] lower-left, lower-right, upper-right, upper-left of a tile (image rows run downward)."""
    return [g.pixel_to_lonlat(c0, r1), g.pixel_to_lonlat(c1, r1), g.pixel_to_lonlat(c1, r0), g.pixel_to_lonlat(c0, r0)]


def _box(corners):
    lons = [c[0] for c in corners]
    lats = [c[1] for c in corners]
    return max(lats), min(lats), max(lons), min(lons)


def _region(nsew, min_lod, max_lod=-1):
    n, s, e, w = nsew
    return (f"<Region><LatLonAltBox><north>{n!r}</north><south>{s!r}</south><east>{e!r}</east><west>{w!r}</west>"
            f"</LatLonAltBox><Lod><minLodPixels>{min_lod}</minLodPixels><maxLodPixels>{max_lod}</maxLodPixels></Lod>"
            "</Region>")


def _xml(s):
    from survey.export import xml_text
    return xml_text(s)


def build(project, info, pyramid, georef, out_path, detail="standard", features=True, cancel=None, progress=None):
    """Write the image KMZ (and its report). Returns a result dict. Raises PositioningRequired (unpositioned) or
    SurveyError (needs overviews, no space, read-back failed)."""
    import rasterio
    from survey.export import _replace_atomic, _source_state, _with_suffix, build_kml
    if georef is None:
        from survey.geo import PositioningRequired
        raise PositioningRequired("The image is not positioned: Google Earth needs its position.")
    state, why = _source_state(project)
    pl = plan(info, pyramid, detail)
    if pl["refused"]:
        raise SurveyError(f"Levels reduced ×{', ×'.join(map(str, pl['refused']))} would need the whole original "
                          "decoded: build the display overviews (Survey image step) or make a fast copy first.")
    out = _with_suffix(out_path, ".kmz")
    out.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out.parent).free
    if free < pl["bytes_estimate"] * 2 + (256 << 20):
        raise SurveyError(f"Not enough free space in {out.parent}: about {pl['bytes_estimate'] / 2 ** 20:,.0f} MB "
                          f"estimated, {free / 2 ** 30:.1f} GB free.")
    tmp = out.with_name(f"partial-{os.getpid()}-{out.name}")
    W, H = info.width, info.height
    fs = pl["levels"]
    t0 = time.perf_counter()
    written, skipped, done_tiles = {}, 0, 0
    feats = project.features("accepted") if features else []
    ok = False
    try:
        with rasterio.Env(**READ_ENV), zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            rd = _Reader(info, pyramid)
            try:
                # images first, level by level (coarse → fine), rows in order (striped sources decode whole rows)
                for L, f in enumerate(fs):
                    nx, ny = math.ceil(W / (f * TS)), math.ceil(H / (f * TS))
                    for j in range(ny):
                        for i in range(nx):
                            if cancel is not None:
                                cancel()
                            c0, r0 = i * TS * f, j * TS * f
                            c1, r1 = min(W, c0 + TS * f), min(H, r0 + TS * f)
                            ow, oh = math.ceil((c1 - c0) / f), math.ceil((r1 - r0) / f)
                            rgb, a = rd.read(f, c0, r0, c1, r1, ow, oh)
                            data, ext = _encode(rgb, a)
                            done_tiles += 1
                            if progress is not None and done_tiles % 8 == 0:
                                progress(0.9 * done_tiles / pl["tiles"], f"Image KMZ: tile {done_tiles:,} of {pl['tiles']:,}")
                            if data is None:
                                skipped += 1
                                continue
                            name = f"t{L}_{i}_{j}.{ext}"
                            z.writestr(zipfile.ZipInfo(name, date_time=time.localtime()[:6]), data,
                                       compress_type=zipfile.ZIP_STORED)
                            written[(L, i, j)] = (name, (c0, r0, c1, r1), (ow, oh))
            finally:
                bad = rd.bad
                rd.close()
            # the tile documents: each tile's overlay, region and links to its (up to 4) children
            for (L, i, j), (img, (c0, r0, c1, r1), _sz) in written.items():
                cs = _corners(georef, c0, r0, c1, r1)
                kids = []
                if L + 1 < len(fs):
                    step = fs[L] // fs[L + 1]
                    for dj in range(step):
                        for di in range(step):
                            k = (L + 1, i * step + di, j * step + dj)
                            if k in written:
                                kc = written[k][1]
                                kids.append((k, _box(_corners(georef, *kc))))
                quad = " ".join(f"{lon!r},{lat!r}" for lon, lat in cs)
                links = "".join(
                    f"<NetworkLink><name>{k[1]}_{k[2]}</name>{_region(b, 256)}<Link><href>t{k[0]}_{k[1]}_{k[2]}.kml"
                    "</href><viewRefreshMode>onRegion</viewRefreshMode></Link></NetworkLink>" for k, b in kids)
                doc = (f'<?xml version="1.0" encoding="UTF-8"?><kml xmlns="{KML}" xmlns:gx="{GX}"><Document>'
                       f"<name>{L}/{i}_{j}</name>{_region(_box(cs), 0 if L == 0 else 256)}"
                       f"<GroundOverlay><drawOrder>{L + 1}</drawOrder><Icon><href>{img}</href></Icon>"
                       f"<gx:LatLonQuad><coordinates>{quad}</coordinates></gx:LatLonQuad></GroundOverlay>{links}"
                       "</Document></kml>")
                z.writestr(f"t{L}_{i}_{j}.kml", doc.encode("utf-8"))
            pos = project.positioning
            top = [k for k in written if k[0] == 0]
            top_links = "".join(
                f"<NetworkLink><name>image</name>{_region(_box(_corners(georef, *written[k][1])), 0)}<Link><href>"
                f"t0_{k[1]}_{k[2]}.kml</href><viewRefreshMode>onRegion</viewRefreshMode></Link></NetworkLink>"
                for k in top)
            feat_link = ""
            if feats:
                z.writestr("features.kml", build_kml(project, feats, georef).encode("utf-8"))
                feat_link = ("<NetworkLink><name>Accepted features</name><Link><href>features.kml</href></Link>"
                             "</NetworkLink>")
            desc = (f"Survey image {info.name} ({W:,} × {H:,} px), finest level reduced ×{fs[-1]}. Positioning: "
                    f"{pos.origin}. A picture for viewing, not survey data; made by MinePlan Earth {SURVEY_VERSION}.")
            doc = (f'<?xml version="1.0" encoding="UTF-8"?><kml xmlns="{KML}" xmlns:gx="{GX}"><Document>'
                   f"<name>{_xml(info.name)}</name><description>{_xml(desc)}</description><open>1</open>"
                   f"<Folder><name>Image</name>{top_links}</Folder>{feat_link}</Document></kml>")
            z.writestr("doc.kml", doc.encode("utf-8"))
        if progress is not None:
            progress(0.95, "Image KMZ: checking the file…")
        rb = _readback(tmp, written, georef, len(fs))
        if not rb["ok"]:
            raise SurveyError(f"Read-back of {out.name} failed: {rb['problems'][:5]}")
        _replace_atomic(tmp, out)
        ok = True
    finally:
        if not ok and tmp.exists():
            tmp.unlink()
    res = {"path": str(out), "format": "image-kmz", "detail": detail, "levels": fs, "tiles": len(written),
           "skipped_transparent": skipped, "unreadable": bad, "features": len(feats), "bytes": out.stat().st_size,
           "finest_factor": fs[-1], "seconds": round(time.perf_counter() - t0, 1), "readback": rb,
           "source_state": state, "source_note": why}
    sp = info.pixel_spacing_m() if georef is not None else None
    if sp:
        res["finest_pixel_m"] = round(sp[0] * fs[-1], 4)
    rep = dict(res, created=time.strftime("%Y-%m-%dT%H:%M:%S"), survey_version=SURVEY_VERSION,
               source={"name": info.name, "fingerprint": info.fingerprint, "width": W, "height": H},
               positioning=project.positioning.to_dict(), sources={str(k): v for k, v in pl["sources"].items()},
               note="A picture for viewing in Google Earth, not survey data; positions are as good as the positioning.")
    rp = Path(str(out) + ".report.json")
    rtmp = rp.with_name(rp.name + ".partial")
    rtmp.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    os.replace(rtmp, rp)
    res["report"] = str(rp)
    return res


def _readback(path, written, georef, nlevels):
    """Every href resolves inside the KMZ; every tile image opens at its size; tile corners equal the positioning's."""
    import xml.etree.ElementTree as ET
    from PIL import Image
    problems = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "doc.kml" not in names:
            return {"ok": False, "problems": ["doc.kml missing"]}
        overlays, worst = 0, 0.0
        for n in sorted(x for x in names if x.endswith(".kml")):
            root = ET.fromstring(z.read(n))
            for h in root.iter(f"{{{KML}}}href"):
                ref = h.text
                if ref not in names or "/" in ref:
                    problems.append(f"{n}: link to missing {ref}")
            for q in root.iter(f"{{{GX}}}LatLonQuad"):
                overlays += 1
                m = re.match(r"t(\d+)_(\d+)_(\d+)\.kml", n)
                if m:
                    key = tuple(int(v) for v in m.groups())
                    want = _corners(georef, *written[key][1])
                    got = [tuple(float(v) for v in t.split(",")[:2])
                           for t in q.find(f"{{{KML}}}coordinates").text.split()]
                    worst = max([worst] + [abs(a - b) for p, w in zip(got, want) for a, b in zip(p, w)])
        for key, (img, _box_, (ow, oh)) in written.items():
            try:
                with Image.open(io.BytesIO(z.read(img))) as im:
                    if im.size != (ow, oh):
                        problems.append(f"{img}: {im.size}, expected {(ow, oh)}")
            except Exception as exc:
                problems.append(f"{img}: {exc}")
    if overlays != len(written):
        problems.append(f"{overlays} overlays for {len(written)} tiles")
    if worst > 1e-12:
        problems.append(f"corner difference {worst:.3g}°")
    return {"ok": not problems, "overlays": overlays, "max_corner_error_deg": worst, "problems": problems}


__all__ = ["build", "plan", "levels", "DETAILS"]
