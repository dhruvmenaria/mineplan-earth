"""Geometry for every DXF entity, with an honest status.

Primitive paths, hatches and points are read by util.entity_geoms (true curves, adaptive flattening,
hatch pattern lines). Everything else — blocks (INSERT, with composed transforms, ByBlock styles,
XCLIP and attributes), dimensions, leaders, multilines, faces, meshes, images — goes through the app's
existing DXFExtractor (vendor/cad_to_gis.py), so there is one block/face reader in the project.

status:  ok           geometry found (every child of a block converted)
         partial      some children converted, some could not be read (listed) — tool problem
         partial_unsupported / partial_policy
                      some children converted, the others are unsupported types / omitted by the
                      profile policy (RAY, XLINE: infinite construction lines) — listed, never silent
         policy       the entity itself is omitted by the profile policy (RAY, XLINE)
         zero         the source entity really has no extent (all vertices coincide, empty block,
                      hatch without a boundary) — a drafting defect
         unsupported  the converter has no safe representation for this type (tool limitation)
         error        reading failed (tool problem; message kept)
"""
from __future__ import annotations

import math
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon

from .util import LINEAR_TYPES, entity_geoms, polygons_of

NATIVE = set(LINEAR_TYPES) | {"HATCH", "POINT"}


def _is_mesh_polyline(e):
    return e.dxftype() == "POLYLINE" and (getattr(e, "is_poly_face_mesh", False) or getattr(e, "is_polygon_mesh", False))


def _degenerate(e):
    """True when every defining point of a path entity coincides (a real zero-length entity)."""
    t = e.dxftype()
    try:
        if t == "LINE":
            return math.dist((e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)) < 1e-9
        if t == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
        elif t == "POLYLINE":
            pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
        elif t == "SPLINE":
            pts = [(p[0], p[1]) for p in (list(e.control_points) or list(e.fit_points))]
        elif t in ("CIRCLE", "ARC"):
            return e.dxf.radius <= 1e-12
        elif t == "ELLIPSE":
            return math.hypot(e.dxf.major_axis.x, e.dxf.major_axis.y) <= 1e-12
        else:
            return False
        return len(pts) < 2 or max(math.dist(pts[0], q) for q in pts) < 1e-9
    except Exception:
        return False


