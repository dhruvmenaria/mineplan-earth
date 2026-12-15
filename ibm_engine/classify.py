"""Steps 7-9: true geometry, classification through the resolution cascade, labels.

Cascade (first answer wins):
  pre-passes  trees, plantation blocks, dump/wall/M.S.Y. zones, survey station, bench mark, dip
  1   signature = a swatch in this plate's index                       HIGH
  1b  signature = a swatch in a sibling plate's index (same DXF)        MEDIUM, "not in this index"
  1t  template rule (rule library of this drafting template)            per rule
  2   layer name states the feature
  3   block name states the feature
  4   a label sits on it (3 m, or 12 m in the same colour)
  5   inside a resolved zone
  6   same colour + linetype as a resolved entity, <= 2 m
  -   UNRESOLVED-PRESERVED (nothing answered, or two answers fit equally)
"""
from __future__ import annotations

import collections
import math
import os
import re
import shutil
import tempfile

from ezdxf import bbox
from shapely.geometry import LineString, Point, Polygon

from .params import DEFAULT
from .plate_store import GeometryCache, LazyItem, PlateStore
from .util import (LINEAR_TYPES, polygons_of, ROMAN, ROMAN_INV, parse_year_label, entity_geoms, hatch_polygon, hkey, is_dashed,
                   linetype_class, linetype_of, norm, resolve_aci, rgb_of, safe_union)

LINEAR = ("LINE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ARC", "ELLIPSE")
SKIP_SWATCH_KEYS = {"LEASE", "GRID", "GEOCOORD"}


def _setf(it, feat, step, conf, note="", year=None, sub=None):
    it["feat"], it["step"], it["conf"], it["note"] = feat, step, conf, note
    if year is not None:
        it["year"] = year
    if sub is not None:
        it["sub"] = sub


