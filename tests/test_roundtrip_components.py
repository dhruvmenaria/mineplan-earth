"""The round-trip check accounts for every polygon part of a source entity, one for one (validation of 7 December
2026: a two-part hatch written with only its first part passed, because each written polygon chose its own nearby
source part and nothing counted the parts left over).

The first group writes tiny KMZ files by hand against hand-made source records, so each corruption is exact; the
second exports a real drawing and alters the saved KMZ, so the writer, the reader and the stored fine geometry are
the real ones."""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine import checks  # noqa: E402
from ibm_engine.features import SKIP_FOLDER  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import analyse, run  # noqa: E402


# ------------------------------------------------------------------ hand-made source and KMZ
def sq(x, y, w, h=None):
    h = w if h is None else h
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]


A = sq(10, 10, 20)
B = sq(50, 10, 20)
HOLE = sq(60, 20, 1)


def drawing(**kw):
    return SimpleNamespace(unit_to_m=1, unit_to_m_inv=1, from_utm=lambda pk, p: p,
                           to_utm=SimpleNamespace(transform=lambda x, y: (x, y)), **kw)


def hatch(h, rings, **kw):
    return dict({"h": h, "t": "HATCH", "feat": "REJECT", "fine": {"geoms": [("hatch", {"rings": rings})], "children": []}}, **kw)


def polygon(rings):
    out = []
    for i, ring in enumerate(rings):
        tag = "outerBoundaryIs" if i == 0 else "innerBoundaryIs"
        out.append(f"<{tag}><LinearRing><coordinates>" + " ".join(f"{x},{y},0" for x, y in ring)
                   + f"</coordinates></LinearRing></{tag}>")
    return "<Polygon>" + "".join(out) + "</Polygon>"


def line(pts):
    return "<LineString><coordinates>" + " ".join(f"{x},{y},0" for x, y in pts) + "</coordinates></LineString>"


def point(p):
    return f"<Point><coordinates>{p[0]},{p[1]},0</coordinates></Point>"


def kmz(tmp_path, placemarks, name="t.kmz"):
    """placemarks: (handle, geometry xml[, style])."""
    body = "".join(f"<Placemark><name>p</name><description>DXF handle {pm[0]}</description>"
                   f"<styleUrl>#{pm[2] if len(pm) > 2 else 'poly_1'}</styleUrl>{pm[1]}</Placemark>" for pm in placemarks)
    path = tmp_path / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>' + body + "</Document></kml>")
    return path


def check(items, path, D=None):
    C = SimpleNamespace(items={"p": items})
    with patch.object(checks, "_fine_extractor", return_value=None):       # stored fine geometry, as in tiled mode
        return checks.roundtrip(D or drawing(), C, path, "p", DEFAULT)


def whys(res, h="AB12"):
    return [w for hh, _n, w in res["fails"] if hh == h]


TWO_PARTS = [hatch("AB12", [A, B, HOLE])]


def test_all_parts_written_as_one_multigeometry_pass(tmp_path):
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", "<MultiGeometry>" + polygon([A]) + polygon([B, HOLE]) + "</MultiGeometry>")]))
    assert res["ok"], res["fails"]
    assert res["components_checked"] == 1 and res["components_missing"] == res["components_repeated"] == 0


def test_a_missing_part_with_its_hole_fails(tmp_path):
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", polygon([A]))]))
    assert whys(res) == ["1 of 2 source polygon part(s) not written (largest 399.000 m²)"]
    assert res["components_missing"] == 1 and not res["ok"]


def test_parts_written_in_another_order_and_far_apart_in_the_kmz_pass(tmp_path):
    other = hatch("CD34", [sq(200, 200, 5)])
    res = check(TWO_PARTS + [other], kmz(tmp_path, [("AB12", polygon([B, HOLE])), ("CD34", polygon([sq(200, 200, 5)])),
                                                     ("AB12", polygon([A]))]))
    assert res["ok"], res["fails"]


def test_a_repeated_part_fails_even_when_every_part_is_present(tmp_path):
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", polygon([A])), ("AB12", polygon([B, HOLE])), ("AB12", polygon([A]))]))
    assert whys(res) == ["1 written polygon(s) repeat a source part already written once"]


def test_one_source_part_is_never_used_for_two_written_polygons(tmp_path):
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", polygon([A])), ("AB12", polygon([A]))]))
    assert sorted(whys(res)) == ["1 of 2 source polygon part(s) not written (largest 399.000 m²)",
                                 "1 written polygon(s) repeat a source part already written once"]


def test_a_moved_part_is_reported_once_by_its_distance(tmp_path):
    moved = [(x + 5, y) for x, y in A]
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", polygon([moved])), ("AB12", polygon([B, HOLE]))]))
    assert len(whys(res)) == 1 and whys(res)[0].startswith("Hausdorff 5.000 m")


