"""Batched (bounded-memory) mode: same outputs as a single pass, every entity owned once, bounded batches,
cancellation, automatic switch by file size."""
import dataclasses
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ibm_synth as S  # noqa: E402
from ibm_engine.checks import output_hashes  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402

Q = dict(log=lambda s: None, overlays=False)


def _modes(tmp_path, dxf, **batched):
    rs = run(dxf, tmp_path / "single", params=dataclasses.replace(DEFAULT, batched_mode="single"), **Q)
    rb = run(dxf, tmp_path / "batched", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.001, **batched), **Q)
    return rs, rb, output_hashes(rs["out"]), output_hashes(rb["out"])


def test_batched_output_is_byte_identical_to_single_pass(tmp_path):
    rs, rb, hs, hb = _modes(tmp_path, S.make_plan(str(tmp_path / "p.dxf")))
    top = {k: v for k, v in hb.items() if not k.startswith("batches/")}
    assert hs == top                                        # every KMZ, shapefile zip and traceability.csv
    assert rb["mode"] == "batched" and rb["ledger_ok"] and rb["verdict"] == rs["verdict"]
    assert rb["statuses"]["checks"] == rs["statuses"]["checks"] and rb["statuses"]["files"]["complete"]
    m = json.loads((Path(rb["out"]) / "run_manifest.json").read_text(encoding="utf-8"))
    assert m["mode"] == "batched" and m["input_sha256"] == json.loads((Path(rs["out"]) / "run_manifest.json").read_text(encoding="utf-8"))["input_sha256"]


def test_strict_batches_hold_one_plate_each_and_say_what_is_missing(tmp_path):
    rs, rb, hs, hb = _modes(tmp_path, S.make_plan(str(tmp_path / "p.dxf")), batched_combined=False)
    assert [len(b["plates"]) for b in rb["runtime"]["batches"]] == [1, 1, 1]
    plate_kmz = [k for k in hs if k.endswith(".kmz") and "COMBINED" not in k]
    assert plate_kmz and all(hb[k] == hs[k] for k in plate_kmz)
    for k in ("SHAPEFILES/Lease_Boundary.zip", "SHAPEFILES/Lease_Pillars.zip", "traceability.csv"):
        assert hb[k] == hs[k]
    assert not any("COMBINED" in k or "Working_Year" in k for k in hb)
    assert any("Combined KMZ and year shapefiles not produced" in i["what"] for i in rb["issues"])


def test_batched_ledger_owns_every_entity_once_including_entities_outside_all_frames(tmp_path):
    import ezdxf
    dxf = S.make_plan(str(tmp_path / "o.dxf"))
    doc = ezdxf.readfile(dxf)
    far = doc.modelspace().add_line((50000, 50000), (50010, 50010)).dxf.handle          # outside every frame
    doc.saveas(dxf)
    rb = run(dxf, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.001, batched_combined=False), **Q)
    assert rb["ledger_ok"]
    rows = (Path(rb["out"]) / "traceability.csv").read_text(encoding="utf-8")
    assert f",{far}," in rows and "OUTSIDE" in rows


def test_batched_run_can_be_cancelled_and_cleans_its_temporary_files(tmp_path):
    dxf = S.make_plan(str(tmp_path / "c.dxf"))

    class CancelledError(Exception):
        pass
    n = {"i": 0}

    def cancel():
        n["i"] += 1
        if n["i"] > 2:
            raise CancelledError("cancelled")
    with pytest.raises(CancelledError) as ei:
        run(dxf, tmp_path / "out", cancel=cancel, params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.001), **Q)
    job = Path(ei.value.job_dir)
    assert json.loads((job / "job.json").read_text(encoding="utf-8"))["status"] == "cancelled"
    assert not (job / "batch_work").exists() and not (tmp_path / "out" / "CURRENT.json").exists()


def test_mode_is_chosen_by_size_and_recorded(tmp_path):
    dxf = S.make_plan(str(tmp_path / "m.dxf"))
    r1 = run(dxf, tmp_path / "a", **Q)                                                   # small file: single pass
    r2 = run(dxf, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_above_mb=0.0), **Q)
    j1 = json.loads((Path(r1["job_dir"]) / "job.json").read_text(encoding="utf-8"))
    j2 = json.loads((Path(r2["job_dir"]) / "job.json").read_text(encoding="utf-8"))
    assert j1["mode"] == "single-pass" and j2["mode"] == "batched"


