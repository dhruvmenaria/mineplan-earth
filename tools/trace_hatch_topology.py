"""Trace a hatch's boundary topology through every conversion stage, one record per stage.

    python tools/trace_hatch_topology.py DRAWING.dxf HANDLE [HANDLE ...] --out DIR [--analyse [--kmz PLATE.kmz ...]]
                                         [--mapping MAP.json] [--sample-dxf]

Written for the Mitra validation of 7 December 2026 (handles 1142A and 13CA7): a written polygon's holes differ from
the reference extraction by fractions of a square centimetre in hatches whose boundary paths are invalid. Whether those
openings are islands drawn in CAD or artefacts of the repair, curve sampling or rounding cannot be told from the
repaired polygons, so this records each step separately and changes nothing:

  paths     the raw boundary paths: polyline or edge path, flags, vertex / edge counts, bulges and curve edges,
            plus the hatch's island rule (hatch style), elevation and extrusion
  sampling  every path flattened at the export tolerance (coarse) and at the reference tolerance (fine), exactly as the
            engine does, with its validity and the reason when invalid
  repair    what Polygon(path).buffer(0) and the 0.5 mm grid make of each path: parts and holes
  nesting   how hatch_polygon nests the repaired paths into parts and holes (which path became an island of which)
  compare   coarse against fine: parts and holes paired one for one, with distances
  --analyse the classified item, the placemarks the writer makes from it, those placemarks after output rounding, read
            back into drawing coordinates and compared with the fine reference; with --kmz (one or more written plate
            KMZ files), the round-trip check's own findings for the handle, in the KMZ that holds it

Coordinates in the JSON are relative to the lower-left corner of each hatch, so the record does not reveal where the
drawing is. --sample-dxf writes a small DXF holding only the traced hatches, moved to the origin, as a reproducible case.
The drawing is only read. Nothing here changes conversion.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ezdxf  # noqa: E402
import shapely  # noqa: E402
from ezdxf import path as ezpath  # noqa: E402
from shapely import set_precision  # noqa: E402
from shapely.geometry import LineString, Polygon  # noqa: E402
from shapely.validation import explain_validity  # noqa: E402

from ibm_engine import checks  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.util import (HATCH_GRID, _flat_adaptive, close_join_slivers, entity_geoms, hatch_boundary_path,  # noqa: E402
                              hatch_polygon, polygons_of, safe_union)

GRID = 0.0005            # util.hatch_polygon
MIN_AREA = 1e-6          # util.hatch_polygon, drawing units²
FLAGS = {1: "external", 2: "polyline", 4: "derived", 8: "textbox", 16: "outermost", 32: "not closed",
         64: "self-intersecting", 128: "text island", 256: "duplicate"}
STYLES = {0: "normal (odd parity: islands alternate)", 1: "outer (only the outermost islands)", 2: "ignore (islands ignored)"}


def fine_params(params=DEFAULT):
    """checks._fine_extractor's tolerances: the round trip's independent reference reading."""
    return dataclasses.replace(params, curve_sagitta_m=0.002, curve_max_segment_m=1e9, roundtrip_area_pct=0.002)


class Frame:
    """Drawing units -> metres, relative to the hatch's lower-left corner (no absolute positions in the record)."""

    def __init__(self, x0, y0, unit_to_m):
        self.x0, self.y0, self.k = x0, y0, unit_to_m

    def pt(self, x, y):
        return [round((x - self.x0) * self.k, 6), round((y - self.y0) * self.k, 6)]

    def m(self, v):
        return round(v * self.k, 6)

    def m2(self, v):
        return round(v * self.k * self.k, 9)


def _where(reason, f):
    m = re.search(r"\[([-\d.eE+]+)\s+([-\d.eE+]+)\]", reason or "")
    return f.pt(float(m.group(1)), float(m.group(2))) if m else None


