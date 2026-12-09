"""A grouped export must reproduce the normal export, feature for feature.

Validation report of 3 December 2026, F2: on ML 24/2011 the grouped export clipped six Environment Plan contours
differently, added one outline and read 174 contour labels as spot levels, because each part took whole-drawing
decisions from its own records. This drawing reproduces each mechanism with synthetic geometry (no survey data):

- Environment plate crop: its largest closed study outline is in the core part; a smaller closed contour in a
  bulk part must not become the crop of that part.
- Sheet furniture: a SCALE note (core) masks the plate's title-block side; a bulk contour crossing it is cut too.
- Shared outer outline: the largest outline repeated on both plates is a layer-0 outline (core); a repeated
  contour ring (bulk) must stay where it is.
- Contour labels: level labels on layer 0 (core) sit on contours (bulk).
- Repeated geometry: a layer-0 line on one plate is a CONTOUR copy (bulk) on the other.
- With a small part budget, duplicates and base-map features shared by both plates fall into different bulk parts.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace

import ezdxf
import pytest
from pyproj import Transformer

import converter
import grouped_export
import plan_sheets

NS = "{http://www.opengis.net/kml/2.2}"
LEASE = [(0, 0), (100, 10), (140, 80), (70, 140), (-20, 90)]


def _dms(number):
    degrees = int(number)
    minutes = int((number - degrees) * 60)
    seconds = ((number - degrees) * 60 - minutes) * 60
    return f"{degrees}°{minutes}'{seconds:.6f}\""


def _ring(cx, cy, radius, sides=16):
    return [(cx + radius * math.cos(2 * math.pi * k / sides), cy + radius * math.sin(2 * math.pi * k / sides))
            for k in range(sides)]


def _drawing(path):
    """A surface plate at x=1000 and an environment plate at x=2000, aligned by GPS-labelled lease vertices."""
    doc = ezdxf.new()
    doc.units = 6
    model = doc.modelspace()
    for name in ("CONTOUR", "ROUTES"):
        doc.layers.new(name)
    inverse = Transformer.from_crs(32643, 4326, always_xy=True)
    for x, y in LEASE:
        lon, lat = inverse.transform(500000 + x, 2700000 + y)
        model.add_mtext(f"N{_dms(lat)} E{_dms(lon)}", dxfattribs={"insert": (1000, 1000)})
    frames = {1000: [(900, 900), (1300, 900), (1300, 1300), (900, 1300)],
              2000: [(1600, 600), (2700, 600), (2700, 1550), (1600, 1550)]}
    titles = {1000: "SURFACE PLAN", 2000: "ENVIRONMENT PLAN"}
    core = lambda points, **kw: model.add_lwpolyline(points, close=kw.pop("close", True), dxfattribs=kw)  # noqa: E731
    for dx in (1000, 2000):
        core([(dx + x, 1000 + y) for x, y in LEASE])                                # repeated lease outline
        core(frames[dx])                                                            # sheet frame
        model.add_text(titles[dx], dxfattribs={"insert": (frames[dx][0][0] + 10, frames[dx][2][1] - 20),
                                               "height": 8})
        core(_ring(dx + 58, 1064, 50, 8), color=2)                                  # repeated layer-0 outline
    # Environment plate: study outline (core) and furniture note.
    core(_ring(2058, 1064, 320), layer="ROUTES")
    model.add_text("SCALE R.F. 1 CM = 20 M", dxfattribs={"insert": (2300, 1150), "height": 4})
    # Level labels and an unclassified layer-0 line (core).
    model.add_text("545", dxfattribs={"insert": (1060, 1056.5), "height": 2})
    model.add_text("546", dxfattribs={"insert": (2060, 1156.5), "height": 2})
    model.add_line((1010, 1100), (1090, 1110))
    # Bulk: contours, in file order plate 1 then plate 2.
    contour = lambda points, color=3, close=False: model.add_lwpolyline(  # noqa: E731
        points, close=close, dxfattribs={"layer": "CONTOUR", "color": color})
    contour([(1000, 1050), (1060, 1052), (1120, 1060)])                     # labelled by 545
    contour([(990, 1020), (1070, 1025), (1130, 1030)])                      # on both plates: shared base map
    contour(_ring(1058, 1064, 30, 8), color=3, close=True)                  # repeated ring, plate 1 colour
    contour([(1990, 1020), (2070, 1025), (2130, 1030)])                     # plate-2 copy of the shared line
    contour(_ring(2058, 1064, 30, 8), color=4, close=True)                  # repeated ring, plate 2 colour
    contour(_ring(2058, 1064, 150), close=True)                             # closed contour, smaller than study
    contour([(1760, 1250), (2000, 1270), (2200, 1285), (2360, 1300)])       # crosses ring+25 and the furniture side
    contour([(2000, 1150), (2060, 1152), (2120, 1160)])                     # labelled by 546
    contour([(2010, 1100), (2090, 1110)])                                   # CONTOUR copy of the layer-0 line
    contour([(990, 1020), (1070, 1025), (1130, 1030)])                      # exact duplicate, last in the file
    doc.saveas(path)
    # The split budget below counts bytes, and ezdxf writes the platform's line endings: CRLF on Windows, LF elsewhere.
    # One byte more per line on Windows gives four bulk parts there and three on Linux, where the guard on the part
    # count failed (identified 7 December 2026). The drawing is written with CRLF everywhere, as on Windows, so the test splits
    # the same way on every platform. Readers take either ending.
    data = path.read_bytes()
    crlf = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if crlf != data:
        path.write_bytes(crlf)
    return path


def _placemarks(path):
    """Every placemark as (folder path without part wrappers, name, metadata, coordinates, style content)."""
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("doc.kml"))
    styles = {"#" + node.get("id"): re.sub(r'\s+id="[^"]*"', "", ET.tostring(node, encoding="unicode"))
              for node in root.iter() if node.tag in {NS + "Style", NS + "StyleMap"} and node.get("id")}
    found = []

    def walk(node, folder):
        for child in node:
            if child.tag == NS + "Folder":
                name = child.findtext(NS + "name") or ""
                walk(child, folder if not folder and re.fullmatch(r"CORE|BULK-\d+", name) else folder + (name,))
            elif child.tag == NS + "Document":
                walk(child, folder)
            elif child.tag == NS + "Placemark":
                fields = tuple(sorted((d.get("name"), (d.findtext(NS + "value") or "").strip())
                                      for d in child.findall(f"{NS}ExtendedData/{NS}Data")))
                coordinates = tuple(" ".join((c.text or "").split()) for c in child.iter(NS + "coordinates"))
                found.append((folder, child.findtext(NS + "name") or "", fields, coordinates,
                              styles.get(child.findtext(NS + "styleUrl") or "", "")))
    walk(root, ())
    return sorted(found)


def _handles(placemarks, folder_word):
    return {dict(p[2]).get("entity_handle") for p in placemarks if folder_word in " / ".join(p[0])}


@pytest.fixture(scope="module")
def exports(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("grouped_whole")
    source = _drawing(tmp / "plates.dxf")
    detection = plan_sheets.detect(source)
    assert detection["available"] and {p["title"] for p in detection["plans"]} == {"Surface plan", "Environment Plan"}
    options = converter.Options(str(source), source_crs="EPSG:32643", location_confirmed=True,
                                plan_ids=tuple(p["id"] for p in detection["plans"]))
    whole = converter.convert(options, tmp / "whole.kmz")
    grouped = grouped_export.export(options, tmp / "grouped")
    # The same drawing with every contour in its own bulk part (tiny part budget).
    partition = grouped_export.partition
    overhead = None

    def small_parts(source, directory, *, budget=None, cancel=None):
        nonlocal overhead
        import large_dxf
        import mmap
        with open(source, "rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            begin, end = large_dxf._entities_extent(data)
            overhead = begin + len(data) - end
        return partition(source, directory, budget=overhead + 1500, cancel=cancel)

    grouped_export.partition = small_parts
    try:
        split = grouped_export.export(options, tmp / "split")
    finally:
        grouped_export.partition = partition
    return whole, grouped, split


def test_grouped_export_reproduces_the_normal_export(exports):
    whole, grouped, _ = exports
    expected, actual = _placemarks(whole["output"]), _placemarks(grouped["output"])
    assert [p[1] for p in actual] and actual == expected


def test_parts_split_across_many_bulk_files_still_reproduce_it(exports):
    whole, _, split = exports
    assert len(split["report"]["parts"]) >= 4            # contours really are spread over several bulk parts
    assert _placemarks(split["output"]) == _placemarks(whole["output"])


def test_each_mechanism_is_actually_exercised(exports):
    """Guard the fixture: each F2 mechanism must change the result if it were decided per part."""
    whole, grouped, split = exports
    placemarks = _placemarks(whole["output"])
    by_name = {}
    for folder, name, fields, coordinates, _ in placemarks:
        by_name.setdefault(name, []).append((" / ".join(folder), dict(fields)))
    # Level labels attached to contours in other parts.
    assert all("CONTOUR" in folder for folder, _ in by_name["545"] + by_name["546"]), by_name["545"]
    # The layer-0 line is a contour because its copy on the other plate is one.
    line = [f for f in by_name.values() for folder, fields in f
            if fields.get("classification_method") == "repeated_aligned_geometry"]
    assert line
    # Contours shared by both plates are merged once; the exact duplicate is gone.
    assert any(folder.startswith("Shared base map") for folder, _ in sum(by_name.values(), []))
    decisions = split["report"]["whole_drawing_decisions"]
    assert decisions["crops"]["Environment Plan"]["basis"].startswith("largest closed study outline")
    assert decisions["crops"]["Environment Plan"]["part"] == "CORE"
    assert decisions["shared_outer_outline"] == {"kept_in": "CORE"}
    assert decisions["duplicates_across_parts"] >= 1
    assert decisions["shared_base_map_features"] >= 1
    assert decisions["sheet_furniture_texts"] == 1
    evidence = decisions["evidence_from_other_parts"]["CORE"]
    assert evidence.get("beside a level or section label in this part") and \
        evidence.get("copy of this part's geometry on another plate")
    assert grouped["report"]["whole_drawing_decisions"]["review"] == []


def test_furniture_side_of_the_environment_plate_is_cut_in_the_bulk_part_too(exports):
    whole, grouped, _ = exports
    import shapely
    from verify_geometry import _features, _read
    from pathlib import Path

    def longest_east(path):
        features = _features(_read(Path(path)), "x", None)
        crossing = [f for f in features if f.fields.get("entity_handle") and f.geometry is not None
                    and "Environment" in " / ".join(f.folder) and f.geometry.geom_type == "LineString"
                    and len(f.geometry.coords) >= 3]
        return max(shapely.get_coordinates(f.geometry)[:, 0].max() for f in crossing)
    assert longest_east(grouped["output"]) == pytest.approx(longest_east(whole["output"]), abs=1e-9)


def test_government_purpose_reproduces_the_normal_government_package(exports, tmp_path):
    """The government purpose converts the core only, but with the whole drawing's decisions: level labels beside
    bulk contours are contour labels, removed with the contours, not spot levels left in the package."""
    whole, grouped, _ = exports
    options = converter.Options(**{k: v for k, v in grouped["report"]["frozen_settings"].items()
                                   if k in {"source_crs", "location_confirmed", "plan_ids"}},
                                input_path=grouped["report"]["source"])
    options = replace(options, plan_ids=tuple(options.plan_ids))
    normal = converter.convert_submission(options, tmp_path / "normal")
    package = grouped_export.export(options, tmp_path / "grouped", government=True)
    normal_files = sorted(p["filename"] for p in normal["report"]["files"])
    assert normal_files == ["ENVIRONMENT PLAN.kmz", "SURFACE PLAN.kmz"]
    from pathlib import Path
    for name in normal_files:
        expected = _placemarks(Path(normal["output"]) / name)
        actual = _placemarks(Path(package["output"]) / name)
        assert actual == expected, name
        assert not any(p[1] in {"545", "546"} for p in actual)      # contour labels left with the contours
    import json
    manifest = json.loads(next((tmp_path / "grouped").rglob("manifest.json")).read_text(encoding="utf-8"))
    assert set(manifest["whole_drawing_decisions"]) == {"ENVIRONMENT PLAN", "SURFACE PLAN"}


def test_source_verifier_reads_the_grouped_export_like_the_normal_one(exports):
    """F3: the part folders of COMPLETE PLAN.kmz are packaging; the verdict and counts equal the normal export's."""
    import verifier
    whole, grouped, _ = exports
    options = converter.Options(grouped["report"]["source"], source_crs="EPSG:32643", location_confirmed=True,
                                plan_ids=tuple(grouped["report"]["frozen_settings"]["plan_ids"]))
    normal = verifier.verify_export(options, whole["output"])
    packaged = verifier.verify_export(options, grouped["output"])
    assert normal["status"] in {"match", "review"}
    assert packaged["status"] == normal["status"]
    assert packaged["comparison"]["counts"] == normal["comparison"]["counts"]
    packaging = packaged["comparison"]["packaging"]
    assert packaging["unwrapped"] and packaging["manifest"] and packaging["part_folders"][0] == "CORE"
    assert "Packaging: grouped export" in verifier.format_report(packaged)
