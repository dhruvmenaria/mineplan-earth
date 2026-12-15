"""Accuracy against independent references (reference_accuracy.py), on synthetic exports and references whose
answers are worked out by hand. No real reference exists in the repository; nothing here stands in for one."""
from __future__ import annotations

import csv
import json
import math
import zipfile
from pathlib import Path

import pytest
from pyproj import Geod, Transformer

import reference_accuracy as RA
from ibm_engine.report import TRACE_HEADER

GEOD = Geod(ellps="WGS84")
LON0, LAT0 = 73.889731, 27.209447


# ------------------------------------------------------------------ helpers
LEFT_OUT = ("SHEET", "OUTSIDE", "EXCLUDED")


def _trace(folder, rows, input_sha="a" * 64, not_written=()):
    """An engine output folder: traceability.csv, and a KMZ holding every object recorded as written. Sheet
    furniture, outside and excluded objects are recorded as not converted and left out of the KMZ, as the engine
    does; handles in `not_written` are recorded as written but missing from the KMZ."""
    folder.mkdir(parents=True, exist_ok=True)
    pms = []
    with (folder / "traceability.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(TRACE_HEADER)
        for plate, handle, feature, conf in rows:
            kmz_folder = "— (not converted)" if feature in LEFT_OUT else feature
            w.writerow(["plan.dxf", plate, "3", "L1", handle, "LWPOLYLINE", "7", "", "Continuous", feature, kmz_folder,
                        "", "2", conf, "why"])
            if feature not in LEFT_OUT and handle not in not_written:
                pms.append(_pm(feature, [("Source", f"DXF handle {handle}, LWPOLYLINE, layer &quot;L1&quot;")],
                               _pt(LON0, LAT0)))
    _kmz(folder / "SURFACE_PLAN" / "plan.kmz", pms)
    (folder / "run_manifest.json").write_text(json.dumps({"input_sha256": input_sha, "rules_sha256": "r1",
                                                          "engine": "test"}), encoding="utf-8")
    return folder


def _frame_rows(spec):
    """spec: [(feature, count, confidence)] -> rows with unique hex handles."""
    rows, n = [], 0x100
    for feature, count, conf in spec:
        for _ in range(count):
            rows.append(("SURFACE PLAN", f"{n:X}", feature, conf))
            n += 1
    return rows


def _fill(labels_csv, answer, signer="QP Test"):
    """answer(sample_row) -> reference category, or None to leave blank."""
    with labels_csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        ref = answer(r)
        if ref is not None:
            r["reference_category"], r["verified_by"], r["verified_on"] = ref, signer, "2026-12-03"
    with labels_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RA.LABEL_FIELDS)
        w.writeheader()
        w.writerows(rows)


def _desc(rows):
    return "<![CDATA[" + RA_desc(rows) + "]]>"


def RA_desc(rows):
    return ('<table border="1">' + "".join(f"<tr><td><b>{k}</b></td><td>{v}</td></tr>" for k, v in rows) + "</table>")


def _pm(name, desc_rows, geom_xml):
    return f"<Placemark><name>{name}</name><description>{_desc(desc_rows)}</description>{geom_xml}</Placemark>"


def _pt(lon, lat):
    return f"<Point><coordinates>{lon:.10f},{lat:.10f},0</coordinates></Point>"


def _poly(ring):
    s = " ".join(f"{x:.10f},{y:.10f},0" for x, y in ring + [ring[0]])
    return f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{s}</coordinates></LinearRing></outerBoundaryIs></Polygon>"


def _kmz(path, placemarks):
    kml = ('<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>t</name>'
           "<Folder><name>F</name>" + "".join(placemarks) + "</Folder></Document></kml>")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("doc.kml", kml)
    return path


def _move(lon, lat, east, north):
    d = math.hypot(east, north)
    if d == 0:
        return lon, lat
    lon2, lat2, _ = GEOD.fwd(lon, lat, math.degrees(math.atan2(east, north)), d)
    return lon2, lat2


def _checkpoints(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RA.CHECKPOINT_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({"method": "DGPS", "verified_by": "Surveyor", **r})
    return path


# ------------------------------------------------------------------ classification: sample
def test_sample_is_blind_stratified_shuffled_and_repeatable(tmp_path):
    src = _trace(tmp_path / "out", _frame_rows([("CONTOUR", 200, "HIGH"), ("LEASE BOUNDARY", 20, "HIGH"),
                                                ("EXIST. WELL", 5, "MEDIUM"), ("UNRESOLVED", 10, ""),
                                                ("SHEET", 1, "")]))
    m = RA.create_class_sample(src, tmp_path / "s1", total=50, min_per_category=3, seed=5)
    assert {k: v["sampled"] for k, v in m["strata"].items()} == \
        {"CONTOUR": 43, "LEASE BOUNDARY": 4, "EXIST. WELL": 3, "UNRESOLVED": 3}    # SHEET was not exported
    labels = (tmp_path / "s1.labels.csv").read_text(encoding="utf-8-sig")
    header = labels.splitlines()[0].split(",")
    assert header == RA.LABEL_FIELDS
    for word in ("CONTOUR", "LEASE", "WELL", "UNRESOLVED", "SHEET", "HIGH", "MEDIUM"):
        assert word not in labels                       # the tool's category and confidence are not shown
    strata = [s["stratum"] for s in m["samples"]]
    assert strata != sorted(strata)                     # the order does not give the category away
    again = RA.create_class_sample(src, tmp_path / "s2", total=50, min_per_category=3, seed=5)
    assert [s["handle"] for s in again["samples"]] == [s["handle"] for s in m["samples"]]
    assert "UNSURE" in (tmp_path / "s1.INSTRUCTIONS.txt").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="never replaced"):
        RA.create_class_sample(src, tmp_path / "s1", total=50)