def raw_paths(e, f):
    out = []
    for i, bp in enumerate(e.paths):
        flags = int(getattr(bp, "path_type_flags", 0))
        rec = {"path": i, "kind": type(bp).__name__, "flags": flags,
               "flag_names": [n for b, n in FLAGS.items() if flags & b]}
        if hasattr(bp, "vertices"):
            v = list(bp.vertices)
            rec.update(vertices=len(v), closed=bool(getattr(bp, "is_closed", True)),
                       bulges=sum(1 for p in v if len(p) > 2 and abs(p[2]) > 1e-12))
        else:
            kinds = [type(x).__name__ for x in bp.edges]
            rec.update(edges=len(kinds), edge_kinds={k: kinds.count(k) for k in sorted(set(kinds))})
            gaps = []
            for a, b in zip(bp.edges, bp.edges[1:] + bp.edges[:1]):
                try:
                    pa, pb = a.end_point, b.start_point
                    gaps.append(math.dist((pa[0], pa[1]), (pb[0], pb[1])))
                except Exception:
                    pass
            rec["largest_edge_gap_m"] = f.m(max(gaps)) if gaps else None
        out.append(rec)
    return out


def sample(e, params, u, as_drawn=False, trimmed=None):
    """Each path flattened exactly as util.entity_geoms does for a HATCH: [(path index, ring or None, error)].
    as_drawn: every edge as stored, without the engine's trimming of spline edges that run past their loop's corners.
    trimmed collects (path, edge, overshoot) of the trimmed edges."""
    dist = params.curve_sagitta_m * u
    rel = params.roundtrip_area_pct / 100 / 2
    out = []
    for i, bp in enumerate(e.paths):
        try:
            if as_drawn:
                hp = ezpath.from_hatch_boundary_path(bp, ocs=e.ocs(), elevation=e.dxf.elevation.z)
            else:
                hp = hatch_boundary_path(bp, e, params.vertex_dedup_m * u, trimmed, i)
            pts = _flat_adaptive(hp, dist, True, rel)
            if len(pts) < 3:
                out.append((i, None, "fewer than 3 positions"))
                continue
            if math.dist(pts[0], pts[-1]) > 1e-6:
                pts = pts + [pts[0]]
            out.append((i, pts, None))
        except Exception as exc:
            out.append((i, None, f"{type(exc).__name__}: {exc}"))
    return out


def shape_record(g, f):
    parts = polygons_of(g)
    return {"type": g.geom_type if g is not None else None, "parts": len(parts),
            "area_m2": f.m2(sum(p.area for p in parts)),
            "holes": [hole_record(r, f) for p in parts for r in p.interiors]}


def hole_record(ring, f):
    h = Polygon(ring)
    c = h.centroid
    return {"area_m2": f.m2(h.area), "perimeter_m": f.m(h.length),
            "width_m": f.m(2 * h.area / h.length) if h.length else 0.0, "at": f.pt(c.x, c.y), "vertices": len(ring.coords)}


def ring_record(i, pts, err, f):
    if pts is None:
        return {"path": i, "error": err}
    poly = Polygon(pts) if len(pts) >= 4 else None
    signed = 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:]))
    rec = {"path": i, "positions": len(pts), "signed_area_m2": f.m2(signed), "orientation": "ccw" if signed > 0 else "cw",
           "closure_gap_m": f.m(math.dist(pts[0], pts[-1]))}
    if poly is None:
        rec["valid"] = False
        rec["why"] = "fewer than 4 positions"
        return rec
    rec["valid"] = bool(poly.is_valid)
    if not poly.is_valid:
        why = explain_validity(poly)
        rec["why"] = re.sub(r"\[.*\]", "", why).strip()
        rec["at"] = _where(why, f)
    repaired = poly.buffer(0)
    rec["repair_buffer0"] = shape_record(repaired, f)
    gridded = set_precision(repaired, GRID)
    rec["repair_grid"] = shape_record(gridded, f)
    # the 0.5 mm grid can cut a path's region where it is narrower than the grid (a neck, or a place where the path
    # touches itself): the pieces it leaves are listed, smallest first
    split = len(polygons_of(gridded)) - len(polygons_of(repaired))
    rec["grid_split_pieces"] = max(split, 0)
    if split > 0:
        rec["grid_piece_areas_m2"] = sorted(f.m2(q.area) for q in polygons_of(gridded))[:20]
    rec["repair_area_change_m2"] = f.m2(gridded.area - abs(signed))
    # hatch_polygon keeps a repaired path only when its area is strictly above MIN_AREA (drawing units²): the exact
    # value is kept, so a path sitting on the threshold can be seen
    rec["grid_area_units2"] = repr(float(gridded.area))
    rec["dropped_as_too_small"] = bool(gridded.area <= MIN_AREA)
    return rec


