"""Synthetic IBM mining-plan DXFs for the deterministic engine tests (not real survey data).

The generator draws the same small lease on several plates the way consultancy drafters do it
(plate frame, title, INDEX with swatches, year-wise colour index, pillar letters, printed
pillar coordinates on the surface plan) and lets each test change one thing at a time:
units, rotation against grid north, UTM drawing coordinates, a rotated plate, shifted letters.
"""
from __future__ import annotations

import math
import os
import re

import ezdxf
from pyproj import Transformer
from shapely.geometry import Polygon

LEASE = [(0.0, 0.0), (210.0, 8.0), (204.0, 206.0), (-4.0, 198.0)]
LETTERS = ["A", "B", "C", "D"]
E0, N0, EPSG = 512345.0, 2723456.0, 32643        # UTM 43N, about 24.6 N 75.1 E
YEAR_ACI = {1: 5, 2: 4}


def lease_area_ha():
    return Polygon(LEASE).area / 10000


def dms(x, pos, neg):
    h = pos if x >= 0 else neg
    x = abs(x)
    d = int(x)
    m = int((x - d) * 60)
    s = (x - d - m / 60) * 3600
    if round(s, 2) >= 60:
        m, s = m + 1, 0.0
    return f"{h}{d} {m:02d} {s:05.2f}"


def true_lonlat(rot_deg=0.0):
    tf = Transformer.from_crs(EPSG, 4326, always_xy=True)
    a = math.radians(rot_deg)
    out = []
    for x, y in LEASE:
        e = E0 + x * math.cos(a) - y * math.sin(a)
        n = N0 + x * math.sin(a) + y * math.cos(a)
        out.append(tf.transform(e, n))
    return out