class Extractor:
    def __init__(self, doc, path, params, u=1.0, omit_types=("RAY", "XLINE")):
        self.omit_types = tuple(omit_types)
        self.doc = doc
        self.path = str(path)
        self.params = params
        self.u = u
        self._ex = None

    def _vendor(self):
        if self._ex is None:
            from vendor import cad_to_gis as cad
            self.cad = cad
            job = cad.ConversionJob(input_paths=(self.path,), output_directory=str(Path(self.path).parent), source_crs=None, target_crs=None,
                                    include_z=False, curve_tolerance=self.params.curve_sagitta_m * self.u)
            self.report = cad.QualityReport(job)
            self._ex = cad.DXFExtractor(job, self.report, cad.CancellationToken(), lambda *a: None, lambda *a: None)
            self._ex.doc = self.doc
            self._ex.source = Path(self.path)
            self._ex.source_id = "ibm_engine"
            # record every unsupported / failed child with its identity (the vendor logs only the first few)
            self._events = []
            ex, events = self._ex, self._events
            orig_unsup, orig_fail = ex._unsupported, ex._report_entity_failure

            def unsupported(entity, entity_type, _o=orig_unsup):
                events.append(("unsupported", ex._handle(entity), entity_type, ""))
                _o(entity, entity_type)

            def failure(code, message, entity, _o=orig_fail):
                try:
                    t = ex._source_entity(entity).dxftype()
                except Exception:
                    t = "?"
                events.append(("failed", ex._handle(entity), t, message))
                _o(code, message, entity)
            ex._unsupported = unsupported
            ex._report_entity_failure = failure
        return self._ex

    def vendor_records(self, e):
        """-> (records, status, reason, missing). missing = every child the vendor could not convert:
        [(kind 'unsupported'|'failed'|'policy', handle, type, message)]. A block with some converted and some
        missing children is 'partial' — never 'ok'."""
        ex = self._vendor()
        n0, k0 = len(ex.records), len(self._events)
        try:
            ex._walk_entity(e, self.cad._WalkContext(), 0)
        except Exception as exc:          # the walker reports its own failures; this is a last guard
            return [], "error", f"{type(exc).__name__}: {exc}", [("failed", e.dxf.handle, e.dxftype(), str(exc))]
        recs = ex.records[n0:]
        del ex.records[n0:]
        events = self._events[k0:]
        del self._events[k0:]
        omit = {t.upper() for t in self.omit_types}
        missing = [("policy" if (k == "unsupported" and t.upper() in omit) else k, h, t, m) for k, h, t, m in events]
        failed = [x for x in missing if x[0] == "failed"]
        unsup = [x for x in missing if x[0] == "unsupported"]
        policy = [x for x in missing if x[0] == "policy"]

        def describe(lst):
            c = {}
            for _, h, t, _ in lst:
                c.setdefault(t, []).append(h or "?")
            return ", ".join(f"{t} ×{len(hs)} ({', '.join(hs[:4])}{' …' if len(hs) > 4 else ''})" for t, hs in sorted(c.items()))
        parts = []
        if failed:
            parts.append("could not read " + describe(failed) + (": " + failed[0][3][:160] if failed[0][3] else ""))
        if unsup:
            parts.append("unsupported " + describe(unsup))
        if policy:
            parts.append("omitted by profile policy (infinite construction lines) " + describe(policy))
        reason = "; ".join(parts)
        if failed:
            return recs, ("partial" if recs else "error"), reason, missing
        if not recs and unsup:
            return [], "unsupported", reason or f"{e.dxftype()} has no safe GIS representation in this converter", missing
        if not recs and policy:
            return [], "policy", reason, missing
        if not recs:
            return [], "zero", "no drawable geometry (empty block / empty entity)", missing
        if unsup or policy:
            return recs, "partial_unsupported" if unsup else "partial_policy", reason, missing
        return recs, "ok", "", missing

    def geometry(self, e):
        """-> dict(status, reason, geoms, children). geoms: [(kind, data)] as util.entity_geoms;
        children: per-part geometry with its own resolved style and lineage (non-native types)."""
        t = e.dxftype()
        if t in NATIVE and not _is_mesh_polyline(e):
            try:
                g = entity_geoms(e, self.params, self.u)
            except Exception as exc:
                return {"status": "error", "reason": f"{type(exc).__name__}: {exc}", "geoms": [], "children": [], "missing": []}
            if g:
                return {"status": "ok", "reason": "", "geoms": g, "children": [], "missing": []}
            if t == "HATCH" and not len(e.paths):
                return {"status": "zero", "reason": "hatch without any boundary path", "geoms": [], "children": [], "missing": []}
            if _degenerate(e):
                return {"status": "zero", "reason": "zero-length: every vertex is at the same point", "geoms": [], "children": [], "missing": []}
            if t == "POLYLINE" and e.get_mode() not in ("AcDb2dPolyline", "AcDb3dPolyline"):
                return {"status": "unsupported", "reason": f"POLYLINE mode {e.get_mode()}", "geoms": [], "children": [], "missing": []}
            return {"status": "error", "reason": "geometry could not be read (boundary/curve evaluation returned nothing)", "geoms": [], "children": [], "missing": []}
        if t in {x.upper() for x in self.omit_types}:
            return {"status": "policy", "reason": f"{t}: infinite construction line — omitted by profile policy (cannot be placed on a map)",
                    "geoms": [], "children": [], "missing": [("policy", e.dxf.handle, t, "")]}
        recs, status, reason, missing = self.vendor_records(e)
        children, geoms = [], []
        for r in recs:
            g = r["geometry"]
            rgb = None
            hx = r.get("color_hex")
            if hx:
                rgb = (int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16))
            base = {"aci": r.get("effective_color_aci"), "rgb": rgb, "lt": r.get("linetype") or "", "handle": r.get("entity_handle"),
                    "type": r.get("geometry_entity_type") or r.get("entity_type"), "block_path": r.get("block_path"),
                    "layer": r.get("cad_layer")}
            if r.get("text_value") is not None and g.geom_type == "Point":
                children.append(dict(base, kind="text", pts=[(g.x, g.y)], text=r["text_value"]))
                continue
            for part in (getattr(g, "geoms", None) or [g]):
                if part.is_empty:
                    continue
                if part.geom_type == "Point":
                    children.append(dict(base, kind="point", pts=[(part.x, part.y)]))
                    geoms.append(("point", [(part.x, part.y)]))
                elif part.geom_type == "LineString":
                    pts = [tuple(c[:2]) for c in part.coords]
                    closed = len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1e-9
                    children.append(dict(base, kind="ring" if closed else "line", pts=pts))
                    geoms.append(("ring" if closed else "line", pts))
                elif part.geom_type == "Polygon":
                    for q in polygons_of(part):
                        ext = [tuple(c[:2]) for c in q.exterior.coords]
                        holes = [[tuple(c[:2]) for c in h.coords] for h in q.interiors]
                        children.append(dict(base, kind="poly", pts=ext, holes=holes))
                        geoms.append(("ring", ext))
        return {"status": status, "reason": reason, "geoms": geoms, "children": children, "missing": missing}


def shape_of(geoms, children=()):
    parts = []
    for k, g in geoms:
        if k in ("line", "ring") and len(g) >= 2:
            parts.append(LineString(g))
        elif k == "point":
            parts.append(Point(g[0]))
        elif k == "hatch":
            for r in g["rings"]:
                if len(r) >= 4:
                    parts.append(Polygon(r))
    for c in children:
        if c["kind"] == "text":
            parts.append(Point(c["pts"][0]))
    return parts