def relations(rings, f, near):
    """Pairs of paths whose boundaries cross, touch or come within `near` drawing units of each other."""
    out = []
    lines = [(i, LineString(p)) for i, p, _ in rings if p is not None and len(p) >= 2]
    for a in range(len(lines)):
        for b in range(a + 1, len(lines)):
            (i, la), (j, lb) = lines[a], lines[b]
            d = la.distance(lb)
            if d > near:
                continue
            inter = la.intersection(lb)
            out.append({"paths": [i, j], "distance_m": f.m(d), "cross": bool(la.crosses(lb)),
                        "shared": inter.geom_type if not inter.is_empty else None,
                        "shared_length_m": f.m(inter.length) if not inter.is_empty else 0.0})
    return out


def nesting(rings, f, close=True):
    """util.hatch_polygon, step by step: which repaired path started a part and which was cut out of which.
    close=False: the parts joined as before 10 December 2026, without closing the slivers the join creates."""
    polys = []
    for i, p, _ in rings:
        if p is None or len(p) < 4:
            continue
        g = set_precision(Polygon(p).buffer(0), GRID)
        if g.area > MIN_AREA:
            polys.append((i, g))
    order = sorted(polys, key=lambda t: -t[1].area)
    res, owner, steps = [], [], []
    for i, p in order:
        for k, q in enumerate(res):
            if q.contains(p.representative_point()):
                res[k] = q.difference(p)
                steps.append({"path": i, "action": f"cut out of the part started by path {owner[k]}"})
                break
        else:
            res.append(p)
            owner.append(i)
            steps.append({"path": i, "action": "started a part"})
    if not res:
        return steps, None
    joined = safe_union(res)
    if len(res) > 1 and close:
        before = sum(len(q.interiors) for q in polygons_of(joined))
        joined, n, area = close_join_slivers(joined, res, HATCH_GRID)
        steps.append({"path": None, "action": f"parts joined: {before} hole(s); {n} sliver(s) narrower than the grid closed "
                                               f"(area {f.m2(area)} m²), left where the parts meet and in no part"})
    return steps, joined


def path_regions(rings):
    """[(path index, its repaired region on the grid)] as hatch_polygon makes them, for attributing holes."""
    out = []
    for i, p, _ in rings:
        if p is not None and len(p) >= 4:
            g = set_precision(Polygon(p).buffer(0), GRID)
            if g.area > MIN_AREA:
                out.append((i, g))
    return out


def parts_record(g, f, regions=None):
    """Parts and holes. With regions, each hole names the path(s) whose region holds it: a hole is a path cut out of a
    part, so a hole attributed to an invalid path, or one of several small holes from one path, points at the repair."""
    out = []
    for p in polygons_of(g):
        holes = []
        for r in p.interiors:
            h = hole_record(r, f)
            if regions is not None:
                pt = Polygon(r).representative_point()
                inside = sorted((q.area, i) for i, q in regions if q.buffer(GRID).contains(pt))
                h["inside_paths"] = sorted(i for _, i in inside)
                h["from_path"] = inside[0][1] if inside else None      # the innermost path holding it was cut out
            holes.append(h)
        out.append({"area_m2": f.m2(p.area), "valid": bool(p.is_valid), "outline_vertices": len(p.exterior.coords),
                    "holes": holes})
    return out


