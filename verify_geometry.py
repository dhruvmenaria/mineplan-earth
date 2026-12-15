"""Read local KML/KMZ and compare horizontal geometry and feature identity."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

from pyproj import Geod, Transformer
from shapely import get_coordinates, normalize
from shapely.geometry import Point, LineString, Polygon, GeometryCollection
from shapely.ops import transform


KML = "http://www.opengis.net/kml/2.2"
GX = "http://www.google.com/kml/ext/2.2"
LIMIT = 64 * 1024 * 1024
GEOD = Geod(ellps="WGS84")
STATUSES = ("matched", "changed", "missing", "extra", "review")
# What kind of difference a finding is, so a report can separate geometry from labels, categories and packaging.
ASPECTS = ("geometry", "labels", "categories", "identity", "metadata", "presence", "ambiguous", "unreadable",
           "packaging")
# A grouped export wraps each converted part of the drawing in one top-level folder of COMPLETE PLAN.kmz.
GROUPED_PART_FOLDER = re.compile(r"CORE|BULK-\d{4}")


@dataclass
class Feature:
    name: str
    folder: tuple
    fields: dict
    geometry: object = None
    reason: str = ""

    @property
    def handle(self):
        return self.fields.get("entity_handle", "")


def _read(path):
    if path.suffix.lower() == ".kml":
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
    elif path.suffix.lower() == ".kmz":
        try:
            with zipfile.ZipFile(path) as archive:
                entries = [entry for entry in archive.infolist()
                           if entry.filename.lower().endswith(".kml")]
                if len(entries) != 1:
                    raise ValueError("Select a KMZ containing one KML document.")
                if entries[0].file_size > LIMIT:
                    raise ValueError("The KML exceeds the verifier's 64 MiB limit.")
                with archive.open(entries[0]) as stream:
                    data = stream.read(LIMIT + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            raise ValueError(f"Cannot read this KMZ archive: {exc}") from exc
    else:
        raise ValueError("Select a .kml or .kmz file to verify.")
    return data


class _TreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("Document type declarations are unsupported in verification KML.")


def _coordinates(node, ns):
    containers = node.findall(ns + "coordinates")
    if len(containers) != 1:
        raise ValueError("expected one coordinates element")
    coords = []
    for token in (containers[0].text or "").split():
        values = [float(part) for part in token.split(",")]
        if len(values) not in (2, 3) or not all(map(math.isfinite, values)):
            raise ValueError("invalid coordinate tuple")
        lon, lat = values[:2]
        if abs(lon) > 180 or abs(lat) > 90:
            raise ValueError("longitude/latitude outside WGS84 bounds")
        coords.append((lon, lat))
    return coords


def _ring(boundary, ns):
    elements = boundary.findall(ns + "LinearRing")
    if len(elements) != 1:
        raise ValueError("expected one LinearRing per polygon boundary")
    coords = _coordinates(elements[0], ns)
    if len(coords) < 4 or coords[0] != coords[-1]:
        raise ValueError("polygon ring is open or has fewer than four coordinates")
    return coords


def _geometry(node, ns):
    if node.tag == ns + "Point":
        coords = _coordinates(node, ns)
        if len(coords) != 1:
            raise ValueError("expected one point coordinate")
        return Point(coords[0])
    if node.tag == ns + "LineString":
        coords = _coordinates(node, ns)
        if len(coords) < 2:
            raise ValueError("line has fewer than two coordinates")
        return LineString(coords)
    if node.tag == ns + "Polygon":
        outer = node.findall(ns + "outerBoundaryIs")
        if len(outer) != 1:
            raise ValueError("expected one outer polygon boundary")
        polygon = Polygon(_ring(outer[0], ns), [_ring(h, ns) for h in node.findall(ns + "innerBoundaryIs")])
        if not polygon.is_valid:
            raise ValueError("invalid polygon topology")
        return polygon
    if node.tag == ns + "MultiGeometry" and len(node):
        return GeometryCollection([_geometry(child, ns) for child in node])
    raise ValueError(f"unsupported or empty geometry {node.tag.rsplit('}', 1)[-1]}")


def _parse(data, label):
    if len(data) > LIMIT:
        raise ValueError(f"{label} KML exceeds the verifier's 64 MiB limit.")
    try:
        root = ET.fromstring(data, parser=ET.XMLParser(target=_TreeBuilder()))
    except ET.ParseError as exc:
        raise ValueError(f"{label} KML is not readable XML: {exc}") from exc
    ns = f"{{{KML}}}" if root.tag == f"{{{KML}}}kml" else ""
    if root.tag != ns + "kml":
        raise ValueError(f"{label} file has no supported KML root element.")
    return root, ns


def _top_folders(root, ns):
    """Names of the folders directly inside the document (the first level a viewer shows)."""
    document = root.find(ns + "Document")
    holder = document if document is not None else root
    return [(child.findtext(ns + "name") or "").strip() for child in holder if child.tag == ns + "Folder"]


def _manifest_parts(manifest, complete_file):
    """The part files a grouped export's manifest lists for `complete_file`, in order: (stems, None) or (None, problem).

    grouped_export writes {"complete_file": name, "parts": [{"file": "CORE.kmz", ...}, {"file": null, "skipped":
    reason, ...}, ...]}; anything else is a problem, described so that it can be acted on."""
    try:
        listed = json.loads(manifest.read_text(encoding="utf-8"))
    except OSError as exc:
        return None, f"manifest.json could not be read ({exc.__class__.__name__}: {exc})"
    except ValueError as exc:
        return None, f"manifest.json is not valid JSON ({exc})"
    if not isinstance(listed, dict):
        return None, f"manifest.json holds a {type(listed).__name__}, not a grouped export's manifest object"
    if "complete_file" not in listed:
        return None, "manifest.json names no complete_file, so it is not a grouped export's manifest for this file"
    if listed["complete_file"] != complete_file:
        return None, f"manifest.json is for {listed['complete_file']!r}, not for {complete_file!r}"
    rows = listed.get("parts")
    if not isinstance(rows, list):
        return None, "manifest.json has no list of parts"
    stems = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            return None, f"manifest.json part {number} is a {type(row).__name__}, not an object with a file name"
        name = row.get("file")
        if name is None:
            if "skipped" not in row:
                return None, f"manifest.json part {number} has neither a file nor a reason it was skipped"
            continue
        if not isinstance(name, str) or not name.lower().endswith(".kmz") or Path(name).name != name:
            return None, f"manifest.json part {number} has file {name!r}, not a KMZ file name"
        stems.append(Path(name).stem)
    if len(set(stems)) != len(stems):
        return None, "manifest.json lists a part file more than once"
    return stems, None


def grouped_packaging(reference, candidate, candidate_path=None):
    """The part folders of a grouped export's COMPLETE PLAN, if the candidate is one: (names, report) or (set(), None).

    Only that one wrapper level is packaging. It is considered when every top-level folder of the candidate is a
    part folder (CORE, BULK-0001, ...) and the reference has none. Then:

    * the export's manifest.json beside the file names this file and lists exactly those parts, in that order:
      the level is set aside (basis "manifest");
    * there is no manifest.json beside the file: the level is set aside by its folder names alone, and the report
      says that this is a heuristic, not confirmed by a manifest (basis "heuristic");
    * a manifest.json is there but cannot confirm it (unreadable, not a grouped export's manifest, another file,
      malformed or different parts): the folders are kept and compared as they are, and the report says why
      (basis "manifest could not confirm", with the problem; compare_kml adds it as a packaging review item).
    """
    candidate_root, ns = _parse(candidate, "Candidate")
    reference_root, reference_ns = _parse(reference, "Reference")
    folders = _top_folders(candidate_root, ns)
    parts = [name for name in folders if GROUPED_PART_FOLDER.fullmatch(name)]
    if not parts or len(parts) != len(folders) or set(parts) & set(_top_folders(reference_root, reference_ns)):
        return set(), None
    kind = "grouped export: one folder per converted part of the drawing"
    manifest = Path(candidate_path).with_name("manifest.json") if candidate_path else None
    if manifest is None or not manifest.exists():
        return set(parts), {
            "kind": kind, "part_folders": parts, "manifest": None, "unwrapped": True, "basis": "heuristic",
            "note": "No manifest.json beside the file: the part folder level was recognised by its folder names "
                    "only (heuristic, not confirmed by the export's manifest) and set aside; every placemark inside "
                    "it is compared."}
    stems, problem = _manifest_parts(manifest, Path(candidate_path).name)
    if problem is None and stems != parts:
        problem = (f"the part folders ({', '.join(parts)}) differ from the parts manifest.json lists "
                   f"({', '.join(stems) or 'none'})")
    if problem:
        return set(), {
            "kind": kind, "part_folders": parts, "manifest": str(manifest), "unwrapped": False,
            "basis": "manifest could not confirm", "problem": problem,
            "note": f"Part folders not set aside: {problem}. They were compared as ordinary folders; check that "
                    "manifest.json belongs to this export."}
    return set(parts), {
        "kind": kind, "part_folders": parts, "manifest": str(manifest), "unwrapped": True, "basis": "manifest",
        "note": "Confirmed by the export's manifest.json: only the part folder level was set aside; every placemark "
                "inside it is compared."}


def _features(data, label, cancel, unwrap=frozenset()):
    root, ns = _parse(data, label)
    shapes = {ns + tag for tag in ("Point", "LineString", "Polygon", "MultiGeometry", "LinearRing", "Model")}
    shapes.update({f"{{{GX}}}Track", f"{{{GX}}}MultiTrack"})
    unsupported = {ns + tag for tag in ("GroundOverlay", "ScreenOverlay", "PhotoOverlay", "NetworkLink")}
    unsupported.update({ns + "NetworkLinkControl", f"{{{GX}}}Tour"})
    result = []
    stack = [(root, (), False)]
    while stack:
        node, folder, top = stack.pop()
        if cancel:
            cancel.check()
        name = (node.findtext(ns + "name") or "").strip()
        if node.tag in {root.tag, ns + "Document", ns + "Folder"}:
            # Only a part folder directly inside the document is packaging; a nested folder of that name is not.
            if node.tag == ns + "Folder" and not (top and name in unwrap):
                folder = folder + (name,)
            stack.extend((child, folder, node.tag in {root.tag, ns + "Document"}) for child in reversed(node))
        elif node.tag in unsupported:
            result.append(Feature(name, folder, {}, reason=f"Unsupported KML content: {node.tag.rsplit('}', 1)[-1]}"))
        elif node.tag == ns + "Placemark":
            fields = {}
            for item in node.findall(f"{ns}ExtendedData/{ns}Data"):
                key = item.get("name", "")
                if key in fields:
                    raise ValueError(f"{label} placemark {name!r} has duplicate metadata {key!r}.")
                fields[key] = (item.findtext(ns + "value") or "").strip()
            feature = Feature(name, folder, fields)
            children = [child for child in node if child.tag in shapes]
            try:
                if len(children) != 1:
                    raise ValueError("expected one supported geometry or a MultiGeometry")
                feature.geometry = normalize(_geometry(children[0], ns))
            except (ValueError, RecursionError) as exc:
                feature.reason = f"{label} placemark {name!r}: {exc}"
            result.append(feature)
    return result


def _structure(geom):
    if geom.geom_type == "GeometryCollection":
        return ("MultiGeometry", tuple(_structure(child) for child in geom.geoms))
    if geom.geom_type == "Polygon":
        return ("Polygon", len(geom.exterior.coords), tuple(len(r.coords) for r in geom.interiors))
    return (geom.geom_type, len(geom.coords))


def _distance(a, b):
    """Maximum corresponding-vertex displacement on the WGS84 ellipsoid, in metres."""
    if a == b:
        return 0.0
    if _structure(a) != _structure(b):
        return None
    axy, bxy = get_coordinates(a), get_coordinates(b)
    if len(axy) == 1:
        return float(GEOD.inv(*axy[0], *bxy[0])[2])
    _, _, distances = GEOD.inv(axy[:, 0], axy[:, 1], bxy[:, 0], bxy[:, 1])
    return float(max(distances))


def _project(a, b):
    """a and b in the local UTM zone of their common centre (metres)."""
    centre = a.union(b).centroid
    zone = max(1, min(60, int((centre.x + 180) // 6) + 1))
    epsg = (32600 if centre.y >= 0 else 32700) + zone
    projector = Transformer.from_crs(4326, epsg, always_xy=True).transform
    return transform(projector, a), transform(projector, b)


def _polygon_parts(geom):
    if geom.geom_type == "Polygon":
        return [geom]
    if hasattr(geom, "geoms"):
        return [p for g in geom.geoms for p in _polygon_parts(g)]
    return []


def _hole_findings(expected, found, tolerance):
    """Polygon holes compared one for one (metres). The outline distance cannot see a missing or added hole whose
    rim lies within the tolerance of the outer ring, and it never names a hole (validation of 4-7 December 2026).
    -> [finding], empty when every polygon has the same holes within the tolerance."""
    from ibm_engine.matching import pair_shapes
    pa, pb = _polygon_parts(expected), _polygon_parts(found)
    if len(pa) != len(pb):
        return [f"polygon components differ: {len(pa)} expected, {len(pb)} found"]
    if not any(p.interiors for p in pa) and not any(p.interiors for p in pb):
        return []
    pa, pb = (_polygon_parts(g) for g in _project(expected, found))

    def rings(p):
        return [LineString(r.coords) for r in p.interiors]

    def ring_distance(x, y):
        return x.hausdorff_distance(y)

    def part_distance(x, y):
        outer = LineString(x.exterior.coords).hausdorff_distance(LineString(y.exterior.coords))
        if outer > tolerance:
            return outer
        hp, lost, extra = pair_shapes(rings(x), rings(y), tolerance, ring_distance)
        if lost or extra:
            return float('inf')
        return max(outer, max((d for _, _, d in hp), default=0.0))

    parts, _, _ = pair_shapes(pa, pb, tolerance, part_distance)
    missing = added = moved = 0
    worst = 0.0
    changed_parts = 0
    for i, j, part_d in parts:
        ha, hb = rings(pa[i]), rings(pb[j])
        pairs, lost, extra = pair_shapes(ha, hb, tolerance, ring_distance)
        missing += lost
        added += extra
        part_holes_moved = 0
        for _i, _j, d in pairs:
            worst = max(worst, d)
            moved += d > tolerance
            part_holes_moved += d > tolerance
        if part_d > tolerance and not (lost or extra or part_holes_moved):
            changed_parts += 1
    out = []
    if missing:
        out.append(f"{missing} expected hole(s) missing")
    if added:
        out.append(f"{added} hole(s) added")
    if moved:
        out.append(f"{moved} hole(s) moved or changed by up to {worst:.3f} m")
    if changed_parts:
        out.append(f"{changed_parts} polygon component(s) differ beyond tolerance")
    return out


def _shape_distance(a, b):
    """Return Hausdorff distance and polygon overlap after local metre projection."""
    if a is None or b is None or a.is_empty or b.is_empty:
        return None, None
    projected_a, projected_b = _project(a, b)
    distance = float(projected_a.hausdorff_distance(projected_b))
    overlap = None
    if projected_a.geom_type in {"Polygon", "MultiPolygon"} and \
            projected_b.geom_type in {"Polygon", "MultiPolygon"}:
        union_area = float(projected_a.union(projected_b).area)
        overlap = (100.0 * float(projected_a.intersection(projected_b).area) / union_area
                   if union_area else 100.0)
    return distance, overlap


def _assess(a, b, tolerance):
    """(status, detail, distance) for one paired placemark."""
    return _judge(a, b, tolerance)[:3]


def _judge(a, b, tolerance):
    """(status, detail, distance, aspect) for one paired placemark; aspect is None when it matches."""
    if a.reason or b.reason:
        return "review", a.reason or b.reason, None, "unreadable"
    distance = _distance(a.geometry, b.geometry)
    overlap = None
    if distance is None or distance > tolerance:
        hausdorff, overlap = _shape_distance(a.geometry, b.geometry)
        if hausdorff is None or hausdorff > tolerance:
            detail = ("Geometry type, component structure or vertex count differs."
                      if distance is None else
                      f"Corresponding vertices differ by up to {distance:.3f} m.")
            if hausdorff is not None:
                detail += f" Shape/Hausdorff difference is {hausdorff:.3f} m."
                if overlap is not None:
                    detail += f" Polygon overlap is {overlap:.2f}%."
            holes = _hole_findings(a.geometry, b.geometry, tolerance) if hausdorff is not None else []
            if holes:
                detail += " Holes: " + "; ".join(holes) + "."
            return "changed", detail, hausdorff if hausdorff is not None else distance, "geometry"
        distance = hausdorff
    holes = _hole_findings(a.geometry, b.geometry, tolerance)
    if holes:                                              # the outline agrees, the holes do not
        return "changed", "Holes differ: " + "; ".join(holes) + ".", distance, "geometry"
    if a.name != b.name or a.folder != b.folder:
        # The folder path is the plate and category; the name is the label (or the CAD object).
        aspect = "categories" if a.folder != b.folder else "labels"
        return "changed", f"Expected {' / '.join((*a.folder, a.name))}; found {' / '.join((*b.folder, b.name))}.", \
            distance, aspect
    absent = []
    field_aspect = {"cad_layer": "categories", "original_cad_layer": "categories", "semantic_category": "categories",
                    "text_value": "labels", "entity_type": "identity", "entity_handle": "identity"}
    for key in ("cad_layer", "entity_type", "entity_handle", "text_value", "original_cad_layer", "semantic_category"):
        if key in a.fields and key not in b.fields:
            absent.append(key)
        elif a.fields.get(key) != b.fields.get(key):
            return "changed", f"{key}: expected {a.fields.get(key)!r}, found {b.fields.get(key)!r}.", distance, \
                field_aspect[key]
    if absent:
        return "review", "Geometry agrees; missing CAD metadata: " + ", ".join(absent), distance, "metadata"
    method = "shape/Hausdorff" if _structure(a.geometry) != _structure(b.geometry) else "corresponding vertices"
    detail = f"Horizontal geometry agrees by {method}; name, folder and available CAD identifiers agree."
    if overlap is not None:
        detail += f" Polygon overlap is {overlap:.2f}%."
    return "matched", detail, distance, None


def compare_kml(expected: bytes, actual: Path, tolerance_m: float, cancel=None):
    """Pair placemarks once. Geometry equivalence requires corresponding 2D vertices.

    A grouped export's part folders (CORE, BULK-0001, ...) are packaging: that one folder level is set aside
    (see grouped_packaging) and reported under ``packaging``. Every placemark is still compared; each finding
    says which aspect differs, and ``by_aspect`` counts them.
    """
    if not math.isfinite(tolerance_m) or tolerance_m < 0:
        raise ValueError("Horizontal tolerance must be a finite, nonnegative number in metres.")
    candidate = _read(Path(actual))
    unwrap, packaging = grouped_packaging(expected, candidate, Path(actual))
    left = _features(expected, "Reference", cancel)
    right = _features(candidate, "Candidate", cancel, unwrap=unwrap)
    if not left:
        raise ValueError("The reference contains no comparable features.")
    if not right:
        raise ValueError("The candidate contains no comparable features.")
    unused_a, unused_b = set(range(len(left))), set(range(len(right)))
    findings = []

    def record(feature, status, detail, distance=None, aspect=None):
        findings.append({"status": status, "name": feature.name, "layer": " / ".join(feature.folder),
                         "handle": feature.handle, "detail": detail, "max_error_m": distance, "aspect": aspect})

    def pair(i, j):
        if cancel:
            cancel.check()
        record(left[i], *_judge(left[i], right[j], tolerance_m))
        unused_a.remove(i)
        unused_b.remove(j)

    def unique_keys(key, compatible):
        groups_a, groups_b = defaultdict(list), defaultdict(list)
        for indices, features, groups in ((unused_a, left, groups_a), (unused_b, right, groups_b)):
            for idx in sorted(indices):
                value = key(features[idx])
                if value is not None:
                    groups[value].append(idx)
        for value, group in groups_a.items():
            candidates = groups_b.get(value, [])
            if len(group) == len(candidates) == 1 and compatible(left[group[0]], right[candidates[0]]):
                pair(group[0], candidates[0])
        return groups_a, groups_b

    def compatible(a, b):
        return not a.handle or not b.handle or a.handle == b.handle

    unique_keys(lambda f: f.handle or None, compatible)
    unique_keys(lambda f: (f.handle, f.folder, f.name) if f.handle else None, compatible)
    unique_keys(lambda f: (f.folder, f.name) if f.name else None, compatible)
    # For renamed features or reused handles, exact normalized geometry provides
    # additional identity evidence. Duplicate, indistinguishable items need review.
    unique_keys(lambda f: (f.handle, f.geometry.wkb) if f.geometry is not None and f.handle else None, compatible)
    groups_a, groups_b = unique_keys(lambda f: f.geometry.wkb if f.geometry is not None else None, compatible)
    ambiguous_a, ambiguous_b = set(), set()
    for key in groups_a.keys() & groups_b.keys():
        ai = [i for i in groups_a[key] if i in unused_a]
        bj = [j for j in groups_b[key] if j in unused_b]
        if ai and bj and (len(ai) > 1 or len(bj) > 1):
            ambiguous_a.update(ai)
            ambiguous_b.update(bj)
    for indices, features, ambiguous, status, missing_message in (
        (unused_a, left, ambiguous_a, "missing", "No corresponding candidate placemark found."),
        (unused_b, right, ambiguous_b, "extra", "No corresponding reference placemark found."),
    ):
        for idx in sorted(indices):
            feature = features[idx]
            if idx in ambiguous:
                record(feature, "review", f"Ambiguous {status} item: overlapping features have no unique pairing.",
                       aspect="ambiguous")
            elif feature.reason:
                record(feature, "review", feature.reason, aspect="unreadable")
            else:
                record(feature, status, missing_message, aspect="presence")

    if packaging and packaging.get("problem"):
        # A manifest that is there but cannot confirm the packaging is never silently ignored.
        findings.append({"status": "review", "name": "manifest.json", "layer": "", "handle": "",
                         "detail": packaging["problem"], "max_error_m": None, "aspect": "packaging"})
    totals = Counter(row["status"] for row in findings)
    counts = {status: totals[status] for status in STATUSES}
    aspects = Counter(row["aspect"] for row in findings if row["status"] != "matched")
    status = "FAIL" if any(counts[k] for k in ("changed", "missing", "extra")) else "REVIEW" if counts["review"] else "PASS"
    return {"status": status, "expected_count": len(left), "actual_count": len(right),
            "tolerance_m": tolerance_m, "counts": counts,
            "by_aspect": {aspect: aspects[aspect] for aspect in ASPECTS},
            "packaging": packaging, "findings": findings}
