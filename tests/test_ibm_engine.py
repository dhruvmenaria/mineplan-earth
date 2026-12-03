"""Deterministic IBM engine (ibm_engine/): synthetic plans + optional ML 242/2009 regression.

Set IBM_ML242_DXF to the ML 242/2009 DXF to run the regression test against the session-1 figures.
Put approved submissions in tests/golden/<mine>/ (input.dxf + approved.kmz) to run the golden set.
"""
import json
import math
import os
import random
import sys
import zipfile
from pathlib import Path

import pytest
from shapely.geometry import Polygon
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ibm_synth as S  # noqa: E402
from ibm_engine import checks, golden, rulebook  # noqa: E402
from ibm_engine.kml import kml_geoms, parse_coords, read_kmz  # noqa: E402
from ibm_engine.pipeline import analyse, determinism_check, load_rules, run  # noqa: E402
from ibm_engine.report import check_issues, collect_issues, verdict  # noqa: E402
from ibm_engine.util import parse_year_label  # noqa: E402
import ezdxf  # noqa: E402

QUIET = dict(log=lambda s: None, overlays=False)


def _run(tmp_path, name, **kw):
    dxf = S.make_plan(str(tmp_path / f"{name}.dxf"), **kw)
    return run(dxf, tmp_path / f"out_{name}", **QUIET)


def _lease_lonlat(kmz):
    _, txt = read_kmz(kmz)
    _, geoms = kml_geoms(txt)
    for name, tag, rings, _, desc, _ in geoms:
        if tag == "Polygon" and name == "LEASE BOUNDARY":
            return parse_coords(rings[0])[:-1]
    raise AssertionError("no lease polygon")


def _corner_error_m(kmz, truth):
    tf = Transformer.from_crs(4326, S.EPSG, always_xy=True)
    got = [tf.transform(*p) for p in _lease_lonlat(kmz)]
    want = [tf.transform(*p) for p in truth]
    return max(min(math.dist(g, w) for g in got) for w in want)


def _all_ok(R):
    c8 = R["checks8"]
    assert all(v["ok"] for v in c8["conservation"].values()), c8["conservation"]
    assert all(v["ok"] for v in c8["roundtrip"].values()), {k: v["fails"][:3] for k, v in c8["roundtrip"].items()}
    assert c8["projection"]["ok"] and c8["area"]["ok"] and c8["area"]["title_ok"]
    for pk, k in R["kmz"].items():
        bad = [n for n, v in k["checks"].items() if not (v is True or (isinstance(v, tuple) and v[0]))]
        assert not bad, (pk, bad)


def test_basic_plan_converts_every_plate_and_passes_two_way_checks(tmp_path):
    R = _run(tmp_path, "basic")
    assert R["verdict"] == "YELLOW"          # only drafting-standard notes, nothing red
    assert len(R["kmz"]) == 3 and R.get("combined")
    _all_ok(R)
    assert abs(R["shp"]["areas"]["Lease_Boundary"] - 4.1455) < 0.001
    assert abs(R["shp"]["areas"]["Working_Year1"] - 0.2998) < 0.001
    assert abs(R["shp"]["areas"]["Working_Year2"] - 0.3002) < 0.001
    for pk, k in R["kmz"].items():
        assert _corner_error_m(k["path"], S.true_lonlat()) < 0.2       # printed seconds have 0.01" (0.3 m) resolution
    out = Path(R["kmz"][next(iter(R["kmz"]))]["path"]).parents[1]
    for f in ("QA_REPORT.md", "DWG_CORRECTIONS.md", "traceability.csv", "run_manifest.json", "mapping_draft.json", "new_signatures.json"):
        assert (out / f).exists(), f
    zips = sorted(p.name for p in (out / "SHAPEFILES").glob("*.zip"))
    assert zips == ["Dump_Year1.zip", "Lease_Boundary.zip", "Lease_Pillars.zip", "Working_Year1.zip", "Working_Year2.zip"]
    with zipfile.ZipFile(out / "SHAPEFILES" / "Lease_Boundary.zip") as z:
        assert sorted(n.rsplit(".", 1)[1] for n in z.namelist()) == ["cpg", "dbf", "prj", "shp", "shx"]


