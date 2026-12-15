"""Review evidence made by the check (ibm_engine/review_evidence.py): facts, examples and bounded pictures for each
unknown signature, so rows can be reviewed before the first export without AutoCAD. The evidence is the same in
single-pass and batched mode, respects its bounds, reports ambiguity instead of hiding it, is not written into an
export, stops on cancel, and never changes the drawing."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import sys
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine import pipeline, review_evidence as RE  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402


@pytest.fixture(scope="module")
def drawing(tmp_path_factory):
    return SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path_factory.mktemp("ev") / "plan.dxf")))


def _check(dxf, out, mode="single", **kw):
    params = dataclasses.replace(DEFAULT, batched_mode=mode, batch_mb=0.05)
    res = pipeline.preflight(dxf, out, params=params, log=lambda s: None, **kw)
    d = Path(res["dir"])
    doc = json.loads((d / RE.FILE).read_text(encoding="utf-8")) if (d / RE.FILE).exists() else None
    return res, d, doc


def _by_layer(doc):
    return {ev["signature"]["layer"]: ev for ev in doc["rows"].values()}


def test_evidence_is_the_same_in_single_pass_and_batched_mode(drawing, tmp_path):
    _, d1, a = _check(drawing, tmp_path / "s", "single")
    _, d2, b = _check(drawing, tmp_path / "b", "batched")
    assert a["schema"] == RE.SCHEMA and a["source_sha256"] == hashlib.sha256(Path(drawing).read_bytes()).hexdigest()
    assert a["rows"] == b["rows"]
    ev = _by_layer(a)["MYSTERY"]
    assert ev["objects"] == 6 and ev["plates"] == {"1": 2, "2": 2, "3": 2}
    assert [e["letter"] for e in ev["examples"]] == ["A", "B", "C"] and len({e["plate"] for e in ev["examples"]}) == 3
    assert all(e["shape"] == "open line" and e["length_m"] and e["reason"] for e in ev["examples"])
    assert ev["ambiguity"] == [] and "limited to one plate kind" in ev["scope_note"]
    for d, doc in ((d1, a), (d2, b)):
        pics = [x["picture"] for e in doc["rows"].values() for x in e["examples"] + e["overviews"] if x["picture"]]
        assert pics and all((d / p).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for p in pics)
        meta = json.loads((d / "PREFLIGHT.json").read_text(encoding="utf-8"))
        assert meta["review_evidence"] == {"file": RE.FILE, "rows": 2, "pictures": len(pics)}


def test_objects_of_one_style_with_different_shapes_are_reported_as_ambiguous(tmp_path):
    dxf = SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path / "amb.dxf")))
    doc = ezdxf.readfile(dxf)
    doc.modelspace().add_lwpolyline([(60, 150), (90, 150), (90, 175), (60, 175)], close=True,
                                    dxfattribs={"layer": "MYSTERY", "color": 33})       # a closed outline, same style
    doc.saveas(dxf)
    _, _, ev_doc = _check(dxf, tmp_path / "out")
    ev = _by_layer(ev_doc)["MYSTERY"]
    assert ev["objects"] == 7
    assert any("different shapes" in a and "closed outline" in a and "open line" in a for a in ev["ambiguity"])
    shapes = {(v["plate_kind"], v["shape"]) for v in ev["variants"]}
    assert ("surface", "closed outline") in shapes and ("surface", "open line") in shapes
    closed = next(v for v in ev["variants"] if v["shape"] == "closed outline")
    assert closed["objects"] == 1 and closed["area_m2"][0] == pytest.approx(750.0)
    assert "closed outline" in {e["shape"] for e in ev["examples"]}      # the odd one out is shown, not averaged away


def test_pictures_stay_within_their_bounds_and_say_when_they_are_thinned(drawing, tmp_path, monkeypatch):
    monkeypatch.setattr(RE, "MAX_CONTEXT", 2)
    monkeypatch.setattr(RE, "MAX_MARKERS", 1)
    _, d, doc = _check(drawing, tmp_path / "thin")
    ev = _by_layer(doc)["MYSTERY"]
    assert any((e["picture_note"] or "").startswith("context thinned: 2 of") for e in ev["examples"])
    assert all(o["picture_note"] == "1 of 2 objects marked" for o in ev["overviews"])
    monkeypatch.setattr(RE, "MAX_ROWS_WITH_PICTURES", 0)
    _, d, doc = _check(drawing, tmp_path / "nopics")
    for ev in doc["rows"].values():
        assert ev["pictures"] == "none" and "pictures are made for the first 0 rows" in ev["pictures_note"]
        assert ev["examples"] and all(e["picture"] is None for e in ev["examples"])
    assert not (d / RE.FOLDER).exists()


def test_a_picture_that_cannot_be_drawn_is_explained_and_the_check_completes(drawing, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("renderer unavailable")
    monkeypatch.setattr(RE, "_example_picture", boom)
    res, d, doc = _check(drawing, tmp_path / "boom")
    ev = _by_layer(doc)["MYSTERY"]
    assert all(e["picture"] is None and "could not be drawn (RuntimeError: renderer unavailable)" in e["picture_note"]
               for e in ev["examples"])
    assert json.loads((d / "PREFLIGHT.json").read_text(encoding="utf-8"))["status"] == "completed"


def test_evidence_is_not_part_of_an_export_and_can_be_switched_off(drawing, tmp_path):
    R = pipeline.run(drawing, tmp_path / "exp", overlays=False, log=lambda s: None)
    out = Path(R["out"])
    assert not (out / RE.FILE).exists() and not (out / RE.FOLDER).exists()
    assert all("evidence" not in r for r in json.loads((out / "new_signatures.json").read_text(encoding="utf-8")))
    _, d, doc = _check(drawing, tmp_path / "off", evidence=False)
    assert doc is None and not (d / RE.FOLDER).exists()
    assert "review_evidence" not in json.loads((d / "PREFLIGHT.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_cancel_while_evidence_is_made_stops_the_check(drawing, tmp_path, monkeypatch, mode):
    class Cancelled(Exception):
        pass
    real = RE.build

    def build(*a, **k):
        def cancel():
            raise Cancelled("stop")
        return real(*a, **{**k, "cancel": cancel})
    monkeypatch.setattr(RE, "build", build)
    with pytest.raises(Cancelled):
        _check(drawing, tmp_path / "c", mode)
    (d,) = (tmp_path / "c" / "preflight").iterdir()
    meta = json.loads((d / "PREFLIGHT.json").read_text(encoding="utf-8"))
    assert meta["status"] == "cancelled" and "review evidence" in meta["stopped_while"]
    assert not (d / RE.FILE).exists() and not (d / "batch_work").exists()


def test_the_drawing_is_only_read(drawing, tmp_path):
    before = (Path(drawing).read_bytes(), Path(drawing).stat().st_mtime_ns)
    _check(drawing, tmp_path / "ro", "batched")
    assert (Path(drawing).read_bytes(), Path(drawing).stat().st_mtime_ns) == before


# ------------------------------------------------------------------ vertex limits (validation follow-up, 4 Dec 2026)
def _huge_unknown(path, vertices=120_000):
    """A plan whose first plate holds one enormous open polyline in a style nothing explains (layer ODDLINES,
    colour 33), plus two small objects of the same style."""
    import ibm_bigent as BIG
    return BIG.make_fixture(str(path), entities=[
        lambda w, ox: BIG.lwpolyline(w, BIG.zigzag(vertices, ox), layer="ODDLINES", color=33),
        lambda w, ox: BIG.lwpolyline(w, [(ox + 30, 30), (ox + 40, 34), (ox + 44, 50)], layer="ODDLINES", color=33),
        lambda w, ox: BIG.lwpolyline(w, [(ox + 60, 30), (ox + 70, 34), (ox + 74, 50)], layer="ODDLINES", color=33)])


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_a_huge_object_is_drawn_simplified_within_the_vertex_limits(tmp_path, mode):
    dxf = _huge_unknown(tmp_path / "huge.dxf")
    _, d, doc = _check(dxf, tmp_path / "out", mode)
    ev = _by_layer(doc)["ODDLINES"]
    assert doc["limits"]["object_vertices"] == RE.MAX_OBJECT_VERTICES
    drawn = [e["drawing"] for e in ev["examples"] if e.get("drawing")]
    assert drawn and all(x["vertices_drawn"] <= RE.MAX_PICTURE_VERTICES for x in drawn)
    huge = [e for e in ev["examples"] if (e.get("length_m") or 0) > 1000]
    assert huge, ev["examples"]                                    # the enormous line is one of the examples
    assert huge[0]["drawing"]["simplified"] >= 1 and "drawn simplified (not every vertex)" in huge[0]["picture_note"]
    assert huge[0]["drawing"]["vertices_drawn"] <= RE.MAX_OBJECT_VERTICES + 3 * (RE.MAX_OBJECT_VERTICES // 1000 + 2)
    assert (d / huge[0]["picture"]).is_file()


def test_objects_beyond_the_picture_vertex_limit_are_left_out_and_said(drawing, tmp_path, monkeypatch):
    monkeypatch.setattr(RE, "MAX_OBJECT_VERTICES", 4)
    monkeypatch.setattr(RE, "MAX_PICTURE_VERTICES", 6)
    _, d, doc = _check(drawing, tmp_path / "tight")
    notes = [e["picture_note"] or "" for ev in doc["rows"].values() for e in ev["examples"]]
    assert any("vertex limit reached:" in n and "object(s) not drawn" in n for n in notes), notes
    for ev in doc["rows"].values():
        for e in ev["examples"]:
            x = e["drawing"]
            assert x["objects_drawn"] + x["not_drawn_vertex_limit"] <= x["objects_in_window"]


def test_the_export_preview_still_draws_every_vertex():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    it = {"geoms": [("line", [(float(i), float(i % 7)) for i in range(50_000)]), ("point", [(1.0, 2.0)])]}
    fig, ax = plt.subplots()
    try:
        assert RE.plot_item(ax, it, "red", 1, 1) == (50_001, False)                    # no limit: as before
        assert RE.vertex_count(it) == 50_001
        n, simplified = RE.plot_item(ax, it, "red", 1, 1, max_vertices=1_000)
        assert simplified and n <= 1_003 and len(ax.lines[-2].get_xdata()) == n - 1
    finally:
        plt.close(fig)


@pytest.mark.parametrize("kind", ["long", "segments", "block"])
def test_vertex_limit_is_a_hard_total_across_all_paths(kind):
    class Axes:
        vertices = 0

        def plot(self, x, y, *args, **kwargs):
            self.vertices += len(x) if hasattr(x, "__len__") else 1

    if kind == "long":
        item = {"geoms": [("line", [(i, 0) for i in range(40_000)])]}
    elif kind == "segments":
        item = {"geoms": [("line", [(i, 0), (i, 1)]) for i in range(15_000)]}
    else:
        item = {"geoms": [("point", [(0, 0)])],
                "children": [{"kind": "line", "pts": [(i, 0), (i, 1)]} for i in range(15_000)]}
    ax = Axes()
    drawn, simplified = RE.plot_item(ax, item, "red", 1, 1, children=True, max_vertices=20_000)
    assert simplified and drawn == ax.vertices and drawn <= 20_000


def test_target_and_lease_cannot_exceed_a_smaller_picture_budget(drawing, tmp_path, monkeypatch):
    monkeypatch.setattr(RE, "MAX_OBJECT_VERTICES", 20_000)
    monkeypatch.setattr(RE, "MAX_PICTURE_VERTICES", 3)
    _, _, doc = _check(drawing, tmp_path / "small_budget")
    for ev in doc["rows"].values():
        for ex in ev["examples"]:
            assert ex["drawing"]["vertices_drawn"] <= 3


def test_overview_outlines_and_markers_share_the_picture_budget(tmp_path, monkeypatch):
    import math
    from types import SimpleNamespace
    from shapely.geometry import Polygon
    ring = [(math.cos(i / 100 * 2 * math.pi), math.sin(i / 100 * 2 * math.pi)) for i in range(100)]
    drawing = SimpleNamespace(plates={"p": {"plate_no": "3", "title": "Surface", "kind": "surface",
                                             "region": Polygon(ring), "lease_ring": ring}})
    items = SimpleNamespace(by_h={str(i): {"_box": (0, 0, 1, 1)} for i in range(3)})
    actual = []
    monkeypatch.setattr(RE, "MAX_OBJECT_VERTICES", 4)
    monkeypatch.setattr(RE, "MAX_PICTURE_VERTICES", 10)
    monkeypatch.setattr(RE, "_save", lambda fig, *args: actual.append(sum(len(l.get_xdata()) for l in fig.axes[0].lines)))
    result = RE._overview_picture(drawing, items, "p", list(items.by_h),
                                  [{"window": [0, 0, 1, 1], "letter": "A"}], tmp_path, "test")
    assert actual[0] <= 10
    assert "vertex budget" in result["picture_note"]


def test_every_review_picture_has_a_detailed_copy(drawing, tmp_path):
    _, d, doc = _check(drawing, tmp_path / "out")
    pics = [x["picture"] for ev in doc["rows"].values() for x in ev["examples"] + ev["overviews"] if x.get("picture")]
    assert pics
    for rel in pics:
        small, large = d / rel, d / RE.large_name(rel)
        assert large.is_file() and large.stat().st_size > small.stat().st_size


# ------------------------------------------------------------------ labels across batches (validation 4-7 Dec 2026)
def test_example_labels_agree_in_pictures_metadata_and_overviews_across_batches(drawing, tmp_path, monkeypatch):
    """Strict batches put each plate in its own batch, so one style is found three times. Each batch used to draw its
    first example as 'A' and the merge relettered the kept examples and dropped others, whose boxes stayed on the
    overview maps. Labels are now given once and kept: every label drawn is the label in the metadata."""
    drawn_examples, drawn_boxes = {}, []
    real_ex, real_ov = RE._example_picture, RE._overview_picture

    def ex(D, P, pk, target, key, win, near, e, folder, sid):
        drawn_examples[(sid, e["handle"])] = e["letter"]
        return real_ex(D, P, pk, target, key, win, near, e, folder, sid)

    def ov(D, P, pk, handles, examples, folder, sid):
        drawn_boxes.extend((sid, e["handle"], e["letter"]) for e in examples)
        return real_ov(D, P, pk, handles, examples, folder, sid)
    monkeypatch.setattr(RE, "_example_picture", ex)
    monkeypatch.setattr(RE, "_overview_picture", ov)
    params = dataclasses.replace(DEFAULT, batched_mode="batched", batched_combined=False, batch_mb=0.01)
    res = pipeline.preflight(drawing, tmp_path / "out", params=params, log=lambda s: None)
    d = Path(res["dir"])
    assert len(json.loads((d / "PREFLIGHT.json").read_text(encoding="utf-8"))["batches"]) == 3
    doc = json.loads((d / RE.FILE).read_text(encoding="utf-8"))
    for sid, ev in doc["rows"].items():
        meta = {e["handle"]: e["letter"] for e in ev["examples"]}
        for (s, h), letter in drawn_examples.items():
            if s == sid:
                assert meta.get(h) == letter, (h, letter, meta)                   # picture label = metadata label
        for s, h, letter in drawn_boxes:
            if s == sid:
                assert meta.get(h) == letter, (h, letter, meta)                   # overview box = metadata label
        assert len(set(meta.values())) == len(meta)                              # unique within the row
        assert sorted(meta.values()) == [RE.label(i) for i in range(len(meta))]  # A, B, C … without gaps
        assert len(meta) <= RE.MAX_EXAMPLES_TOTAL and len(ev["overviews"]) <= RE.MAX_OVERVIEWS_TOTAL
    mystery = _by_layer(doc)["MYSTERY"]
    assert len(mystery["examples"]) == 6 and {e["plate"] for e in mystery["examples"]} == {"1", "2", "3"}


def test_a_single_pass_check_keeps_labels_a_b_c(drawing, tmp_path):
    _, _, doc = _check(drawing, tmp_path / "s", "single")
    for ev in doc["rows"].values():
        assert [e["letter"] for e in ev["examples"]] == [RE.label(i) for i in range(len(ev["examples"]))]
        assert len(ev["examples"]) <= RE.MAX_EXAMPLES and len(ev["overviews"]) <= RE.MAX_OVERVIEWS