def compare(coarse, fine, tol, f):
    """Coarse against fine: parts paired one for one by outline (within tol), then their holes."""
    from ibm_engine.matching import pair_shapes
    a, b = polygons_of(coarse), polygons_of(fine)
    pairs, extra, missing = pair_shapes(a, b, tol, checks.hausdorff) if a and b else ([], len(a), len(b))
    rows = []
    for i, j, d in pairs:
        m, ad, mv, worst = checks.hole_differences(a[i], b[j], tol)
        rows.append({"coarse_part": i, "fine_part": j, "outline_m": f.m(d), "holes_coarse": len(a[i].interiors),
                     "holes_fine": len(b[j].interiors), "holes_missing": m, "holes_added": ad, "holes_moved": mv,
                     "worst_hole_m": f.m(worst)})
    return {"parts_coarse": len(a), "parts_fine": len(b), "parts_only_coarse": extra, "parts_only_fine": missing,
            "pairs": rows}


def trace_entity(e, unit_to_m=1.0, params=DEFAULT):
    """The location-free record of one HATCH entity (paths, sampling, repair, nesting, coarse/fine comparison)."""
    u = 1.0 / unit_to_m
    x0, y0 = math.inf, math.inf
    stages, trims, drawn = {}, {}, {}
    for name, p in (("coarse", params), ("fine", fine_params(params))):
        trims[name] = []
        stages[name] = sample(e, p, u, trimmed=trims[name])
        drawn[name] = sample(e, p, u, as_drawn=True)
        for _, pts, _ in stages[name]:
            for x, y in pts or []:
                x0, y0 = min(x0, x), min(y0, y)
    f = Frame(0.0 if x0 == math.inf else x0, 0.0 if y0 == math.inf else y0, unit_to_m)
    rec = {"handle": e.dxf.handle, "layer": e.dxf.layer, "pattern": e.dxf.pattern_name, "solid": bool(e.dxf.solid_fill),
           "hatch_style": int(e.dxf.get("hatch_style", 0)), "island_rule": STYLES.get(int(e.dxf.get("hatch_style", 0)), "?"),
           "engine_island_rule": "containment only: each path is cut out of the largest part holding a point of it; "
                                 "a path inside a cut-out starts a new part (the hatch style is not read)",
           "elevation": list(e.dxf.elevation), "extrusion": list(e.dxf.extrusion), "paths": raw_paths(e, f)}
    results = {}
    for name, p in (("coarse", params), ("fine", fine_params(params))):
        rings = stages[name]
        engine = entity_geoms(e, p, u)
        engine_rings = engine[0][1]["rings"] if engine else []
        steps, nested = nesting(rings, f)
        real = hatch_polygon([pts for _, pts, _ in rings if pts is not None])
        same = (real is None and nested is None) or (real is not None and nested is not None
                                                     and real.symmetric_difference(nested).area <= 1e-12)
        results[name] = real
        d_steps, d_joined = nesting(drawn[name], f, close=False)
        rec[name] = {"tolerance_m": p.curve_sagitta_m,
                     "matches_engine_extraction": engine_rings == [pts for _, pts, _ in rings if pts is not None],
                     "trimmed_spline_edges": [{"path": i, "edge": j, "beyond_corner_m": f.m(o)} for i, j, o in trims[name]],
                     "as_drawn": {"rings": [ring_record(i, pts, err, f) for i, pts, err in drawn[name]],
                                  "nesting": d_steps, "parts": parts_record(d_joined, f, path_regions(drawn[name]))},
                     "rings": [ring_record(i, pts, err, f) for i, pts, err in rings],
                     "touching_paths": relations(rings, f, 0.001 * u),
                     "nesting": steps, "matches_hatch_polygon": bool(same),
                     "parts": parts_record(real, f, path_regions(rings)),
                     "parts_under_0_01_m2": sum(1 for q in polygons_of(real) if q.area * unit_to_m ** 2 < 0.01)}
    rec["coarse_vs_fine"] = compare(results["coarse"], results["fine"], params.roundtrip_hausdorff_m * u, f)
    return rec, f


