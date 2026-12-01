"""Streaming DXF scanner for batched mode (engine 1.4.0): one read of the file, memory independent of entity size.

The file is read in chunks. Each chunk is split into (group code, value) tags once, and the tags are handed to
small state machines that keep only what an index row needs. No entity is ever held whole:

* POLYLINE → VERTEX … → SEQEND: vertex count, first / last vertex, flags, the bulge waiting for the next vertex
  and a running box. A POLYLINE of a million VERTEX records costs the same memory as a LINE.
* LWPOLYLINE: the same, fed tag by tag across chunks (an LWPOLYLINE of 50 MB is one record).
* Bulges: the exact box of each arc (end points plus the quadrant points the arc passes).
* ARC / CIRCLE: exact box of the arc / circle. ELLIPSE: the exact box of the whole ellipse from its full 3D basis
  (major axis, extrusion and ratio): a tilted ellipse can reach farther in XY through its minor axis than through
  the XY part of its major axis. A basis that cannot be formed leaves the ellipse unmeasured (never undersized).
  SPLINE: control points and fit points (the curve lies inside the control polygon's hull).
* HATCH: boundary paths are parsed (polyline paths with bulges, line / arc / ellipse / spline edges); the
  elevation point and pattern data are not coordinates and are skipped.
* Object coordinate systems (non-default extrusion): the box is built in the OCS and its corners are carried
  to world coordinates (LWPOLYLINE, 2D POLYLINE, ARC, CIRCLE, SOLID, TRACE, HATCH, INSERT point).
* INSERT + ATTRIB … + SEQEND, DIMENSION: the parameters of the box (block name, 3D insertion point, X / Y / Z
  scale, extrusion, MINSERT grid, attribute positions) — resolved against block extents after the scan.
* Z: every entity also gets a Z range (world, or block coordinates inside a block). Only a tilted INSERT (extrusion
  with an X or Y component) turns Z into XY, so the box of a block is 3D and a tilted insert is bounded by a sphere.
* Any other type (LEADER, MLINE, IMAGE, ACAD_TABLE, MULTILEADER, proxies …): the record is kept up to
  `buffer_cap` bytes and measured by ezdxf. A larger record is not kept: it is reported as unmeasured and, having
  no box, goes to every batch (never dropped).

The BLOCKS section is read by the same machines: each block's 3D extents (its own entities plus nested inserts),
its byte range (so a subset can carry only the block definitions it needs) and the blocks it refers to. A block
child that cannot be measured (oversized or unreadable record) is not unioned away: the block records it, and
every INSERT / DIMENSION that reaches it (through any nesting) is left unmeasured and goes to every batch. The
layer table is read from TABLES. Paper-space entities (group 67 = 1) are counted, not indexed.

Cancellation is checked between chunks, so it is as responsive inside one huge entity as anywhere else.
"""
from __future__ import annotations

import json
import math
from itertools import accumulate

# ------------------------------------------------------------------ group codes
def _forms(n):
    s = str(n).encode()
    out = set()
    for w in range(len(s), max(len(s), 3) + 1):
        p = b" " * (w - len(s)) + s
        out |= {p, p + b"\r", p + b" ", p + b" \r"}
    return out


CODE = {}
for _n in range(0, 1072):
    for _f in _forms(_n):
        CODE[_f] = _n
del _n, _f


def _int_code(c):
    try:
        return int(c)
    except ValueError:
        return -1


def codes_of(codes):
    ci = list(map(CODE.get, codes))
    if None in ci:
        ci = [x if x is not None else _int_code(c) for x, c in zip(ci, codes)]
    return ci


# ------------------------------------------------------------------ geometry helpers
TAU = 2 * math.pi
HALF_PI = math.pi / 2
ARC_PAD = 1e-3      # arcs are widened by 0.1 % of their radius: CAD and ezdxf draw them through Bezier curves, which
                    # leave the true circle by up to ~0.03 % of the radius


def bulge_box(x1, y1, x2, y2, b):
    """Exact box of the arc from (x1, y1) to (x2, y2) with bulge b (counter-clockwise for b > 0)."""
    dx, dy = x2 - x1, y2 - y1
    c = math.hypot(dx, dy)
    xs, ys = [x1, x2], [y1, y2]
    if c > 0.0 and b:
        d = (c / 2) * (1 - b * b) / (2 * b)              # centre offset from the chord midpoint, along the left normal
        cx, cy = (x1 + x2) / 2 - dy / c * d, (y1 + y2) / 2 + dx / c * d
        r = math.hypot(x1 - cx, y1 - cy)
        a1, a2 = math.atan2(y1 - cy, x1 - cx), math.atan2(y2 - cy, x2 - cx)
        if b < 0:
            a1, a2 = a2, a1
        sweep = (a2 - a1) % TAU
        for k in range(4):
            ang = k * HALF_PI
            if (ang - a1) % TAU <= sweep + 1e-12:
                xs.append(cx + r * math.cos(ang))
                ys.append(cy + r * math.sin(ang))
        pad = ARC_PAD * r
        return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    return min(xs), min(ys), max(xs), max(ys)


def arc_box(cx, cy, r, start_deg, end_deg):
    """Exact box of a counter-clockwise arc (ARC entity, angles in degrees)."""
    a1, a2 = math.radians(start_deg), math.radians(end_deg)
    sweep = (a2 - a1) % TAU
    if sweep == 0.0:
        sweep = TAU
    xs = [cx + r * math.cos(a1), cx + r * math.cos(a2)]
    ys = [cy + r * math.sin(a1), cy + r * math.sin(a2)]
    for k in range(4):
        ang = k * HALF_PI
        if (ang - a1) % TAU <= sweep + 1e-12:
            xs.append(cx + r * math.cos(ang))
            ys.append(cy + r * math.sin(ang))
    pad = ARC_PAD * r
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
    return (a[0] / n, a[1] / n, a[2] / n)


