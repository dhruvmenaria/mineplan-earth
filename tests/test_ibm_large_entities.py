"""Batched mode with the failure pattern of the real 1.75 GB drawing: single entities of tens of MB.

Fixtures are synthetic (tests/ibm_bigent.py): one enormous linked POLYLINE, one enormous LWPOLYLINE, the same
bytes as many small entities, huge bulged / curve-fit / OCS geometry, polyface records, a large BLOCKS section, a
large global-analysis skeleton, a plate larger than the batch budget and geometry crossing batch boundaries.
They are representative of the structure, not a validation of any real drawing.
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_bigent as G  # noqa: E402
from ibm_engine.checks import output_hashes  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
Q = dict(log=lambda s: None, overlays=False)
TEXTS = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF"}


def _precise(e, depth=0):
    """ezdxf's complete geometry box with texts at their insertion point (how the engine places them) and
    polylines by their centre line (width is display only)."""
    from ezdxf import bbox
    from ezdxf import path as P
    t = e.dxftype()
    if t in TEXTS:
        p = e.dxf.insert
        return (p.x, p.y, p.x, p.y)
    if t in ("INSERT", "DIMENSION") and depth < 8:
        out = None
        for a in (e.attribs if t == "INSERT" else []):
            q = a.dxf.insert
            out = _u(out, (q.x, q.y, q.x, q.y))
        for v in e.virtual_entities():
            out = _u(out, _precise(v, depth + 1))
        return out
    if t == "LWPOLYLINE" or (t == "POLYLINE" and e.get_mode() in ("AcDb2dPolyline", "AcDb3dPolyline")):
        pts = list(P.make_path(e).flattening(0.0005))
        return (min(v.x for v in pts), min(v.y for v in pts), max(v.x for v in pts), max(v.y for v in pts)) if pts else None
    b = bbox.extents([e], fast=False)
    return (b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y) if b.has_data else None


def _u(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _index(path, tmp):
    from ibm_engine import large as L
    Path(tmp).mkdir(parents=True, exist_ok=True)
    ix = L.build_index(str(path), tmp, None, lambda s: None)
    rows = {r[0]: r for r in ix.db.execute("SELECT handle, type, layer, x0, y0, x1, y1, parsed, nv, why FROM ents")}
    blocks = {k: (B["start"], B["end"], B["box"], sorted(B["refs"])) for k, B in ix.blocks.items()}
    out = (ix.db.execute("SELECT * FROM ents ORDER BY ord").fetchall(), blocks, ix.sha256)
    ix.close()
    return rows, out


MIXED = [
    lambda w, ox: G.polyline(w, G.zigzag(20000, ox), bulge_every=37, width=0.4),
    lambda w, ox: G.polyline(w, G.zigzag(3000, ox), curve_fit=True, extrusion=True, bulge_every=5),
    lambda w, ox: G.polyline(w, G.zigzag(2000, ox), three_d=True),
    lambda w, ox: G.polyline(w, G.ring(5000, ox), closed=True, bulge_every=11, layer="VILLAGE"),
    lambda w, ox: G.lwpolyline(w, G.zigzag(30000, ox), bulge_every=13, extrusion=True, width=0.2),
    lambda w, ox: G.lwpolyline(w, G.ring(8000, ox, r=60), closed=True, bulge_every=3),
    lambda w, ox: G.polyface(w, 1500, ox),
    lambda w, ox: G.hatch(w, G.ring(6000, ox, r=50), ox),
    lambda w, ox: G.spline(w, G.zigzag(3000, ox)),
    lambda w, ox: G.leader(w, G.zigzag(60, ox)),
    lambda w, ox: G.small_lwpolylines(w, 3000, ox),
    lambda w, ox: G.polyline(w, G.across(4000, ox, ox + G.PLATE_DX), layer="ROAD"),
    lambda w, ox: [G.insert(w, f"BLK{i}", ox + 20 + i, 30 + i, scale=2.0, attrib="P1" if i % 2 else None) for i in range(0, 60, 7)],
]


# the same structures, smaller: for whole-pipeline runs (single pass and batched), which take time per vertex
MIXED_SMALL = [
    lambda w, ox: G.polyline(w, G.zigzag(4000, ox), bulge_every=37, width=0.4),
    lambda w, ox: G.polyline(w, G.zigzag(800, ox), curve_fit=True, extrusion=True, bulge_every=5),
    lambda w, ox: G.polyline(w, G.zigzag(500, ox), three_d=True),
    lambda w, ox: G.polyline(w, G.ring(1500, ox), closed=True, layer="VILLAGE"),
    lambda w, ox: G.lwpolyline(w, G.zigzag(6000, ox), bulge_every=13, extrusion=True, width=0.2),
    lambda w, ox: G.polyface(w, 200, ox),
    lambda w, ox: G.hatch(w, G.ring(1500, ox, r=50), ox),
    lambda w, ox: G.spline(w, G.zigzag(800, ox)),
    lambda w, ox: G.leader(w, G.zigzag(60, ox)),
    lambda w, ox: G.small_lwpolylines(w, 800, ox),
    lambda w, ox: G.polyline(w, G.across(1500, ox, ox + G.PLATE_DX), layer="ROAD"),
    lambda w, ox: [G.insert(w, f"BLK{i}", ox + 20 + i, 30 + i, scale=2.0, attrib="P1" if i % 2 else None) for i in range(0, 60, 7)],
]


@pytest.fixture(scope="module")
def mixed_small(tmp_path_factory):
    p = tmp_path_factory.mktemp("mixed_small") / "mixed_small.dxf"
    return G.make_fixture(p, entities=MIXED_SMALL, block_writer=lambda w: G.blocks(w, 120, 300))


@pytest.fixture(scope="module")
def mixed(tmp_path_factory):
    p = tmp_path_factory.mktemp("mixed") / "mixed.dxf"
    return G.make_fixture(p, entities=MIXED, block_writer=lambda w: G.blocks(w, 120, 300))


# ------------------------------------------------------------------ 1. indexing: identity and bounds
def test_index_streams_every_representative_entity_and_its_box_contains_the_geometry(mixed, tmp_path):
    """Huge POLYLINE (bulges, width), curve-fit + OCS POLYLINE, 3D POLYLINE, huge closed ring, huge LWPOLYLINE
    (bulges, OCS), polyface, HATCH (bulged polyline path + line / arc / ellipse / spline edges), SPLINE, LEADER
    (ezdxf fallback), INSERT + ATTRIB of nested blocks: same handles, types and layers as a complete ezdxf read;
    every box contains ezdxf's geometry; exact types match it closely."""
    import ezdxf
    rows, _ = _index(mixed, tmp_path)
    doc = ezdxf.readfile(mixed)
    msp = list(doc.modelspace())
    assert {e.dxf.handle for e in msp} == set(rows)
    worst = 0.0
    for e in msp:
        h, t, layer, x0, y0, x1, y1, parsed, nv, why = rows[e.dxf.handle]
        assert t == e.dxftype() and layer == e.dxf.layer
        assert parsed == (1 if t == "LEADER" else 2), (h, t, parsed, why)
        if t in ("TEXT", "MTEXT"):
            continue
        b = _precise(e)
        if b is None:
            continue
        tol = 1e-7 * max(1.0, *map(abs, b))
        assert x0 <= b[0] + tol and y0 <= b[1] + tol and x1 >= b[2] - tol and y1 >= b[3] - tol, (h, t, (x0, y0, x1, y1), b)
        if t in ("LWPOLYLINE", "POLYLINE", "LINE", "CIRCLE", "ARC"):
            size = max(b[2] - b[0], b[3] - b[1], 1.0)
            worst = max(worst, max(abs(x0 - b[0]), abs(y0 - b[1]), abs(x1 - b[2]), abs(y1 - b[3])) / size)
    assert worst < 0.01                                    # arcs are padded by 0.1 % of their radius, widths by half