def test_only_delivered_objects_are_sampled_and_left_out_objects_are_a_separate_population(tmp_path):
    """Review A1: sheet furniture, outside and excluded objects are not part of the exported map."""
    rows = _frame_rows([("CONTOUR", 6, "HIGH"), ("SHEET", 8, ""), ("OUTSIDE", 2, ""), ("EXCLUDED", 2, "")])
    missing = rows[0][1]                                  # recorded as written, but not in the delivered KMZ
    out = _trace(tmp_path / "out", rows, not_written={missing})
    with (out / "traceability.csv").open("a", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        for h, letter in (("AAA1", "C1"), ("AAA2", "C9")):          # pillar letters carried by pillar placemarks
            w.writerow(["plan.dxf", "SURFACE PLAN", "3", "PILLAR", h, "TEXT", "7", "", "", "PILLARTXT (label)",
                        "LEASE BOUNDARY (pillar placemark)", "", "", "HIGH",
                        f"{letter} — pillar letter — carried by the pillar placemark"])
    _kmz(out / "PILLARS" / "p.kmz", [_pm("C1", [("Pillar", "C1"), ("Source", "printed on plate &quot;X&quot; beside "
                                                 "pillar &quot;C1&quot; (text handle BBB1): 27°")], _pt(LON0, LAT0))])
    info, frame = RA.read_frame(out)
    assert sorted(r["predicted"] for r in frame) == ["CONTOUR"] * 5 + ["PILLARTXT (label)"]
    assert info["partition"] == {"exported": 6, "not_exported": 12, "recorded_exported_not_found": 2,
                                 "ambiguous_identity": 0}                       # the missing contour and C9
    assert missing not in {r["handle"] for r in frame}
    _, left = RA.read_frame(out, "not-exported")
    assert sorted({r["predicted"] for r in left}) == ["EXCLUDED", "OUTSIDE", "SHEET"] and len(left) == 12
    m = RA.create_class_sample(out, tmp_path / "s", total=6, min_per_category=1)
    assert set(m["strata"]) == {"CONTOUR", "PILLARTXT (label)"} and m["population"] == "exported"
    assert "SHEET" in m["category_choices"]             # a delivered object may still really be sheet furniture
    m2 = RA.create_class_sample(out, tmp_path / "n", total=6, min_per_category=1, population="not-exported")
    assert set(m2["strata"]) == {"SHEET", "OUTSIDE", "EXCLUDED"}
    assert "left out" in (tmp_path / "n.INSTRUCTIONS.txt").read_text(encoding="utf-8")
    r = RA.score_classification(tmp_path / "n.json")
    assert r["population"] == "not-exported" and "not-exported" in RA.class_markdown(r)
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "traceability.csv").write_bytes((out / "traceability.csv").read_bytes())
    with pytest.raises(ValueError, match="cannot be verified"):
        RA.read_frame(bare)
    with pytest.raises(ValueError, match="legacy"):
        RA.read_frame(_kmz(tmp_path / "legacy.kmz", []), "not-exported")


def test_drawing_text_cannot_run_as_a_spreadsheet_formula(tmp_path):
    folder = tmp_path / "out"
    _trace(folder, _frame_rows([("A", 3, "HIGH")]))
    text = (folder / "traceability.csv").read_text(encoding="utf-8").replace(",L1,", ',"=HYPERLINK(""x"")",', 1)
    (folder / "traceability.csv").write_text(text, encoding="utf-8")
    RA.create_class_sample(folder, tmp_path / "s", total=3)
    layers = [r["layer"] for r in csv.DictReader((tmp_path / "s.labels.csv").open(encoding="utf-8-sig"))]
    assert "'=HYPERLINK(\"x\")" in layers and not any(v.startswith("=") for v in layers)


def test_unlabelled_sample_measures_nothing(tmp_path):
    src = _trace(tmp_path / "out", _frame_rows([("CONTOUR", 30, "HIGH"), ("ROAD", 5, "LOW")]))
    RA.create_class_sample(src, tmp_path / "s", total=10)
    r = RA.score_classification(tmp_path / "s.json")
    assert r["status"] == "awaiting_independent_reference_labels"
    assert r["accuracy_percent"] is None and r["scored"] == 0 and r["unlabelled_or_unsigned"] == r["sampled"]
    assert "not measured" in RA.class_markdown(r)


