"""Why each Working_YearN shapefile exists or not, kept distinct: written / no working lines classified for that year /
working lines that enclose no new area / plate not exported / not produced in strict batches. A year without new
working must never read like a failed or missing export (the 1.75 GB drawing has no Working_Year2: nothing on plate
5B is classified as year-II working)."""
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

PLATES = ("SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN", "PROPOSED SECOND YEAR WORKING PLAN")


def _year2_ring(doc):
    """The year-II working ring on the second-year plate (third plate, x offset 1800)."""
    out = []
    for e in doc.modelspace().query("LWPOLYLINE"):
        if e.dxf.get("color") == SYN.YEAR_ACI[2]:
            xs = [p[0] for p in e.get_points("xy")]
            if all(1800 <= x <= 2700 for x in xs) and e.closed:
                out.append(e)
    assert len(out) == 1, len(out)
    return out[0]


def _run(tmp_path, dxf, **kw):
    R = run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, **kw), log=lambda s: None, overlays=False)
    man = json.loads((Path(R["out"]) / "run_manifest.json").read_text(encoding="utf-8"))
    qa = (Path(R["out"]) / "QA_REPORT.md").read_text(encoding="utf-8")
    return R, man, qa


def test_years_written(tmp_path):
    dxf = SYN.make_plan(str(tmp_path / "a.dxf"), plates=PLATES)
    R, man, qa = _run(tmp_path, dxf, batched_mode="single")
    ys = man["statuses"]["files"]["year_shapefiles"]
    assert ys["Working_Year1"]["status"] == "written" and ys["Working_Year2"]["status"] == "written"
    assert {"Working_Year1", "Working_Year2"} <= set(R["shp"]["zips"])


def test_no_working_lines_is_not_a_failure(tmp_path):
    dxf = SYN.make_plan(str(tmp_path / "b.dxf"), plates=PLATES)
    doc = ezdxf.readfile(dxf)
    doc.modelspace().delete_entity(_year2_ring(doc))
    doc.saveas(dxf)
    R, man, qa = _run(tmp_path, dxf, batched_mode="single")
    y2 = man["statuses"]["files"]["year_shapefiles"]["Working_Year2"]
    assert y2["status"] == "no_recognised_working" and y2["review"] and "no line on plate" in y2["detail"]
    assert "does not show that there is no year II working" in y2["detail"]
    assert any(i["what"].startswith("Year working not recognised") and i["flag"] == "🟡" for i in R["issues"])
    assert "Working_Year2" not in R["shp"]["zips"]
    assert not man["plate_export_failures"] and not man["plates_not_converted"]
    assert y2["detail"] in qa                                         # the area table says why, not just "—"


def test_batched_report_flags_unrecognised_year_working(tmp_path):
    """Batched mode (how the 1.75 GB drawing runs): the merged QA_REPORT.md must say why Working_Year2 is absent and
    keep it as a review item, not only the manifest and the batch reports (its QP list is capped at 200 items)."""
    dxf = SYN.make_plan(str(tmp_path / "bb.dxf"), plates=PLATES)
    doc = ezdxf.readfile(dxf)
    doc.modelspace().delete_entity(_year2_ring(doc))
    doc.saveas(dxf)
    R, man, qa = _run(tmp_path, dxf, batched_mode="batched", batch_mb=0.05)
    assert R.get("mode") == "batched"
    y2 = man["statuses"]["files"]["year_shapefiles"]["Working_Year2"]
    assert y2["status"] == "no_recognised_working" and y2["review"]
    assert "## Year shapefiles (Working_YearN)" in qa and y2["detail"] in qa
    assert "year working not recognised: review required" in qa and "not a failed export" in qa
    qp = qa.split("## QP action list", 1)[1].split("## Job status", 1)[0]
    assert "Year working not recognised — review required" in qp
    # listed right after the 🔴 items, so the 200-item cap on a big drawing cannot cut it
    first_yellow = next(ln for ln in qp.splitlines() if ln.startswith("| 🟡"))
    assert "Year working not recognised" in first_yellow, first_yellow
    assert "Working_Year2" in qa.split("## Job status", 1)[1].split("\n## ", 1)[0]     # answer 1 names it
    assert man["statuses"]["files"]["complete"] and not man["plate_export_failures"]


def test_no_new_area_is_distinct(tmp_path):
    dxf = SYN.make_plan(str(tmp_path / "c.dxf"), plates=PLATES)
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    msp.delete_entity(_year2_ring(doc))
    # an open year-II line inside the year-I footprint: classified as year-II working, encloses nothing new
    msp.add_lwpolyline([(1800 + 130, 130), (1800 + 150, 150), (1800 + 170, 160)], close=False, dxfattribs={"color": SYN.YEAR_ACI[2]})
    doc.saveas(dxf)
    R, man, qa = _run(tmp_path, dxf, batched_mode="single")
    y2 = man["statuses"]["files"]["year_shapefiles"]["Working_Year2"]
    assert y2["status"] == "no_new_area" and "enclose no" in y2["detail"] and y2["review"], y2
    assert "does not show that there is no year II working" in y2["detail"]
    assert any(i["what"].startswith("Year working lines enclose no new area") for i in R["issues"])
    assert "Working_Year2" not in R["shp"]["zips"] and not man["plate_export_failures"]
    assert y2["detail"] in qa


def test_strict_batches_never_call_a_skipped_year_a_failed_export(tmp_path):
    dxf = SYN.make_plan(str(tmp_path / "d.dxf"), plates=PLATES)
    R, man, qa = _run(tmp_path, dxf, batched_mode="batched", batch_mb=0.05, batched_combined=False)
    files = man["statuses"]["files"]
    assert files["omitted"] and "strict batches" in files["omitted"][0]
    assert not any(v["status"] == "plate_not_exported" for v in files["year_shapefiles"].values())
