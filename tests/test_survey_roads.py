"""Roads suggested from the heights (survey/roads.py), on made-up ground where the centre line and the width of every road are known."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).parent))
import rasterio  # noqa: E402
import shapely  # noqa: E402
from shapely.geometry import LineString, box  # noqa: E402
from survey import roads as R  # noqa: E402
from survey import suggest as G  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.terrain import inspect_dem  # noqa: E402
from test_survey_suggest import D1, N, P1, U, V, X, X0, Y, Y0, dem, dump, hills, inwards, noise, objects, plain, site  # noqa: E402, F401

EAST = [(20, 60), (160, 70), (250, 150), (330, 260), (480, 300)]
SOUTH = [(250, 150), (200, 260), (210, 380), (120, 480)]


def road(z, pts, wide=7.0, berm=0.6):
    """(z with a road laid along pts: level across, banks to the ground beside it and a berm at both edges, its centre line)."""
    line = np.array(LineString([(X0 + x, Y0 - y) for x, y in pts]).segmentize(2).coords) - [X0, Y0]
    line = LineString(R._smooth(line, 1) + [X0, Y0])
    by = shapely.contains_xy(line.buffer(wide / 2 + 7), X, Y)
    p, s = shapely.points(X[by], Y[by]), np.arange(0, line.length + 5, 5)
    off, along = shapely.distance(p, line), shapely.line_locate_point(line, p)
    c = shapely.get_coordinates(shapely.line_interpolate_point(line, s))
    h = z[np.clip((Y0 - c[:, 1]).astype(int), 0, N - 1), np.clip((c[:, 0] - X0).astype(int), 0, N - 1)]
    at = np.interp(along, s, np.convolve(np.pad(h, 8, "edge"), np.ones(17) / 17, "valid"))
    q = np.clip((off - wide / 2) / 6, 0, 1)
    out = z.copy()
    out[by] = np.where(off < wide / 2, at, z[by] * q + at * (1 - q)) + np.where((off >= wide / 2) & (off < wide / 2 + 1.5), berm, 0)
    return out, line


def both(z, **k):
    z, a = road(z, EAST, **k)
    z, b = road(z, SOUTH, **k)
    return z, shapely.union_all([a, b])


@pytest.mark.parametrize("ground, wide", [(plain, 7), (lambda: hills(20), 7), (lambda: objects(hills(8)), 7), (lambda: hills(8), 10)],
                         ids=["plain", "high hills", "trees and houses", "wide road"])
def test_roads_are_found_where_they_are_with_their_width(tmp_path, ground, wide):
    z, true = both(ground(), wide=wide)
    d = dem(tmp_path, z)
    before = (tmp_path / "SITE_DTM.tif").read_bytes()
    found, info = R.find(d)
    mine = shapely.union_all([r.geom for r in found])
    assert true.intersection(mine.buffer(3)).length > 0.93 * true.length and mine.intersection(true.buffer(3)).length > 0.95 * mine.length
    assert len(found) == 3 and all(abs(r.width - wide) < 0.6 for r in found) and [r.length for r in found] == sorted((r.length for r in found), reverse=True)
    assert mine.buffer(R.POINT_M / 2 + 1).geom_type == "Polygon"                                             # they come together at the junction, but for a small gap
    assert (tmp_path / "SITE_DTM.tif").read_bytes() == before


@pytest.mark.parametrize("ground", [plain, lambda: hills(8), lambda: hills(20), lambda: objects(hills(8)), lambda: dump(plain(), D1, 325)],
                         ids=["plain", "hills", "high hills", "trees and houses", "dump"])
def test_ground_without_a_road_gives_none(tmp_path, ground):
    assert R.find(dem(tmp_path, ground()))[0] == []


@pytest.mark.parametrize("fall", [0, 0.015], ids=["level", "with a fall for the water"])
def test_a_bench_is_no_road_but_a_ramp_in_the_pit_is(tmp_path, fall):
    d, rise = inwards(P1), np.tan(np.radians(70))
    per = 6 / rise + 8
    k = np.floor(d / per)
    stairs = 301 - k * 6 - np.minimum((d - k * per) * rise, 6) + fall * (U + V) / 1.4
    ground = plain()
    z = np.where(d > 0, np.minimum(ground, np.maximum(stairs, 268)), ground)
    m = dem(tmp_path, z)
    pits = [f.geom for f in G.find(m)[0] if f.kind == "pit"]
    found, info = R.find(m, pits=pits)
    assert len(pits) == 1 and found == [] and info["benches"] >= 3
    assert len(R.find(m)[0]) == info["benches"]                                                            # only the pit tells them from roads: a strip looks the same
    whole = box(X0, Y0 - N, X0 + N, Y0)
    ramps, _ = both(ground)
    assert len(R.find(dem(tmp_path, ramps, "R_DTM.tif"), pits=[whole])[0]) >= 1                              # a road that climbs stays, though it lies in a pit


def test_a_road_flush_with_the_ground_is_not_seen(tmp_path):
    """What the guide says it cannot do; when this changes, the guide has to change too."""
    z, _true = both(plain(), berm=0)
    assert R.find(dem(tmp_path, z))[0] == []


def test_a_closed_way_ends_where_it_began(tmp_path):
    ring = [(250 + 130 * np.cos(a), 250 + 100 * np.sin(a)) for a in np.linspace(0, 2 * np.pi, 60)]
    z, true = road(hills(8), ring)
    found, _ = R.find(dem(tmp_path, z))
    assert found and sum(r.length for r in found) < 1.15 * true.length and true.intersection(shapely.union_all([r.geom for r in found]).buffer(4)).length > 0.85 * true.length


def test_where_it_looks_and_what_it_refuses(tmp_path):
    z, true = both(hills(8))
    d = dem(tmp_path, z)
    near, far = box(X0 + 60, Y0 - 160, X0 + 140, Y0 - 90), box(X0 + 380, Y0 - 120, X0 + 460, Y0 - 30)
    assert all(r.geom.distance(near) <= R.NEAR_M for r in R.find(d, area=near)[0]) and R.find(d, area=near)[0] and R.find(d, area=far)[0] == []
    with pytest.raises(SurveyError, match="does not cover"):
        R.find(d, area=box(X0 + 9000, Y0 - 100, X0 + 9100, Y0))
    coarse = tmp_path / "COARSE_DTM.tif"
    with rasterio.open(coarse, "w", driver="GTiff", width=N // 2, height=N // 2, count=1, dtype="float32", crs="EPSG:32643",
                       transform=rasterio.transform.from_origin(X0, Y0, 2, 2)) as ds:
        ds.write(z[::2, ::2].astype("float32"), 1)
    with pytest.raises(SurveyError, match="need heights at least every metre"):
        R.find(inspect_dem(str(coarse), "DTM"))
    calls = []

    def stop():
        calls.append(1)
        if len(calls) > 30:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):                                                                  # it can be stopped on the way
        R.find(d, check=stop)
    z[100:200, 300:400] = np.nan
    assert all(np.isfinite(shapely.get_coordinates(r.geom)).all() for r in R.find(dem(tmp_path, z, "HOLE_DTM.tif"))[0])


# ------------------------------------------------------------------------------------------------ in the project
def on_ground(f):
    return LineString([(X0 + x / 2, Y0 - y / 2) for x, y in f.coords])


def test_the_roads_are_drafts_with_a_width_and_judged_ones_are_left_alone(tmp_path, site):  # noqa: F811
    z, true = both(hills(8))
    d = dem(tmp_path, dump(z, D1, 330))
    heaps, _ = G.find(d)
    found, _ = R.find(d)
    p = site.project
    n = G.add_found(site, heaps, d, found)
    roads = {f.name: f for f in p.features() if f.kind == "line"}
    assert n["road"] == len(roads) == len(found) >= 2 and n["dump"] == len(heaps) == 1 and list(roads)[:2] == ["Road 1", "Road 2"]
    kinds = site.setback_state()["kinds"]
    for f in roads.values():
        assert f.status == "draft" and f.origin == "suggest:SITE_DTM.tif" and f.category == "road / track" and on_ground(f).intersection(true.buffer(4)).length > 0.9 * on_ground(f).length
        assert "SUGGESTED from the heights in SITE_DTM.tif" in f.note and kinds[f.uid] == {"kind": "", "width_m": pytest.approx(7, abs=0.6)}
    p.undo()
    assert p.features() == []                                                                               # one step, together with the dump
    p.redo()
    p.set_status(roads["Road 1"].uid, "accepted")
    p.set_status(roads["Road 2"].uid, "rejected")
    n = G.add_found(site, heaps, d, found)
    assert n["there"] == 2 and n["road"] == len(found) - 2 and len([f for f in p.features() if f.kind == "line"]) == len(found)
    n = G.add_found(site, heaps, d)                                                                          # roads not looked for: those that are there stay
    assert "road" not in n and len([f for f in p.features() if f.kind == "line"]) == len(found)
    from survey import folderplan as F
    drawn, _left = F.drawn(site, 4)
    assert [(q["row"], q["name"]) for q in drawn] == [("EXIST. ROAD", "Road 1")] and drawn[0]["width_m"] == pytest.approx(7, abs=0.6)


def test_a_road_drawn_by_hand_or_cut_short_is_not_suggested_again(tmp_path, site):  # noqa: F811
    d = dem(tmp_path, road(hills(8), [(20, 250), (480, 250)])[0])
    found, _ = R.find(d)
    p = site.project
    assert len(found) == 1 and G.add_found(site, [], d, found)["road"] == 1
    f = p.features()[0]
    assert max(x for x, _y in f.coords) <= 900                                                               # the photo ends 450 m on
    p.edit(f.uid, name="Edge of the field", category="other")
    assert G.add_found(site, [], d, found)["there"] == 1                                                     # a suggested one that turned out to be something else
    p.edit(f.uid, coords=f.coords[:max(2, len(f.coords) // 3)])
    assert G.add_found(site, [], d, found) == {"pit": 0, "dump": 0, "there": 1, "outside": 0, "road": 0}
    p.delete(f.uid)
    p.add_feature("polygon", [(40, 485), (900, 485), (900, 515), (40, 515)], name="Village rasta")
    assert G.add_found(site, [], d, found)["there"] == 1
    p.delete(p.features()[0].uid)
    p.add_feature("line", [(40, 500), (240, 500)], name="Road to the office")                                 # a short piece by hand does not hide the rest
    assert G.add_found(site, [], d, found)["road"] == 1
    assert G.add_found(site, [], d, [R.Road(LineString([(X0 + 5000, Y0), (X0 + 5100, Y0)]), 6, 100, 1, 0.05)])["outside"] == 1
