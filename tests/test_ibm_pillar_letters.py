"""A letter is recorded as carried by a pillar placemark only when a placemark of that name is written.

Follow-up review of 3 December 2026. Mitra: the text "X" (108FE) beside pillar H on the fifth-year plate was
recorded as "pillar letter — carried by the pillar placemark", but the export's pillars are A-I. It is not a pillar
letter: the corner beside it is lettered H, and it differs from the plate's pillar letters in colour, height and font;
nothing in the drawing says what it is, so it is kept for review. Rampal: corners lettered E and F were recorded as
carried, but no pillar placemark is named E or F (the printed coordinates name the pillars, and letters and
coordinates do not pair up there); and "E" (1A6919) beside corner A of plate 4 is the end of section E-E', whose
partner "E'" is drawn in the same style on that plate.
"""
from __future__ import annotations

import csv
import math
import sys
import types
from pathlib import Path

import ezdxf

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as S  # noqa: E402
from ibm_engine import checks  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402

QUIET = dict(log=lambda s: None, overlays=False)


def _trace(R):
    with (Path(R["out"]) / "traceability.csv").open(encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _letters(rows):
    return [r for r in rows if r["resolved_feature"] == "PILLARTXT (label)" and "pillar letter" in r["reason"]]


def _conservation_ok(R):
    c = R["checks8"]["conservation"]
    assert all(v["ok"] for v in c.values()), c
    return c


def test_a_stray_letter_beside_a_corner_is_not_a_pillar_letter(tmp_path):
    dxf = S.make_plan(str(tmp_path / "x.dxf"))
    doc = ezdxf.readfile(dxf)
    bx, by = S.LEASE[1]
    t = doc.modelspace().add_text("X", height=2, dxfattribs={"color": 7})
    t.set_placement((900 + bx - 6, by + 1))          # year-I plate: 6 m inside corner B, which is lettered B
    stray = t.dxf.handle
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    rows = _trace(R)
    x = next(r for r in rows if r["handle"] == stray)
    # not a pillar letter, and not given a category by the single-letter section-end pattern either: kept for review
    assert x["resolved_feature"] == "UNRESOLVED (label)" and x["confidence"] == "LOW", x
    assert "carried by the pillar placemark" not in x["reason"] and "kept for review" in x["reason"]
    assert 'no pillar placemark is named "X"' in x["reason"] and 'lettered "B"' in x["reason"], x["reason"]
    assert x["kmz_folder"] and not x["kmz_folder"].startswith("—")              # delivered, kept for review
    assert any(stray in {h for h, _ in k["placemarks"]} for k in R["kmz"].values())
    c = _conservation_ok(R)
    # count reconciliation, per plate: the engine's check against the pillars written in each KMZ, and the
    # traceability's letters recorded as carried
    for pk, k in R["kmz"].items():
        assert sorted(k["pillars"]) == ["A", "B", "C", "D"], (pk, k["pillars"])
        assert c[pk]["pillar_letters"] == {"carried": 4, "no_placemark": [], "claimed_not_written": []}, pk
    by_plate = {}
    for r in _letters(rows):
        if r["kmz_folder"] == "LEASE BOUNDARY (pillar placemark)":
            by_plate.setdefault(r["plate"], []).append(r["reason"].split(" ")[0])
    assert len(by_plate) == len(R["kmz"]) and all(sorted(v) == ["A", "B", "C", "D"] for v in by_plate.values()), by_plate


def test_a_letter_beside_a_corner_with_its_primed_partner_is_a_section_end(tmp_path):
    """Rampal plate 4: "E" (1A6919) 9 m from corner A, with "E'" in the same style on the plate, ends section E-E'."""
    dxf = S.make_plan(str(tmp_path / "e.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    bx, by = S.LEASE[1]
    end = msp.add_text("E", height=2, dxfattribs={"color": 7})
    end.set_placement((900 + bx - 6, by + 1))            # year-I plate, beside corner B
    other = msp.add_text("E'", height=2, dxfattribs={"color": 7})
    other.set_placement((900 + 100, 100))               # the other end, inside the lease, away from the corners
    lone = msp.add_text("E'", height=5, dxfattribs={"color": 7})
    lone.set_placement((1800 + 100, 100))               # a different height on another plate is not a partner
    stray = msp.add_text("E", height=2, dxfattribs={"color": 7})
    stray.set_placement((1800 + bx - 6, by + 1))
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    rows = {r["handle"]: r for r in _trace(R)}
    e, p = rows[end.dxf.handle], rows[other.dxf.handle]
    assert p["resolved_feature"] not in ("PILLARTXT (label)", "UNRESOLVED (label)"), p
    assert (e["resolved_feature"], e["kmz_folder"], e["confidence"]) == (p["resolved_feature"], p["kmz_folder"], p["confidence"]), (e, p)
    assert f'its partner "E\'" ({other.dxf.handle}) is on this plate — read as a section-line end' in e["reason"], e["reason"]
    assert 'lettered "B"' in e["reason"] and "carried" not in e["reason"]
    s = rows[stray.dxf.handle]                          # no partner of its own style on its plate: kept for review
    assert s["resolved_feature"] == "UNRESOLVED (label)" and "kept for review" in s["reason"], s
    c = _conservation_ok(R)
    for pk in R["kmz"]:
        assert c[pk]["pillar_letters"] == {"carried": 4, "no_placemark": [], "claimed_not_written": []}, pk


def test_a_corner_letter_without_a_pillar_placemark_is_not_carried(tmp_path):
    dxf = S.make_plan(str(tmp_path / "d.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    corner = S.LEASE[3]                                   # the surface plan's printed coordinate of corner D
    label = min((m for m in msp.query("MTEXT") if m.dxf.get("color") == 1),
                key=lambda m: math.dist((m.dxf.insert.x, m.dxf.insert.y), corner))
    msp.delete_entity(label)
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    rows = _trace(R)
    assert all(sorted(k["pillars"]) == ["A", "B", "C"] for k in R["kmz"].values())
    d = [r for r in _letters(rows) if r["reason"].startswith("D ")]
    assert len(d) == len(R["kmz"]) and all(r["kmz_folder"] == "— (no pillar placemark)" for r in d), d
    assert all('no pillar placemark is named "D"' in r["reason"] and "carried by" not in r["reason"] for r in d)
    c = _conservation_ok(R)
    for pk in R["kmz"]:
        pl = c[pk]["pillar_letters"]
        assert pl["carried"] == 3 and len(pl["no_placemark"]) == 1 and pl["claimed_not_written"] == []


def test_the_completeness_check_refuses_a_letter_whose_pillar_is_not_written():
    """A letter recorded as carried by pillar Z, when the plate's KMZ has no pillar Z, is a lost text."""
    D = types.SimpleNamespace(entities=[types.SimpleNamespace(dxf=types.SimpleNamespace(handle=h)) for h in ("A1", "A2")],
                              ledger={h: {"plate": "P", "disposition": "map"} for h in ("A1", "A2")}, plates={"P": {}})
    C = types.SimpleNamespace(items={"P": []}, labels={"P": [{"h": "A1", "feat": "PILLARTXT", "carried_by": "A"},
                                                            {"h": "A2", "feat": "PILLARTXT", "carried_by": "Z"}]})
    r = checks.conservation(D, C, {"P": []}, pillars={"P": ["A"]})["P"]
    assert not r["ok"] and r["lost_text"] == ["A2"]
    assert r["pillar_letters"] == {"carried": 1, "no_placemark": [], "claimed_not_written": ["A2"]}
    assert checks.conservation(D, C, {"P": []}, pillars={"P": ["A", "Z"]})["P"]["ok"]


def test_a_point_on_a_corner_is_carried_only_by_a_written_pillar_placemark(tmp_path):
    """A POINT on a lease corner (PILLARPT) is not drawn; it is carried only when a pillar placemark is at that corner."""
    dxf = S.make_plan(str(tmp_path / "p.dxf"))
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    corner_d = S.LEASE[3]
    label = min((m for m in msp.query("MTEXT") if m.dxf.get("color") == 1),
                key=lambda m: math.dist((m.dxf.insert.x, m.dxf.insert.y), corner_d))
    msp.delete_entity(label)                              # corner D has no printed coordinate, so no pillar placemark
    a = msp.add_point((900 + S.LEASE[0][0], S.LEASE[0][1])).dxf.handle
    d = msp.add_point((900 + corner_d[0], corner_d[1])).dxf.handle
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", **QUIET)
    rows = {r["handle"]: r for r in _trace(R)}
    assert rows[a]["resolved_feature"] == "PILLARPT" and rows[a]["kmz_folder"] == "LEASE BOUNDARY (pillar placemark)", rows[a]
    assert 'carried by the pillar placemark "A"' in rows[a]["reason"], rows[a]["reason"]
    assert rows[d]["resolved_feature"] == "PILLARPT" and rows[d]["kmz_folder"] == "— (no pillar placemark)", rows[d]
    assert "no pillar placemark at this corner" in rows[d]["reason"] and "carried" not in rows[d]["reason"], rows[d]["reason"]
    c = _conservation_ok(R)
    pts = sorted((c[pk]["pillar_points"] for pk in R["kmz"]), key=lambda v: -v["carried"])
    assert pts[0] == {"carried": 1, "no_placemark": [d], "claimed_not_written": []}, pts      # the year-I plate
    assert all(v == {"carried": 0, "no_placemark": [], "claimed_not_written": []} for v in pts[1:]), pts


def test_the_completeness_check_refuses_a_point_whose_pillar_is_not_written():
    D = types.SimpleNamespace(entities=[types.SimpleNamespace(dxf=types.SimpleNamespace(handle="P1"))],
                              ledger={"P1": {"plate": "P", "disposition": "map"}}, plates={"P": {}})
    C = types.SimpleNamespace(items={"P": [{"h": "P1", "feat": "PILLARPT", "carried_by": "Z"}]}, labels={"P": []})
    r = checks.conservation(D, C, {"P": []}, pillars={"P": ["A"]})["P"]
    assert not r["ok"] and r["lost"] == ["P1"]
    assert r["pillar_points"] == {"carried": 0, "no_placemark": [], "claimed_not_written": ["P1"]}
    assert checks.conservation(D, C, {"P": []}, pillars={"P": ["Z"]})["P"]["ok"]
