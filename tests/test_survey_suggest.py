"""Pits and dumps suggested from the heights (survey.suggest): found where they are on made-up ground of known shape, nothing on ground nobody touched, and kept
in the project as drafts that a person judges; the lease line from the pillar list."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
cv2 = pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).parent))
import rasterio  # noqa: E402
import shapely  # noqa: E402
import survey_synth as SS  # noqa: E402
from shapely import affinity, contains_xy  # noqa: E402
from shapely.geometry import Point, Polygon, box  # noqa: E402
from survey import suggest as G  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.session import SurveySession  # noqa: E402

N, X0, Y0 = 500, 500000.0, 2800000.0
X, Y = np.meshgrid(X0 + np.arange(N) + 0.5, Y0 - np.arange(N) - 0.5)
U, V = X - X0, Y0 - Y


def blob(x, y, a, b, turn=0):
    return affinity.rotate(affinity.scale(Point(X0 + x, Y0 - y).buffer(1, 32), a, b), turn)


def inwards(poly):
    m = contains_xy(poly, X, Y).astype(np.uint8)
    return cv2.distanceTransform(m, cv2.DIST_L2, 5)


def noise(seed=1):
    return cv2.GaussianBlur(np.random.default_rng(seed).normal(0, 1, (N, N)), (0, 0), 2) * 0.25


def pit(z, poly, floor, bench=6.0, wide=6.0):
    d, rise = inwards(poly), np.tan(np.radians(70))
    per = bench / rise + wide
    k = np.floor(d / per)
    return np.where(d > 0, np.maximum(z - k * bench - np.minimum((d - k * per) * rise, bench), np.minimum(z, floor)), z)


def dump(z, poly, top):
    d = inwards(poly)
    return np.where(d > 0, np.minimum(z + d * np.tan(np.radians(36)), np.maximum(z, top)), z)


def plain():
    return 300 + 0.02 * U + 0.01 * V + noise()


def hills(h):
    return plain() + h * np.sin(U / 70) * np.cos(V / 85)


def objects(z):
    rng, z = np.random.default_rng(5), z.copy()
    for x, y, r in zip(rng.uniform(20, 480, 60), rng.uniform(20, 480, 60), rng.uniform(2, 5, 60)):
        d = np.hypot(U - x, V - y)
        z += np.where(d < r, 6 * np.sqrt(np.maximum(1 - (d / r) ** 2, 0)) + 1, 0)
    for x, y in rng.uniform(30, 450, (6, 2)):
        z += np.where((U > x) & (U < x + 11) & (V > y) & (V < y + 18), 5, 0)
    return z


def dem(tmp_path, z, name="SITE_DTM.tif", crs="EPSG:32643"):
    f = tmp_path / name
    with rasterio.open(f, "w", driver="GTiff", width=N, height=N, count=1, dtype="float32", crs=crs, nodata=-9999.0,
                       transform=rasterio.transform.from_origin(X0, Y0, 1, 1)) as ds:
        ds.write(np.where(np.isfinite(z), z, -9999).astype("float32"), 1)
    return T.inspect_dem(f, "DTM")


def agree(found, kind, true):
    got = [q.geom for q in found if q.kind == kind]
    if len(got) != len(true):
        return f"{len(got)} instead of {len(true)}"
    a, b = shapely.union_all(got), shapely.union_all(true)
    return a.intersection(b).area / a.union(b).area if true else 1.0


P1, P2, D1 = blob(150, 200, 85, 55, 20), blob(370, 370, 40, 55), blob(370, 130, 55, 42, -30)


@pytest.mark.parametrize("ground", [plain, lambda: hills(8)], ids=["plain", "hills"])
def test_pits_and_dumps_are_found_where_they_are(tmp_path, ground):
    d = dem(tmp_path, dump(pit(pit(ground(), P1, 278), P2, 290), D1, 325))
    before = SS.folder_state(tmp_path)
    found, info = G.find(d)
    assert agree(found, "pit", [P1, P2]) > 0.95 and agree(found, "dump", [D1]) > 0.93 and info["left_out"] == 0
    big = found[0]
    assert big.kind == "pit" and big.geom.intersection(P1).area > 0.9 * P1.area and 20 < big.off < 40 and big.side > 0.9 and len(big.geom.exterior.coords) < 120
    assert SS.folder_state(tmp_path) == before


@pytest.mark.parametrize("ground", [lambda: objects(plain()), lambda: hills(8), lambda: hills(20)], ids=["trees and houses", "hills", "high hills"])
def test_ground_nobody_touched_gives_nothing(tmp_path, ground):
    assert G.find(dem(tmp_path, ground()))[0] == []


def test_harder_ground(tmp_path):
    """Waste on the rim, a ramp out of the pit, a lease that is nearly all pit, trees and houses round it, a gap in the heights."""
    ring = blob(150, 200, 125, 95, 20).difference(blob(150, 200, 87, 57, 20)).intersection(box(X0, Y0 - N, X0 + 160, Y0))
    ring = max(getattr(ring, "geoms", [ring]), key=lambda q: q.area)
    found, _ = G.find(dem(tmp_path, dump(pit(plain(), P1, 275), ring, 322)))
    assert agree(found, "pit", [P1]) > 0.95 and agree(found, "dump", [ring]) > 0.9
    z = pit(objects(plain()), P1, 278)
    way = box(X0 + 215, Y0 - 212, X0 + 360, Y0 - 198)
    z = np.where(contains_xy(way, X, Y), np.minimum(z, 278 + np.clip((U - 215) * 0.18, 0, 99)), z)
    found, _ = G.find(dem(tmp_path, z))
    assert agree(found, "pit", [P1]) > 0.85 and agree(found, "dump", []) == 1.0
    whole = box(X0 + 40, Y0 - 460, X0 + 460, Y0 - 40)
    assert agree(G.find(dem(tmp_path, pit(plain(), whole, 280)))[0], "pit", [whole]) > 0.95
    z = pit(plain(), P1, 278)
    z[190:230, 120:180] = np.nan                                                    # water in the pit: no heights
    found, _ = G.find(dem(tmp_path, z))
    assert len(found) == 1 and found[0].geom.area > 0.7 * P1.area


def test_a_quarry_open_to_the_hillside_is_found_though_too_small(tmp_path):
    hole = box(X0 + 200, Y0 - 350, X0 + 330, Y0 - 150)
    z = 300 + 0.315 * U + noise()
    found, _ = G.find(dem(tmp_path, np.where(contains_xy(hole, X, Y), np.minimum(z, 363), z)))
    assert [q.kind for q in found] == ["pit"] and found[0].geom.difference(hole.buffer(3)).area < 100 and found[0].area > 0.3 * hole.area


def test_only_the_lease_small_ones_and_places_without_heights(tmp_path):
    tiny = blob(240, 90, 11, 12)
    d = dem(tmp_path, pit(pit(pit(plain(), P1, 278), P2, 290), tiny, 299))
    found, info = G.find(d, area=blob(150, 200, 110, 90))
    assert agree(found, "pit", [P1]) > 0.95                                         # whole, though only the lease was asked for; the other one is a neighbour's
    found, info = G.find(d)
    assert len(found) == 2 and info["left_out"] == 1 and len(G.find(d, small=True)[0]) == 3
    with pytest.raises(SurveyError, match="does not cover"):
        G.find(d, area=box(X0 + 9000, Y0 - 100, X0 + 9100, Y0))
    calls = []
    G.find(d, check=lambda: calls.append(1))
    assert len(calls) >= 3


# ------------------------------------------------------------------------------------------------ in the project
@pytest.fixture
def site(tmp_path):
    """A photo of the same ground (0.5 m pixels, in degrees' neighbour zone it is not: the same UTM zone) and its open session."""
    img = SS.geotiff(tmp_path / "ORTHO.tif", width=900, height=900, transform=rasterio.transform.from_origin(X0, Y0, 0.5, 0.5))
    ss = SurveySession()
    ss.open_image(str(img), str(tmp_path / "p" / "photo.mpsurvey"))
    yield ss
    ss.close()


def on_ground(f):
    return Polygon([(X0 + x / 2, Y0 - y / 2) for x, y in f.coords])


def test_the_outlines_are_drafts_and_judged_ones_are_left_alone(tmp_path, site):
    d = dem(tmp_path, dump(pit(pit(plain(), P1, 278), P2, 290), D1, 325))
    found, _ = G.find(d)
    p = site.project
    assert G.add_found(site, found, d) == {"pit": 2, "dump": 1, "there": 0, "outside": 0}
    fs = {f.name: f for f in p.features()}
    assert set(fs) == {"Pit 1", "Pit 2", "Dump 1"} and all(f.status == "draft" and f.origin == "suggest:SITE_DTM.tif" for f in fs.values())
    a = on_ground(fs["Pit 1"])
    assert a.intersection(P1).area / a.union(P1).area > 0.95                        # in the right place on the photo
    assert "SUGGESTED from the heights in SITE_DTM.tif" in fs["Pit 1"].note and "mineral stack" in fs["Dump 1"].note and fs["Pit 1"].category == G.PIT
    # one step back takes them all away, one step forward brings them back
    p.undo()
    assert p.features() == []
    p.redo()
    assert len(p.features()) == 3
    # accepted, rejected and corrected shapes stay; only what nobody touched is replaced
    p.set_status(fs["Pit 1"].uid, "accepted")
    p.set_status(fs["Dump 1"].uid, "rejected")
    res = G.add_found(site, found, d)
    assert res == {"pit": 1, "dump": 0, "there": 2, "outside": 0} and len(p.features()) == 3
    assert {f.name: f.status for f in p.features()} == {"Pit 1": "accepted", "Dump 1": "rejected", "Pit 2": "draft"} and p.get("suggested")["there"] == 2
    from survey import folderplan as F, report
    assert [q["row"] for q in F.drawn(site)[0]] == [F.PIT]                          # only the accepted one goes to the plans
    assert report.made_by(p.features("accepted")[0]) == "suggested from the heights in SITE_DTM.tif, reviewed"
    with pytest.raises(SurveyError, match="no reference"):
        p.set_reference(fs["Pit 1"].uid)


def test_a_pit_drawn_by_hand_is_not_suggested_again_and_the_photos_edge_cuts(tmp_path, site):
    edge = blob(445, 250, 40, 60)                                                   # the photo ends 450 m on
    d = dem(tmp_path, pit(pit(plain(), P1, 278), edge, 290))
    site.project.add_feature("polygon", [((x - X0) * 2, (Y0 - y) * 2) for x, y in list(P1.exterior.coords)[:-1]], name="Old working", category=G.PIT)
    assert G.add_found(site, G.find(d)[0], d) == {"pit": 1, "dump": 0, "there": 1, "outside": 0}
    f = site.project.features()[-1]
    assert max(x for x, _y in f.coords) == pytest.approx(900) and on_ground(f).area < edge.area


def test_the_lease_line_from_the_pillar_list(site):
    from survey.setbacks import LEASE
    g = site.georef()
    rows = lambda pts: [dict(zip(("lon", "lat"), map(float, g.pixel_to_lonlat(x, y))), name=n) for n, (x, y) in zip("ABCD", pts)]
    good = rows([(100, 100), (800, 120), (780, 820), (90, 800)])
    crossed = [good[0], good[2], good[1], good[3]]
    with pytest.raises(SurveyError, match="the lines cross"):
        G.add_lease(site, crossed, "pillars.csv")
    with pytest.raises(SurveyError, match="at least three"):
        G.add_lease(site, good[:2], "pillars.csv")
    assert "do not lie on this photo" in G.add_lease(site, rows([(5000, 5000), (6000, 5000), (6000, 6000)]), "pillars.csv") and not site.project.features()
    assert "4 pillars" in G.add_lease(site, good, "pillars.csv")
    fs = site.project.features()
    assert [f.name for f in fs] == ["Lease boundary", "Pillar A", "Pillar B", "Pillar C", "Pillar D"] and {f.status for f in fs} == {"draft"}
    assert np.allclose(fs[0].coords, [(100, 100), (800, 120), (780, 820), (90, 800)], atol=1e-3)
    assert site.setback_state()["kinds"][fs[0].uid]["kind"] == LEASE and "pillars.csv" in fs[0].note
    assert G.add_lease(site, good, "pillars.csv") == "" and len(site.project.features()) == 5                                     # not twice
    for f in site.project.features():
        site.project.delete(f.uid)
    said = G.add_lease(site, rows([(100, 100), (800, 120), (1780, 820), (90, 800)]), "pillars.csv")
    assert "1 of 4 pillars lie outside" in said and [f.kind for f in site.project.features()] == ["point"] * 3