def test_large_synthetic_plan_batches_stay_under_the_limit(tmp_path):
    """A plan made large with contour polylines: with a 0.5 MB batch limit and strict batches every batch is
    under the limit, the plate KMZs equal the single-pass ones, and the index boxes of the fast path equal ezdxf's."""
    dxf = S.make_large_plan(str(tmp_path / "large.dxf"), contours_per_plate=600, plates=S.LARGE_PLATES[:4])
    rs = run(dxf, tmp_path / "s", params=dataclasses.replace(DEFAULT, batched_mode="single"), **Q)
    rb = run(dxf, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.5, batched_combined=False), **Q)
    bs = rb["runtime"]["batches"]
    assert len(bs) == 4 and all(not b["over_budget"] and b["source_mb"] <= 0.5 for b in bs)
    hs, hb = output_hashes(rs["out"]), output_hashes(rb["out"])
    assert all(hb[k] == v for k, v in hs.items() if k.endswith(".kmz") and "COMBINED" not in k)
    from ibm_engine import large as L
    ix = L.build_index(dxf, tmp_path, None, lambda s: None)
    fast = {h: (x0, y0, x1, y1) for h, x0, y0, x1, y1 in ix.db.execute("SELECT handle, x0, y0, x1, y1 FROM ents WHERE parsed = 2")}
    assert len(fast) > 2000
    import ezdxf
    from ezdxf import bbox
    doc = ezdxf.readfile(dxf)
    for h, b in list(fast.items())[::97]:
        e = doc.entitydb[h]
        if e.dxftype() in ("TEXT", "MTEXT"):
            continue
        ex = bbox.extents([e], fast=True)
        assert abs(ex.extmin.x - b[0]) < 1e-6 and abs(ex.extmax.y - b[3]) < 1e-6


# ------------------------------------------------------------------ v5 review: Windows operational issues
class _Tracker:
    """Records every SQLite connection the batched mode opens, so a test can prove it was closed
    (on Windows an open connection keeps the file locked and the cleanup fails)."""

    def __init__(self, real):
        self.real, self.conns = real, []

    def __call__(self, *a, **k):
        c = self.real(*a, **k)
        self.conns.append(c)
        return c

    def all_closed(self):
        import sqlite3
        for c in self.conns:
            try:
                c.execute("SELECT 1")
                return False
            except sqlite3.ProgrammingError:
                pass
        return bool(self.conns)


@pytest.mark.parametrize("cancel_at", ["scan", "global", "pass_b"])
def test_cancel_closes_the_index_and_removes_temporary_files(tmp_path, monkeypatch, cancel_at):
    from ibm_engine import large as L
    import sqlite3
    tr = _Tracker(sqlite3.connect)
    monkeypatch.setattr(L.sqlite3, "connect", tr)
    monkeypatch.setattr(L, "CANCEL_EVERY", 2048)                 # check cancellation every 2 KB while scanning
    dxf = S.make_plan(str(tmp_path / "c.dxf"))
    where = {"stage": None}
    real_build, real_global, real_pass_b = L.DXFIndex.build, L.global_analysis, L.pass_b

    def build(self):
        where["stage"] = "scan"
        return real_build(self)

    def glob_(*a, **k):
        where["stage"] = "global"
        return real_global(*a, **k)

    def pass_b(*a, **k):
        where["stage"] = "pass_b"
        return real_pass_b(*a, **k)
    monkeypatch.setattr(L.DXFIndex, "build", build)
    monkeypatch.setattr(L, "global_analysis", glob_)
    monkeypatch.setattr(L, "pass_b", pass_b)

    class CancelledError(Exception):
        pass
    seen = {"n": 0}

    def cancel():
        if where["stage"] == cancel_at:
            seen["n"] += 1
            if seen["n"] >= 2:
                raise CancelledError("cancelled by the user")
    with pytest.raises(CancelledError) as ei:
        run(dxf, tmp_path / "out", cancel=cancel, params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.001), **Q)
    job = Path(ei.value.job_dir)
    assert where["stage"] == cancel_at
    assert json.loads((job / "job.json").read_text(encoding="utf-8"))["status"] == "cancelled"
    assert tr.all_closed(), "the SQLite index was left open"
    assert not (job / "batch_work").exists()