def test_index_is_identical_whatever_the_chunk_size(mixed, tmp_path, monkeypatch):
    """State is carried across chunks: with 4 MB, 4099-byte and 1009-byte chunks (entities, records and even
    single values split anywhere) the index, the block table and the hash are identical."""
    from ibm_engine import large as L
    _, ref = _index(mixed, tmp_path / "a")
    for ch in (4099, 1009):
        monkeypatch.setattr(L, "CHUNK", ch)
        _, got = _index(mixed, tmp_path / f"c{ch}")
        assert got == ref


def test_an_oversized_record_of_a_type_without_a_streaming_parser_is_kept_and_reported(tmp_path, monkeypatch):
    """A LEADER larger than the fallback buffer is not held: it has no box (so it goes to every batch, never
    dropped) and the reason is recorded."""
    from ibm_engine import large as L
    monkeypatch.setattr(L, "BUFFER_CAP", 64 * 1024)
    hs = {}
    p = G.make_fixture(tmp_path / "lead.dxf", entities=[lambda w, ox: hs.setdefault("small", G.leader(w, G.zigzag(200, ox))),
                                                        lambda w, ox: hs.setdefault("big", G.leader(w, G.zigzag(30000, ox)))])
    rows, _ = _index(p, tmp_path / "ix")
    assert rows[hs["small"]][7] == 1 and rows[hs["small"]][3] is not None
    big = rows[hs["big"]]
    assert big[7] == 3 and big[3] is None and "not measured" in big[9]