@pytest.mark.parametrize("name,kw", [
    ("rot25", dict(rot_deg=25)),                                 # drawing north 25° off grid north
    ("mm", dict(units=1000)),                                    # drawn in millimetres
    ("plate_rot", dict(rotate_plate_deg=30)),                    # one plate's map rotated on its sheet
    ("mm_rot", dict(units=1000, rot_deg=40, rotate_plate_deg=-20)),
])
def test_variants_give_the_same_ground_positions_and_areas(tmp_path, name, kw):
    R = _run(tmp_path, name, **kw)
    assert R["verdict"] == "YELLOW"
    _all_ok(R)
    assert len(R["kmz"]) == 3
    assert abs(R["shp"]["areas"]["Working_Year1"] - 0.2998) < 0.001
    for k in R["kmz"].values():
        assert _corner_error_m(k["path"], S.true_lonlat(kw.get("rot_deg", 0))) < 0.2


@pytest.mark.parametrize("rot", [0, -12])
def test_drawing_already_in_utm(tmp_path, rot):
    R = _run(tmp_path, f"utm{rot}", utm=True, rot_deg=rot, plates=("SURFACE PLAN",))
    _all_ok(R)
    k = next(iter(R["kmz"].values()))
    assert _corner_error_m(k["path"], S.true_lonlat(rot)) < 0.2


def test_shifted_pillar_letters_are_red_and_explained(tmp_path):
    R = _run(tmp_path, "shift", shift_letters=True)
    assert R["verdict"] == "RED"
    red = [i for i in R["issues"] if i["flag"] == "🔴"]
    assert red and "do not pair up" in red[0]["what"]
    # the geometry is still placed by the best pairing (the drawing itself is right)
    k = next(iter(R["kmz"].values()))
    assert _corner_error_m(k["path"], S.true_lonlat()) < 0.2
    assert "RED" in (Path(k["path"]).parents[1] / "QA_REPORT.md").read_text(encoding="utf-8")


def test_same_input_gives_byte_identical_outputs(tmp_path):
    dxf = S.make_plan(str(tmp_path / "det.dxf"))
    res = determinism_check(dxf, tmp_path / "a", tmp_path / "b", log=lambda s: None)
    assert res["ok"], res["different"]
    assert res["files"] >= 10