def written_stage(D, C, pk, it, f, params):
    """The placemarks the writer makes from the classified item, after output rounding, read back into drawing
    coordinates (as the round trip reads the KMZ) and compared with the fine reference."""
    from ibm_engine.features import Builder
    from ibm_engine.kml import KMLWriter, parse_coords
    W = KMLWriter(D, params)
    B = Builder(D, C, params)
    hp = it.get("hpoly")
    from ibm_engine.kml import _dedup_consecutive
    merge = params.vertex_dedup_m * D.unit_to_m_inv
    out = {"plate": pk, "feature": it.get("feat"), "degenerate_parts": it.get("degenerate_parts", 0),
           "classified_parts": parts_record(hp, f) if hp is not None else [], "placemarks": [],
           "vertex_merge_m": params.vertex_dedup_m}
    for part, prec in zip(polygons_of(hp), out["classified_parts"]):        # parts_record lists polygons_of in order
        for rec, r in zip(prec["holes"], part.interiors):
            rec["positions_after_vertex_merge"] = len(_dedup_consecutive(list(r.coords), merge))
            rec["left_out_by_writer"] = rec["positions_after_vertex_merge"] < 4
    fine = hatch_polygon(it["fine"]["geoms"][0][1]["rings"]) if it.get("fine") else None
    if fine is None and it.get("e") is not None:
        g = entity_geoms(it["e"], fine_params(params), D.unit_to_m_inv)
        fine = hatch_polygon(g[0][1]["rings"]) if g else None
    tol = params.roundtrip_hausdorff_m * D.unit_to_m_inv
    for pm in B.item_pms(pk, it, "trace"):
        if pm["geom"][0] != "Polygon":
            continue
        before, invalid_before, merged_before = W.stats["precision_rewritten"], len(W.source_invalid), len(W.holes_merged)
        xml, _area = W.geom_xml(pm)
        rows = []
        for poly in re.findall(r"<Polygon>.*?</Polygon>", xml, flags=re.S):
            rings = re.findall(r"<coordinates>(.*?)</coordinates>", poly, flags=re.S)
            back = [[D.from_utm(pk, D.to_utm.transform(lon, lat)) for lon, lat in parse_coords(r)] for r in rings]
            w = Polygon(back[0], back[1:])
            row = {"valid": bool(w.is_valid), "holes": [hole_record(r, f) for r in w.interiors]}
            if fine is not None:
                best = min(polygons_of(fine), key=lambda q: checks.hausdorff(w, q))
                m, a, mv, worst = checks.hole_differences(w, best, tol)
                row.update(outline_vs_fine_m=f.m(checks.hausdorff(w, best)), holes_fine=len(best.interiors),
                           holes_missing=m, holes_added=a, holes_moved=mv, worst_hole_m=f.m(worst))
            rows.append(row)
        out["placemarks"].append({"rewritten_on_output_grid": W.stats["precision_rewritten"] > before,
                                  "invalid_in_drawing": len(W.source_invalid) > invalid_before,
                                  "holes_left_out_by_vertex_merge": sum(x[2] for x in W.holes_merged[merged_before:]),
                                  "written_parts": rows})
    return out


def sample_dxf(doc, entities, path):
    """A new DXF holding only these hatches, each moved by whole drawing units towards the origin.

    The move is a whole number of units on purpose: the engine snaps every repaired path to a 0.0005-unit grid, so a
    move that is not a multiple of it changes the grid phase and can change the result. The Mitra sample of 10
    December 2026, moved by its exact lower-left corner, no longer showed its holes; moved by whole metres it shows the
    same results as the original positions."""
    from ezdxf.math import Matrix44
    new = ezdxf.new(doc.dxfversion)
    new.header["$INSUNITS"] = doc.header.get("$INSUNITS", 0)
    msp = new.modelspace()
    for e, f in entities:
        c = e.copy()
        c.transform(Matrix44.translate(-math.floor(f.x0), -math.floor(f.y0), 0))
        c.dxf.layer = "0"
        msp.add_entity(c)
    new.saveas(path)


