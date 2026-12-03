"""Whole-drawing decisions for a grouped export, taken before any part is converted.

A grouped export converts one large DXF as separate parts (core + bulk contour
parts). Several decisions of a normal export look across the whole drawing:

- the crop of an Environment plate (its largest closed study outline);
- the sheet-furniture mask (title, legend and certification blocks);
- exact duplicates, the largest frame outline, base-map features shared by
  every plate, and the shared outer outline kept once under Environment Plan;
- classification evidence: a level label is a contour label because a contour
  passes beside it; a label, pit, lease outline or repeated copy in one part
  may explain an object in another; a plate's extent sets a size limit.

Taking those decisions part by part changed the output (validation report of
3 December 2026, F2: six Environment Plan contours clipped differently, an
extra outline, 174 contour labels read as spot levels). This module takes them
once, over every part, with bounded memory: one part's records at a time are in
memory, plus compact keys and the small evidence sets. Each part is then
converted with the same decisions (plan_sheets.align_records ``scope``,
semantic_layers.classify_records ``context_records``/``plan_bounds``).

What it cannot freeze is reported, not hidden: evidence records from other
parts carry the reading their own part gave them from layer, text, block or
legend; a classification that depends on another part's *later* spatial
reading, or on shade counts across parts, is listed for review.
"""
from __future__ import annotations

import copy
import json
import math
import pickle
import re
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

import plan_sheets
import semantic_layers

NUMERIC_LABEL = re.compile(r"\d{2,4}(?:\s+\d+)?")
SECTION_LABEL = re.compile(r"[A-Z](?:['′’])?")
PRIMARY_METHODS = {"matched_survey_boundary", "detected_sheet_frame", "environment_boundary_geometry",
                   "map_annotation", "text_keyword", "cad_layer", "named_block_or_attribute",
                   "plan_legend_style", "legend_style", "dominant_contour_legend_style"}


def _dump(path, value):
    with open(path, "wb") as stream:
        pickle.dump(value, stream, protocol=pickle.HIGHEST_PROTOCOL)


def _load(path):
    with open(path, "rb") as stream:
        return pickle.load(stream)


def _is_text(record):
    return str(record.get("entity_type") or "").upper() in semantic_layers.TEXT_TYPES


def _extract(options, part, token):
    """One part's records, read exactly as converter.convert() reads them, and its extraction errors."""
    import converter

    part_options = replace(options, input_path=str(part))
    job = converter.cad.validate_job(converter.job_for(part_options, export=True), for_writing=False)
    quality = converter.cad.QualityReport(job)
    records = converter.cad.DXFExtractor(job, quality, token, lambda *_: None, lambda _: None).extract_all()
    # convert() treats a failed hatch fill as a warning, every other failure as an error.
    errors = sum(issue.severity == "error" and not (issue.code == "entity_conversion_failed"
                                                    and issue.entity_type == "HATCH")
                 for issue in quality.issues)
    return records, errors


def classification_inputs(options):
    """The frozen legend reading, in the form classify_records takes (as converter.convert builds it)."""
    hints = {(family, color, linetype): category
             for family, color, linetype, category in options.semantic_style_hints}
    plan_hints = {(plan_id, (family, color, linetype)): category
                  for plan_id, family, color, linetype, category in options.semantic_plan_style_hints}
    dominant = {(family, color, linetype): category
                for family, color, linetype, category in options.semantic_dominant_style_hints}
    legend = json.loads(options.source_legend_json) if options.source_legend_json else None
    return dict(style_hints=hints, plan_style_hints=plan_hints, dominant_style_hints=dominant,
                allowed_categories=set(options.semantic_categories), legend_report=legend)


def _repeat_key(record):
    """semantic_layers' 'repeated aligned geometry' identity (0.25-unit canonical geometry + text)."""
    from shapely import force_2d, normalize, set_precision

    geometry = record.get("geometry")
    if geometry is None or geometry.is_empty:
        return None
    try:
        canonical = normalize(set_precision(force_2d(geometry), 0.25))
    except Exception:  # noqa: BLE001 - classify_records suppresses the same failure
        return None
    return plan_sheets.key_digest((geometry.geom_type, semantic_layers._normalise(record.get("text_value")),
                                   canonical.wkb))


