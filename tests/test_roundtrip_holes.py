"""The round-trip check compares each written polygon's holes with its source's, one for one (validation of
4-7 December 2026: the outer-ring Hausdorff distance could not see a missing, moved or added hole, and the area check
saw one only when it was large against the polygon). A KMZ altered after writing is checked against the classified
source drawing."""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path
from shapely.geometry import Polygon

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine import checks  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import analyse, run  # noqa: E402

PLATE = "PROPOSED_FIRST_YEAR_WORKING_PLAN"


def test_holes_use_an_available_pairing_within_the_tolerance():
    def hole(x):
        return [(x-.005,-.005),(x+.005,-.005),(x+.005,.005),(x-.005,.005)]
    outer=[(-5,-5),(5,-5),(5,5),(-5,5)]
    source=Polygon(outer,[hole(0),hole(.08)])
    written=Polygon(outer,[hole(-.041),hole(.039)])
    assert source.is_valid and written.is_valid
    missing,added,moved,worst=checks.hole_differences(written,source,DEFAULT.roundtrip_hausdorff_m)
    assert (missing,added,moved)==(0,0,0) and worst<=DEFAULT.roundtrip_hausdorff_m


@pytest.fixture(scope="module")
def export(tmp_path_factory):
    """A year plate with a mineral-reject hatch that has an island: written as a polygon with one hole."""
    d = tmp_path_factory.mktemp("holes")
    dxf = SYN.make_plan(str(d / "plan.dxf"))
    doc = ezdxf.readfile(dxf)
    ox = 900.0
    h = doc.modelspace().add_hatch(color=5)
    h.set_pattern_fill("AR-B88", color=5, scale=0.02)
    h.paths.add_polyline_path([(ox + 130, 20), (ox + 175, 20), (ox + 175, 60), (ox + 130, 60)], is_closed=True, flags=1)
    h.paths.add_polyline_path([(ox + 140, 30), (ox + 152, 30), (ox + 152, 42), (ox + 140, 42)], is_closed=True, flags=16)
    doc.saveas(dxf)
    R = run(dxf, d / "out", overlays=False, log=lambda s: None)
    kmz = next(Path(R["out"]).rglob(f"*{PLATE}.kmz"))
    D, C = analyse(dxf, log=lambda s: None)
    return D, C, kmz, h.dxf.handle, R


def _altered(kmz, handle, change, tmp_path):
    """A copy of the KMZ whose polygon of `handle` has its inner rings changed by change(list of rings)."""
    with zipfile.ZipFile(kmz) as z:
        text = z.read("doc.kml").decode("utf-8")
    start = text.index(f"DXF handle {handle}")
    a, b = text.rfind("<Placemark", 0, start), text.index("</Placemark>", start)
    pm = text[a:b]
    rings = re.findall(r"<innerBoundaryIs><LinearRing><coordinates>(.*?)</coordinates></LinearRing></innerBoundaryIs>", pm)
    assert len(rings) == 1
    parsed = [[tuple(map(float, p.split(","))) for p in r.split()] for r in rings]
    new = change(parsed)
    inner = "".join("<innerBoundaryIs><LinearRing><coordinates>" + " ".join(",".join(f"{v:.9f}" for v in p) for p in r)
                    + "</coordinates></LinearRing></innerBoundaryIs>" for r in new)
    pm2 = re.sub(r"(<innerBoundaryIs>.*</innerBoundaryIs>)", lambda _m: inner, pm, flags=re.S)
    out = tmp_path / kmz.name
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", text[:a] + pm2 + text[b:])
    return out


def _shift(ring, dlon, dlat):
    return [(x + dlon, y + dlat, *rest) for x, y, *rest in ring]


def _fails_for(D, C, kmz, handle):
    res = checks.roundtrip(D, C, str(kmz), PLATE, DEFAULT)
    return res, [why for h, _name, why in res["fails"] if h == handle]


def test_the_written_hole_matches_its_source(export):
    D, C, kmz, handle, R = export
    res, fails = _fails_for(D, C, kmz, handle)
    assert fails == [] and res["polygons_with_holes"] >= 1 and res["worst_hole_m"] < DEFAULT.roundtrip_hausdorff_m
    assert all(v["ok"] for v in R["checks8"]["roundtrip"].values())                # no new failure on a true export


def test_a_missing_hole_is_found(export, tmp_path):
    D, C, kmz, handle, _ = export
    _, fails = _fails_for(D, C, _altered(kmz, handle, lambda rings: [], tmp_path), handle)
    assert "1 hole(s) of the source not written" in fails


def test_a_moved_hole_is_found(export, tmp_path):
    D, C, kmz, handle, _ = export
    altered = _altered(kmz, handle, lambda rings: [_shift(rings[0], 0.00008, 0.00008)], tmp_path)    # about 9 m
    res, fails = _fails_for(D, C, altered, handle)
    assert any(f.startswith("1 hole(s) moved or changed (up to") for f in fails), fails
    assert res["worst_hole_m"] > 5


def test_an_added_hole_is_found_even_when_tiny(export, tmp_path):
    D, C, kmz, handle, _ = export
    def add(rings):
        x, y = rings[0][0][:2]
        tiny = [(x + 0.00003, y + 0.00003), (x + 0.000034, y + 0.00003), (x + 0.000034, y + 0.000034),
                (x + 0.00003, y + 0.000034), (x + 0.00003, y + 0.00003)]                           # about 0.4 m
        return rings + [tiny]
    _, fails = _fails_for(D, C, _altered(kmz, handle, add, tmp_path), handle)
    assert "1 hole(s) written that the source does not have" in fails
    assert not any("area differs" in f for f in fails)          # the area check alone would not have seen it
