"""The 7.5 m barrier in Google Earth files that lack it (survey.barrier): right distance and place, each plan of a file by itself, a drawn one never
doubled, the rest of the file byte for byte, and a plain reason where no line can be made."""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
from pyproj import Transformer
from shapely.geometry import Point, Polygon

sys.path.insert(0, str(Path(__file__).parent))
from survey import barrier as B  # noqa: E402
from survey import overlay  # noqa: E402
from survey.raster import SurveyError  # noqa: E402

E0, N0 = 456000.0, 2774000.0
UTM = Transformer.from_crs(4326, 32643, always_xy=True)
BACK = Transformer.from_crs(32643, 4326, always_xy=True)
LEASE = [(0, 0), (200, 0), (200, 80), (90, 80), (90, 200), (0, 200)]                                        # one inward corner
DRAWN = [(7.5, 7.5), (192.5, 7.5), (192.5, 72.5), (82.5, 72.5), (82.5, 192.5), (7.5, 192.5)]


def coords(pts):
    return " ".join("%.9f,%.9f,0" % BACK.transform(E0 + x, N0 + y) for x, y in [*pts, pts[0]])


def shape(name, pts, line=False, see=""):
    c = f"<coordinates>{coords(pts)}</coordinates>"
    g = f"<LineString>{c}</LineString>" if line else f"<Polygon><outerBoundaryIs><LinearRing>{c}</LinearRing></outerBoundaryIs></Polygon>"
    return f"<Placemark><name>{name}</name>{see}<description><![CDATA[<b>7.5 M. BARRIER & more</b>]]></description>{g}</Placemark>"


def legend(name, pts, see="", **k):
    return f"<Document><name>{name}</name>{see}<open>0</open>{shape(name, pts, see=see, **k)}</Document>"


def kml(body, root="Folder", name="SURFACE PLAN"):
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><{root}><name>{name}</name>{body}</{root}>\n</kml>'.encode()


def lines(data, tmp_path):
    f = tmp_path / "x.kml"
    f.write_bytes(data)
    got = [q for q in overlay.read_file(f)["features"] if B.is_barrier(q["name"]) and q["kind"] != "point"]
    return [Polygon([(x - E0, y - N0) for x, y in (UTM.transform(*p) for p in q["coords"])], [[(x - E0, y - N0) for x, y in (UTM.transform(*p) for p in h)]
                                                                                              for h in q["holes"]]) for q in got]


def test_the_line_keeps_the_distance_and_nothing_else_changes(tmp_path):
    old = kml(legend("LEASE BOUNDARY", LEASE) + legend("EXIST. PIT", [(20, 20), (40, 20), (40, 40)]))
    new, res = B.add(old)
    assert res == {"added": 1, "there": 0, "why": [], "near": None}
    line, = lines(new, tmp_path)
    assert line.hausdorff_distance(Polygon(DRAWN)) < 0.02 and len(line.exterior.coords) == 7                 # as OFFSET draws it, also at the inward corner
    at = new.index(b"\n<Folder><name>7.5 M. STATUTORY BARRIER")
    n = len(new) - len(old)
    assert new[:at] + new[at + n:] == old and new[at + n:].startswith(b"<Document><name>EXIST. PIT")          # directly after the lease line
    assert b"not read from the drawing" in new and b"DRAFT" in new
    again, res = B.add(new)
    assert again == new and res["there"] == 1 and not res["added"]


