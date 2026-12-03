"""Steps 10-11: build placemarks and the folder tree of each plate.

Every placemark carries the DXF handle(s) it came from, or is marked [DERIVED] (a region fully
enclosed by source lines — nothing extended, nothing closed) or comes from a printed pillar
coordinate. Nothing else is created.
"""
from __future__ import annotations

import collections
import math
import re

import numpy as np
from shapely.geometry import GeometryCollection, LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.ops import polygonize, snap

from .params import DEFAULT
from .util import ROMAN, clean_polys, dd2dms, parse_year_label, polygons_of, safe_union

ICON_TREE = "http://maps.google.com/mapfiles/kml/shapes/parks.png"
ICON_PILLAR = "http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png"
ICON_POINT = "http://maps.google.com/mapfiles/kml/shapes/placemark_square.png"

SKIP_FOLDER = {"LEASE", "PILLARPT", "PILLARTXT", "EXCLUDED", "GRID", "GEOCOORD", None, "UNRESOLVED"}


def F(name, desc="", children=None, pms=None, open_=0):
    return {"name": name, "desc": desc, "children": children or [], "pms": pms or [], "open": open_}


def PM(name, geom, plate, style, desc="", kind="feat", extra=None):
    d = {"name": name, "geom": geom, "plate": plate, "style": style, "desc": desc, "kind": kind}
    if extra:
        d.update(extra)
    return d


def walk(f, path=()):
    p = path + (f["name"],)
    for pm in f["pms"]:
        yield p, pm
    for c in f["children"]:
        yield from walk(c, p)


def placemark_index(tree):
    """What the checks and the traceability need from a written plate tree: (source handle, folder path) of every
    source placemark (derived ones excluded), in tree order. Kept instead of the tree, which holds the plate's whole
    geometry, so a batch of several plates does not keep every plate's geometry until its checks."""
    return [(h, " / ".join(path[1:])) for path, pm in walk(tree) if not pm.get("derived") for h in pm.get("handles", [])]