class Classifier:
    def __init__(self, drawing, params=DEFAULT):
        self.D = drawing
        self.R = drawing.rules
        self.P = params
        self.items = {}
        self.labels = {}
        self.trees = {}
        self.zones = {}
        self.new_signatures = collections.Counter()
        self.ring_labels = {}
        self._decisions = collections.defaultdict(list)
        for d in self.R.get("decisions", []):
            if d.get("signature"):
                self._decisions[self._sig_key(d["signature"])].append(d)
        self.new_sig_handles = collections.defaultdict(list)
        # plate_store mode: item geometry on disk, one store per plate (docs/WITHIN_PLATE_INVENTORY.md)
        self.stores = {}
        self.cache = None
        self.pre_decisions = {}
        self.store_dir = None
        self._own_dir = None

    def _new_store(self, pk):
        if self.store_dir is None:
            self.store_dir = self._own_dir = tempfile.mkdtemp(prefix="mineplan-plates-")
        path = os.path.join(self.store_dir, f"plate_{len(self.stores) + 1}.sqlite")
        if self.cache is None:                       # one budget for every plate of this classifier (a batch)
            self.cache = GeometryCache(int(self.P.plate_store_cache_mb * 2 ** 20))
        S = self.stores[pk] = PlateStore(path, cache=self.cache)
        return S

    def close(self):
        """Release the plate stores: close every connection, then delete the temporary files and the store folder
        this classifier owns. Idempotent (success, failure and cancellation paths may each call it). Compact item
        fields stay readable. Returns the paths that could not be removed (a file still locked on Windows), which
        callers report instead of hiding."""
        left = []
        for S in self.stores.values():
            try:
                S.close()
            except Exception:
                pass
        for S in self.stores.values():
            if os.path.exists(S.path):
                try:
                    os.remove(S.path)
                except OSError:
                    left.append(S.path)
        if self._own_dir:
            shutil.rmtree(self._own_dir, ignore_errors=True)
            if os.path.exists(self._own_dir):
                left.append(self._own_dir)
            else:
                self._own_dir = None
        self.cleanup_left = left
        return left

    # ------------------------------------------------------------------ names
    def fname(self, plate, key):
        """Display name: this plate's own index label, else a sibling plate's, else the vocabulary name."""
        if key and key.startswith("LBL:"):
            lab = key[4:]
            for r in self.D.plates[plate]["legend_rows"]:
                if r["key"] == key:
                    return r["label"], True
            return lab, False
        for r in self.D.plates[plate]["legend_rows"]:
            if r["key"] == key:
                return r["label"], True
        for _, p in self.D.legend_plates():
            for r in p["legend_rows"]:
                if r["key"] == key:
                    return r["label"], False
        f = self.R["features"].get(key, {})
        return (f.get("names") or [key])[0], False

    def in_any_legend(self, key):
        return any(r["key"] == key for _, p in self.D.legend_plates() for r in p["legend_rows"])

    def role(self, key):
        if key and key.startswith("LBL:"):
            u = key[4:]
            if re.match(r"EXIST", u):
                return "existing"
            if re.search(r"\b(I|II|III|IV|V|\d)\s*(ST|ND|RD|TH)?\s*YEAR", u):
                return "year"
            return "proposed" if re.match(r"PROP", u) else "fixed"
        return self.R["features"].get(key, {}).get("role", "proposed")

    # ------------------------------------------------------------------ signatures
    @staticmethod
    def _sig_key(s):
        return (s.get("type"), s.get("layer"), s.get("aci"), s.get("true_color"), s.get("lt_class"),
                s.get("pattern"), s.get("block"))

    def _swatch_score(self, sig, sw):
        if sig["family"] != sw["family"]:
            if not ({sig["family"], sw["family"]} <= {"line", "circle"}):
                return 0
        if tuple(sig["rgb"]) != tuple(sw["rgb"]):
            return 0
        if sig["family"] == "hatch":
            if sig.get("pattern") != sw.get("pattern"):
                return 0
        elif sig["family"] == "insert":
            if sig.get("block") != sw.get("block"):
                return 0
        elif sig["lt_class"] != sw["lt_class"]:
            return 0
        score = 1
        if sig["type"] == sw["type"]:
            score += 1
        if sig["layer"] == sw["layer"]:
            score += 1
        return score

    def swatch_match(self, plate, it):
        """-> (key, step, conf, note, candidates). Only the main part of a swatch counts
        (short ticks / arrows of a line swatch are ignored); a closed symbol swatch only
        matches entities of about its own size."""
        sig = it["sig"]
        L = it["shape"].length if it["t"] != "HATCH" else 0.0

        def best_for(rows):
            by = collections.defaultdict(int)
            for r in rows:
                if r["key"] in SKIP_SWATCH_KEYS:
                    continue
                fams = {sw["family"] for sw in r["swatch"]}
                # a symbol swatch (point / circle / block part) only matches entities of about its own size
                symbol = bool(fams & {"point", "circle", "insert"}) or self.R["features"].get(r["key"], {}).get("geom") == "point"
                lens = [sw.get("len", 0) for sw in r["swatch"] if sw["family"] in ("line", "circle") and not (sw.get("frame") or sw.get("minor"))]
                mx = max(lens) if lens else 0
                for sw in r["swatch"]:
                    if sw["family"] in ("line", "circle"):
                        # the outline drawn round a hatch swatch is not the feature's own linework
                        if "hatch" in fams and it["t"] != "HATCH":
                            continue
                        # short ticks / arrows of a line swatch are not its main part
                        if mx and sw.get("len", 0) < 0.4 * mx:
                            continue
                        if symbol and it["t"] != "HATCH" and mx and L > 1.5 * mx:
                            continue
                        # a frame drawn round a composite symbol (block outline round tree symbols) is not matched on its own
                        if sw.get("frame") or sw.get("minor"):
                            continue
                    sc = self._swatch_score(sig, sw)
                    if sc > by[r["key"]]:
                        by[r["key"]] = sc
            by = {k: v for k, v in by.items() if v > 0}
            if not by:
                return None, []
            top = max(by.values())
            keys = sorted(k for k, v in by.items() if v == top)
            return (keys[0] if len(keys) == 1 else None), sorted(by, key=lambda k: -by[k])
        own = self.D.plates[plate]["legend_rows"]
        k, cands = best_for(own)
        if k:
            return k, "1", "HIGH", "signature matches this plate's index swatch", cands
        if cands:
            return None, "1", None, "matches several index swatches on this plate", cands
        sib = [r for pk, p in self.D.legend_plates() if pk != plate for r in p["legend_rows"]]
        k2, c2 = best_for(sib)
        if k2:
            plates = sorted({p["plate_no"] or pk for pk, p in self.D.legend_plates() if pk != plate
                             for r in p["legend_rows"] if r["key"] == k2})
            return k2, "1b", "MEDIUM", f"signature matches the index swatch of plate(s) {', '.join(plates)} — not in this index", c2
        return None, "1b", None, "matches index swatches of sibling plates with different meanings", c2

    # ------------------------------------------------------------------ human decisions (guide 8.2)
    def decision_for(self, pk, it):
        """A saved decision applies only inside its scope (this drawing by SHA-256, or the whole drafting
        template), only on the plate kinds it names, and never against this plate's own index: if the
        plate's index shows the same signature as a different feature, the index wins and it is logged."""
        kind = self.D.plates[pk]["kind"]
        for d in self._decisions.get(self._sig_key(it["sig"]), []):
            if d.get("scope") == "drawing" and d.get("source_sha256") != self.D.sha256:
                continue
            if d.get("plate_kinds") and kind not in d["plate_kinds"]:
                continue
            k, step, _, _, _ = self.swatch_match(pk, it)
            if k and step == "1" and k != d["feature"]:
                self.D.decide(13, pk, f'Rule-library decision ({d["feature"]}, by {d.get("by")}) conflicts with this plate\'s index '
                                      f'({self.fname(pk, k)[0]}) for {it["h"]} — the index is used', "🟡", it["h"])
                return None
            return d
        return None

    # ------------------------------------------------------------------ template rules
    def rule_match(self, plate, it, texts):
        for rule in self.R.get("signature_rules", []):
            w = rule["when"]
            if "type" in w and it["t"] not in w["type"]:
                continue
            if "aci" in w and it["aci"] not in w["aci"]:
                continue
            if "layer_re" in w and not re.search(w["layer_re"], it["layer"], re.I):
                continue
            if "linetype_re" in w and not re.search(w["linetype_re"], it["lt"], re.I):
                continue
            if "dashed" in w and is_dashed(it["lt"]) != w["dashed"]:
                continue
            if "hatch_pattern" in w and (it["t"] != "HATCH" or it["sig"].get("pattern") not in [x.upper() for x in w["hatch_pattern"]]):
                continue
            L = it["shape"].length if it["t"] != "HATCH" else 0
            if "min_length" in w and L * self.D.unit_to_m < w["min_length"]:
                continue
            if "max_length" in w and L * self.D.unit_to_m > w["max_length"]:
                continue
            if "near_text_re" in w:
                rx = re.compile(w["near_text_re"], re.I)
                S = self.stores.get(plate)
                if S is not None:
                    hit = any(rx.search(texts[S.texts[q]["i"]]["s"])
                              for _, q in S.texts_within(it["shape"], w.get("near_m", 5), strict=False))
                else:
                    hit = any(rx.search(t["s"]) and it["shape"].distance(Point(t["pos"])) <= w.get("near_m", 5) for t in texts)
                if not hit:
                    continue
            key = rule["feature"]
            if rule.get("require_legend", True) and not self.in_any_legend(key):
                continue
            in_idx = self.fname(plate, key)[1]
            conf = rule.get("conf", "MEDIUM") if in_idx else "MEDIUM"
            note = f'template rule {rule["id"]}: {rule.get("why", "")}' + ("" if in_idx else " — not in this index")
            return key, "1t", conf, note
        return None

    def build_item(self, pk, e, doc, decide, Item=dict):
        """One item of plate pk: identity, colours, signature, extracted geometry, shape and extraction status.
        Per entity only (no other entity is read), so it runs on the whole drawing or inside one extraction tile
        (large.py) with that tile's document. decide: where the item's decisions go (D.decide, or a collector
        replayed later in handle order)."""
        D = self.D
        it = Item({"h": e.dxf.handle, "t": e.dxftype(), "e": e, "layer": e.dxf.layer, "aci": resolve_aci(e, doc),
              "aci_raw": e.dxf.get("color", 256), "tc": e.dxf.get("true_color"), "lt": linetype_of(e, doc),
              "feat": None, "year": None, "step": None, "conf": None, "note": "", "sub": None, "cands": []})
        it["rgb"], it["col_src"] = rgb_of(e, doc)
        it["sig"] = D.signature(e)
        gi = D.geometry(e)                      # extract.py: native reader or the app's DXFExtractor
        it["geoms"], it["children"] = gi["geoms"], gi["children"]
        it["gstatus"], it["greason"] = gi["status"], gi["reason"]
        if e.dxftype() == "INSERT":
            it["block"] = e.dxf.name
            paths = [c.get("block_path") or "" for c in gi["children"]]
            it["nested"] = max((p.count("/") for p in paths), default=0)
            pts = [q for c in gi["children"] for q in c["pts"]]
            ins = e.dxf.insert
            it["center"] = (((min(x for x, _ in pts) + max(x for x, _ in pts)) / 2, (min(y for _, y in pts) + max(y for _, y in pts)) / 2)
                            if pts else (ins.x, ins.y))
        gs = []
        for k, g in it["geoms"]:
            if k in ("line", "ring") and len(g) >= 2:
                gs.append(LineString(g))
            elif k == "point":
                gs.append(Point(g[0]))
            elif k == "hatch":
                hp = hatch_polygon(g["rings"])
                if g.get("trimmed_edges"):
                    tr = g["trimmed_edges"]
                    decide(27, pk, f'{it["h"]} HATCH: {len(tr)} spline boundary edge(s) do not end at their loop\'s corners '
                                   f'(boundary path(s) {", ".join(str(i + 1) for i in sorted({p for p, _, _ in tr}))}; up to '
                                   f'{max(o for _, _, o in tr) * D.unit_to_m:.3f} m beyond them) — each loop uses its curve between its '
                                   f'own corners, as drawn by the neighbouring loops', "🟡", it["h"])
                if g.get("shared_curves"):
                    sc = g["shared_curves"]
                    decide(27, pk, f'{it["h"]} HATCH: {len(sc)} boundary curve(s) drawn identically by two adjacent boundary paths '
                                   f'(paths {", ".join(f"{a + 1}+{b + 1}" for a, b, _ in sc)}; {sum(l for _, _, l in sc) * D.unit_to_m:.2f} m) '
                                   f'are sampled once for both, so their shared boundary matches', "🟡", it["h"])
                if hp is not None:
                    # boundary pieces that enclose (almost) nothing — degenerate islands, slivers left by the
                    # island subtraction — are not written as polygons; disclosed on the item, never silent
                    minor = 0.01 * D.unit_to_m_inv ** 2
                    parts = polygons_of(hp)
                    keep = [q for q in parts if q.area >= minor]
                    if len(keep) < len(parts):
                        it["degenerate_parts"] = len(parts) - len(keep)
                        decide(26, pk, f'{it["h"]} HATCH: {len(parts) - len(keep)} boundary piece(s) enclose less than 0.01 m² '
                                         f'(degenerate) — not written as polygons; the hatched area keeps its real regions', "🟡", it["h"])
                        hp = safe_union(keep) if keep else None
                it["hpoly"] = hp
                if hp is not None:
                    gs.append(hp)
        for ch in it.get("children", []):
            if ch["kind"] == "text":
                gs.append(Point(ch["pts"][0]))
        if not gs and it["t"] == "INSERT":
            gs.append(Point(it["center"]))
        it["shape"] = safe_union(gs)
        st = it["gstatus"]
        if st == "zero":
            _setf(it, "EXCLUDED", "-", "HIGH", f'no extent: {it["greason"]} — nothing to draw (delete it in the DWG)')
            decide(16, pk, f'{it["h"]} {it["t"]} on layer "{it["layer"]}": {it["greason"]} — nothing to output', handle=it["h"])
        elif st == "unsupported":
            _setf(it, "UNSUPPORTED", "-", "LOW", f'{it["greason"]} — tool limitation: not drawn, listed for review')
            decide(17, pk, f'{it["h"]} {it["t"]} on layer "{it["layer"]}" is not supported by the converter — listed, not drawn', "🟡", it["h"])
        elif st == "policy":
            _setf(it, "EXCLUDED", "-", "HIGH", it["greason"])
        elif st == "error" or (not st.startswith("partial") and st != "ok" and not gs):
            _setf(it, "EXTRACTION_ERROR", "-", "LOW", f'geometry could not be read: {it["greason"]} — tool problem, output incomplete')
            decide(17, pk, f'{it["h"]} {it["t"]}: geometry could not be read ({it["greason"]})', "🔴", it["h"])
        elif st.startswith("partial"):
            # some block parts converted, others not: the converted parts are kept, the rest is disclosed
            it["partial"] = it["greason"]
            it["partial_kind"] = {"partial": "failed", "partial_unsupported": "unsupported", "partial_policy": "policy"}[st]
            decide(17, pk, f'{it["h"]} {it["t"]}: only part of the block was converted — {it["greason"]}',
                     "🔴" if it["partial_kind"] == "failed" else "🟡", it["h"])
        it["closed"] = any(k == "ring" or (k == "line" and len(g) > 3 and math.dist(g[0], g[-1]) < 1e-3) for k, g in it["geoms"])

        return it

    def _to_store(self, S, it):
        """plate_store mode: geometry to disk now, only the compact record stays in memory."""
        shape = dict.pop(it, "shape")
        heavy = {"geoms": dict.pop(it, "geoms"), "children": dict.pop(it, "children")}
        if dict.__contains__(it, "fine"):
            it["_fine"] = True
            heavy["fine"] = dict.pop(it, "fine")
        hp = None
        if dict.__contains__(it, "hpoly"):
            it["_hp"] = True
            hp = dict.pop(it, "hpoly")
        S.add_item(it, shape, heavy, hp)
        self.D.geom_cache.pop(it["h"], None)

    def add_prebuilt(self, pk, e, doc, fine_extractor):
        """Tiled extraction: build the item of a map entity read from an extraction tile straight into the plate's
        store. The source entity is not kept (its tile document is released); the fine geometry for the round-trip
        check is computed now and stored. Decisions are kept and replayed in handle order by classify()."""
        S = self.stores.get(pk) or self._new_store(pk)
        col = []
        it = self.build_item(pk, e, doc, lambda *a, **k: col.append((a, k)), LazyItem)
        it["fine"] = fine_extractor.geometry(e)
        it["e"] = None
        self._to_store(S, it)
        self.pre_decisions.setdefault(pk, []).append((hkey(it["h"]), col))

    def corner_pillars(self, pk):
        """-> {corner index of the plate's lease ring: name of the pillar placemark written at that corner}. Pillar
        placemarks are written at the printed coordinates (features.pillar_pms); a placemark belongs to the corner
        nearest to it on this plate, if that corner is within the pillar-letter distance."""
        D = self.D
        lv = D.plates[pk]["lease_ring"]
        lim = self.P.pillar_letter_to_vertex_m * D.unit_to_m_inv
        out = {}
        for name, s in getattr(D, "supplied", {}).items():
            if s.get("utm") is None or not lv:
                continue
            q = D.from_utm(pk, s["utm"])
            d, i = min((math.dist(q, v), i) for i, v in enumerate(lv))
            if d < lim:
                out.setdefault(i, name)
        return out

    # ------------------------------------------------------------------ classify one plate
    def classify(self, pk):
        D, P = self.D, self.P
        p = D.plates[pk]
        doc = D.doc
        u = D.unit_to_m_inv          # metres -> drawing units
        SR = self.R["structural"]
        yc = {a: y for a, y in D.year_colours.items()}
        kind = p["kind"]
        year_max = p.get("year") or max(yc.values() or [5])
        active = set(range(1, year_max + 1)) if kind == "year" else set(yc.values())
        lv = p["lease_ring"]
        texts = []
        for t in sorted(p["raw_text"], key=lambda e: hkey(e.dxf.handle)):
            texts.append({"e": t, "h": t.dxf.handle, "s": D.tstr(t), "pos": D.tpos(t), "aci": resolve_aci(t, doc),
                          "aci_raw": t.dxf.get("color", 256), "height": D.theight(t), "rot": t.dxf.get("rotation", 0),
                          "layer": t.dxf.layer})
        S = self.stores.get(pk) or (self._new_store(pk) if P.plate_store else None)
        if S is not None:
            for i, tx in enumerate(texts):
                S.add_text({"h": tx["h"], "pos": tx["pos"], "i": i})
        def setf(it, feat, step, conf, note="", year=None, sub=None):
            it["feat"], it["step"], it["conf"], it["note"] = feat, step, conf, note
            if year is not None:
                it["year"] = year
            if sub is not None:
                it["sub"] = sub

        def lines_of(it):
            return [LineString(g) for k, g in it["geoms"] if k in ("line", "ring") and len(g) >= 2]

        items = []
        dec = []
        for e in sorted(p["raw"], key=lambda e: hkey(e.dxf.handle)):
            if S is None:
                items.append(self.build_item(pk, e, doc, D.decide))
                continue
            col = []
            it = self.build_item(pk, e, doc, lambda *a, _c=col, **k: _c.append((a, k)), LazyItem)
            self._to_store(S, it)
            dec.append((hkey(it["h"]), col))
        if S is not None:
            # decisions in handle order, as the in-memory build loop makes them (tiles add theirs out of order)
            for _, col in sorted(dec + self.pre_decisions.pop(pk, []), key=lambda x: x[0]):
                for a_, k_ in col:
                    D.decide(*a_, **k_)
        if S is not None:
            S.freeze()
            items = S.items

        # ============================== pre-passes
        # trees
        crown_aci = set(SR.get("tree_crown_aci", [3]))
        trunk_aci = set(SR.get("tree_trunk_aci", [15]))
        def closed_small(it, acis, max_a=None):
            if it["t"] not in ("LWPOLYLINE", "POLYLINE", "CIRCLE") or it["aci"] not in acis:
                return False
            if not it["geoms"] or it["geoms"][0][0] != "ring":
                return False
            a = Polygon(it["geoms"][0][1]).area
            return max_a is None or a < max_a * u * u
        crowns = [it for it in items if closed_small(it, crown_aci, P.tree_crown_max_m2)]
        trunks = [it for it in items if closed_small(it, trunk_aci, P.tree_crown_max_m2)]
        trees, used = [], set()
        for c in crowns:
            cp = Polygon(c["geoms"][0][1]).centroid
            cand = [tr for tr in trunks if tr["h"] not in used]
            tr = min(cand, key=lambda x: (Polygon(x["geoms"][0][1]).centroid.distance(cp), hkey(x["h"]))) if cand else None
            if tr is not None and Polygon(tr["geoms"][0][1]).centroid.distance(cp) < P.tree_pair_m * u:
                used.add(tr["h"])
                b = safe_union([Polygon(c["geoms"][0][1]), Polygon(tr["geoms"][0][1])]).bounds
                trees.append({"crown": c, "trunk": tr, "pos": ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)})
            else:
                trees.append({"crown": c, "trunk": None, "pos": (cp.x, cp.y)})
                D.decide(15, pk, f"Tree crown {c['h']} has no trunk within {P.tree_pair_m:.0f} m — counted as one tree", handle=c["h"])
        for tr in trunks:
            if tr["h"] not in used:
                cp = Polygon(tr["geoms"][0][1]).centroid
                trees.append({"crown": None, "trunk": tr, "pos": (cp.x, cp.y)})
                D.decide(15, pk, f"Tree trunk {tr['h']} has no crown within {P.tree_pair_m:.0f} m — counted as one tree", handle=tr["h"])
        for i, tr in enumerate(trees):
            tr["id"] = i + 1
            for part in ("crown", "trunk"):
                if tr[part] is not None:
                    setf(tr[part], "PLANT", "1", "HIGH", f"tree symbol {part}", sub=("tree", i + 1))
        self.trees[pk] = trees
        # plantation blocks
        yr_texts = [t for t in texts if parse_year_label(t["s"])]
        yr_idx = {i for i, t in enumerate(texts) if parse_year_label(t["s"])}
        for it in items:
            if it["feat"] or it["t"] not in ("LWPOLYLINE", "POLYLINE") or it["aci"] not in yc:
                continue
            for k, g in it["geoms"]:
                if len(g) < 4:
                    continue
                gap = math.dist(g[0], g[-1])
                if gap > P.ring_gap_close_m * u:
                    continue
                poly = Polygon(g)
                if not (P.block_min_m2 * u * u < poly.area < P.block_max_m2 * u * u):
                    continue
                ntree = sum(1 for tr in trees if poly.contains(Point(tr["pos"])))
                if S is not None:
                    ytx = [texts[S.texts[q]["i"]] for q in S.texts_in(poly.buffer(1 * u), pred=lambda t: t["i"] in yr_idx)]
                else:
                    ytx = [t for t in yr_texts if poly.buffer(1 * u).contains(Point(t["pos"]))]
                if ntree == 0 and not ytx:
                    continue
                y = parse_year_label(ytx[0]["s"]) if ytx else yc.get(it["aci"])
                note = f'plantation block ({ntree} trees inside{", label " + ytx[0]["s"] if ytx else ""})'
                if gap > 1e-6:
                    note += f"; ring gap {gap * D.unit_to_m:.2f} m closed (Decision 8)"
                    D.decide(8, pk, f"Plantation block outline {it['h']} gap {gap * D.unit_to_m:.2f} m ≤ {P.ring_gap_close_m} m — closed to build its polygon", handle=it["h"])
                setf(it, "PLANT", "4", "HIGH", note, year=y, sub=("box", it["h"]))
                it["box_poly"] = poly
                break
        # zones
        hatch_by = collections.defaultdict(list)
        for it in items:
            if it["t"] == "HATCH" and it.get("hpoly") is not None:
                hatch_by[(it["sig"]["pattern"], it["aci"])].append(it)
        dump_pats = {x.upper() for x in SR.get("dump_hatch_patterns", ["AR-B88"])}
        dump_zone = {}
        for (pat, aci), lst in hatch_by.items():
            if pat in dump_pats:
                dump_zone[aci] = safe_union([x["hpoly"] for x in lst]).buffer(P.dump_zone_m * u)
        wall = safe_union([x["hpoly"] for (pat, a), lst in hatch_by.items() if pat in {q.upper() for q in SR.get("wall_hatch_patterns", [])} for x in lst])
        wall_zone = wall.buffer(P.wall_zone_m * u) if not wall.is_empty else None
        msy = safe_union([x["hpoly"] for (pat, a), lst in hatch_by.items() if pat in {q.upper() for q in SR.get("msy_hatch_patterns", [])} for x in lst])
        msy_zone = msy.buffer(P.msy_zone_m * u) if not msy.is_empty else None
        self.zones[pk] = {"dump": dump_zone, "wall": wall_zone, "msy": msy_zone}
        dip_texts = [t for t in texts if re.fullmatch(r"\d+\s*°", t["s"])]
        survey_pts = [it["shape"].centroid for it in items if it["t"] == "CIRCLE" and it["shape"].length < 5 * u]
        # bench-mark anchors: the pillar named in the BENCH MARK index entry, plus "B.M." texts
        bm_anchor = []
        for r in p["legend_rows"] + [r for _, q in D.legend_plates() for r in q["legend_rows"]]:
            if r["key"] == "BM":
                m = re.search(r"PILLAR\s*[-:]?\s*([A-Z]{1,2}|\d+)", r["label"], re.I)
                if m and m.group(1) in p["vertex_letters"]:
                    bm_anchor.append(Point(lv[p["vertex_letters"].index(m.group(1))]))
                break
        bm_anchor += [Point(t["pos"]) for t in texts if re.fullmatch(r"B\.?\s*M\.?", t["s"].strip(), re.I)]
        rl_rx = re.compile(self.R.get("rl_text", {}).get("re", r"^\d{3,4}$"))
        pit_aci = set(self.R.get("rl_text", {}).get("pit_aci", [7, 256]))
        black_rl = [Point(t["pos"]) for t in texts if rl_rx.match(t["s"]) and t["aci"] in pit_aci]
        block_kw = self.R.get("block_keywords", {})
        layer_kw = self.R.get("layer_keywords", {})

        # ============================== direct rules
        def ring_poly(it):
            for k, g in it["geoms"]:
                if k == "ring" or (len(g) > 3 and math.dist(g[0], g[-1]) < 1e-3):
                    return Polygon(g)
            return None

        # ---- phase A: hatches (pattern + colour against the index), so their zones can claim outlines
        for it in items:
            if it["feat"] or it["t"] != "HATCH":
                continue
            aci = it["aci"]
            pat = it["sig"].get("pattern")
            if pat in dump_pats and aci in yc and yc[aci] in active:
                setf(it, "REJECT", "1", "HIGH", f"{pat} hatch in the year-{ROMAN[yc[aci]]} index colour = PROP. MINERAL REJECT", year=yc[aci])
                continue
            k, step, conf, note, cands = self.swatch_match(pk, it)
            if k:
                setf(it, k, step, conf, note + f" ({pat}, ACI {aci})")
                continue
            it["cands"] = cands
            rm = self.rule_match(pk, it, texts)
            if rm:
                setf(it, *rm)
                continue
            # a hatch with a feature name written inside it
            if S is not None:
                hp_ = it.get("hpoly")
                in_hatch = [texts[S.texts[q]["i"]] for q in S.texts_in(hp_.buffer(0.5 * u))] if hp_ is not None else []
            else:
                in_hatch = texts
            for tx in in_hatch:
                if S is not None or (it.get("hpoly") is not None and it["hpoly"].buffer(0.5 * u).contains(Point(tx["pos"]))):
                    k2 = None
                    for rx, lp in [(re.compile(lp["re"], re.I), lp) for lp in self.R.get("label_patterns", [])]:
                        if rx.search(tx["s"]) and lp["feature"] in ("REJECT", "WATER", "MSY", "XDUMP"):
                            k2 = lp["feature"]
                            break
                    if k2:
                        setf(it, k2, "4", "MEDIUM", f'label "{tx["s"]}" written inside the hatch ({pat}, ACI {aci})'
                             + ("" if self.fname(pk, k2)[1] else " — not in this index"))
                        break
        hatch_feat = {}
        for it in items:
            if it["t"] == "HATCH" and it["feat"] and it.get("hpoly") is not None:
                hatch_feat.setdefault(it["aci"], it)

        # ---- phase B1: structural rules
        corner_pms = None
        for it in items:
            if it["feat"]:
                continue
            t, aci, lay, h, shp = it["t"], it["aci"], it["layer"], it["h"], it["shape"]
            if h == p["lease"]:
                setf(it, "LEASE", "1", "HIGH", "the plate's lease boundary (closed ring with a pillar letter at each corner)")
                continue
            if t == "POINT":
                pt = it["geoms"][0][1][0]
                dv, vi = min((math.dist(pt, v), i) for i, v in enumerate(lv))
                if dv < 0.5 * u:
                    if corner_pms is None:
                        corner_pms = self.corner_pillars(pk)
                    name = corner_pms.get(vi)
                    if name:
                        setf(it, "PILLARPT", "5", "HIGH", f'point on a lease corner ({dv * D.unit_to_m:.2f} m) — carried by the pillar placemark "{name}"')
                        it["carried_by"] = name
                    else:
                        setf(it, "PILLARPT", "5", "HIGH", f"point on lease corner {vi + 1} ({dv * D.unit_to_m:.2f} m) — no pillar "
                                                          "placemark at this corner (no printed coordinate there)")
                        it["no_placemark"] = True
                        D.decide(3, pk, f"Point {h} on lease corner {vi + 1}: no pillar placemark at this corner — not shown in the export", handle=h)
                    continue
            if survey_pts and t in ("LWPOLYLINE", "POINT", "CIRCLE") and min(sp.distance(shp) for sp in survey_pts) < P.survey_symbol_m * u \
                    and shp.length < 20 * u and self.in_any_legend("SURVEY"):
                setf(it, "SURVEY", "1", "HIGH" if self.fname(pk, "SURVEY")[1] else "MEDIUM", "part of the survey-station symbol (circle + triangle + point)")
                continue
            if bm_anchor and t in ("LINE", "LWPOLYLINE") and aci in (1, 58) and shp.length < 15 * u \
                    and min(a.distance(shp) for a in bm_anchor) < P.bm_m * u and self.in_any_legend("BM"):
                setf(it, "BM", "1", "HIGH" if aci == 1 else "MEDIUM",
                     "bench-mark symbol at the pillar named in the index" + ("" if aci == 1 else f"; colour ACI {aci} differs from the red swatch"))
                continue
            if dip_texts and aci in (1, 98) and t == "LWPOLYLINE" and shp.length < 8 * u \
                    and any(Point(d["pos"]).distance(shp) < P.dip_m * u for d in dip_texts) and self.in_any_legend("DIP"):
                setf(it, "DIP", "1", "HIGH" if aci == 1 else "MEDIUM",
                     "T-symbol beside a dip value" + ("" if aci == 1 else f"; colour ACI {aci} differs from the red swatch"))
                continue
            L = lines_of(it)
            # outline / slope lines inside a same-colour dump hatch zone
            zone = dump_zone.get(aci)
            if t in LINEAR and zone is not None and L and sum(l.intersection(zone).length for l in L) >= P.dump_line_inside * sum(l.length for l in L):
                par = hatch_feat.get(aci)
                y = yc.get(aci) if aci in yc else (par["year"] if par else None)
                if par is not None or (aci in yc and yc[aci] in active):
                    feat = par["feat"] if par is not None else "REJECT"
                    setf(it, feat, "5", "HIGH", f"outline / slope line of the same-colour {self.fname(pk, feat)[0]} hatch", year=y)
                    continue
            if t in LINEAR and zone is not None and L and sum(l.length for l in L) < 15 * u and shp.distance(zone) < 5 * u \
                    and (aci in hatch_feat or aci in yc) and kind != "year":
                par = hatch_feat.get(aci)
                feat = par["feat"] if par is not None else "REJECT"
                setf(it, feat, "5", "MEDIUM", f"short slope tick within 5 m of the same-colour {self.fname(pk, feat)[0]} hatch",
                     year=yc.get(aci) if aci in yc else (par["year"] if par else None))
                continue
            # year-colour linework
            ycol = yc.get(aci) if (aci in yc and yc[aci] in active) else None
            if t in LINEAR and ycol is not None:
                if kind == "closure":
                    if is_dashed(it["lt"]):
                        setf(it, "YWPL", "1", "HIGH", f"year-{ROMAN[ycol]} index colour, dashed = PROP. YEAR WISE PIT LIMIT", year=ycol)
                    else:
                        setf(it, "YWPL", "1", "MEDIUM", f"year-{ROMAN[ycol]} index colour; drawn solid while the pit-limit lines are dashed", year=ycol)
                    continue
                if kind == "year":
                    setf(it, "WORKING", "1", "HIGH", f"year-{ROMAN[ycol]} index colour = PROP. YEAR WISE WORKING ({ROMAN[ycol]})", year=ycol)
                    continue
            # INSERT blocks: swatch (same block) first, then block name
            if t == "INSERT":
                k, step, conf, note, cands = self.swatch_match(pk, it)
                if k:
                    setf(it, k, step, conf, note + f' (block "{it["block"]}")')
                    it["symbol"] = True             # the index shows this block as a symbol -> one point
                    continue
                hit = None
                for key, rx in block_kw.items():
                    if re.search(rx, it["block"], re.I):
                        hit = key
                        break
                if hit and hit != "GRID":
                    setf(it, hit, "3", "HIGH" if self.fname(pk, hit)[1] else "MEDIUM", f'block name "{it["block"]}" states the feature')
                    it["symbol"] = self.R["features"].get(hit, {}).get("geom") == "point"
                    continue
            if wall_zone is not None and t in ("LWPOLYLINE", "POLYLINE") and aci in (7, 256) and wall_zone.contains(shp) and self.in_any_legend("WALL"):
                setf(it, "WALL", "5", "HIGH", "black outline of the retaining-wall hatch")
                continue
            if msy_zone is not None and t in LINEAR and msy_zone.contains(shp) and self.in_any_legend("MSY") and not is_dashed(it["lt"]):
                setf(it, "MSY", "5", "HIGH", "outline around the M.S.Y. hatch")
                continue
            dk = self.decision_for(pk, it)
            if dk:
                scope = "this drawing" if dk.get("scope") == "drawing" else "drafting template"
                setf(it, dk["feature"], "1t", "HIGH" if self.fname(pk, dk["feature"])[1] else "MEDIUM",
                     f'rule-library decision by {dk.get("by", "?")} on {dk.get("date", "?")} (scope: {scope})')
                continue
            rm = self.rule_match(pk, it, texts)
            it["_rm"] = rm
            if rm and rm[0] in ("SECTION", "BARRIER", "PIT", "FYPL"):
                k, step, conf, note, cands = self.swatch_match(pk, it)
                if k == rm[0] and step == "1":
                    setf(it, k, step, conf, note + f" (template rule {rm[3].split(':')[0].replace('template rule ', '')} agrees)")
                else:
                    setf(it, *rm)
                continue

        # ---- closed rings named by a label inside them ("AREA OF WORKING 2.59 HECT"): smallest ring wins
        if S is None:
            rings = [(ring_poly(it), it) for it in items if not it["feat"] and it["t"] in LINEAR]
            rings = [(pg, it) for pg, it in rings if pg is not None and pg.is_valid]
        else:
            ring_ok = {it["_seq"] for it in items if not it["feat"] and it["t"] in LINEAR}

            def rings_at(pt):
                out = []
                for q in S.item_candidates(pt.bounds, 0.0):
                    if q in ring_ok:
                        pg = ring_poly(items[q])
                        if pg is not None and pg.is_valid:
                            out.append((pg, items[q]))
                return out
        for tx in texts:
            m = re.search(r"AREA\s*OF\s*(.+?)\s*([\d.]+)\s*HECT", tx["s"], re.I)
            if not m:
                continue
            pt_ = Point(tx["pos"])
            holders = [(pg.area, hkey(it["h"]), pg, it) for pg, it in (rings if S is None else rings_at(pt_))
                       if not it["feat"] and pg.contains(pt_)]
            if not holders:
                continue
            area, _, pg, it = min(holders, key=lambda x: (x[0], x[1]))
            what = m.group(1).strip()
            key = None
            for k2, f in self.R["features"].items():
                if f.get("label_re") and re.search(f["label_re"], what, re.I):
                    key = k2
                    break
            key = key or ("LBL:" + re.sub(r"\s+", " ", tx["s"]).strip().upper())
            calc = area * D.unit_to_m ** 2 / 10000
            lab_ha = float(m.group(2))
            ok = abs(calc - lab_ha) <= 0.01 + 0.005 * lab_ha
            setf(it, key, "4", "HIGH" if ok else "MEDIUM",
                 f'ring carries label "{tx["s"]}" — computed {calc:.4f} ha {"agrees" if ok else "DIFFERS"}')
            it["label_area"] = (lab_ha, calc, ok)
            it["ring_label"] = tx["h"]
            self.ring_labels.setdefault(pk, {})[tx["h"]] = it
            if not ok:
                D.decide(23, pk, f'Ring {it["h"]} labelled "{tx["s"]}" measures {calc:.4f} ha', "🟡", it["h"])
        for pg, ring_it in [(ring_poly(x), x) for x in items if dict.get(x, "ring_label")]:
            zone_r = pg.buffer(0.5 * u)
            if S is not None:
                inside = [items[q] for q in S.contained_in(
                    zone_r, pred=lambda r: not r["feat"] and r["t"] in LINEAR and r["aci"] == ring_it["aci"])]
            else:
                inside = items
            for it in inside:
                if it["feat"] or it["t"] not in LINEAR or it["aci"] != ring_it["aci"]:
                    continue
                if S is not None or zone_r.contains(it["shape"]):
                    setf(it, ring_it["feat"], "5", "MEDIUM", f'inside the labelled ring {ring_it["h"]} of the same colour', year=ring_it["year"])

        # ---- phase B2: generic index swatch, remaining template rules, layer names
        for it in items:
            if it["feat"]:
                continue
            t, lay = it["t"], it["layer"]
            if t not in ("HATCH", "INSERT"):
                k, step, conf, note, cands = self.swatch_match(pk, it)
                if k:
                    setf(it, k, step, conf, note)
                    continue
                it["cands"] = cands
            rm = it.get("_rm")
            if rm:
                setf(it, *rm)
                continue
            for key, rx in layer_kw.items():
                if lay != "0" and re.search(rx, lay, re.I):
                    setf(it, key, "2", "HIGH" if self.fname(pk, key)[1] else "MEDIUM", f'layer name "{lay}" states the feature')
                    break

        # ============================== cascade 4-6 for the rest
        resolved = [it for it in items if it["feat"] and it["feat"] not in ("EXCLUDED", "UNSUPPORTED", "EXTRACTION_ERROR")]
        rpos = {it["_seq"]: i for i, it in enumerate(resolved)} if S is not None else None

        def res_add(it):
            if rpos is not None:
                rpos[it["_seq"]] = len(resolved)
            resolved.append(it)

        def resolved_near(shp, d, feat):
            """Resolved items of a feature with distance < d, in resolution order (as the list filter)."""
            if S is None:
                return [o for o in resolved if o["feat"] == feat and o["shape"].distance(shp) < d]
            hits = S.within(shp, d, strict=True, pred=lambda r: r["feat"] == feat and r["_seq"] in rpos)
            return [items[q] for q in sorted((q for _, q in hits), key=lambda q: rpos[q])]
        lab_pats = [(re.compile(lp["re"], re.I), lp) for lp in self.R.get("label_patterns", [])]
        BLACK = (7, 256, 0)

        def kin(it):
            if S is not None:
                def ok(o):
                    return (o is not it and o["_seq"] in rpos and o["feat"] not in ("PILLARPT", "LEASE")
                            and o["aci_raw"] == it["aci_raw"] and o["aci"] == it["aci"] and o["lt"].upper() == it["lt"].upper()
                            and o["t"] in LINEAR_TYPES and it["t"] in LINEAR_TYPES and (o["t"] == "SPLINE") == (it["t"] == "SPLINE"))
                hit = S.nearest(it["shape"], P.kinship_m * u, strict=False, pred=ok)
                return (hit[0], items[hit[1]]) if hit else None
            best = None
            for o in resolved:
                if o is it or o["feat"] in ("PILLARPT", "LEASE"):
                    continue
                if not (o["aci_raw"] == it["aci_raw"] and o["aci"] == it["aci"] and o["lt"].upper() == it["lt"].upper()
                        and o["t"] in LINEAR_TYPES and it["t"] in LINEAR_TYPES
                        and (o["t"] == "SPLINE") == (it["t"] == "SPLINE")):
                    continue
                d = o["shape"].distance(it["shape"])
                if d <= P.kinship_m * u and (best is None or d < best[0] or (d == best[0] and hkey(o["h"]) < hkey(best[1]["h"]))):
                    best = (d, o)
            return best
        changed = True
        while changed:
            changed = False
            for it in items:
                if it["feat"]:
                    continue
                shp = it["shape"]
                # pit outline pieces first: black solid splines touching a pit piece / beside an existing-pit RL
                if it["t"] == "SPLINE" and it["aci"] in BLACK and not is_dashed(it["lt"]):
                    near = resolved_near(shp, 0.3 * u, "PIT")
                    if near:
                        setf(it, "PIT", "6", "MEDIUM", f'black outline piece joined to pit outline {near[0]["h"]}')
                        res_add(it)
                        changed = True
                        continue
                # 4 — attached label (the long same-colour reach is not used for black/white;
                #     a point-feature label such as "PBH-2" only names a small symbol)
                lab = None
                small = it["shape"].length * D.unit_to_m <= 20 if it["t"] != "HATCH" else True
                if S is not None:
                    cand = [(dd, texts[S.texts[q]["i"]]) for dd, q in
                            S.texts_within(shp, max(P.label_m, P.label_same_colour_m) * u, strict=True)]
                else:
                    cand = ((shp.distance(Point(tx["pos"])), tx) for tx in texts)
                for dd, tx in cand:
                    same = tx["aci"] == it["aci"] and it["aci"] not in BLACK
                    if dd < P.label_m * u or (dd < P.label_same_colour_m * u and same):
                        for rx, lp in lab_pats:
                            if rx.search(tx["s"]) and lp["feature"] not in ("SECTION", "DIP", "PIT", "PLANT") and lp.get("kind") != "year_reject" \
                                    and (small or self.R["features"].get(lp["feature"], {}).get("geom") != "point"):
                                lab = (lp["feature"], tx["s"], dd)
                                break
                    if lab:
                        break
                if lab:
                    setf(it, lab[0], "4", "MEDIUM", f'label "{lab[1]}" {lab[2] * D.unit_to_m:.1f} m away')
                    res_add(it)
                    changed = True
                    continue
                # 5 — containment in a dump zone of another colour
                if it["t"] in LINEAR:
                    for aci_z, z in sorted(dump_zone.items()):
                        if z.contains(shp):
                            par = [o for o in resolved if o["t"] == "HATCH" and o["aci"] == aci_z and o["feat"]]
                            if par:
                                setf(it, par[0]["feat"], "5", "MEDIUM",
                                     f'inside the zone of hatch {par[0]["h"]} ({self.fname(pk, par[0]["feat"])[0]}); colour ACI {it["aci"]} differs',
                                     year=par[0]["year"])
                                res_add(it)
                                changed = True
                                break
                    if it["feat"]:
                        continue
                if it["t"] == "HATCH" and S is not None:
                    ihp = it.get("hpoly")
                    sib = [] if ihp is None else [items[q] for _, q in S.within(
                        ihp, P.kinship_m * u, strict=False, of="hpoly",
                        pred=lambda o: o["_seq"] in rpos and o["t"] == "HATCH" and o["feat"]
                        and o["sig"].get("pattern") == it["sig"].get("pattern") and o["aci"] == it["aci"])]
                elif it["t"] == "HATCH":
                    sib = [o for o in resolved if o["t"] == "HATCH" and o["feat"] and o["sig"].get("pattern") == it["sig"].get("pattern")
                           and o["aci"] == it["aci"] and o.get("hpoly") is not None and it.get("hpoly") is not None
                           and o["hpoly"].distance(it["hpoly"]) <= P.kinship_m * u]
                if it["t"] == "HATCH":
                    if sib:
                        o = min(sib, key=lambda x: hkey(x["h"]))
                        setf(it, o["feat"], "6", "MEDIUM", f'same hatch pattern + colour as {o["h"]} ({self.fname(pk, o["feat"])[0]}), adjacent', year=o["year"])
                        res_add(it)
                        changed = True
                        continue
                # 6 — kinship
                k6 = kin(it)
                if k6:
                    o = k6[1]
                    setf(it, o["feat"], "6", "MEDIUM", f'same colour + linetype as {o["h"]} ({self.fname(pk, o["feat"])[0]}), {k6[0] * D.unit_to_m:.2f} m away', year=o["year"])
                    res_add(it)
                    changed = True
                    continue
                if it["aci"] == 9 and it["t"] in LINEAR:
                    near = resolved_near(shp, 4 * u, "XDUMP")
                    if near:
                        setf(it, "XDUMP", "6", "LOW", f'grey slope tick beside existing dump {near[0]["h"]}; colour differs from the brown swatch')
                        res_add(it)
                        changed = True
                        continue
                if it["t"] == "SPLINE" and it["aci"] in BLACK and not is_dashed(it["lt"]):
                    rl = [q for q in black_rl if q.distance(shp) < 8 * u]
                    if rl and self.in_any_legend("PIT"):
                        setf(it, "PIT", "4", "MEDIUM", f"black outline with an existing-pit RL label {rl[0].distance(shp) * D.unit_to_m:.1f} m away")
                        res_add(it)
                        changed = True
                        continue
        # year from the index colour for year features (year and closure plates only — on layout / conceptual
        # plans an outline belongs to the dump it outlines, whose year comes from its hatch / label)
        for it in items:
            if kind in ("year", "closure") and it["feat"] in ("REJECT", "WORKING", "YWPL", "PLANT") and not it["year"] and it["aci"] in yc \
                    and not (it.get("sub") and it["sub"][0] == "tree"):
                it["year"] = yc[it["aci"]]
        # an INSERT is drawn as one point only for a recognised symbol (index swatch, point feature);
        # every other block keeps its full geometry (roads, boundaries, whole maps inside blocks)
        for it in items:
            if it["t"] == "INSERT":
                it["symbol"] = bool(it.get("symbol")) or self.R["features"].get(it["feat"] or "", {}).get("geom") == "point"
        for it in items:
            if not it["feat"]:
                cands = [c for c in it.get("cands", []) if c not in SKIP_SWATCH_KEYS]
                if len(cands) > 1:
                    names = [self.fname(pk, c)[0] for c in cands]
                    setf(it, "UNRESOLVED", "-", "LOW", "two or more index meanings fit: " + " / ".join(names))
                    D.decide(13, pk, f'{it["h"]} {it["t"]} ACI {it["aci"]} {it["lt"]}: candidates {names} — kept, not guessed', handle=it["h"])
                else:
                    setf(it, "UNRESOLVED", "-", "LOW", "resolution cascade exhausted")
                    D.decide(12, pk, f'{it["h"]} {it["t"]} ACI {it["aci"]} {it["lt"]} — cascade exhausted, kept under layer "{it["layer"]}"', handle=it["h"])
                key = (it["t"], it["layer"], it["aci"], it["sig"].get("true_color"), it["sig"]["lt_class"],
                       it["sig"].get("pattern"), it["sig"].get("block"))
                self.new_signatures[key] += 1
                self.new_sig_handles[key].append((pk, it["h"]))
        self.items[pk] = items
        self.classify_labels(pk, texts, items, bm_anchor)

    # ------------------------------------------------------------------ step 9 labels
    def classify_labels(self, pk, texts, items, bm_anchor):
        D, P = self.D, self.P
        p = D.plates[pk]
        u = D.unit_to_m_inv
        yc = D.year_colours
        kind = p["kind"]
        lv = p["lease_ring"]
        rlc = self.R.get("rl_text", {})
        rl_rx = re.compile(rlc.get("re", r"^\d{3,4}$"))
        name_rx = re.compile(self.R["structural"].get("pillar_name_re", r"^[A-Z]$"))
        lab_pats = [(re.compile(lp["re"], re.I), lp) for lp in self.R.get("label_patterns", [])]
        excl_rx = re.compile(self.R["structural"].get("exclude_text_re", r"$^"))
        pillar_texts = set(p.get("pillar_texts", []))
        # A single letter beside a lease corner is a pillar letter only if it is the letter of that corner, and it is
        # carried by a pillar placemark only if a placemark of that name is written (features.pillar_pms).
        vletters = list(p.get("vertex_letters") or [])
        pillar_names = {n for n, s in getattr(D, "supplied", {}).items() if s.get("utm") is not None}
        corr = getattr(D, "corr", {}) or {}
        letter_lim = P.pillar_letter_to_vertex_m * u
        # a letter that is not its corner's pillar letter is read by the label rules only when its primed partner
        # (same layer and height, as section-line ends are drawn) is on this plate; otherwise it is kept for review
        primed = {}
        for t in texts:
            if t["s"].endswith("'"):
                primed.setdefault((t["s"][:-1], t["layer"], round(t["height"] or 0, 3)), t["h"])
        labs = []
        S = self.stores.get(pk)

        def pillar_letter(s, pos):
            """-> None (not beside a corner), ("carried", note), ("no placemark", note) or ("not a corner letter", note)."""
            near = sorted((math.dist(pos, v), i) for i, v in enumerate(lv) if math.dist(pos, v) < letter_lim)
            if not near:
                return None
            if any(i < len(vletters) and vletters[i] == s for _, i in near):
                if s in pillar_names:
                    return "carried", "pillar letter — carried by the pillar placemark"
                other = corr.get(s)
                why = (f'the pillar placemark at this corner is named "{other}" after its printed coordinate'
                       if other and other != s else "no printed coordinate names this corner")
                return "no placemark", f'pillar letter of a lease corner — no pillar placemark is named "{s}" ({why})'
            d, i = near[0]
            corner = vletters[i] if i < len(vletters) and vletters[i] else None
            where = f'lease corner {i + 1}, lettered "{corner}"' if corner else f"lease corner {i + 1}"
            return "not a corner letter", (f'not a pillar letter: {d * D.unit_to_m:.1f} m from {where}, and no pillar '
                                           f'placemark is named "{s}"')

        def near_feat(pos, feats, maxd):
            if S is not None:
                hit = S.nearest(Point(pos), maxd, strict=False, pred=lambda r: r["feat"] in feats)
                return (hit[0], items[hit[1]]) if hit else None
            best = None
            for it in items:
                if it["feat"] in feats:
                    d = it["shape"].distance(Point(pos))
                    if d <= maxd and (best is None or d < best[0]):
                        best = (d, it)
            return best
        for tx in texts:
            s, aci, pos = tx["s"], tx["aci"], tx["pos"]
            lab = {"h": tx["h"], "s": s, "pos": pos, "aci": aci, "rgb": rgb_of(tx["e"], D.doc)[0], "layer": tx["layer"],
                   "feat": None, "year": None, "note": "", "height": tx["height"], "rot": tx["rot"], "conf": "HIGH", "kind": None}
            ring_it = self.ring_labels.get(pk, {}).get(tx["h"])
            pl = pillar_letter(s, pos) if ring_it is None and tx["h"] not in pillar_texts and name_rx.match(s) else None
            partner = (primed.get((s, tx["layer"], round(tx["height"] or 0, 3)))
                       if pl and pl[0] == "not a corner letter" else None)
            if ring_it is not None:
                lab.update(feat=ring_it["feat"], note=f'label of ring {ring_it["h"]}')
            elif tx["h"] in pillar_texts:
                lab.update(feat="PILLARTXT", note="pillar geo-coordinate text — used for the pillar placemarks, not drawn as map text")
            elif pl and pl[0] == "carried":
                lab.update(feat="PILLARTXT", note=pl[1], carried_by=s)
            elif pl and pl[0] == "no placemark":
                lab.update(feat="PILLARTXT", note=pl[1], no_placemark=True)
                D.decide(3, pk, f'Text {tx["h"]} "{s}": {pl[1]} — not shown in the export', handle=tx["h"])
            elif pl and partner is None:
                # beside a corner but not its letter, and no partner: ambiguous by construction (a pillar letter is what
                # it resembles), so it is kept for review instead of being given a category by the single-letter patterns
                lab.update(feat="UNRESOLVED", conf="LOW", note=f"single letter beside a lease corner, {pl[1]}; kept for review")
                D.decide(12, pk, f'Text {tx["h"]} "{s}" (ACI {aci}): {pl[1]} — kept under layer "{tx["layer"]}" for review', handle=tx["h"])
            elif excl_rx.match(s):
                lab.update(feat="EXCLUDED", note="grid text — left out (standing rule)")
            elif bm_anchor and re.fullmatch(r"(B\.?|M\.?|B\.?\s*M\.?|\d{3,4}(\.\d+)?)", s.strip()) and aci in (1, 58) \
                    and min(a.distance(Point(pos)) for a in bm_anchor) < 8 * u:
                lab.update(feat="BM")
            else:
                for rx, lp in lab_pats:
                    if not rx.search(s.strip()):
                        continue
                    if lp.get("aci") and aci not in lp["aci"]:
                        continue
                    lab["feat"] = lp["feature"]
                    lab["kind"] = lp.get("kind")
                    if lp.get("kind") == "year_block":
                        lab["year"] = parse_year_label(s)
                        if lab["year"] is None:
                            lab["note"] = "year label not readable — year left empty"
                    if lp.get("kind") == "year_reject":
                        m = re.search(r"PROP\.?\s+(I|II|III|IV|V|VI|VII|VIII|IX|X)\s+YEAR", s, re.I)
                        lab["year"] = ROMAN_INV.get(m.group(1).upper()) if m else None
                    break
                if lab["feat"] is None and rl_rx.match(s.strip()):
                    if aci in rlc.get("contour_aci", [42]):
                        lab.update(feat="CONTOUR", note="contour value (the plate shows contour values as text)")
                    elif aci in yc and kind == "year":
                        lab.update(feat="WORKING", year=yc[aci], note="bench RL")
                    elif aci in yc and kind == "closure":
                        lab.update(feat="YWPL", year=yc[aci], note="bench RL")
                    elif aci in rlc.get("dump_aci", [23, 9]):
                        lab.update(feat="XDUMP", note="dump RL")
                    elif aci in rlc.get("road_aci", [8]):
                        nf = near_feat(pos, ("ROAD",), 8 * u)
                        if nf:
                            lab.update(feat="ROAD", note="RL beside the road")
                    elif aci in rlc.get("pit_aci", [7, 256]):
                        nf = near_feat(pos, ("PIT",), P.orphan_pit_rl_m * u)
                        if nf:
                            lab.update(feat="PIT", kind="rl", note="existing pit RL")
                        elif self.in_any_legend("PIT"):
                            lab.update(feat="PIT", kind="rl_orphan", conf="LOW",
                                       note="black RL text (existing-pit level style); its pit outline is not drawn on this plate")
                            D.decide(23, pk, f'Text {tx["h"]} "{s}" is a black RL with no pit outline within {P.orphan_pit_rl_m:.0f} m — kept under EXIST. PIT labels (LOW)', handle=tx["h"])
            if lab["feat"] is None and S is not None:
                hit = S.nearest(Point(pos), P.text_fallback_m * u, strict=True,
                                pred=lambda r: r["feat"] not in (None, "UNRESOLVED", "PILLARPT", "LEASE") and r["aci"] == aci)
                best = (hit[0], items[hit[1]]) if hit else None
            if lab["feat"] is None:
                best = None if S is None else best
                for it in (items if S is None else ()):
                    if it["feat"] in (None, "UNRESOLVED", "PILLARPT", "LEASE") or it["aci"] != aci:
                        continue
                    d = it["shape"].distance(Point(pos))
                    if d < P.text_fallback_m * u and (best is None or d < best[0]):
                        best = (d, it)
                if best:
                    lab.update(feat=best[1]["feat"], year=best[1]["year"], conf="MEDIUM",
                               note=f'label beside {best[1]["h"]} (same colour, {best[0] * D.unit_to_m:.1f} m)')
                else:
                    lab.update(feat="UNRESOLVED", conf="LOW", note="text not attributable to a feature")
                    D.decide(12, pk, f'Text {tx["h"]} "{s}" (ACI {aci}) not attributable — kept under layer "{tx["layer"]}"', handle=tx["h"])
            if partner is not None:
                what = "read as a section-line end" if lab["kind"] == "section_end" else "classified by the label rules"
                lab["note"] = "; ".join(x for x in (lab["note"], f'{pl[1]}; its partner "{s}\'" ({partner}) is on this plate — {what}') if x)
            labs.append(lab)
        self.labels[pk] = labs

    def run(self, log=print):
        for pk in self.D.plates:
            if hasattr(self.D, "check_cancel"):
                self.D.check_cancel()
            log(f"Steps 7–9 — {self.D.plates[pk]['title']}")
            self.classify(pk)
        return self
