"""The verifier treats a grouped export's part folders as packaging, and only those (validation report, F3).

COMPLETE PLAN.kmz wraps each converted part in a top-level folder (CORE, BULK-0001, ...). Comparing it with a
normal export's folder tree reported every placemark as changed. Only that one wrapper level is set aside; any real
difference inside it is still reported, by kind (geometry, labels, categories, presence, ...).
"""
from __future__ import annotations

import json
import zipfile

import pytest

from verify_geometry import compare_kml

HEAD = '<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>plan</name>'


def _placemark(name, coords, category="CONTOUR", handle="A1", text=""):
    data = (f'<Data name="entity_handle"><value>{handle}</value></Data>'
            f'<Data name="semantic_category"><value>{category}</value></Data>'
            + (f'<Data name="text_value"><value>{text}</value></Data>' if text else ""))
    shape = (f"<Point><coordinates>{coords}</coordinates></Point>" if " " not in coords
             else f"<LineString><coordinates>{coords}</coordinates></LineString>")
    return f"<Placemark><name>{name}</name><ExtendedData>{data}</ExtendedData>{shape}</Placemark>"


def _folder(name, *children):
    return f"<Folder><name>{name}</name>{''.join(children)}</Folder>"


LINE = "75.0,24.0 75.001,24.001"
MOVED = "75.0,24.0 75.0011,24.0012"
LABEL = "75.0005,24.0005"


def _reference():
    return (HEAD + _folder("Surface plan",
                           _folder("CONTOUR", _placemark("POLYLINE A1", LINE),
                                   _placemark("545", LABEL, handle="B2", text="545")),
                           _folder("EXIST. ROAD", _placemark("LINE C3", LINE, category="EXIST. ROAD", handle="C3")))
            + "</Document></kml>").encode()


def _grouped(tmp_path, *, contour=LINE, label_category="CONTOUR", label_text="545", road_category="EXIST. ROAD",
             parts=("CORE", "BULK-0001"), manifest_parts=None, extra_top=""):
    """The reference's placemarks split over part folders, as grouped_export writes COMPLETE PLAN.kmz."""
    label_folder = "CONTOUR" if label_category == "CONTOUR" else label_category
    core = _folder(parts[0],
                   _folder("Surface plan",
                           _folder(label_folder, _placemark(label_text, LABEL, category=label_category, handle="B2",
                                                            text=label_text)),
                           _folder("EXIST. ROAD", _placemark("LINE C3", LINE, category=road_category, handle="C3"))))
    bulk = _folder(parts[1], _folder("Surface plan", _folder("CONTOUR", _placemark("POLYLINE A1", contour))))
    path = tmp_path / "COMPLETE PLAN.kmz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("doc.kml", HEAD + core + bulk + extra_top + "</Document></kml>")
    if manifest_parts is not False:
        names = manifest_parts or parts
        (tmp_path / "manifest.json").write_text(json.dumps(
            {"complete_file": path.name, "parts": [{"file": f"{n}.kmz"} for n in names]}), encoding="utf-8")
    return path


def test_part_folders_are_packaging_not_changes(tmp_path):
    result = compare_kml(_reference(), _grouped(tmp_path), 0.5)
    assert result["status"] == "PASS" and result["counts"]["matched"] == 3, result["counts"]
    assert result["packaging"]["part_folders"] == ["CORE", "BULK-0001"]
    assert result["packaging"]["manifest"].endswith("manifest.json")
    assert not any(result["by_aspect"].values())


def test_real_differences_inside_part_folders_are_still_reported_by_kind(tmp_path):
    candidate = _grouped(tmp_path, contour=MOVED, label_category="SPOT LEVEL LABELS", label_text="545")
    result = compare_kml(_reference(), candidate, 0.5)
    assert result["status"] == "FAIL"
    assert result["by_aspect"]["geometry"] == 1 and result["by_aspect"]["categories"] == 1, result["by_aspect"]
    rows = {row["handle"]: row for row in result["findings"]}
    assert rows["A1"]["aspect"] == "geometry" and rows["B2"]["aspect"] == "categories"
    assert rows["C3"]["status"] == "matched"
    assert result["packaging"]["part_folders"] == ["CORE", "BULK-0001"]


def test_label_and_metadata_category_changes_have_their_own_kind(tmp_path):
    candidate = _grouped(tmp_path, label_text="546", road_category="PROP. HAULAGE ROAD")
    result = compare_kml(_reference(), candidate, 0.5)
    rows = {row["handle"]: row for row in result["findings"]}
    assert rows["B2"]["aspect"] == "labels"                 # same folder, different name
    assert rows["C3"]["aspect"] == "categories"             # same folder, semantic_category metadata differs
    assert result["status"] == "FAIL"


@pytest.mark.parametrize("variant", ["manifest_disagrees", "other_top_folder", "no_manifest"])
def test_anything_other_than_the_exact_part_level_is_compared_as_is(tmp_path, variant):
    if variant == "manifest_disagrees":
        candidate = _grouped(tmp_path, manifest_parts=("CORE", "BULK-0001", "BULK-0002"))
    elif variant == "other_top_folder":
        candidate = _grouped(tmp_path, manifest_parts=False,
                             extra_top=_folder("Notes", _placemark("NOTE", LABEL, handle="N9")))
    else:
        candidate = _grouped(tmp_path, parts=("CORE", "BULK-0001"), manifest_parts=False)
    result = compare_kml(_reference(), candidate, 0.5)
    if variant == "no_manifest":
        # Without a manifest, a top level made only of part folders is recognised, and says so.
        assert result["status"] == "PASS" and result["packaging"]["manifest"] is None
        assert result["packaging"]["unwrapped"] is True
        return
    assert result["status"] == "FAIL" and result["by_aspect"]["categories"] >= 3   # folders kept: every path differs
    assert not (result["packaging"] or {}).get("unwrapped")


