"""Coordinate labels (shared parser), control identity, lease selection by correspondence, symmetric
boundaries and bounded ring matching."""
import math
import sys
from pathlib import Path

import ezdxf
import pytest
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_sheets  # noqa: E402
from ibm_engine import align  # noqa: E402
from ibm_engine.pipeline import analyse, run  # noqa: E402
from ibm_engine.source import GeorefNeeded  # noqa: E402

E0, N0, EPSG = 339000.0, 3001300.0, 32643


def dms(v):
    d = int(v)
    m = int((v - d) * 60)
    s = (v - d - m / 60) * 3600
    return d, m, s


# ------------------------------------------------------------------ parsing
@pytest.mark.parametrize("text,lat,lon,fmt", [
    ("N24°44'3.52\" E73°48'34.45\"", 24 + 44 / 60 + 3.52 / 3600, 73 + 48 / 60 + 34.45 / 3600, "N/E prefixed DMS"),
    ("27° 07' 51.98\" 73° 22' 39.81\"", 27 + 7 / 60 + 51.98 / 3600, 73 + 22 / 60 + 39.81 / 3600, "unprefixed"),
    ("27\u00c2\u00b0 07' 51.98\"\\P73\u00c2\u00b0 22' 39.81\"", 27 + 7 / 60 + 51.98 / 3600, 73 + 22 / 60 + 39.81 / 3600, "unprefixed"),
    ("27%%d 07' 51.98\" 73%%d 22' 39.81\"", 27 + 7 / 60 + 51.98 / 3600, 73 + 22 / 60 + 39.81 / 3600, "unprefixed"),
    ("27º 08'.03\" 73º 22' 52.32\"", 27 + 8 / 60 + 0.03 / 3600, 73 + 22 / 60 + 52.32 / 3600, "unprefixed"),
    ("N27 12 24.95 E73 52 29.34", 27 + 12 / 60 + 24.95 / 3600, 73 + 52 / 60 + 29.34 / 3600, "without degree sign"),
])
def test_shared_parser_formats(text, lat, lon, fmt):
    labs = plan_sheets.coordinate_labels([(0, 0, text, "H1", 2.0)], spaced_dms=True)
    assert len(labs) == 1 and fmt in labs[0]["format"]
    assert abs(labs[0]["lat"] - lat) < 1e-9 and abs(labs[0]["lon"] - lon) < 1e-9 and labs[0]["handle"] == "H1"


@pytest.mark.parametrize("text", ["61° 07' 51.98\" 73° 22' 39.81\"",      # latitude outside India
                                  "27° 75' 51.98\" 73° 22' 39.81\"",      # minutes >= 60
                                  "Scale 1:1000", "RL 312.5"])
def test_shared_parser_rejects(text):
    assert plan_sheets.coordinate_labels([(0, 0, text)], spaced_dms=True) == []


def test_main_app_parser_output_is_unchanged_by_default():
    """The spaced format is opt-in: plan_sheets._gps_coordinates keeps its old behaviour."""
    assert plan_sheets._gps_coordinates([(0, 0, "N27 12 24.95 E73 52 29.34")]) == []
    assert len(plan_sheets._gps_coordinates([(0, 0, "27° 07' 51.98\" 73° 22' 39.81\""),
                                             (5, 5, "27° 07' 51.98\" 73° 22' 39.81\"")])) == 1   # duplicates collapse


# ------------------------------------------------------------------ a square lease with an inner barrier
def square_plan(path, labels="corners", rot=0.0):
    """300 m square lease (continuous red), 7.5 m barrier (dashed), unprefixed DMS labels; drawing rotated by rot°."""
    doc = ezdxf.new("R2013", setup=True)
    msp = doc.modelspace()
    a = math.radians(rot)

    def D(p):
        return (p[0] * math.cos(a) - p[1] * math.sin(a) + 1000, p[0] * math.sin(a) + p[1] * math.cos(a) + 1000)
    lease = [(0, 0), (300, 0), (300, 300), (0, 300)]
    barrier = [(7.5, 7.5), (292.5, 7.5), (292.5, 292.5), (7.5, 292.5)]
    msp.add_lwpolyline([(500, 500), (1700, 500), (1700, 1500), (500, 1500)], close=True)
    msp.add_text("SURFACE PLAN OF M.L.NO.- 02/1995", dxfattribs={"height": 12, "insert": (600, 1450)})
    t = msp.add_mtext("Village - X\\PArea - 9.00 Hect. , Scale -1:2000", dxfattribs={"char_height": 4})
    t.set_location((1400, 560))
    msp.add_lwpolyline([D(p) for p in lease], close=True, dxfattribs={"color": 1})
    msp.add_lwpolyline([D(p) for p in barrier], close=True, dxfattribs={"color": 11, "linetype": "DASHED"})
    tf = Transformer.from_crs(EPSG, 4326, always_xy=True)
    for j, (x, y) in enumerate(lease):
        lon, lat = tf.transform(E0 + x, N0 + y)
        (d1, m1, s1), (d2, m2, s2) = dms(lat), dms(lon)
        txt = f"{d1}° {m1:02d}' {s1:05.2f}\"\\P{d2}° {m2:02d}' {s2:05.2f}\""
        if labels == "corners":
            cx, cy = D((x + (-20 if x == 0 else 20), y + (-20 if y == 0 else 20)))
        else:                                  # a list far from the lease: positions say nothing
            cx, cy = 600, 1300 - 30 * j
        m = msp.add_mtext(txt, dxfattribs={"char_height": 3})
        m.set_location((cx, cy))
    doc.saveas(path)
    return path


