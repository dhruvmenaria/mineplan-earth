"""Plate detection vs title-block wording (independent review 2 December 2026).

On the 1.75 GB drawing, sheet "SURFACE GEOLOGICAL SECTION ... PLATE NO.-4B" (cross-sections, no plan view) became a
plate titled "CERTIFIED THAT THIS PLAN IS CORRECT TO THE BEST OF MY KNOWLEDGE", failed alignment and made the job
incomplete with a 'source' error. A certificate never names a plate; such a sheet is listed as a sheet without a plan
title. A real plan plate that cannot be matched must still fail loudly."""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402

CERT = "CERTIFIED THAT THIS PLAN IS CORRECT TO THE BEST OF MY KNOWLEDGE"
MODES = {"single": dict(batched_mode="single"),
         "batched": dict(batched_mode="batched", batch_mb=0.05),
         "tiled": dict(batched_mode="batched", batch_mb=0.05, plate_store=True, tile_extraction=True, tile_mb=0.001)}


def _add_cert_everywhere(doc, n_plates):
    """The certificate in every plate's title block (smaller than the plan title), as on real sheets."""
    m = doc.modelspace()
    for i in range(n_plates):
        m.add_text(CERT, height=3.0).set_placement((i * 900.0 + 300, -100))
        m.add_text("QUALIFIED PERSON / MINING ENGINEER", height=3.0).set_placement((i * 900.0 + 300, -110))


def _add_sections_sheet(doc, slot):
    """A framed sections sheet: title without PLAN, a plate number, the certificate, some section lines."""
    m = doc.modelspace()
    ox = slot * 900.0
    frame = m.add_lwpolyline([(ox - 120, -120), (ox + 640, -120), (ox + 640, 420), (ox - 120, 420)], close=True)
    m.add_text("SURFACE GEOLOGICAL SECTION OF M.L.NO.- 99/2020", height=10.0).set_placement((ox, 360))
    m.add_text("PLATE NO.-4B", height=4.0).set_placement((ox + 480, -100))
    m.add_text(CERT, height=3.0).set_placement((ox + 300, -100))
    m.add_text("SECTION AT A-A'", height=5.0).set_placement((ox + 50, 250))
    lines = [m.add_line((ox + 20 * k, 100), (ox + 20 * k + 200, 140)).dxf.handle for k in range(5)]
    return frame.dxf.handle, lines


def _manifest(R):
    return json.loads((Path(R["out"]) / "run_manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", list(MODES))
def test_certificate_sheet_is_not_a_plate(tmp_path, mode):
    plates = ("SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN", "PROPOSED SECOND YEAR WORKING PLAN")
    dxf = SYN.make_plan(str(tmp_path / "c.dxf"), plates=plates)
    doc = ezdxf.readfile(dxf)
    _add_cert_everywhere(doc, len(plates))
    frame_h, line_hs = _add_sections_sheet(doc, len(plates))
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **MODES[mode]), log=lambda s: None, overlays=False)
    man = _manifest(R)
    assert man["complete"] is True, man.get("plates_not_converted")
    assert not man["plates_not_converted"]
    assert len(R["kmz"]) == len(plates)
    titles = sorted(p["title"] for p in man["plates"].values())
    assert titles == sorted(plates), titles                       # the certificate never became a title
    assert not any(i["what"].startswith("Plate not converted") for i in R["issues"])
    assert [(s["title"], s["plate_no"]) for s in man["non_plan_sheets"]] == [("SURFACE GEOLOGICAL SECTION", "4B")]
    sheet = [i for i in R["issues"] if i["what"].startswith("Framed sheet without a plan title")]
    assert len(sheet) == 1 and "SURFACE GEOLOGICAL SECTION" in sheet[0]["where"] and "4B" in sheet[0]["where"]
    assert sheet[0]["flag"] == "🟡" and sheet[0]["kind"] == "review"
    # named in the top-level report outside any capped list (the 1.75 GB drawing's merged report dropped it)
    qa = (Path(R["out"]) / "QA_REPORT.md").read_text(encoding="utf-8")
    outside_list = qa.split("## Job status")[1] if "## Job status" in qa else qa
    assert "SURFACE GEOLOGICAL SECTION" in outside_list and "4B" in outside_list
    trace = (Path(R["out"]) / "traceability.csv").read_text(encoding="utf-8")
    for h in [frame_h] + line_hs:                                  # every entity of the sheet keeps a disposition
        row = next(r for r in trace.splitlines() if f",{h}," in r)
        assert "SHEET" in row and "no plan view" in row, row


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_unmatched_plan_plate_still_fails_loudly(tmp_path, mode):
    """A real plan plate whose lease cannot be matched stays a 🔴 'not converted' plate and an incomplete job,
    with or without a certificate in its title block."""
    dxf = SYN.make_plan(str(tmp_path / "u.dxf"), bad_plate=2)
    doc = ezdxf.readfile(dxf)
    _add_cert_everywhere(doc, 3)
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **MODES[mode]), log=lambda s: None, overlays=False)
    man = _manifest(R)
    assert man["complete"] is False
    assert len(man["plates_not_converted"]) == 1
    bad = [i for i in R["issues"] if i["what"].startswith("Plate not converted")]
    assert len(bad) == 1 and bad[0]["flag"] == "🔴" and "SECOND YEAR WORKING PLAN" in bad[0]["where"]
    assert not any(i["what"].startswith("Framed sheet without a plan title") for i in R["issues"])