def test_scores_are_weighted_back_to_the_export(tmp_path):
    src = _trace(tmp_path / "out", _frame_rows([("A", 100, "HIGH"), ("B", 10, "MEDIUM"), ("UNRESOLVED", 10, "")]))
    m = RA.create_class_sample(src, tmp_path / "s", total=12, min_per_category=4, seed=1)
    assert {k: v["sampled"] for k, v in m["strata"].items()} == {"A": 10, "B": 4, "UNRESOLVED": 4}
    stratum = {s["sample_id"]: s["stratum"] for s in m["samples"]}
    plan = {"A": ["A"] * 8 + ["B"] * 2, "B": ["B"] * 3 + ["A"], "UNRESOLVED": ["A", "A", "B", "UNSURE"]}
    seen = {k: 0 for k in plan}

    def answer(row):
        h = stratum[row["sample_id"]]
        seen[h] += 1
        return plan[h][seen[h] - 1]
    _fill(tmp_path / "s.labels.csv", answer)
    part = RA.score_classification(tmp_path / "s.json")
    # one UNSURE: no figure for the whole export, only bounds and the estimate on answered objects
    assert part["status"] == "partial_reference_sample" and part["scored"] == 17 and part["reference_unsure"] == 1
    assert part["accuracy_percent"] is None and part["accuracy_interval_percent"] is None
    # on answered objects = (100 * 8/10 + 10 * 3/4 + 10 * 0/3) / 120
    assert part["accuracy_on_answered_percent"] == round(100 * 87.5 / 120, 1)
    # the UNSURE object was left UNRESOLVED by the tool, so it is wrong whatever it is: the bounds meet
    assert part["accuracy_bounds_without_sampling_error_percent"] == [round(100 * 87.5 / 120, 1)] * 2
    assert part["per_stratum"]["UNRESOLVED"]["reference_unsure"] == 1
    unsure = [u["sample_id"] for u in part["unanswered"]]
    assert len(unsure) == 1 and "not measured" in RA.class_markdown(part)
    _fill(tmp_path / "s.labels.csv", lambda row: "A" if row["sample_id"] in unsure else None)
    r = RA.score_classification(tmp_path / "s.json")
    assert r["status"] == "measured_on_verified_rows" and r["scored"] == 18 and r["reference_unsure"] == 0
    # accuracy = (100 * 8/10 + 10 * 3/4 + 10 * 0/4) / 120
    assert r["accuracy_percent"] == round(100 * 87.5 / 120, 1) and r["accuracy_bounds_percent"] is None
    assert r["precision_among_assigned_percent"] == round(100 * 87.5 / 110, 1)
    assert r["abstention_percent"] == round(100 * 10 / 120, 1)
    A, B = r["per_category"]["A"], r["per_category"]["B"]
    assert (A["predicted_samples"], A["correct"], A["precision_percent"]) == (10, 8, 80.0)
    lo, hi = RA.wilson(8, 10)
    assert A["precision_interval_percent"] == [round(100 * lo, 1), round(100 * hi, 1)]
    assert abs(lo - 0.4902) < 1e-3 and abs(hi - 0.9433) < 1e-3          # Wilson 95 % for 8 of 10
    # recall A: correct weight 8 x 10 over reference-A weight 8 x 10 + 1 x 2.5 + 3 x 2.5
    assert A["recall_percent"] == round(100 * 80 / (80 + 2.5 + 7.5), 1)
    assert B["recall_percent"] == round(100 * 7.5 / (20 + 7.5 + 2.5), 1)
    assert r["confusion"]["UNRESOLVED"] == {"A": 3, "B": 1}
    lo_all = (100 * RA.wilson(8, 10)[0] + 10 * RA.wilson(3, 4)[0] + 10 * RA.wilson(0, 4)[0]) / 120
    assert r["accuracy_interval_percent"][0] == round(100 * lo_all, 1)
    assert r["by_confidence"]["HIGH"] == {"samples": 10, "accuracy_percent": 80.0,          # all from stratum A:
                                          "accuracy_interval_percent": [round(100 * lo, 1), round(100 * hi, 1)]}
    assert A["recall_interval_percent"] is not None and B["recall_interval_percent"] is not None


def test_partial_labels_are_not_an_accuracy_for_the_whole_export(tmp_path):
    """Review A5: 90 sampled objects of A labelled and all correct, 10 of B left blank, gave 100 % for the export."""
    src = _trace(tmp_path / "out", _frame_rows([("A", 90, "HIGH"), ("B", 10, "HIGH")]))
    m = RA.create_class_sample(src, tmp_path / "s", total=100, min_per_category=1)
    assert {k: v["sampled"] for k, v in m["strata"].items()} == {"A": 90, "B": 10}
    stratum = {s["sample_id"]: s["stratum"] for s in m["samples"]}
    _fill(tmp_path / "s.labels.csv", lambda row: "A" if stratum[row["sample_id"]] == "A" else None)
    r = RA.score_classification(tmp_path / "s.json")
    assert r["status"] == "partial_reference_sample"
    assert r["accuracy_percent"] is None and r["accuracy_interval_percent"] is None
    assert r["accuracy_not_measured_reason"].startswith("10 of 100 sampled objects have no usable label")
    assert r["accuracy_on_answered_percent"] == 100.0 and r["population_covered_by_labels"] == 90
    assert r["accuracy_bounds_without_sampling_error_percent"] == [90.0, 100.0]
    assert r["accuracy_bounds_percent"] == [round(100 * 0.9 * RA.wilson(90, 90)[0], 1), 100.0]
    assert r["per_stratum"]["B"]["unlabelled_or_unsigned"] == 10
    md = RA.class_markdown(r)
    head = md.split("Conditional on answered objects")[0]
    assert "**not measured**" in head and "**100.0 %**" not in md and "90.0–100.0 %" in head
    assert "| B | 10 | 10 | 0 | 0 | 10 |" in md


def test_unsure_and_blank_labels_are_counted_explicitly(tmp_path):
    src = _trace(tmp_path / "out", _frame_rows([("A", 10, "HIGH"), ("UNRESOLVED", 4, "")]))
    m = RA.create_class_sample(src, tmp_path / "s", total=14, min_per_category=1)
    stratum = {s["sample_id"]: s["stratum"] for s in m["samples"]}
    a_ids = sorted(k for k, v in stratum.items() if v == "A")
    _fill(tmp_path / "s.labels.csv",
          lambda row: ("UNSURE" if row["sample_id"] == a_ids[0] else None if row["sample_id"] == a_ids[1] else "A")
          if stratum[row["sample_id"]] == "A" else "UNSURE")
    r = RA.score_classification(tmp_path / "s.json")
    assert (r["scored"], r["reference_unsure"], r["unlabelled_or_unsigned"]) == (8, 5, 1)
    assert r["accuracy_percent"] is None and r["accuracy_on_answered_percent"] == 100.0
    # lower: 8 of 10 A right, UNRESOLVED never right; upper: the 2 unanswered A objects could be right
    assert r["accuracy_bounds_without_sampling_error_percent"] == [round(100 * 8 / 14, 1), round(100 * 10 / 14, 1)]
    assert {u["why"] for u in r["unanswered"]} == {"UNSURE", "unlabelled or unsigned"}
    assert "5 UNSURE, 1 unlabelled or unsigned" in r["accuracy_not_measured_reason"]