def test_an_added_part_fails(tmp_path):
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", polygon([A])), ("AB12", polygon([B, HOLE])), ("AB12", polygon([sq(90, 10, 5)]))]))
    assert any(w.startswith("Hausdorff") for w in whys(res)) and not res["ok"]


NESTED = [sq(0, 0, 40), sq(10, 10, 20), sq(15, 15, 10)]        # outer, hole, island inside the hole: two parts


def test_an_island_inside_a_hole_is_its_own_part(tmp_path):
    items = [hatch("AB12", NESTED)]
    intact = check(items, kmz(tmp_path, [("AB12", polygon(NESTED[:2])), ("AB12", polygon([NESTED[2]]))], "a.kmz"))
    assert intact["ok"], intact["fails"]
    no_island = check(items, kmz(tmp_path, [("AB12", polygon(NESTED[:2]))], "b.kmz"))
    assert whys(no_island) == ["1 of 2 source polygon part(s) not written (largest 100.000 m²)"]
    no_hole = check(items, kmz(tmp_path, [("AB12", polygon(NESTED[:1])), ("AB12", polygon([NESTED[2]]))], "c.kmz"))
    assert "1 hole(s) of the source not written" in whys(no_hole)


def test_parts_within_the_tolerance_pass_where_a_greedy_choice_would_block(tmp_path):
    # two source parts 0.04 m apart; the first written polygon is within 0.05 m of both, the second only of the first
    p0, p1 = sq(0, 0, 10), sq(0.04, 0, 10)
    items = [{"h": "AB12", "t": "LWPOLYLINE", "feat": "REJECT",
              "fine": {"geoms": [("ring", p0), ("ring", p1)], "children": []}}]
    w1, w2 = [(x + 0.02, y) for x, y in p0], [(x - 0.02, y) for x, y in p0]
    res = check(items, kmz(tmp_path, [("AB12", polygon([w1])), ("AB12", polygon([w2]))]))
    assert res["ok"], res["fails"]


def test_a_disclosed_tiny_piece_is_accounted_for_and_an_undisclosed_one_fails(tmp_path):
    rings = [A, sq(40, 40, 0.06)]                                   # 0.0036 m², below 0.01 m²
    path = kmz(tmp_path, [("AB12", polygon([A]))])
    disclosed = check([hatch("AB12", rings, degenerate_parts=1)], path)
    assert disclosed["ok"], disclosed["fails"]
    assert disclosed["components_excluded"] == 1
    silent = check([hatch("AB12", rings)], path)
    assert whys(silent) == ["1 of 2 source polygon part(s) not written (largest 0.004 m²)"]


def test_a_part_too_small_for_three_decimals_still_shows_its_size(tmp_path):
    rings = [A, sq(40, 40, 0.005)]                                  # 2.5e-05 m²
    res = check([hatch("AB12", rings)], kmz(tmp_path, [("AB12", polygon([A]))]))
    assert whys(res) == ["1 of 2 source polygon part(s) not written (largest 2.5e-05 m²)"]


def test_a_large_part_is_never_excused_by_a_disclosure(tmp_path):
    res = check([hatch("AB12", [A, B, HOLE], degenerate_parts=1)], kmz(tmp_path, [("AB12", polygon([A]))]))
    assert whys(res) == ["1 of 2 source polygon part(s) not written (largest 399.000 m²)"]


def test_a_hatch_with_no_polygon_at_all_fails_though_its_pattern_is_written(tmp_path):
    res = check(TWO_PARTS, kmz(tmp_path, [("AB12", line([(10, 10), (30, 30)]), "hline_1")]))
    assert whys(res) == ["2 source polygon part(s), none written as a polygon (largest 400.000 m²)"]


def block(h, children, **kw):
    geoms = [("ring", c["pts"]) for c in children if c["kind"] in ("ring", "poly")]
    geoms += [("line", c["pts"]) for c in children if c["kind"] == "line"]
    return dict({"h": h, "t": "INSERT", "feat": "UNRESOLVED", "children": children,
                 "fine": {"geoms": geoms, "children": children}}, **kw)


BLOCK = [{"kind": "poly", "pts": B, "holes": [HOLE]}, {"kind": "ring", "pts": A}, {"kind": "line", "pts": [(0, 0), (5, 5)]}]


def test_block_parts_are_counted_once_each(tmp_path):
    # a polygon part of a block also appears among its "ring" geoms, without its hole: it must not count twice
    items = [block("AB12", BLOCK)]
    intact = check(items, kmz(tmp_path, [("AB12", polygon([B, HOLE])), ("AB12", polygon([A])), ("AB12", line([(0, 0), (5, 5)]))], "a.kmz"))
    assert intact["ok"], intact["fails"]
    missing = check(items, kmz(tmp_path, [("AB12", polygon([B, HOLE])), ("AB12", line([(0, 0), (5, 5)]))], "b.kmz"))
    assert whys(missing) == ["1 of 2 source polygon part(s) not written (largest 400.000 m²)"]


