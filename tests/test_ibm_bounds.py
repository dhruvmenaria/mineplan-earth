"""Regression tests for the three bounds defects found in the independent v5.2 Windows review
(docs/reviews/ibm-v52-windows/REVIEW.md): tilted ELLIPSE boxes, 3D / tilted INSERT boxes and unmeasured block
children that became a measured parent point.

Invariant under test: every indexed box contains the XY geometry that may be exported, or the entity is explicitly
unmeasured (no box) and therefore retained by every batch subset.
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

import ezdxf
import pytest
from ezdxf import bbox
from shapely.geometry import box as shpbox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ibm_engine import large as L  # noqa: E402

TOL = 1e-6


def _index(tmp_path, doc, name="f.dxf"):
    p = tmp_path / name
    doc.saveas(p)
    work = tmp_path / (name + ".work")
    work.mkdir()
    return L.build_index(p, work, log=lambda s: None)


def _row(ix, handle):
    return ix.db.execute("SELECT x0, y0, x1, y1, parsed, why FROM ents WHERE handle=?", (handle,)).fetchone()


def _true(e):
    b = bbox.extents([e], fast=False)
    assert b.has_data
    return b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y


def _contains(q, t, tol=TOL):
    if q[0] is None:
        return True                     # unmeasured: retained by every batch
    s = tol * max(1.0, *(abs(v) for v in t))
    return q[0] <= t[0] + s and q[1] <= t[1] + s and q[2] >= t[2] - s and q[3] >= t[3] - s


def _subset(ix, tmp_path, frame, name="s.dxf"):
    out = tmp_path / name
    n, _ = L.batch_subset(ix, {"probe": {"box": shpbox(*frame)}}, ["probe"], out)
    handles = {e.dxf.handle for e in ezdxf.readfile(out).modelspace()}
    return n, handles


# ------------------------------------------------------------------ ellipses
def test_review_tilted_ellipses_are_contained(tmp_path):
    d = ezdxf.new("R2013")
    m = d.modelspace()
    a = m.add_ellipse((100, 200, 0), major_axis=(0, 0, 10), ratio=0.5, dxfattribs={"extrusion": (1, 0, 0)})
    b = m.add_ellipse((0, 0, 0), major_axis=(3, 0, 10), ratio=0.8, dxfattribs={"extrusion": (0, 1, 0)})
    ix = _index(tmp_path, d)
    try:
        for e in (a, b):
            q = _row(ix, e.dxf.handle)
            assert q[0] is not None, "a valid ellipse can be bounded exactly"
            assert _contains(q, _true(e)), (e.dxf.handle, q, _true(e))
        # the first one is a vertical ellipse whose minor axis spans Y 195..205
        q = _row(ix, a.dxf.handle)
        assert q[1] <= 195 and q[3] >= 205
        n, hs = _subset(ix, tmp_path, (99, 203, 101, 204))
        assert a.dxf.handle in hs
    finally:
        ix.close()


def test_random_3d_ellipses_and_arcs_are_contained(tmp_path):
    rnd = random.Random(1402)
    d = ezdxf.new("R2013")
    m = d.modelspace()
    ents = []
    for _ in range(60):
        c = [rnd.uniform(-500, 500) for _ in range(3)]
        n = [rnd.uniform(-1, 1) for _ in range(3)]
        if math.hypot(*n) < 0.1:
            n = [0, 0, 1]
        # a major axis perpendicular to the extrusion
        t = [rnd.uniform(-1, 1) for _ in range(3)]
        dot = sum(a * b for a, b in zip(t, n)) / sum(a * a for a in n)
        maj = [(a - dot * b) * rnd.uniform(1, 50) for a, b in zip(t, n)]
        if math.hypot(*maj) < 1e-3:
            continue
        s0, s1 = rnd.uniform(0, 6.28), rnd.uniform(0, 6.28)
        ents.append(m.add_ellipse(c, major_axis=maj, ratio=rnd.uniform(0.05, 1.0), start_param=s0, end_param=s1,
                                  dxfattribs={"extrusion": n}))
        ents.append(m.add_arc(c, rnd.uniform(1, 40), rnd.uniform(0, 360), rnd.uniform(0, 360), dxfattribs={"extrusion": n}))
    ix = _index(tmp_path, d)
    try:
        for e in ents:
            q = _row(ix, e.dxf.handle)
            assert q[0] is not None
            assert _contains(q, _true(e), tol=1e-6), (e.dxftype(), e.dxf.handle, q, _true(e))
    finally:
        ix.close()


def test_ellipse_inside_tilted_block_is_contained(tmp_path):
    d = ezdxf.new("R2013")
    blk = d.blocks.new("ELL")
    blk.add_ellipse((0, 0, 5), major_axis=(0, 0, 20), ratio=0.3, dxfattribs={"extrusion": (0, 1, 0)})
    r = d.modelspace().add_blockref("ELL", (10, 20, 30), dxfattribs={"extrusion": (0.3, 0.8, 0.2), "xscale": 2, "zscale": -1.5})
    ix = _index(tmp_path, d)
    try:
        assert _contains(_row(ix, r.dxf.handle), _true(r))
    finally:
        ix.close()


# ------------------------------------------------------------------ 3D inserts
def test_review_tilted_3d_block_insert(tmp_path):
    d = ezdxf.new("R2013")
    d.blocks.new("TALL").add_line((0, 0, 0), (0, 0, 100))
    r = d.modelspace().add_blockref("TALL", (1000, 1000, 0), dxfattribs={"extrusion": (1, 0, 0), "zscale": 3})
    ix = _index(tmp_path, d)
    try:
        q = _row(ix, r.dxf.handle)
        t = _true(r)
        assert t[2] == pytest.approx(300)
        assert _contains(q, t), (q, t)
        n, hs = _subset(ix, tmp_path, (250, 999, 301, 1001))
        assert n >= 1 and r.dxf.handle in hs
    finally:
        ix.close()


def test_planar_insert_box_is_unchanged(tmp_path):
    """Default-extrusion (and mirrored (0,0,-1)) inserts of planar blocks keep the v5.2 box: a circle of the scaled
    block radius around the insertion point."""
    d = ezdxf.new("R2013")
    blk = d.blocks.new("SQ", base_point=(1, 1))
    blk.add_lwpolyline([(0, 0), (4, 0), (4, 3), (0, 3)], close=True)
    m = d.modelspace()
    a = m.add_blockref("SQ", (100, 100), dxfattribs={"xscale": 2, "yscale": 1, "rotation": 30})
    b = m.add_blockref("SQ", (200, 100), dxfattribs={"extrusion": (0, 0, -1)})
    ix = _index(tmp_path, d)
    try:
        R = math.hypot(3, 2) * 2                    # farthest corner (4,3) from base (1,1), times max(xscale, yscale)
        qa = _row(ix, a.dxf.handle)
        assert qa[:4] == pytest.approx((100 - R, 100 - R, 100 + R, 100 + R))
        assert qa[4] == 2
        assert _contains(qa, _true(a)) and _contains(_row(ix, b.dxf.handle), _true(b))
    finally:
        ix.close()


def test_nested_mirrored_nonuniform_3d_blocks_are_contained(tmp_path):
    rnd = random.Random(77)
    d = ezdxf.new("R2013")
    inner = d.blocks.new("INNER", base_point=(2, -3, 4))
    inner.add_line((0, 0, 0), (5, 7, 40))
    inner.add_line((-6, 2, -25), (3, -4, 0))
    inner.add_circle((1, 1, 10), 3, dxfattribs={"extrusion": (0, 1, 1)})
    inner.add_3dface([(0, 0, 0), (10, 0, 5), (10, 10, 30), (0, 10, -8)])
    pl = inner.add_polyline3d([(0, 0, 0), (2, 3, 50), (4, -1, -20)])
    assert pl is not None
    mid = d.blocks.new("MID", base_point=(0, 0, 10))
    mid.add_blockref("INNER", (10, 0, 5), dxfattribs={"extrusion": (0, 1, 0), "xscale": -2, "yscale": 0.5, "zscale": 3,
                                                       "rotation": 40})
    mid.add_line((0, 0, 0), (0, 0, -30))
    outer = d.blocks.new("OUTER")
    outer.add_blockref("MID", (0, 5, 0), dxfattribs={"extrusion": (0, 0, -1), "zscale": -2, "rotation": 15})
    m = d.modelspace()
    refs = []
    for i in range(25):
        ext = [rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1)]
        if math.hypot(*ext) < 0.1:
            ext = [0, 0, 1]
        refs.append(m.add_blockref(rnd.choice(["INNER", "MID", "OUTER"]), [rnd.uniform(-1000, 1000) for _ in range(3)],
                                   dxfattribs={"extrusion": ext, "xscale": rnd.choice([-1, 1]) * rnd.uniform(0.2, 3),
                                               "yscale": rnd.uniform(0.2, 3), "zscale": rnd.choice([-1, 1]) * rnd.uniform(0.2, 3),
                                               "rotation": rnd.uniform(0, 360)}))
    ix = _index(tmp_path, d)
    try:
        for r in refs:
            q = _row(ix, r.dxf.handle)
            assert q[0] is not None, "streamed 3D content can be bounded"
            assert _contains(q, _true(r)), (r.dxf.handle, r.dxf.name, q, _true(r))
    finally:
        ix.close()


def test_tilted_minsert_grid_is_contained(tmp_path):
    d = ezdxf.new("R2013")
    d.blocks.new("POST").add_line((0, 0, 0), (0, 0, 20))
    r = d.modelspace().add_blockref("POST", (50, 50, 0), dxfattribs={"extrusion": (0, 1, 0.5), "rotation": 25})
    r.grid(size=(3, 4), spacing=(15, 10))
    ix = _index(tmp_path, d)
    try:
        assert _contains(_row(ix, r.dxf.handle), _true(r))
    finally:
        ix.close()


def test_tilted_insert_attribute_positions_are_contained(tmp_path):
    d = ezdxf.new("R2013")
    d.blocks.new("TAG").add_line((0, 0, 0), (1, 0, 0))
    r = d.modelspace().add_blockref("TAG", (0, 0, 0), dxfattribs={"extrusion": (1, 0, 0)})
    a = r.add_attrib("ID", "X", (400, 300, 0))
    a.dxf.extrusion = (1, 0, 0)                      # attribute drawn in the insert's OCS: lands at world (0, 400, 300)
    ix = _index(tmp_path, d)
    try:
        q = _row(ix, r.dxf.handle)
        p = a.ocs().to_wcs(a.dxf.insert)
        assert p.y == pytest.approx(400)
        assert q[0] <= p.x <= q[2] and q[1] <= p.y <= q[3], (q, p)
    finally:
        ix.close()


# ------------------------------------------------------------------ unmeasured block children
def _leader(layout, x0=100, n=1000):
    return layout.add_leader([(x0 + i, 100 + i % 7, 0) for i in range(n)])


def test_review_oversized_child_makes_parent_unmeasured(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "BUFFER_CAP", 1024)
    d = ezdxf.new("R2013")
    _leader(d.blocks.new("UNKNOWN"))
    r = d.modelspace().add_blockref("UNKNOWN", (0, 0))
    ix = _index(tmp_path, d)
    try:
        q = _row(ix, r.dxf.handle)
        assert q[0] is None, f"a parent of an unmeasured child must not be a measured point: {q}"
        assert q[4] == 4 and "LEADER" in (q[5] or "")
        n, hs = _subset(ix, tmp_path, (100, 100, 1099, 106))
        assert r.dxf.handle in hs
        assert ix.parse_failures >= 1                        # reported as unmeasured in the job report
    finally:
        ix.close()


def test_mixed_known_and_unknown_children(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "BUFFER_CAP", 1024)
    d = ezdxf.new("R2013")
    blk = d.blocks.new("MIX")
    blk.add_line((0, 0), (5, 5))
    _leader(blk)
    r = d.modelspace().add_blockref("MIX", (0, 0))
    ix = _index(tmp_path, d)
    try:
        q = _row(ix, r.dxf.handle)
        assert q[0] is None, f"a partial box (known children only) is unsafe: {q}"
        n, hs = _subset(ix, tmp_path, (500, 100, 600, 106))
        assert r.dxf.handle in hs
    finally:
        ix.close()


def test_unknown_child_propagates_through_nested_blocks_and_dimensions(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "BUFFER_CAP", 1024)
    d = ezdxf.new("R2013")
    _leader(d.blocks.new("DEEP"))
    d.blocks.new("WRAP1").add_blockref("DEEP", (0, 0))
    w2 = d.blocks.new("WRAP2")
    w2.add_line((0, 0), (1, 1))
    w2.add_blockref("WRAP1", (10, 10), dxfattribs={"xscale": 2})
    m = d.modelspace()
    r = m.add_blockref("WRAP2", (0, 0))
    clean = d.blocks.new("CLEAN")
    clean.add_line((0, 0), (3, 4))
    c = m.add_blockref("CLEAN", (50, 50))
    ix = _index(tmp_path, d)
    try:
        q = _row(ix, r.dxf.handle)
        assert q[0] is None and q[4] == 4, q
        assert "WRAP1" in q[5] and "DEEP" in q[5] and "LEADER" in q[5], q[5]
        qc = _row(ix, c.dxf.handle)
        assert qc[0] is not None and qc[4] == 2, "a block without unknown content stays measured"
        assert ix.parse_failures == 1
    finally:
        ix.close()


def test_block_defined_after_use_and_self_reference_do_not_crash(tmp_path):
    d = ezdxf.new("R2013")
    a = d.blocks.new("A")
    a.add_line((0, 0, 0), (0, 0, 10))
    r = d.modelspace().add_blockref("A", (5, 5), dxfattribs={"extrusion": (0, 1, 0)})
    a.add_blockref("A", (1, 1))                          # self reference (invalid CAD, must not loop)
    ix = _index(tmp_path, d)
    try:
        q = _row(ix, r.dxf.handle)
        assert q is not None
    finally:
        ix.close()