def test_every_category_must_be_sampled(tmp_path):
    src = _trace(tmp_path / "out", _frame_rows([("A", 99, "HIGH"), ("B", 1, "HIGH")]))
    with pytest.raises(ValueError, match="at least one sampled object"):
        RA.create_class_sample(src, tmp_path / "s", total=10, min_per_category=0)
    assert RA.create_class_sample(src, tmp_path / "s", total=10, min_per_category=1)["strata"]["B"]["sampled"] == 1


def test_weighted_precision_interval_is_withheld_when_one_sample_stands_for_many():
    """Review A2: 1 correct sample standing for 1,000 objects and 10 wrong ones for 10 gave 99.0 % with an
    interval of 1.6–37.7 % (the unweighted 1 of 11)."""
    m = {"strata": {"A": {"population": 1000}, "B": {"population": 10}}}
    rows = [{"stratum": "A", "predicted": "C", "reference": "C", "abstained": False, "correct": True, "confidence": "HIGH"}]
    rows += [{"stratum": "B", "predicted": "C", "reference": "B", "abstained": False, "correct": False,
              "confidence": "HIGH"} for _ in range(10)]
    c = RA._class_statistics(m, rows)["per_category"]["C"]
    assert c["precision_percent"] == 99.0
    assert c["precision_interval_percent"] is None and "withheld" in c["precision_interval_note"]


def test_weighted_intervals_cover_the_true_value_when_categories_change_on_rescoring():
    """Review A2: unequal stratum weights, and a re-scored category (C) whose samples come from two strata. The
    design interval must contain its own estimate and cover the population value about 95 % of the time; the
    unweighted sample proportion is far from that value."""
    import random
    rng = random.Random(7)
    pop = {"A": [("C", True)] * 540 + [("C", False)] * 60 + [("A", True)] * 1400,     # 2,000 objects
           "B": [("C", True)] * 48 + [("C", False)] * 72 + [("B", True)] * 80}        # 200 objects
    truth = (540 + 48) / (600 + 120)
    m = {"strata": {h: {"population": len(v)} for h, v in pop.items()}}
    covered, unweighted = 0, []
    trials = 400
    for _ in range(trials):
        rows = [{"stratum": h, "predicted": p, "reference": p if ok else "X", "abstained": False, "correct": ok,
                 "confidence": "HIGH"} for h in pop for p, ok in rng.sample(pop[h], 25)]
        c = RA._class_statistics(m, rows)["per_category"]["C"]
        lo, hi = c["precision_interval_percent"]
        assert lo <= c["precision_percent"] <= hi
        covered += lo <= 100 * truth <= hi
        pc = [r for r in rows if r["predicted"] == "C"]
        unweighted.append(sum(r["correct"] for r in pc) / len(pc))
    assert covered / trials >= 0.90, covered / trials
    assert abs(sum(unweighted) / trials - truth) > 0.15          # what an unweighted interval would describe


def test_unsigned_rows_and_other_labels(tmp_path):
    src = _trace(tmp_path / "out", _frame_rows([("A", 6, "HIGH")]))
    m = RA.create_class_sample(src, tmp_path / "s", total=6)
    ids = [s["sample_id"] for s in m["samples"]]
    _fill(tmp_path / "s.labels.csv", lambda r: {ids[0]: "OTHER: a culvert", ids[1]: "a"}.get(r["sample_id"]))
    rows = list(csv.DictReader((tmp_path / "s.labels.csv").open(encoding="utf-8-sig")))
    rows[2]["reference_category"] = "A"                  # a label without a signature is not scored
    with (tmp_path / "s.labels.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RA.LABEL_FIELDS)
        w.writeheader()
        w.writerows(rows)
    r = RA.score_classification(tmp_path / "s.json")
    assert r["status"] == "partial_reference_sample" and r["scored"] == 2 and r["unlabelled_or_unsigned"] == 4
    res = {x["sample_id"]: x["correct"] for x in r["results"]}
    assert res == {ids[0]: False, ids[1]: True}           # OTHER never matches; case and spacing do not matter


def test_labels_that_do_not_belong_to_the_sample_are_refused(tmp_path):
    rows = _frame_rows([("A", 4, "HIGH")]) + [("SURFACE PLAN", "1E5", "EXIST. WELL", "HIGH")]
    src = _trace(tmp_path / "out", rows)
    m = RA.create_class_sample(src, tmp_path / "s", total=5, min_per_category=1)
    path = tmp_path / "s.labels.csv"
    original = path.read_text(encoding="utf-8-sig")

    def edit(fn):
        rs = list(csv.DictReader(original.splitlines()))
        fn(rs)
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=RA.LABEL_FIELDS)
            w.writeheader()
            w.writerows(rs)
    well = next(s["sample_id"] for s in m["samples"] if s["handle"] == "1E5")
    other = next(s["sample_id"] for s in m["samples"] if s["handle"] != "1E5")
    edit(lambda rs: next(r for r in rs if r["sample_id"] == well).update(handle="1.00E+05"))
    RA.score_classification(tmp_path / "s.json")          # Excel's number for 1E5 is the same handle
    edit(lambda rs: next(r for r in rs if r["sample_id"] == other).update(handle="FFFF"))
    with pytest.raises(ValueError, match="handle"):
        RA.score_classification(tmp_path / "s.json")
    edit(lambda rs: rs.append(dict(rs[0])))
    with pytest.raises(ValueError, match="twice"):
        RA.score_classification(tmp_path / "s.json")
    edit(lambda rs: rs[0].update(sample_id="S9999"))
    with pytest.raises(ValueError, match="unknown sample"):
        RA.score_classification(tmp_path / "s.json")


