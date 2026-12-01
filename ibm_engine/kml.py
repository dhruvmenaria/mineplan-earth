"""Step 12: write KML/KMZ (colours aabbggrr, 8 decimals, tessellate, clampToGround) and read it back."""
from __future__ import annotations

import collections
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xesc

from shapely.geometry import Polygon

from .features import ICON_PILLAR, ICON_TREE
from .params import DEFAULT
from .util import kml_color, kml_decode, ring_area_ha

NS = "{http://www.opengis.net/kml/2.2}"


def _dedup_consecutive(ring, tol):
    import math
    out = []
    for p in ring:
        if not out or math.dist(p, out[-1]) > tol:
            out.append(p)
    if len(out) >= 2 and math.dist(out[0], out[-1]) <= tol:
        out[-1] = out[0]                      # exactly closed
    elif out:
        out.append(out[0])
    return out


def desc_html(rows):
    if isinstance(rows, str):
        return rows
    h = '<table border="1" cellpadding="2" style="border-collapse:collapse;font-size:11px">'
    for k, v in rows:
        h += f"<tr><td><b>{xesc(str(k))}</b></td><td>{xesc(str(v))}</td></tr>"
    return h + "</table>"


class KMLWriter:
    def __init__(self, drawing, params=DEFAULT):
        self.D = drawing
        self.P = params
        self.styles = collections.OrderedDict()
        self.stats = collections.Counter()
        self.source_invalid = []                    # polygons already invalid in drawing coordinates (handles, name, why)
        self.nd = params.output_decimals

    def sid(self, st):
        kind, rgb = st[0], tuple(int(c) for c in st[1])
        extra = st[2] if len(st) > 2 else ""
        key = (kind, rgb, extra)
        if key in self.styles:
            return self.styles[key][0]
        sid = f"{kind}_{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}" + (f"_{len(self.styles)}" if extra else "")
        c = kml_color(rgb)
        if kind == "poly":
            x = (f"<LineStyle><color>{c}</color><width>2.5</width></LineStyle><PolyStyle><color>{kml_color(rgb, self.P.poly_fill_alpha)}</color>"
                 f"<fill>{1 if self.P.poly_fill_alpha else 0}</fill><outline>1</outline></PolyStyle>")
        elif kind == "dpoly":
            x = (f"<LineStyle><color>{c}</color><width>3</width></LineStyle><PolyStyle><color>{kml_color(rgb, self.P.derived_fill_alpha)}</color>"
                 f"<fill>1</fill><outline>1</outline></PolyStyle>")
        elif kind == "line":
            x = f"<LineStyle><color>{c}</color><width>2</width></LineStyle>"
        elif kind == "hline":
            x = f"<LineStyle><color>{kml_color(rgb, 0xcc)}</color><width>1</width></LineStyle>"
        elif kind == "icon":
            x = f"<IconStyle><color>{c}</color><scale>0.7</scale><Icon><href>{extra}</href></Icon></IconStyle><LabelStyle><scale>0.6</scale></LabelStyle>"
        elif kind == "label":
            x = f"<IconStyle><scale>0</scale></IconStyle><LabelStyle><color>{c}</color><scale>0.75</scale></LabelStyle>"
        elif kind == "pillar":
            x = (f"<IconStyle><color>{c}</color><scale>1.1</scale><Icon><href>{ICON_PILLAR}</href></Icon></IconStyle>"
                 f"<LabelStyle><color>ff0000ff</color><scale>1.1</scale></LabelStyle>")
        elif kind == "tree":
            x = f"<IconStyle><color>{c}</color><scale>0.8</scale><Icon><href>{ICON_TREE}</href></Icon></IconStyle><LabelStyle><scale>0</scale></LabelStyle>"
        else:
            x = f"<LineStyle><color>{c}</color><width>2</width></LineStyle>"
        self.styles[key] = (sid, f'<Style id="{sid}">{x}</Style>')
        return sid

    def _c(self, lon, lat):
        return f"{lon:.{self.nd}f},{lat:.{self.nd}f},0"

    def coords(self, pm, pts):
        ll = self.D.to_lonlat(pm["plate"], pts)
        return " ".join(self._c(lon, lat) for lon, lat in ll), ll

    def geom_xml(self, pm):
        g = pm["geom"]
        t = g[0]
        if t == "Point":
            if pm.get("lonlat"):
                s = self._c(*pm["lonlat"])
                ll = [pm["lonlat"]]
            else:
                s, ll = self.coords(pm, [g[1]])
            pm["_ll"] = ll
            self.stats["Point"] += 1
            return f"<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{s}</coordinates></Point>", None
        if t == "LineString":
            s, ll = self.coords(pm, g[1])
            pm["_ll"] = ll
            self.stats["LineString"] += 1
            return f"<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{s}</coordinates></LineString>", None
        if t == "MultiLine":
            parts = []
            for seg in g[1]:
                s, _ = self.coords(pm, seg)
                parts.append(f"<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{s}</coordinates></LineString>")
            self.stats["PatternLine"] += len(parts)
            return "<MultiGeometry>" + "".join(parts) + "</MultiGeometry>", None
        if t == "Polygon":
            outer = list(g[1])
            holes = g[2]
            if not pm.get("is_lease"):
                # consecutive vertices closer than vertex_dedup_m (e.g. an explicit closing vertex 1e-9 units away from
                # the first one) are one vertex; left in, they become a nanometre self-intersection after projection
                tol = self.D.params.vertex_dedup_m * self.D.unit_to_m_inv
                outer = _dedup_consecutive(outer, tol)
                holes = [_dedup_consecutive(list(h), tol) for h in holes]
                holes = [h for h in holes if len(h) >= 4]
            if Polygon(outer).exterior.is_ccw is False:
                outer = outer[::-1]
            s, ll = self.coords(pm, outer)
            inner, hll = "", []
            for h in holes:
                if Polygon(h).exterior.is_ccw:
                    h = h[::-1]
                hs, hl = self.coords(pm, h)
                hll.append(hl)
                inner += f"<innerBoundaryIs><LinearRing><coordinates>{hs}</coordinates></LinearRing></innerBoundaryIs>"
            pm["_ll"] = ll
            self.stats["Polygon"] += 1
            area = ring_area_ha(ll) - sum(ring_area_ha(h) for h in hll)
            q = 10 ** -self.nd
            rounded = Polygon([(round(x, self.nd), round(y, self.nd)) for x, y in ll],
                              [[(round(x, self.nd), round(y, self.nd)) for x, y in h] for h in hll])
            unrounded = Polygon(ll, hll)
            if not unrounded.is_valid:
                # invalid in the drawing itself (e.g. a self-intersecting outline): written as drawn, never repaired;
                # the read-back check reports it and the issue names the drawing as the cause
                from shapely.validation import explain_validity
                self.source_invalid.append((pm.get("handles", []), pm["name"], explain_validity(unrounded)))
            elif not rounded.is_valid and not pm.get("is_lease"):
                # touching holes / near-coincident vertices can cross once rounded to the output grid. The polygon is
                # rewritten on that grid by GEOS precision reduction (valid by construction) and the change disclosed.
                # The lease boundary is never altered: if it were invalid here, the read-back check turns the run red.
                import shapely
                fixed = shapely.set_precision(Polygon(ll, hll), q)
                parts = [g_ for g_ in getattr(fixed, "geoms", [fixed]) if g_.geom_type == "Polygon" and not g_.is_empty]
                n_all = len(parts)
                # pieces that collapse to (almost) nothing on the output grid are not written
                parts = [g_ for g_ in parts if ring_area_ha(list(g_.exterior.coords)) * 10000 >= 0.01] or parts[:1]
                dropped = n_all - len(parts)
                xml = []
                for g_ in parts:
                    ext = list(g_.exterior.coords)
                    ints = [list(r.coords) for r in g_.interiors]
                    if not Polygon(ext).exterior.is_ccw:
                        ext = ext[::-1]
                    ints = [r[::-1] if Polygon(r).exterior.is_ccw else r for r in ints]
                    xml.append("<Polygon><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><outerBoundaryIs><LinearRing><coordinates>"
                               + " ".join(self._c(x, y) for x, y in ext) + "</coordinates></LinearRing></outerBoundaryIs>"
                               + "".join("<innerBoundaryIs><LinearRing><coordinates>" + " ".join(self._c(x, y) for x, y in r)
                                         + "</coordinates></LinearRing></innerBoundaryIs>" for r in ints) + "</Polygon>")
                new_area = sum(ring_area_ha(list(g_.exterior.coords)) - sum(ring_area_ha(list(r.coords)) for r in g_.interiors) for g_ in parts)
                self.stats["precision_rewritten"] += 1
                self.D.decide(26, pm["plate"], f'{", ".join(pm.get("handles", [])) or pm["name"]}: polygon would be invalid after rounding to '
                              f'{self.nd} decimals (rings touching within ~1 mm) — written on the {self.nd}-decimal grid as {len(parts)} valid '
                              f'part(s)' + (f" ({dropped} piece(s) under 0.01 m² not written)" if dropped else "")
                              + f'; area change {(new_area - area) * 10000:+.4f} m²', "🟡", (pm.get("handles") or [""])[0])
                return "<MultiGeometry>" + "".join(xml) + "</MultiGeometry>", new_area
            return (f"<Polygon><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><outerBoundaryIs><LinearRing>"
                    f"<coordinates>{s}</coordinates></LinearRing></outerBoundaryIs>{inner}</Polygon>"), area
        raise ValueError(t)

    def pm_xml(self, pm):
        gx, area = self.geom_xml(pm)
        rows = list(pm["desc"]) if not isinstance(pm["desc"], str) else [("Info", pm["desc"])]
        if area is not None:
            rows.append(("Area", f"{area:.4f} ha (geodesic, WGS 84)"))
            pm["_area_ha"] = area
        sid = self.sid(pm["style"])
        self.stats["placemarks"] += 1
        return (f"<Placemark><name>{xesc(pm['name'])}</name><description><![CDATA[{desc_html(rows)}]]></description>"
                f"<styleUrl>#{sid}</styleUrl>{gx}</Placemark>")

    def folder_xml(self, f):
        if not f["pms"] and not f["children"]:
            return ""
        d = f"<description><![CDATA[{desc_html(f['desc'])}]]></description>" if f["desc"] else ""
        body = "".join(self.pm_xml(pm) for pm in f["pms"]) + "".join(self.folder_xml(c) for c in f["children"])
        if not body:
            return ""
        return f"<Folder><name>{xesc(f['name'])}</name><open>{f['open']}</open>{d}{body}</Folder>"

    def document(self, root, lookat):
        body = "".join(self.pm_xml(pm) for pm in root["pms"]) + "".join(self.folder_xml(c) for c in root["children"])
        styles = "".join(x for _, x in self.styles.values())
        lon, lat = lookat
        la = (f"<LookAt><longitude>{lon:.8f}</longitude><latitude>{lat:.8f}</latitude><altitude>0</altitude><range>650</range>"
              f"<tilt>0</tilt><heading>0</heading><altitudeMode>relativeToGround</altitudeMode></LookAt>")
        d = f"<description><![CDATA[{desc_html(root['desc'])}]]></description>" if root["desc"] else ""
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2">'
                f"<Document><name>{xesc(root['name'])}</name><open>1</open>{d}{la}{styles}{body}</Document></kml>")