# ------------------------------------------------------------------ 2. memory as one entity grows
_MEASURE = r"""
import sys, json, tempfile
sys.path.insert(0, sys.argv[1])
from ibm_engine import large as L
st = L.Stages(lambda s: None)
ix = st.run("index", L.build_index, sys.argv[2], tempfile.mkdtemp(), None, lambda s: None)
r = st.rows[-1]
print(json.dumps({"peak": r["process_peak_mb"], "sampled": r["stage_peak_mb"], "largest": ix.max_entity_bytes}))
ix.close()
"""


def _index_peak(path):
    out = subprocess.run([sys.executable, "-c", _MEASURE, str(ROOT), str(path)], capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("kind", ["polyline", "lwpolyline"])
def test_index_memory_does_not_grow_with_the_size_of_one_entity(tmp_path, kind):
    """One POLYLINE of ~6 MB vs ~45 MB (VERTEX records), one LWPOLYLINE of ~5 MB vs ~40 MB (a single record):
    the process peak (fresh process, indexing only) stays within a few tens of MB (engine 1.3 held the whole
    entity: 2.3 GB for a 68 MB POLYLINE)."""
    n = {"polyline": (50_000, 350_000), "lwpolyline": (200_000, 1_400_000)}[kind]
    f = {"polyline": G.polyline, "lwpolyline": G.lwpolyline}[kind]
    peaks = []
    for v in n:
        p = G.make_fixture(tmp_path / f"{kind}{v}.dxf", entities=[lambda w, ox, v=v: f(w, G.zigzag(v, ox))])
        m = _index_peak(p)
        peaks.append((m["peak"], m["largest"] / 2 ** 20))
    (small_peak, small_mb), (big_peak, big_mb) = peaks
    assert big_mb > 5 * small_mb > 20
    assert big_peak - small_peak < 40, peaks


def test_many_small_entities_cost_no_more_than_one_huge_one(tmp_path):
    p1 = G.make_fixture(tmp_path / "one.dxf", entities=[lambda w, ox: G.polyline(w, G.zigzag(300_000, ox))])
    p2 = G.make_fixture(tmp_path / "many.dxf", entities=[lambda w, ox: G.small_lwpolylines(w, 160_000, ox)])
    a, b = _index_peak(p1), _index_peak(p2)
    assert abs(a["peak"] - b["peak"]) < 60, (a, b)


# ------------------------------------------------------------------ 3. cancellation inside a huge entity
def test_cancel_inside_a_huge_entity_is_prompt_and_leaves_nothing(tmp_path, monkeypatch):
    """Cancel requested while the scanner is inside one 40 MB POLYLINE: it stops within one chunk, the
    interrupted stage reports how far it got (inside the entity), and no temporary file or connection remains."""
    from ibm_engine import large as L
    monkeypatch.setattr(L, "CANCEL_EVERY", 1 << 20)
    hs = {}
    p = G.make_fixture(tmp_path / "huge.dxf", entities=[lambda w, ox: hs.setdefault("h", G.polyline(w, G.zigzag(300_000, ox)))])
    import sqlite3
    opened = []
    real = sqlite3.connect

    def track(*a, **k):
        c = real(*a, **k)
        opened.append(c)
        return c
    monkeypatch.setattr(L.sqlite3, "connect", track)
    asked = {"t": None}
    timer = threading.Timer(0.3, lambda: asked.__setitem__("t", time.monotonic()))

    class CancelledError(Exception):
        pass
    stopped = {}

    def cancel():
        if asked["t"] is not None:
            stopped["latency"] = time.monotonic() - asked["t"]
            raise CancelledError("stop")
    timer.start()
    rep = L.probe(p, tmp_path / "pr", until="index", log=lambda s: None, cancel=cancel)
    timer.cancel()
    assert rep["status"] == "cancelled" and rep["stages"][-1]["stage"].endswith("INTERRUPTED")
    read = rep["stages"][-1]["facts"]["bytes read"]
    size = Path(p).stat().st_size
    assert 1 << 20 <= read < size - (1 << 20)               # stopped inside the entity, which fills the file
    assert stopped["latency"] < 2.0
    assert not list((tmp_path / "pr").glob("probe_work_*"))
    for c in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")


@pytest.mark.parametrize("cancel_at", ["global", "pass_a", "pass_b", "merge"])
def test_cancel_in_global_analysis_conversion_and_assembly_with_huge_entities(tmp_path, monkeypatch, cancel_at, mixed_small):
    from ibm_engine import large as L
    p = mixed_small
    where = {"stage": None}
    for name in ("global_analysis", "pass_a", "pass_b", "merge"):
        real = getattr(L, name)

        def wrap(*a, _real=real, _name=name, **k):
            where["stage"] = {"global_analysis": "global"}.get(_name, _name)
            return _real(*a, **k)
        monkeypatch.setattr(L, name, wrap)

    class CancelledError(Exception):
        pass

    def cancel():
        if where["stage"] == cancel_at:
            raise CancelledError("stop")
    if cancel_at == "merge":                               # merge has no inner checks: cancel on its way in
        real_merge = L.merge

        def merge(*a, **k):
            where["stage"] = "merge"
            cancel()
            return real_merge(*a, **k)
        monkeypatch.setattr(L, "merge", merge)
    with pytest.raises(CancelledError) as ei:
        run(p, tmp_path / "out", cancel=cancel, params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.5), **Q)
    job = Path(ei.value.job_dir)
    assert json.loads((job / "job.json").read_text(encoding="utf-8"))["status"] == "cancelled"
    assert not (job / "batch_work").exists()
    assert not (tmp_path / "out" / "CURRENT.json").exists()