def test_a_newer_output_is_scored_on_the_same_objects(tmp_path):
    rows = _frame_rows([("A", 5, "HIGH"), ("B", 5, "HIGH")])
    src = _trace(tmp_path / "v1", rows)
    m = RA.create_class_sample(src, tmp_path / "s", total=10)
    _fill(tmp_path / "s.labels.csv", lambda r: "A")      # every object is really an A
    assert RA.score_classification(tmp_path / "s.json")["accuracy_percent"] == 50.0
    fixed = [(p, h, "A", c) for p, h, _, c in rows]
    _trace(tmp_path / "v2", fixed)
    r = RA.score_classification(tmp_path / "s.json", predictions=tmp_path / "v2")
    assert r["accuracy_percent"] == 100.0 and r["predictions"]["source"].startswith("re-scored")
    _trace(tmp_path / "other", fixed, input_sha="b" * 64)
    with pytest.raises(ValueError, match="same drawing"):
        RA.score_classification(tmp_path / "s.json", predictions=tmp_path / "other")
    assert len(m["samples"]) == 10


def test_legacy_kml_frame(tmp_path):
    def pm(handle, cat, review="False"):
        data = "".join(f'<Data name="{k}"><value>{v}</value></Data>' for k, v in
                       (("entity_handle", handle), ("semantic_category", cat), ("cad_layer", "L"),
                        ("entity_type", "LINE"), ("feature_role_review_required", review)))
        return f"<Placemark><name>x</name><ExtendedData>{data}</ExtendedData>{_pt(LON0, LAT0)}</Placemark>"
    kml = tmp_path / "plan.kml"
    kml.write_text('<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
                   + pm("A1", "ROAD") + pm("A1", "ROAD") + pm("B2", "ROAD") + pm("B2", "DRAIN")
                   + pm("C3", "UNCLASSIFIED - REVIEW") + pm("D4", "DRAIN", "True") + "</Document></kml>",
                   encoding="utf-8")
    info, rows = RA.read_frame(kml)
    assert info["ambiguous_identities_excluded"] == 1                    # B2 exported with two categories
    assert {r["handle"]: r["abstained"] for r in rows} == {"A1": False, "C3": True, "D4": True}


# ------------------------------------------------------------------ coordinates
@pytest.fixture
def export(tmp_path):
    out = tmp_path / "output"
    bore = _move(LON0, LAT0, 0.3, 0.4)                    # delivered 0.3 m east, 0.4 m north of the survey
    sq = [_move(LON0, LAT0, e, n) for e, n in ((50, 50), (150, 50), (150, 150), (50, 150))]
    printed = _move(LON0, LAT0, 50, 50)
    pms = [
        _pm("EXIST. BORE HOLE", [("Source", "DXF handle 1A1, INSERT, layer &quot;BH&quot;")], _pt(*bore)),
        _pm("LEASE BOUNDARY", [("Source", "DXF handle 2B2, LWPOLYLINE, layer &quot;0&quot;")], _poly(sq)),
        _pm("[DERIVED] PIT", [("Source", "DXF handle 2B2, LWPOLYLINE")], _poly([_move(*sq[0], 5, 5)] + sq[1:])),
        _pm("C1", [("Pillar", "C1"), ("Latitude", f"{printed[1]:.8f}  (x)"), ("Longitude", f"{printed[0]:.8f}  (y)"),
                   ("Source", 'printed on plate &quot;SURFACE PLAN&quot; beside pillar &quot;C1&quot; (text handle 3C3): 27°')],
            _pt(*printed)),
    ]
    _kmz(out / "SURFACE_PLAN" / "plan.kmz", pms)
    _kmz(out / "COMBINED" / "combined.kmz", pms[:1])     # the same placemark again: one identity, not two
    (out / "run_manifest.json").write_text(json.dumps({"input_sha256": "c" * 64}), encoding="utf-8")
    return out, sq, printed