def make_plan(path, *, units=1.0, rot_deg=0.0, utm=False, shift_letters=False, rotate_plate_deg=0.0,
              plates=("SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN", "PROPOSED SECOND YEAR WORKING PLAN"),
              ml="99/2020", trees=6, extra_vertex_plate=None, decoy_plate=None, bad_plate=None, coords="letters",
              index_furniture=False, symmetric=False):
    """units: drawing units per metre (1 = metres, 1000 = millimetres). rot_deg: grid north vs drawing north.
    utm: draw the first plate in UTM coordinates. rotate_plate_deg: map of the last plate rotated on its sheet.
    extra_vertex_plate: that plate's lease has an extra collinear vertex (5 corners).
    decoy_plate: on that plate the pillar letters sit at the barrier ring, drawn continuous (lease misdetected).
    bad_plate: that plate's lease really differs (corner C moved 25 m / 15 m) — cannot be aligned.
    coords: "letters" (beside each corner letter), "none", "table_dms" (Pillar | Lat DMS | Lon DMS table on the
    sheet), "table_utm" (Easting / Northing table + 'UTM ZONE 43 N' note), "table_utm_nozone".
    index_furniture: the first plate's INDEX also holds the plan title (with a line beside it), a certificate
    and a coordinate-table heading — sheet furniture that must not become feature categories."""
    doc = ezdxf.new("R2013", setup=True)
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    k = units
    lonlat = true_lonlat(rot_deg)
    cx, cy = Polygon(LEASE).centroid.coords[0]

    for i, title in enumerate(plates):
        if utm:
            a = math.radians(rot_deg)
            ox, oy = E0, N0

            def M(p, a=a, ox=ox, oy=oy):
                x, y = p
                return ((ox + x * math.cos(a) - y * math.sin(a)) * k, (oy + x * math.sin(a) + y * math.cos(a)) * k)
        else:
            ox, oy = i * 900.0, 0.0
            rp = math.radians(rotate_plate_deg) if (rotate_plate_deg and i == len(plates) - 1) else 0.0

            def M(p, ox=ox, oy=oy, rp=rp):
                x, y = p
                if rp:
                    x, y = (cx + (x - cx) * math.cos(rp) - (y - cy) * math.sin(rp), cy + (x - cx) * math.sin(rp) + (y - cy) * math.cos(rp))
                return ((ox + x) * k, (oy + y) * k)

        def S(p, ox=ox, oy=oy):           # sheet furniture (frame, title, index): never rotated
            if utm:
                return ((E0 + p[0]) * k, (N0 + p[1]) * k)
            return ((ox + p[0]) * k, (oy + p[1]) * k)

        def poly(pts, closed=True, **attr):
            return msp.add_lwpolyline([M(p) for p in pts], close=closed, dxfattribs=attr)

        def text(s, p, h, sheet=False, **attr):
            t = msp.add_text(s, height=h * k, dxfattribs=attr)
            t.set_placement(S(p) if sheet else M(p))
            return t

        year = {"FIRST": 1, "SECOND": 2}.get(title.split()[1], 0) if title.startswith("PROPOSED") else 0
        # frame + title block
        msp.add_lwpolyline([S(p) for p in [(-120, -120), (640, -120), (640, 420), (-120, 420)]], close=True)
        text(f"{title} OF M.L.NO.- {ml}", (0, 360), 10, sheet=True)
        text(f"PLATE NO. {i + 1}", (480, -100), 4, sheet=True)
        mt = msp.add_mtext(f"Village - Testpur, Teh.-Demo, Distt.- Sample\\PMineral - Limestone\\PLessee - Test Lessee\\P"
                           f"Area - {lease_area_ha():.2f} Hect. , Scale -1:1000", dxfattribs={"char_height": 3 * k})
        mt.set_location(S((300, -60)))
        # lease, barrier, letters
        ring = list(LEASE)
        if i == extra_vertex_plate:
            ring = [ring[0], ((ring[0][0] + ring[1][0]) / 2, (ring[0][1] + ring[1][1]) / 2)] + ring[1:]
        if i == bad_plate:
            ring = [ring[0], ring[1], (ring[2][0] + 25, ring[2][1] + 15), ring[3]]
        poly(ring, color=1)
        bar = Polygon(LEASE).buffer(-7.5, join_style=2)
        bar_pts = list(bar.exterior.coords)[:-1]
        if i == decoy_plate:
            poly(bar_pts, color=1)
        else:
            poly(bar_pts, color=1, linetype="DASHED")
        for j, (v, L) in enumerate(zip(LEASE, LETTERS)):
            if i == decoy_plate:
                v = min(bar_pts, key=lambda q: math.dist(q, v))
            dx, dy = v[0] - cx, v[1] - cy
            n = math.hypot(dx, dy)
            off = -2 if i == decoy_plate else 4
            text(L, (v[0] + off * dx / n, v[1] + off * dy / n), 3, color=1)
            if i == 0 and coords == "letters":
                src = (j - 1) % 4 if shift_letters else j
                lon, lat = lonlat[src]
                m = msp.add_mtext(f"{dms(lat, 'N', 'S')}\\P{dms(lon, 'E', 'W')}", dxfattribs={"char_height": 2 * k, "color": 1})
                m.set_location(M((v[0] + 12 * dx / n, v[1] + 12 * dy / n)))
        if i == 0 and coords.startswith("table"):
            tf_utm = Transformer.from_crs(4326, EPSG, always_xy=True)
            ty = 200.0
            text("PILLAR", (440, ty), 3, sheet=True)
            text("LATITUDE" if coords == "table_dms" else "EASTING", (470, ty), 3, sheet=True)
            text("LONGITUDE" if coords == "table_dms" else "NORTHING", (530, ty), 3, sheet=True)
            for j, L in enumerate(LETTERS):
                y_ = ty - 8 * (j + 1)
                lon, lat = lonlat[j]
                text(L, (445, y_), 3, sheet=True)
                if coords == "table_dms":
                    text(dms(lat, "N", "S")[1:].replace(" ", "°", 1).replace(" ", "'", 1) + '"', (470, y_), 3, sheet=True)
                    text(dms(lon, "E", "W")[1:].replace(" ", "°", 1).replace(" ", "'", 1) + '"', (530, y_), 3, sheet=True)
                else:
                    e, n = tf_utm.transform(lon, lat)
                    text(f"{e:.3f}", (470, y_), 3, sheet=True)
                    text(f"{n:.3f}", (530, y_), 3, sheet=True)
            if coords == "table_utm":
                text("CO-ORDINATES IN WGS 84 / UTM ZONE 43 N", (440, ty + 10), 3, sheet=True)
        # existing pit with RL, road
        poly([(60, 60), (110, 62), (112, 100), (64, 104)], color=7)
        text("312", (80, 80), 2.5, color=7)
        poly([(20, 20), (100, 30), (180, 40), (190, 150)], closed=False, color=64, linetype="DASHED")
        # index
        hx, hy = 300.0, 330.0
        text("INDEX", (hx, hy), 4, sheet=True)
        rows = [("LEASE BOUNDARY", lambda y: msp.add_line(S((hx - 30, y + 1)), S((hx + 10, y + 1)), dxfattribs={"color": 1})),
                ("7.5M. STATUTORY BARRIER", lambda y: msp.add_line(S((hx - 30, y + 1)), S((hx + 10, y + 1)), dxfattribs={"color": 1, "linetype": "DASHED"})),
                ("EXIST. PIT", lambda y: msp.add_lwpolyline([S((hx - 30, y)), S((hx + 10, y)), S((hx + 10, y + 2)), S((hx - 30, y + 2))], close=True, dxfattribs={"color": 7})),
                ("PROP. ROAD", lambda y: msp.add_line(S((hx - 30, y + 1)), S((hx + 10, y + 1)), dxfattribs={"color": 64, "linetype": "DASHED"}))]
        if index_furniture and i == 0:
            rows += [(f"{title} & SECTION OF M.L.NO.-{ml}", lambda y: msp.add_line(S((hx - 30, y + 1)), S((hx + 10, y + 1)), dxfattribs={"color": 5}))]
            rows += [("CERTIFIED THAT THE PLAN IS CORRECT", lambda y: msp.add_line(S((hx - 30, y + 1)), S((hx + 10, y + 1)), dxfattribs={"color": 7}))]
            rows += [("LATITUDE LONGITUDE", lambda y: None)]
        if year:
            def reject_sw(y):
                h = msp.add_hatch(color=YEAR_ACI[1])
                h.set_pattern_fill("AR-B88", color=YEAR_ACI[1], scale=0.02 * k)
                h.paths.add_polyline_path([S((hx - 30, y)), S((hx + 10, y)), S((hx + 10, y + 3)), S((hx - 30, y + 3))], is_closed=True)

            def tree_sw(y):
                msp.add_lwpolyline([S((hx - 10 + 1.2 * math.cos(t * math.pi / 3), y + 1.5 + 1.2 * math.sin(t * math.pi / 3))) for t in range(6)], close=True, dxfattribs={"color": 3})
                msp.add_lwpolyline([S((hx - 10.2, y - 0.2)), S((hx - 9.8, y - 0.2)), S((hx - 9.8, y + 0.3)), S((hx - 10.2, y + 0.3))], close=True, dxfattribs={"color": 15})
            rows += [("PROP. MINERAL REJECT", reject_sw), ("PROP. PLANTATION", tree_sw)]
        lx = hx + 16
        y = hy - 8
        for lab, draw in rows:
            text(lab, (lx, y), 3, sheet=True)
            # swatch sits left of the label column
            draw_y = y

            def SW(p, lx=lx):
                return p
            draw(draw_y)
            y -= 8
        if year:
            text("PROP. YEAR WISE WORKING", (lx, y), 3, sheet=True)
            for yy in range(1, 3):
                text(["I", "II"][yy - 1], (lx + 60 + 15 * yy, y - 6), 3, sheet=True, color=YEAR_ACI[yy])
            # year working (cumulative), reject dump, plantation
            w1 = [(120, 120), (180, 122), (182, 172), (122, 170)]
            w2 = [(120, 70), (180, 72), (180, 122), (120, 120)]
            poly(w1, color=YEAR_ACI[1])
            text("300", (150, 145), 2.5, color=YEAR_ACI[1])
            if year >= 2:
                poly(w2, color=YEAR_ACI[2])
                text("295", (150, 95), 2.5, color=YEAR_ACI[2])
            dump = [(20, 140), (50, 140), (50, 170), (20, 170)]
            poly(dump, color=YEAR_ACI[1])
            h = msp.add_hatch(color=YEAR_ACI[1])
            h.set_pattern_fill("AR-B88", color=YEAR_ACI[1], scale=0.02 * k)
            h.paths.add_polyline_path([M(p) for p in dump], is_closed=True)
            for t in range(trees):
                tx, ty = 30 + 10 * t, 185
                poly([(tx + 1.2 * math.cos(a * math.pi / 3), ty + 1.2 * math.sin(a * math.pi / 3)) for a in range(6)], color=3)
                poly([(tx - 0.2, ty - 1.6), (tx + 0.2, ty - 1.6), (tx + 0.2, ty - 1.1), (tx - 0.2, ty - 1.1)], color=15)
        if utm:
            break
    doc.saveas(path)
    return path