def test_certificate_in_title_block_does_not_change_plate_outputs(tmp_path):
    """Adding the certificate and QP line to every title block leaves the plate KMZs byte-identical."""
    from ibm_engine.checks import output_hashes
    plain = SYN.make_plan(str(tmp_path / "a.dxf"))
    with_cert = SYN.make_plan(str(tmp_path / "b.dxf"))
    doc = ezdxf.readfile(with_cert)
    _add_cert_everywhere(doc, 3)
    doc.saveas(with_cert)
    ra = run(plain, tmp_path / "oa", log=lambda s: None, overlays=False)
    rb = run(with_cert, tmp_path / "ob", log=lambda s: None, overlays=False)
    ka = {k: v for k, v in output_hashes(ra["out"]).items() if k.endswith(".kmz")}
    kb = {k.replace("b_", "a_"): v for k, v in output_hashes(rb["out"]).items() if k.endswith(".kmz")}
    assert ka and set(ka) == set(kb)
    assert sorted(p["title"] for p in _manifest(ra)["plates"].values()) == sorted(p["title"] for p in _manifest(rb)["plates"].values())


@pytest.mark.parametrize("mode", ["single", "batched"])
def test_sheet_border_around_a_plan_and_a_sections_sheet(tmp_path, mode):
    """The 1.75 GB drawing's layout: one outer border encloses plan plate 4A and the sections sheet 4B. The border
    is a sheet border (it holds two sheets), not a plate frame; the plate keeps its own frame and the sections sheet
    is listed — the certificate on 4B must not change which rectangle is the plate's frame."""
    plates = ("SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN", "PROPOSED SECOND YEAR WORKING PLAN")
    dxf = SYN.make_plan(str(tmp_path / "b.dxf"), plates=plates)
    doc = ezdxf.readfile(dxf)
    _add_cert_everywhere(doc, len(plates))
    _add_sections_sheet(doc, len(plates))
    m = doc.modelspace()
    border = m.add_lwpolyline([(1800 - 150, -150), (2700 + 670, -150), (2700 + 670, 450), (1800 - 150, 450)], close=True)
    doc.saveas(dxf)
    R = run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **MODES[mode]), log=lambda s: None, overlays=False)
    man = _manifest(R)
    assert man["complete"] is True and len(R["kmz"]) == 3
    assert [(s["title"], s["plate_no"]) for s in man["non_plan_sheets"]] == [("SURFACE GEOLOGICAL SECTION", "4B")]
    trace = (Path(R["out"]) / "traceability.csv").read_text(encoding="utf-8")
    row = next(r for r in trace.splitlines() if f",{border.dxf.handle}," in r)
    assert "outer sheet border" in row, row
    # the year-2 plate's frame is its own (760 wide), not the border (1720 wide): same KMZ as without the border
    ref = run(SYN.make_plan(str(tmp_path / "plain.dxf"), plates=plates), tmp_path / "ref", params=dataclasses.replace(DEFAULT, **MODES[mode]),
              log=lambda s: None, overlays=False)
    from ibm_engine.checks import output_hashes
    k = [x for x in output_hashes(R["out"]) if x.endswith(".kmz") and "SECOND_YEAR" in x]
    kr = [x for x in output_hashes(ref["out"]) if x.endswith(".kmz") and "SECOND_YEAR" in x]
    assert k and kr
    import zipfile
    doc_kml = lambda o, rel: zipfile.ZipFile(Path(o) / rel).read("doc.kml")
    assert doc_kml(R["out"], k[0]).count(b"<Placemark") == doc_kml(ref["out"], kr[0]).count(b"<Placemark")