def test_checkpoints_are_scored_by_handle_and_printed_values_are_not_independent(tmp_path, export):
    out, sq, printed = export
    utm = Transformer.from_crs(4326, 32643, always_xy=True).transform(LON0, LAT0)
    near_c1 = _move(*sq[0], 0.0, 0.1)
    v3 = _move(*sq[2], 0.0, 0.2)
    centre = _move(LON0, LAT0, 100, 100)
    cp = _checkpoints(tmp_path / "cp.csv", [
        {"point_id": "P1", "handle": "1A1", "latitude": f"{LAT0:.10f}", "longitude": f"{LON0:.10f}", "at_calibration_control": "no"},
        {"point_id": "P2", "handle": "2B2", "vertex": "3", "latitude": f"{v3[1]:.10f}", "longitude": f"{v3[0]:.10f}", "at_calibration_control": "yes"},
        {"point_id": "P3", "handle": "2b2", "latitude": f"{near_c1[1]:.10f}", "longitude": f"{near_c1[0]:.10f}"},
        {"point_id": "P4", "handle": "2B2", "latitude": f"{centre[1]:.10f}", "longitude": f"{centre[0]:.10f}"},
        {"point_id": "P5", "handle": "2B2", "latitude": f"{printed[1]:.8f}", "longitude": f"{printed[0]:.8f}"},
        {"point_id": "P6", "handle": "FFF", "latitude": "27.2", "longitude": "73.9"},
        {"point_id": "P7", "handle": "1A1", "latitude": f"{LAT0:.10f}", "longitude": f"{LON0:.10f}", "verified_by": ""},
        {"point_id": "P8", "handle": "1A1", "easting": f"{utm[0]:.4f}", "northing": f"{utm[1]:.4f}", "crs": "EPSG:32643", "at_calibration_control": "no"},
        {"point_id": "P9", "handle": "1.00E+05", "latitude": "27.2", "longitude": "73.9"},
        {"point_id": "P1", "handle": "1A1", "latitude": "27.2", "longitude": "73.9"},
    ])
    r = RA.score_coordinates([out], cp)
    p = {x["point_id"]: x for x in r["points"]}
    assert p["P1"]["status"] == "scored" and p["P1"]["match"] == "point"
    assert abs(p["P1"]["error_east_m"] - 0.3) < 1e-3 and abs(p["P1"]["error_north_m"] - 0.4) < 1e-3
    assert p["P2"]["match"] == "vertex 3" and abs(p["P2"]["error_north_m"] + 0.2) < 1e-3
    assert p["P3"]["match"].startswith("nearest vertex") and abs(p["P3"]["error_m"] - 0.1) < 1e-3
    assert p["P4"]["status"].startswith("ambiguous vertex")
    assert p["P5"]["independence"].startswith("NOT independent") and "C1" in p["P5"]["independence"]
    assert p["P6"]["status"] == "not in output"
    assert p["P7"]["independence"].startswith("unverified")
    assert abs(p["P8"]["error_m"] - 0.5) < 2e-3
    assert {x["point_id"]: x["reason"][:20] for x in r["rejected_rows"]} == \
        {"P9": "handle '1.00E+05' is", "P1": "point_id 'P1' appear"}
    # P1 and P8 survey the same bore hole (once as lat/lon, once as UTM): one site, counted once
    assert p["P1"]["site"] == p["P8"]["site"] and p["P8"]["repeat_of"] == "P1" and p["P1"]["repeat_of"] is None
    assert len({p[k]["site"] for k in ("P1", "P2", "P3")}) == 3
    s = r["statistics_all_independent"]
    bore = math.hypot((p["P1"]["error_east_m"] + p["P8"]["error_east_m"]) / 2,
                      (p["P1"]["error_north_m"] + p["P8"]["error_north_m"]) / 2)
    used = [bore, p["P2"]["error_m"], p["P3"]["error_m"]]
    assert (s["sites"], s["observations"]) == (3, 4)
    assert abs(s["rmse_m"] - math.sqrt(sum(d * d for d in used) / 3)) < 1e-9
    assert s["nssda_95_m"] is None and "20" in s["nssda_note"]
    assert r["statistics_away_from_controls"]["sites"] == 1 and r["statistics_at_controls"]["sites"] == 1
    assert r["status"] == "measured_on_3_independent_sites" and r["printed_coordinates_found"] == 1
    assert r["observations_scored"] == 4
    assert r["tolerance"] is None
    t = RA.score_coordinates([out], cp, tolerance_m=0.3)["tolerance"]
    assert t == {"applied": False, "reason": t["reason"]} and "approved" in t["reason"]
    t = RA.score_coordinates([out], cp, tolerance_m=0.3, tolerance_approved_by="QP")["tolerance"]
    assert (t["sites_within"], t["sites"], t["every_site_within"]) == (2, 3, False)
    md = RA.coord_markdown(r)
    assert "P5" in md and "NOT independent" in md and "rejected" in md


def test_no_independent_checkpoints_measures_nothing(tmp_path, export):
    out, _, printed = export
    cp = _checkpoints(tmp_path / "cp.csv", [
        {"point_id": "C1", "handle": "2B2", "latitude": f"{printed[1]:.8f}", "longitude": f"{printed[0]:.8f}"}])
    r = RA.score_coordinates([out], cp)
    assert r["status"] == "no_independent_checkpoints"
    assert r["statistics_all_independent"] == {"sites": 0, "observations": 0}
    assert "not measured" in RA.coord_markdown(r)


def test_hole_vertices_count_for_the_nearest_vertex(tmp_path):
    outer = [_move(LON0, LAT0, e, n) for e, n in ((0, 0), (200, 0), (200, 200), (0, 200))]
    hole = [_move(LON0, LAT0, e, n) for e, n in ((90, 90), (110, 90), (110, 110), (90, 110))]
    ring = lambda r: " ".join(f"{x:.10f},{y:.10f},0" for x, y in r + [r[0]])        # noqa: E731
    poly = (f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{ring(outer)}</coordinates></LinearRing></outerBoundaryIs>"
            f"<innerBoundaryIs><LinearRing><coordinates>{ring(hole)}</coordinates></LinearRing></innerBoundaryIs></Polygon>")
    kmz = _kmz(tmp_path / "o.kmz", [_pm("PIT", [("Source", "DXF handle 5E5, LWPOLYLINE, layer x")], poly)])
    ref = _move(*hole[2], 0.25, 0)
    cp = _checkpoints(tmp_path / "cp.csv", [{"point_id": "H", "handle": "5E5", "latitude": f"{ref[1]:.10f}",
                                             "longitude": f"{ref[0]:.10f}"},
                                            {"point_id": "V", "handle": "5E5", "vertex": "9", "latitude": "27.2",
                                             "longitude": "73.9"}])
    p = {x["point_id"]: x for x in RA.score_coordinates([kmz], cp)["points"]}
    assert p["H"]["status"] == "scored" and abs(p["H"]["error_m"] - 0.25) < 1e-3
    assert p["V"]["status"].startswith("vertex 9 not found")          # vertex numbers count the outer ring only


def test_nssda_from_twenty_points(tmp_path):
    pms, rows = [], []
    for i in range(20):
        ref = _move(LON0, LAT0, 30 * i, 0)
        pms.append(_pm("P", [("Source", f"DXF handle A{i:02X}, INSERT, layer x")], _pt(*_move(*ref, 0.3, 0.4))))
        rows.append({"point_id": f"Q{i}", "handle": f"A{i:02X}", "latitude": f"{ref[1]:.10f}",
                     "longitude": f"{ref[0]:.10f}", "at_calibration_control": "no"})
    kmz = _kmz(tmp_path / "o.kmz", pms)
    s = RA.score_coordinates([kmz], _checkpoints(tmp_path / "cp.csv", rows))["statistics_all_independent"]
    assert (s["sites"], s["observations"]) == (20, 20) and abs(s["nssda_95_m"] - 2.4477 * 0.5 * (0.3 + 0.4)) < 1e-3
    assert abs(s["mean_east_m"] - 0.3) < 1e-3 and abs(s["mean_north_m"] - 0.4) < 1e-3


