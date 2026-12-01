"""Representative large-entity fixtures for batched mode (synthetic, not survey data).

A real 1.75 GB drawing failed while indexing because single entities were huge — linked POLYLINEs of 15–33 MB
(hundreds of thousands of VERTEX records). File size alone does not exercise that. These writers stream raw DXF
text (unique handles above the base plan's) into a normal synthetic plan, so a test can put one enormous entity —
or many small ones, a big hatch, a large BLOCKS section — exactly where it wants, cheaply:

    make_fixture(path, entities=[lambda w, ox: polyline(w, zigzag(200_000, ox), bulge_every=50)])

ox is the x offset of the first plate (plates are 900 drawing units apart; the lease of each plate lies in
x 0..210, y 0..206 from its offset). Entities get colour 8 by default, which the synthetic legend resolves as plain
linework; colour 7 would make them pit outlines, which the builder unions and snaps together (a CPU cost that
grows with vertex count — tested separately).
"""
from __future__ import annotations

import math
import os
import re

from ibm_synth import LARGE_PLATES, make_plan

PLATE_DX = 900.0


class Writer:
    def __init__(self, out, owner, start=0x300000):
        self.out, self.owner, self.handle = out, owner, start

    def h(self):
        self.handle += 1
        return f"{self.handle:X}"

    def write(self, s):
        self.out.write(s)


# ------------------------------------------------------------------ point sets inside a plate's lease area
def zigzag(n, ox=0.0, oy=0.0):
    """A dense survey-like line: sweeps across the lease area while climbing (open)."""
    pts = []
    for i in range(n):
        t = i / max(n - 1, 1)
        pts.append((ox + 10 + 180 * (0.5 + 0.5 * math.sin(i * 0.013)), oy + 12 + 178 * t))
    return pts


def ring(n, ox=0.0, cx=105.0, cy=100.0, r=80.0):
    """A dense closed outline (village / khasra boundary style)."""
    return [(ox + cx + (r + 3 * math.sin(i * 0.37)) * math.cos(2 * math.pi * i / n),
             cy + (r + 3 * math.sin(i * 0.37)) * math.sin(2 * math.pi * i / n)) for i in range(n)]


def across(n, ox0, ox1, y=150.0):
    """A line from the first plate's lease into the next plate's (crosses batch boundaries)."""
    return [(ox0 + 100 + (ox1 - ox0) * i / max(n - 1, 1), y + 5 * math.sin(i * 0.1)) for i in range(n)]


# ------------------------------------------------------------------ entity writers
def _ocs_x(x, extrusion):
    return -x if extrusion else x                    # extrusion (0, 0, -1): OCS x = -WCS x


def polyline(w, pts, layer="CADASTRAL", closed=False, bulge_every=0, bulge=0.3, curve_fit=False, extrusion=False,
             width=0.0, three_d=False, color=8):
    """POLYLINE + one VERTEX record per point + SEQEND (the structure that made the real file fail)."""
    H = w.h()
    flags = (1 if closed else 0) | (2 if curve_fit else 0) | (8 if three_d else 0)
    sub = "AcDb3dPolyline" if three_d else "AcDb2dPolyline"
    head = f"  0\nPOLYLINE\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n"
    if color is not None:
        head += f" 62\n{color:6d}\n"
    head += f"100\n{sub}\n 66\n     1\n 10\n0.0\n 20\n0.0\n 30\n0.0\n 70\n{flags:6d}\n"
    if width:
        head += f" 40\n{width}\n 41\n{width}\n"
    if extrusion:
        head += "210\n0.0\n220\n0.0\n230\n-1.0\n"
    w.write(head)
    vsub = "AcDb3dPolylineVertex" if three_d else "AcDb2dVertex"
    buf = []
    for i, (x, y) in enumerate(pts):
        vf = 32 if three_d else (1 if curve_fit and i % 2 else 0)
        b = f" 42\n{bulge}\n" if bulge_every and i % bulge_every == 0 and not three_d else ""
        buf.append(f"  0\nVERTEX\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n100\nAcDbVertex\n100\n{vsub}\n"
                   f" 10\n{_ocs_x(x, extrusion):.6f}\n 20\n{y:.6f}\n 30\n{0.5 * (i % 3) if three_d else 0.0}\n{b} 70\n{vf:6d}\n")
        if len(buf) >= 4000:
            w.write("".join(buf))
            buf.clear()
    w.write("".join(buf))
    w.write(f"  0\nSEQEND\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n")
    return H


