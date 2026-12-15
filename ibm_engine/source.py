"""Steps 1-6: read + audit the DXF, find plates, cut map regions, read legends,
read pillar coordinates, georeference. Everything is detected from the drawing;
the optional mine mapping JSON can only override what was detected."""
from __future__ import annotations

import collections
import hashlib
import itertools
import math
import re
from pathlib import Path

import dxf_read
import ezdxf
import numpy as np
from ezdxf import bbox
from pyproj import Transformer
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from .params import DEFAULT
from .util import (ORDINAL, ROMAN_INV, fit_rigid, hkey, linetype_class, linetype_of, norm,
                   parse_coord_row, parse_latlon, parse_year_label, resolve_aci, rgb_of, rms, rot_deg, text_height, text_plain)


class EngineError(Exception):
    """A failure the user must act on. Message is plain language."""


class GeorefNeeded(EngineError):
    """Not enough recognisable pillar coordinates. Carries the drawing (`drawing`) so the caller can write
    GEOREFERENCE_HELP.md and a mapping file to fill in. A CRS is never chosen silently."""

    def __init__(self, msg, drawing):
        super().__init__(msg)
        self.drawing = drawing


class Cancelled(EngineError):
    """The user cancelled the run."""


_BB_CACHE = {}


# Title-block / certificate wording that may contain "PLAN" without being a plan title ("CERTIFIED THAT THIS PLAN IS
# CORRECT TO THE BEST OF MY KNOWLEDGE"). Such a text never names a plate; rules may override with plate_title_exclude_re.
TITLE_FURNITURE_RE = (r"\bCERTIFI|\bBEST\s+OF\s+(?:MY|OUR)\s+KNOWLEDGE|\bQUALIFIED\s+PERSON|\bSIGNATURE|"
                      r"\b(?:PREPARED|DRAWN|CHECKED|APPROVED|SUBMITTED|VERIFIED)\s+BY\b|\bDECLAR|\bHEREBY\b|\bUNDERTAK")


def _bb(e):
    """Bounding box of one entity (memoised per entity object — legends call this many times)."""
    k = id(e)
    hit = _BB_CACHE.get(k)
    if hit is not None and hit[0] is e:
        return hit[1]
    try:
        b = bbox.extents([e], fast=True)
        b = b if b.has_data else None
    except Exception:
        b = None
    _BB_CACHE[k] = (e, b)
    return b


def poly_points(e):
    t = e.dxftype()
    if t == "LWPOLYLINE":
        return [(p[0], p[1]) for p in e.get_points("xy")], bool(e.closed)
    if t == "POLYLINE" and e.get_mode() in ("AcDb2dPolyline", "AcDb3dPolyline"):
        return [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices], bool(e.is_closed)
    return None, False


def dedup_ring(pts, tol):
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > tol:
            out.append(p)
    gap = math.dist(out[0], out[-1]) if len(out) > 1 else 0.0
    if len(out) > 2 and gap <= max(tol * 10, 0.02):
        out = out[:-1]
    return out, gap