def test_repeated_observations_of_one_site_are_one_site(tmp_path, export):
    out, _, _ = export
    rows = [{"point_id": f"Q{i}", "handle": "1A1", "latitude": f"{LAT0:.10f}", "longitude": f"{LON0:.10f}",
             "at_calibration_control": "no"} for i in range(20)]           # the same bore hole surveyed 20 times
    r = RA.score_coordinates([out], _checkpoints(tmp_path / "cp.csv", rows))
    s = r["statistics_all_independent"]
    assert r["status"] == "measured_on_1_independent_sites" and r["observations_scored"] == 20
    assert (s["sites"], s["observations"]) == (1, 20)
    assert s["nssda_95_m"] is None and "repeated observations" in s["nssda_note"]
    assert [x["repeat_of"] for x in r["points"]] == [None] + ["Q0"] * 19          # every row kept in the report
    assert r["sites"][0]["observations"] == 20 and r["sites"][0]["handles"] == ["1A1"]
    md = RA.coord_markdown(r)
    assert "20 scored observation(s) at 1 distinct site(s)" in md and "repeat of Q0" in md


def test_one_position_under_different_names_and_handles_is_one_site(tmp_path):
    a = [_move(LON0, LAT0, e, n) for e, n in ((0, 0), (100, 0), (100, 100))]
    b = [a[0], _move(LON0, LAT0, -100, 0)]                             # another line ending on the same vertex
    well = _move(LON0, LAT0, 0.8, 0.0)                                 # a well drawn 0.8 m from that corner
    kmz = _kmz(tmp_path / "o.kmz", [
        _pm("ROAD", [("Source", "DXF handle 2B2, LWPOLYLINE, layer x")], _poly(a)),
        _pm("DRAIN", [("Source", "DXF handle 3C3, LWPOLYLINE, layer y")], _poly(b)),
        _pm("WELL", [("Source", "DXF handle 4D4, INSERT, layer z")], _pt(*well))])
    ref = _move(LON0, LAT0, 0.1, 0.1)
    near = _move(*ref, 0.2, 0.0)                                       # surveyed 0.2 m away: the same place
    far = _move(LON0, LAT0, 100.1, 100.1)
    cp = _checkpoints(tmp_path / "cp.csv", [
        {"point_id": "CORNER", "handle": "2B2", "vertex": "1", "latitude": f"{ref[1]:.10f}", "longitude": f"{ref[0]:.10f}"},
        {"point_id": "DRAIN-END", "handle": "3C3", "vertex": "1", "latitude": f"{ref[1]:.10f}", "longitude": f"{ref[0]:.10f}"},
        {"point_id": "WELL", "handle": "4D4", "latitude": f"{near[1]:.10f}", "longitude": f"{near[0]:.10f}"},
        {"point_id": "FAR", "handle": "2B2", "vertex": "3", "latitude": f"{far[1]:.10f}", "longitude": f"{far[0]:.10f}"}])
    r = RA.score_coordinates([kmz], cp)
    p = {x["point_id"]: x for x in r["points"]}
    assert all(x["status"] == "scored" for x in p.values())
    assert p["CORNER"]["site"] == p["DRAIN-END"]["site"] == p["WELL"]["site"] != p["FAR"]["site"]
    assert r["status"] == "measured_on_2_independent_sites"
    site = next(x for x in r["sites"] if x["site"] == p["CORNER"]["site"])
    assert site["handles"] == ["2B2", "3C3", "4D4"] and abs(site["survey_spread_m"] - 0.2) < 1e-3


def test_rows_alone_never_reach_the_nssda_minimum(tmp_path):
    pms, rows = [], []
    for i in range(19):
        ref = _move(LON0, LAT0, 30 * i, 0)
        pms.append(_pm("P", [("Source", f"DXF handle A{i:02X}, INSERT, layer x")], _pt(*_move(*ref, 0.3, 0.4))))
        rows.append({"point_id": f"Q{i}", "handle": f"A{i:02X}", "latitude": f"{ref[1]:.10f}",
                     "longitude": f"{ref[0]:.10f}", "at_calibration_control": "no"})
    rows.append(dict(rows[0], point_id="Q0-again"))                    # a 20th row that re-observes Q0
    kmz = _kmz(tmp_path / "o.kmz", pms)
    s = RA.score_coordinates([kmz], _checkpoints(tmp_path / "cp.csv", rows))["statistics_all_independent"]
    assert (s["sites"], s["observations"]) == (19, 20) and s["nssda_95_m"] is None


def _strict_json(text):
    def refuse(constant):
        raise AssertionError(f"non-standard JSON constant {constant}")
    return json.loads(text, parse_constant=refuse)


