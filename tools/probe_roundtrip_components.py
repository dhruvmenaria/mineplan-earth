"""Negative probe for complete source-component delivery. Exit 1 exposes a false pass.

Run with the project environment. Optional --out DIR retains the tiny synthetic
KMZ and JSON result; without it, artefacts live only in a temporary directory.
Exits 0 since the round trip accounts for every source part (7 December 2026); the same
cases, and more, are in tests/test_roundtrip_components.py.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ibm_engine import checks
from ibm_engine.params import DEFAULT
from ibm_engine.util import hatch_polygon, polygons_of


def probe(folder):
    a = [(10, 10), (30, 10), (30, 30), (10, 30), (10, 10)]
    b = [(50, 10), (70, 10), (70, 30), (50, 30), (50, 10)]
    hole = [(60, 20), (61, 20), (61, 21), (60, 21), (60, 20)]
    source = hatch_polygon([a, b, hole])
    drawing = SimpleNamespace(unit_to_m=1, unit_to_m_inv=1, from_utm=lambda pk, p: p,
                              to_utm=SimpleNamespace(transform=lambda x, y: (x, y)))
    classified = SimpleNamespace(items={"p": [{"h": "AB12", "t": "HATCH", "fine": {
        "geoms": [("hatch", {"rings": [a, b, hole]})], "children": []}}]})
    def polygon(rings):
        boundaries = []
        for i, ring in enumerate(rings):
            tag = "outerBoundaryIs" if i == 0 else "innerBoundaryIs"
            coordinates = " ".join(f"{x},{y},0" for x, y in ring)
            boundaries.append(f"<{tag}><LinearRing><coordinates>{coordinates}</coordinates></LinearRing></{tag}>")
        return "<Polygon>" + "".join(boundaries) + "</Polygon>"

    def write_kmz(name, geometry):
        path = folder / name
        xml = ('<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Style id="source"/>'
               '<Placemark><name>test</name><description>DXF handle AB12</description>'
               '<styleUrl>#source</styleUrl>' + geometry + '</Placemark></Document></kml>')
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("doc.kml", xml)
        return path

    missing_path = write_kmz("synthetic_missing_component.kmz", polygon([a]))
    intact_path = write_kmz("synthetic_intact_components.kmz",
                           "<MultiGeometry>" + polygon([a]) + polygon([b, hole]) + "</MultiGeometry>")
    # Fine geometry is already in the tiled record: use the real stored-fine branch
    # and the actual KMZ reader, not a mocked distance/area/matching result.
    with patch.object(checks, "_fine_extractor", return_value=None):
        actual = checks.roundtrip(drawing, classified, missing_path, "p", DEFAULT)
        intact = checks.roundtrip(drawing, classified, intact_path, "p", DEFAULT)
    result = {"source_components": len(polygons_of(source)),
              "source_holes": sum(len(p.interiors) for p in polygons_of(source)),
              "written_components": 1, "expected_ok": False, "actual": actual,
              "intact_control": intact, "intact_expected_ok": True}
    (folder / "missing_component_probe.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if actual["ok"] is False and intact["ok"] is True else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="retain synthetic artefacts in this directory")
    args = parser.parse_args()
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        return probe(args.out)
    with TemporaryDirectory(prefix="mineplan-component-probe-") as folder:
        return probe(Path(folder))


if __name__ == "__main__":
    raise SystemExit(main())