def test_kruger_series_matches_pyproj():
    rnd = random.Random(7)
    for _ in range(200):
        lon, lat = rnd.uniform(68, 97), rnd.uniform(7, 36)
        zone = int((lon + 180) // 6) + 1
        e1, n1 = Transformer.from_crs(4326, 32600 + zone, always_xy=True).transform(lon, lat)
        e2, n2 = checks.kruger_utm(lon, lat, zone)
        assert math.hypot(e1 - e2, n1 - n2) < 0.001


def test_rule_library_decision_resolves_an_unknown_signature(tmp_path):
    dxf = S.make_plan(str(tmp_path / "rule.dxf"))
    doc = ezdxf.readfile(dxf)
    doc.modelspace().add_lwpolyline([(150, 30), (170, 30), (170, 45)], dxfattribs={"color": 30})   # orange stray line, no swatch
    doc.saveas(dxf)
    D, C = analyse(dxf, log=lambda s: None)
    it = [x for x in C.items["SURFACE_PLAN"] if x["aci"] == 30][0]
    assert it["feat"] == "UNRESOLVED"
    rules = load_rules()
    sig = {"type": it["t"], "layer": it["layer"], "aci": it["aci"], "true_color": it["sig"].get("true_color"),
           "lt_class": it["sig"]["lt_class"], "pattern": None, "block": None}
    with pytest.raises(ValueError):                                   # drawing scope needs the drawing's hash
        rulebook.add_decision(rules, sig, "FENCE", "test QP", "2026-11-30")
    assert rulebook.add_decision(rules, sig, "FENCE", "test QP", "2026-11-30", source_sha256=D.sha256)
    rp = tmp_path / "rules.json"
    rulebook.save(rules, rp)
    D2, C2 = analyse(dxf, rules=str(rp), log=lambda s: None)
    it2 = [x for x in C2.items["SURFACE_PLAN"] if x["aci"] == 30][0]
    assert it2["feat"] == "FENCE" and it2["step"] == "1t" and "test QP" in it2["note"]
    # the same signature in ANOTHER drawing is not touched by a drawing-scope decision
    other = S.make_plan(str(tmp_path / "other.dxf"), ml="77/2021")
    doc2 = ezdxf.readfile(other)
    doc2.modelspace().add_lwpolyline([(150, 30), (170, 30), (170, 45)], dxfattribs={"color": 30})
    doc2.saveas(other)
    D3, C3 = analyse(other, rules=str(rp), log=lambda s: None)
    assert [x for x in C3.items["SURFACE_PLAN"] if x["aci"] == 30][0]["feat"] == "UNRESOLVED"
    with pytest.raises(ValueError):
        rulebook.add_decision(rules, sig, "NOT_A_FEATURE", "x", scope="template")


def test_template_decision_never_overrides_the_plates_own_index(tmp_path):
    dxf = S.make_plan(str(tmp_path / "idx.dxf"))
    D, C = analyse(dxf, log=lambda s: None)
    pit = [x for x in C.items["SURFACE_PLAN"] if x["feat"] == "PIT"][0]
    rules = load_rules()
    sig = {"type": pit["t"], "layer": pit["layer"], "aci": pit["aci"], "true_color": None, "lt_class": pit["sig"]["lt_class"],
           "pattern": None, "block": None}
    rulebook.add_decision(rules, sig, "FENCE", "someone", "2026-11-30", scope="template")
    rp = tmp_path / "rules.json"
    rulebook.save(rules, rp)
    D2, C2 = analyse(dxf, rules=str(rp), log=lambda s: None)
    assert [x for x in C2.items["SURFACE_PLAN"] if x["h"] == pit["h"]][0]["feat"] == "PIT"
    assert any("conflicts with this plate's index" in d["text"] for d in D2.decisions)


def test_golden_compare_scores_identical_kmz_as_full_match(tmp_path):
    R = _run(tmp_path, "gold")
    k = next(iter(R["kmz"].values()))["path"]
    res = golden.compare(k, k)
    assert res["score_pct"] == 100.0 and res["missing"] == 0 and res["extra"] == 0


def test_binary_or_missing_file_gives_plain_message(tmp_path):
    from ibm_engine.source import EngineError
    p = tmp_path / "bin.dxf"
    p.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 50)
    with pytest.raises(EngineError, match="binary DXF"):
        analyse(str(p), log=lambda s: None)
    with pytest.raises(EngineError, match="not found"):
        analyse(str(tmp_path / "missing.dxf"), log=lambda s: None)


ML242 = os.environ.get("IBM_ML242_DXF")


@pytest.mark.skipif(not ML242 or not Path(ML242).exists(), reason="set IBM_ML242_DXF to the ML 242/2009 DXF")
def test_ml242_regression(tmp_path):
    R = run(ML242, tmp_path / "ml242", **QUIET)
    assert R["verdict"] == "RED"                                   # pillar letters / coordinates shifted by one
    assert len(R["kmz"]) == 11 and R.get("combined")
    _all_ok(R)
    a = R["shp"]["areas"]
    for key, want in {"Working_Year1": 0.5342, "Working_Year2": 0.3771, "Working_Year3": 0.5883, "Working_Year4": 0.1266,
                      "Working_Year5": 0.8101, "Dump_Year1": 0.0192, "Dump_Year5": 0.0952}.items():
        assert abs(a[key] - want) < 0.00051, key
    assert abs(R["unassigned_m2"] / 10000 - 0.4567) < 0.001
    assert abs(R["checks8"]["area"]["title_diff_pct"]) < 0.5


GOLDEN = Path(__file__).resolve().parent / "golden"


