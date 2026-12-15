"""Step 12: write KML/KMZ (colours aabbggrr, 8 decimals, tessellate, clampToGround) and read it back."""
from __future__ import annotations

import collections
import hashlib
import os
import re
import shutil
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
    CHECK_EVERY = 2000                              # streamed writer: cancellation check every N written pieces

    def __init__(self, drawing, params=DEFAULT):
        self.D = drawing
        self.P = params
        self.styles = collections.OrderedDict()
        self.stats = collections.Counter()
        self.source_invalid = []                    # polygons already invalid in drawing coordinates (handles, name, why)
        self.holes_merged = []                      # holes left out because the vertex merge leaves no ring (handles, name, n, m²)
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
            self.stats["Point"] += 1
            return f"<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{s}</coordinates></Point>", None
        if t == "LineString":
            s, ll = self.coords(pm, g[1])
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
                merged = [_dedup_consecutive(list(h), tol) for h in holes]
                gone = [Polygon(h).area if len(h) >= 4 else 0.0 for h, m in zip(holes, merged) if len(m) < 4]
                if gone:
                    # a hole whose positions all lie within the merge tolerance leaves no ring to write. It is left out
                    # as before, but recorded with its handle and size, so its read-back finding is never unexplained
                    self.holes_merged.append((pm.get("handles", []), pm["name"], len(gone), max(gone) * self.D.unit_to_m ** 2))
                holes = [h for h in merged if len(h) >= 4]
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

    # ------------------------------------------------------------------ streamed output
    def _has_body(self, f, memo):
        """folder_xml writes a folder only when something inside it produces a placemark."""
        k = id(f)
        if k not in memo:
            memo[k] = bool(f["pms"]) or any(self._has_body(c, memo) for c in f["children"])
        return memo[k]

    def iter_folder(self, f, memo):
        """folder_xml as a stream of pieces: same order, same emptiness rule, same pm_xml calls (styles, stats)."""
        if not self._has_body(f, memo):
            return
        d = f"<description><![CDATA[{desc_html(f['desc'])}]]></description>" if f["desc"] else ""
        yield f"<Folder><name>{xesc(f['name'])}</name><open>{f['open']}</open>{d}"
        for pm in f["pms"]:
            yield self.pm_xml(pm)
        for c in f["children"]:
            yield from self.iter_folder(c, memo)
        yield "</Folder>"

    def write_kmz_stream(self, root, lookat, path, check=None):
        """document() + write_kmz() without holding the KML text: the body is written piece by piece to a temporary
        file beside the KMZ (styles are only known after the body), then header, styles and body are streamed into
        the archive member, which is compressed and framed exactly as write_kmz does it. The temporary file is
        always removed; a partial KMZ is removed when writing fails or is cancelled. check() (cancellation) is called
        every CHECK_EVERY written pieces."""
        path = str(path)
        tmp = path + ".body.tmp"
        memo = {}
        created = False                              # only an archive this call created is removed on failure
        try:
            with open(tmp, "w", encoding="utf-8", newline="") as fh:
                n = 0
                parts = [self.pm_xml(pm) for pm in root["pms"]]
                fh.write("".join(parts))
                for c in root["children"]:
                    for piece in self.iter_folder(c, memo):
                        fh.write(piece)
                        n += 1
                        if check is not None and n % self.CHECK_EVERY == 0:
                            check()
            styles = "".join(x for _, x in self.styles.values())
            lon, lat = lookat
            la = (f"<LookAt><longitude>{lon:.8f}</longitude><latitude>{lat:.8f}</latitude><altitude>0</altitude><range>650</range>"
                  f"<tilt>0</tilt><heading>0</heading><altitudeMode>relativeToGround</altitudeMode></LookAt>")
            d = f"<description><![CDATA[{desc_html(root['desc'])}]]></description>" if root["desc"] else ""
            head = ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2">'
                    f"<Document><name>{xesc(root['name'])}</name><open>1</open>{d}{la}{styles}")
            zi = zipfile.ZipInfo("doc.kml", date_time=(2000, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                created = True
                with z.open(zi, "w") as w, open(tmp, "rb") as body:
                    w.write(head.encode("utf-8"))
                    shutil.copyfileobj(body, w, 1 << 20)
                    w.write(b"</Document></kml>")
        except BaseException:
            if created:
                try:
                    os.remove(path)
                except OSError:
                    pass
            raise
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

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


def _placemark_geoms(pm):
    name = pm.findtext(NS + "name", default="")
    desc = pm.findtext(NS + "description", default="")
    style = pm.findtext(NS + "styleUrl", default="")
    for tag in ("Point", "LineString", "Polygon"):
        for g in pm.iter(NS + tag):
            if tag == "Polygon":
                rings = [r.text.strip() for r in g.iter(NS + "coordinates")]
            else:
                rings = [g.findtext(NS + "coordinates").strip()]
            yield (name, tag, rings, g.findtext(NS + "tessellate"), desc, style)


def iter_kmz(path, on_element=None):
    """Read the doc.kml of a saved KMZ as a stream: the same (name, tag, rings, tessellate, description, style) tuples
    as kml_geoms, in document order, without holding the text or the whole tree (a finished placemark is released).
    The archive on disk is what is read — never the records given to the writer. on_element(el) sees every element
    when it ends (styles, ids) before a placemark is released."""
    with zipfile.ZipFile(path) as z, z.open("doc.kml") as fh:
        stack = []
        for ev, el in ET.iterparse(fh, events=("start", "end")):
            if ev == "start":
                stack.append(el)
                continue
            stack.pop()
            if on_element is not None:
                on_element(el)
            if el.tag == NS + "Placemark":
                yield from _placemark_geoms(el)
                if stack:
                    stack[-1].remove(el)
                el.clear()


class KmzGeoms:
    """The geometry tuples of a saved KMZ, re-read from the archive on every iteration (for the overlay picture and
    the round-trip check, which used to receive the whole parsed list)."""

    def __init__(self, path):
        self.path = str(path)

    def __iter__(self):
        return iter_kmz(self.path)


def kmz_contains(path, needles):
    """{needle: found} for substrings of the saved doc.kml, searched as UTF-8 bytes in a stream with an overlap
    (the same answer as `needle in text`)."""
    enc = {n: n.encode("utf-8") for n in needles}
    found = {n: False for n in needles}
    keep = max(len(b) for b in enc.values()) - 1
    tail = b""
    with zipfile.ZipFile(path) as z, z.open("doc.kml") as fh:
        while not all(found.values()):
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            buf = tail + chunk
            for n, b in enc.items():
                if not found[n] and b in buf:
                    found[n] = True
            tail = buf[-keep:] if keep > 0 else b""
    return found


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
    """Read the saved KMZ back from disk and run the structural checks, in one streamed pass over its doc.kml (plus a
    second pass only to name the sources of duplicated polygons, and a byte search for two texts). Checks that need a
    style are evaluated after the pass, so they do not rely on the writer putting styles first. Returns
    (checks, issues, geoms); geoms re-reads the archive when iterated (overlay picture)."""
    chk = collections.OrderedDict()
    issues = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    chk["19 KMZ valid"] = "doc.kml" in names
    styles = {}

    def keep_style(el):
        if el.tag == NS + "Style":
            styles[el.get("id")] = el
    poly_styles = collections.Counter()          # styleUrl of every polygon
    dec_ok, tess_ok = True, True
    bad = npoly = 0
    seen = collections.Counter()                 # (name, tag, sha256 of the outer ring) of every polygon
    untr = []
    nlabs, badl = 0, []
    trees = 0
    colours = collections.Counter()              # (styleUrl, RGB in the description) -> placemarks
    for name, tag, rings, tess, desc, st in iter_kmz(path, keep_style):
        if dec_ok and not all(len(c.split(",")[0].split(".")[-1]) >= 7 for r in rings for c in r.split()[:2]):
            dec_ok = False
        if tag in ("LineString", "Polygon") and tess != "1":
            tess_ok = False
        if tag == "Polygon":
            poly_styles[st] += 1
            npoly += 1
            pg = Polygon(parse_coords(rings[0]), [parse_coords(r) for r in rings[1:]])
            if not pg.is_valid:
                bad += 1
                issues.append(f'invalid polygon "{name}"')
            seen[(name, tag, hashlib.sha256(rings[0].encode("utf-8")).digest())] += 1
        if not re.search(r"handle|DERIVED|printed on plate|Source", desc):
            untr.append(name)
        if st.startswith("#label"):
            nlabs += 1
            if FMT_CODES.search(name):
                badl.append(name)
        if st.startswith("#tree"):
            trees += 1
        m = re.search(r"RGB \((\d+), (\d+), (\d+)\)", desc)
        if m:
            colours[(st, tuple(int(v) for v in m.groups()))] += 1
    poly_ok = True
    for st in poly_styles:
        s = styles.get(st.lstrip("#"))
        ls = s.find(NS + "LineStyle") if s is not None else None
        ps = s.find(NS + "PolyStyle") if s is not None else None
        if ls is None or ps is None or float(ls.findtext(NS + "width")) < 2 or ps.findtext(NS + "outline") != "1" \
                or not ls.findtext(NS + "color").startswith("ff"):
            poly_ok = False
    chk["18 polygon outline visible"] = poly_ok
    chk["19 ≥7 decimals"] = dec_ok
    chk["19 tessellate=1"] = tess_ok
    chk["3 polygons valid"] = (bad == 0, f"{npoly - bad}/{npoly} valid")
    dups = [k for k, v in seen.items() if v > 1]
    dup_src = []
    if dups:
        want = set(dups)
        hs_of = collections.defaultdict(set)
        for n, tag, r, _, d, _ in iter_kmz(path):
            if tag == "Polygon":
                k = (n, tag, hashlib.sha256(r[0].encode("utf-8")).digest())
                if k in want:
                    hs_of[k].update(re.findall(r"handle (\w+)", d))
        dup_src = [(k[0], sorted(hs_of[k])) for k in dups]
    chk["4 no duplicate polygons"] = (len(dups) == 0 or all(len(h) > 1 for _, h in dup_src),
                                      f"{len(dups)} identical pairs" + (" — duplicated entities in the DXF itself (kept, zero loss): "
                                                                        + "; ".join(f"{n} {'='.join(h)}" for n, h in dup_src) if dups else ""))
    chk["6 zero invented (every placemark traceable)"] = (len(untr) == 0, f"{len(untr)} untraceable")
    chk["8 labels clean"] = (len(badl) == 0, f"{nlabs} labels, {len(badl)} with codes")
    lease_txt = f">{xesc(lease_name)}<"
    found = kmz_contains(path, ["UNMAPPED", lease_txt])
    chk["9 no UNMAPPED folder"] = not found["UNMAPPED"]
    chk["10 plantation count"] = (trees == tree_count_src, f"source {tree_count_src} = output {trees}")
    chk["14 lease present"] = found[lease_txt]
    cbad = cn = 0
    for (st, rgb), n in colours.items():
        s = styles.get(st.lstrip("#"))
        col = None
        for sub in ("LineStyle", "IconStyle"):
            el = s.find(NS + sub)
            if el is not None and el.findtext(NS + "color"):
                col = el.findtext(NS + "color")
                break
        if col is None:
            continue
        cn += n
        if kml_decode(col)[0] != rgb:
            cbad += n
    chk["16 colours = source (aabbggrr decoded)"] = (cbad == 0, f"{cn - cbad}/{cn} match")
    return chk, issues, KmzGeoms(path)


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