def lwpolyline(w, pts, layer="CONTOUR", closed=False, bulge_every=0, bulge=-0.4, width=0.0, extrusion=False, color=8):
    """One LWPOLYLINE record holding every vertex (an LWPOLYLINE of 50 MB is a single record)."""
    H = w.h()
    head = f"  0\nLWPOLYLINE\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n"
    if color is not None:
        head += f" 62\n{color:6d}\n"
    head += f"100\nAcDbPolyline\n 90\n{len(pts)}\n 70\n{1 if closed else 0:6d}\n 43\n{width}\n"
    w.write(head)
    buf = []
    for i, (x, y) in enumerate(pts):
        b = f" 42\n{bulge}\n" if bulge_every and i % bulge_every == 0 else ""
        buf.append(f" 10\n{_ocs_x(x, extrusion):.6f}\n 20\n{y:.6f}\n{b}")
        if len(buf) >= 8000:
            w.write("".join(buf))
            buf.clear()
    w.write("".join(buf))
    if extrusion:
        w.write("210\n0.0\n220\n0.0\n230\n-1.0\n")
    return H


def polyface(w, n, ox=0.0, layer="MESH"):
    """A polyface mesh: n vertex records (flags 192) and n - 2 face records (flags 128, no position)."""
    H = w.h()
    w.write(f"  0\nPOLYLINE\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n 62\n     8\n100\nAcDbPolyFaceMesh\n 66\n     1\n"
            f" 10\n0.0\n 20\n0.0\n 30\n0.0\n 70\n    64\n 71\n{n}\n 72\n{n - 2}\n")
    buf = []
    for x, y in ring(n, ox, r=40.0):
        buf.append(f"  0\nVERTEX\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n100\nAcDbVertex\n100\nAcDbPolyFaceMeshVertex\n"
                   f" 10\n{x:.6f}\n 20\n{y:.6f}\n 30\n1.0\n 70\n   192\n")
    for i in range(n - 2):
        buf.append(f"  0\nVERTEX\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n100\nAcDbFaceRecord\n"
                   f" 10\n0.0\n 20\n0.0\n 30\n0.0\n 70\n   128\n 71\n1\n 72\n{i + 2}\n 73\n{i + 3}\n")
    w.write("".join(buf))
    w.write(f"  0\nSEQEND\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n")
    return H


def hatch(w, pts, ox=0.0, layer="HATCH", bulge_every=7):
    """A HATCH with a dense polyline boundary (with bulges) and an edge boundary (line, arc, ellipse, spline)."""
    H = w.h()
    out = [f"  0\nHATCH\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n 62\n     8\n100\nAcDbHatch\n 10\n0.0\n 20\n0.0\n 30\n0.0\n"
           f"210\n0.0\n220\n0.0\n230\n1.0\n  2\nSOLID\n 70\n     1\n 71\n     0\n 91\n        2\n"
           f" 92\n        7\n 72\n     1\n 73\n     1\n 93\n{len(pts)}\n"]
    for i, (x, y) in enumerate(pts):
        out.append(f" 10\n{x:.6f}\n 20\n{y:.6f}\n 42\n{0.2 if bulge_every and i % bulge_every == 0 else 0.0}\n")
        if len(out) >= 8000:
            w.write("".join(out))
            out.clear()
    cx, cy = ox + 105.0, 100.0
    out.append(f" 97\n        0\n 92\n        1\n 93\n        4\n"
               f" 72\n     1\n 10\n{cx - 30}\n 20\n{cy}\n 11\n{cx + 30}\n 21\n{cy}\n"
               f" 72\n     2\n 10\n{cx}\n 20\n{cy}\n 40\n30.0\n 50\n0.0\n 51\n180.0\n 73\n     1\n"
               f" 72\n     3\n 10\n{cx}\n 20\n{cy - 10}\n 11\n25.0\n 21\n0.0\n 40\n0.4\n 50\n180.0\n 51\n360.0\n 73\n     1\n"
               f" 72\n     4\n 94\n        3\n 73\n     0\n 74\n     0\n 95\n        8\n 96\n        4\n"
               + "".join(f" 40\n{k}\n" for k in (0, 0, 0, 0, 1, 1, 1, 1))
               + "".join(f" 10\n{x}\n 20\n{y}\n" for x, y in ((cx - 30, cy), (cx - 10, cy + 20), (cx + 10, cy + 20), (cx + 30, cy)))
               + f" 97\n        0\n 75\n     1\n 76\n     1\n 98\n        1\n 10\n{cx}\n 20\n{cy}\n")
    w.write("".join(out))
    return H