@pytest.mark.parametrize("case", sorted(p for p in GOLDEN.glob("*") if (p / "input.dxf").exists() and (p / "approved.kmz").exists()) or [None])
def test_golden_set(tmp_path, case):
    if case is None:
        pytest.skip("no golden cases in tests/golden/")
    R = run(case / "input.dxf", tmp_path / case.name, **QUIET)
    best = max((golden.compare(k["path"], case / "approved.kmz") for k in list(R["kmz"].values()) + ([R["combined"]] if R.get("combined") else [])),
               key=lambda r: r["score_pct"])
    floor = json.loads((case / "score.json").read_text())["score_pct"] if (case / "score.json").exists() else 90.0
    assert best["score_pct"] >= floor, best


# ---------------------------------------------------------------- findings of the independent review (30 Nov 2026)
def _probe(tmp_path):
    dxf = S.make_plan(str(tmp_path / "probe.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    h = {"cross": msp.add_line((100, 100), (100, 400)).dxf.handle,            # crosses the map edge; bbox centre outside
         "outside": msp.add_point((-80, -80)).dxf.handle}                      # inside the frame, outside the map
    blk = doc.blocks.new("MYSTERY")
    blk.add_lwpolyline([(0, 0), (30, 5), (45, 40)], dxfattribs={"color": 0})   # BYBLOCK colour
    h["block"] = msp.add_blockref("MYSTERY", (40, 120), dxfattribs={"rotation": 30, "xscale": 1.5, "yscale": 1.5, "color": 30}).dxf.handle
    h["face"] = msp.add_3dface([(150, 150), (160, 150), (160, 160), (150, 160)]).dxf.handle
    h["ray"] = msp.add_ray((50, 50, 0), (1, 0, 0)).dxf.handle
    h["zero"] = msp.add_line((70, 70), (70, 70)).dxf.handle
    doc.saveas(dxf)
    return dxf, h


def test_every_source_entity_is_accounted_for_and_crossing_lines_are_kept(tmp_path):
    dxf, h = _probe(tmp_path)
    R = run(dxf, tmp_path / "out", **QUIET)
    D, C = analyse(dxf, log=lambda s: None)
    led = R["checks8"]["conservation"]["_ledger"]
    assert led["ok"] and led["entities"] == len(list(ezdxf.readfile(dxf).modelspace()))
    items = {it["h"]: it for it in C.items["SURFACE_PLAN"]}
    assert D.ledger[h["cross"]]["disposition"] == "map" and h["cross"] in items          # real geometry decides, not the bbox centre
    assert D.ledger[h["outside"]]["disposition"] == "sheet" and D.ledger[h["outside"]]["reason"]
    rows = (Path(R["out"]) / "traceability.csv").read_text(encoding="utf-8")
    assert all(f",{x}," in rows for x in h.values())                                     # one row for every handle


def test_unknown_block_keeps_its_geometry(tmp_path):
    dxf, h = _probe(tmp_path)
    R = run(dxf, tmp_path / "out", **QUIET)
    _, txt = read_kmz(R["kmz"]["SURFACE_PLAN"]["path"])
    _, geoms = kml_geoms(txt)
    mine = [(tag, rings) for name, tag, rings, _, desc, _ in geoms if f"DXF handle {h['block']}," in desc]
    assert mine and all(tag == "LineString" for tag, _ in mine)
    assert len(parse_coords(mine[0][1][0])) == 3                                         # the 3-vertex polyline, not a point
    assert all(v["ok"] for v in R["checks8"]["roundtrip"].values())                      # compared with the true block geometry


def test_faces_are_drawn_unsupported_is_not_called_empty(tmp_path):
    dxf, h = _probe(tmp_path)
    R = run(dxf, tmp_path / "out", **QUIET)
    D, C = analyse(dxf, log=lambda s: None)
    items = {it["h"]: it for it in C.items["SURFACE_PLAN"]}
    assert items[h["face"]]["gstatus"] == "ok" and items[h["face"]]["geoms"][0][0] == "ring"
    assert items[h["zero"]]["feat"] == "EXCLUDED" and "zero-length" in items[h["zero"]]["note"]
    ray = D.ledger[h["ray"]]                                    # infinite line: named profile policy, not "empty"
    assert ray["disposition"] == "excluded" and "profile policy" in ray["reason"] and "zero" not in ray["reason"]
    assert any(i["kind"] == "review" and "Infinite construction lines" in i["what"] for i in R["issues"])


def test_every_failed_check_reaches_the_verdict(tmp_path):
    dxf = S.make_plan(str(tmp_path / "v.dxf"))
    R = run(dxf, tmp_path / "out", **QUIET)
    D, C = analyse(dxf, log=lambda s: None)
    assert R["verdict"] == "YELLOW"
    for mutate, what in [(lambda r: r["checks8"]["projection"].update(ok=False), "Projection check failed"),
                         (lambda r: r["checks8"]["area"].update(ok=False), "Area check failed"),
                         (lambda r: r.__setitem__("shp_checks", [("Lease_Boundary.zip", "1/1/1", "NO", "yes", "4.1", "NAME")]), "Shapefile read-back failed"),
                         (lambda r: r.pop("shp_checks"), "Shapefiles were not read back"),
                         (lambda r: next(iter(r["checks8"]["roundtrip"].values())).update(ok=False, fails=[("X", "n", "Hausdorff 1 m")]), "Round-trip")]:
        R2 = json.loads(json.dumps({k: v for k, v in R.items() if k in ("checks8", "shp_checks")}))
        R2.update({k: R[k] for k in ("kmz", "combined") if k in R})
        mutate(R2)
        issues = check_issues(D, C, R2)
        assert verdict(issues) == "RED", what
        red = [i for i in issues if i["flag"] == "🔴"]
        assert red[0]["kind"] == "output" and what in red[0]["what"]


@pytest.mark.parametrize("text,year", [("II YR", 2), ("ii yr.", 2), ("IST YR", 1), ("1st Year", 1), ("YEAR III", 3),
                                       ("FIRST YEAR", 1), ("IV YR.", 4), ("Year - 2", 2), ("PLANT II YR", None), ("YR", None)])
def test_year_labels_parse_without_crashing(text, year):
    assert parse_year_label(text) == year


def test_lowercase_and_ordinal_block_labels_do_not_crash_classification(tmp_path):
    dxf = S.make_plan(str(tmp_path / "yl.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    for i, s in enumerate(["ii yr.", "IST YR", "Year - 2"]):
        msp.add_text(s, height=2.5).set_placement((900 + 30 + 20 * i, 189))     # beside the trees of the year-I plate
    doc.saveas(dxf)
    D, C = analyse(dxf, log=lambda s: None)
    got = {l["s"]: l["year"] for l in C.labels["PROPOSED_FIRST_YEAR_WORKING_PLAN"] if l["s"] in ("ii yr.", "IST YR", "Year - 2")}
    assert got == {"ii yr.": 2, "IST YR": 1, "Year - 2": 2}


def test_environment_plate_keeps_its_surroundings(tmp_path):
    dxf = S.make_plan(str(tmp_path / "env.dxf"), plates=("ENVIRONMENT PLAN",))
    doc = ezdxf.readfile(dxf)
    far = doc.modelspace().add_lwpolyline([(520, -60), (560, -60), (560, -20)], dxfattribs={"color": 3}).dxf.handle   # ~300 m outside the lease
    doc.saveas(dxf)
    D, C = analyse(dxf, log=lambda s: None)
    p = next(iter(D.plates.values()))
    assert p["kind"] == "environment" and p["map_buffer_m"] >= 500
    assert D.ledger[far]["disposition"] == "map"
    assert all(D.ledger[h]["disposition"] == "sheet" for r in p["legend_rows"] for h in r["label_handles"])   # index never becomes map


def test_file_size_limit_gives_plain_message(tmp_path):
    import dataclasses
    from ibm_engine.params import DEFAULT
    from ibm_engine.source import EngineError
    dxf = S.make_plan(str(tmp_path / "big.dxf"))
    with pytest.raises(EngineError, match="limit"):
        analyse(dxf, params=dataclasses.replace(DEFAULT, max_file_mb=0.001), log=lambda s: None)


# ---------------------------------------------------------------- findings of the v2 review (30 Nov 2026)
def test_extra_collinear_vertex_is_aligned_not_rejected(tmp_path):
    R = _run(tmp_path, "extra", extra_vertex_plate=1)
    _all_ok(R)
    assert len(R["kmz"]) == 3 and R["verdict"] == "YELLOW"
    for k in R["kmz"].values():
        assert _corner_error_m(k["path"], S.true_lonlat()) < 0.2


def test_decoy_ring_with_letters_is_not_taken_as_the_lease(tmp_path):
    """Plate 3 draws the barrier as a continuous red ring with the pillar letters beside it. The lease there is
    the ring congruent with the reference lease (chosen from the printed coordinates); the decoy is rejected
    with its reason, never picked because it has the most letters."""
    dxf = S.make_plan(str(tmp_path / "decoy.dxf"), decoy_plate=2)
    D, C = analyse(dxf, log=lambda s: None)
    rep = D.lease_report
    assert rep["method"] == "coordinate correspondence" and rep["established"]
    k = list(D.plates)[2]
    row = rep["plates"][k]
    assert row["status"] == "aligned"
    assert abs(D.plates[k]["lease_poly"].area - Polygon(S.LEASE).area) < 1e-6
    decoy = [c for c in D.plates[k]["cands"] if abs(c["poly"].area - Polygon(S.LEASE).buffer(-7.5, join_style=2).area) < 1]
    assert decoy and decoy[0]["vertex_letters"].count(None) == 0 and decoy[0]["handle"] != row["lease"]
    R = run(dxf, tmp_path / "out", **QUIET)
    _all_ok(R)
    assert len(R["kmz"]) == 3


def test_unalignable_plate_is_reported_and_the_run_completes(tmp_path):
    R = _run(tmp_path, "bad", bad_plate=2)
    out = Path(R["out"])
    assert R["verdict"] == "RED" and len(R["kmz"]) == 2                     # no KMZ for the bad plate, no guessed transform
    red = [i for i in R["issues"] if i["flag"] == "🔴"]
    assert red[0]["what"].startswith("Plate not converted") and "cannot be aligned" in red[0]["detail"]
    m = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
    assert m["complete"] is False and m["plates_not_converted"]
    assert R["checks8"]["conservation"]["_ledger"]["ok"] and R["checks8"]["conservation"]["_ledger"]["dispositions"]["not_converted"] > 0
    assert (out / "QA_REPORT.md").exists() and not (out / "RUN_FAILED.md").exists()


def test_unexpected_plate_error_is_isolated_and_red(tmp_path, monkeypatch):
    from ibm_engine import features
    orig = features.Builder.plate_tree

    def boom(self, pk):
        if pk == "PROPOSED_SECOND_YEAR_WORKING_PLAN":
            raise TypeError("simulated bug")
        return orig(self, pk)
    monkeypatch.setattr(features.Builder, "plate_tree", boom)
    R = _run(tmp_path, "iso")
    assert R["verdict"] == "RED" and "PROPOSED_SECOND_YEAR_WORKING_PLAN" not in R["kmz"] and len(R["kmz"]) == 2
    assert any(i["kind"] == "output" and "Plate export failed" in i["what"] and "simulated bug" in i["detail"] for i in R["issues"])
    m = json.loads((Path(R["out"]) / "run_manifest.json").read_text(encoding="utf-8"))
    assert m["complete"] is False and m["plate_export_failures"]


def test_block_with_unconverted_children_is_disclosed(tmp_path):
    dxf = S.make_plan(str(tmp_path / "mix.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    b1 = doc.blocks.new("LINE_AND_RAY")
    b1.add_line((0, 0), (20, 0))
    b1.add_ray((0, 0, 0), (1, 0, 0))
    b2 = doc.blocks.new("LINE_AND_SHAPE")
    b2.add_line((0, 0), (20, 5))
    b2.add_shape("X", (1, 1))
    h1 = msp.add_blockref("LINE_AND_RAY", (40, 40)).dxf.handle
    h2 = msp.add_blockref("LINE_AND_SHAPE", (40, 60)).dxf.handle
    h3 = msp.add_ray((10, 10, 0), (0, 1, 0)).dxf.handle
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    D, C = analyse(dxf, log=lambda s: None)
    items = {it["h"]: it for it in C.items["SURFACE_PLAN"]}
    assert items[h1]["partial_kind"] == "policy" and "RAY" in items[h1]["partial"]                  # the line is kept, the ray is named
    assert items[h2]["partial_kind"] == "failed" and "SHAPE" in items[h2]["partial"]
    assert D.ledger[h3]["disposition"] == "excluded" and "profile policy" in D.ledger[h3]["reason"]
    assert any(i["flag"] == "🔴" and i["kind"] == "output" and h2 in i["where"] for i in R["issues"])
    assert any(i["kind"] == "review" and "Infinite construction lines" in i["what"] and h1 in i["where"] for i in R["issues"])
    _, txt = read_kmz(R["kmz"]["SURFACE_PLAN"]["path"])
    assert "NOT converted" in txt


@pytest.mark.parametrize("mode", ["table_dms", "table_utm"])
def test_pillar_coordinate_tables_are_read(tmp_path, mode):
    R = _run(tmp_path, mode, coords=mode)
    _all_ok(R)
    for k in R["kmz"].values():
        assert _corner_error_m(k["path"], S.true_lonlat()) < 0.2


@pytest.mark.parametrize("mode", ["none", "table_utm_nozone"])
def test_missing_coordinates_give_assisted_help_and_no_guess(tmp_path, mode):
    from ibm_engine.source import GeorefNeeded
    dxf = S.make_plan(str(tmp_path / f"{mode}.dxf"), coords=mode)
    root = tmp_path / "out"
    with pytest.raises(GeorefNeeded) as ei:
        run(dxf, root, **QUIET)
    out = Path(ei.value.job_dir)
    assert json.loads((out / "job.json").read_text(encoding="utf-8"))["status"] == "failed"
    assert not (root / "CURRENT.json").exists() and not (out / "output").exists()
    fill = json.loads((out / "mapping_to_fill.json").read_text(encoding="utf-8"))
    assert sorted(fill["pillars"]) == ["A", "B", "C", "D"] and fill["pillars"]["A"] == {"lat": None, "lon": None}
    help_ = (out / "GEOREFERENCE_HELP.md").read_text(encoding="utf-8")
    assert "koi coordinate system nahi chunta" in help_
    if mode == "table_utm_nozone":
        assert "no UTM zone is written" in help_
    # filling the file from the lease deed makes the run go through
    for L, (lon, lat) in zip(S.LETTERS, S.true_lonlat()):
        fill["pillars"][L] = {"lat": lat, "lon": lon}
    fill.pop("source_crs", None)
    mp = tmp_path / "filled.json"
    mp.write_text(json.dumps(fill), encoding="utf-8")
    R = run(dxf, tmp_path / "out2", mapping=json.loads(mp.read_text()), **QUIET)
    _all_ok(R)
    assert _corner_error_m(next(iter(R["kmz"].values()))["path"], S.true_lonlat()) < 0.05


def test_index_furniture_is_not_a_feature_category(tmp_path):
    """Plan title, certificate and coordinate-table heading inside the INDEX are recorded as rejected
    furniture with a reason; the real rows keep wording, category, status and confidence."""
    dxf = S.make_plan(str(tmp_path / "furn.dxf"), index_furniture=True)
    D, C = analyse(dxf, log=lambda s: None)
    p = next(iter(D.plates.values()))
    labels = [r["label"] for r in p["legend_rows"]]
    assert not any("CERTIFIED" in l or "M.L.NO" in l or "LATITUDE" in l for l in labels)
    rej = {r["label"]: r["reason"] for r in p.get("legend_rejected", [])}
    assert any("M.L.NO" in l for l in rej) and any("CERTIFIED" in l for l in rej) and any("LATITUDE" in l for l in rej)
    road = next(r for r in p["legend_rows"] if r["label"] == "PROP. ROAD")
    assert road["status"] == "proposed" and road["confidence"] == "HIGH" and road["key"] and road["plate"] == p["key"]
    R = run(dxf, tmp_path / "out", **QUIET)
    _all_ok(R)


def test_invalid_outline_in_the_drawing_is_written_as_drawn_and_blamed_on_the_drawing(tmp_path):
    """A self-intersecting closed outline is not repaired; the issue names the drawing (source), not the tool."""
    import ezdxf
    dxf = S.make_plan(str(tmp_path / "bow.dxf"))
    doc = ezdxf.readfile(dxf)
    doc.modelspace().add_lwpolyline([(60, 60), (100, 100), (100, 60), (60, 100)], close=True, dxfattribs={"color": 7, "layer": "PIT"})
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    src = [i for i in R["issues"] if i["what"].startswith("Closed outline is invalid in the drawing itself")]
    assert src and src[0]["kind"] == "source" and src[0]["flag"] == "🔴"
    assert not any(i["what"].startswith("KMZ read-back check failed: 3") for i in R["issues"])


def test_degenerate_hatch_pieces_are_disclosed_not_written(tmp_path):
    import ezdxf
    dxf = S.make_plan(str(tmp_path / "hatch.dxf"))
    doc = ezdxf.readfile(dxf)
    h = doc.modelspace().add_hatch(color=7)
    h.set_pattern_fill("ANSI31", scale=0.5)
    h.paths.add_polyline_path([(30, 30), (80, 30), (80, 60), (30, 60)], is_closed=True)
    h.paths.add_polyline_path([(40, 40), (50, 40), (50, 40.0005), (40, 40.0005)], is_closed=True)   # zero-width island
    h.paths.add_polyline_path([(60, 45), (70, 45), (70, 55), (60, 55)], is_closed=True)
    doc.saveas(dxf)
    D, C = analyse(dxf, log=lambda s: None)
    it = next(i for pk in D.plates for i in C.items[pk] if i["h"] == h.dxf.handle)
    assert it["hpoly"] is not None and abs(it["hpoly"].area - (50 * 30 - 100)) < 1.0


def test_extra_objects_on_a_lease_layer_are_written_not_dropped(tmp_path):
    """Rampal: several objects on a layer named 'LEASE BOUNDRY' were classified as lease and only the selected
    lease ring was written; the others vanished (conservation failed). They are now written as drawn in a
    review sub-folder, the lease polygon stays the selected ring, and a review item names them."""
    import ezdxf
    from ibm_engine.kml import kml_geoms, read_kmz
    dxf = S.make_plan(str(tmp_path / "leaselayer.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    doc.layers.add("LEASE BOUNDRY", color=1)
    extra = [msp.add_lwpolyline([(20, 20), (60, 25)], dxfattribs={"layer": "LEASE BOUNDRY"}).dxf.handle,
             msp.add_lwpolyline([(70, 70), (90, 70), (90, 90), (70, 90)], close=True, dxfattribs={"layer": "LEASE BOUNDRY"}).dxf.handle,
             msp.add_line((100, 20), (140, 30), dxfattribs={"layer": "LEASE BOUNDRY"}).dxf.handle]
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    _all_ok(R)
    pk = next(iter(R["kmz"]))
    assert R["checks8"]["conservation"][pk]["ok"] and R["statuses"]["checks"]["passed"]
    _, txt = read_kmz(R["kmz"][pk]["path"])
    _, geoms = kml_geoms(txt)
    written = {h for name, tag, rings, _, desc, _ in geoms for h in extra if f"handle {h}" in desc}
    assert written == set(extra)
    leases = [g for g in geoms if g[0] == "LEASE BOUNDARY"]
    assert len(leases) == 1 and not any(f"handle {h}" in leases[0][4] for h in extra)
    assert any(i["what"].startswith("Objects drawn as lease boundary besides") for i in R["issues"])