def test_a_drawn_barrier_is_left_alone_and_one_too_near_is_named(tmp_path):
    for name in ("7.5M. STATUTORY BARRIER", "7.5 STATUTORY BARRIER", "Safety barrier", "7.5 M SAFETY ZONE"):
        for line in (False, True):
            old = kml(legend("LEASE BOUNDARY", LEASE) + legend(name, DRAWN, line=line))
            new, res = B.add(old)
            assert new == old and res == {"added": 0, "there": 1, "why": [], "near": None}
    slip = [*DRAWN[:5], (2.9, 192.5)]                                                                     # as in one real drawing: a single corner is off
    new, res = B.add(kml(legend("LEASE BOUNDARY", LEASE) + legend("7.5M. STATUTORY BARRIER", slip)))
    assert res["added"] == 0 and res["near"] == pytest.approx(2.9, abs=0.05)
    copy = kml(legend("LEASE BOUNDARY", LEASE) + legend("7.5M. STATUTORY BARRIER", LEASE) + legend("7.5M. STATUTORY BARRIER", DRAWN))
    assert B.add(copy)[1]["near"] is None                                                                 # a second one on the lease line does no harm
    # what only speaks of it, or is something else, is no barrier
    for name in ("PLANTATION IN 7.5 M. BARRIER", "60 M. BOUNDARY", "CRASH BARRIER"):
        assert B.add(kml(legend("LEASE BOUNDARY", LEASE) + legend(name, DRAWN)))[1]["added"] == 1
    label = "<Placemark><name>7.5 M. BARRIER</name><Point><coordinates>74,25</coordinates></Point></Placemark>"
    assert B.add(kml(legend("LEASE BOUNDARY", LEASE) + label))[1]["added"] == 1


def test_every_plan_of_a_file_is_looked_at_by_itself(tmp_path):
    off = "<visibility>0</visibility>"
    plan = lambda name, body, see="": f"<Folder><name>{name}</name>{see}{body}</Folder>"
    lease, drawn = legend("LEASE BOUNDARY", LEASE), legend("7.5M. STATUTORY BARRIER", DRAWN)
    far = [(x + 5000, y) for x, y in LEASE]
    new, res = B.add(kml(plan("PLATE 3 - SURFACE PLAN", lease + drawn) + plan("PLATE 7 - ENVIRONMENT PLAN", legend("LEASE BOUNDARY", LEASE, off), off)
                         + plan("PLATE 9", legend("LEASE BOUNDARY", far)), name="ALL PLANS"))
    assert (res["added"], res["there"]) == (2, 1) and len(lines(new, tmp_path)) == 3
    p7 = new[new.index(b"PLATE 7"):new.index(b"PLATE 9")]
    assert p7.count(b"STATUTORY BARRIER") == 2 and p7.count(b"<visibility>0") == 5                        # a plan that is switched off stays off
    assert [round(q.centroid.x) > 4000 for q in lines(new, tmp_path)] == [False, False, True]
    # the five years: the lease line once for all, the barrier only where a year has its own
    year = lambda n, body="": plan(f"PROP. {n} YEAR WORKING PLAN", legend("PROP. PIT", [(20, 20), (40, 20), (40, 40)]) + body)
    new, res = B.add(kml(lease + year("FIRST") + year("SECOND", drawn) + year("THIRD"), name="FIVE YEARS"))
    assert res["added"] == 2 and [new[new.index(a):new.index(b)].count(b"<name>7.5") for a, b in ((b"FIRST", b"SECOND"), (b"SECOND", b"THIRD"), (b"THIRD", b"</kml>"))] == [2, 2, 2]
    new, res = B.add(kml(lease + year("FIRST") + year("SECOND"), name="FIVE YEARS"))
    assert res["added"] == 1 and new.index(b"STATUTORY") < new.index(b"FIRST")                              # none in any year: one for all of them
    assert B.add(kml(lease + drawn + year("FIRST") + year("SECOND")))[1]["added"] == 0
    # folders that are no plans are not filled, and a barrier in another folder of the same plan counts
    other = kml(plan("Line work", lease) + plan("Safety", drawn) + plan("Pits", legend("PIT 1", [(20, 20), (40, 20), (40, 40)])), "Document")
    assert B.add(other)[1]["added"] == 0