def is_default_extrusion(e):
    return e is None or (abs(e[0]) < 1e-12 and abs(e[1]) < 1e-12 and e[2] > 0)


def ocs_axes(e):
    """AutoCAD's arbitrary axis algorithm (the same as ezdxf.math.OCS)."""
    az = _unit(e)
    if abs(az[0]) < 1 / 64 and abs(az[1]) < 1 / 64:
        ax = _unit(_cross((0.0, 1.0, 0.0), az))
    else:
        ax = _unit(_cross((0.0, 0.0, 1.0), az))
    return ax, _cross(az, ax), az


def ocs_point(e, x, y, z=0.0):
    if is_default_extrusion(e):
        return x, y
    ax, ay, az = ocs_axes(e)
    return x * ax[0] + y * ay[0] + z * az[0], x * ax[1] + y * ay[1] + z * az[1]


def is_tilted(e):
    """An extrusion with an X or Y component: the OCS Z axis then has an XY part, so Z geometry shows in XY."""
    return e is not None and (abs(e[0]) > 1e-12 or abs(e[1]) > 1e-12)


def ocs_point3(e, x, y, z=0.0):
    """OCS point to world (x, y, z)."""
    if is_default_extrusion(e):
        return x, y, z
    ax, ay, az = ocs_axes(e)
    return (x * ax[0] + y * ay[0] + z * az[0], x * ax[1] + y * ay[1] + z * az[1], x * ax[2] + y * ay[2] + z * az[2])


def ocs_box3(b, e, z=0.0):
    """World XY box and Z range of a box drawn in the OCS of extrusion e at elevation z."""
    if b is None:
        return None, None
    if is_default_extrusion(e):
        return b, (z, z)
    pts = [ocs_point3(e, x, y, z) for x in (b[0], b[2]) for y in (b[1], b[3])]
    return ((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)),
            (min(p[2] for p in pts), max(p[2] for p in pts)))


def ellipse_box3(c, major, ext, ratio):
    """Exact XY box and Z range of the whole ellipse (a partial one lies inside it), widened like arcs. Centre and
    major axis are WCS; the minor axis is ratio·|major| along extrusion × major. None when the basis is degenerate."""
    n = ext if ext is not None else (0.0, 0.0, 1.0)
    lm = math.sqrt(major[0] ** 2 + major[1] ** 2 + major[2] ** 2)
    w = _cross(n, major)
    lw = math.sqrt(w[0] ** 2 + w[1] ** 2 + w[2] ** 2)
    if not (lm > 0.0 and lw > 0.0 and math.isfinite(lm) and math.isfinite(lw)):
        return None
    k = abs(ratio) * lm / lw
    h = [math.sqrt(major[i] ** 2 + (w[i] * k) ** 2) + ARC_PAD * lm for i in range(3)]
    return (c[0] - h[0], c[1] - h[1], c[0] + h[0], c[1] + h[1]), (c[2] - h[2], c[2] + h[2])