def test_non_finite_and_out_of_range_checkpoint_values_are_rejected(tmp_path, export):
    out, _, _ = export
    utm = Transformer.from_crs(4326, 32643, always_xy=True).transform(LON0, LAT0)
    good = {"handle": "1A1", "latitude": f"{LAT0:.10f}", "longitude": f"{LON0:.10f}", "at_calibration_control": "no"}
    en = {"handle": "1A1", "crs": "EPSG:32643", "at_calibration_control": "no"}
    cp = _checkpoints(tmp_path / "cp.csv", [
        dict(good, point_id="OK"),
        dict(en, point_id="E-NAN", easting="nan", northing=f"{utm[1]:.3f}"),
        dict(en, point_id="N-INF", easting=f"{utm[0]:.3f}", northing="inf"),
        dict(en, point_id="N-HUGE", easting=f"{utm[0]:.3f}", northing="1e400"),
        dict(en, point_id="E-FAR", easting="1e15", northing="1e15"),
        dict(good, point_id="LAT-95", latitude="95"),
        dict(good, point_id="P-NAN", precision_m="nan"),
        dict(good, point_id="P-NEG", precision_m="-0.01"),
        dict(good, point_id="P-INF", precision_m="inf"),
    ])
    r = RA.score_coordinates([out], cp)
    reasons = {x["point_id"]: x["reason"] for x in r["rejected_rows"]}
    assert sorted(reasons) == sorted(["E-NAN", "N-INF", "N-HUGE", "E-FAR", "LAT-95", "P-NAN", "P-NEG", "P-INF"])
    assert all("not finite" in reasons[k] for k in ("E-NAN", "N-INF", "N-HUGE"))
    assert all("precision_m" in reasons[k] for k in ("P-NAN", "P-NEG", "P-INF"))
    assert [p["point_id"] for p in r["points"]] == ["OK"]                 # rejected rows are in no denominator
    assert r["status"] == "measured_on_1_independent_sites" and r["observations_scored"] == 1
    RA._write_report(r, tmp_path / "rep", RA.coord_markdown)
    _strict_json((tmp_path / "rep.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("tol", [0, -0.5, math.nan, math.inf])
def test_tolerance_must_be_positive_and_finite(tmp_path, export, tol):
    out, _, _ = export
    cp = _checkpoints(tmp_path / "cp.csv", [{"point_id": "OK", "handle": "1A1", "latitude": f"{LAT0:.10f}",
                                             "longitude": f"{LON0:.10f}"}])
    with pytest.raises(ValueError, match="tolerance_m"):
        RA.score_coordinates([out], cp, tolerance_m=tol, tolerance_approved_by="QP")
    assert RA.main(["coord-score", str(out), "--checkpoints", str(cp), "--tolerance-m", str(tol),
                    "--tolerance-approved-by", "QP", "--out", str(tmp_path / "rep")]) == 2
    assert not (tmp_path / "rep.json").exists()


def test_non_finite_output_coordinates_are_not_scored(tmp_path):
    a, b, c = (_move(LON0, LAT0, e, 0) for e in (0, 50, 100))
    line = (f"<LineString><coordinates>{a[0]:.10f},{a[1]:.10f},0 inf,{b[1]:.10f},0 "
            f"{c[0]:.10f},{c[1]:.10f},0</coordinates></LineString>")
    kmz = _kmz(tmp_path / "o.kmz", [
        _pm("WELL", [("Source", "DXF handle 1A1, INSERT, layer x")], _pt(math.nan, math.nan)),
        _pm("ROAD", [("Source", "DXF handle 2B2, LWPOLYLINE, layer x")], line),
        _pm("BAD", [("Source", "DXF handle 4D4, INSERT, layer x")], _pt(LON0, 95.0)),
        _pm("BORE", [("Source", "DXF handle 3C3, INSERT, layer x")], _pt(*_move(LON0, LAT0, 0.3, 0.4)))])
    pos = {"latitude": f"{LAT0:.10f}", "longitude": f"{LON0:.10f}"}
    cp = _checkpoints(tmp_path / "cp.csv", [
        dict(pos, point_id="W", handle="1A1"),
        dict(pos, point_id="R2", handle="2B2", vertex="2"),
        dict(point_id="R3", handle="2B2", vertex="3", latitude=f"{c[1]:.10f}", longitude=f"{c[0]:.10f}"),
        dict(pos, point_id="B", handle="4D4"),
        dict(pos, point_id="OK", handle="3C3")])
    r = RA.score_coordinates([kmz], cp)
    p = {x["point_id"]: x for x in r["points"]}
    for k in ("W", "R2", "R3", "B"):              # R3 is not scored against a renumbered vertex either
        assert p[k]["status"].startswith("not scored: the export holds a geometry with non-finite"), k
        assert p[k]["error_m"] is None
    assert p["OK"]["status"] == "scored" and r["status"] == "measured_on_1_independent_sites"
    RA._write_report(r, tmp_path / "rep", RA.coord_markdown)
    _strict_json((tmp_path / "rep.json").read_text(encoding="utf-8"))


def test_a_report_with_a_non_finite_value_is_refused_whole(tmp_path):
    with pytest.raises(ValueError):
        RA._write_report({"status": "x", "value": math.nan}, tmp_path / "rep", lambda r: "")
    assert not (tmp_path / "rep.json").exists() and not (tmp_path / "rep.md").exists()


def test_document_type_declarations_are_refused(tmp_path):
    bad = tmp_path / "x.kml"
    bad.write_text('<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY a "b">]><kml><Document/></kml>', encoding="utf-8")
    with pytest.raises(ValueError, match="document type"):
        list(RA.iter_placemarks(bad))


def test_command_line(tmp_path, capsys):
    src = _trace(tmp_path / "out", _frame_rows([("A", 8, "HIGH")]))
    assert RA.main(["class-sample", str(src), str(tmp_path / "s"), "--total", "4"]) == 0
    assert RA.main(["class-score", str(tmp_path / "s.json"), "--out", str(tmp_path / "rep")]) == 0
    assert "not measured" in (tmp_path / "rep.md").read_text(encoding="utf-8")
    assert RA.main(["class-score", str(tmp_path / "s.json"), "--out", str(tmp_path / "rep")]) == 2   # never replaced
    assert RA.main(["coord-template", str(tmp_path / "cp.csv")]) == 0
    assert (tmp_path / "cp.INSTRUCTIONS.txt").is_file()
    assert (tmp_path / "cp.csv").read_text(encoding="utf-8-sig").strip().split(",") == RA.CHECKPOINT_FIELDS
    assert RA.main(["coord-template", str(tmp_path / "cp.csv")]) == 2
    import cli
    assert cli.main(["accuracy", "coord-template", str(tmp_path / "cp2.csv")]) == 0      # also through cli.py
    assert (tmp_path / "cp2.csv").is_file()