class Drawing:
    def __init__(self, path, rules, mapping=None, params=DEFAULT, log=print):
        self.path = str(path)
        self.rules = rules
        self.mapping = mapping or {}
        self.params = params
        self.log = log
        self.decisions = []     # auto-decision log: dict(flag, case, plate, handle, text)
        self.audit = {}
        self.plates = collections.OrderedDict()
        self.excluded = []      # (handle, type, reason)
        self.ledger = {}        # every modelspace handle -> disposition (guide 8.3 conservation law)
        self.skipped = collections.OrderedDict()   # plates taken out of the run, with the reason
        self.coord_log = []                         # every coordinate-like text seen and what happened to it
        self.geom_cache = {}
        self.extractor = None
        self.cancel_event = None                    # threading.Event-like; set() cancels at the next check
        self.cancel_cb = None                       # or a callable that raises when the user cancelled (GUI token.check)
        self.lease_report = {}
        self.labels, self.controls, self.control_conflicts = [], [], []
        # batched mode (large.py): plates processed in another batch — only their legend rows, map region,
        # lease, alignment and identity are present (no entities). Empty in the normal single-pass mode.
        self.context_plates = collections.OrderedDict()
        self.plate_order = None
        # framed sheets whose only text mentioning PLAN is title-block wording (sections, notes): listed, not plates
        self.non_plan_sheets = []

    def ref_plate(self):
        """The reference plate's dict, also when it is processed in another batch."""
        return self.plates.get(self.reference) or self.context_plates[self.reference]

    def legend_plates(self):
        """(key, plate) for every converted plate in drawing order — this batch's and the context plates —
        for questions that need every index (sibling swatches, display names)."""
        if not self.context_plates:
            return list(self.plates.items())
        order = self.plate_order or (list(self.plates) + list(self.context_plates))
        return [(k, self.plates.get(k) or self.context_plates[k]) for k in order if k in self.plates or k in self.context_plates]

    Cancelled = Cancelled

    def cancelled(self):
        return bool(self.cancel_event is not None and self.cancel_event.is_set())

    def check_cancel(self):
        if self.cancel_cb is not None:
            self.cancel_cb()
        if self.cancelled():
            raise Cancelled("Run cancelled by the user.")

    def plate_at(self, pt, keys=None):
        """Key of the plate whose frame contains pt (smallest frame first), or None."""
        q = Point(pt)
        hits = [k for k in (keys or list(self.plates)) if self.plates[k]["box"].contains(q)]
        return min(hits, key=lambda k: self.plates[k]["box"].area) if hits else None

    def geometry(self, e):
        """Geometry + status of one entity (cached): see extract.py."""
        h = e.dxf.handle
        g = self.geom_cache.get(h)
        if g is None:
            if self.extractor is None:
                from .extract import Extractor
                self.extractor = Extractor(self.doc, self.path, self.params, self.unit_to_m_inv,
                                           self.rules["structural"].get("omit_entity_types", ["RAY", "XLINE"]))
            g = self.extractor.geometry(e)
            self.geom_cache[h] = g
        return g

    def decide(self, case, plate, text, flag="🟡", handle=""):
        self.decisions.append({"flag": flag, "case": case, "plate": plate, "handle": handle, "text": text})

    # ================================================================== STEP 1 — READ + AUDIT
    def read(self, size_ok=False):
        _BB_CACHE.clear()
        p = Path(self.path)
        if not p.exists():
            raise EngineError(f"File not found: {p}")
        size_mb = p.stat().st_size / 2 ** 20
        if size_mb > self.params.max_file_mb and not size_ok:
            raise EngineError(f"File {size_mb:.0f} MB hai — single-pass mode ki limit {self.params.max_file_mb:.0f} MB hai (poori drawing memory mein "
                              f"load hoti hai). Batched mode use karein (automatic above {self.params.batched_above_mb:.0f} MB; CLI: --mode batched).")
        # A cancel is noticed while the file is hashed and read, not only after the read (dxf_read); it is re-raised
        # as itself, never taken for a damaged file and never followed by a recovery read.
        cancel = getattr(self, "cancel_cb", None)
        progress = lambda text: self.log("   " + text)  # noqa: E731 - long reads say how far they have got
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            head = fh.read(32)
            h.update(head)
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                if cancel:
                    cancel()
                h.update(chunk)
        self.sha256 = h.hexdigest()
        if head.startswith(b"AutoCAD Binary DXF"):
            raise EngineError("Ye file padhi nahi ja rahi (binary DXF). Apne IT/QP se ASCII DXF maangiye.")
        try:
            self.doc = dxf_read.readfile(self.path, cancel=cancel, progress=progress)
        except Exception as exc:  # corrupt / not DXF
            if dxf_read.is_cancel(exc):
                raise
            try:
                self.doc, auditor = dxf_read.recover_readfile(self.path, cancel=cancel, progress=progress)
                self.decide(22, "ALL", f"DXF needed recovery ({len(auditor.errors)} errors fixed by the reader) — compare with the DWG", "🟡")
            except Exception as again:
                if dxf_read.is_cancel(again):
                    raise
                raise EngineError(f"Ye file padhi nahi ja rahi. Apne IT/QP se ASCII DXF maangiye. ({exc})")
        self.msp = self.doc.modelspace()
        ents = sorted(self.msp, key=lambda e: hkey(e.dxf.handle))
        self.entities = ents
        cnt = collections.Counter((e.dxftype(), e.dxf.layer) for e in ents)
        layers = []
        for l in self.doc.layers:
            layers.append({"name": l.dxf.name, "aci": l.dxf.color, "true_color": l.dxf.get("true_color"),
                           "linetype": l.dxf.linetype, "on": l.is_on(), "frozen": l.is_frozen(),
                           "locked": l.is_locked()})
        nested = 0
        for blk in self.doc.blocks:
            if blk.name.startswith("*Model") or blk.name.startswith("*Paper"):
                continue
            nested += sum(1 for e in blk if e.dxftype() == "INSERT")
        bulge = any(abs(pt[4]) > 1e-12 for e in ents if e.dxftype() == "LWPOLYLINE" for pt in e.get_points())
        tcol = any(e.dxf.get("true_color") is not None for e in ents)
        proxies = sum(1 for e in ents if e.dxftype() in ("ACAD_PROXY_ENTITY",))
        self.audit = {
            "file": p.name, "sha256": self.sha256, "dxf_version": self.doc.dxfversion,
            "insunits": self.doc.header.get("$INSUNITS", 0),
            "entities": len(ents), "entity_types": dict(collections.Counter(e.dxftype() for e in ents)),
            "by_type_layer": {f"{t} | {l}": n for (t, l), n in sorted(cnt.items())},
            "layers": layers, "frozen_or_off_layers": [l["name"] for l in layers if l["frozen"] or not l["on"]],
            "blocks": sum(1 for b in self.doc.blocks if not b.name.startswith("*")),
            "nested_inserts_in_blocks": nested, "proxy_entities": proxies,
            "bulge_present": bulge, "true_colour_present": tcol,
        }
        if proxies:
            self.decide(17, "ALL", f"{proxies} proxy entities present — read what is readable; run EXPORTTOAUTOCAD on the DWG", "🟡")
        self.texts = [e for e in ents if e.dxftype() in ("MTEXT", "TEXT")]
        self._tinfo = {}
        for t in self.texts:
            try:
                s = text_plain(t)
            except Exception:
                s = ""
            self._tinfo[t.dxf.handle] = (s, (t.dxf.insert.x, t.dxf.insert.y), text_height(t))
        return self.audit

    def tstr(self, t):
        return self._tinfo[t.dxf.handle][0]

    def tpos(self, t):
        return self._tinfo[t.dxf.handle][1]

    def theight(self, t):
        return self._tinfo[t.dxf.handle][2]

    # ================================================================== STEP 2 — PLATES
    def find_plates(self):
        S = self.rules["structural"]
        fmin = float(S.get("frame_min_size", 300))
        rects = []
        for e in self.entities:
            if e.dxftype() not in ("LWPOLYLINE", "POLYLINE"):
                continue
            pts, closed = poly_points(e)
            if not pts:
                continue
            pts, gap = dedup_ring(pts, self.params.vertex_dedup_m)
            if len(pts) != 4 or not (closed or gap < 0.01):
                continue
            b = _bb(e)
            if b is None or b.size.x < fmin or b.size.y < fmin * 0.5:
                continue
            area = Polygon(pts).area
            if area < 0.95 * b.size.x * b.size.y:      # not a rectangle
                continue
            rects.append({"handle": e.dxf.handle, "box": box(b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y)})
        # plate frames are the rectangles that hold a plan title; a rectangle holding two or more such
        # frames is the sheet border (excluded); a titled rectangle inside another frame (title block,
        # inner double border) is not a plate of its own. No absolute size is used (units unknown here).
        title_rx0 = re.compile(S.get("plate_title_re", "PLAN"), re.I)
        furn_rx = re.compile(S.get("plate_title_exclude_re", TITLE_FURNITURE_RE), re.I)

        def plan_text(t):
            s = self.tstr(t)
            return bool(title_rx0.search(s)) and len(s) < 160 and not re.search(r"\bINDEX\b|LEGEND", s, re.I)
        tpts, furn_pts = [], []
        for t in self.texts:
            if plan_text(t):
                (furn_pts if furn_rx.search(self.tstr(t)) else tpts).append(Point(self.tpos(t)))
        titled = [r for r in rects if any(r["box"].contains(q) for q in tpts)]
        # a sheet border is recognised by the sheets inside it, whatever their title: a sections sheet "titled" only by
        # its certificate is still a sheet (counting only plan-titled sheets made the border around plate 4A and
        # sections sheet 4B of the 1.75 GB drawing a plate frame, replacing 4A's own frame)
        sheet_like = [r for r in rects if any(r["box"].contains(q) for q in tpts) or any(r["box"].contains(q) for q in furn_pts)]
        frames = []
        for r in titled:
            inner = [q for q in sheet_like if q is not r and r["box"].contains(q["box"].centroid) and q["box"].area < r["box"].area * 0.8]
            outer_titles = sum(1 for q in inner if not any(o is not q and o is not r and o["box"].contains(q["box"]) and o in inner for o in inner))
            if outer_titles >= 2:
                self.excluded.append((r["handle"], "LWPOLYLINE", "outer sheet border around several plates"))
                continue
            frames.append(r)
        frames = [r for r in frames if not any(q is not r and q["box"].contains(r["box"]) and q["box"].area > r["box"].area * 1.0001 for q in frames)]
        self._find_non_plan_sheets(rects, titled, frames, furn_pts, furn_rx)
        self._guess_units(frames)
        title_rx = re.compile(S.get("plate_title_re", "PLAN"), re.I)
        plates = []
        if not frames:
            allb = bbox.extents(self.entities, fast=True)
            frames = [{"handle": "", "box": box(allb.extmin.x, allb.extmin.y, allb.extmax.x, allb.extmax.y)}]
            self.decide(23, "ALL", "No plate frames found — the whole model space is treated as one plate")
        for fr in frames:
            inside = [t for t in self.texts if fr["box"].contains(Point(self.tpos(t)))]
            cands = [t for t in inside if title_rx.search(self.tstr(t)) and len(self.tstr(t)) < 160
                     and not re.search(r"\bINDEX\b|LEGEND", self.tstr(t), re.I) and not furn_rx.search(self.tstr(t))]
            if not cands:
                continue
            tt = max(cands, key=lambda t: (self.theight(t), -hkey(t.dxf.handle)))
            full = self.tstr(tt)
            title = re.split(r"\s+(?:OF\s+)?(?:M\.?\s*L\.?|MINING\s+LEASE)\s*(?:NO|NUMBER)?\b", full, flags=re.I)[0]
            title = re.sub(r"\s*/\s*", " ", title)
            title = re.sub(r"\s+OF\s*$", "", title, flags=re.I).strip(" -/,.")
            pno = ""
            for t in inside:
                m = re.search(r"PLATE\s*NO\.?\s*[-:.]?\s*([0-9]+\s*[A-Z]?|[IVX]+)", self.tstr(t), re.I)
                if m:
                    pno = m.group(1).replace(" ", "")
                    break
            plates.append({"frame": fr["handle"], "box": fr["box"], "title": title, "title_full": full,
                           "title_handle": tt.dxf.handle, "plate_no": pno, "texts": inside})
        if not plates:
            raise EngineError("No plan plates found: no text containing 'PLAN' inside any frame.")
        # identity from title, never from numbering
        for p in plates:
            p.update(self._kind_of(p["title"]))
            p.setdefault("kind_basis", "title")
        # stable order: by frame position (left to right, top to bottom)
        plates.sort(key=lambda p: (round(-p["box"].bounds[3] / 1000), p["box"].bounds[0]))
        seen = collections.Counter()
        for p in plates:
            k = re.sub(r"[^A-Z0-9]+", "_", p["title"].upper()).strip("_") or "PLATE"
            seen[k] += 1
            p["key"] = k if seen[k] == 1 else f"{k}_{seen[k]}"
        self.plates = collections.OrderedDict((p["key"], p) for p in plates)
        self._apply_plate_overrides()
        for p in self.plates.values():
            if p["kind_basis"].startswith("title spelling"):
                self.decide(23, p["key"], f'Plate "{p["title"]}" read as an environment plan ({p["kind_basis"]}): map margin of '
                                          "the environment preset — check the map region in the pre-flight / QA report", "🟡",
                            p.get("title_handle", ""))
        if not self.plates:
            raise EngineError("Every plate was skipped by the mapping file.")
        return self.plates

    def _find_non_plan_sheets(self, rects, titled, frames, furn_pts, furn_rx):
        """Frame-sized rectangles that held a 'PLAN' text only in title-block wording (e.g. a sections sheet whose
        certificate says "THIS PLAN IS CORRECT"). They are not plan plates (no plan title, nothing to georeference)
        and are listed by their own title and plate number, never counted as a requested plate that failed."""
        cand = [r for r in rects if r not in titled and any(r["box"].contains(q) for q in furn_pts)
                and not any(f["box"].contains(r["box"].centroid) or r["box"].contains(f["box"].centroid) for f in frames)]
        cand = [r for r in cand if not any(q is not r and q["box"].contains(r["box"]) and q["box"].area > r["box"].area * 1.0001 for q in cand)]
        out = []
        for r in cand:
            inside = [t for t in self.texts if r["box"].contains(Point(self.tpos(t)))]
            furn = [t for t in inside if furn_rx.search(self.tstr(t))]
            names = [t for t in inside if not furn_rx.search(self.tstr(t)) and len(self.tstr(t)) < 160
                     and not re.match(r"\s*PLATE\s*NO", self.tstr(t), re.I)
                     and not re.match(self.rules["structural"].get("legend_heading_re"), self.tstr(t), re.I)]
            tt = max(names, key=lambda t: (self.theight(t), -hkey(t.dxf.handle))) if names else None
            title = re.sub(r"\s*/\s*", " ", self.tstr(tt)).strip(" -/,.") if tt is not None else "(untitled sheet)"
            title = re.split(r"\s+(?:OF\s+)?(?:M\.?\s*L\.?|MINING\s+LEASE)\s*(?:NO|NUMBER)?\b", title, flags=re.I)[0].strip(" -/,.")
            pno = ""
            for t in inside:
                m = re.search(r"PLATE\s*NO\.?\s*[-:.]?\s*([0-9]+\s*[A-Z]?|[IVX]+)", self.tstr(t), re.I)
                if m:
                    pno = m.group(1).replace(" ", "")
                    break
            furn_t = min(furn, key=lambda t: hkey(t.dxf.handle))
            out.append({"frame": r["handle"], "box": r["box"], "title": title, "plate_no": pno,
                        "title_handle": tt.dxf.handle if tt is not None else "", "furniture_text": self.tstr(furn_t),
                        "furniture_handle": furn_t.dxf.handle})
            self.decide(23, "ALL", f'Sheet "{title}" (plate {pno or "—"}) is not a plan plate: the only text in its frame that '
                                   f'mentions PLAN is title-block wording ("{self.tstr(furn_t)[:80]}"). Listed, not converted '
                                   "(nothing to georeference); its entities are recorded as sheet content.", "🟡", r["handle"])
        out.sort(key=lambda s: (round(-s["box"].bounds[3] / 1000), s["box"].bounds[0]))
        self.non_plan_sheets = out

    def _non_plan_sheet_at(self, pt):
        for s in self.non_plan_sheets:
            if s["box"].contains(pt):
                return s
        return None

    def _skip_plate(self, key, reason, fix="", status="not_converted"):
        """A plate that cannot be converted safely is taken out of the run with a plate-specific reason
        (reported 🔴); nothing is guessed for it. Its entities stay in the ledger as 'not_converted'."""
        p = self.plates.pop(key)
        self.skipped[key] = {"title": p["title"], "plate_no": p.get("plate_no", ""), "box": p.get("box"), "reason": reason, "fix": fix,
                             "frame": p.get("frame"), "status": status, "kind": p.get("kind")}
        self.decide(24, key, f'Plate "{p["title"]}" not converted: {reason}', "🔴")
        for h, v in self.ledger.items():
            if v["plate"] == key and v["disposition"] in ("map", "sheet"):
                v["disposition"], v["reason"] = "not_converted", f"plate not converted: {reason}"
        if getattr(self, "reference", None) == key:
            raise EngineError(f'The reference plate "{p["title"]}" cannot be used: {reason}')

    def _guess_units(self, frames):
        """First guess of the drawing unit (confirmed later from the title-block area):
        $INSUNITS when it says mm / cm / ft / m, else the plate frame size (a 1:1000-1:4000 sheet frame
        is a few hundred metres to a few km wide; in millimetres it is > 50 000 units)."""
        # $INSUNITS is often left at a template default (ML 242/2009 says mm but is drawn in metres),
        # so only the frame size is used for the guess; the title-block area decides (check_units).
        self.unit_to_m, self.units_name = 1.0, "m (assumed)"
        widths = sorted(f["box"].bounds[2] - f["box"].bounds[0] for f in frames) if frames else []
        w = widths[len(widths) // 2] if widths else 0
        if w > 50000:
            self.unit_to_m, self.units_name = 0.001, "mm (frame size)"
        self.unit_to_m_inv = 1 / self.unit_to_m

    # Drafting misspellings of ENVIRONMENT seen on real plate titles ("ENVIROMENT PLAN" on ML 24/2011). An explicit
    # list, not fuzzy matching: any other title can be set with plates.<title>.kind in a mapping file.
    ENVIRONMENT_TITLE_ALIASES = ("ENVIROMENT", "ENVIORNMENT", "ENVIRNOMENT")

    def _kind_of(self, title):
        """Plate kind from its title, with how it was decided ("kind_basis"): the kind picks the map margin."""
        u = title.upper()
        y = None
        m = re.search(r"\b(FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|1ST|2ND|3RD|4TH|5TH)\b", u)
        if m:
            y = ORDINAL[m.group(1)]
        m2 = re.search(r"\b(I|II|III|IV|V|VI|VII|VIII|IX|X)(?:ST|ND|RD|TH)?\s+YEAR", u)
        if y is None and m2:
            y = ROMAN_INV[m2.group(1)]
        if re.search(r"YEAR", u) and y and re.search(r"WORKING|DEVELOPMENT|PRODUCTION|PROPOSED", u):
            return {"kind": "year", "year": y}
        if "GEOLOG" in u:
            return {"kind": "geology"}
        if "LAY OUT" in u or "LAYOUT" in u:
            return {"kind": "layout"}
        if "CLOSURE" in u:
            return {"kind": "closure"}
        if "CONCEPTUAL" in u:
            return {"kind": "conceptual"}
        if "FINANCIAL" in u or "ASSURANCE" in u:
            return {"kind": "fa"}
        if "ENVIRON" in u:
            return {"kind": "environment"}
        alias = next((a for a in self.ENVIRONMENT_TITLE_ALIASES if a in u), None)
        if alias:
            return {"kind": "environment", "kind_basis": f'title spelling "{alias}" read as ENVIRONMENT'}
        if "SURFACE" in u:
            return {"kind": "surface"}
        return {"kind": "other", "kind_basis": "title names no plan kind (default margin)"}

    def _apply_plate_overrides(self):
        ov = self.mapping.get("plates", {})
        for key, p in self.plates.items():
            o = ov.get(p["title"]) or ov.get(key)
            if not o:
                continue
            for k in ("kind", "year", "plate_no"):
                if k in o:
                    p[k] = o[k]
            if "kind" in o:
                p["kind_basis"] = "mapping file"
            if o.get("skip"):
                p["skip"] = True
        for key in [k for k, p in self.plates.items() if p.get("skip")]:
            self.decide(23, key, "Plate skipped by the mapping file")
            del self.plates[key]

    # ================================================================== STEP 3 — MAP REGIONS
    def _furniture(self, p):
        """Sheet furniture of a plate that is never map content: each index block and the plate title."""
        holes, handles = [], {}
        by_head = collections.defaultdict(list)
        for r in p["legend_rows"]:
            by_head[r.get("heading")].append(r)
        for hd, rows in by_head.items():
            hs = [hd] if hd else []
            for r in rows:
                hs += list(r.get("label_handles", [])) + list(r.get("swatch_handles", [])) + [x[2] for x in r.get("swatch_texts", [])]
            bbs = [_bb(self.doc.entitydb[h]) for h in hs if h and h in self.doc.entitydb]
            bbs = [b for b in bbs if b is not None]
            for h in hs:
                if h:
                    handles[h] = "index (legend) of this plate"
            if bbs:
                hh = max((self.theight(self.doc.entitydb[hd]) if hd and hd in self.doc.entitydb else 1.0), 1e-6)
                holes.append(box(min(b.extmin.x for b in bbs), min(b.extmin.y for b in bbs),
                                 max(b.extmax.x for b in bbs), max(b.extmax.y for b in bbs)).buffer(0.5 * hh, join_style=2))
        th = p.get("title_handle")
        if th and th in self.doc.entitydb:
            handles[th] = "plate title"
            b = _bb(self.doc.entitydb[th])
            if b is not None:
                holes.append(box(b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y))
        for h in p.get("pillar_texts", []):
            handles.setdefault(h, "printed pillar coordinate (used for georeferencing and the pillar placemarks)")
        return holes, handles

    def map_extent(self, p):
        """Map region of a plate: lease + buffer (per plate kind, mapping override), inside the frame,
        minus the index blocks and the title."""
        S = self.rules["structural"]
        by_kind = S.get("map_buffer_m", {})
        ov = (self.mapping.get("plates", {}).get(p["title"]) or self.mapping.get("plates", {}).get(p["key"]) or {})
        buf_m = float(ov.get("map_buffer_m") or by_kind.get(p["kind"], by_kind.get("default", self.params.region_buffer_m)))
        p["map_buffer_basis"] = ("mapping file" if ov.get("map_buffer_m") else
                                 f'plate kind "{p["kind"]}"' if p["kind"] in by_kind else "default")
        reg = p["lease_poly"].buffer(buf_m * self.unit_to_m_inv)
        if p.get("box") is not None:
            reg = reg.intersection(p["box"])
        holes, handles = self._furniture(p)
        for hole in holes:
            if not hole.contains(p["lease_poly"].representative_point()):
                reg = reg.difference(hole)
        p["map_buffer_m"] = buf_m
        return reg, handles

    def cut_regions(self):
        """Every modelspace entity gets exactly one disposition in self.ledger before anything is filtered:
        map content of a plate (classified), sheet content of a plate (index, title, sections, notes —
        not georeferenced), excluded with a reason, outside every plate frame, or without extent.
        Map membership uses the entity's real geometry (a line crossing into the map counts)."""
        frames = {p["frame"]: p["key"] for p in self.plates.values()}
        ctx_frames = {p.get("frame"): k for k, p in self.context_plates.items() if p.get("frame")}
        border = {h: why for h, _, why in self.excluded}
        excl_map = dict(self.mapping.get("exclude_handles", {}))
        block_rx = re.compile(self.rules["structural"].get("exclude_block_re", "GRID"), re.I)
        regs, furn = [], {}
        for p in self.plates.values():
            reg, handles = self.map_extent(p)
            p["region"] = reg
            p["raw"], p["raw_text"] = [], []
            regs.append(p)
            for h, why in handles.items():
                furn[h] = (p["key"], why)
        self.excluded = []
        led = self.ledger = {}
        if self.context_plates:
            # batched mode: regions / frames of every converted plate in drawing order, so an entity is owned by
            # the same plate as in a single pass; entities owned by a plate of another batch are 'foreign' here
            own = {id(p) for p in regs}
            regs = [p for _, p in self.legend_plates()]
            for p in regs:
                p.setdefault("raw", [])
                p.setdefault("raw_text", [])
        else:
            own = None

        self._cut = {"frames": frames, "ctx_frames": ctx_frames, "border": border, "excl_map": excl_map, "block_rx": block_rx,
                     "regs": regs, "furn": furn, "own": own}
        self.collect_raw = True
        for e in self.entities:
            self._dispose(e)
        self.outside = collections.Counter((v["disposition"], v["type"]) for v in led.values() if v["disposition"] != "map")

    def finish_cut(self, stubs):
        """Tiled extraction (large.py): entities disposed tile by tile are merged back so the ledger and the
        exclusion list are in handle order exactly as one cut_regions over every entity would have left them.
        stubs: lightweight (handle, type) objects for the conservation count of entities not held in memory."""
        self.ledger = dict(sorted(self.ledger.items(), key=lambda kv: hkey(kv[0])))
        self.excluded = sorted(self.excluded, key=lambda x: hkey(x[0]))
        self.entities = sorted(list(self.entities) + list(stubs), key=lambda e: hkey(e.dxf.handle))
        self.outside = collections.Counter((v["disposition"], v["type"]) for v in self.ledger.values() if v["disposition"] != "map")

    def _dispose(self, e):
        """Disposition of one model-space entity (cut_regions). Returns the plate dict when it is map content of a
        plate converted here, else None. With collect_raw the entity is also appended to that plate's raw list."""
        X = self._cut
        frames, ctx_frames, border, excl_map, block_rx = X["frames"], X["ctx_frames"], X["border"], X["excl_map"], X["block_rx"]
        regs, furn, own = X["regs"], X["furn"], X["own"]
        led = self.ledger

        def foreign(p):
            return own is not None and id(p) not in own

        def put(e, plate, disp, why):
            led[e.dxf.handle] = {"type": e.dxftype(), "layer": e.dxf.layer, "plate": plate, "disposition": disp, "reason": why}

        def frame_of(pt):
            for p in regs:
                if p["box"].contains(pt):
                    return p["key"]
            return None

        def skipped_of(pt):
            for k, sp in self.skipped.items():
                if sp.get("box") is not None and sp["box"].contains(pt):
                    return k
            return None
        for e in (e,):
            t, h = e.dxftype(), e.dxf.handle
            if h in border:
                put(e, None, "excluded", border[h])
                self.excluded.append((h, t, border[h]))
                continue
            if h in ctx_frames:
                put(e, ctx_frames[h], "foreign", "frame of a plate processed in another batch")
                continue
            if h in frames:
                put(e, frames[h], "excluded", "plate frame")
                self.excluded.append((h, t, "plate frame"))
                continue
            if h in excl_map:
                put(e, None, "excluded", excl_map[h] or "excluded by the mapping file")
                self.excluded.append((h, t, excl_map[h] or "excluded by the mapping file"))
                continue
            if h in furn:
                put(e, furn[h][0], "sheet", furn[h][1])
                continue
            if any(h == sp.get("frame") for sp in self.skipped.values()):
                put(e, None, "not_converted", "frame of a plate that was not converted")
                continue
            ns = next((s for s in self.non_plan_sheets if s["frame"] == h), None)
            if ns is not None:
                put(e, None, "sheet", f'frame of sheet "{ns["title"]}" (plate {ns["plate_no"] or "—"}), which has no plan view')
                continue
            if t in ("MTEXT", "TEXT"):
                pt = Point(self.tpos(e))
                hit = next((p for p in regs if p["region"].contains(pt)), None)
                if hit is not None and foreign(hit):
                    put(e, hit["key"], "foreign", "owned by a plate processed in another batch")
                elif hit is not None:
                    hit["raw_text"].append(e)
                    put(e, hit["key"], "map", "")
                    return hit
                else:
                    f = frame_of(pt)
                    if f in self.context_plates:
                        put(e, f, "foreign", "owned by a plate processed in another batch")
                        continue
                    sk = None if f else skipped_of(pt)
                    ns = None if (f or sk) else self._non_plan_sheet_at(pt)
                    if sk:
                        put(e, None, "not_converted", f'inside plate "{self.skipped[sk]["title"]}", which was not converted: {self.skipped[sk]["reason"]}')
                    elif ns is not None:
                        put(e, None, "sheet", f'on sheet "{ns["title"]}" (plate {ns["plate_no"] or "—"}), which has no plan view — not georeferenced')
                    else:
                        put(e, f, "sheet" if f else "outside", "text outside the map region (notes, section, title block) — not georeferenced"
                            if f else "outside every plate frame")
                continue
            b = _bb(e)
            if b is None:
                # no bounding box from ezdxf (e.g. a block holding a part it cannot measure): use the geometry itself
                g = self.geometry(e)
                why = g["reason"] or "no geometric extent"
                if g["status"] == "policy":
                    put(e, None, "excluded", why)
                    self.excluded.append((h, t, why))
                    continue
                from .extract import shape_of
                parts = shape_of(g["geoms"], g["children"])
                if not parts:
                    put(e, None, "no_extent", why)
                    continue
                x0, y0, x1, y1 = shapely.GeometryCollection(list(parts)).bounds   # = union bounds, no overlay to fail
                bb = box(x0, y0, x1, y1) if (x1 > x0 or y1 > y0) else Point(x0, y0)
                c = Point((x0 + x1) / 2, (y0 + y1) / 2)
            else:
                bb = box(b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y) if b.size.x > 0 or b.size.y > 0 else Point(b.extmin.x, b.extmin.y)
                c = Point(b.center.x, b.center.y)
            hit = None
            for p in regs:
                if not p["region"].intersects(bb):
                    continue
                if p["region"].contains(c):
                    hit = p
                    break
                g = self.geometry(e)                       # crossing the map edge: test the real geometry
                from .extract import shape_of
                parts = shape_of(g["geoms"], g["children"])
                if any(p["region"].intersects(q) for q in parts):
                    hit = p
                    break
            if hit is not None and foreign(hit):
                put(e, hit["key"], "foreign", "owned by a plate processed in another batch")
                continue
            if hit is not None:
                if t == "INSERT" and block_rx.search(e.dxf.name):
                    why = f'block "{e.dxf.name}" — grid lines/grid text are left out (standing rule)'
                    put(e, hit["key"], "excluded", why)
                    self.excluded.append((h, t, why))
                    continue
                if self.collect_raw:
                    hit["raw"].append(e)
                put(e, hit["key"], "map", "")
                return hit
            f = frame_of(c)
            if f and f in self.context_plates:
                put(e, f, "foreign", "owned by a plate processed in another batch")
                continue
            sk = None if f else skipped_of(c)
            if sk:
                put(e, None, "not_converted", f'inside plate "{self.skipped[sk]["title"]}", which was not converted: {self.skipped[sk]["reason"]}')
                continue
            ns = None if f else self._non_plan_sheet_at(c)
            if ns is not None:
                put(e, None, "sheet", f'on sheet "{ns["title"]}" (plate {ns["plate_no"] or "—"}), which has no plan view — not georeferenced')
                continue
            put(e, f, "sheet" if f else "outside", "outside the map region (section, scale bar, north arrow, notes …) — not georeferenced"
                if f else "outside every plate frame")
        return None

    def swatch_windows(self):
        """Boxes (x0, y0, x1, y1) that contain every point where _legend_rows can look for a swatch or a
        table-style code of this batch's plates: for each index heading, the label window widened by the swatch
        column (14 h left) and the table column (40 h right), and 5 h below / 2 h above. Tiled extraction keeps
        every entity whose box meets one of these in the base drawing, so the legend is read from the same
        entities as when the whole plate is loaded."""
        S = self.rules["structural"]
        head_rx = re.compile(S.get("legend_heading_re"), re.I)
        out = []
        for p in self.plates.values():
            for hd in p["texts"]:
                if not head_rx.match(self.tstr(hd)):
                    continue
                hx, hy = self.tpos(hd)
                h = max(self.theight(hd), 1e-6)
                try:
                    hb = bbox.extents([hd])
                    hx_vis = hb.extmin.x if hb.has_data else hx
                except Exception:
                    hx_vis = hx
                X0, X1 = min(hx, hx_vis) - 12 * h, hx_vis + 45 * h
                Y0 = hy - 60 * h
                out.append((X0 - 16 * h, Y0 - 5 * h, X1 + 41 * h, hy + 2 * h))
        return out

    # ================================================================== STEP 4 — LEGEND
    def read_legends(self):
        S = self.rules["structural"]
        head_rx = re.compile(S.get("legend_heading_re"), re.I)
        for p in self.plates.values():
            heads = [t for t in p["texts"] if head_rx.match(self.tstr(t))]
            rows = []
            for hd in sorted(heads, key=lambda t: hkey(t.dxf.handle)):
                rows += self._legend_rows(p, hd)
            ov = self.mapping.get("plates", {}).get(p["title"], {}).get("legend")
            if ov:   # a person fixed the legend for this plate
                rows = self._legend_from_override(rows, ov)
            for r in rows:
                self._mark_frames(r)
            p["legend_rows"] = rows
            p["legend"] = [r["label"] for r in rows]
            p["year_colours"] = self._year_colours(p, rows)
        # one year-colour table for the plan
        merged = {}
        for _, p in self.legend_plates():
            for aci, y in p["year_colours"].items():
                if aci in merged and merged[aci] != y:
                    self.decide(21, p["key"], f"Year colour ACI {aci} means year {merged[aci]} on one plate and {y} on another — first kept", "🟡")
                    continue
                merged.setdefault(aci, y)
        if not merged:
            merged = {int(k): v for k, v in S.get("default_year_colours", {}).items()}
            if any(p["kind"] == "year" for _, p in self.legend_plates()):
                self.decide(23, "ALL", f"No year-wise colour index found on the plates — template default used: {merged}", "🟡")
        mo = self.mapping.get("year_colours")
        if mo:
            merged = {int(k): v for k, v in mo.items()}
        self.year_colours = merged

    def _legend_rows(self, p, hd):
        hx, hy = self.tpos(hd)
        h = max(self.theight(hd), 1e-6)
        try:
            hb = bbox.extents([hd])
            hx_vis = hb.extmin.x if hb.has_data else hx
        except Exception:
            hx_vis = hx
        X0, X1 = min(hx, hx_vis) - 12 * h, hx_vis + 45 * h
        Y0, Y1 = hy - 60 * h, hy - 0.2 * h
        region = p["region"]
        cand = [t for t in p["texts"] if t is not hd and X0 <= self.tpos(t)[0] <= X1 and Y0 <= self.tpos(t)[1] <= Y1
                and not region.contains(Point(self.tpos(t)))]
        longs = [t for t in cand if len(re.sub(r"[^A-Za-z]", "", self.tstr(t))) >= 4]
        if not longs:
            return []
        xs = sorted(round(self.tpos(t)[0] / h) for t in longs)
        col = collections.Counter(xs).most_common(1)[0][0] * h
        col_texts = sorted([t for t in longs if abs(self.tpos(t)[0] - col) <= 2.5 * h], key=lambda t: -self.tpos(t)[1])
        # stop at the first big vertical gap (end of the legend column)
        rows_t = []
        last_y = hy
        for t in col_texts:
            y = self.tpos(t)[1]
            if last_y - y > 6 * h and rows_t:
                break
            rows_t.append(t)
            last_y = y
        if not rows_t:
            return []
        ys = [self.tpos(t)[1] for t in rows_t]
        bottom = ys[-1] - 4 * h
        swx0, swx1 = col - 14 * h, col - 0.1 * h
        sw_ents = []
        for e in self.entities:
            if e.dxftype() in ("MTEXT", "TEXT"):
                continue
            b = _bb(e)
            if b is None or b.size.x > 16 * h or b.size.y > 6 * h:
                continue
            c = b.center
            if swx0 <= c.x <= swx1 and bottom <= c.y <= hy and not region.contains(Point(c.x, c.y)):
                sw_ents.append(e)
        sw_texts = [t for t in cand if swx0 <= self.tpos(t)[0] <= swx1 and bottom <= self.tpos(t)[1] <= hy]
        rows = []
        for i, t in enumerate(rows_t):
            y = ys[i]
            rows.append({"texts": [t], "y": y, "ents": [], "sw_texts": []})
        # label text reference line is the text top; swatches sit around y - 0.4h
        def row_of(y):
            return min(range(len(rows)), key=lambda i: abs((rows[i]["y"] - 0.45 * h) - y))
        for e in sw_ents:
            c = _bb(e).center
            rows[row_of(c.y)]["ents"].append(e)
        for t in sw_texts:
            rows[row_of(self.tpos(t)[1])]["sw_texts"].append(t)
        # a label row without any swatch directly under a previous label = continuation ("PROP." + "ROAD")
        merged = []
        for r in rows:
            if merged and not r["ents"] and not r["sw_texts"] and merged[-1]["y"] - r["y"] < 1.6 * h:
                merged[-1]["texts"] += r["texts"]
                continue
            merged.append(r)
        # table-style index (label | code | swatch): look right of the label for rows without a swatch
        used = {id(e) for r in merged for e in r["ents"]}
        for r in merged:
            if r["ents"]:
                continue
            lx = min(self.tpos(t)[0] for t in r["texts"])
            for e in self.entities:
                if e.dxftype() in ("MTEXT", "TEXT") or id(e) in used:
                    continue
                b = _bb(e)
                if b is None or b.size.x > 16 * h or b.size.y > 6 * h:
                    continue
                c = b.center
                if lx + 8 * h <= c.x <= lx + 40 * h and abs(c.y - (r["y"] - 0.45 * h)) <= 1.6 * h and not region.contains(Point(c.x, c.y)):
                    r["ents"].append(e)
        out = []
        heights = sorted(self.theight(t) for r in merged for t in r["texts"])
        med_h = heights[len(heights) // 2] if heights else h
        head_txt = self.tstr(hd)
        index_kind = "geological" if re.search(r"GEOLOG|LITHO|ROCK|FORMATION|STRATA", head_txt, re.I) else "general"
        for r in merged:
            label = re.sub(r"\s+", " ", " ".join(self.tstr(t) for t in r["texts"])).strip()
            label = label.replace(" / ", " ")
            if re.match(self.rules["structural"].get("legend_heading_re"), label, re.I):
                continue
            why = self._legend_furniture(p, label, r, med_h)
            if why:
                p.setdefault("legend_rejected", []).append({"label": label, "handles": [t.dxf.handle for t in r["texts"]], "reason": why,
                                                            "heading": hd.dxf.handle})
                self.decide(23, p["key"], f'Index text "{label[:70]}" is not a feature category — {why}', "🟡", r["texts"][0].dxf.handle)
                continue
            m = re.match(r"\s*(EXIST(?:ING)?|PROP(?:OSED)?)\b\.?", label, re.I)
            status = None if not m else ("existing" if m.group(1).upper().startswith("EXIST") else "proposed")
            yl = parse_year_label(label)
            conf = "HIGH" if r["ents"] else ("MEDIUM" if r["sw_texts"] else "LOW")
            out.append({"label": label.strip(), "label_handles": [t.dxf.handle for t in r["texts"]],
                        "y": r["y"], "swatch": [self.signature(e, metrics=True) for e in sorted(r["ents"], key=lambda e: hkey(e.dxf.handle))],
                        "swatch_handles": [e.dxf.handle for e in r["ents"]],
                        "swatch_texts": [(self.tstr(t), t.dxf.get("color", 256), t.dxf.handle) for t in r["sw_texts"]],
                        "key": self.feature_key(label), "heading": hd.dxf.handle, "index_kind": index_kind,
                        "status": status, "year": yl, "confidence": conf, "plate": p["key"]})
        return out

    _FURNITURE = re.compile(
        r"\bPLATE\s*NO\b|\bSCALE\s*[:\-=]?\s*1\s*[:/]|\bDRAWN\s*BY\b|\bCHECKED\s*BY\b|\bPREPARED\s*BY\b|\bAPPROVED\b|"
        r"\bQUALIFIED\s+PERSON\b|\bR\.?Q\.?P\b|\bCERTIFI|\bSIGNATURE\b|\bLESSEE\b|\bVILLAGE\b|\bTEH(?:SIL)?\b|\bDISTT?\b|"
        r"\bDISTRICT\b|\bM\.?\s*L\.?\s*NO\b|\bLEASE\s+AREA\b|\bHECT|\bDATE\b|\bLATITUDE\b|\bLONGITUDE\b|\bEASTING\b|"
        r"\bNORTHING\b|\bPILLAR\s+NO\b|\bNORTH\s+ARROW\b|\bKEY\s+PLAN\b|\bSECTION\s+[A-Z]\s*-\s*[A-Z]\b", re.I)

    def _legend_furniture(self, p, label, r, med_h):
        """Why an index row is sheet furniture (title, title block, certificate, coordinate table) rather
        than a feature category, or None. Arbitrary text near INDEX is never accepted on position alone."""
        L = label.upper()
        tnorm = re.sub(r"[^A-Z0-9]", "", p["title"].upper())
        if tnorm and len(tnorm) >= 8 and tnorm in re.sub(r"[^A-Z0-9]", "", L):
            return "it repeats the plate title"
        if re.search(r"\bPLAN\b", L) and re.search(r"\bSECTION\b|\bOF\b|M\.?\s*L\.?", L) and len(L) > 25:
            return "it reads like a plan title"
        m = self._FURNITURE.search(L)
        if m:
            return f'title-block / certificate / coordinate-table wording ("{m.group(0).strip()}")'
        if re.search(r"\d+\s*°|\d+°\s*\d+'", label):
            return "it holds a coordinate value"
        hs = [self.theight(t) for t in r["texts"]]
        if hs and med_h > 0 and max(hs) >= 1.6 * med_h:
            return f"its text is {max(hs) / med_h:.1f}× taller than the index rows (a heading or title)"
        if len(label) > 90:
            return "too long for an index label (a note or certificate)"
        if not r["ents"] and not r["sw_texts"]:
            return "no symbol, line or code beside it"
        return None

    def _legend_from_override(self, rows, ov):
        """ov: list of labels in index order, or list of {label, key}."""
        byn = {norm(r["label"]): r for r in rows}
        out = []
        for item in ov:
            lab = item if isinstance(item, str) else item.get("label")
            r = byn.get(norm(lab))
            if r is None:
                r = {"label": lab, "label_handles": [], "y": 0, "swatch": [], "swatch_handles": [], "swatch_texts": [],
                     "key": self.feature_key(lab), "heading": "", "manual": True}
            else:
                r = dict(r)
                r["label"] = lab
            if isinstance(item, dict) and item.get("key"):
                r["key"] = item["key"]
            out.append(r)
        return out

    def _year_colours(self, p, rows):
        """Year index: a 'YEAR WISE ...' heading with coloured roman numerals (I, II, ...) beside/below it."""
        S = self.rules["structural"]
        yr = re.compile(S.get("year_index_re", "YEAR\\s*WISE"), re.I)
        res = {}
        heads = [t for t in p["texts"] if yr.search(self.tstr(t)) and not p["region"].contains(Point(self.tpos(t)))]
        for hd in sorted(heads, key=lambda t: hkey(t.dxf.handle)):
            x, y = self.tpos(hd)
            h = self.theight(hd)
            found = {}
            for t in p["texts"]:
                s = self.tstr(t).strip()
                if s not in ROMAN_INV:
                    continue
                tx, ty = self.tpos(t)
                if -5 * h <= tx - x <= 40 * h and -10 * h <= ty - y <= 1.5 * h:
                    aci = resolve_aci(t, self.doc)
                    if aci in (7, 256):
                        continue
                    found.setdefault(aci, ROMAN_INV[s])
            if found:
                res.update({k: v for k, v in found.items() if k not in res})
                lab = re.sub(r"\s+", " ", self.tstr(hd)).strip()
                if not any(norm(r["label"]) == norm(lab) for r in rows):
                    rows.append({"label": lab, "label_handles": [hd.dxf.handle], "y": y, "swatch": [], "swatch_handles": [],
                                 "swatch_texts": [(self.tstr(t), t.dxf.get("color", 256), t.dxf.handle) for t in p["texts"]
                                                  if self.tstr(t).strip() in ROMAN_INV and -5 * h <= self.tpos(t)[0] - x <= 40 * h
                                                  and -10 * h <= self.tpos(t)[1] - y <= 1.5 * h],
                                 "key": self.feature_key(lab), "heading": hd.dxf.handle, "year_index": found})
        return res

    @staticmethod
    def _mark_frames(row):
        """Composite swatches of two or more colours (no hatch), e.g. a plantation block = tree
        symbols (crown + trunk) inside a block outline:
          * a closed part that encloses all the other parts is a frame;
          * parts of a colour that occurs fewer times than the repeated symbol colours are minor.
        Frames and minor parts are not matched on their own (the symbol pre-passes handle them)."""
        sws = row.get("swatch", [])
        if any(sw["family"] == "hatch" for sw in sws):
            return
        groups = collections.Counter(tuple(sw["rgb"]) for sw in sws)
        if len(groups) < 2:
            return
        for sw in sws:
            if not sw.get("closed") or "bbox" not in sw:
                continue
            x0, y0, x1, y1 = sw["bbox"]
            others = [o for o in sws if o is not sw and "bbox" in o]
            if others and all(x0 - 1e-6 <= o["bbox"][0] and o["bbox"][2] <= x1 + 1e-6 and y0 - 1e-6 <= o["bbox"][1] and o["bbox"][3] <= y1 + 1e-6 for o in others):
                sw["frame"] = True
        inner = collections.Counter(tuple(sw["rgb"]) for sw in sws if not sw.get("frame"))
        if len(inner) >= 2 and max(inner.values()) >= 2:
            top = max(inner.values())
            for sw in sws:
                if not sw.get("frame") and inner[tuple(sw["rgb"])] < top:
                    sw["minor"] = True

    # ================================================================== signatures
    def signature(self, e, insert=None, metrics=False):
        t = e.dxftype()
        fam = {"LINE": "line", "LWPOLYLINE": "line", "POLYLINE": "line", "SPLINE": "line", "ARC": "line",
               "ELLIPSE": "line", "CIRCLE": "circle", "HATCH": "hatch", "INSERT": "insert", "POINT": "point",
               "SOLID": "hatch", "TEXT": "text", "MTEXT": "text"}.get(t, t.lower())
        sig = {"type": t, "family": fam, "layer": e.dxf.layer, "aci": resolve_aci(e, self.doc, insert),
               "rgb": list(rgb_of(e, self.doc, insert)[0]), "true_color": e.dxf.get("true_color"),
               "linetype": linetype_of(e, self.doc), "lt_class": linetype_class(linetype_of(e, self.doc))}
        if t == "HATCH":
            sig["pattern"] = e.dxf.pattern_name.upper().split(",")[0].strip()   # "SOLID,_O" = SOLID with outer island style
            sig["solid"] = bool(e.dxf.solid_fill)
        if t == "INSERT":
            sig["block"] = e.dxf.name
        if metrics:
            from .util import entity_geoms
            from shapely.geometry import LineString as _LS
            try:
                gs = entity_geoms(e)
                sig["len"] = sum(_LS(g).length for k, g in gs if k in ("line", "ring") and len(g) >= 2)
                sig["closed"] = any(k == "ring" for k, g in gs)
                pts = [q for k, g in gs if k in ("line", "ring", "point") for q in g]
                if pts:
                    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                    sig["bbox"] = [min(xs), min(ys), max(xs), max(ys)]
            except Exception:
                sig["len"], sig["closed"] = 0.0, False
        return sig

    def feature_key(self, label):
        for key, f in self.rules["features"].items():
            if f.get("label_re") and re.search(f["label_re"], label, re.I):
                return key
            if norm(label) in {norm(n) for n in f.get("names", [])}:
                return key
        return "LBL:" + label.strip().upper()

    # ================================================================== title block
    def read_mine_info(self):
        """M.L. number, mineral, lessee, location, scale and area as printed in the title block.
        Mapping-file 'mine' values override; nothing is invented (missing = empty)."""
        info = {"ml_no": "", "mineral": "", "lessee": "", "location": "", "scale": "", "area_ha": self.title_area_ha, "src": {}}
        for t in sorted(self.texts, key=lambda e: hkey(e.dxf.handle)):
            s = self.tstr(t)
            h = t.dxf.handle
            if not info["ml_no"]:
                m = re.search(r"M\.?\s*L\.?\s*NO\.?\s*[-:.]*\s*([0-9]+\s*/\s*[0-9]{2,4}|[0-9]+[A-Z0-9/\-]*)", s, re.I)
                if m:
                    info["ml_no"] = re.sub(r"\s+", "", m.group(1))
                    info["src"]["ml_no"] = h
            for seg in re.split(r"\s+/\s+", s):
                seg = re.sub(r"\s+", " ", seg).strip(" ,")
                for key, rx in (("mineral", r"^MINERAL\s*[-:]\s*(.+)$"), ("lessee", r"^LESSEE\s*[-:]\s*(.+)$"),
                                ("scale", r"SCALE\s*[-:]?\s*(1\s*:\s*[\d,]+)")):
                    m = re.search(rx, seg, re.I)
                    if m and not info[key]:
                        v = re.sub(r"\(\s*", "(", re.sub(r"\s*\)", ")", m.group(1).strip(" ,")))
                        info[key] = re.sub(r"\s+", "", v) if key == "scale" else v
                        info["src"][key] = h
                if not info["location"] and re.search(r"\bTEH|\bTAH|\bDIST|\bVILL|\bDISTT", seg, re.I) and len(seg) < 120:
                    loc = re.sub(r"\s+,", ",", seg)
                    loc = re.sub(r"^[A-Z]\W{0,2}\s*-\s*", "", loc)        # unreadable one-letter prefix (font code)
                    info["location"] = loc.strip(" ,")
                    info["src"]["location"] = h
        mo = self.mapping.get("mine", {})
        for k in ("ml_no", "mineral", "lessee", "location", "scale"):
            if mo.get(k):
                info[k] = mo[k]
                info["src"][k] = "mapping file"
        # no M.L. number: the input file's name (batched mode reads a subset file, e.g. skeleton.dxf — source_name is the
        # drawing the user chose)
        stem = Path(getattr(self, "source_name", None) or self.path).stem
        name = mo.get("mine_name") or (("ML" + re.sub(r"[^A-Za-z0-9]+", "-", info["ml_no"]).strip("-")) if info["ml_no"] else stem)
        info["mine_name"] = re.sub(r"[^A-Za-z0-9_\-]+", "_", name).strip("_") or "MINE"
        self.mine = info
        return info

    # ================================================================== STEP 5 — PILLARS
    def read_pillars(self):
        """Pillar letters at the lease corners of every converted plate, and the coordinate-label handles on
        each plate (so classification does not treat them as features). The coordinates themselves were
        parsed, grouped and matched to corners in lease.select (controls.py)."""
        for key, p in self.plates.items():
            c = p.get("lease_cand") or {}
            p["vertex_letters"] = c.get("vertex_letters") or [None] * len(p["lease_ring"])
            p["pillar_texts"] = list(dict.fromkeys(h for lab in self.labels if lab.get("plate") == key for h in lab["handles"]))
        return self.controls

    def _utm_zone_text(self):
        """A UTM zone stated on the drawing ('UTM ZONE 43', 'WGS 84 / UTM 43N', 'ZONE-43 Q') or in the mapping file."""
        if self.mapping.get("utm_zone"):
            z = str(self.mapping["utm_zone"]).upper()
            return int(re.match(r"\d+", z).group(0)), "S" in z, "mapping file utm_zone"
        for t in self.texts:
            s = self.tstr(t)
            m = re.search(r"UTM\s*(?:ZONE)?\s*[-:]?\s*(\d{1,2})\s*([NS])?\b|\bZONE\s*[-:]?\s*(\d{1,2})\s*([NSQR])?\b", s, re.I)
            if m:
                z = int(m.group(1) or m.group(3))
                if 1 <= z <= 60:
                    hemi = (m.group(2) or m.group(4) or "N").upper()
                    return z, hemi == "S", f'text {t.dxf.handle}: "{s[:60]}"'
        return None

    def _coordinate_tables(self):
        """Pillar coordinate tables: a row = a pillar name and its coordinates to the right on the same line
        (lat/lon in one or two cells, D M S over six cells, decimal degrees, or Easting/Northing with a stated
        UTM zone). -> (plate key, {name: coord}) for the plate with the most rows, or None."""
        S = self.rules["structural"]
        name_rx = re.compile(S.get("pillar_name_re", r"^[A-Z]$"))
        zone = None
        best = None
        for key, p in self.plates.items():
            rows = {}
            texts = sorted(p["texts"], key=lambda t: (-self.tpos(t)[1], self.tpos(t)[0]))
            for nt in texts:
                name = self.tstr(nt).strip()
                if not name_rx.match(name):
                    continue
                h = max(self.theight(nt), 1e-6)
                x0, y0 = self.tpos(nt)
                row = [t for t in texts if t is not nt and abs(self.tpos(t)[1] - y0) <= 0.7 * h and x0 < self.tpos(t)[0] <= x0 + 80 * h]
                if not row:
                    continue
                row.sort(key=lambda t: self.tpos(t)[0])
                cells = [self.tstr(t) for t in row]
                got = parse_coord_row(cells)
                if not got:
                    continue
                if "easting" in got:
                    zone = zone or self._utm_zone_text()
                    if not zone:
                        self.coord_log.append({"plate": p["title"], "handles": [nt.dxf.handle] + [t.dxf.handle for t in row],
                                               "text": f"{name}: {got['raw']}",
                                               "status": "Easting/Northing found but no UTM zone is written on the drawing — set 'utm_zone' in the mapping file"})
                        continue
                    z, south, src = zone
                    tf = Transformer.from_crs((32700 if south else 32600) + z, 4326, always_xy=True)
                    lon, lat = tf.transform(got["easting"], got["northing"])
                    got = {"lat": lat, "lon": lon, "raw": f'{got["raw"]} (UTM {z}{"S" if south else "N"}, zone from {src})'}
                if name in rows:
                    continue
                rows[name] = {"lat": got["lat"], "lon": got["lon"], "raw": got["raw"], "handles": [nt.dxf.handle] + [t.dxf.handle for t in row],
                              "letter_handle": nt.dxf.handle, "name": name, "from_table": True, "pos": (x0, y0)}
                self.coord_log.append({"plate": p["title"], "handles": rows[name]["handles"], "text": f"{name}: {got['raw']}", "status": "coordinate-table row"})
            if len(rows) >= 2 and (best is None or len(rows) > len(best[1])):
                best = (key, rows)
        if best:
            self.plates[best[0]]["pillar_texts"] = list(dict.fromkeys(self.plates[best[0]].get("pillar_texts", [])
                                                                       + [h for r in best[1].values() for h in r["handles"]]))
        return best

    def georef_help(self):
        """What the engine saw, for GEOREFERENCE_HELP.md (assisted workflow; nothing is chosen for the user)."""
        ref = self.plates[getattr(self, "reference", None) or next(iter(self.plates))]
        corners = [{"letter": l, "x": round(v[0], 3), "y": round(v[1], 3)} for l, v in zip(ref["vertex_letters"], ref["lease_ring"])]
        xs = [v[0] * self.unit_to_m for v in ref["lease_ring"]]
        ys = [v[1] * self.unit_to_m for v in ref["lease_ring"]]
        utm_like = all(1e5 <= x <= 9e5 for x in xs) and all(5e5 <= y <= 1e7 for y in ys)
        return {"reference_plate": ref["title"], "corners": corners, "utm_like": utm_like, "zone_text": self._utm_zone_text(),
                "coordinate_texts": self.coord_log, "plates": [(p["plate_no"], p["title"], p["kind"]) for p in self.plates.values()]}

    # ================================================================== units
    def detect_units(self):
        """Declared lease area from the title block (the drawing unit itself is guessed in find_plates and
        confirmed in check_units / from the printed coordinates)."""
        self.title_area_ha = None
        self.title_area_raw = None
        for t in self.texts:
            s = self.tstr(t)
            m = re.search(r"AREA\s*[-:=]?\s*([\d.]+)\s*HECT|([\d.]+)\s*HECT(?:ARE)?S?\b", s, re.I)
            if m and re.search(r"AREA|LEASE", s, re.I) and not re.search(r"WORKING|REJECT|DUMP|PIT", s, re.I):
                try:
                    self.title_area_raw = (m.group(1) or m.group(2)).strip(".")
                    self.title_area_ha = float(self.title_area_raw)
                    break
                except ValueError:
                    pass
        mo = self.mapping.get("mine", {}).get("lease_area_ha")
        if mo:
            self.title_area_ha = float(mo)
            self.title_area_raw = str(mo)
        return self.title_area_ha

    def check_units(self):
        """Confirm the drawing unit from the title-block lease area (authoritative over the first guess)."""
        if not self.plates:
            return
        guess = (self.unit_to_m, self.units_name)
        if not self.title_area_ha:
            if guess[0] != 1.0:
                self.decide(18, "ALL", f"No lease area printed — drawing units taken as {guess[1]}", "🟡")
            return
        ref = self.plates[self.reference] if getattr(self, "reference", None) else next(iter(self.plates.values()))
        a = ref["lease_poly"].area
        ratio = a / (self.title_area_ha * 10000)
        for name, f in (("m", 1.0), ("mm", 0.001), ("cm", 0.01), ("ft", 0.3048), ("km", 1000.0)):
            if abs(ratio * f * f - 1) < 0.03:
                self.unit_to_m, self.unit_to_m_inv, self.units_name = f, 1 / f, name
                if f != 1.0:
                    self.decide(18, "ALL", f"Drawing units resolved as {name} from the title-block lease area (ratio {ratio:.3g})", "🟡")
                if f != guess[0]:
                    self.decide(18, "ALL", f"Title-block area overrides the first unit guess ({guess[1]})", "🟡")
                return
        self.decide(18, "ALL", f"DXF lease area {a:.1f} does not match title-block {self.title_area_ha} ha in any unit — {guess[1]} kept", "🟡")

    # ================================================================== STEP 6 — GEOREFERENCE
    # ------------------------------------------------------------------ plate alignment
    def copy_test(self):
        """Record each plate's fit onto the reference lease (computed in lease.select by align.match_rings:
        rotation + shift, no scale). Plates that could not be aligned were already taken out of the run."""
        for key, p in self.plates.items():
            a = p.get("align") or {}
            if a.get("status") != "aligned":
                raise EngineError(f'Internal error: plate "{p["title"]}" has no alignment and should have been skipped.')
            p["to_ref"] = (np.asarray(a["R"], float), np.asarray(a["t"], float))
            p["align_method"] = a["method"]
            p["copy_residual_m"] = a["residual_m"]
            p["copy_rotation_deg"] = rot_deg(a["R"])
            if a.get("note"):
                self.decide(21, key, a["note"], "🟡")
            if "translation" not in a["method"] and "reference" not in a["method"] and "corner-to-corner" not in a["method"]:
                self.decide(21, key, f'Plate aligned by {a["method"]}, max {a["residual_m"]:.3f} m — corner counts differ from the reference plate', "🟡")
            elif p["copy_residual_m"] > self.params.plate_copy_residual_m:
                self.decide(21, key, f"Plate is not an exact copy of the reference plate (max {p['copy_residual_m'] * 1000:.1f} mm) — fitted, reported", "🟡")
            if abs(p["copy_rotation_deg"]) > 1e-4:
                self.decide(21, key, f"Plate is rotated {p['copy_rotation_deg']:.4f}° against the reference plate — fitted", "🟡")

    def _no_controls(self, why):
        crs = self.mapping.get("source_crs")
        if crs and not re.fullmatch(r"\s*EPSG:\d{4,5}\s*", str(crs)):
            raise EngineError(f'Mapping file source_crs "{crs}" samajh nahi aaya — "EPSG:32643" jaisa likhein (sirf tab jab drawing sach mein us UTM zone mein ho).')
        if crs:
            self.zone = None
            self.utm_epsg = int(str(crs).split(":")[-1])
            self.R = np.eye(2)
            self.t = np.zeros(2)
            self.fit = {"rms": float("nan"), "res": {}, "rot_deg": 0.0, "perm": (), "method": f"mapping source_crs {crs}", "scale": 1.0,
                        "policy": "none — the drawing is declared to be in this CRS by the user (mapping file)"}
            self.printed_fit = dict(self.fit)
            self.corr, self.supplied = {}, {}
            self.pillar_mismatch = False
            self.zone_test = {}
            self.calibration = None
            self._make_transformers()
            self.decide(5, "ALL", f"{why} — DXF taken as {crs} (mapping file, user decision)", "🟡")
            return
        raise GeorefNeeded(f"{why}. GEOREFERENCE_HELP.md padhein: usme likha hai drawing mein kya mila aur kyun use nahi hua; "
                           "mapping_to_fill.json mein har pillar ka lat/long bhar kar --mapping se dobara chalayein. "
                           "Tool khud koi coordinate system nahi chunta.", self)

    def georeference(self):
        """Calibration from the verified correspondence of printed coordinates to lease corners
        (controls.calibrate: rigid and similarity fits, residuals, leave-one-out check points, policy)."""
        from . import align as AL, controls as CT
        ref = self.plates[self.reference]
        usable = [c for c in self.controls if not c.get("rejected")]
        self._log_labels(None)
        if len(usable) < 2:
            return self._no_controls("Pillar coordinates nahi mile (kam se kam 2 chahiye)")
        c = ref.get("lease_cand") or {}
        pr, _ = CT.printed_pairs(self, ref["lease_ring"], self.reference, self.labels, usable)
        corr = c.get("corr")
        if corr is None or c.get("unit_at_corr") not in (None, self.unit_to_m):
            corr = CT.correspond(ref["lease_ring"], self.unit_to_m, usable, self.ctrl_utm, printed=pr,
                                 budget=AL.Budget(20000, 20.0, cancel=self.check_cancel))
        else:
            corr = CT.decide({"solutions": corr.get("solutions", []), "notes": corr.get("notes", [])}, pr)
        self.correspondence = corr
        if corr["status"] == "ambiguous":
            return self._no_controls("Printed coordinates fit the lease corners in several ways (symmetric lease) and neither pillar "
                                     "letters nor label positions decide which corner is which: " + "; ".join(corr["notes"]))
        if len(corr.get("pairs", [])) < 2:
            return self._no_controls(f"Printed coordinates ({len(usable)}) do not fall on the corners of the lease boundary "
                                     f'{ref["lease"]}' + (": " + "; ".join(corr["notes"]) if corr.get("notes") else ""))
        sol = corr.get("chosen") or {}
        if sol.get("unit_factor") and abs(sol["unit_factor"] - self.unit_to_m) > 1e-9:
            self.decide(18, "ALL", f'Drawing units taken as {sol["unit"]} from the printed coordinates (they fit at scale '
                        f'{sol["scale"]:.4f} in {sol["unit"]}; first guess was {self.units_name})', "🟡")
            self.unit_to_m, self.unit_to_m_inv, self.units_name = sol["unit_factor"], 1 / sol["unit_factor"], sol["unit"] + " (coordinates)"
        epsg = self.ctrl_epsg
        self.utm_epsg = epsg
        self.zone = epsg % 100
        self._make_transformers()
        cal = CT.calibrate(ref["lease_ring"], self.unit_to_m, corr["pairs"], usable, epsg)
        self.calibration = cal
        self.R, self.t = np.asarray(cal["R"], float), np.asarray(cal["t"], float)
        byid = {x["id"]: x for x in usable}
        vl = ref["vertex_letters"]

        at = {cid: i for i, cid in corr["pairs"]}

        def cname(cid):
            """A control is named by its pillar letter: the one drawn at its corner when the label sits beside
            several letters, else its only letter, else its identity (C1, C2 ...)."""
            L = byid[cid]["letters"]
            if cid in at and vl[at[cid]] in L:
                return vl[at[cid]]
            return L[0] if len(L) == 1 else cid
        self.supplied, self.corr = {}, {}
        for i, cid in corr["pairs"]:
            x = byid[cid]
            n = cname(cid)
            lab = x["labels"][0]
            self.supplied[n] = {"lat": x["lat"], "lon": x["lon"], "raw": lab["raw"], "handles": [h for l_ in x["labels"] for h in l_["handles"]],
                                "letter_handle": lab.get("letter_handle") or "", "name": n, "control": cid,
                                "utm": self.to_utm.transform(x["lon"], x["lat"]), "vertex": i}
            vname = vl[i] or n
            if not vl[i]:
                vl[i] = n          # corner named by its coordinate label (no pillar letter drawn there)
            self.corr[vname] = n
        names = [cname(cid) for _, cid in corr["pairs"]]
        self.fit = {"rms": cal["rms_m"], "max": cal["max_m"], "res": {cname(k): v for k, v in cal["residuals"].items()},
                    "rot_deg": rot_deg(self.R), "perm": tuple(names), "scale": cal["scale"], "policy": cal["policy"],
                    "method": f'{cal["method"]} fit on {len(names)} corresponding corners (correspondence: {corr.get("how", "")})'}
        # printed pairing (pillar letters beside the coordinates) as read from the drawing
        lp = [(i, cid) for i, cid, how in pr if how.startswith("pillar letter")]
        if len(lp) >= 2:
            src = [self._scaled(ref["lease_ring"][i]) for i, _ in lp]
            R0, t0, res0 = fit_rigid(src, [self.ctrl_utm[cid] for _, cid in lp])
            self.printed_fit = {"rms": rms(res0), "res": {cname(cid): r for (_, cid), r in zip(lp, res0)}, "rot_deg": rot_deg(R0)}
        else:
            self.printed_fit = dict(self.fit)
        # a mismatch is a drawn corner letter that differs from every letter printed beside its coordinate
        self.pillar_mismatch = any(vl[i] and byid[cid]["letters"] and vl[i] not in byid[cid]["letters"] for i, cid in corr["pairs"])
        pos_conf = [(i, cid, how) for i, cid, how in pr if (i, cid) in set(corr.get("printed_conflict", [])) and not how.startswith("pillar letter")]
        if pos_conf:
            self.decide(23, self.reference, "Coordinate label(s) printed nearer another corner than the one they fit: "
                        + "; ".join(f"{cid} beside corner {i + 1} ({how})" for i, cid, how in pos_conf), "🟡")
        unused = [x for x in usable if x["id"] not in {cid for _, cid in corr["pairs"]}]
        if unused:
            self.decide(23, self.reference, f"{len(unused)} printed coordinate(s) do not fall on a lease corner and are not used as controls: "
                        + "; ".join(f'{x["id"]} {x["labels"][0]["raw"]} (handles {", ".join(l_["handles"][0] for l_ in x["labels"])})' for x in unused), "🟡")
        for msg in self.control_conflicts:
            self.decide(21, "ALL", "Coordinate labels: " + msg, "🟡")
        if cal["method"] == "similarity":
            self.decide(2, "ALL", "Transformation needs a scale factor — " + cal["policy"], "🟡")
        # zone test (rigid, same correspondence)
        self.zone_test = {}
        src = [self._scaled(ref["lease_ring"][i]) for i, _ in corr["pairs"]]
        lat0 = sum(x["lat"] for x in usable) / len(usable)
        for z in range(max(1, self.zone - 3), min(60, self.zone + 3) + 1):
            tf = Transformer.from_crs(4326, (32600 if lat0 >= 0 else 32700) + z, always_xy=True)
            _, _, rr = fit_rigid(src, [tf.transform(byid[cid]["lon"], byid[cid]["lat"]) for _, cid in corr["pairs"]])
            self.zone_test[z] = rms(rr)
        bz = min(self.zone_test, key=self.zone_test.get)
        if bz != self.zone and self.zone_test[bz] < self.zone_test[self.zone] - 0.5:
            self.decide(19, "ALL", f"Zone {bz} fits better ({self.zone_test[bz]:.2f} m) than {self.zone} from longitude — longitude zone kept", "🟡")
        self._log_labels(corr)
        f = self.fit["rms"]
        if self.pillar_mismatch:
            self.decide(3, "ALL", f"Printed pillar letters do not match the drawn corners: printed pairing RMS {self.printed_fit['rms']:.1f} m "
                        f"at {self.printed_fit['rot_deg']:.1f}°, best pairing RMS {f:.2f} m at {self.fit['rot_deg']:.3f}°", "🔴")
        elif f > self.params.fit_red_rms_m:
            self.decide(3, "ALL", f"Pillar fit RMS {f:.1f} m (> {self.params.fit_red_rms_m} m)", "🔴")
        elif f > self.params.fit_green_rms_m:
            self.decide(2, "ALL", f"Pillar fit RMS {f:.2f} m (2–10 m) — printed coordinates used for pillars", "🟡")
        self.already_utm = abs(self.fit["rot_deg"]) < 0.01 and np.linalg.norm(self.t) < 5 and abs(cal["scale"] - 1) < 1e-3

    def _log_labels(self, corr):
        """coord_log: every coordinate-like text and what happened to it."""
        self.coord_log = [x for x in self.coord_log if not x.get("label")]
        used = {cid: i for i, cid in (corr or {}).get("pairs", [])}
        byid = {lab_id: c for c in self.controls for lab_id in [id(l_) for l_ in c["labels"]]}
        for lab in self.labels:
            c = byid.get(id(lab))
            title = self.plates[lab["plate"]]["title"] if lab.get("plate") in self.plates else (self.skipped.get(lab.get("plate"), {}).get("title") or "outside the plates")
            if lab.get("rejected"):
                st = "rejected: " + lab["rejected"]
            elif c is None:
                st = "not used"
            elif c.get("rejected"):
                st = f'{c["id"]} rejected: {c["rejected"]}'
            elif corr is None:
                st = f'{c["id"]} (parsed; correspondence not yet decided)'
            elif c["id"] in used:
                st = f'used: {c["id"]} = lease corner {used[c["id"]] + 1}' + (f' ({len(c["labels"])} labels with this value)' if len(c["labels"]) > 1 else "")
            else:
                st = f'{c["id"]} parsed but does not fall on a lease corner — not used'
            self.coord_log.append({"plate": title, "handles": lab["handles"], "text": lab["raw"], "status": st, "label": True,
                                   "format": lab["format"], "parser": lab["parser"], "precision_m": lab["precision_m"], "notes": lab.get("notes", [])})

    def _scaled(self, p):
        return (p[0] * self.unit_to_m, p[1] * self.unit_to_m)

    def _make_transformers(self):
        self.to_utm = Transformer.from_crs(4326, self.utm_epsg, always_xy=True)
        self.to_ll = Transformer.from_crs(self.utm_epsg, 4326, always_xy=True)

    # plate drawing coordinates -> UTM / lon-lat
    def _to_ref_of(self, plate):
        p = self.plates.get(plate) or self.context_plates.get(plate)
        if p is None or p.get("to_ref") is None:
            raise EngineError(f'Internal error: plate "{plate}" has no alignment and should have been skipped.')
        return p["to_ref"]

    def to_utm_pts(self, plate, pts):
        Rp, tp = self._to_ref_of(plate)
        P = np.asarray(pts, float).reshape(-1, 2)
        Q = (Rp @ P.T).T + tp
        Q = Q * self.unit_to_m
        U = (self.R @ Q.T).T + self.t
        return [tuple(u) for u in U]

    def to_lonlat(self, plate, pts):
        U = np.asarray(self.to_utm_pts(plate, pts), float).reshape(-1, 2)
        lon, lat = self.to_ll.transform(U[:, 0], U[:, 1])
        return list(zip(np.atleast_1d(lon).tolist(), np.atleast_1d(lat).tolist()))

    def from_utm(self, plate, u):
        Rp, tp = self._to_ref_of(plate)
        q = np.linalg.solve(self.R, np.asarray(u, float) - self.t) / self.unit_to_m
        return tuple(np.linalg.solve(Rp, q - tp))

    # ================================================================== run steps 1-6
    def prepare(self):
        from . import lease as LS
        self.log("Step 1 — reading and auditing the DXF")
        self.read()
        self.check_cancel()
        self.log("Step 2 — finding plates")
        self.find_plates()
        self.detect_units()
        self.read_mine_info()
        self.log("Step 2 — lease boundary: candidates, coordinate labels, evidence, alignment")
        LS.select(self, cancel=self.check_cancel)
        if not self.plates:
            raise EngineError("Kisi bhi plate par lease boundary nahi mili / align nahi hui: " + "; ".join(f'{s["title"]}: {s["reason"]}' for s in self.skipped.values()))
        self.check_units()
        self.check_cancel()
        self.log("Step 3 — cutting map regions")
        for p in self.plates.values():
            p["region"] = p["lease_poly"].buffer(self.params.region_buffer_m * self.unit_to_m_inv)
        self.log("Step 5 — pillar letters and coordinate labels")
        self.read_pillars()
        self.log("Step 4 — reading the legends")
        self.read_legends()
        self.log("Step 3 — map regions and the source ledger")
        self.cut_regions()
        self.check_cancel()
        self.log("Step 6 — georeferencing")
        self.copy_test()
        self.georeference()
        return self
