"""Accuracy of a delivered export against independently verified references (handoff of 3 December 2026).

Coverage is not accuracy, and the checks an export runs on itself are not accuracy either: control residuals and
leave-one-out check points on the coordinates printed on the drawing, the KMZ round trip, golden comparisons with a
previous output. They show that the output agrees with the drawing. This module measures the delivered output
against references that came from somewhere else, and says plainly when there are none.

Classification
    class-sample  draws a blind sample of exported objects from an engine output (traceability.csv) or a legacy
                  KML/KMZ, stratified by the category the tool gave so that rare categories are sampled too, in a
                  random order. The labels CSV shows the source drawing, plate, handle, entity type and layer —
                  never the tool's category. A qualified person opens the source drawing and its legend, writes
                  the category each object should have in the export and signs each row.
    class-score   compares the tool's category with those labels: accuracy (weighted back to the whole export),
                  per-category precision with Wilson 95 % intervals, estimated recall, abstentions, a confusion
                  table and accuracy by the tool's own confidence. Rows without a label or a signature are not
                  scored; "UNSURE" is counted, never treated as truth.

Coordinates
    coord-template  writes an empty checkpoint CSV with the columns explained.
    coord-score     finds each checkpoint's source handle in the delivered KMZ/KML (no nearest-feature guessing)
                    and reports east / north / horizontal error per point, RMSE, bias, maximum and — from 20
                    points — the NSSDA 95 % horizontal accuracy. A checkpoint whose value equals a coordinate
                    printed on the drawing is not independent (the calibration used it): it is listed apart and
                    left out of every statistic. A tolerance is applied only when a reviewer approved it.

Nothing here reads or changes the source drawing, and nothing invents a reference.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import math
import random
import re
import statistics
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from pyproj import CRS, Geod, Transformer

import coordinate_controls as cc

SAMPLE_SCHEMA = "mineplan-reference-classification-sample/1"
GEOD = Geod(ellps="WGS84")
Z95 = 1.959964
ABSTAIN = {"UNRESOLVED", "UNRESOLVED (LABEL)", "UNCLASSIFIED - REVIEW", ""}
REFERENCE_UNSURE = {"UNSURE", "ABSTAIN", "UNRESOLVED", "UNRESOLVED (LABEL)", "UNCLASSIFIED - REVIEW", "?"}
LABEL_FIELDS = ["sample_id", "dxf_file", "plate", "handle", "entity", "layer",
                "reference_category", "verified_by", "verified_on", "evidence", "note"]
CHECKPOINT_FIELDS = ["point_id", "handle", "vertex", "latitude", "longitude", "easting", "northing", "crs",
                     "method", "precision_m", "observed_on", "verified_by", "at_calibration_control",
                     "description", "note"]
PRINTED_SAME_M = 0.05          # a reference this close to a printed coordinate is that printed coordinate
NSSDA_MIN_POINTS = 20          # FGDC NSSDA: at least 20 check points (here: distinct sites)
SAME_SITE_M = 0.5              # surveyed positions closer than this are one physical site
FEW_SAMPLES = 10


# ------------------------------------------------------------------ small helpers
def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().upper()


def wilson(k, n, z=Z95):
    """Wilson score interval for k successes in n trials (None when n is 0)."""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def wilson_p(p, n, z=Z95):
    """Wilson score interval for a proportion p observed with (effective) sample size n > 0."""
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(max(p * (1 - p), 0.0) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def _ratio(rows, num, den, strata):
    """Design-based estimate of a ratio over a stratified sample, with its 95 % interval.

    Each scored row of stratum h stands for N_h / m_h objects (N_h its population, m_h its scored rows).
    Estimate R = sum(w * num) / sum(w * den). Variance: linearised (Taylor) stratified variance with finite-
    population correction, var = sum_h N_h^2 (1 - m_h/N_h) s_h^2(z) / m_h with z = (num - R den) / X. Interval:
    Wilson at the effective sample size n_eff = R(1-R)/var, at most the number of rows in the denominator (Korn and
    Graubard 1998). It is withheld when a stratum contributing variance has one scored row standing for several
    objects: that variance cannot be estimated. Returns (estimate, interval or None, note)."""
    by = collections.defaultdict(list)
    for r in rows:
        by[r["stratum"]].append(r)
    X = sum(strata[h]["population"] / len(rs) * sum(den(r) for r in rs) for h, rs in by.items())
    if X <= 0:
        return None, None, "no sample"
    Y = sum(strata[h]["population"] / len(rs) * sum(num(r) for r in rs) for h, rs in by.items())
    R = Y / X
    n = sum(den(r) for r in rows)
    var = 0.0
    for h, rs in by.items():
        N, m = strata[h]["population"], len(rs)
        z = [(num(r) - R * den(r)) / X for r in rs]
        if m >= N or all(abs(v) < 1e-15 for v in z):
            continue                                   # a census, or nothing this stratum adds to the ratio
        if m < 2:
            return R, None, (f"interval withheld: one scored sample of {h!r} stands for {N} objects, so the "
                             "sampling variance cannot be estimated")
        zbar = sum(z) / m
        var += N * N * (1 - m / N) * sum((v - zbar) ** 2 for v in z) / (m - 1) / m
    n_eff = min(n, R * (1 - R) / var) if var > 0 else n
    return R, wilson_p(R, n_eff), f"Wilson at effective n {n_eff:.1f} (stratified design)"


def _pct(x, digits=1):
    return None if x is None else round(100 * x, digits)


def _read_csv(path):
    """Rows of a CSV saved by a person: UTF-8 (with or without BOM), else the Windows code page Excel uses."""
    raw = Path(path).read_bytes()
    try:
        text, encoding = raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        text, encoding = raw.decode("cp1252"), "cp1252"
    reader = csv.DictReader(io.StringIO(text, newline=""))
    rows = [{(k or "").strip(): (v if isinstance(v, str) else "") for k, v in row.items()} for row in reader]
    return reader.fieldnames or [], rows, encoding


def _cell(value):
    """A value from the drawing written to a CSV a person opens in Excel: text that Excel would run as a formula
    (=, +, -, @ first) gets a leading apostrophe."""
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def _excel_number(value, original):
    """True when a hex handle such as 1E5 came back as the number Excel turned it into (1.00E+05, 100000)."""
    if not re.fullmatch(r"\d+E\d+", original or "", re.I):
        return False
    try:
        return float(value) == float(original)
    except ValueError:
        return False


def _new_paths(output):
    output = Path(output)
    if output.suffix.lower() != ".json":
        output = output.with_suffix(".json")
    labels = output.with_name(output.stem + ".labels.csv")
    instructions = output.with_name(output.stem + ".INSTRUCTIONS.txt")
    taken = [p for p in (output, labels, instructions) if p.exists()]
    if taken:
        raise ValueError("Choose a new sample name; existing sample or reference files are never replaced: "
                         + ", ".join(str(p) for p in taken))
    return output, labels, instructions


# ------------------------------------------------------------------ reading delivered outputs
_HANDLE_PATTERNS = (re.compile(r"DXF (?:text )?handle ([0-9A-F]+)\b"),
                    re.compile(r"DXF handles ([0-9A-F]+(?:, [0-9A-F]+)*) \("),
                    re.compile(r"\(text handle ([0-9A-F]+(?:, [0-9A-F]+)*)\)"))


def _handles_in(description, fields):
    found = []
    if fields.get("entity_handle"):
        found.append(fields["entity_handle"].strip().upper())
    for rx in _HANDLE_PATTERNS:
        for m in rx.finditer(description or ""):
            found.extend(h.strip().upper() for h in m.group(1).split(","))
    return list(dict.fromkeys(found))


def _desc_value(description, key):
    m = re.search(r"<b>" + re.escape(key) + r"</b></td><td>\s*([^<]*)", description or "")
    return m.group(1).strip() if m else None


def _coords(text):
    """(lon, lat) of every coordinate tuple. A value that is not a number is kept as NaN rather than dropped, so
    vertex numbers stay as written and the geometry can be refused as a whole (see _valid_lonlat)."""
    out = []
    for token in (text or "").split():
        parts = token.split(",")
        if len(parts) >= 2:
            try:
                lon, lat = float(parts[0]), float(parts[1])
            except ValueError:
                lon = lat = math.nan
            out.append((lon, lat))
    return out


def _valid_lonlat(lon, lat):
    return math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90


def _open_kml(path):
    path = Path(path)
    if path.suffix.lower() == ".kmz":
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if n.lower().endswith(".kml")]
        if not names:
            z.close()
            raise ValueError(f"{path.name}: no KML document in the archive")
        name = "doc.kml" if "doc.kml" in names else names[0]
        return z, z.open(name)
    if path.suffix.lower() == ".kml":
        return None, open(path, "rb")
    raise ValueError(f"{path.name}: not a .kml or .kmz file")


def iter_placemarks(path):
    """Placemarks of a KML/KMZ, read as a stream: dicts with name, description, fields (ExtendedData), handles and
    geometries [(kind, [rings of (lon, lat)])]. A document type declaration is refused, as in verify_geometry."""
    holder, fh = _open_kml(path)
    try:
        head = fh.read(4096)
        if b"<!DOCTYPE" in head.upper():
            raise ValueError(f"{Path(path).name}: document type declarations are not supported")
        stream = io.BufferedReader(_Prefixed(head, fh))
        stack = []
        for ev, el in ET.iterparse(stream, events=("start", "end")):
            if ev == "start":
                stack.append(el)
                continue
            stack.pop()
            if el.tag.rsplit("}", 1)[-1] != "Placemark":
                continue
            ns = el.tag[:-len("Placemark")]
            fields = {d.get("name", ""): (d.findtext(ns + "value") or "").strip()
                      for d in el.iter(ns + "Data")}
            desc = el.findtext(ns + "description") or ""
            geoms = []
            for g in el.iter():
                tag = g.tag.rsplit("}", 1)[-1]
                if tag in ("Point", "LineString"):
                    geoms.append((tag, [_coords(g.findtext(ns + "coordinates"))]))
                elif tag == "Polygon":
                    rings = [_coords(c.text) for c in g.iter(ns + "coordinates")]
                    geoms.append((tag, rings))
            yield {"name": (el.findtext(ns + "name") or "").strip(), "description": desc, "fields": fields,
                   "handles": _handles_in(desc, fields), "geometries": geoms, "file": str(path)}
            if stack:
                stack[-1].remove(el)
            el.clear()
    finally:
        fh.close()
        if holder is not None:
            holder.close()


class _Prefixed(io.RawIOBase):
    """A raw stream that first returns bytes already read (the DOCTYPE peek), then the rest of the file."""

    def __init__(self, head, fh):
        self.head, self.fh = head, fh

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.head:
            n = min(len(buffer), len(self.head))
            buffer[:n] = self.head[:n]
            self.head = self.head[n:]
            return n
        data = self.fh.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


def _output_files(paths):
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(q for q in p.rglob("*") if q.suffix.lower() in (".kmz", ".kml"))
        elif p.is_file():
            files.append(p)
        else:
            raise ValueError(f"{p}: not found")
    if not files:
        raise ValueError("No KMZ or KML file found in the given output.")
    return files


def _run_manifest(folder):
    p = Path(folder) / "run_manifest.json"
    if not p.is_file():
        return {}
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {"input_sha256": m.get("input_sha256"), "engine": m.get("engine"), "rules_sha256": m.get("rules_sha256"),
            "config_sha256": m.get("config_sha256"), "input": m.get("input")}


# ------------------------------------------------------------------ classification: the sampling frame
POPULATIONS = {
    "exported": "objects delivered in the export (map features, their labels and UNRESOLVED objects kept on the map)",
    "not-exported": "source objects the export left out on purpose (sheet furniture, outside the map, excluded)",
}
PILLAR_FOLDER = "LEASE BOUNDARY (pillar placemark)"


def _left_out(folder):
    """traceability.csv's kmz_folder for an object that was not written: blank, or '— (excluded)' /
    '— (not converted)'."""
    folder = (folder or "").strip()
    return not folder or folder[0] in "\u2014-"


def read_frame(source, population="exported"):
    """The classified objects of one population of an export, one row per (plate, handle): an engine output
    folder (traceability.csv + the delivered KMZs) or a legacy KML/KMZ with ExtendedData.

    "exported": objects the traceability file records as written AND that the delivered KMZ/KML really holds
    (by source handle; a pillar letter carried by its pillar placemark by that placemark's name). "not-exported":
    objects recorded as left out (sheet furniture, outside the map, excluded). They are separate measures, never
    blended: a sample of one says nothing about the other. Objects recorded as written but not found in the
    delivered files belong to neither and are counted."""
    if population not in POPULATIONS:
        raise ValueError(f"Population must be one of {sorted(POPULATIONS)}.")
    source = Path(source)
    if source.is_dir():
        if not (source / "traceability.csv").is_file():
            raise ValueError(f"{source}: no traceability.csv (give an engine job's output folder or a legacy KML/KMZ)")
        source = source / "traceability.csv"
    if source.suffix.lower() == ".csv":
        return _engine_frame(source, population)
    if source.suffix.lower() in (".kml", ".kmz"):
        if population != "exported":
            raise ValueError("A legacy KML/KMZ holds only delivered objects; the objects it left out cannot be sampled from it.")
        return _legacy_frame(source)
    raise ValueError(f"{source}: expected an engine output folder, traceability.csv, or a .kml/.kmz export")


def _delivered(folder):
    """(source handles of the placemarks in the KMZ/KML files under `folder`, names of its pillar placemarks).
    A pillar placemark's own handles are the printed coordinate texts, not delivered objects: not counted."""
    files = sorted(q for q in Path(folder).rglob("*") if q.suffix.lower() in (".kmz", ".kml"))
    if not files:
        raise ValueError(f"{folder}: no KMZ/KML beside traceability.csv, so which objects were delivered cannot be "
                         "verified; give the engine job's whole output folder")
    handles, pillars = set(), set()
    for f in files:
        for pm in iter_placemarks(f):
            if "printed on plate" in pm["description"]:
                pillars.add(_norm(pm["name"]))
            else:
                handles.update(pm["handles"])
    return handles, pillars, [str(f) for f in files]


def _engine_frame(path, population):
    fields, rows, _ = _read_csv(path)
    need = {"dxf_file", "plate", "handle", "entity", "layer", "resolved_feature", "kmz_folder"}
    if not need <= set(fields):
        raise ValueError(f"{path.name}: not an engine traceability file (missing {sorted(need - set(fields))})")
    handles, pillars, files = _delivered(path.parent)
    by_key = collections.OrderedDict()
    for r in rows:
        predicted = r["resolved_feature"].strip()
        by_key.setdefault((r["plate"], r["handle"].upper()), []).append(
            {"dxf_file": r["dxf_file"], "plate": r["plate"], "handle": r["handle"].upper(), "entity": r["entity"],
             "layer": r["layer"], "predicted": predicted, "abstained": _norm(predicted) in ABSTAIN,
             "confidence": r.get("confidence", ""), "step": r.get("cascade_step", ""),
             "folder": r["kmz_folder"].strip(), "text": (r.get("reason") or "").split(" \u2014 ")[0].strip()})
    part = collections.Counter()
    out = []
    for rs in by_key.values():
        if len(rs) > 1:
            part["ambiguous_identity"] += 1
            continue
        r = rs[0]
        if _left_out(r["folder"]):
            kind = "not_exported"
        elif r["folder"] == PILLAR_FOLDER:
            carried = _norm(r["text"]) in pillars if r["entity"] in ("TEXT", "MTEXT") else bool(pillars)
            kind = "exported" if carried else "recorded_exported_not_found"
        else:
            kind = "exported" if r["handle"] in handles else "recorded_exported_not_found"
        part[kind] += 1
        if kind == population.replace("-", "_"):
            out.append(r)
    info = {"kind": "engine traceability", "path": str(path), "sha256": _sha256(path), "rows": len(out),
            "population": population, "population_meaning": POPULATIONS[population],
            "partition": {k: part.get(k, 0) for k in ("exported", "not_exported", "recorded_exported_not_found",
                                                       "ambiguous_identity")},
            "delivered_files": len(files), "ambiguous_identities_excluded": part.get("ambiguous_identity", 0),
            "category_choices": sorted({rs[0]["predicted"] for rs in by_key.values() if not rs[0]["abstained"]})}
    info.update(_run_manifest(path.parent))
    return info, out


def _legacy_frame(path):
    by_key = collections.OrderedDict()
    for pm in iter_placemarks(path):
        f = pm["fields"]
        h = (f.get("entity_handle") or "").strip().upper()
        if not h:
            continue
        review = str(f.get("feature_role_review_required", "")).strip().lower() in ("true", "1", "yes")
        cat = (f.get("semantic_category") or "").strip()
        row = {"dxf_file": "", "plate": path.stem, "handle": h, "entity": f.get("entity_type", ""),
               "layer": f.get("original_cad_layer") or f.get("cad_layer", ""), "predicted": cat or "UNCLASSIFIED - REVIEW",
               "abstained": review or _norm(cat) in ABSTAIN, "confidence": f.get("classification_confidence", ""),
               "step": f.get("classification_method", "")}
        by_key.setdefault((path.stem, h), []).append(row)
    out, ambiguous = [], 0
    for rows in by_key.values():
        if len({(r["predicted"], r["abstained"]) for r in rows}) > 1:
            ambiguous += 1                    # one source object exported with two categories: no single prediction
            continue
        out.append(rows[0])
    return ({"kind": "legacy KML", "path": str(path), "sha256": _sha256(path), "rows": len(out),
             "population": "exported", "population_meaning": POPULATIONS["exported"],
             "ambiguous_identities_excluded": ambiguous,
             "category_choices": sorted({r["predicted"] for r in out if not r["abstained"]})}, out)


# ------------------------------------------------------------------ classification: sample
def create_class_sample(source, output, *, total=150, min_per_category=3, seed=17, population="exported"):
    """Blind, stratified random sample of a delivered export's classified objects. Writes <name>.json (the
    private manifest with the tool's categories — not for the labeller), <name>.labels.csv (blind) and
    <name>.INSTRUCTIONS.txt. Returns the manifest."""
    if not 1 <= total <= 5000:
        raise ValueError("The sample size must be between 1 and 5000.")
    if min_per_category < 1:
        raise ValueError("Every category needs at least one sampled object (min_per_category 1 or more): a "
                         "category with none can never be measured, so no accuracy for the whole export could be stated.")
    output, labels, instructions = _new_paths(output)
    frame, rows = read_frame(source, population)
    if not rows:
        raise ValueError(f"The export has no objects in the population {population!r} to sample.")
    strata = collections.defaultdict(list)
    for r in rows:
        strata["UNRESOLVED" if r["abstained"] else r["predicted"]].append(r)
    rng = random.Random(seed)
    N = len(rows)
    chosen, table = [], {}
    for name in sorted(strata):
        members = sorted(strata[name], key=lambda r: (r["plate"], r["handle"]))
        n = min(len(members), max(min_per_category, round(total * len(members) / N)))
        picked = rng.sample(members, n) if n else []
        table[name] = {"population": len(members), "sampled": n}
        chosen += [dict(r, stratum=name, weight=len(members) / n) for r in picked]
    rng.shuffle(chosen)                       # the order must not reveal the stratum (= the tool's category)
    samples = []
    for i, r in enumerate(chosen, 1):
        samples.append({"sample_id": f"S{i:04d}", "dxf_file": r["dxf_file"], "plate": r["plate"], "handle": r["handle"],
                        "entity": r["entity"], "layer": r["layer"], "stratum": r["stratum"],
                        "predicted": r["predicted"], "abstained": r["abstained"], "confidence": r["confidence"],
                        "step": r["step"], "weight": r["weight"]})
    choices = frame["category_choices"]
    manifest = {"schema": SAMPLE_SCHEMA, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "population": population, "frame": frame, "seed": seed, "requested_total": total, "min_per_category": min_per_category,
                "strata": table, "labels_csv": labels.name, "instructions_txt": instructions.name,
                "category_choices": choices, "samples": samples,
                "note": "PRIVATE: this file holds the tool's categories. Do not give it to the person labelling."}
    output.parent.mkdir(parents=True, exist_ok=True)
    with labels.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=LABEL_FIELDS)
        w.writeheader()
        for s in samples:
            w.writerow({k: _cell(s.get(k, "")) for k in LABEL_FIELDS})
    instructions.write_text(_label_instructions(manifest), encoding="utf-8")
    tmp = output.with_name(output.name + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(output)
    return manifest


def _label_instructions(m):
    drawing = sorted({s["dxf_file"] for s in m["samples"] if s["dxf_file"]}) or ["(see plate / file names)"]
    lines = [
        "REFERENCE LABELS FOR CLASSIFICATION ACCURACY — instructions for the reviewer",
        "",
        f"Drawing: {', '.join(drawing)}",
        f"Objects to label: {len(m['samples'])} (file {m['labels_csv']})",
        f"These are {POPULATIONS[m.get('population', 'exported')]}.",
        "",
        "1. Open the SOURCE DRAWING (AutoCAD or another CAD viewer) and its legend / index. Find each object by its",
        "   handle (e.g. AutoCAD: SELECT, or (handent \"B089\") at the command line) on the plate named in the row.",
        "2. In reference_category write the category this object SHOULD have in the export, using the names below",
        "   exactly. Text that names a feature takes the feature name followed by \" (label)\".",
        "   Use OTHER: <what it is> when no listed name fits, and UNSURE when you cannot decide (UNSURE is not scored).",
        "   SHEET = not part of the map (legend, title block, section, notes, frame); OUTSIDE = outside the map area;",
        "   EXCLUDED = nothing to draw (for example a zero-length line).",
        "3. Write your name in verified_by and the date in verified_on (rows without a name are not scored).",
        "   evidence: what you relied on (legend swatch, layer, field knowledge, lease deed ...).",
        "",
        "Keep the labels independent: do NOT open the exported KMZ, traceability.csv, QA report or the sample",
        f"manifest ({Path(m['labels_csv']).name.replace('.labels.csv', '.json')}) while labelling — they show the tool's answer.",
        "Do not change sample_id or handle. If you open the CSV in Excel, import the handle column as Text",
        "(Excel turns handles such as 1E5 into numbers).",
        "",
        "Category names used in this export:",
    ]
    lines += [f"  {c}" for c in m["category_choices"]]
    lines += ["", "Labels used to write or tune the rule library cannot measure it afterwards: keep this sample out",
              "of rule development."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ classification: score
def score_classification(manifest_path, *, labels_path=None, predictions=None):
    """Score the tool's categories against the signed reference labels of a sample made by create_class_sample.
    predictions: optional newer engine output / traceability.csv / legacy KML of the SAME drawing, scored on the
    same objects with the same design weights."""
    manifest_path = Path(manifest_path)
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    if m.get("schema") != SAMPLE_SCHEMA:
        raise ValueError(f"{manifest_path.name} is not a classification sample manifest ({SAMPLE_SCHEMA}).")
    labels_path = Path(labels_path) if labels_path else manifest_path.with_name(m["labels_csv"])
    fields, rows, encoding = _read_csv(labels_path)
    missing = [f for f in ("sample_id", "handle", "reference_category", "verified_by") if f not in fields]
    if missing:
        raise ValueError(f"{labels_path.name}: missing column(s) {missing}")
    samples = {s["sample_id"]: s for s in m["samples"]}
    labels = {}
    for r in rows:
        sid = r["sample_id"].strip()
        if sid not in samples:
            raise ValueError(f"{labels_path.name}: unknown sample {sid!r} — the file does not belong to this sample")
        if sid in labels:
            raise ValueError(f"{labels_path.name}: sample {sid} appears twice")
        want, got = samples[sid]["handle"], r["handle"].strip().lstrip("'").upper()
        if got != want and not _excel_number(got, want):
            raise ValueError(f"{labels_path.name}: {sid} shows handle {got!r}, the sample has {want!r} — "
                             "rows or identity columns were changed; labels cannot be trusted to the right object")
        labels[sid] = r
    current = {}
    pred_info = {"source": "recorded in the sample manifest", "frame": m["frame"]}
    if predictions is not None:
        info, prow = read_frame(predictions, m.get("population", "exported"))
        a, b = m["frame"].get("input_sha256"), info.get("input_sha256")
        if not a or not b or a != b:
            raise ValueError("Cannot confirm that the new output was made from the same drawing (input SHA-256 "
                             f"{a or 'unknown'} vs {b or 'unknown'}); reference labels belong to one drawing.")
        current = {(r["plate"], r["handle"]): r for r in prow}
        pred_info = {"source": "re-scored from a newer output", "frame": info}

    scored, unanswered = [], []
    for sid, s in samples.items():
        r = labels.get(sid, {})
        ref, who = (r.get("reference_category") or "").strip(), (r.get("verified_by") or "").strip()
        if predictions is not None:
            now = current.get((s["plate"], s["handle"]))
            pred, abst = (now["predicted"], now["abstained"]) if now else ("(not in this output)", True)
            conf = now["confidence"] if now else ""
        else:
            pred, abst, conf = s["predicted"], s["abstained"], s["confidence"]
        if not ref or not who or _norm(ref) in REFERENCE_UNSURE:
            unanswered.append({"sample_id": sid, "stratum": s["stratum"], "handle": s["handle"], "abstained": abst,
                               "why": "UNSURE" if ref and who else "unlabelled or unsigned"})
            continue
        correct = (not abst) and not _norm(ref).startswith("OTHER:") and _norm(pred) == _norm(ref)
        scored.append({"sample_id": sid, "plate": s["plate"], "handle": s["handle"], "stratum": s["stratum"],
                       "reference": ref, "predicted": pred, "abstained": abst, "confidence": conf,
                       "correct": correct, "verified_by": who, "verified_on": (r.get("verified_on") or "").strip()})
    res = _class_statistics(m, scored, unanswered)
    n_all = len(samples)
    unsure = [u for u in unanswered if u["why"] == "UNSURE"]
    res.update({
        "status": ("awaiting_independent_reference_labels" if not scored else
                   "measured_on_verified_rows" if res["complete"] else "partial_reference_sample"),
        "population": m.get("population", "exported"),
        "population_meaning": POPULATIONS[m.get("population", "exported")],
        "sample_manifest": str(manifest_path), "labels_csv": str(labels_path), "labels_encoding": encoding,
        "predictions": pred_info, "sampled": n_all, "scored": len(scored),
        "reference_unsure": len(unsure), "unlabelled_or_unsigned": len(unanswered) - len(unsure),
        "verifiers": sorted({r["verified_by"] for r in scored}), "results": scored, "unanswered": unanswered,
        "holdout_note": "Valid only if these labels were not used to write or tune the rule library; that cannot be "
                        "checked here. Rules SHA-256 at sampling: " + str(m["frame"].get("rules_sha256") or "unknown")
                        + (", at scoring: " + str(pred_info["frame"].get("rules_sha256") or "unknown") if predictions is not None else ""),
        "scope": "Classification of sampled exported objects of one drawing. Does not measure coordinates, objects the "
                 "export omitted entirely, or suitability for submission; not IBM approval.",
    })
    return res


def _class_statistics(m, scored, unanswered=()):
    """Estimates weighted back to the export: within each stratum (the tool's category at sampling) every scored
    object stands for population / scored objects of that stratum.

    Accuracy for the whole export is stated only when every sampled object of every category has a signed,
    decided label. Otherwise (UNSURE, unlabelled or unsigned rows, or a category without a sampled object) it is
    not measured: it is bounded by counting each unanswered object as wrong, then as right where it could be
    (an object the tool left UNRESOLVED is never right), and the estimate on answered objects is reported as
    conditional on those objects representing their categories."""
    strata = m["strata"]
    by_stratum = collections.defaultdict(list)
    for r in scored:
        by_stratum[r["stratum"]].append(r)
    per_stratum = {}
    for h, v in sorted(strata.items()):
        rs, un = by_stratum.get(h, []), [u for u in unanswered if u["stratum"] == h]
        per_stratum[h] = {"population": v["population"], "sampled": v.get("sampled", len(rs) + len(un)),
                          "scored": len(rs), "correct": sum(1 for r in rs if r["correct"]),
                          "reference_unsure": sum(1 for u in un if u["why"] == "UNSURE"),
                          "unlabelled_or_unsigned": sum(1 for u in un if u["why"] != "UNSURE"),
                          "unanswered_that_could_be_correct": sum(1 for u in un if not u["abstained"])}
    covered = sum(strata[h]["population"] for h in by_stratum)
    total_pop = sum(v["population"] for v in strata.values())
    complete = bool(scored) and all(v["sampled"] and v["scored"] == v["sampled"]
                                    for v in per_stratum.values() if v["population"])
    if not scored:
        return {"population_objects": total_pop, "population_covered_by_labels": 0, "complete": False,
                "accuracy_percent": None, "accuracy_interval_percent": None,
                "accuracy_not_measured_reason": "no signed reference label", "accuracy_bounds_percent": None,
                "accuracy_on_answered_percent": None, "precision_among_assigned_percent": None,
                "abstention_percent": None, "per_category": {}, "by_confidence": {}, "confusion": {},
                "per_stratum": per_stratum, "strata_without_labels": sorted(strata)}
    acc = sum(strata[h]["population"] * sum(r["correct"] for r in rs) / len(rs) for h, rs in by_stratum.items()) / covered
    lo = hi = 0.0
    for h, rs in by_stratum.items():
        w = strata[h]["population"] / covered
        a, b = wilson(sum(r["correct"] for r in rs), len(rs))
        lo, hi = lo + w * a, hi + w * b
    def ratio(num, den):
        est, ci, note = _ratio(scored, num, den, strata)
        return {"percent": _pct(est), "interval_percent": [_pct(ci[0]), _pct(ci[1])] if ci else None,
                "interval_note": note}

    assigned = [r for r in scored if not r["abstained"]]
    per = {}
    cats = sorted({r["predicted"] for r in assigned} | {r["reference"] for r in scored})
    for c in cats:
        is_pred = lambda r, c=c: (not r["abstained"]) and _norm(r["predicted"]) == _norm(c)     # noqa: E731
        is_ref = lambda r, c=c: _norm(r["reference"]) == _norm(c)                             # noqa: E731
        n_pred, n_ref = sum(map(is_pred, scored)), sum(map(is_ref, scored))
        prec = ratio(lambda r: is_pred(r) and r["correct"], is_pred) if n_pred else None
        rec = ratio(lambda r: is_ref(r) and r["correct"], is_ref) if n_ref else None
        per[c] = {"predicted_samples": n_pred, "correct": sum(1 for r in scored if is_pred(r) and r["correct"]),
                  "precision_percent": prec and prec["percent"],
                  "precision_interval_percent": prec and prec["interval_percent"],
                  "precision_interval_note": prec and prec["interval_note"],
                  "reference_samples": n_ref,
                  "recall_percent": rec and rec["percent"],
                  "recall_interval_percent": rec and rec["interval_percent"],
                  "recall_interval_note": rec and rec["interval_note"],
                  "few_samples": n_pred < FEW_SAMPLES or n_ref < FEW_SAMPLES}
    by_conf = {}
    for conf in sorted({r["confidence"] or "(none)" for r in scored}):
        has = lambda r, conf=conf: (r["confidence"] or "(none)") == conf                      # noqa: E731
        v = ratio(lambda r: has(r) and r["correct"], has)
        by_conf[conf] = {"samples": sum(map(has, scored)), "accuracy_percent": v["percent"],
                         "accuracy_interval_percent": v["interval_percent"]}
    among = ratio(lambda r: (not r["abstained"]) and r["correct"], lambda r: not r["abstained"]) if assigned else None
    abst = ratio(lambda r: r["abstained"], lambda r: True)
    confusion = collections.defaultdict(collections.Counter)
    for r in scored:
        confusion[r["predicted"]][r["reference"]] += 1
    bounds = point = reason = None
    if not complete:
        blo = bhi = plo = phi = 0.0
        for v in per_stratum.values():
            if not v["population"]:
                continue
            w, mh, c = v["population"] / total_pop, v["sampled"], v["correct"]
            if not mh:                                 # nothing sampled: anything from 0 to 100 %
                bhi, phi = bhi + w, phi + w
                continue
            best = c + v["unanswered_that_could_be_correct"]
            plo, phi = plo + w * c / mh, phi + w * best / mh
            blo, bhi = blo + w * wilson(c, mh)[0], bhi + w * wilson(best, mh)[1]
        bounds, point = [_pct(blo), _pct(bhi)], [_pct(plo), _pct(phi)]
        n_un = sum(v["reference_unsure"] + v["unlabelled_or_unsigned"] for v in per_stratum.values())
        n_s = sum(v["sampled"] for v in per_stratum.values())
        empty = [h for h, v in per_stratum.items() if v["population"] and not v["sampled"]]
        reason = (f"{n_un} of {n_s} sampled objects have no usable label "
                  f"({sum(v['reference_unsure'] for v in per_stratum.values())} UNSURE, "
                  f"{sum(v['unlabelled_or_unsigned'] for v in per_stratum.values())} unlabelled or unsigned)"
                  + (f"; {len(empty)} categories have no sampled object" if empty else ""))
    return {"population_objects": total_pop, "population_covered_by_labels": covered, "complete": complete,
            "accuracy_percent": _pct(acc) if complete else None,
            "accuracy_interval_percent": [_pct(lo), _pct(hi)] if complete else None,
            "accuracy_not_measured_reason": reason,
            "accuracy_bounds_percent": bounds, "accuracy_bounds_without_sampling_error_percent": point,
            "accuracy_bounds_method": None if complete else (
                "each unanswered object counted wrong (lower) and right where it could be (upper; an UNRESOLVED "
                "object is never right); 95 %: population-weighted per-category Wilson bounds; a category without "
                "a sampled object counts 0-100 %"),
            "accuracy_on_answered_percent": _pct(acc), "accuracy_on_answered_interval_percent": [_pct(lo), _pct(hi)],
            "accuracy_on_answered_note": ("conditional: assumes the answered objects represent their categories; "
                                          "categories without an answer are left out"),
            "accuracy_interval_method": "conservative: population-weighted sum of per-category Wilson 95 % intervals",
            "precision_among_assigned_percent": among and among["percent"],
            "precision_among_assigned_interval_percent": among and among["interval_percent"],
            "abstention_percent": abst["percent"], "abstention_interval_percent": abst["interval_percent"],
            "interval_method": "per-category and confidence figures: Wilson at the effective sample size of the "
                               "stratified design (linearised variance); withheld when it cannot be estimated",
            "per_category": per, "by_confidence": by_conf,
            "confusion": {p: dict(c) for p, c in sorted(confusion.items())}, "per_stratum": per_stratum,
            "strata_without_labels": sorted(set(strata) - set(by_stratum))}


# ------------------------------------------------------------------ coordinates: checkpoints
def write_checkpoint_template(path):
    path = Path(path)
    if path.exists():
        raise ValueError(f"{path} exists; reference files are never replaced.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        csv.DictWriter(fh, fieldnames=CHECKPOINT_FIELDS).writeheader()
    path.with_name(path.stem + ".INSTRUCTIONS.txt").write_text("\n".join([
        "INDEPENDENT COORDINATE CHECKPOINTS — one row per surveyed point",
        "",
        "point_id      your name for the point (unique)",
        "handle        DXF handle of the drawing object at that point (pillar block, boundary polyline, survey",
        "              station, borehole ...). Required: the point is found in the export by this handle, never by",
        "              the nearest feature. Format the column as Text in Excel (handles such as 1E5 become numbers).",
        "vertex        optional: vertex number (1 = first) of that object's geometry in the export; blank = nearest",
        "              vertex, which is refused when two vertices are similarly close",
        "latitude, longitude   WGS 84, decimal degrees or DMS (27°12'34.5\"N), or instead:",
        "easting, northing, crs   projected coordinates and their EPSG code (e.g. EPSG:32643)",
        "method        how the point was measured: DGPS, RTK GNSS, total station ... (required)",
        "precision_m   the survey's stated precision in metres",
        "observed_on   survey date;  verified_by  who checked this row (required)",
        "at_calibration_control  yes if the point is a pillar / corner whose PRINTED coordinate the conversion fitted",
        "              to (a field measurement there is still independent of the printed value, but shows the fit,",
        "              not the map in between); no for any other feature; blank = unknown",
        "",
        "Not independent, and therefore not accepted as checkpoints: coordinates copied from the drawing, from the",
        "exported KMZ, from Google Earth imagery, or from the lease deed when the drawing prints the same values.",
        "A reference equal to a coordinate printed on the drawing is detected and left out of the statistics.",
    ]) + "\n", encoding="utf-8")
    return path


def _parse_checkpoint(r):
    """-> (point dict, None) or (None, reason)."""
    pid = (r.get("point_id") or "").strip()
    if not pid:
        return None, "no point_id"
    h = (r.get("handle") or "").strip().lstrip("'").upper()
    if not h:
        return None, "no handle: the point cannot be identified in the export (nearest-feature matching is not used)"
    if not re.fullmatch(r"[0-9A-F]+", h):
        return None, f"handle {h!r} is not a DXF handle (Excel may have turned it into a number)"
    vertex = (r.get("vertex") or "").strip()
    if vertex and not (vertex.isdigit() and int(vertex) >= 1):
        return None, f"vertex {vertex!r} is not a whole number from 1"
    try:
        if (r.get("latitude") or "").strip() or (r.get("longitude") or "").strip():
            lat, _ = cc.parse_angle(r.get("latitude", ""), "latitude")
            lon, _ = cc.parse_angle(r.get("longitude", ""), "longitude")
            given = "latitude/longitude (WGS 84)"
        elif (r.get("easting") or "").strip():
            crs = CRS.from_user_input((r.get("crs") or "").strip())
            e, n = float(r.get("easting", "")), float(r.get("northing", ""))
            if not (math.isfinite(e) and math.isfinite(n)):
                return None, f"easting/northing {e!r}/{n!r} are not finite numbers"
            lon, lat = Transformer.from_crs(crs, 4326, always_xy=True).transform(e, n, errcheck=True)
            given = f"easting/northing ({crs.to_string()})"
        else:
            return None, "no position (latitude/longitude or easting/northing/crs)"
    except Exception as exc:                   # noqa: BLE001 — any unreadable position is reported for that row
        return None, f"position not readable: {exc}"
    if not _valid_lonlat(lon, lat):
        return None, f"position is not a finite latitude/longitude in range (got {lat!r}, {lon!r})"
    prec = (r.get("precision_m") or "").strip()
    try:
        prec = float(prec) if prec else None
    except ValueError:
        return None, f"precision_m {prec!r} is not a number"
    if prec is not None and not (math.isfinite(prec) and prec >= 0):
        return None, f"precision_m {prec!r} must be a finite number of metres, 0 or more"
    at = (r.get("at_calibration_control") or "").strip().lower()
    return {"point_id": pid, "handle": h, "vertex": int(vertex) if vertex else None, "lat": lat, "lon": lon,
            "position_given_as": given, "method": (r.get("method") or "").strip(), "precision_m": prec,
            "observed_on": (r.get("observed_on") or "").strip(), "verified_by": (r.get("verified_by") or "").strip(),
            "at_control": True if at in ("yes", "y", "true", "1") else False if at in ("no", "n", "false", "0") else None,
            "description": (r.get("description") or "").strip()}, None


def _vertices(kind, rings):
    if kind == "Point":
        return [rings[0][0]] if rings and rings[0] else []
    if kind == "Polygon":
        ring = rings[0] if rings else []
        return ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    return rings[0] if rings else []


def _all_vertices(kind, rings):
    """Every vertex, holes included (for the nearest-vertex match; vertex numbers count the outer ring only)."""
    if kind != "Polygon":
        return _vertices(kind, rings)
    return [v for ring in rings for v in (ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring)]


def _error(ref, out):
    """Error of the output position relative to the reference: (east m, north m, horizontal m)."""
    az, _, d = GEOD.inv(ref[0], ref[1], out[0], out[1])
    return d * math.sin(math.radians(az)), d * math.cos(math.radians(az)), d


def score_coordinates(outputs, checkpoints_csv, *, tolerance_m=None, tolerance_approved_by=None,
                      printed_same_m=PRINTED_SAME_M):
    """Compare independent checkpoints with the delivered KMZ/KML (engine output folder, files)."""
    if tolerance_m is not None and not (isinstance(tolerance_m, (int, float)) and math.isfinite(tolerance_m)
                                        and tolerance_m > 0):
        raise ValueError(f"tolerance_m {tolerance_m!r} must be a positive, finite number of metres")
    files = _output_files(outputs)
    fields, rows, encoding = _read_csv(checkpoints_csv)
    missing = [f for f in ("point_id", "handle", "method", "verified_by") if f not in fields]
    if missing:
        raise ValueError(f"{Path(checkpoints_csv).name}: missing column(s) {missing}")
    points, rejected, seen = [], [], set()
    for i, r in enumerate(rows, 2):
        p, why = _parse_checkpoint(r)
        if p and p["point_id"] in seen:
            p, why = None, f"point_id {p['point_id']!r} appears twice"
        if p is None:
            rejected.append({"row": i, "point_id": (r.get("point_id") or "").strip(), "reason": why})
            continue
        seen.add(p["point_id"])
        points.append(p)
    wanted = {p["handle"] for p in points}
    geoms, invalid, printed = collections.defaultdict(dict), collections.defaultdict(set), []
    file_hashes = {}
    for f in files:
        file_hashes[str(f)] = _sha256(f)
        for pm in iter_placemarks(f):
            d = pm["description"]
            if "printed on plate" in d:
                lat, lon = _desc_value(d, "Latitude"), _desc_value(d, "Longitude")
                try:
                    c = {"name": _desc_value(d, "Pillar") or pm["name"], "lat": float(lat.split()[0]),
                         "lon": float(lon.split()[0]), "file": f.name}
                    if _valid_lonlat(c["lon"], c["lat"]):
                        printed.append(c)
                except (AttributeError, ValueError, IndexError):
                    pass
            if "[DERIVED]" in pm["name"] or pm["name"].endswith("hatch pattern"):
                continue                       # derived areas and hatch pattern lines are not source positions
            for h in pm["handles"]:
                if h in wanted:
                    for kind, rings in pm["geometries"]:
                        if not all(_valid_lonlat(x, y) for ring in rings for x, y in ring):
                            invalid[h].add(f.name)     # refused whole: a dropped vertex would renumber the rest
                            continue
                        key = (kind, tuple((round(x, 9), round(y, 9)) for x, y in _vertices(kind, rings)))
                        geoms[h].setdefault(key, {"kind": kind, "vertices": _vertices(kind, rings),
                                                  "all_vertices": _all_vertices(kind, rings), "files": set()})["files"].add(f.name)
    printed_unique = list({(round(c["lat"], 8), round(c["lon"], 8)): c for c in printed}.values())

    results = []
    for p in points:
        ref = (p["lon"], p["lat"])
        row = dict(p, status="", output_lon=None, output_lat=None, error_east_m=None, error_north_m=None, error_m=None,
                   match=None, independence="")
        same = [c for c in printed_unique if GEOD.inv(p["lon"], p["lat"], c["lon"], c["lat"])[2] <= printed_same_m]
        row["independence"] = (f"NOT independent: equals the coordinate printed for {same[0]['name']} (used by the calibration)"
                               if same else "at a calibration control" if p["at_control"] else
                               "away from calibration controls" if p["at_control"] is False else "relation to controls not stated")
        cands = list(geoms.get(p["handle"], {}).values())
        if p["handle"] in invalid:
            row["status"] = ("not scored: the export holds a geometry with non-finite or out-of-range coordinates "
                             f"for this handle ({', '.join(sorted(invalid[p['handle']]))})")
        elif not cands:
            row["status"] = "not in output"
        elif p["vertex"] is not None:
            lines = [c for c in cands if c["kind"] != "Point"]
            if not lines:
                row["status"] = "a vertex was given, but this handle is exported only as a point"
            elif len(lines) > 1:
                row["status"] = f"ambiguous identity: {len(lines)} line/polygon geometries carry this handle"
            elif p["vertex"] > len(lines[0]["vertices"]):
                row["status"] = f"vertex {p['vertex']} not found: the geometry has {len(lines[0]['vertices'])} vertices"
            else:
                row.update(status="scored", match=f"vertex {p['vertex']}", out=lines[0]["vertices"][p["vertex"] - 1])
        else:
            pts = [c for c in cands if c["kind"] == "Point"]
            if len(cands) == 1 and len(pts) == 1:
                row.update(status="scored", match="point", out=pts[0]["vertices"][0])
            else:
                verts = list({(round(x, 9), round(y, 9)): (x, y) for c in cands for x, y in c["all_vertices"]}.values())
                ds = sorted((GEOD.inv(ref[0], ref[1], v[0], v[1])[2], v) for v in verts)
                if not ds:
                    row["status"] = "no vertices in the output geometry"
                elif len(ds) > 1 and ds[1][0] <= 2 * ds[0][0]:
                    row["status"] = (f"ambiguous vertex: nearest {ds[0][0]:.2f} m, next {ds[1][0]:.2f} m — "
                                     "give the vertex number")
                else:
                    row.update(status="scored", match=f"nearest vertex (next {ds[1][0]:.1f} m)" if len(ds) > 1 else "only vertex",
                               out=ds[0][1])
        if row["status"] == "scored":
            out = row.pop("out")
            de, dn, d = _error(ref, out)
            if all(math.isfinite(v) for v in (de, dn, d)):
                row.update(output_lon=out[0], output_lat=out[1], error_east_m=de, error_north_m=dn, error_m=d)
            else:
                row["status"] = "not scored: the error could not be computed as a finite distance"
        if not row["method"] or not row["verified_by"]:
            row["independence"] = "unverified: method or verified_by missing"
        results.append(row)

    usable = [r for r in results if r["status"] == "scored" and not r["independence"].startswith(("NOT", "unverified"))]
    sites = _sites(usable)
    away = [s for s in sites if s["at_control"] is False]
    at = [s for s in sites if s["at_control"] is True]
    tol = None
    if tolerance_m is not None:
        if not (tolerance_approved_by or "").strip():
            tol = {"applied": False, "reason": "a tolerance is applied only when the reviewer who approved it is named"}
        else:
            within = [s for s in sites if s["error_m"] <= tolerance_m]
            tol = {"applied": True, "tolerance_m": tolerance_m, "approved_by": tolerance_approved_by.strip(),
                   "sites_within": len(within), "sites": len(sites),
                   "every_site_within": bool(sites) and len(within) == len(sites)}
    return {
        "status": ("no_independent_checkpoints" if not sites else
                   f"measured_on_{len(sites)}_independent_sites"),
        "observations_scored": len(usable), "sites": sites,
        "checkpoints_csv": str(checkpoints_csv), "checkpoints_encoding": encoding,
        "outputs": file_hashes, "input": _run_manifest(Path(outputs[0])) if Path(outputs[0]).is_dir() else {},
        "rows": len(rows), "rejected_rows": rejected,
        "printed_coordinates_found": len(printed_unique),
        "statistics_all_independent": _horizontal_stats(sites),
        "statistics_away_from_controls": _horizontal_stats(away),
        "statistics_at_controls": _horizontal_stats(at),
        "tolerance": tol, "points": results,
        "reference_precision_m_max": max((r["precision_m"] for r in usable if r["precision_m"] is not None), default=None),
        "scope": "Horizontal position of the delivered export at independently surveyed points. Not classification, "
                 "not completeness, not IBM approval. Agreement with coordinates printed on the drawing is not "
                 "accuracy and is excluded.",
    }


def _sites(observations):
    """Group scored observations into physical sites: the same delivered position (the same object vertex, under
    one handle or several), or surveyed positions closer than SAME_SITE_M. A site counts once in every statistic;
    its error is the mean of its observations' errors. Each observation is marked with its site, and repeats name
    the first observation of the site."""
    parent = list(range(len(observations)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(observations):
        for j in range(i):
            b = observations[j]
            same_out = (round(a["output_lon"], 9), round(a["output_lat"], 9)) == (round(b["output_lon"], 9), round(b["output_lat"], 9))
            if same_out or GEOD.inv(a["lon"], a["lat"], b["lon"], b["lat"])[2] < SAME_SITE_M:
                parent[find(i)] = find(j)
    groups = collections.OrderedDict()
    for i, o in enumerate(observations):
        groups.setdefault(find(i), []).append(o)
    sites = []
    for k, members in enumerate(groups.values(), 1):
        sid = f"site {k}"
        for n, o in enumerate(members):
            o["site"] = sid
            o["repeat_of"] = members[0]["point_id"] if n else None
        de = sum(o["error_east_m"] for o in members) / len(members)
        dn = sum(o["error_north_m"] for o in members) / len(members)
        flags = {o["at_control"] for o in members}
        spread = max((GEOD.inv(a["lon"], a["lat"], b["lon"], b["lat"])[2] for a in members for b in members), default=0.0)
        sites.append({"site": sid, "point_id": " + ".join(o["point_id"] for o in members),
                      "observations": len(members), "handles": sorted({o["handle"] for o in members}),
                      "error_east_m": de, "error_north_m": dn, "error_m": math.hypot(de, dn),
                      "survey_spread_m": spread,
                      "at_control": True if True in flags else False if flags == {False} else None})
    return sites


def _horizontal_stats(sites):
    n = len(sites)
    if not n:
        return {"sites": 0, "observations": 0}
    e = [r["error_east_m"] for r in sites]
    nn = [r["error_north_m"] for r in sites]
    d = [r["error_m"] for r in sites]
    rx, ry = math.sqrt(sum(x * x for x in e) / n), math.sqrt(sum(y * y for y in nn) / n)
    out = {"sites": n, "observations": sum(s["observations"] for s in sites),
           "rmse_m": math.sqrt(sum(x * x for x in d) / n), "rmse_east_m": rx, "rmse_north_m": ry,
           "mean_east_m": sum(e) / n, "mean_north_m": sum(nn) / n, "median_m": statistics.median(d),
           "max_m": max(d), "worst_site": sites[d.index(max(d))]["point_id"]}
    if n < NSSDA_MIN_POINTS:
        out["nssda_95_m"] = None
        out["nssda_note"] = (f"not computed: NSSDA needs at least {NSSDA_MIN_POINTS} independent sites ({n} here; "
                             "repeated observations of one site count once)")
    elif min(rx, ry) / max(rx, ry, 1e-12) < 0.6:
        out["nssda_95_m"] = None
        out["nssda_note"] = "not computed: east and north RMSE differ too much (ratio below 0.6) for the NSSDA formula"
    else:
        out["nssda_95_m"] = 2.4477 * 0.5 * (rx + ry)
        out["nssda_note"] = "FGDC NSSDA horizontal accuracy at 95 % confidence"
    return out


# ------------------------------------------------------------------ reports
def _est(percent, interval):
    if percent is None:
        return "—"
    return f"{percent} ({interval[0]}–{interval[1]})" if interval else f"{percent} (interval withheld)"


def class_markdown(r):
    L = ["# Classification accuracy against independent reference labels", "",
         f"Population: **{r['population']}** — {r['population_meaning']}. Other populations are measured separately.", "",
         f"Status: **{r['status']}** — {r['scored']} of {r['sampled']} sampled objects scored "
         f"({r['reference_unsure']} marked UNSURE by the reviewer, {r['unlabelled_or_unsigned']} without a label or signature).", ""]
    if not r["scored"]:
        L += ["No signed reference labels yet, so **classification accuracy is not measured**. Coverage (how many "
              "objects received a category) is not accuracy.", ""]
    else:
        if r["accuracy_percent"] is not None:
            lo, hi = r["accuracy_interval_percent"]
            L += [f"* Accuracy, weighted to the export: **{r['accuracy_percent']} %** (95 % interval {lo}–{hi} %, "
                  f"{r['accuracy_interval_method']}); every sampled object of every category has a signed label."]
        else:
            blo, bhi = r["accuracy_bounds_percent"]
            plo, phi = r["accuracy_bounds_without_sampling_error_percent"]
            alo, ahi = r["accuracy_on_answered_interval_percent"]
            share = (round(100 * r["population_covered_by_labels"] / r["population_objects"], 1)
                     if r["population_objects"] else 0)
            L += [f"* Accuracy over the whole export: **not measured** — {r['accuracy_not_measured_reason']}.",
                  f"* Bounds over the whole export, each unanswered object counted wrong, then right where it could "
                  f"be: {plo}–{phi} % (with sampling error, 95 %: {blo}–{bhi} %).",
                  f"* Conditional on answered objects only: {r['accuracy_on_answered_percent']} % (95 % interval "
                  f"{alo}–{ahi} %). This assumes the answered objects represent their categories. Categories with "
                  f"an answer hold {r['population_covered_by_labels']} of {r['population_objects']} objects ({share} %); "
                  f"{r['scored']} of {r['sampled']} sampled objects are answered.",
                  "* Every figure below is on answered objects only."]
        L += [f"* Precision among objects the tool assigned: {r['precision_among_assigned_percent']} %; "
              f"abstentions (UNRESOLVED): {r['abstention_percent']} %.",
              f"* Reviewers: {', '.join(r['verifiers'])}. Predictions: {r['predictions']['source']}.", "",
              "| Category | Tool said (samples) | Correct | Precision % (95 % interval) | Reference (samples) | Recall % (95 % interval) |",
              "|---|---|---|---|---|---|"]
        for c, v in r["per_category"].items():
            L.append(f"| {c}{' ⚠ few' if v['few_samples'] else ''} | {v['predicted_samples']} | {v['correct']} | "
                     f"{_est(v['precision_percent'], v['precision_interval_percent'])} | {v['reference_samples']} | "
                     f"{_est(v['recall_percent'], v['recall_interval_percent'])} |")
        L += ["", "| Tool confidence | Samples | Accuracy % (95 % interval) |", "|---|---|---|"]
        L += [f"| {k} | {v['samples']} | {_est(v['accuracy_percent'], v['accuracy_interval_percent'])} |"
              for k, v in r["by_confidence"].items()]
        L += ["", f"Intervals: {r['interval_method']}."]
        gaps = {h: v for h, v in r.get("per_stratum", {}).items()
                if v["population"] and (v["scored"] < v["sampled"] or not v["sampled"])}
        if gaps:
            L += ["", "Unanswered, by the tool's category at sampling:", "",
                  "| Category | Objects | Sampled | Answered | UNSURE | Unlabelled or unsigned |", "|---|---|---|---|---|---|"]
            L += [f"| {h} | {v['population']} | {v['sampled']} | {v['scored']} | {v['reference_unsure']} | "
                  f"{v['unlabelled_or_unsigned']} |" for h, v in gaps.items()]
        if r["strata_without_labels"]:
            L += ["", "Categories with no scored sample (not covered by the estimate): " + ", ".join(r["strata_without_labels"])]
    L += ["", r["holdout_note"], "", r["scope"], ""]
    return "\n".join(L)


def coord_markdown(r):
    L = ["# Coordinate accuracy against independent checkpoints", "", f"Status: **{r['status']}**", "",
         f"Checkpoint rows: {r['rows']} ({len(r['rejected_rows'])} rejected). Coordinates printed on the drawing found "
         f"in the export: {r['printed_coordinates_found']}.", ""]
    s = r["statistics_all_independent"]
    if not s["sites"]:
        L += ["No independent checkpoint could be scored, so **geographic accuracy is not measured**. Control "
              "residuals and leave-one-out checks on the printed coordinates show agreement with the drawing, not "
              "accuracy on the ground.", ""]
    else:
        L.append(f"{r['observations_scored']} scored observation(s) at {s['sites']} distinct site(s). Observations "
                 f"of the same delivered position, or surveyed within {SAME_SITE_M} m of each other, are one site; a "
                 "site counts once, with the mean of its observations' errors.")
        L.append("")
        for title, k in (("All independent sites", "statistics_all_independent"),
                         ("Away from calibration controls", "statistics_away_from_controls"),
                         ("At calibration controls", "statistics_at_controls")):
            v = r[k]
            if not v["sites"]:
                continue
            L.append(f"* {title}: {v['sites']} site(s), {v['observations']} observation(s); RMSE {v['rmse_m']:.3f} m (E {v['rmse_east_m']:.3f}, "
                     f"N {v['rmse_north_m']:.3f}); bias E {v['mean_east_m']:+.3f} m, N {v['mean_north_m']:+.3f} m; "
                     f"max {v['max_m']:.3f} m ({v['worst_site']}); NSSDA 95 %: "
                     + (f"{v['nssda_95_m']:.3f} m" if v["nssda_95_m"] is not None else v["nssda_note"]))
        t = r["tolerance"]
        if t:
            L.append("* Tolerance: " + (f"{t['tolerance_m']} m approved by {t['approved_by']}: {t['sites_within']} of "
                                        f"{t['sites']} sites within" if t["applied"] else t["reason"]))
        L.append("")
    L += ["| Point | Handle | Match | Status | Independence | Site | Error E / N / horizontal (m) |",
          "|---|---|---|---|---|---|---|"]
    for p in r["points"]:
        err = (f"{p['error_east_m']:+.3f} / {p['error_north_m']:+.3f} / {p['error_m']:.3f}"
               if p["error_m"] is not None else "—")
        site = (p.get("site") or "—") + (f" (repeat of {p['repeat_of']})" if p.get("repeat_of") else "")
        L.append(f"| {p['point_id']} | {p['handle']} | {p['match'] or '—'} | {p['status']} | {p['independence']} | "
                 f"{site} | {err} |")
    for x in r["rejected_rows"]:
        L.append(f"| {x['point_id'] or '(row ' + str(x['row']) + ')'} | — | — | rejected: {x['reason']} | — | — | — |")
    L += ["", r["scope"], ""]
    return "\n".join(L)


def _write_report(result, out, markdown):
    if not out:
        print(json.dumps({k: v for k, v in result.items() if k not in ("results", "points")}, indent=1, default=str,
                         allow_nan=False))
        return
    out = Path(out)
    for p in (out.with_suffix(".json"), out.with_suffix(".md")):
        if p.exists():
            raise ValueError(f"{p} exists; choose a new report name.")
    text = json.dumps(result, ensure_ascii=False, indent=1, default=str, allow_nan=False)   # standard JSON only
    md = markdown(result)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(text, encoding="utf-8")
    out.with_suffix(".md").write_text(md, encoding="utf-8")
    print(f"{result['status']}: wrote {out.with_suffix('.md')} and {out.with_suffix('.json')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("class-sample", help="blind stratified sample of exported objects for reference labelling")
    a.add_argument("source", help="engine job output folder, traceability.csv, or a legacy .kml/.kmz")
    a.add_argument("output", help="new sample name (.json); .labels.csv and .INSTRUCTIONS.txt are written beside it")
    a.add_argument("--total", type=int, default=150)
    a.add_argument("--min-per-category", type=int, default=3)
    a.add_argument("--seed", type=int, default=17)
    a.add_argument("--population", choices=sorted(POPULATIONS), default="exported",
                   help="exported: objects delivered in the export (default); not-exported: objects left out on purpose")
    b = sub.add_parser("class-score", help="score the tool's categories against signed reference labels")
    b.add_argument("sample", help="the sample manifest (.json)")
    b.add_argument("--labels", help="filled labels CSV (default: the one beside the manifest)")
    b.add_argument("--predictions", help="newer output of the same drawing to score instead of the sampled one")
    b.add_argument("--out", help="report name (.md and .json are written)")
    c = sub.add_parser("coord-template", help="write an empty independent-checkpoint CSV with instructions")
    c.add_argument("path")
    d = sub.add_parser("coord-score", help="score the delivered KMZ/KML against independent checkpoints")
    d.add_argument("outputs", nargs="+", help="engine job output folder, or KMZ/KML files")
    d.add_argument("--checkpoints", required=True)
    d.add_argument("--tolerance-m", type=float)
    d.add_argument("--tolerance-approved-by")
    d.add_argument("--out", help="report name (.md and .json are written)")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "class-sample":
            m = create_class_sample(args.source, args.output, total=args.total,
                                    min_per_category=args.min_per_category, seed=args.seed,
                                    population=args.population)
            out = Path(args.output).with_suffix(".json")
            print(f"{len(m['samples'])} objects from {m['frame']['rows']} ({m['population']}) in {len(m['strata'])} categories.\n"
                  f"  give the reviewer: {out.with_name(m['labels_csv'])} and {out.with_name(m['instructions_txt'])}\n"
                  f"  keep private:      {out}")
        elif args.cmd == "class-score":
            _write_report(score_classification(args.sample, labels_path=args.labels, predictions=args.predictions),
                          args.out, class_markdown)
        elif args.cmd == "coord-template":
            print(f"wrote {write_checkpoint_template(args.path)}")
        else:
            _write_report(score_coordinates(args.outputs, args.checkpoints, tolerance_m=args.tolerance_m,
                                            tolerance_approved_by=args.tolerance_approved_by),
                          args.out, coord_markdown)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