# ------------------------------------------------------------------ 4. global analysis and end-to-end
def test_huge_closed_rings_global_analysis_matches_the_single_pass(tmp_path):
    """Two 8 000-vertex closed POLYLINE rings and a 20 000-vertex open one: the skeleton reads the rings in compact
    form and leaves the open one out; plates, lease, alignment, georeferencing and every plate KMZ equal the
    single pass; the barrier test that a ring of this size would make costly is skipped and recorded."""
    p = G.make_fixture(tmp_path / "rings.dxf", entities=[
        lambda w, ox: G.polyline(w, G.ring(8000, ox), closed=True, layer="VILLAGE"),
        lambda w, ox: G.polyline(w, G.ring(8000, ox + G.PLATE_DX, r=60), closed=True, layer="VILLAGE"),
        lambda w, ox: G.polyline(w, G.zigzag(20000, ox), layer="SURVEY")])
    rs = run(p, tmp_path / "s", params=dataclasses.replace(DEFAULT, batched_mode="single"), **Q)
    rb = run(p, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.5), **Q)
    hs, hb = output_hashes(rs["out"]), output_hashes(rb["out"])
    assert all(hb.get(k) == v for k, v in hs.items() if k.endswith(".kmz") or k.endswith(".zip") or k.endswith(".csv")), \
        [k for k, v in hs.items() if hb.get(k) != v]
    st = {r["stage"]: r for r in rb["runtime"]["stages"]}
    g = st["3 global analysis on the skeleton"]["facts"]
    assert g["compact POLYLINEs"] == 2
    qa = (Path(rb["out"]) / "QA_REPORT.md").read_text(encoding="utf-8")
    assert "compact form" in qa
    assert "not tested for an inner barrier" in qa