def test_shapes_of_leases(tmp_path):
    waist = [(0, 0), (100, 0), (100, 45), (150, 45), (150, 0), (250, 0), (250, 100), (150, 100), (150, 55), (100, 55), (100, 100), (0, 100)]
    new, res = B.add(kml(legend("Mining lease boundary", waist)))                                          # the middle is 10 m wide: two parts are left
    assert res["added"] == 1 and [q.area for q in lines(new, tmp_path)] == pytest.approx([85 * 85, 85 * 85], rel=1e-3)
    new, _res = B.add(kml(shape("LEASE", LEASE, line=True), "Document"))                                   # a closed line, straight in the document
    assert len(lines(new, tmp_path)) == 1
    hole = shape("LEASE BOUNDARY", [(0, 0), (200, 0), (200, 200), (0, 200)]).replace("</Polygon>", (
        f"<innerBoundaryIs><LinearRing><coordinates>{coords([(80, 80), (120, 80), (120, 120), (80, 120)])}</coordinates></LinearRing></innerBoundaryIs></Polygon>"))
    q, = lines(B.add(kml(hole))[0], tmp_path)
    assert min(q.exterior.distance(Point(0, 100)), q.interiors[0].distance(Point(80, 100))) == pytest.approx(7.5, abs=0.02)
    pre = re.sub(rb"<(/?)(\w)", rb"<\1k:\2", kml(legend("LEASE BOUNDARY", LEASE)).split(b"\n", 1)[1]).replace(b"xmlns=", b"xmlns:k=").replace(b"<k:b>", b"<b>")
    assert len(lines(B.add(pre)[0], tmp_path)) == 1                                                        # written with a prefix before every name


@pytest.mark.parametrize("body,why", [
    (legend("EXIST. PIT", LEASE), "no shape named LEASE BOUNDARY"), (legend("EXISTING LEASE BOUNDARY", LEASE), "no shape named LEASE BOUNDARY"),
    (legend("LEASE BOUNDARY", [(0, 0), (12, 0), (12, 300), (0, 300)]), "too narrow"), (legend("LEASE BOUNDARY", [(0, 0), (100, 100), (100, 0), (0, 90)]), "crosses itself"),
    (legend("LEASE BOUNDARY", LEASE) + legend("LEASE BOUNDARY", DRAWN), "2 different lease outlines")])
def test_where_no_line_can_be_made_the_reason_is_given(body, why):
    try:
        new, res = B.add(kml(body))
    except SurveyError as exc:
        assert why in str(exc)
    else:
        assert new == kml(body) and res["added"] == 0 and why in res["why"][0]


def test_files_are_copied_not_changed_and_each_one_answers(tmp_path):
    a, b, c, d = (tmp_path / n for n in ("a.kml", "b.kmz", "c.kml", "d.kml"))
    a.write_bytes(kml(legend("LEASE BOUNDARY", LEASE)))
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("doc.kml", kml(legend("LEASE BOUNDARY", LEASE)))
        z.writestr("files/pin.png", b"picture")
    c.write_bytes(kml(legend("LEASE BOUNDARY", LEASE) + legend("7.5M. STATUTORY BARRIER", DRAWN)))
    d.write_bytes(b"<kml><Document>")
    old = {p: p.read_bytes() for p in (a, b, c, d)}
    out = B.new_folder([a])
    rows = B.add_to_files([a, b, c, d], out)
    assert [r["added"] for r in rows] == [1, 1, 0, 0] and [Path(r["out"]).name for r in rows] == ["a.kml", "b.kmz", "", ""] and "not readable KML" in rows[3]["why"]
    assert {p: p.read_bytes() for p in old} == old and sorted(p.name for p in out.iterdir()) == ["a.kml", "b.kmz"]
    with zipfile.ZipFile(out / "b.kmz") as z:
        assert z.namelist() == ["doc.kml", "files/pin.png"] and z.read("files/pin.png") == b"picture" and len(lines(z.read("doc.kml"), tmp_path)) == 1
    said = "\n".join(B.in_words(rows))
    assert "added to 2 of 4 files" in said and "1 of 4 files already" in said and "d.kml: no barrier added" in said
    assert B.new_folder([a]) != out and not (B.new_folder([a])).exists()
    B.add_to_files([c], B.new_folder([a]))
    assert not B.new_folder([a]).exists()                                                                 # nothing to write, no empty folder

    class Stop:
        n = 0

        def check(self):
            self.n += 1
            if self.n > 1:
                raise KeyboardInterrupt
    where = B.new_folder([a])
    with pytest.raises(KeyboardInterrupt):
        B.add_to_files([a, b], where, Stop())
    assert not where.exists()