def test_paper_space_is_not_counted_in_batched_mode_either(tmp_path):
    """The single pass reads model space only; batched mode used to index paper-space entities of the ENTITIES
    section and wrote extra traceability rows. Both modes now give the same traceability."""
    import ezdxf
    dxf = str(tmp_path / "ps.dxf")
    S.make_plan(dxf)
    doc = ezdxf.readfile(dxf)
    doc.paperspace().add_line((0, 0), (100, 50))
    doc.paperspace().add_text("SHEET NOTE", dxfattribs={"insert": (10, 10)})
    doc.saveas(dxf)
    rs, rb, hs, hb = _modes(tmp_path, dxf)
    assert hs["traceability.csv"] == hb["traceability.csv"]
    assert {k: v for k, v in hb.items() if not k.startswith("batches/")} == hs
    assert rb["runtime"]["index"]["paper_space_entities_not_indexed"] == 2


def test_memory_is_measured_and_never_reported_as_zero(tmp_path):
    from ibm_engine import memory
    assert memory.rss_mb() and memory.rss_mb() > 10 and memory.peak_mb() and memory.peak_mb() >= memory.rss_mb() * 0.5
    with memory.Sampler(interval=0.01) as s:
        x = [0] * 3_000_000
        del x
    assert s.peak_mb and s.peak_mb > 10
    rb = run(S.make_plan(str(tmp_path / "m.dxf")), tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched"), **Q)
    rows = rb["runtime"]["stages"]
    assert rows and all(r["stage_peak_mb"] and r["stage_peak_mb"] > 0 and r["process_peak_mb"] and r["rss_before_mb"] for r in rows)
    if sys.platform in ("win32", "linux"):                 # private memory: commit charge / RssAnon
        assert all(r["private_after_mb"] and r["private_after_mb"] > 0 and r["stage_private_peak_mb"] for r in rows)
    rs = run(S.make_plan(str(tmp_path / "n.dxf")), tmp_path / "s", **Q)
    assert rs["runtime"]["peak_rss_mb"] and rs["runtime"]["peak_rss_mb"] > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only: K32GetProcessMemoryInfo")
def test_windows_memory_counters():
    from ibm_engine import memory
    ws, peak, commit, peak_commit = memory._windows_counters()
    assert ws > 10 * 2 ** 20 and peak >= ws
    assert commit > 10 * 2 ** 20 and peak_commit >= commit           # private memory (commit charge)
    assert memory.private_mb() > 10 and memory.peak_private_mb() >= memory.private_mb()


def test_probe_stops_after_a_stage_and_reports_plates_and_memory(tmp_path):
    from ibm_engine import large as L
    dxf = S.make_large_plan(str(tmp_path / "pl.dxf"), contours_per_plate=200, plates=S.LARGE_PLATES[:3])
    rep = L.probe(dxf, tmp_path / "probe", until="plan", params=dataclasses.replace(DEFAULT, batch_mb=0.2), log=lambda s: None)
    assert rep["status"] == "completed" and [r["stage"][:1] for r in rep["stages"]] == ["1", "3"]
    assert len(rep["plan"]["plate_source_mb"]) == 3 and rep["plan"]["batches"]
    assert all(r["stage_peak_mb"] for r in rep["stages"]) and rep["index"]["scan_mb_per_s"]
    assert (tmp_path / "probe" / "PROBE_REPORT.md").exists() and not list((tmp_path / "probe").glob("probe_work_*"))


def test_index_matches_ezdxf_for_polylines_polyface_and_bulges(tmp_path):
    """The tag-level POLYLINE path (most of a large file's bytes can be VERTEX records) gives the same handles,
    layers and boxes as ezdxf, bulges included."""
    import ezdxf
    from ezdxf import bbox
    from ibm_engine import large as L
    doc = ezdxf.new("R2013")
    msp = doc.modelspace()
    p2 = msp.add_polyline2d([(i, (i % 7) * 3.0) for i in range(3000)], dxfattribs={"layer": "CONT"})
    p3 = msp.add_polyline3d([(i, -i, i * 0.1) for i in range(50)])
    pf = msp.add_polyface()
    pf.append_face([(100, 100, 0), (110, 100, 0), (110, 120, 0)])
    pf.append_face([(110, 120, 0), (100, 130, 0), (90, 115, 0)])
    bul = msp.add_polyline2d([(0, 0), (10, 0), (10, 10)])
    bul.vertices[0].dxf.bulge = 1.0
    msp.add_lwpolyline([(0, 0), (5, 5), (9, 0)])
    paper = doc.paperspace().add_polyline2d([(0, 0), (1, 1)])
    doc.saveas(tmp_path / "pl.dxf")
    ix = L.build_index(str(tmp_path / "pl.dxf"), tmp_path, None, lambda s: None)
    rows = {h: (layer, (x0, y0, x1, y1), parsed) for h, layer, x0, y0, x1, y1, parsed in ix.db.execute("SELECT handle, layer, x0, y0, x1, y1, parsed FROM ents")}
    ix.close()
    assert paper.dxf.handle not in rows and len(rows) == 5
    for e in (p2, p3, pf):
        b = bbox.extents([e], fast=True)
        layer, box_, parsed = rows[e.dxf.handle]
        assert parsed == 2 and layer == e.dxf.layer
        assert abs(box_[0] - b.extmin.x) < 1e-9 and abs(box_[1] - b.extmin.y) < 1e-9 and abs(box_[2] - b.extmax.x) < 1e-9 and abs(box_[3] - b.extmax.y) < 1e-9
    assert rows[bul.dxf.handle][2] == 2                    # bulge: streamed too (exact arc box)
    assert rows[bul.dxf.handle][1][1] <= -5.0              # the semicircle under the chord (radius 5) is inside the box


def test_a_cancelled_probe_reports_the_interrupted_stage_and_leaves_no_work_folder(tmp_path, monkeypatch):
    from ibm_engine import large as L
    monkeypatch.setattr(L, "CANCEL_EVERY", 4096)
    dxf = S.make_large_plan(str(tmp_path / "pc.dxf"), contours_per_plate=300, plates=S.LARGE_PLATES[:2])
    n = {"i": 0}

    class CancelledError(Exception):
        pass

    def cancel():
        n["i"] += 1
        if n["i"] > 20:
            raise CancelledError("stop")
    rep = L.probe(dxf, tmp_path / "pr", until="plan", log=lambda s: None, cancel=cancel)
    assert rep["status"] == "cancelled" and rep["stages"] and rep["stages"][-1]["stage"].endswith("INTERRUPTED")
    assert rep["stages"][-1]["stage_peak_mb"] and not list((tmp_path / "pr").glob("probe_work_*"))
    assert rep["last_progress"] and "Last progress before it stopped" in (tmp_path / "pr" / "PROBE_REPORT.md").read_text(encoding="utf-8")


BATCH_ONLY = {"A batch is larger than the batch size limit", "Year plates checked in separate batches",
              "Combined KMZ and year shapefiles not produced (batched_combined = False)"}


@pytest.mark.parametrize("combined", [True, False])
def test_batched_export_lists_whole_drawing_items_once_as_a_single_pass_does(tmp_path, combined):
    """Each batch saw only its share of the drawing: '9 of 9 map entities are on layer 0' (the bulk is read in tiles,
    outside a plate's raw list) instead of 43 of 43, and 'Year plate missing: I' from a strict batch holding year II.
    Whole-drawing items now come from every batch's facts, are listed once and lead the merged DWG corrections."""
    dxf = S.make_plan(str(tmp_path / "w.dxf"))
    rs = run(dxf, tmp_path / "s", params=dataclasses.replace(DEFAULT, batched_mode="single"), **Q)
    rb = run(dxf, tmp_path / "b", params=dataclasses.replace(DEFAULT, batched_mode="batched", batch_mb=0.001,
                                                              batched_combined=combined), **Q)

    def key(i):
        return (i["flag"], i["what"], i["where"], i["detail"])
    assert sorted(key(i) for i in rb["issues"] if i["what"] not in BATCH_ONLY) == sorted(map(key, rs["issues"]))
    assert any(i["what"] == "Year plates checked in separate batches" for i in rb["issues"]) is (not combined)
    layer0 = next(i for i in rs["issues"] if i["what"] == "Drafting standard: features are not on named layers")
    text = (Path(rb["out"]) / "DWG_CORRECTIONS.md").read_text(encoding="utf-8")
    assert text.count(layer0["detail"]) == 1 and text.index("whole drawing") < text.index("<!-- batch 1")
