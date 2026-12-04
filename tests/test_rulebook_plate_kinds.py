"""Narrower decisions: one signature can mean different things on plates of different kinds. Decisions limited to
non-overlapping plate kinds are both kept and each applies on its own plates; overlapping kinds with a different
category remain a conflict; a decision already covered stays 'unchanged'. Existing behaviour without plate kinds is
unchanged."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine import rulebook  # noqa: E402
from ibm_engine.pipeline import RULES_DIR, load_rules, run  # noqa: E402

SIG = {"type": "LWPOLYLINE", "layer": "MYSTERY", "aci": 33, "true_color": None, "lt_class": "CONT", "pattern": None,
       "block": None}


def _rules():
    return copy.deepcopy(load_rules(RULES_DIR / "default_template.json"))


def test_decisions_for_different_plate_kinds_are_both_kept():
    r = _rules()
    assert rulebook.add_decision(r, SIG, "FENCE", "A", scope="template", plate_kinds=["year"])
    assert rulebook.add_decision(r, SIG, "WALL", "A", scope="template", plate_kinds=["surface"])
    assert [(d["feature"], d["plate_kinds"]) for d in r["decisions"]] == [("FENCE", ["year"]), ("WALL", ["surface"])]


def test_overlapping_plate_kinds_with_another_category_are_a_conflict():
    r = _rules()
    rulebook.add_decision(r, SIG, "FENCE", "A", scope="template", plate_kinds=["year"])
    with pytest.raises(ValueError, match="already decided as FENCE on plate kinds year"):
        rulebook.add_decision(r, SIG, "WALL", "A", scope="template", plate_kinds=["year", "surface"])
    with pytest.raises(ValueError, match="already decided as FENCE"):
        rulebook.add_decision(r, SIG, "WALL", "A", scope="template")          # all kinds overlap
    r2 = _rules()
    rulebook.add_decision(r2, SIG, "FENCE", "A", scope="template")
    with pytest.raises(ValueError, match="already decided as FENCE on all plate kinds"):
        rulebook.add_decision(r2, SIG, "WALL", "A", scope="template", plate_kinds=["surface"])


def test_a_decision_already_covered_is_unchanged_and_a_wider_one_is_kept():
    r = _rules()
    rulebook.add_decision(r, SIG, "FENCE", "A", scope="template")
    assert rulebook.add_decision(r, SIG, "FENCE", "A", scope="template") is False
    assert rulebook.add_decision(r, SIG, "FENCE", "A", scope="template", plate_kinds=["year"]) is False
    r2 = _rules()
    rulebook.add_decision(r2, SIG, "FENCE", "A", scope="template", plate_kinds=["year"])
    assert rulebook.add_decision(r2, SIG, "FENCE", "A", scope="template") is True     # same meaning on more kinds


def test_each_plate_kind_gets_its_own_category_in_the_export(tmp_path):
    dxf = SYN.add_unknown_signatures(SYN.make_plan(str(tmp_path / "p.dxf")))
    r = _rules()
    rulebook.add_decision(r, SIG, "FENCE", "A", scope="template", plate_kinds=["year"])
    rulebook.add_decision(r, SIG, "WALL", "A", scope="template", plate_kinds=["surface"])
    R = run(dxf, tmp_path / "out", rules=r, overlays=False, log=lambda s: None)
    out = Path(R["out"])
    assert not [x for x in json.loads((out / "new_signatures.json").read_text(encoding="utf-8")) if x["layer"] == "MYSTERY"]
    import csv
    with open(out / "traceability.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    mystery = {"105", "106", "108", "109", "10B", "10C"}
    got = {r["handle"]: (r["plate"], r["resolved_feature"]) for r in rows if r["handle"] in mystery}
    assert len(got) == 6
    names = {k: set(r["features"][k]["names"]) for k in ("WALL", "FENCE")}        # the folder shows the category's name
    for h, (plate, feat) in got.items():
        want = "WALL" if "SURFACE" in plate.upper() else "FENCE"
        assert feat in names[want], (h, plate, feat)
    assert {p for p, _ in got.values()} == {"SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN", "PROPOSED SECOND YEAR WORKING PLAN"}
