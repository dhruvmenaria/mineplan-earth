"""Fast copy (survey.fastcopy): a lossless, tiled GeoTIFF with internal overviews that replaces only where pixels are
read from. Pixels identical for every transparency model and data type, georeferencing and band roles kept, unreadable
rows of the original recorded and still shown as unreadable, nothing written beside the original, cancellation and
failed checks leave nothing, a changed or foreign copy is refused, and the session/tile worker/Assist read through it.
All images are small synthetic files made here."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import fastcopy, raster, tiles  # noqa: E402
from survey.raster import SurveyError  # noqa: E402


def _read_all(path):
    with rasterio.Env(**raster.READ_ENV):
        with rasterio.open(path) as ds:
            return ds.read(), ds.dataset_mask(), ds.profile, [c.name for c in ds.colorinterp], ds.crs, ds.transform


def _make(info, folder, **kw):
    kw.setdefault("threads", "1")
    kw.setdefault("gdal_cache_mb", 64)
    kw.setdefault("tile", 256)
    return fastcopy.make(info, folder, **kw)


@pytest.mark.parametrize("kind", ["alpha", "rgb", "nodata", "uint16", "tiled-with-overviews"])
def test_copy_is_pixel_identical_and_keeps_georeferencing(tmp_path, kind):
    src = tmp_path / "src"
    src.mkdir()
    kw = {"alpha": dict(transparent_cols=100), "rgb": dict(alpha=False), "nodata": dict(nodata=0, transparent_cols=50),
          "uint16": dict(alpha=False, dtype="uint16"),
          "tiled-with-overviews": dict(striped=False, overviews=[2, 4])}[kind]
    img = SS.geotiff(src / f"{kind}.tif", **kw)
    before = SS.folder_state(src)
    info = raster.inspect(img)
    fc = _make(info, tmp_path / "out")
    assert SS.folder_state(src) == before                          # nothing written beside the original
    a, am, ap, aci, acrs, at = _read_all(img)
    b, bm, bp, bci, bcrs, bt = _read_all(fc.path)
    assert a.dtype == b.dtype and (a == b).all() and (am == bm).all()
    assert aci == bci and acrs == bcrs and tuple(at) == tuple(bt) and ap["nodata"] == bp["nodata"]
    assert bp["tiled"] and bp["blockxsize"] == 256 and bp["compress"] == "zstd"
    m = json.loads(fastcopy.manifest_path(fc.path).read_text(encoding="utf-8"))
    assert m["complete"] and m["pixels_identical"] and m["source"]["fingerprint"] == info.fingerprint
    assert m["unreadable_rows"] == [] and m["overviews"]
    ri = fc.read_info(info)
    assert ri.fingerprint == info.fingerprint and ri.mask_kind == info.mask_kind and ri.tiled and not ri.striped
    assert ri.stored_overviews == m["overviews"] and ri.pixel_source == "fast copy" and Path(ri.path) == fc.path
    assert info.pixel_source == "original" and info.path == str(img.resolve())   # the original's record is unchanged


def test_unpositioned_jpeg_copy_stays_unpositioned(tmp_path):
    img = SS.jpeg(tmp_path / "plain.jpg")
    info = raster.inspect(img)
    fc = _make(info, tmp_path / "out")
    est = fastcopy.estimate(info)
    assert est["lossy_source"]
    a = _read_all(img)
    b = _read_all(fc.path)
    assert (a[0] == b[0]).all() and b[4] is None and fc.read_info(info).positioning == "none"


def test_unreadable_rows_are_recorded_and_still_shown_as_unreadable(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    img = SS.geotiff(src / "bad.tif", transparent_cols=100)
    SS.corrupt_strip(img, 333)
    info = raster.inspect(img)
    fc = _make(info, tmp_path / "out")
    assert fc.manifest["unreadable_rows"] == [[333, 333]]
    with rasterio.Env(**raster.READ_ENV):
        with rasterio.open(fc.path) as ds:
            assert json.loads(ds.tags()["MINEPLAN_UNREADABLE_ROWS"]) == [[333, 333]]
            row = ds.read(window=rasterio.windows.Window(0, 333, info.width, 1))
            assert not row.any()                                    # zeros there, never invented pixels
            ok = ds.read(window=rasterio.windows.Window(0, 0, info.width, 333))
        with rasterio.open(img) as o:
            assert (o.read(window=rasterio.windows.Window(0, 0, info.width, 333)) == ok).all()
        ri = fc.read_info(info)
        ts = tiles.TileSource(ri, None, threads="1")
        try:
            bad = ts.read((0, 1, 1))                                # rows 256–511 include row 333
            assert bad.status == "partial" and "333" in bad.message
            assert all(tuple(px) in ((196, 40, 40), (255, 236, 236)) for px in bad.rgb[333 - 256, :240])
            exp = SS.pattern(240, 256, 256, 256)
            good = [y for y in range(256) if y != 333 - 256]
            assert (bad.rgb[good, :240, 0] == exp[0][good]).all() and (bad.rgb[good, :240, 1] == exp[1][good]).all()
            assert ts.read((0, 1, 0)).status == "ok"
            out = ts.read((-1, 0, 0))                               # a stored overview of the copy: still marked
            assert out.status == "partial" and out.source == "stored overview"
        finally:
            ts.close()
    from survey.pixels import read_rows_tolerant
    with rasterio.Env(**raster.READ_ENV):
        with rasterio.open(fc.path) as ds:
            rgb, a, rows, _ = read_rows_tolerant(ds, ri, 200, 320, 300, 30)
    assert rows == [333] and not a[13].any() and a[12].all()


def test_assist_reads_the_copy_and_names_it(tmp_path):
    from survey import assist
    img = SS.scene(tmp_path / "scene.tif")
    info = raster.inspect(img)
    fc = _make(info, tmp_path / "out")
    ri = fc.read_info(info)
    a = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)])
    assist._PATCH_CACHE["key"] = None
    b = assist.propose(ri, None, (250, 150, 650, 450), seeds=[(320, 220)])
    assert b["metrics"]["pixels_from"] == "fast copy, native pixels"
    assert a["source_fingerprint"] == b["source_fingerprint"] == info.fingerprint and a["holes"] == b["holes"]
    assert {k: v for k, v in a.items() if k not in ("metrics", "created", "id")} == \
        {k: v for k, v in b.items() if k not in ("metrics", "created", "id")}


def test_cancel_and_failed_check_leave_nothing(tmp_path, monkeypatch):
    img = SS.geotiff(tmp_path / "s.tif", height=900)
    info = raster.inspect(img)
    n = {"k": 0}

    class Stop(Exception):
        pass

    def cancel():
        n["k"] += 1
        if n["k"] > 2:
            raise Stop()
    with pytest.raises(Stop):
        _make(info, tmp_path / "out", cancel=cancel)
    assert list((tmp_path / "out").iterdir()) == []
    import hashlib
    orig_sha = hashlib.sha256

    class Skew:
        def __init__(self):
            self.h = orig_sha()
            self.n = 0

        def update(self, b):
            self.n += 1
            self.h.update(b if self.n != 1 else b"x" + b)

        def hexdigest(self):
            return self.h.hexdigest()
    calls = {"n": 0}

    def sha():
        calls["n"] += 1
        return Skew() if calls["n"] == 2 else orig_sha()            # the read-back hash differs
    monkeypatch.setattr(fastcopy.hashlib, "sha256", sha)
    with pytest.raises(SurveyError, match="identical"):
        _make(info, tmp_path / "out")
    assert list((tmp_path / "out").iterdir()) == []


def test_not_enough_space_is_refused_before_writing(tmp_path, monkeypatch):
    img = SS.geotiff(tmp_path / "s.tif")
    info = raster.inspect(img)
    monkeypatch.setattr(fastcopy.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    with pytest.raises(SurveyError, match="free space"):
        _make(info, tmp_path / "out")
    assert list((tmp_path / "out").iterdir()) == []


def test_a_changed_or_foreign_copy_is_refused(tmp_path):
    a = SS.geotiff(tmp_path / "a.tif")
    b = SS.geotiff(tmp_path / "b.tif", width=1001)
    ia, ib = raster.inspect(a), raster.inspect(b)
    fc = _make(ia, tmp_path / "out")
    fastcopy.FastCopy.load(fc.path, ia)
    with pytest.raises(SurveyError, match="another image"):
        fastcopy.FastCopy.load(fc.path, ib)
    with open(fc.path, "r+b") as fh:                                # changed after its check
        fh.seek(fc.path.stat().st_size // 2)
        fh.write(b"\x00\x01\x02\x03")
    with pytest.raises(SurveyError, match="changed"):
        fastcopy.FastCopy.load(fc.path, ia)
    fastcopy.manifest_path(fc.path).unlink()
    with pytest.raises(SurveyError, match="manifest"):
        fastcopy.FastCopy.load(fc.path, ia)


def test_session_reads_through_the_linked_copy_and_can_go_back(tmp_path):
    from survey.session import SurveySession
    from survey.tiles import plan_for
    src = tmp_path / "src"
    src.mkdir()
    img = SS.geotiff(src / "s.tif", width=3000, height=1400, transparent_cols=100)
    ss = SurveySession()
    ss.open_image(img, tmp_path / "proj" / "s.mpsurvey")
    try:
        assert ss.wants_fast_copy and ss.needs_overviews and ss.read_info is ss.info
        fc = _make(ss.info, tmp_path / "out")
        ss.use_fast_copy(fc)
        assert ss.fast_state[0] == "ok" and not ss.wants_fast_copy and not ss.needs_overviews
        assert ss.read_info.pixel_source == "fast copy" and plan_for(ss.read_info, None, -3)[0] == "stored"
        w = ss.start_worker()
        assert w.info.pixel_source == "fast copy"
        ss.close()
        ss.open_image(img, tmp_path / "proj" / "s.mpsurvey")       # the link is kept in the project
        assert ss.fast is not None and ss.read_info.pixel_source == "fast copy"
        assert ss.project.source.pixel_source == "original"          # the project's record is still the original
        ss.stop_fast_copy()
        assert ss.fast is None and ss.read_info is ss.info
        ss.use_fast_copy(fc.path)
        ss.close()
        with open(fc.path, "r+b") as fh:                            # damaged: not used, and the reason is kept
            fh.seek(fc.path.stat().st_size // 2)
            fh.write(b"\xff" * 16)
        ss.open_image(img, tmp_path / "proj" / "s.mpsurvey")
        assert ss.fast is None and ss.fast_state[0] == "problem" and "changed" in ss.fast_state[1]
        assert ss.read_info is ss.info
    finally:
        ss.close()


def test_estimate_and_folder_suggestion(tmp_path):
    img = SS.geotiff(tmp_path / "s.tif")
    info = raster.inspect(img)
    e = fastcopy.estimate(info)
    assert e["disk_bytes_estimate"] > 0 and e["need_free_bytes"] > e["disk_bytes_estimate"] and not e["lossy_source"]
    assert fastcopy.suggest_folder(info, tmp_path / "proj") == tmp_path / "proj" / "fast_copy"
    assert fastcopy.tile_size(info) == 512
    assert fastcopy.overview_factors(176_784, 89_588, 256)[-1] == 1024
