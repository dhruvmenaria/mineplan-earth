"""A plate's kind, read from its title, picks its map margin: 600 m around the lease for an environment plan, 12 m
otherwise. ML 24/2011 titles its environment plate "ENVIROMENT PLAN"; the engine only knew "ENVIRON…", so the plate
became "other", got 12 m, and its surroundings (roads, wells, electric lines, the 500 m study outline) were filed as
sheet furniture (validation report of 3 December 2026, F1). Known misspellings are now an explicit list (no fuzzy
matching), the reading is logged, a mapping file can still set the kind, and pre-flight shows kind, margin and region."""
from __future__ import annotations

import sys
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.pipeline import analyse, plate_scope, plate_scope_line  # noqa: E402
from ibm_engine.source import Drawing  # noqa: E402


@pytest.mark.parametrize("title,kind,alias", [
    ("ENVIRONMENT PLAN", "environment", None),
    ("ENVIRONMENTAL MANAGEMENT PLAN", "environment", None),
    ("ENVIROMENT PLAN", "environment", "ENVIROMENT"),
    ("ENVIORNMENT PLAN", "environment", "ENVIORNMENT"),
    ("ENVIRNOMENT PLAN", "environment", "ENVIRNOMENT"),
    ("SURFACE PLAN", "surface", None),
    ("ENVELOPE PLAN", "other", None),               # not a spelling of ENVIRONMENT: no fuzzy matching
    ("SECTION PLAN", "other", None),
])
def test_title_gives_the_kind(title, kind, alias):
    k = Drawing._kind_of(Drawing.__new__(Drawing), title)
    assert k["kind"] == kind
    assert (alias is not None) == ('title spelling' in k.get("kind_basis", "")), k
    if alias:
        assert f'"{alias}"' in k["kind_basis"]


def _plan(tmp_path, title):
    """Surface plan + a second plate with this title, and a road drawn 40-110 m east of the lease on the second plate:
    map content with the environment margin (600 m), sheet content with the default one (12 m)."""
    dxf = SYN.make_plan(str(tmp_path / "e.dxf"), plates=("SURFACE PLAN", title))
    doc = ezdxf.readfile(dxf)
    road = doc.modelspace().add_line((900 + 250, 80), (900 + 320, 90), dxfattribs={"color": 64})
    doc.saveas(dxf)
    return dxf, road.dxf.handle


def _analyse(dxf, mapping=None):
    D, C = analyse(dxf, mapping=mapping, log=lambda s: None)
    C.close()
    return D


def test_misspelt_environment_plan_gets_the_environment_margin(tmp_path):
    dxf, road = _plan(tmp_path, "ENVIROMENT PLAN")
    D = _analyse(dxf)
    env = next(p for p in D.plates.values() if p["title"] == "ENVIROMENT PLAN")
    assert env["kind"] == "environment" and env["map_buffer_m"] == 600, (env["kind"], env["map_buffer_m"])
    assert 'title spelling "ENVIROMENT" read as ENVIRONMENT' == env["kind_basis"]
    assert env["map_buffer_basis"] == 'plate kind "environment"'
    assert D.ledger[road]["disposition"] == "map" and D.ledger[road]["plate"] == env["key"]
    assert any("ENVIROMENT" in d["text"] and d["case"] == 23 for d in D.decisions)    # logged, not silent
    surface = next(p for p in D.plates.values() if p["title"] == "SURFACE PLAN")
    assert surface["kind"] == "surface" and surface["map_buffer_m"] == 12 and surface["kind_basis"] == "title"
    scope = {r["title"]: r for r in plate_scope(D)}
    line = plate_scope_line(scope["ENVIROMENT PLAN"])            # what pre-flight shows before export
    assert "environment" in line and "ENVIROMENT" in line and "map margin 600 m" in line and "map region" in line
    assert scope["ENVIROMENT PLAN"]["region_ha"] > scope["SURFACE PLAN"]["region_ha"]


def test_mapping_file_kind_and_margin_overrides_are_honoured_and_shown(tmp_path):
    dxf, road = _plan(tmp_path, "ENVIROMENT PLAN")
    D = _analyse(dxf, {"plates": {"ENVIROMENT PLAN": {"kind": "other"}}})        # a reviewer says: not environment
    env = next(p for p in D.plates.values() if p["title"] == "ENVIROMENT PLAN")
    assert env["kind"] == "other" and env["kind_basis"] == "mapping file" and env["map_buffer_m"] == 12
    assert D.ledger[road]["disposition"] == "sheet"                # the margin, not the title, decides map content
    assert not any("ENVIROMENT" in d["text"] and "read as an environment plan" in d["text"] for d in D.decisions)
    D = _analyse(dxf, {"plates": {"ENVIROMENT PLAN": {"map_buffer_m": 150}}})
    env = next(p for p in D.plates.values() if p["title"] == "ENVIROMENT PLAN")
    assert env["map_buffer_m"] == 150 and env["map_buffer_basis"] == "mapping file"
    assert "map margin 150 m (mapping file)" in plate_scope_line(next(r for r in plate_scope(D) if r["title"] == "ENVIROMENT PLAN"))


def test_unknown_title_keeps_the_default_margin(tmp_path):
    """No guess: a title naming no plan kind stays 'other' with the default margin, and says so."""
    dxf, road = _plan(tmp_path, "SECTION PLAN")
    D = _analyse(dxf)
    p = next(p for p in D.plates.values() if p["title"] == "SECTION PLAN")
    assert p["kind"] == "other" and p["map_buffer_m"] == 12 and "names no plan kind" in p["kind_basis"]
    assert D.ledger[road]["disposition"] == "sheet"