def test_a_block_written_as_one_symbol_point_is_not_expected_as_polygons(tmp_path):
    res = check([block("AB12", BLOCK, symbol="tree")], kmz(tmp_path, [("AB12", point((40, 20)), "icon_1")]))
    assert res["ok"], res["fails"]
    assert res["components_checked"] == 0


def test_features_that_are_not_drawn_are_not_expected(tmp_path):
    items = [hatch("AB12", [A]), hatch("EF56", [B], feat="EXCLUDED"), hatch("GH78", [B], feat="PILLARPT")]
    res = check(items, kmz(tmp_path, [("AB12", polygon([A]))]))
    assert res["ok"], res["fails"]


def test_the_not_written_features_follow_the_plate_tree():
    assert checks.NOT_WRITTEN == (SKIP_FOLDER - {"LEASE", "UNRESOLVED"}) | set(checks.NOT_DRAWN)


def test_a_large_multipart_hatch_is_paired_in_bounded_work(tmp_path):
    """1,600 parts: every one written but one. The pairing measures only parts whose boxes agree, so the Hausdorff
    distances grow with the parts, not with their square."""
    parts = [sq(12 * i, 12 * j, 10) for i in range(40) for j in range(40)]
    items = [hatch("AB12", parts)]
    calls = []
    real = checks.hausdorff

    def counted(a, b):
        calls.append(1)
        return real(a, b)
    with patch.object(checks, "hausdorff", counted):
        intact = check(items, kmz(tmp_path, [("AB12", polygon([p])) for p in parts], "a.kmz"))
        n_intact = len(calls)
        missing = check(items, kmz(tmp_path, [("AB12", polygon([p])) for p in parts[:-1]], "b.kmz"))
    assert intact["ok"], intact["fails"][:3]
    assert whys(missing) == ["1 of 1600 source polygon part(s) not written (largest 100.000 m²)"]
    assert n_intact <= 4 * len(parts)       # per written polygon: three for its own comparison, one for pairing


class Stop(Exception):
    pass


def test_cancelling_stops_the_comparison(tmp_path):
    calls = []

    def cancel():
        calls.append(1)
        raise Stop
    parts = [sq(12 * i, 0, 10) for i in range(checks.CANCEL_EVERY + 1)]
    with pytest.raises(Stop):
        check([hatch("AB12", parts)], kmz(tmp_path, [("AB12", polygon([p])) for p in parts]), D=drawing(check_cancel=cancel))
    assert calls == [1]


def test_cancelling_stops_the_search_for_unwritten_parts(tmp_path):
    def cancel():
        raise Stop
    with pytest.raises(Stop):
        check(TWO_PARTS, kmz(tmp_path, []), D=drawing(check_cancel=cancel))


# ------------------------------------------------------------------ a real export, altered after writing
PLATE = "PROPOSED_FIRST_YEAR_WORKING_PLAN"


@pytest.fixture(scope="module")
def export(tmp_path_factory):
    """A mineral-reject hatch with three parts: a square, a rectangle with a hole, and an island inside that hole."""
    d = tmp_path_factory.mktemp("components")
    dxf = SYN.make_plan(str(d / "plan.dxf"))
    doc = ezdxf.readfile(dxf)
    ox = 900.0
    h = doc.modelspace().add_hatch(color=5)
    h.set_pattern_fill("AR-B88", color=5, scale=0.02)
    for ring, flags in (([(ox + 130, 20), (ox + 150, 20), (ox + 150, 40), (ox + 130, 40)], 1),
                        ([(ox + 160, 20), (ox + 190, 20), (ox + 190, 60), (ox + 160, 60)], 1),
                        ([(ox + 170, 30), (ox + 180, 30), (ox + 180, 40), (ox + 170, 40)], 16),
                        ([(ox + 173, 33), (ox + 177, 33), (ox + 177, 37), (ox + 173, 37)], 16)):
        h.paths.add_polyline_path(ring, is_closed=True, flags=flags)
    doc.saveas(dxf)
    R = run(dxf, d / "out", overlays=False, log=lambda s: None)
    kmz_path = next(Path(R["out"]).rglob(f"*{PLATE}.kmz"))
    D, C = analyse(dxf, log=lambda s: None)
    return D, C, kmz_path, h.dxf.handle, R