def spline(w, pts, layer="SPLINE"):
    """A non-rational cubic SPLINE with one control point per point (clamped uniform knots)."""
    H = w.h()
    n = len(pts)
    knots = [0] * 4 + list(range(1, n - 3)) + [n - 3] * 4
    out = [f"  0\nSPLINE\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n 62\n     8\n100\nAcDbSpline\n"
           f"210\n0.0\n220\n0.0\n230\n1.0\n 70\n     8\n 71\n     3\n 72\n{len(knots)}\n 73\n{n}\n 74\n     0\n"
           f" 42\n0.0000000001\n 43\n0.0000000001\n"]
    out += [f" 40\n{k}\n" for k in knots]
    out += [f" 10\n{x:.6f}\n 20\n{y:.6f}\n 30\n0.0\n" for x, y in pts]
    w.write("".join(out))
    return H


def small_lwpolylines(w, count, ox=0.0, vertices=6, layer="CONTOUR"):
    """Many small LWPOLYLINEs (the same bytes spread over many entities)."""
    buf = []
    for c in range(count):
        y0 = 12 + (c * 0.7) % 178
        x0 = 10 + (c * 3.1) % 120
        parts = [f"  0\nLWPOLYLINE\n  5\n{w.h()}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n 62\n     8\n100\nAcDbPolyline\n 90\n{vertices}\n 70\n     0\n 43\n0.0\n"]
        parts += [f" 10\n{ox + x0 + v * 9.0:.6f}\n 20\n{y0 + 1.5 * math.sin(v + c):.6f}\n" for v in range(vertices)]
        buf.append("".join(parts))
        if len(buf) >= 4000:
            w.write("".join(buf))
            buf.clear()
    w.write("".join(buf))


def insert(w, name, x, y, scale=1.0, layer="SYMBOLS", attrib=None):
    H = w.h()
    s = (f"  0\nINSERT\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n100\nAcDbBlockReference\n"
         + (" 66\n     1\n" if attrib else "")
         + f"  2\n{name}\n 10\n{x:.6f}\n 20\n{y:.6f}\n 30\n0.0\n 41\n{scale}\n 42\n{scale}\n 43\n{scale}\n")
    if attrib:
        s += (f"  0\nATTRIB\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n100\nAcDbText\n 10\n{x + 2:.6f}\n 20\n{y + 1:.6f}\n"
              f" 30\n0.0\n 40\n1.0\n  1\n{attrib}\n100\nAcDbAttribute\n  2\nTAG\n 70\n     0\n"
              f"  0\nSEQEND\n  5\n{w.h()}\n330\n{H}\n100\nAcDbEntity\n  8\n{layer}\n")
    w.write(s)
    return H