def _label_reach(record):
    """How far a level or section label in this part looks for a contour or line (classify_records' limits)."""
    if not _is_text(record):
        return None
    text = str(record.get("text_value") or "").strip()
    normal = semantic_layers._normalise(record.get("text_value"))
    height = float(record.get("text_height") or 1.0)
    if NUMERIC_LABEL.fullmatch(normal) or SECTION_LABEL.fullmatch(text):
        return max(4.0, height * 4.0)
    return None


class _Row:
    """One aligned record that the cross-plate steps may look at (kept small: one per contour in a big drawing)."""
    __slots__ = ("part", "local", "plan", "dedupe", "frame", "shared", "outline", "area", "hatch", "line",
                 "becomes_shared", "appended")

    def __init__(self, **values):
        self.becomes_shared = self.appended = False
        for key, value in values.items():
            setattr(self, key, value)

    def moved_to(self, plan):
        row = _Row(**{key: getattr(self, key) for key in self.__slots__})
        row.plan, row.appended = plan, True
        return row


class _Seen:
    """Which parts a key occurs in, remembering only the first part unless it occurs in more than one."""

    def __init__(self):
        self.first, self.more = {}, defaultdict(set)

    def add(self, key, part):
        first = self.first.setdefault(key, part)
        if first != part:
            self.more[key].update((first, part))

    def across_parts(self):
        return self.more