def _placemarks(kmz_path, handle):
    with zipfile.ZipFile(kmz_path) as z:
        text = z.read("doc.kml").decode("utf-8")
    spans = []
    for m in re.finditer(r"<Placemark>.*?</Placemark>", text, flags=re.S):
        pm = m.group(0)
        if f"DXF handle {handle}" in pm and "<Polygon>" in pm:
            first = re.search(r"<coordinates>(.*?)</coordinates>", pm).group(1).split()
            lons = [float(p.split(",")[0]) for p in first]
            area = abs(sum(float(a.split(",")[0]) * float(b.split(",")[1]) - float(b.split(",")[0]) * float(a.split(",")[1])
                           for a, b in zip(first, first[1:])))
            spans.append((m.start(), m.end(), min(lons), area))
    return text, spans


def _rewritten(kmz_path, text, tmp_path, name):
    out = tmp_path / name
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", text)
    return out


def _parts(kmz_path, handle):
    """(text, {"square", "rectangle", "island"}: (start, end)) by position and size of the outer ring."""
    text, spans = _placemarks(kmz_path, handle)
    assert len(spans) == 3, spans
    by_lon = sorted(spans, key=lambda s: s[2])
    square = by_lon[0]
    rest = sorted(by_lon[1:], key=lambda s: -s[3])
    return text, {"square": square[:2], "rectangle": rest[0][:2], "island": rest[1][:2]}


def _rt(D, C, path, handle):
    res = checks.roundtrip(D, C, str(path), PLATE, DEFAULT)
    return res, [w for h, _n, w in res["fails"] if h == handle]


def test_a_real_three_part_hatch_passes_as_written(export):
    D, C, kmz_path, handle, R = export
    res, fails = _rt(D, C, kmz_path, handle)
    assert fails == [] and res["components_checked"] >= 1
    assert all(v["ok"] for v in R["checks8"]["roundtrip"].values())                 # no new failure on a true export


@pytest.mark.parametrize("part, size", [("square", "400"), ("rectangle", "1100"), ("island", "16")])
def test_a_real_part_removed_from_the_kmz_fails(export, tmp_path, part, size):
    D, C, kmz_path, handle, _ = export
    text, parts = _parts(kmz_path, handle)
    a, b = parts[part]
    _, fails = _rt(D, C, _rewritten(kmz_path, text[:a] + text[b:], tmp_path, "x.kmz"), handle)
    assert len(fails) == 1 and fails[0].startswith("1 of 3 source polygon part(s) not written (largest " + size), fails


def test_a_real_part_written_twice_fails(export, tmp_path):
    D, C, kmz_path, handle, _ = export
    text, parts = _parts(kmz_path, handle)
    a, b = parts["square"]
    _, fails = _rt(D, C, _rewritten(kmz_path, text[:b] + text[a:b] + text[b:], tmp_path, "x.kmz"), handle)
    assert fails == ["1 written polygon(s) repeat a source part already written once"]


def test_a_real_part_added_to_the_kmz_fails(export, tmp_path):
    """A polygon with the hatch's handle that matches none of its parts: a copy of the square about 11 m east."""
    D, C, kmz_path, handle, _ = export
    text, parts = _parts(kmz_path, handle)
    a, b = parts["square"]

    def east(m):
        return " ".join(",".join([f"{float(v.split(',')[0]) + 0.0001:.8f}"] + v.split(",")[1:]) for v in m.group(1).split())
    added = re.sub(r"<coordinates>(.*?)</coordinates>", lambda m: f"<coordinates>{east(m)}</coordinates>", text[a:b], flags=re.S)
    _, fails = _rt(D, C, _rewritten(kmz_path, text[:b] + added + text[b:], tmp_path, "x.kmz"), handle)
    assert len(fails) == 1 and re.fullmatch(r"Hausdorff 1\d\.\d{3} m", fails[0]), fails


def test_real_parts_moved_elsewhere_in_the_kmz_pass(export, tmp_path):
    D, C, kmz_path, handle, _ = export
    text, parts = _parts(kmz_path, handle)
    a, b = parts["square"]
    end = text.rindex("</Document>")
    moved = text[:a] + text[b:end] + text[a:b] + text[end:]
    _, fails = _rt(D, C, _rewritten(kmz_path, moved, tmp_path, "x.kmz"), handle)
    assert fails == []


def test_a_real_hatch_with_every_polygon_removed_fails(export, tmp_path):
    D, C, kmz_path, handle, _ = export
    text, parts = _parts(kmz_path, handle)
    for a, b in sorted(parts.values(), reverse=True):
        text = text[:a] + text[b:]
    assert f"DXF handle {handle}" in text                       # its pattern lines are still written
    _, fails = _rt(D, C, _rewritten(kmz_path, text, tmp_path, "x.kmz"), handle)
    assert fails == ["3 source polygon part(s), none written as a polygon (largest 1100.000 m²)"]