def test_square_lease_is_chosen_by_scale_and_oriented_by_label_positions(tmp_path):
    """The barrier also fits the four coordinates — but only with scale 1.0526 (300/285). The lease fits rigidly.
    All four rotations fit a square equally; the label positions decide (rotation ~0°, not 180°)."""
    D, C = analyse(square_plan(str(tmp_path / "sq.dxf")), log=lambda s: None)
    rep = D.lease_report
    assert rep["method"] == "coordinate correspondence" and rep["established"]
    assert rep["reference"]["area_ha"] == 9.0
    barrier = [a for a in rep["alternatives"] if a["area_ha"] == 8.1225]
    assert barrier and "scale 1.05" in barrier[0]["status"]
    assert D.calibration["method"] == "rigid" and abs(D.calibration["scale"] - 1) < 1e-3
    assert abs(D.fit["rot_deg"]) < 0.01 and D.calibration["rms_m"] < 0.2
    assert len(D.correspondence["solutions"]) == 4 and "label positions" in D.correspondence["how"]
    assert set(D.calibration["checks"]) and max(v["rigid_m"] for v in D.calibration["checks"].values()) < 0.5


def test_rotated_drawing_of_a_square_lease(tmp_path):
    D, C = analyse(square_plan(str(tmp_path / "sq30.dxf"), rot=30.0), log=lambda s: None)
    assert abs(D.fit["rot_deg"] + 30.0) < 0.01


def test_square_lease_without_label_positions_is_ambiguous_not_guessed(tmp_path):
    with pytest.raises(GeorefNeeded) as ei:
        analyse(square_plan(str(tmp_path / "sqlist.dxf"), labels="list"), log=lambda s: None)
    assert "symmetric" in str(ei.value)


# ------------------------------------------------------------------ bounded ring matching
def test_match_rings_work_limit_is_a_status_not_a_guess():
    a = [(math.cos(t / 40 * 2 * math.pi) * 100, math.sin(t / 40 * 2 * math.pi) * 100 + (t % 3)) for t in range(40)]
    b = [(x + 5, y - 3) for x, y in a[:-3]]
    r = align.match_rings(a, b, 0.5, budget=align.Budget(max_evals=5, max_seconds=10))
    assert r["status"] == "work_limit" and "R" not in r


def test_match_rings_symmetric_square_rotated_is_ambiguous_without_letters():
    sq = [(0, 0), (100, 0), (100, 100), (0, 100)]
    a = math.radians(37)
    rot = [(x * math.cos(a) - y * math.sin(a) + 50, x * math.sin(a) + y * math.cos(a) - 20) for x, y in sq]
    r = align.match_rings(rot, sq, 0.5)
    assert r["status"] == "ambiguous" and len(r["alternatives"]) == 4
    r2 = align.match_rings(rot, sq, 0.5, ref_letters=list("ABCD"), src_letters=list("ABCD"))
    from ibm_engine.util import rot_deg
    assert r2["status"] == "aligned" and r2["rule"] == "pillar letters" and abs(rot_deg(r2["R"]) + 37) < 1e-6


def test_match_rings_translation_copy_and_cancellation():
    sq = [(0, 0), (100, 0), (100, 100), (0, 100)]
    r = align.match_rings([(x + 7, y + 9) for x, y in sq], sq, 0.5)
    assert r["status"] == "aligned" and "translation" in r["method"] and r["note"]       # symmetric: plate-copy rule, reported

    class CancelledError(Exception):
        pass

    def cancel():
        raise CancelledError()
    r = align.match_rings([(x + 7, y + 9) for x, y in sq], sq, 0.5, budget=align.Budget(cancel=cancel))
    assert r["status"] == "cancelled"