class WholeDrawing:
    """Decisions over every part of one grouped export, and the evidence each part needs from the others."""

    def __init__(self, options, detection, parts, directory, *, cancel=None, progress=lambda *_: None,
                 convert_parts=None):
        self.detection = detection
        self.parts = [Path(part) for part in parts]
        self.directory = Path(directory)
        self.token = cancel
        self.progress = progress
        # Parts that will be converted (a government package converts the core only); the others are evidence.
        self.convert_parts = set(range(len(self.parts))) if convert_parts is None else set(convert_parts)
        self.keep_raw = False
        self._select(options)
        self.report = {"policy": __doc__.strip().splitlines()[0]}

    def _select(self, options):
        self.options = options
        # Without selected plates nothing is aligned: only the classification evidence applies.
        self.plans = [] if options.plan_ids is None else [
            p for p in self.detection["plans"] if p["id"] in {str(v) for v in options.plan_ids}]
        self.plan_order = {str(p["id"]): number for number, p in enumerate(self.plans)}
        self.environment = next((p for p in self.plans if plan_sheets.is_environment_plan(p)), None)

    def selection(self, options, label):
        """The same surveyed drawing for another selection of its plates (one government package file).

        Crops and sheet-furniture masks are per plate and are reused; duplicates, shared features, the outer
        outline and the evidence depend on which plates are converted together and are decided again."""
        view = copy.copy(self)
        view._select(options)
        view.keep_raw = True
        view.directory = self.directory / label
        view.directory.mkdir()
        titles = {p["title"] for p in view.plans}
        view.report = {"policy": self.report["policy"],
                       "crops": {t: c for t, c in self.report.get("crops", {}).items() if t in titles},
                       "sheet_furniture_texts": self.report.get("sheet_furniture_texts", 0)}
        return view

    def _check(self):
        if self.token:
            self.token.check()

    def _step(self, fraction, text):
        self.progress(fraction, text)

    # -- pass 1: raw records -> crops and furniture masks -------------------------------
    def survey(self):
        from shapely.geometry import Polygon, box

        best, furniture = {}, []
        self.raw = []
        self.extraction_errors = []
        self.any_layer_zero = False
        for number, part in enumerate(self.parts):
            self._check()
            self._step(0.02 + 0.06 * number / len(self.parts), f"Reading grouped part {number + 1} for whole-drawing decisions")
            records, errors = _extract(self.options, part, self.token)
            self.extraction_errors.append(errors)
            for plan in self.plans:
                for area, geometry, handle in plan_sheets.study_outline_candidates(records, plan):
                    if plan["id"] not in best or area > best[plan["id"]][0]:     # first of equals, as max() keeps
                        best[plan["id"]] = (area, geometry, handle, number)
            furniture.extend({"entity_handle": r.get("entity_handle"), "text_value": r.get("text_value"),
                              "geometry": r.get("geometry")}
                             for r in records if plan_sheets._is_sheet_furniture_text(r.get("text_value")))
            if not self.plans:
                self.any_layer_zero |= any(str(r.get("cad_layer") or "0").split(" / ")[-1] == "0" for r in records)
            path = self.directory / f"part-{number}.raw.pickle"
            _dump(path, records)
            self.raw.append(path)
            del records
        self.crops, self.furniture = {}, {}
        crop_report = {}
        for plan in self.plans:
            study = [best[plan["id"]][:3]] if plan["id"] in best else []
            crop = plan_sheets.plan_crop(plan, study, self.options.plan_margin)
            self.crops[plan["id"]] = crop
            self.furniture[plan["id"]] = plan_sheets._sheet_furniture_mask(
                furniture, Polygon(plan["boundary"]), crop, box)
            if plan["id"] in best:
                _, _, handle, number = best[plan["id"]]
                crop_report[plan["title"]] = {"basis": "largest closed study outline over the whole drawing",
                                              "handle": handle, "part": self._part_name(number)}
            else:
                crop_report[plan["title"]] = {"basis": "lease outline"}
        self.report["crops"] = crop_report
        self.report["sheet_furniture_texts"] = len(furniture)

    def _part_name(self, number):
        return "CORE" if number == 0 else f"BULK-{number:04d}"

    # -- pass 2: aligned records -> duplicates, frames, shared features, outer outline ---
    def decide(self):
        self.dedupe_owner, self.frame_largest, self.shared_owner, self.outer = {}, {}, {}, None
        if not self.plans:
            self.aligned = self.raw
            return
        scope = {"crops": self.crops, "furniture": self.furniture, "collect": True}
        dedupe_parts = _Seen() if len(self.parts) > 2 else None   # one bulk part cannot share a duplicate
        frame_largest = {}
        rows = []                        # one per aligned record that later steps may look at
        self.aligned = []
        any_layer_zero = False
        aligned_total = 0
        for number, raw in enumerate(self.raw):
            self._check()
            self._step(0.08 + 0.06 * number / len(self.raw), f"Aligning grouped part {number + 1} for whole-drawing decisions")
            aligned = plan_sheets.align_records(
                _load(raw), self.detection, self.options.plan_ids, margin=self.options.plan_margin,
                cancel=self.token, include_plan_boundary=not self.options.exclude_plan_boundary,
                include_sheet_frame=not self.options.exclude_sheet_frame, scope=dict(scope, part=number))
            if not self.keep_raw:
                raw.unlink()
            aligned_total += len(aligned)
            for local, record in enumerate(aligned):
                if dedupe_parts is not None and "_dedupe_key" in record and number:
                    dedupe_parts.add(record["_dedupe_key"], number)    # the layer is in the key: core vs bulk never meet
                if "_frame_area" in record:
                    frame_largest[record["plan_id"]] = max(frame_largest.get(record["plan_id"], 0.0),
                                                           record["_frame_area"])
                any_layer_zero |= str(record.get("cad_layer") or "0").split(" / ")[-1] == "0"
                if "_shared_key" in record or "_outline_key" in record:
                    geometry = record["geometry"]
                    xmin, ymin, xmax, ymax = geometry.bounds
                    rows.append(_Row(part=number, local=local, plan=str(record["plan_id"]),
                                     dedupe=record.get("_dedupe_key"), frame=record.get("_frame_area"),
                                     shared=record.get("_shared_key"), outline=record.get("_outline_key"),
                                     area=max(0.0, (xmax - xmin) * (ymax - ymin)),
                                     hatch=str(record.get("entity_type", "")).upper() == "HATCH",
                                     line=geometry.geom_type == "LineString"))
            path = self.directory / f"part-{number}.aligned.pickle"
            _dump(path, aligned)
            self.aligned.append(path)
            del aligned
        if not aligned_total:
            raise ValueError("No geometry was found inside the selected plan map areas.")
        self.any_layer_zero = any_layer_zero
        self.dedupe_owner = {} if dedupe_parts is None else {
            key: min(parts) for key, parts in dedupe_parts.across_parts().items()}
        del dedupe_parts
        include_frames = not self.options.exclude_sheet_frame
        self.frame_largest = {} if include_frames else frame_largest

        def kept(row):
            owner = self.dedupe_owner.get(row.dedupe)
            if owner is not None and owner != row.part:
                return False
            largest = self.frame_largest.get(row.plan)
            return not (row.frame is not None and largest is not None and row.frame >= largest * 0.98)

        rows = [row for row in rows if kept(row)]
        order = lambda row: (self.plan_order.get(row.plan, len(self.plans)), row.part, row.local)  # noqa: E731
        # Shared base-map features: copies on every selected plate, kept once (the first plate's copy).
        self.shared_owner = {}
        if len(self.plans) >= 2:
            groups = defaultdict(list)
            for row in rows:
                if row.shared is not None:
                    groups[row.shared].append(row)
            everyone = {str(p["id"]) for p in self.plans}
            for key, members in groups.items():
                if {row.plan for row in members} == everyone:
                    first = min(members, key=order)
                    self.shared_owner[key] = first.part
                    first.becomes_shared = True
            del groups
        # The shared outer outline, among the records left after the shared base map was merged.
        self.outer = None
        if self.environment is not None:
            environment_id = str(self.environment["id"])
            groups = defaultdict(list)
            for row in rows:
                if row.outline is None:
                    continue
                if row.shared in self.shared_owner:
                    if not row.becomes_shared:
                        continue
                    row = row.moved_to("shared-base-map")
                groups[row.outline].append(row)
            minimum_plans = max(2, math.ceil(len(self.plans) * 0.8)) if len(self.plans) >= 2 else 1
            position = lambda row: (row.appended, *order(row))  # noqa: E731
            candidates = []
            for key, members in groups.items():
                plan_ids = {row.plan for row in members}
                if len(self.plans) == 1:
                    if len(members) < 2:
                        continue
                elif len(plan_ids) < minimum_plans:
                    continue
                first = min(members, key=position)
                candidates.append((first.area, len(plan_ids), position(first), key, members))
            if candidates:
                top = max((area, count) for area, count, *_ in candidates)
                _, _, _, key, members = min((c for c in candidates if (c[0], c[1]) == top), key=lambda c: c[2])
                kept_row = min(members, key=lambda row: ((row.plan != environment_id, row.hatch, not row.line),
                                                         position(row)))
                self.outer = {"signature": key, "owner": kept_row.part}
        self.report["duplicates_across_parts"] = len(self.dedupe_owner)
        self.report["frame_outlines_largest"] = {k: round(v, 3) for k, v in self.frame_largest.items()}
        self.report["shared_base_map_features"] = len(self.shared_owner)
        self.report["shared_outer_outline"] = (None if self.outer is None
                                               else {"kept_in": self._part_name(self.outer["owner"])})

    def alignment_scope(self, number):
        return {"crops": self.crops, "furniture": self.furniture, "part": number,
                "dedupe_owner": self.dedupe_owner, "frame_largest": self.frame_largest,
                "shared_owner": self.shared_owner, "outer": self.outer}

    def _final(self, number, aligned):
        """A part's aligned records with the whole-drawing decisions applied (what align_records returns for it)."""
        if not self.plans:
            return aligned
        scope = self.alignment_scope(number)
        kept = []
        for record in aligned:
            owner = self.dedupe_owner.get(record.get("_dedupe_key"))
            if owner is not None and owner != number:
                continue
            largest = self.frame_largest.get(record["plan_id"])
            if "_frame_area" in record and largest is not None and record["_frame_area"] >= largest * 0.98:
                continue
            kept.append({k: v for k, v in record.items() if not k.startswith("_")})
        kept = plan_sheets._consolidate_shared_features(kept, self.plans, scope)
        return plan_sheets._place_shared_outer_boundary_with_environment(kept, self.plans, scope)

    # -- pass 3: first reading of every record, evidence each part needs -----------------
    def gather_evidence(self):
        from shapely import STRtree

        inputs = classification_inputs(self.options)
        bounds = {}
        repeat_parts = _Seen()
        reach = {}                              # part -> [(plan title, geometry, reach)]
        needs = {}
        unclassified_in_bulk = Counter()
        self.final = []
        self.final_counts = []
        for number, path in enumerate(self.aligned):
            self._check()
            self._step(0.14 + 0.04 * number / len(self.aligned), f"Reading grouped part {number + 1} as evidence")
            final = self._final(number, _load(path))
            if not (self.keep_raw and path in self.raw):
                path.unlink()
            self.final_counts.append(len(final))
            primary, _ = semantic_layers.classify_records(final, primary_only=True, **inputs)
            for record, read in zip(final, primary):
                record["_frozen_primary"] = tuple(read[key] for key in semantic_layers.PRIMARY_KEYS)
                geometry = record.get("geometry")
                if geometry is not None and not geometry.is_empty:
                    title = str(record.get("plan_title") or "Plan")
                    b = geometry.bounds
                    old = bounds.get(title)
                    bounds[title] = b if old is None else (min(old[0], b[0]), min(old[1], b[1]),
                                                          max(old[2], b[2]), max(old[3], b[3]))
                key = _repeat_key(record)
                if key is not None:
                    record["_repeat_key"] = key
                    repeat_parts.add(key, number)
                distance = _label_reach(record)
                if distance is not None and geometry is not None and not geometry.is_empty:
                    reach.setdefault(number, []).append((str(record.get("plan_title") or "Plan"), geometry, distance))
            # A part needs evidence from the others if any of its records can still change after this first
            # reading: an unread object, or a single-letter label (section labels are paired across objects).
            open_records = sum(read["semantic_category"] == "UNCLASSIFIED - REVIEW" for read in primary)
            letters = sum(_is_text(r) and bool(SECTION_LABEL.fullmatch(str(r.get("text_value") or "").strip()))
                          for r in final)
            needs[number] = bool(open_records or letters)
            if number and open_records:
                unclassified_in_bulk[self._part_name(number)] = open_records
            out = self.directory / f"part-{number}.final.pickle"
            _dump(out, final)
            self.final.append(out)
            del final, primary
        self.plan_bounds = bounds
        cross_repeats = repeat_parts.across_parts()
        del repeat_parts
        targets = [number for number, needed in needs.items() if needed and number in self.convert_parts]
        trees = {}
        for number in targets:
            items = reach.get(number, [])
            if items:
                # A little wider than the classifier's limit: extra evidence is harmless, missing evidence is not.
                trees[number] = (STRtree([geometry.buffer(distance * 1.05 + 1.0) for _, geometry, distance in items]),
                                 [title for title, _, _ in items])
        context = {number: [] for number in targets}
        reasons = {number: Counter() for number in targets}
        for source, path in enumerate(self.final):
            self._check()
            if not any(target != source for target in targets):
                continue
            records = _load(path)
            for record in records:
                geometry = record.get("geometry")
                for target in targets:
                    if target == source:
                        continue
                    reason = None
                    if _is_text(record):
                        reason = "map text"
                    elif record["_frozen_primary"][0] == "EXIST. PIT" and geometry is not None \
                            and geometry.geom_type in {"Polygon", "MultiPolygon"}:
                        reason = "explicit pit outline"
                    elif record.get("detected_lease_boundary"):
                        reason = "lease outline"
                    elif record.get("_repeat_key") in cross_repeats and target in cross_repeats[record["_repeat_key"]]:
                        reason = "copy of this part's geometry on another plate"
                    elif target in trees and geometry is not None and not geometry.is_empty:
                        tree, titles = trees[target]
                        title = str(record.get("plan_title") or "Plan")
                        if any(titles[int(i)] == title for i in tree.query(geometry, predicate="intersects")):
                            reason = "beside a level or section label in this part"
                    if reason:
                        context[target].append(record)
                        reasons[target][reason] += 1
            del records
        self.context = {}
        for number, records in context.items():
            path = self.directory / f"part-{number}.context.pickle"
            _dump(path, records)
            self.context[number] = path
        self.report["evidence_from_other_parts"] = {
            self._part_name(number): dict(reasons[number]) for number in targets}
        self.report["parts_without_open_records"] = [self._part_name(n) for n, needed in needs.items() if not needed]
        self.report["review"] = [] if not unclassified_in_bulk else [
            f"{count} object(s) in {name} stayed unread after their layer, text, block and legend were checked. "
            "Evidence from other parts is supplied as each part first read it; if any of these objects depends on "
            "another part's later spatial reading or on contour-shade counts across parts, its grouped reading may "
            "differ from a normal export. Compare with a normal export where the drawing allows one."
            for name, count in sorted(unclassified_in_bulk.items())]
        for path in self.final:
            path.unlink()

    def empty_part(self, number):
        """Why a part has nothing to convert, or None: all its records lie outside the map areas or are kept by
        another part (a duplicate, a shared feature). A part whose extraction failed is never skipped."""
        if self.final_counts[number] or self.extraction_errors[number]:
            return None
        return ("no features left after the whole-drawing decisions: its objects lie outside the selected map areas, "
                "are sheet furniture, or are kept once by another part (duplicates, shared base-map features)")

    def conversion(self, number, classify):
        context = _load(self.context[number]) if number in self.context else ()
        for record in context:
            for key in ("_repeat_key",):
                record.pop(key, None)
        return {"alignment": self.alignment_scope(number), "context": context,
                "plan_bounds": self.plan_bounds, "classify": classify}