def zunion(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return min(a[0], b[0]), max(a[1], b[1])


def ocs_box(b, e, z=0.0):
    """World box of a box drawn in the OCS of extrusion e at elevation z (its four corners carried over)."""
    if b is None or is_default_extrusion(e):
        return b
    pts = [ocs_point(e, x, y, z) for x in (b[0], b[2]) for y in (b[1], b[3])]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def _widen(b, w):
    if b is None or not w:
        return b
    h = w / 2
    return b[0] - h, b[1] - h, b[2] + h, b[3] + h


def union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


# ------------------------------------------------------------------ per-entity state machines
HDR = {5, 8, 62, 6, 67, 420}
KIND = {
    "LWPOLYLINE": "lw", "POLYLINE": "pl", "LINE": "pts", "3DFACE": "pts", "POINT": "pts",
    "TEXT": "txt", "MTEXT": "txt", "ATTDEF": "txt", "ATTRIB": "txt",
    "CIRCLE": "circ", "ARC": "arc", "ELLIPSE": "ell", "SPLINE": "spl", "SOLID": "solid", "TRACE": "solid",
    "INSERT": "ins", "DIMENSION": "dim", "HATCH": "hatch",
}
MAIN = {
    "lw": HDR | {10, 20, 42, 70, 38, 43, 40, 41, 210, 220, 230},
    "pl": HDR | {70, 30, 40, 41, 210, 220, 230},
    "pts": HDR | {10, 20, 11, 21, 12, 22, 13, 23, 30, 31, 32, 33},
    "txt": HDR | {10, 20, 30},
    "circ": HDR | {10, 20, 30, 40, 210, 220, 230},
    "arc": HDR | {10, 20, 30, 40, 50, 51, 210, 220, 230},
    "ell": HDR | {10, 20, 30, 11, 21, 31, 40, 210, 220, 230},
    "spl": HDR | {10, 20, 11, 21, 30, 31, 70},
    "solid": HDR | {10, 20, 11, 21, 12, 22, 13, 23, 30, 210, 220, 230},
    "ins": HDR | {2, 10, 20, 30, 41, 42, 43, 44, 45, 70, 71, 210, 220, 230},
    "dim": HDR | {2, 10, 20, 11, 21, 13, 23, 14, 24},
    "hatch": HDR | {10, 20, 30, 11, 21, 40, 42, 72, 73, 75, 91, 92, 210, 220, 230},
    "gen": HDR,
    "bad": HDR,
}
LINKED_CODES = {"pl": {0, 10, 20, 42, 70, 40, 41}, "pl3": {0, 10, 20, 30, 42, 70, 40, 41},
                "ins": {0, 10, 20, 30, 210, 220, 230}}
PL_3D = 8 | 16 | 64                                         # 3D polyline, polygon mesh, polyface mesh: vertices in WCS
# types that never refer to a block definition (others may, through a dimension style, a table, a leader arrow …)
BLOCK_FREE = {"LINE", "POINT", "TEXT", "MTEXT", "ATTDEF", "ATTRIB", "CIRCLE", "ARC", "ELLIPSE", "SPLINE", "LWPOLYLINE",
              "POLYLINE", "HATCH", "SOLID", "TRACE", "3DFACE", "RAY", "XLINE", "IMAGE", "WIPEOUT", "MLINE", "REGION",
              "3DSOLID", "BODY", "VIEWPORT", "OLE2FRAME", "MESH", "HELIX", "INSERT", "DIMENSION"}


class Ent:
    """One entity being read. Holds a constant amount of state, whatever the entity's size (except a generic
    record, which is kept up to the buffer cap)."""
    __slots__ = ("typ", "start", "kind", "handle", "layer", "ps", "tcol", "aci", "ltype", "x0", "y0", "x1", "y1",
                 "n", "fx", "fy", "lx", "ly", "pb", "px", "flags", "elev", "ex", "ey", "ez", "bulge", "blk",
                 "vopen", "vx", "vy", "vf", "vb", "vpx", "extra", "buf", "bufsize", "over", "cap", "box", "defer",
                 "closedish", "parsed", "end", "allblk", "failed", "w", "spl_ctrl", "z0", "z1", "nz", "vz", "zr")

    def __init__(self, typ, start, cap):
        self.typ, self.start, self.cap = typ, start, cap
        self.kind = KIND.get(typ, "gen")
        self.handle = self.layer = self.ltype = self.blk = None
        self.ps, self.tcol, self.aci = False, 0, None
        self.x0 = self.y0 = math.inf
        self.x1 = self.y1 = -math.inf
        self.n = 0
        self.fx = self.fy = self.lx = self.ly = None
        self.pb = 0.0
        self.px = None
        self.flags = 0
        self.elev = 0.0
        self.ex = self.ey = None
        self.ez = None
        self.bulge = 0
        self.vopen = False
        self.vx = self.vy = self.vpx = None
        self.vf, self.vb = 0, 0.0
        self.extra = {}
        self.buf = [] if self.kind == "gen" else None
        self.bufsize = 0
        self.over = False
        self.box = self.defer = None
        self.closedish = 0
        self.parsed = 2
        self.end = None
        self.allblk = 0 if typ in BLOCK_FREE else 1
        self.failed = None
        self.w = 0.0                                        # largest polyline width (the box is widened by half of it)
        self.spl_ctrl = False
        self.z0, self.z1 = math.inf, -math.inf              # Z values met (points, vertices); nz = how many
        self.nz = 0
        self.vz = 0.0
        self.zr = None                                      # final Z range (world, or block coordinates in a block)
        if self.kind == "spl":
            self.buf = []                                   # a fit-point-only spline is measured by ezdxf (bounded)

    # --------------------------------------------------------- helpers
    def _hdr(self, c, v, enc):
        if c == 8:
            if self.layer is None:
                self.layer = v.rstrip(b"\r").decode(enc, "surrogateescape")
        elif c == 5:
            if self.handle is None:
                self.handle = v.rstrip(b"\r").decode("ascii", "replace")
        elif c == 67:
            if v.strip() == b"1":
                self.ps = True
        elif c == 420:
            self.tcol = 1
        elif c == 62:
            if self.aci is None:
                self.aci = int(v)
        elif c == 6:
            if self.ltype is None:
                self.ltype = v.rstrip(b"\r").decode(enc, "surrogateescape")

    def _add(self, x, y):
        if x < self.x0:
            self.x0 = x
        if x > self.x1:
            self.x1 = x
        if y < self.y0:
            self.y0 = y
        if y > self.y1:
            self.y1 = y

    def _addz(self, z):
        if z < self.z0:
            self.z0 = z
        if z > self.z1:
            self.z1 = z
        self.nz += 1

    def _addbox(self, b):
        self._add(b[0], b[1])
        self._add(b[2], b[3])

    def _extr(self, c, v):
        f = float(v)
        if c == 210:
            self.ex = f
        elif c == 220:
            self.ey = f
        else:
            self.ez = f

    def extrusion(self):
        if self.ex is None and self.ey is None and self.ez is None:
            return None
        return (self.ex or 0.0, self.ey or 0.0, 1.0 if self.ez is None else self.ez)

    # --------------------------------------------------------- feeding
    def broken(self, exc):
        """A value that cannot be read (malformed number …): the entity keeps its byte range and identity but has
        no box, so it goes to every batch; it is counted and reported."""
        self.kind, self.buf, self.failed = "bad", None, f"{type(exc).__name__}: {exc}"

    def _m_bad(self, ev, enc):
        for c, v in ev:
            self._hdr(c, v, enc)

    def feed_main(self, ci, cb, vs, a, b, nbytes, enc):
        k = self.kind
        if k == "spl" and self.buf is not None:
            self._buffer(cb[a:b], vs[a:b], nbytes)
        if k == "gen":
            for c, v in zip(ci[a:b], vs[a:b]):
                if c in HDR:
                    self._hdr(c, v, enc)
            self._buffer(cb[a:b], vs[a:b], nbytes)
            return
        S = MAIN[k]
        ev = [(c, v) for c, v in zip(ci[a:b], vs[a:b]) if c in S]
        if not ev:
            return
        getattr(self, "_m_" + k)(ev, enc)

    def feed_linked(self, ci, cb, vs, a, b, nbytes, enc):
        k = self.kind
        if k == "gen":
            self._buffer(cb[a:b], vs[a:b], nbytes, linked=True)
            return
        S = LINKED_CODES.get("pl3" if k == "pl" and self.flags & PL_3D else k)
        if S is None:
            return                                          # SEQEND after a simple entity: nothing to measure
        ev = [(c, v) for c, v in zip(ci[a:b], vs[a:b]) if c in S]
        if ev:
            getattr(self, "_l_" + k)(ev)

    def _buffer(self, codes, vals, nbytes, linked=False):
        if self.over:
            return
        self.bufsize += nbytes
        if self.bufsize > self.cap:
            self.over = True
            self.buf = None
            return
        self.buf.append((linked, codes, vals))

    # LWPOLYLINE ------------------------------------------------------
    def _m_lw(self, ev, enc):
        n, fx, fy, lx, ly, pb, px = self.n, self.fx, self.fy, self.lx, self.ly, self.pb, self.px
        xs, ys = [], []
        for c, v in ev:
            if c == 10:
                px = float(v)
            elif c == 20:
                y = float(v)
                if n == 0:
                    fx, fy = px, y
                elif pb:
                    self._addbox(bulge_box(lx, ly, px, y, pb))
                    pb = 0.0
                xs.append(px)
                ys.append(y)
                lx, ly = px, y
                n += 1
            elif c == 42:
                bb = float(v)
                if bb:
                    pb = bb
                    self.bulge = 1
            elif c == 70:
                self.flags = int(v)
            elif c == 38:
                self.elev = float(v)
            elif c in (40, 41, 43):
                w = abs(float(v))
                if w > self.w:
                    self.w = w
            elif c in (210, 220, 230):
                self._extr(c, v)
            else:
                self._hdr(c, v, enc)
        if xs:
            self._addbox((min(xs), min(ys), max(xs), max(ys)))
        self.n, self.fx, self.fy, self.lx, self.ly, self.pb, self.px = n, fx, fy, lx, ly, pb, px

    # POLYLINE + VERTEX -------------------------------------------------
    def _m_pl(self, ev, enc):
        for c, v in ev:
            if c == 70:
                self.flags = int(v)
            elif c == 30:
                self.elev = float(v)
            elif c in (40, 41):
                self.w = max(self.w, abs(float(v)))
            elif c in (210, 220, 230):
                self._extr(c, v)
            else:
                self._hdr(c, v, enc)

    def _commit_vertex(self):
        self.vopen = False
        vf = self.vf
        if vf & 128 and not vf & 64:                       # polyface face record: vertex indices, no position
            return
        x, y = self.vx, self.vy
        if x is None or y is None:
            self.failed = "VERTEX without a position"
            return
        if self.flags & PL_3D:
            self._addz(self.vz)
        if self.n == 0:
            self.fx, self.fy = x, y
        elif self.pb:
            self._addbox(bulge_box(self.lx, self.ly, x, y, self.pb))
        self._add(x, y)
        self.lx, self.ly = x, y
        self.pb = self.vb
        if self.vb:
            self.bulge = 1
        self.n += 1

    def _l_pl(self, ev):
        vopen, vx, vy, vf, vb, vpx, vz = self.vopen, self.vx, self.vy, self.vf, self.vb, self.vpx, self.vz
        n, fx, fy, lx, ly, pb = self.n, self.fx, self.fy, self.lx, self.ly, self.pb
        xs, ys, zs = [], [], []
        for c, v in ev:
            if c == 0:
                if vopen:                                     # close the open vertex record
                    if not (vf & 128 and not vf & 64):
                        if vx is None or vy is None:
                            self.failed = "VERTEX without a position"
                        else:
                            if n == 0:
                                fx, fy = vx, vy
                            elif pb:
                                self._addbox(bulge_box(lx, ly, vx, vy, pb))
                            xs.append(vx)
                            ys.append(vy)
                            zs.append(vz)
                            lx, ly, pb = vx, vy, vb
                            if vb:
                                self.bulge = 1
                            n += 1
                vopen = v.strip() == b"VERTEX"
                vx = vy = vpx = None
                vf, vb, vz = 0, 0.0, 0.0
            elif not vopen:
                continue
            elif c == 10:
                vpx = float(v)
            elif c == 20:
                vx, vy = vpx, float(v)
            elif c == 70:
                vf = int(v)
            elif c == 42:
                vb = float(v)
            elif c == 30:
                vz = float(v)
            elif c == 40 or c == 41:
                w = abs(float(v))
                if w > self.w:
                    self.w = w
        if xs:
            self._addbox((min(xs), min(ys), max(xs), max(ys)))
            if self.flags & PL_3D:
                self._addz(min(zs))
                self._addz(max(zs))
        self.vopen, self.vx, self.vy, self.vf, self.vb, self.vpx, self.vz = vopen, vx, vy, vf, vb, vpx, vz
        self.n, self.fx, self.fy, self.lx, self.ly, self.pb = n, fx, fy, lx, ly, pb

    # simple point-based types ------------------------------------------
    def _points(self, ev, enc, first_only=False):
        pend = self.extra.setdefault("pend", {})          # an x whose y is in the next chunk
        for c, v in ev:
            if 10 <= c <= 13:
                pend[c] = float(v)
            elif 20 <= c <= 23:
                x = pend.pop(c - 10, None)
                if x is not None:
                    if first_only:
                        if self.n == 0:
                            self._add(x, float(v))
                            self.n = 1
                    else:
                        self._add(x, float(v))
                        self.n += 1
            elif 30 <= c <= 33:
                if not first_only or self.nz == 0:
                    self._addz(float(v))
            else:
                self._hdr(c, v, enc)

    def _m_pts(self, ev, enc):
        self._points(ev, enc)

    def _m_txt(self, ev, enc):
        self._points(ev, enc, first_only=True)

    def _m_spl(self, ev, enc):
        for c, v in ev:
            if c == 70:
                self.flags = int(v)
                break
        if self.flags & 4:                                 # rational: ezdxf (weights can take the curve off the hull)
            self._points([(c, v) for c, v in ev if c in HDR], enc)
            return
        if not self.spl_ctrl and any(c == 10 for c, _ in ev):
            self.spl_ctrl = True
            self.buf = None                                 # control points known: the hull is the box
        self._points([(c, v) for c, v in ev if c != 70], enc)

    def _m_solid(self, ev, enc):
        rest = []
        for c, v in ev:
            if c == 30:
                self.elev = float(v)
            elif c in (210, 220, 230):
                self._extr(c, v)
            else:
                rest.append((c, v))
        self._points(rest, enc)

    def _m_circ(self, ev, enc):
        self._m_arc(ev, enc)

    def _m_arc(self, ev, enc):
        e = self.extra
        for c, v in ev:
            if c in (10, 20, 30, 40, 50, 51):
                e[c] = float(v)
            elif c in (210, 220, 230):
                self._extr(c, v)
            else:
                self._hdr(c, v, enc)

    def _m_ell(self, ev, enc):
        e = self.extra
        for c, v in ev:
            if c in (10, 20, 30, 11, 21, 31, 40):
                e[c] = float(v)
            elif c in (210, 220, 230):
                self._extr(c, v)
            else:
                self._hdr(c, v, enc)

    # INSERT + ATTRIB ---------------------------------------------------
    def _m_ins(self, ev, enc):
        e = self.extra
        for c, v in ev:
            if c == 2:
                if self.blk is None:
                    self.blk = v.rstrip(b"\r").decode(enc, "surrogateescape")
            elif c in (10, 20, 30, 41, 42, 43, 44, 45):
                e[c] = float(v)
            elif c in (70, 71):
                e[c] = int(v)
            elif c in (210, 220, 230):
                self._extr(c, v)
            else:
                self._hdr(c, v, enc)

    def _l_ins(self, ev):
        """ATTRIB positions: the first 10 / 20 / 30 and 210 / 220 / 230 of each ATTRIB (an embedded MTEXT repeats
        them later). Both the raw OCS position and its world position are kept (a superset of the v5.2 box)."""
        e = self.extra
        for c, v in ev:
            if c == 0:
                self._att_commit()
                e["att_on"] = v.strip() == b"ATTRIB"
                e["ad"] = {}
            elif not e.get("att_on"):
                continue
            elif c not in e["ad"]:
                e["ad"][c] = float(v)

    def _att_commit(self):
        e = self.extra
        ad = e.get("ad")
        e["ad"] = None
        if not e.get("att_on") or not ad or 10 not in ad or 20 not in ad:
            return
        e["att_on"] = False
        ext = (ad.get(210, 0.0), ad.get(220, 0.0), ad.get(230, 1.0)) if any(c in ad for c in (210, 220, 230)) else None
        x, y, z = ad[10], ad[20], ad.get(30, 0.0)
        X, Y, Z = ocs_point3(ext, x, y, z)
        b = e.get("att")
        for px, py in ((x, y), (X, Y)):
            b = (px, py, px, py) if b is None else (min(b[0], px), min(b[1], py), max(b[2], px), max(b[3], py))
        e["att"] = b
        e["attz"] = zunion(e.get("attz"), (min(z, Z), max(z, Z)))

    # DIMENSION ---------------------------------------------------------
    def _m_dim(self, ev, enc):
        e = self.extra
        for c, v in ev:
            if c == 2:
                if self.blk is None:
                    self.blk = v.rstrip(b"\r").decode(enc, "surrogateescape")
            elif c in (10, 11, 13, 14):
                e.setdefault(c, float(v))
            elif c in (20, 21, 23, 24):
                e.setdefault(c, float(v))
            else:
                self._hdr(c, v, enc)

    # HATCH -------------------------------------------------------------
    def _m_hatch(self, ev, enc):
        h = self.extra
        if not h:
            h.update(phase=0, poly=False, edge=0, px=None, qx=None, cx=None, cy=None, first=None, last=None, pb=0.0)
        phase, poly, edge = h["phase"], h["poly"], h["edge"]
        for c, v in ev:
            if c in HDR:
                self._hdr(c, v, enc)
                continue
            if phase == 0:
                if c == 30:
                    self.elev = float(v)
                elif c in (210, 220, 230):
                    self._extr(c, v)
                elif c == 91:
                    phase = 1
                continue
            if phase == 2:
                continue
            if c == 92:
                self._close_hatch_path(h)
                poly, edge = bool(int(v) & 2), 0
            elif c == 72:
                if not poly:
                    edge = int(v)
            elif c == 10:
                h["px"] = float(v)
            elif c == 20:
                x, y = h["px"], float(v)
                if x is None:
                    continue
                if poly:
                    if h["first"] is None:
                        h["first"] = (x, y)
                    elif h["pb"]:
                        self._addbox(bulge_box(h["last"][0], h["last"][1], x, y, h["pb"]))
                    h["pb"] = 0.0
                    h["last"] = (x, y)
                    self._add(x, y)
                elif edge in (1, 4):
                    self._add(x, y)
                elif edge in (2, 3):
                    h["cx"], h["cy"] = x, y
            elif c == 11:
                h["qx"] = float(v)
            elif c == 21:
                qx, y = h["qx"], float(v)
                h["qy"] = y
                if qx is None or poly:
                    continue
                if edge in (1, 4):
                    self._add(qx, y)
                elif edge == 3 and h["cx"] is not None:
                    m = math.hypot(qx, y)                   # major axis end point, relative to the centre
                    self._addbox((h["cx"] - m, h["cy"] - m, h["cx"] + m, h["cy"] + m))
            elif c == 40:
                if not poly and edge == 2 and h["cx"] is not None:
                    r = abs(float(v))
                    self._addbox((h["cx"] - r, h["cy"] - r, h["cx"] + r, h["cy"] + r))
                elif not poly and edge == 3 and h["cx"] is not None and h["qx"] is not None:
                    k = abs(float(v))                       # minor / major ratio: > 1 (invalid) reaches farther
                    if k > 1.0:
                        m = math.hypot(h["qx"], h.get("qy") or 0.0) * k
                        self._addbox((h["cx"] - m, h["cy"] - m, h["cx"] + m, h["cy"] + m))
            elif c == 42:
                if poly and h["last"] is not None:
                    h["pb"] = float(v)
            elif c == 75:
                self._close_hatch_path(h)
                phase = 2
        h["phase"], h["poly"], h["edge"] = phase, poly, edge

    def _close_hatch_path(self, h):
        if h["pb"] and h["first"] is not None and h["last"] is not None:
            self._addbox(bulge_box(h["last"][0], h["last"][1], h["first"][0], h["first"][1], h["pb"]))
        h["first"] = h["last"] = None
        h["pb"] = 0.0

    # --------------------------------------------------------- end of the entity
    def finish(self, end, enc, loader):
        self.end = end
        k = self.kind
        try:
            if k == "pl" and self.vopen:
                self._commit_vertex()
            box = None if self.x0 == math.inf else (self.x0, self.y0, self.x1, self.y1)
            ext = self.extrusion()
            zr = None
            if k in ("pts", "txt", "spl") and box is not None:
                zr = (self.z0, self.z1) if self.nz else (0.0, 0.0)
                if self.nz and self.nz < self.n and k != "txt":   # a point without 30 / 31 … is at Z = 0
                    zr = zunion(zr, (0.0, 0.0))
            if k == "lw":
                if self.flags & 1 and self.pb and self.n >= 2:
                    box = union(box, bulge_box(self.lx, self.ly, self.fx, self.fy, self.pb))
                box = _widen(box, self.w)
                box, zr = ocs_box3(box, ext, self.elev)
                self._closedish()
            elif k == "pl":
                if self.flags & 1 and self.pb and self.n >= 2:
                    box = union(box, bulge_box(self.lx, self.ly, self.fx, self.fy, self.pb))
                box = _widen(box, self.w)
                if not self.flags & PL_3D:                   # 2D polyline: vertices in the OCS
                    box, zr = ocs_box3(box, ext, self.elev)
                else:
                    zr = (self.z0, self.z1) if self.nz else None
                self._closedish()
            elif k in ("circ", "arc"):
                e = self.extra
                if 10 in e and 20 in e and 40 in e:
                    r = abs(e[40])
                    if k == "circ":
                        box = (e[10] - r, e[20] - r, e[10] + r, e[20] + r)
                    else:
                        box = arc_box(e[10], e[20], r, e.get(50, 0.0), e.get(51, 360.0))
                    box, zr = ocs_box3(box, ext, e.get(30, 0.0))
            elif k == "spl" and (not self.spl_ctrl or self.flags & 4):  # fit points only / rational: through ezdxf
                box = self._generic(enc, loader)
                zr = self.zr
            elif k == "ell":
                e = self.extra
                if 10 in e and 20 in e:
                    r = ellipse_box3((e[10], e[20], e.get(30, 0.0)), (e.get(11, 0.0), e.get(21, 0.0), e.get(31, 0.0)),
                                     ext, e.get(40, 1.0))
                    if r is None:
                        self.failed = "ELLIPSE without a valid axis basis (major axis zero or along the extrusion)"
                    else:
                        box, zr = r
            elif k == "solid":
                box, zr = ocs_box3(box, ext, self.elev)
            elif k == "hatch":
                if self.extra:
                    self._close_hatch_path(self.extra)
                    box = None if self.x0 == math.inf else (self.x0, self.y0, self.x1, self.y1)
                box, zr = ocs_box3(box, ext, self.elev)
            elif k == "ins":
                e = self.extra
                self._att_commit()
                x, y, z = ocs_point3(ext, e.get(10, 0.0), e.get(20, 0.0), e.get(30, 0.0))
                att = e.get("att")
                self.defer = {"kind": "insert", "block": self.blk, "ins": [x, y], "z": z,
                              "s": max(abs(e.get(41, 1.0)), abs(e.get(42, 1.0)), 1e-12),
                              "sz": abs(e.get(43, 1.0)), "tilt": is_tilted(ext),
                              "g": math.hypot((max(1, e.get(70, 1)) - 1) * abs(e.get(44, 0.0)),
                                              (max(1, e.get(71, 1)) - 1) * abs(e.get(45, 0.0))),
                              "att": [[att[0], att[1]], [att[2], att[3]]] if att else [],
                              "attz": list(e["attz"]) if e.get("attz") else None}
                box = None
            elif k == "dim":
                e = self.extra
                pts = [[e[cx], e[cy]] for cx, cy in ((10, 20), (13, 23), (14, 24), (11, 21)) if cx in e and cy in e]
                self.defer = {"kind": "dim", "block": self.blk, "pts": pts}
                box = None
            elif k == "gen":
                box = self._generic(enc, loader)
                zr = self.zr
            elif k == "bad":
                box = None
            self.box = box
            self.zr = zr if box is not None else None
            if self.failed and self.parsed == 2:
                self.parsed = 0
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
            self.box, self.parsed, self.failed = None, 0, f"{type(exc).__name__}: {exc}"

    def _closedish(self):
        if self.n >= 3 and (self.flags & 1 or math.hypot(self.fx - self.lx, self.fy - self.ly) <= 20.0):
            self.closedish = 1

    def _generic(self, enc, loader):
        if self.over:
            self.parsed = 3
            self.failed = f"{self.typ} record larger than {self.cap / 2 ** 20:g} MB — not measured, sent to every batch"
            return None
        groups, cur = [], None
        typ_b = self.typ.encode("ascii")
        cur = [b"  0", typ_b]
        for linked, codes, vals in self.buf:
            for c, v in zip(codes, vals):
                if linked and c.strip() == b"0":
                    groups.append(cur)
                    cur = [c, v]
                else:
                    cur += [c, v]
        groups.append(cur)
        self.buf = None
        res = loader(self.typ, groups, enc)
        if res is None:
            self.parsed = 0
            self.failed = "not measurable by ezdxf"
            return None
        self.parsed = 1
        layer, box, tcol = res[:3]
        self.zr = res[3] if len(res) > 3 else None
        if self.layer is None:
            self.layer = layer
        if tcol:
            self.tcol = 1
        return box


# ------------------------------------------------------------------ the chunk loop
LINKED = {b"VERTEX", b"SEQEND", b"ATTRIB"}


class Scanner:
    """Drives the state machines over the file. Calls on_entity(ent) for every model-space entity of ENTITIES
    and keeps the block table (extents, byte ranges, references) and the layer table."""

    def __init__(self, path, size, chunk, cancel_every, check, log, on_entity, on_nested, loader, buffer_cap):
        self.path, self.size, self.chunk, self.cancel_every = path, size, chunk, cancel_every
        self.check, self.log, self.on_entity, self.on_nested, self.loader, self.cap = check, log, on_entity, on_nested, loader, buffer_cap
        self.enc = "cp1252"
        self.version, self.codepage = "AC1009", None
        self.sec = None
        self.sec_start = 0
        self.sections = {}
        self.rec = None                   # what the current record is: "section" | "main" | "linked" | "layer" | "block" | None
        self.E = None
        self.blocks = {}                  # NAME (upper) -> dict
        self.block = None
        self.endblk = None
        self.layers = []
        self.layer = None
        self.var = None
        self.ents_start = self.ents_end = None
        self.blocks_start = self.blocks_end = None
        self._first = None                # first record of ENTITIES / BLOCKS pending
        self.paperspace = 0
        self.count = 0
        self.parsing = True
        self.entities_done = False
        self.blocks_done = False
        self.max_entity_bytes = 0
        self.largest = []                 # (bytes, handle, type, vertices) of the largest entities (top 20)
        self.facts = {}

    def run(self, sha):
        carry, carry_off, pos = b"", 0, 0
        next_check, next_report = self.cancel_every, 64 * 2 ** 20
        with open(self.path, "rb") as fh:
            while True:
                block = fh.read(self.chunk)
                eof = not block
                if block:
                    sha.update(block)
                    pos += len(block)
                if self.parsing and (block or carry):
                    data = carry + block if carry else block
                    carry, carry_off = self._chunk(data, carry_off, eof)
                elif not self.parsing:
                    carry = b""
                f = self.facts
                f["bytes read"], f["entities indexed"] = pos, self.count
                if pos >= next_check:
                    next_check = pos + self.cancel_every
                    self.check()
                if pos >= next_report:
                    next_report = pos + 64 * 2 ** 20
                    self.log(f"   indexing: {pos / self.size * 100:.0f} % ({pos / 2 ** 20:.0f} of {self.size / 2 ** 20:.0f} MB, "
                             f"{self.count} entities)")
                if eof:
                    break
        if self.parsing:                                  # file ended without EOF / ENDSEC
            self._start(b"EOF", pos)
        self.bytes_read = pos

    def _chunk(self, data, base, eof):
        lines = data.split(b"\n")
        if eof:
            if lines and lines[-1] == b"":
                lines.pop()
            tail = b""
        else:
            tail = lines.pop()
        if len(lines) % 2:
            last = lines.pop()
            tail = last + b"\n" + tail if not eof else b""
        tail_off = base + len(data) - len(tail) if not eof else base + len(data)
        if not lines:
            return tail, (tail_off if tail else base)
        codes, vals = lines[0::2], lines[1::2]
        ci = codes_of(codes)
        cum = list(accumulate(map(len, lines), initial=0))
        nt = len(ci)

        def off(i):
            return base + cum[2 * i] + 2 * i

        zs = []
        i = -1
        try:
            while True:
                i = ci.index(0, i + 1)
                zs.append(i)
        except ValueError:
            pass
        first = zs[0] if zs else nt
        if first > 0:
            self._feed(ci, codes, vals, 0, first, off(first) - off(0))
        k = 0
        nz = len(zs)
        while k < nz and self.parsing:
            z = zs[k]
            typ = vals[z].strip()
            if typ in LINKED and self.E is not None:
                j = k
                while j + 1 < nz and vals[zs[j + 1]].strip() in LINKED:
                    j += 1
                end = zs[j + 1] if j + 1 < nz else nt
                self.rec = "linked"
                try:
                    self.E.feed_linked(ci, codes, vals, z, end, off(end) - off(z), self.enc)
                except (ValueError, TypeError, OverflowError, ZeroDivisionError) as exc:
                    self.E.broken(exc)
                k = j + 1
                continue
            self._start(typ, off(z))
            end = zs[k + 1] if k + 1 < nz else nt
            if end > z + 1:
                self._feed(ci, codes, vals, z + 1, end, off(end) - off(z + 1))
            k += 1
        return tail, tail_off

    # records ------------------------------------------------------------
    def _feed(self, ci, cb, vs, a, b, nbytes):
        r = self.rec
        if r == "main" or r == "linked":
            try:
                if r == "main":
                    self.E.feed_main(ci, cb, vs, a, b, nbytes, self.enc)
                else:
                    self.E.feed_linked(ci, cb, vs, a, b, nbytes, self.enc)
            except (ValueError, TypeError, OverflowError, ZeroDivisionError) as exc:
                self.E.broken(exc)
        elif r == "section":
            self._section_tags(ci, vs, a, b)
        elif r == "layer":
            L = self.layer
            for c, v in zip(ci[a:b], vs[a:b]):
                if c in (2, 70, 62, 6, 420) and c not in L:
                    L[c] = v.rstrip(b"\r")
        elif r == "block":
            B = self.block
            for c, v in zip(ci[a:b], vs[a:b]):
                if c in (2, 10, 20, 30, 70) and c not in B["tags"]:
                    B["tags"][c] = v.rstrip(b"\r")

    def _section_tags(self, ci, vs, a, b):
        for c, v in zip(ci[a:b], vs[a:b]):
            if c == 2 and self.sec is None:
                self.sec = v.strip().decode("ascii", "replace").upper()
                if self.sec in ("ENTITIES", "BLOCKS"):
                    self._first = self.sec
            elif self.sec == "HEADER":
                if c == 9:
                    self.var = v.strip()
                elif c == 1 and self.var == b"$ACADVER":
                    self.version = v.strip().decode("ascii", "ignore")
                elif c == 3 and self.var == b"$DWGCODEPAGE":
                    self.codepage = v.strip().decode("ascii", "ignore")
                    from .large import _py_encoding
                    self.enc = _py_encoding(self.codepage)

    def _start(self, typ, off):
        if self.endblk is not None:                      # the ENDBLK record ends where the next record starts
            self.endblk["end"] = off
            self.endblk = None
        if self._first is not None:
            if self._first == "ENTITIES":
                self.ents_start = off
            else:
                self.blocks_start = off
            self._first = None
        if typ == b"SECTION":
            self._finish_entity(off)
            self.sec, self.sec_start, self.rec = None, off, "section"
            return
        if typ == b"ENDSEC" or typ == b"EOF":
            self._finish_entity(off)
            self._finish_layer()
            if self.sec == "ENTITIES":
                self.ents_end = off
                self.entities_done = True
            elif self.sec == "BLOCKS":
                self.blocks_end = off
                self.blocks_done = True
            elif self.sec == "HEADER":
                self.enc = "utf-8" if self.version >= "AC1021" else self.enc
            if self.sec:
                self.sections[self.sec] = off - self.sec_start
            self.sec, self.rec = None, None
            if typ == b"EOF" or (self.entities_done and self.blocks_done):
                self.parsing = False
            return
        sec = self.sec
        if sec == "ENTITIES" or sec == "BLOCKS":
            self._finish_entity(off)
            if sec == "BLOCKS" and typ == b"BLOCK":
                self.block = {"start": off, "end": None, "tags": {}, "box": None, "z": None, "refs": set(), "allblk": False,
                              "inserts": 0, "unk": [], "unk_n": 0}
                self.rec = "block"
                return
            if sec == "BLOCKS" and typ == b"ENDBLK":
                if self.block is not None:
                    self._close_block()
                self.rec = None
                return
            self.E = Ent(typ.decode("ascii", "replace"), off, self.cap)
            self.rec = "main"
        elif sec == "TABLES":
            self._finish_layer()
            if typ == b"LAYER":
                self.layer = {}
                self.rec = "layer"
            else:
                self.rec = None
        else:
            self.rec = None

    def _finish_entity(self, off):
        E = self.E
        if E is None:
            return
        self.E = None
        E.finish(off, self.enc, self.loader)
        if self.sec == "ENTITIES":
            if E.ps:
                self.paperspace += 1
                return
            nb = off - E.start
            if nb > self.max_entity_bytes:
                self.max_entity_bytes = nb
            if len(self.largest) < 20 or nb > self.largest[-1][0]:
                self.largest.append((nb, E.handle, E.typ, E.n if E.kind in ("lw", "pl") else None))
                self.largest.sort(key=lambda r: -r[0])
                del self.largest[20:]
            self.count += 1
            self.on_entity(E)
        elif self.sec == "BLOCKS" and self.block is not None:
            B = self.block
            if E.kind in ("ins", "dim") and E.defer is not None:
                if E.blk:
                    B["refs"].add(E.blk.upper())
                B["inserts"] += E.kind == "ins"
                self.on_nested(B, E.defer)
            elif E.parsed in (0, 3) or E.kind in ("ins", "dim") or (E.box is not None and E.zr is None):
                # not measurable: the block becomes unknown, never a partial box (see large.DXFIndex._block)
                if E.kind in ("ins", "dim") and E.blk:
                    B["refs"].add(E.blk.upper())
                B["unk_n"] += 1
                if len(B["unk"]) < 3:
                    B["unk"].append(f"{E.typ} {E.handle or '?'}: {E.failed or 'not measured'}")
            else:
                B["box"] = union(B["box"], E.box)
                if E.box is not None:
                    B["z"] = zunion(B["z"], E.zr)
            if E.allblk:
                B["allblk"] = True

    def _close_block(self):
        B = self.block
        t = B.pop("tags")
        name = t.get(2, b"").decode(self.enc, "surrogateescape")
        try:
            base = (float(t.get(10, 0.0)), float(t.get(20, 0.0)), float(t.get(30, 0.0)))
        except ValueError:
            base = (0.0, 0.0, 0.0)
        B.update(name=name, base=base, flags=int(t.get(70, b"0") or 0))
        self.blocks[name.upper()] = B
        self.endblk = B
        self.block = None

    def _finish_layer(self):
        L = self.layer
        if L is None:
            return
        self.layer = None
        try:
            color = int(L.get(62, b"7"))
        except ValueError:
            color = 7
        try:
            flags = int(L.get(70, b"0"))
        except ValueError:
            flags = 0
        tc = L.get(420)
        self.layers.append({"name": L.get(2, b"").decode(self.enc, "surrogateescape"), "aci": color,
                            "true_color": int(tc) if tc and tc.strip().lstrip(b"-").isdigit() else None,
                            "linetype": L.get(6, b"Continuous").decode(self.enc, "surrogateescape"),
                            "on": color >= 0, "frozen": bool(flags & 1), "locked": bool(flags & 4)})


def defer_json(d):
    return json.dumps(d) if d is not None else None