def write_kmz(path, kml_text):
    # fixed timestamp -> byte-identical output for identical input (determinism check)
    zi = zipfile.ZipInfo("doc.kml", date_time=(2000, 1, 1, 0, 0, 0))
    zi.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zi, kml_text.encode("utf-8"))


def read_kmz(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        txt = z.read("doc.kml").decode("utf-8")
    return names, txt


def kml_geoms(txt):
    root = ET.fromstring(txt)
    out = []
    for pm in root.iter(NS + "Placemark"):
        name = pm.findtext(NS + "name", default="")
        desc = pm.findtext(NS + "description", default="")
        style = pm.findtext(NS + "styleUrl", default="")
        for tag in ("Point", "LineString", "Polygon"):
            for g in pm.iter(NS + tag):
                if tag == "Polygon":
                    rings = [r.text.strip() for r in g.iter(NS + "coordinates")]
                else:
                    rings = [g.findtext(NS + "coordinates").strip()]
                out.append((name, tag, rings, g.findtext(NS + "tessellate"), desc, style))
    return root, out


def parse_coords(s):
    return [tuple(float(v) for v in t.split(",")[:2]) for t in s.split()]


FMT_CODES = re.compile(r"(\\P|\\f|%%[dcp]|\{\\|\\H\d|\\C\d)")


def validate_kmz(path, tree_count_src, lease_name="LEASE BOUNDARY"):
    """Read the KMZ back from disk and run the structural checks. Returns (checks, issues, geoms)."""
    chk = collections.OrderedDict()
    issues = []
    names, txt = read_kmz(path)
    chk["19 KMZ valid"] = "doc.kml" in names
    root, geoms = kml_geoms(txt)
    styles = {s.get("id"): s for s in root.iter(NS + "Style")}
    poly_ok = True
    for name, tag, rings, tess, desc, st in geoms:
        if tag == "Polygon":
            s = styles.get(st.lstrip("#"))
            ls = s.find(NS + "LineStyle") if s is not None else None
            ps = s.find(NS + "PolyStyle") if s is not None else None
            if ls is None or ps is None or float(ls.findtext(NS + "width")) < 2 or ps.findtext(NS + "outline") != "1" \
                    or not ls.findtext(NS + "color").startswith("ff"):
                poly_ok = False
    chk["18 polygon outline visible"] = poly_ok
    dec_ok = all(len(c.split(",")[0].split(".")[-1]) >= 7 for _, _, rings, _, _, _ in geoms for r in rings for c in r.split()[:2])
    tess_ok = all(t == "1" for _, tag, _, t, _, _ in geoms if tag in ("LineString", "Polygon"))
    chk["19 ≥7 decimals"] = dec_ok
    chk["19 tessellate=1"] = tess_ok
    bad = npoly = 0
    for name, tag, rings, _, _, _ in geoms:
        if tag == "Polygon":
            npoly += 1
            pg = Polygon(parse_coords(rings[0]), [parse_coords(r) for r in rings[1:]])
            if not pg.is_valid:
                bad += 1
                issues.append(f'invalid polygon "{name}"')
    chk["3 polygons valid"] = (bad == 0, f"{npoly - bad}/{npoly} valid")
    seen = collections.Counter((n, tag, rings[0]) for n, tag, rings, _, _, _ in geoms if tag == "Polygon")
    dups = [k for k, v in seen.items() if v > 1]
    dup_src = []
    for k in dups:
        hs = sorted({h for n, tag, r, _, d, _ in geoms if tag == "Polygon" and (n, tag, r[0]) == k for h in re.findall(r"handle (\w+)", d)})
        dup_src.append((k[0], hs))
    chk["4 no duplicate polygons"] = (len(dups) == 0 or all(len(h) > 1 for _, h in dup_src),
                                      f"{len(dups)} identical pairs" + (" — duplicated entities in the DXF itself (kept, zero loss): "
                                                                        + "; ".join(f"{n} {'='.join(h)}" for n, h in dup_src) if dups else ""))
    untr = [n for n, tag, _, _, d, _ in geoms if not re.search(r"handle|DERIVED|printed on plate|Source", d)]
    chk["6 zero invented (every placemark traceable)"] = (len(untr) == 0, f"{len(untr)} untraceable")
    labs = [n for n, tag, _, _, _, st in geoms if st.startswith("#label")]
    badl = [l for l in labs if FMT_CODES.search(l)]
    chk["8 labels clean"] = (len(badl) == 0, f"{len(labs)} labels, {len(badl)} with codes")
    chk["9 no UNMAPPED folder"] = "UNMAPPED" not in txt
    trees = sum(1 for _, _, _, _, _, st in geoms if st.startswith("#tree"))
    chk["10 plantation count"] = (trees == tree_count_src, f"source {tree_count_src} = output {trees}")
    chk["14 lease present"] = f">{xesc(lease_name)}<" in txt
    cbad = cn = 0
    for name, tag, rings, _, desc, st in geoms:
        m = re.search(r"RGB \((\d+), (\d+), (\d+)\)", desc)
        if not m:
            continue
        s = styles.get(st.lstrip("#"))
        col = None
        for sub in ("LineStyle", "IconStyle"):
            el = s.find(NS + sub)
            if el is not None and el.findtext(NS + "color"):
                col = el.findtext(NS + "color")
                break
        if col is None:
            continue
        cn += 1
        if kml_decode(col)[0] != tuple(int(v) for v in m.groups()):
            cbad += 1
    chk["16 colours = source (aabbggrr decoded)"] = (cbad == 0, f"{cn - cbad}/{cn} match")
    return chk, issues, geoms


def check_ok(v):
    return v is True or (isinstance(v, tuple) and v[0])


REVIEW_STYLE = {"UNRESOLVED": ("darkorange", 3.0), "not in index": ("gold", 2.4), "MEDIUM/LOW": ("deepskyblue", 2.0)}


def overlay_png(drawing, items, plate, geoms, out_png, title, review=None):
    """Grey = DXF geometry (georeferenced), red = KML read back from the KMZ, blue = printed pillars.
    review: handle -> 'UNRESOLVED' | 'not in index' | 'MEDIUM/LOW' — drawn thick for the QP (guide 8.7)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    D = drawing
    fig, ax = plt.subplots(figsize=(11, 10))
    for it in items:
        for k, g in it["geoms"]:
            pts = g["rings"] if k == "hatch" else ([g] if k in ("line", "ring") else [])
            for r in pts:
                if len(r) < 2:
                    continue
                u = D.to_utm_pts(plate, r)
                xs, ys = zip(*u)
                ax.plot(xs, ys, color="0.25", lw=1.6, alpha=0.55, zorder=1)
    for name, tag, rings, _, _, st in geoms:
        if tag in ("LineString", "Polygon"):
            for r in rings:
                ll = parse_coords(r)
                xs, ys = D.to_utm.transform([a for a, b in ll], [b for a, b in ll])
                ax.plot(xs, ys, color="red", lw=0.5, zorder=2)
    review = review or {}
    seen_kind = set()
    for it in items:
        kind = review.get(it["h"])
        if not kind:
            continue
        col, lw = REVIEW_STYLE[kind]
        for k, g in it["geoms"]:
            pts = g["rings"] if k == "hatch" else ([g] if k in ("line", "ring", "point") else [])
            for r in pts:
                u = D.to_utm_pts(plate, r)
                xs, ys = zip(*u)
                ax.plot(xs, ys, color=col, lw=lw, alpha=0.9, zorder=4, marker="o" if len(u) == 1 else None,
                        label=None if kind in seen_kind else f"QP review: {kind}")
                seen_kind.add(kind)
    if seen_kind:
        ax.legend(loc="lower left", fontsize=8)
    for name, s in D.supplied.items():
        if "utm" in s:
            x, y = s["utm"]
            ax.plot(x, y, "o", color="blue", ms=7, zorder=3)
            ax.annotate(f"{name} (printed)", (x, y), xytext=(6, 6), textcoords="offset points", color="blue", fontsize=9, weight="bold")
    p = D.plates[plate]
    for L, v in zip(p["vertex_letters"], p["lease_ring"]):
        if L:
            ax.annotate(f'DXF "{L}"', D.to_utm_pts(plate, [v])[0], xytext=(-40, -16), textcoords="offset points", color="darkgreen", fontsize=9)
    ax.set_aspect("equal")
    ax.set_title(title + "\nGrey = DXF geometry (georeferenced)   Red = KML read back from the KMZ   Blue = printed pillar coordinates", fontsize=9)
    ax.ticklabel_format(useOffset=False, style="plain")
    ax.tick_params(labelsize=7)
    ax.set_xlabel(f"UTM {D.zone}N Easting (m)")
    ax.set_ylabel("Northing (m)")
    fig.savefig(out_png, dpi=110, bbox_inches="tight")
    plt.close(fig)