def blocks(w, count, lines_per_block, nested_every=10):
    """count block definitions BLK0..; each holds lines_per_block LINEs; every nested_every-th block also inserts
    the previous block (nesting). Returns the names."""
    names = []
    for b in range(count):
        name = f"BLK{b}"
        BH = w.h()
        out = [f"  0\nBLOCK\n  5\n{BH}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n0\n100\nAcDbBlockBegin\n  2\n{name}\n 70\n     0\n"
               f" 10\n0.0\n 20\n0.0\n 30\n0.0\n  3\n{name}\n  1\n\n"]
        for i in range(lines_per_block):
            a = 2 * math.pi * i / lines_per_block
            out.append(f"  0\nLINE\n  5\n{w.h()}\n330\n{BH}\n100\nAcDbEntity\n  8\n0\n100\nAcDbLine\n"
                       f" 10\n0.0\n 20\n0.0\n 30\n0.0\n 11\n{(1 + b % 3) * math.cos(a):.6f}\n 21\n{(1 + b % 3) * math.sin(a):.6f}\n 31\n0.0\n")
        if b and b % nested_every == 0:
            out.append(f"  0\nINSERT\n  5\n{w.h()}\n330\n{BH}\n100\nAcDbEntity\n  8\n0\n100\nAcDbBlockReference\n  2\nBLK{b - 1}\n"
                       f" 10\n4.0\n 20\n0.0\n 30\n0.0\n")
        out.append(f"  0\nENDBLK\n  5\n{w.h()}\n330\n{BH}\n100\nAcDbEntity\n  8\n0\n100\nAcDbBlockEnd\n")
        w.write("".join(out))
        names.append(name)
    return names


# ------------------------------------------------------------------ assembling a fixture
def make_fixture(path, plates=LARGE_PLATES[:2], entities=(), block_writer=None):
    """A synthetic plan (make_plan) with extra block definitions (block_writer(w)) and extra entities (each
    f(w, ox) for the first plate's offset ox = 0) streamed into it. Returns the path."""
    base = str(path) + ".base.dxf"
    make_plan(base, plates=plates)
    text = open(base, "r", encoding="utf-8").read()
    os.remove(base)
    owner = re.search(r"\n  0\nLWPOLYLINE\n  5\n[0-9A-F]+\n330\n([0-9A-F]+)\n", text).group(1)
    i_blk = text.index("\n  0\nENDSEC", text.index("\n  2\nBLOCKS"))
    i_ent = text.index("\n  0\nENDSEC", text.index("\n  2\nENTITIES"))
    text = re.sub(r"(\$HANDSEED\n  5\n)[0-9A-F]+", lambda m: m.group(1) + "FFFFFFF", text, count=1)
    i_blk = text.index("\n  0\nENDSEC", text.index("\n  2\nBLOCKS"))
    i_ent = text.index("\n  0\nENDSEC", text.index("\n  2\nENTITIES"))
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        w = Writer(out, owner)
        out.write(text[:i_blk + 1])
        if block_writer:
            block_writer(w)
        out.write(text[i_blk + 1:i_ent + 1])
        for f in entities:
            f(w, 0.0)
        out.write(text[i_ent + 1:])
    return path


def texts(w, count, ox=0.0, layer="SPOT_LEVELS"):
    """Many small TEXT labels (spot levels) inside the lease area — every one goes to the global skeleton."""
    buf = []
    for c in range(count):
        x, y = ox + 10 + (c * 7.3) % 190, 12 + (c * 3.7) % 180
        buf.append(f"  0\nTEXT\n  5\n{w.h()}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n100\nAcDbText\n"
                   f" 10\n{x:.4f}\n 20\n{y:.4f}\n 30\n0.0\n 40\n0.8\n  1\n{300 + (c % 997) / 10:.1f}\n100\nAcDbText\n")
        if len(buf) >= 4000:
            w.write("".join(buf))
            buf.clear()
    w.write("".join(buf))


def leader(w, pts, layer="LEADERS"):
    """A LEADER — a type without a streaming parser (measured through ezdxf when it is small enough)."""
    H = w.h()
    out = [f"  0\nLEADER\n  5\n{H}\n330\n{w.owner}\n100\nAcDbEntity\n  8\n{layer}\n 62\n     8\n100\nAcDbLeader\n  3\nStandard\n"
           f" 71\n     1\n 72\n     0\n 73\n     3\n 74\n     0\n 75\n     0\n 40\n0.0\n 41\n0.0\n 76\n{len(pts)}\n"]
    out += [f" 10\n{x:.6f}\n 20\n{y:.6f}\n 30\n0.0\n" for x, y in pts]
    w.write("".join(out))
    return H