LARGE_PLATES = ("SURFACE PLAN", "PROPOSED FIRST YEAR WORKING PLAN", "PROPOSED SECOND YEAR WORKING PLAN", "SURFACE GEOLOGICAL PLAN",
                "MINE LAYOUT PLAN", "PROGRESSIVE CLOSURE PLAN", "CONCEPTUAL PLAN", "FINANCIAL ASSURANCE PLAN")


def make_large_plan(path, contours_per_plate=1000, vertices=20, plates=LARGE_PLATES, seed=7):
    """A synthetic plan made large by many contour polylines inside every plate's map region (layer CONTOUR).
    The base plan is written with ezdxf; the bulk is streamed straight into the ENTITIES section as raw DXF
    text (unique handles above the base drawing's), so building a several-hundred-MB file needs little memory."""
    import random
    base = str(path) + ".base.dxf"
    make_plan(base, plates=plates)
    rnd = random.Random(seed)
    text = open(base, "r", encoding="utf-8").read()
    owner = re.search(r"\n  0\nLWPOLYLINE\n  5\n[0-9A-F]+\n330\n([0-9A-F]+)\n", text).group(1)
    i_end = text.index("\n  0\nENDSEC", text.index("\n  2\nENTITIES"))
    handle = 0x200000
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        out.write(re.sub(r"(\$HANDSEED\n  5\n)[0-9A-F]+", lambda m: m.group(1) + "FFFFFFF", text[:i_end + 1], count=1))
        for i in range(len(plates)):
            ox = i * 900.0
            for c in range(contours_per_plate):
                y0 = 8 + 190 * rnd.random()
                x0 = 6 + 60 * rnd.random()
                pts = []
                for v in range(vertices):
                    pts.append((ox + x0 + v * 7.0, y0 + 2.5 * math.sin(v / 3.0 + c)))
                parts = [f"  0\nLWPOLYLINE\n  5\n{handle:X}\n330\n{owner}\n100\nAcDbEntity\n  8\nCONTOUR\n 62\n     8\n100\nAcDbPolyline\n 90\n{vertices}\n 70\n     0\n 43\n0.0\n"]
                parts += [f" 10\n{x:.4f}\n 20\n{y:.4f}\n" for x, y in pts]
                out.write("".join(parts))
                handle += 1
        out.write(text[i_end + 1:])
    os.remove(base)
    return path


def add_unknown_signatures(path, plates=3):
    """Add objects no index or rule explains to each plate's map (two open polylines on layer MYSTERY, colour 33, and a
    circle on layer ODDITY, colour 150), so a conversion lists them in new_signatures.json for review. Returns path."""
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    for i in range(plates):
        ox = i * 900.0
        for j in range(2):
            msp.add_lwpolyline([(ox + 140 + j * 8, 30), (ox + 150 + j * 8, 32), (ox + 152 + j * 8, 50)],
                               dxfattribs={"layer": "MYSTERY", "color": 33})
        msp.add_circle((ox + 60, 120), 3, dxfattribs={"layer": "ODDITY", "color": 150})
    doc.saveas(path)
    return path