def test_a_reference_with_its_own_core_folder_is_not_unwrapped(tmp_path):
    reference = (HEAD + _folder("CORE", _placemark("POLYLINE A1", LINE)) + "</Document></kml>").encode()
    path = tmp_path / "plain.kmz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("doc.kml", HEAD + _folder("CORE", _placemark("POLYLINE A1", LINE)) + "</Document></kml>")
    result = compare_kml(reference, path, 0.5)
    assert result["status"] == "PASS" and result["packaging"] is None


def test_a_nested_folder_named_like_a_part_is_not_packaging(tmp_path):
    reference = (HEAD + _folder("Surface plan", _folder("CORE", _placemark("POLYLINE A1", LINE)))
                 + "</Document></kml>").encode()
    path = tmp_path / "COMPLETE PLAN.kmz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("doc.kml", HEAD + _folder("CORE", _folder("Surface plan", _folder("CORE", _placemark(
            "POLYLINE A1", LINE)))) + "</Document></kml>")
    result = compare_kml(reference, path, 0.5)
    assert result["status"] == "PASS", result["findings"]      # outer CORE set aside, inner CORE kept


# Independent review of 3 December 2026, follow-up 2: a manifest.json that is present but cannot confirm the
# packaging was ignored, and the part folders were set aside as if it had (PASS); part rows that were not objects
# raised AttributeError. A present manifest must confirm the packaging; otherwise the folders are kept and the
# result says why, as a packaging review item.
BAD_MANIFESTS = {
    "not json": "{invalid",                                                               # the review's probes
    "another complete file": json.dumps({"complete_file": "something_else.kmz", "parts": [{"file": "WRONG.kmz"}]}),
    "part rows not objects": json.dumps({"complete_file": "COMPLETE PLAN.kmz", "parts": ["CORE.kmz"]}),
    "not an object": json.dumps(["CORE.kmz", "BULK-0001.kmz"]),
    "no parts list": json.dumps({"complete_file": "COMPLETE PLAN.kmz"}),
    "no complete file": json.dumps({"parts": [{"file": "CORE.kmz"}, {"file": "BULK-0001.kmz"}]}),
    "file not a name": json.dumps({"complete_file": "COMPLETE PLAN.kmz", "parts": [{"file": 7}, {"file": "BULK-0001.kmz"}]}),
    "row without file or skip": json.dumps({"complete_file": "COMPLETE PLAN.kmz",
                                            "parts": [{"file": "CORE.kmz"}, {"file": "BULK-0001.kmz"}, {"part": "X"}]}),
    "part listed twice": json.dumps({"complete_file": "COMPLETE PLAN.kmz",
                                     "parts": [{"file": "CORE.kmz"}, {"file": "BULK-0001.kmz"}, {"file": "CORE.kmz"}]}),
    "parts in another order": json.dumps({"complete_file": "COMPLETE PLAN.kmz",
                                          "parts": [{"file": "BULK-0001.kmz"}, {"file": "CORE.kmz"}]}),
}


@pytest.mark.parametrize("problem", sorted(BAD_MANIFESTS))
def test_a_manifest_that_cannot_confirm_the_packaging_keeps_the_folders_and_says_why(tmp_path, problem):
    candidate = _grouped(tmp_path)
    (tmp_path / "manifest.json").write_text(BAD_MANIFESTS[problem], encoding="utf-8")
    result = compare_kml(_reference(), candidate, 0.5)
    packaging = result["packaging"]
    assert packaging["unwrapped"] is False and packaging["basis"] == "manifest could not confirm", packaging
    assert packaging["problem"] and "manifest.json" in packaging["note"], packaging
    assert result["status"] != "PASS" and result["by_aspect"]["packaging"] == 1
    row = next(r for r in result["findings"] if r["aspect"] == "packaging")
    assert row["status"] == "review" and row["detail"] == packaging["problem"]


def test_without_a_manifest_the_part_level_is_set_aside_as_a_heuristic(tmp_path):
    result = compare_kml(_reference(), _grouped(tmp_path, manifest_parts=False), 0.5)
    packaging = result["packaging"]
    assert packaging["unwrapped"] is True and packaging["basis"] == "heuristic" and packaging["manifest"] is None
    assert "heuristic" in packaging["note"] and "not confirmed" in packaging["note"]


def test_a_confirming_manifest_says_so(tmp_path):
    result = compare_kml(_reference(), _grouped(tmp_path), 0.5)
    assert result["packaging"]["basis"] == "manifest" and result["packaging"]["unwrapped"] is True
    assert "manifest" in result["packaging"]["note"] and result["by_aspect"]["packaging"] == 0


def test_a_real_shaped_manifest_with_a_skipped_part_confirms(tmp_path):
    """As grouped_export writes it: rows carry a summary, and a part with nothing to convert has no file."""
    candidate = _grouped(tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps({
        "source": "plan.dxf", "complete_file": "COMPLETE PLAN.kmz", "review_required": True,
        "parts": [{"file": "CORE.kmz", "summary": {"placemarks": 2}},
                  {"file": "BULK-0001.kmz", "summary": {"placemarks": 1}},
                  {"file": None, "part": "BULK-0002", "skipped": "no features left after the whole-drawing crop"}]}),
        encoding="utf-8")
    result = compare_kml(_reference(), candidate, 0.5)
    assert result["status"] == "PASS" and result["packaging"]["basis"] == "manifest", result["packaging"]