class Builder:
    def __init__(self, drawing, classifier, params=DEFAULT):
        self.D = drawing
        self.C = classifier
        self.P = params
        self.u = drawing.unit_to_m_inv          # metres -> drawing units
        self.derived = collections.defaultdict(dict)
        self.year_aci = {}
        for aci, y in sorted(drawing.year_colours.items()):
            self.year_aci.setdefault(y, aci)

    # ---------------------------------------------------------------- generic placemarks
    def item_desc(self, it, extra=""):
        rows = [("Source", f'DXF handle {it["h"]}, {it["t"]}, layer "{it["layer"]}"'),
                ("Colour", f'{it["col_src"]} → RGB ({it["rgb"][0]}, {it["rgb"][1]}, {it["rgb"][2]})'),
                ("Linetype", it["lt"]),
                ("Resolution", f'cascade step {it["step"]} · confidence {it["conf"]}'),
                ("Why", it["note"])]
        if it.get("year"):
            rows.append(("Year", ROMAN.get(it["year"], it["year"])))
        if extra:
            rows.append(("Note", extra))
        return rows

    def item_pms(self, pk, it, name):
        out = []
        if it.get("t") == "INSERT":
            note = f'block "{it["block"]}" ({it.get("nested", 0)} nested block level(s))' + (f'; NOT converted: {it["partial"]}' if it.get("partial") else "")
            if it.get("symbol") or not it.get("children"):
                return [PM(name, ("Point", it["center"]), pk, ("icon", it["rgb"], ICON_POINT),
                           self.item_desc(it, note + " — recognised symbol: one point at the centre of the block geometry"),
                           extra={"handles": [it["h"]], "symbol_of": it["h"]})]
            for ch in it["children"]:
                rgb = ch["rgb"] or it["rgb"]
                d = self.item_desc(it, note + " — block geometry kept part by part")
                d[1] = ("Colour", f'block part ACI {ch.get("aci")} → RGB ({rgb[0]}, {rgb[1]}, {rgb[2]})')
                d.append(("Block part", f'{ch.get("type")} {ch.get("handle") or ""} in {ch.get("block_path") or it["block"]}, layer "{ch.get("layer")}", linetype {ch.get("lt")}'))
                ex = {"handles": [it["h"]]}
                if ch["kind"] == "text":
                    out.append(PM(ch["text"] or "(empty text)", ("Point", ch["pts"][0]), pk, ("label", rgb), d, kind="label", extra=ex))
                elif ch["kind"] in ("poly", "ring") and len(ch["pts"]) >= 4:
                    q = Polygon(ch["pts"], ch.get("holes") or [])
                    out.append(PM(name, ("Polygon", list(q.exterior.coords), [list(r.coords) for r in q.interiors]), pk, ("poly", rgb), d,
                                  extra=dict(ex, area_src=q)))
                elif ch["kind"] in ("line", "ring") and len(ch["pts"]) >= 2:
                    out.append(PM(name, ("LineString", ch["pts"]), pk, ("line", rgb), d, extra=ex))
                elif ch["kind"] == "point":
                    out.append(PM(name, ("Point", ch["pts"][0]), pk, ("icon", rgb, ICON_POINT), d, extra=ex))
            return out
        for k, g in it["geoms"]:
            if k == "ring" and len(g) >= 4:
                poly = Polygon(g)
                out.append(PM(name, ("Polygon", list(poly.exterior.coords), []), pk, ("poly", it["rgb"]), self.item_desc(it),
                              extra={"area_src": poly, "handles": [it["h"]]}))
            elif k == "line" and len(g) >= 2:
                out.append(PM(name, ("LineString", g), pk, ("line", it["rgb"]), self.item_desc(it), extra={"handles": [it["h"]]}))
            elif k == "point":
                out.append(PM(name, ("Point", g[0]), pk, ("icon", it["rgb"], ICON_POINT), self.item_desc(it), extra={"handles": [it["h"]]}))
            elif k == "hatch":
                hp = it.get("hpoly")
                d = self.item_desc(it, f'hatch pattern {g["pattern"]}, angle {g.get("angle", 0):.1f}°, scale {g.get("scale", 1)}, '
                                       f'definition angles {g.get("def_angles")}, line spacing {g.get("def_spacing")}')
                if hp is not None and not hp.is_empty:
                    for q in polygons_of(hp):
                        out.append(PM(name, ("Polygon", list(q.exterior.coords), [list(r.coords) for r in q.interiors]), pk,
                                      ("poly", it["rgb"]), d, extra={"area_src": q, "handles": [it["h"]]}))
                if g.get("pattern_lines"):
                    out.append(PM(name + " – hatch pattern", ("MultiLine", [list(s) for s in g["pattern_lines"]]), pk,
                                  ("hline", it["rgb"]), d, kind="pattern", extra={"handles": [it["h"]]}))
        return out

    def label_pm(self, pk, lab):
        rows = [("Source", f'DXF text handle {lab["h"]}'), ("Text", lab["s"])]
        if lab.get("note"):
            rows.append(("Note", lab["note"]))
        return PM(lab["s"], ("Point", lab["pos"]), pk, ("label", lab["rgb"]), rows, kind="label", extra={"handles": [lab["h"]]})

    # ---------------------------------------------------------------- snapping helper
    def _snapped(self, ls):
        out = []
        tol = self.P.snap_m * self.u
        for i, l in enumerate(ls):
            others = [o for j, o in enumerate(ls) if j != i and o.distance(l) < tol]
            out.append(snap(l, MultiLineString(others), tol) if others else l)
        return out

    # ---------------------------------------------------------------- derived: working polygons
    def working_polygons(self, pk):
        """C_N = regions enclosed by the year <= N working lines on this plate (ends within snap_m
        snapped; nothing extended or closed). Working_N = C_N - C_(N-1). A year that adds (almost) no
        plan area because it lies inside an earlier footprint (deepening) uses its own closed rings."""
        if "working" in self.derived[pk]:
            return self.derived[pk]["working"]
        items = self.C.items[pk]
        u2 = self.u * self.u
        years = sorted({it["year"] for it in items if it["feat"] == "WORKING" and it["year"]})
        res, info, prev = {}, {}, GeometryCollection()

        def lines_upto(N):
            return self._snapped([LineString(g) for it in items if it["feat"] == "WORKING" and it["year"] and it["year"] <= N
                                  for kk, g in it["geoms"] if kk in ("line", "ring") and len(g) >= 2])
        for N in years:
            faces = [f for f in polygonize(safe_union(lines_upto(N))) if f.area > 1.0 * u2]
            C = safe_union(faces)
            new = C.difference(prev).buffer(0) if not prev.is_empty else C
            parts = [g for g in polygons_of(new) if g.area > 1.0 * u2]
            own_items = [it for it in items if it["feat"] == "WORKING" and it["year"] == N]
            own = [Polygon(g) for it in own_items
                   for kk, g in it["geoms"] if (kk == "ring" or (len(g) > 3 and math.dist(g[0], g[-1]) < 0.01 * self.u))]
            own_area = sum(o.area for o in own)
            method = "new enclosed area"
            derived = True
            if own_items and all(it.get("closed") for it in own_items) and own:
                # the drafter drew this year as closed polygon(s): use them as drawn, nothing is derived
                parts = [o for o in own if o.area > 1.0 * u2]
                method = "drawn closed polygon(s) — used as drawn, not derived"
                derived = False
            elif own and sum(q.area for q in parts) < self.P.deepening_fraction * own_area:
                parts = [o for o in own if o.area > 1.0 * u2]
                method = "own closed ring(s) — lies inside an earlier year footprint (deepening), overlaps earlier year"
                self.D.decide(23, pk, f"Year {ROMAN[N]} working adds almost no new plan area (deepening) — its own closed ring is used and overlaps earlier years")
            parts = clean_polys(parts, self.u)
            w = MultiPolygon(parts) if len(parts) > 1 else (parts[0] if parts else GeometryCollection())
            res[N] = w
            info[N] = {"faces": len(faces), "method": method, "derived": derived, "new_area_du": sum(q.area for q in parts),
                       "own_ring_area_du": own_area, "cum_area_du": C.area,
                       "handles": sorted({it["h"] for it in items if it["feat"] == "WORKING" and it["year"] == N})}
            C = safe_union([C] + parts) if not derived else C
            prev = safe_union([prev, C]) if not prev.is_empty else C
        self.derived[pk]["working"] = res
        self.derived[pk]["working_info"] = info
        self.derived[pk]["working_cum"] = prev
        return res

    # ---------------------------------------------------------------- derived: pit groups
    def pit_groups(self, pk):
        if "pits" in self.derived[pk]:
            return self.derived[pk]["pits"]
        pits = [it for it in self.C.items[pk] if it["feat"] == "PIT"]
        n = len(pits)
        parent = list(range(n))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        join = self.P.pit_join_m * self.u
        for i in range(n):
            for j in range(i + 1, n):
                if pits[i]["shape"].distance(pits[j]["shape"]) < join:
                    parent[find(i)] = find(j)
        groups = collections.defaultdict(list)
        for i in range(n):
            groups[find(i)].append(pits[i])
        labels = self.C.labels[pk]
        names = [l for l in labels if l["feat"] == "PIT" and l.get("kind") == "pitname"]
        rl_labs = [l for l in labels if l["feat"] == "PIT" and l.get("kind") in ("rl", "rl_orphan")]
        other_labs = [l for l in labels if l["feat"] == "PIT" and l.get("kind") not in ("pitname", "rl", "rl_orphan")]
        out = []
        for mem in sorted(groups.values(), key=lambda m: (-sum(x["shape"].length for x in m), min(x["h"] for x in m))):
            ls = [LineString(g) for it in mem for k, g in it["geoms"] if k in ("line", "ring") and len(g) >= 2]
            U = safe_union(ls)
            faces = [f for f in polygonize(safe_union(self._snapped(ls))) if f.area > 2.0 * self.u ** 2]
            hull = U.convex_hull.buffer(3 * self.u)
            out.append({"members": mem, "faces": faces, "hull": hull,
                        "names": [l for l in names if hull.contains(Point(l["pos"]))],
                        "rls": [l for l in rl_labs if hull.contains(Point(l["pos"]))],
                        "others": [l for l in other_labs if hull.contains(Point(l["pos"]))]})
        # every PIT label is written exactly once: in the first group that holds it, else in the orphan folder
        seen = set()
        for g in out:
            for key in ("names", "rls", "others"):
                g[key] = [l for l in g[key] if l["h"] not in seen]
                seen.update(l["h"] for l in g[key])
        self.derived[pk]["pit_orphan_rls"] = [l for l in names + rl_labs + other_labs if l["h"] not in seen]
        self.derived[pk]["pits"] = out
        return out

    # ---------------------------------------------------------------- plate tree
    def folder_order(self, pk):
        order = []
        for r in self.D.plates[pk]["legend_rows"]:
            if r["key"] not in order:
                order.append(r["key"])
        rest = sorted({it["feat"] for it in self.C.items[pk] if it["feat"]} | {l["feat"] for l in self.C.labels[pk] if l["feat"]})
        for k in rest:
            if k not in order:
                order.append(k)
        return order

    def plate_tree(self, pk):
        D, C = self.D, self.C
        p = D.plates[pk]
        items, labels = C.items[pk], C.labels[pk]
        byfeat = collections.defaultdict(list)
        for it in items:
            byfeat[it["feat"]].append(it)
        labfeat = collections.defaultdict(list)
        for l in labels:
            labfeat[l["feat"]].append(l)
        folders = collections.OrderedDict()
        # lease + pillars
        lease_it = next((it for it in byfeat["LEASE"] if it["h"] == p["lease"]), None)
        lv = Polygon(p["lease_ring"])
        lname = C.fname(pk, "LEASE")[0]
        rgb = lease_it["rgb"] if lease_it else (255, 0, 0)
        lease_pm = PM(lname, ("Polygon", list(lv.exterior.coords), []), pk, ("poly", rgb),
                      self.item_desc(lease_it) if lease_it else [("Source", f'DXF handle {p["lease"]}')],
                      extra={"area_src": lv, "is_lease": True, "handles": [p["lease"]]})
        folders["LEASE"] = F(lname, "Lease boundary from the DXF, georeferenced on the printed pillar coordinates. Pillars inside.",
                             pms=[lease_pm] + self.pillar_pms(pk))
        folders["LEASE"]["_key"] = "LEASE"
        # objects classified as lease boundary (lease layer, lease style ...) that are NOT the selected lease ring:
        # written as drawn in their own sub-folder, never merged into the lease and never dropped
        others = [it for it in byfeat["LEASE"] if it["h"] != p["lease"]]
        if others:
            nm = "Lease-style object (not the selected lease boundary)"
            of = F("Other objects drawn as lease boundary — QP review",
                   [("Selected lease", f'DXF handle {p["lease"]}'),
                    ("Rule", "these objects were classified as lease boundary (layer name, style or label) but are not the "
                             "selected lease ring; they are kept exactly as drawn and not used as the lease")])
            for it in others:
                for pm in self.item_pms(pk, it, nm):
                    pm["desc"] = list(pm["desc"]) + [("Status", f'not the selected lease boundary ({p["lease"]}) — kept as drawn')]
                    of["pms"].append(pm)
            folders["LEASE"]["children"].append(of)
        for key in self.folder_order(pk):
            if key in SKIP_FOLDER:
                continue
            its, labs = byfeat.get(key, []), labfeat.get(key, [])
            if not its and not labs:
                continue
            name, in_index = C.fname(pk, key)
            desc = "" if in_index else "Not listed in this plate's index; identified as described in each placemark (flagged for QP)."
            fol = F(name, desc)
            if key == "PIT":
                self.fill_pits(pk, fol, its, name)
            elif key in ("WORKING", "YWPL"):
                self.fill_yearwise(pk, fol, its, labs, name, key)
            elif key == "REJECT":
                self.fill_reject(pk, fol, its, labs, name)
            elif key == "PLANT":
                self.fill_plant(pk, fol, its, labs, name)
            else:
                for it in its:
                    fol["pms"] += self.item_pms(pk, it, name)
                for l in labs:
                    fol["pms"].append(self.label_pm(pk, l))
            if fol["pms"] or fol["children"]:
                fol["_key"] = key
                fol["_in_index"] = in_index
                folders[key] = fol
        # UNRESOLVED-PRESERVED, kept under the source layer name
        unres, unl = byfeat.get("UNRESOLVED", []), labfeat.get("UNRESOLVED", [])
        if unres or unl:
            bylayer = collections.defaultdict(list)
            for it in unres:
                bylayer[it["layer"]].append(it)
            for l in unl:
                bylayer[l["layer"]].append(l)
            for layer in sorted(bylayer):
                fol = F(layer, "UNRESOLVED-PRESERVED geometry kept under its DXF layer name. See each description.")
                for x in bylayer[layer]:
                    if "e" in x and "t" in x:
                        nm = f'[UNRESOLVED — source layer: {layer}, entity: {x["t"]}, resolution cascade exhausted]'
                        for pm in self.item_pms(pk, x, nm):
                            pm["desc"].append(("Status", nm))
                            if x.get("cands"):
                                pm["desc"].append(("Candidates", ", ".join(C.fname(pk, k)[0] for k in x["cands"][:4])))
                            fol["pms"].append(pm)
                    else:
                        pm = self.label_pm(pk, x)
                        pm["desc"].append(("Status", "[UNRESOLVED text]"))
                        fol["pms"].append(pm)
                fol["_key"] = "UNRESOLVED"
                folders["UNRESOLVED:" + layer] = fol
        return F(p["title"], self.plate_desc(pk), children=list(folders.values()), open_=1)

    def plate_desc(self, pk):
        D = self.D
        p, m = D.plates[pk], D.mine
        rows = [("Plan", p["title"]), ("Plate no. (as printed)", p["plate_no"] or "—")]
        for k, lab in (("ml_no", "M.L. No."), ("lessee", "Lessee"), ("location", "Location"), ("mineral", "Mineral")):
            if m.get(k):
                rows.append((lab, m[k]))
        rows.append(("Source", f'{(getattr(D, "source_name", None) or D.path).replace(chr(92), "/").split("/")[-1]} — plate frame {p["frame"]}'))
        if D.fit.get("rms") == D.fit.get("rms"):
            rows.append(("Georeference", f'UTM {D.zone}N / WGS 84, rigid fit on {len(D.supplied)} pillars, RMS {D.fit["rms"]:.2f} m'))
        else:
            rows.append(("Georeference", D.fit.get("method", "")))
        return rows

    def pillar_pms(self, pk):
        D = self.D
        ref = D.ref_plate()
        out = []
        inv = {v: k for k, v in D.corr.items()}
        vl = ref["vertex_letters"]
        for name, s in D.supplied.items():
            utm = s.get("utm")
            if utm is None:
                continue
            dp = D.from_utm(pk, utm)
            rows = [("Pillar", name), ("Latitude", f'{s["lat"]:.8f}  ({dd2dms(s["lat"], "N", "S")})'),
                    ("Longitude", f'{s["lon"]:.8f}  ({dd2dms(s["lon"], "E", "W")})'),
                    ("UTM", f'{D.zone}N  E {utm[0]:.3f}  N {utm[1]:.3f}'),
                    ("Source", f'printed on plate "{ref["title"]}" beside pillar "{name}" (text handle {", ".join(s.get("handles", [])) or "—"}): {s["raw"]}')]
            letter = inv.get(name)
            if D.pillar_mismatch and letter and letter != name and letter in vl and name in vl:
                uu = D.to_utm_pts(D.reference, [ref["lease_ring"][vl.index(letter)]])[0]
                uo = D.to_utm_pts(D.reference, [ref["lease_ring"][vl.index(name)]])[0]
                rows.append(("⚠ CONFLICT", f'This coordinate falls on the lease corner labelled "{letter}" in the DXF '
                             f'({math.dist(uu, utm):.2f} m from that drawn corner). The corner labelled "{name}" in the DXF is '
                             f'{math.dist(uo, utm):.1f} m away. Letters and printed coordinates do not pair up — QP must confirm against the lease deed.'))
            out.append(PM(name, ("Point", tuple(dp)), pk, ("pillar", (255, 0, 0)), rows, kind="pillar",
                          extra={"lonlat": (s["lon"], s["lat"]), "handles": list(s.get("handles", []))}))
        return out

    def fill_pits(self, pk, fol, its, name):
        groups = self.pit_groups(pk)
        for gi, g in enumerate(groups):
            gname = g["names"][0]["s"] if g["names"] else f"{name} – group {gi + 1}"
            rlset = sorted({l["s"] for l in g["rls"]})
            gf = F(gname + (f' (RL {", ".join(rlset)})' if rlset else ""),
                   [("How grouped", f'outline pieces that touch each other (< {self.P.pit_join_m} m) form one pit; name from a "PIT nn" label inside, if the plate has one')])
            outl = F("Pit outline (source lines)")
            for it in g["members"]:
                outl["pms"] += self.item_pms(pk, it, name)
            gf["children"].append(outl)
            if g["faces"]:
                faces = sorted(g["faces"], key=lambda f: -f.area)
                tops, subs = [], []
                for f in faces:
                    par = [q for q in faces if q is not f and Polygon(q.exterior).contains(f.representative_point()) and q.area > f.area]
                    (subs if par else tops).append(f)
                hs = [it["h"] for it in g["members"]]
                af = F("Pit area [DERIVED]", [("Method", "regions fully enclosed by the source pit outline pieces (polygonize); no line was extended or closed")])
                for f in tops:
                    rl = [l["s"] for l in g["rls"] if f.contains(Point(l["pos"]))]
                    af["pms"].append(PM(f"{gname} pit area" + (f' (RL {", ".join(sorted(set(rl)))})' if rl else ""),
                                        ("Polygon", list(f.exterior.coords), [list(r.coords) for r in f.interiors]), pk,
                                        ("dpoly", (255, 255, 255)),
                                        [("Status", "[DERIVED] region enclosed by source pit outline lines"), ("From handles", " ".join(hs))],
                                        extra={"area_src": f, "derived": True, "handles": hs}))
                gf["children"].append(af)
                if subs:
                    sf = F("SUB-PITS", [("Rule", "a closed region lying inside another pit region (different RL)")])
                    for i, f in enumerate(subs):
                        rl = [l["s"] for l in g["rls"] if f.contains(Point(l["pos"]))]
                        sf["pms"].append(PM(f"SUB-PIT {i + 1}" + (f' (RL {", ".join(sorted(set(rl)))})' if rl else " (no RL label)"),
                                            ("Polygon", list(f.exterior.coords), [list(r.coords) for r in f.interiors]), pk,
                                            ("dpoly", (255, 255, 255)),
                                            [("Status", "[DERIVED] nested enclosed region inside the pit outline"), ("From handles", " ".join(hs))],
                                            extra={"area_src": f, "derived": True, "handles": hs}))
                    gf["children"].append(sf)
            lf = F("Pit labels")
            for l in g["rls"] + g["names"] + g.get("others", []):
                lf["pms"].append(self.label_pm(pk, l))
            if lf["pms"]:
                gf["children"].append(lf)
            fol["children"].append(gf)
        orph = self.derived[pk].get("pit_orphan_rls", [])
        if orph:
            of = F("Pit labels (outline not drawn on this plate)", [("Note", "PIT texts (RL values, names) not inside any pit outline group on this plate")])
            for l in orph:
                of["pms"].append(self.label_pm(pk, l))
            fol["children"].append(of)

    def fill_yearwise(self, pk, fol, its, labs, name, key):
        years = sorted({it["year"] for it in its if it["year"]} | {l["year"] for l in labs if l["year"]})
        wp = self.working_polygons(pk) if key == "WORKING" else {}
        for y in years:
            aci = self.year_aci.get(y)
            yf = F(ROMAN[y], [("Year", f'{ROMAN[y]}' + (f" (index colour ACI {aci})" if aci is not None else ""))])
            src = F("Source lines")
            for it in its:
                if it["year"] == y:
                    src["pms"] += self.item_pms(pk, it, f"{name} {ROMAN[y]}")
            if key == "WORKING" and y in wp and not wp[y].is_empty and self.derived[pk]["working_info"][y]["derived"]:
                info = self.derived[pk]["working_info"][y]
                rgb = next((it["rgb"] for it in its if it["year"] == y), (255, 255, 255))
                for q in polygons_of(wp[y]):
                    yf["pms"].append(PM(f"{name} {ROMAN[y]} – working area [DERIVED]",
                                        ("Polygon", list(q.exterior.coords), [list(r.coords) for r in q.interiors]), pk,
                                        ("dpoly", rgb),
                                        [("Status", "[DERIVED] closed working area for area calculation"),
                                         ("Method", f"regions enclosed by the year ≤ {ROMAN[y]} working lines on this plate minus the regions of earlier years "
                                                    f"(line ends within {self.P.snap_m} m snapped; no line extended or closed). Used: {info['method']}"),
                                         ("From handles", " ".join(info["handles"]))],
                                        extra={"area_src": q, "derived": True, "handles": info["handles"]}))
            yf["children"].append(src)
            lf = F("Bench RL labels")
            for l in labs:
                if l["year"] == y:
                    lf["pms"].append(self.label_pm(pk, l))
            if lf["pms"]:
                yf["children"].append(lf)
            fol["children"].append(yf)
        for it in its:
            if not it["year"]:
                fol["pms"] += self.item_pms(pk, it, name)
        for l in labs:
            if not l["year"]:
                fol["pms"].append(self.label_pm(pk, l))

    def fill_reject(self, pk, fol, its, labs, name):
        u = self.u
        for it in its:
            if it["t"] == "HATCH" and not it["year"] and it.get("hpoly") is not None:
                for l in labs:
                    if l["year"] and it["hpoly"].buffer(2 * u).contains(Point(l["pos"])):
                        it["year"] = l["year"]
                        break
        hs = [it for it in its if it["t"] == "HATCH" and it.get("hpoly") is not None]
        for it in its:
            if it["year"] is None and hs and it["t"] != "HATCH":
                h = min(hs, key=lambda x: (x["hpoly"].distance(it["shape"]), x["h"]))
                if h["hpoly"].distance(it["shape"]) < self.P.dump_zone_m * u:
                    it["year"] = h["year"]
        for l in labs:
            if l["year"] is None and hs:
                h = min(hs, key=lambda x: (x["hpoly"].distance(Point(l["pos"])), x["h"]))
                if h["hpoly"].distance(Point(l["pos"])) < 3 * u:
                    l["year"] = h["year"]
        for y in sorted({it["year"] for it in its if it["year"]}):
            yf = F(f"{ROMAN[y]} YEAR", [("Year", ROMAN[y])])
            for it in its:
                if it["year"] == y and it["t"] == "HATCH":
                    yf["pms"] += self.item_pms(pk, it, f"{name} {ROMAN[y]} YEAR (hatched area)")
            ol = F("Outline & slope lines")
            for it in its:
                if it["year"] == y and it["t"] != "HATCH":
                    ol["pms"] += self.item_pms(pk, it, f"{name} {ROMAN[y]} YEAR")
            if ol["pms"]:
                yf["children"].append(ol)
            for l in labs:
                if l["year"] == y:
                    yf["pms"].append(self.label_pm(pk, l))
            fol["children"].append(yf)
        for it in its:
            if not it["year"]:
                fol["pms"] += self.item_pms(pk, it, name)
        for l in labs:
            if not l["year"]:
                fol["pms"].append(self.label_pm(pk, l))

    def plant_blocks(self, pk):
        """Plantation blocks: coloured rings holding trees (classifier), plus fencing rings that hold
        trees and an 'x YR' label (the ring stays in the fencing folder)."""
        if "blocks" in self.derived[pk]:
            return self.derived[pk]["blocks"]
        u = self.u
        trees = self.C.trees.get(pk, [])
        labs = [l for l in self.C.labels[pk] if l["feat"] == "PLANT"]
        boxes = [it for it in self.C.items[pk] if it["feat"] == "PLANT" and it.get("box_poly") is not None]
        yr = [l for l in labs if parse_year_label(l["s"])]
        for it in self.C.items[pk]:
            if it["feat"] != "FENCE":
                continue
            for k, g in it["geoms"]:
                if len(g) < 4 or math.dist(g[0], g[-1]) > self.P.ring_gap_close_m * u:
                    continue
                poly = Polygon(g)
                if not (self.P.block_min_m2 * u * u < poly.area < self.P.block_max_m2 * u * u):
                    continue
                if any(poly.buffer(1 * u).contains(Point(l["pos"])) for l in yr) and any(poly.contains(Point(t["pos"])) for t in trees) \
                        and not any(b["box_poly"].buffer(0.5 * u).contains(poly.centroid) for b in boxes):
                    boxes.append({"box_poly": poly, "year": None, "fence_only": it["h"], "h": it["h"]})
        for b in boxes:
            bl = [l for l in labs if b["box_poly"].buffer(1 * u).contains(Point(l["pos"]))]
            if b.get("year") is None and bl and bl[0].get("year"):
                b["year"] = bl[0]["year"]
        self.derived[pk]["blocks"] = boxes
        return boxes

    def fill_plant(self, pk, fol, its, labs, name):
        u = self.u
        trees = self.C.trees.get(pk, [])
        boxes = self.plant_blocks(pk)
        placed = set()
        for b in sorted(boxes, key=lambda b: (b["year"] or 99, b["h"])):
            bl = [l for l in labs if b["box_poly"].buffer(1 * u).contains(Point(l["pos"]))]
            bname = bl[0]["s"].strip() if bl else (ROMAN[b["year"]] + " YR" if b["year"] else "block")
            n_in = len([t for t in trees if b["box_poly"].contains(Point(t["pos"]))])
            rows = [("Block", f"{n_in} trees")]
            if b.get("fence_only"):
                rows.append(("Boundary", f'block outline is the fencing ring {b["fence_only"]} (kept in the fencing folder)'))
            bf = F(f"{name} – {bname}", rows)
            bf["_year"] = b["year"]
            if not b.get("fence_only"):
                bf["pms"] += self.item_pms(pk, b, f"{name} block {bname}")
            for t in trees:
                if b["box_poly"].contains(Point(t["pos"])) and t["id"] not in placed:
                    bf["pms"].append(self.tree_pm(pk, t, name))
                    placed.add(t["id"])
            for l in bl:
                bf["pms"].append(self.label_pm(pk, l))
            fol["children"].append(bf)
        rest = [t for t in trees if t["id"] not in placed]
        if rest:
            tf = F(f"{name} – trees" if boxes else "Trees", [("Count", len(rest))])
            for t in rest:
                tf["pms"].append(self.tree_pm(pk, t, name))
            fol["children"].append(tf)
        for it in its:
            if it.get("box_poly") is None and not (it.get("sub") and it["sub"][0] == "tree"):
                fol["pms"] += self.item_pms(pk, it, name)
        for l in labs:
            if not any(b["box_poly"].buffer(1 * u).contains(Point(l["pos"])) for b in boxes):
                fol["pms"].append(self.label_pm(pk, l))

    def tree_pm(self, pk, t, name):
        parts = [x for x in (t["crown"], t["trunk"]) if x is not None]
        hs = [x["h"] for x in parts]
        cols = " + ".join(f'{n} ACI {x["aci"]}' for n, x in (("crown", t["crown"]), ("trunk", t["trunk"])) if x is not None)
        return PM(f'Tree {t["id"]}', ("Point", t["pos"]), pk, ("tree", (0, 160, 0)),
                  [("Feature", f"{name} (tree symbol)"), ("Source", "DXF handles " + ", ".join(hs) + f" ({cols})"),
                   ("Position", "centre of the source tree symbol")], kind="tree", extra={"handles": hs})