@pytest.mark.parametrize("tiles", [True, False])
def test_huge_entities_end_to_end_single_and_batched_identical(mixed_small, tmp_path, tiles):
    """The mixed fixture (huge POLYLINE / LWPOLYLINE / HATCH / SPLINE, polyface, nested blocks with attributes, a
    line crossing from plate 1 into plate 2): strict batches of one plate each give the same plate KMZs and
    traceability as the single pass; the crossing line is owned once; a batch carries only the block definitions
    its entities can use."""
    rs = run(mixed_small, tmp_path / "s", params=dataclasses.replace(DEFAULT, batched_mode="single"), **Q)
    rb = run(mixed_small, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.5, batched_combined=False,
                                                                       tile_extraction=tiles), **Q)
    hs, hb = output_hashes(rs["out"]), output_hashes(rb["out"])
    assert all(hb.get(k) == v for k, v in hs.items() if k.endswith(".kmz") and "COMBINED" not in k)
    assert rb["ledger_ok"] and rb["statuses"]["checks"] == rs["statuses"]["checks"]
    passb = [r for r in rb["runtime"]["stages"] if r["stage"].startswith("4A")]
    kept = [r["facts"]["block definitions kept"] for r in passb]
    assert len(kept) == 2
    if tiles:
        # tiled: the base drawing holds texts and legend-window entities only; INSERTs / the LEADER travel in tiles,
        # each tile with the block definitions its own entities can use
        assert all(int(k.split(" of ")[0]) < 10 for k in kept)
    else:
        # whole batch: the batch with the LEADER keeps every definition (a leader can use arrow blocks through its
        # style); the other carries only what its entities use
        assert kept[0].split(" of ")[0] == kept[0].split(" of ")[1] and int(kept[1].split(" of ")[0]) < 10
    assert hb["traceability.csv"] == hs["traceability.csv"]  # every entity: same disposition, owned once


@pytest.mark.parametrize("tiles", [True, False])
def test_a_plate_larger_than_the_batch_size_is_reported_not_hidden(tmp_path, tiles):
    """A plate over the batch size says so: with tiles its reading is bounded but its outputs are built whole; without
    tiles the whole plate is loaded. Strict batches state what they leave out (never a 'complete' package)."""
    p = G.make_fixture(tmp_path / "big.dxf", entities=[lambda w, ox: G.polyline(w, G.zigzag(8000, ox))])
    rb = run(p, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.3, batched_combined=False,
                                                           tile_extraction=tiles), **Q)
    over = [i for i in rb["issues"] if i["what"].startswith("A batch is larger")]
    assert over and "this one plate is larger than the batch size" in over[0]["detail"]
    assert ("read in tiles" in over[0]["detail"] and "not streamed yet" in over[0]["fix"]) if tiles else "not implemented" in over[0]["fix"]
    files = rb["statuses"]["files"]
    assert not files["not_exported"]                                   # every plate was exported ...
    assert files["complete"] is False and "strict batches" in files["omitted"][0]   # ... but strict mode omits the combined set