def kmz_files(args):
    """KMZ paths from files, folders (searched below) and patterns: Windows shells pass a pattern on unexpanded."""
    import glob
    out = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            out += sorted(p.rglob("*.kmz"))
        elif any(c in a for c in "*?["):
            out += sorted(Path(x) for x in glob.glob(a, recursive=True))
        else:
            out.append(p)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("drawing", type=Path)
    ap.add_argument("handles", nargs="+")
    ap.add_argument("--out", type=Path, required=True, help="new folder for hatch_topology.json (and the sample DXF)")
    ap.add_argument("--analyse", action="store_true", help="also run the engine's analysis: classified item, writer, rounding")
    ap.add_argument("--kmz", nargs="+", default=[],
                    help="with --analyse: written plate KMZ files, folders holding them, or patterns such as out\\*.kmz; "
                         "the plate KMZ holding each handle is checked")
    ap.add_argument("--mapping", type=Path)
    ap.add_argument("--unit-to-m", type=float, default=None, help="metres per drawing unit without --analyse (default 1)")
    ap.add_argument("--sample-dxf", action="store_true", help="write the traced hatches, moved to the origin, to a small DXF")
    a = ap.parse_args(argv)
    a.kmz = kmz_files(a.kmz)
    if a.out.resolve() == a.drawing.resolve().parent:
        ap.error("--out must not be the drawing's own folder")
    a.out.mkdir(parents=True, exist_ok=True)
    D = C = None
    if a.analyse:
        from ibm_engine.pipeline import analyse
        mapping = json.loads(a.mapping.read_text(encoding="utf-8")) if a.mapping else None
        D, C = analyse(str(a.drawing), mapping, log=lambda s: None)
        doc = D.doc
        unit_to_m = D.unit_to_m
    else:
        doc = ezdxf.readfile(str(a.drawing))
        unit_to_m = a.unit_to_m or 1.0
    db = doc.entitydb
    records, traced = [], []
    for h in a.handles:
        e = db.get(h.upper())
        if e is None or e.dxftype() != "HATCH":
            records.append({"handle": h, "error": "no HATCH with this handle in the drawing"})
            continue
        rec, f = trace_entity(e, unit_to_m)
        traced.append((e, f))
        if D is not None:
            found = [(pk, it) for pk in C.items for it in C.items[pk] if it["h"] == e.dxf.handle]
            if found:
                pk, it = found[0]
                rec["written"] = written_stage(D, C, pk, it, f, D.params)
                if a.kmz:
                    from ibm_engine.kml import kmz_contains
                    needle = f"DXF handle {e.dxf.handle},"           # item descriptions: "DXF handle H, TYPE, layer ..."
                    held = [k for k in a.kmz if kmz_contains(str(k), [needle])[needle]]
                    held.sort(key=lambda k: not k.stem.endswith(pk))  # the plate's own KMZ, not a combined one
                    if held:
                        res = checks.roundtrip(D, C, str(held[0]), pk, D.params)
                        rec["roundtrip_kmz"] = held[0].name
                        rec["roundtrip_findings"] = [w for hh, _n, w in res["fails"] if hh == e.dxf.handle]
                    else:
                        rec["roundtrip_findings"] = "the handle is in none of the given KMZ files"
            else:
                rec["written"] = {"error": "not a map item of any plate"}
        records.append(rec)
    result = {"drawing": a.drawing.name, "unit_to_m": unit_to_m, "engine_params": {"curve_sagitta_m": DEFAULT.curve_sagitta_m,
              "fine_curve_sagitta_m": fine_params().curve_sagitta_m, "output_decimals": DEFAULT.output_decimals,
              "roundtrip_hausdorff_m": DEFAULT.roundtrip_hausdorff_m}, "hatches": records}
    (a.out / "hatch_topology.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    if a.sample_dxf and traced:
        sample_dxf(doc, traced, a.out / "hatch_topology_sample.dxf")
    for r in records:
        if "error" in r:
            print(r["handle"], r["error"])
            continue
        cf = r["coarse_vs_fine"]
        invalid = sorted({x["path"] for s in ("coarse", "fine") for x in r[s]["rings"] if x.get("valid") is False})
        print(f'{r["handle"]}: {len(r["paths"])} path(s), invalid {invalid or "none"}, parts coarse/fine '
              f'{cf["parts_coarse"]}/{cf["parts_fine"]}, holes coarse/fine '
              f'{sum(len(p["holes"]) for p in r["coarse"]["parts"])}/{sum(len(p["holes"]) for p in r["fine"]["parts"])}')
    print("written", a.out / "hatch_topology.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
