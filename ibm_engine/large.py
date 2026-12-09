"""Batched processing for large drawings (bounded memory) — engine 1.4.0.

The single-pass engine loads the whole DXF with ezdxf. Here the drawing is never loaded whole:

  1. stream    one read of the file by a stateful streaming parser (dxfscan): SHA-256, sections, layer table,
               block table (extents, byte ranges, nesting) and a byte-exact index of every model-space entity
               (type, handle, layer, colour, linetype, byte range, vertex count, flags, conservative box) in an
               on-disk SQLite table. No entity is held whole: memory does not depend on the size of the largest
               entity (a 68 MB POLYLINE indexes in the same memory as a LINE).
  2. blocks    INSERT / DIMENSION boxes from the block table read in the same pass (no second read).
  3. global    a skeleton DXF narrowed with the index (texts and closed or nearly closed polylines — what the global
               steps read; large POLYLINE rings in compact form; only the block definitions it needs) runs the
               normal global steps: plates, units, mine info, lease candidates and selection, coordinate labels /
               controls, plate alignment and georeferencing. The result is FROZEN (units, plate → reference,
               reference → UTM) before any feature geometry is read.
  4. batches   plates are grouped into batches of bounded source size (`batch_mb`). For each batch a subset
               DXF is written by copying the raw bytes of every entity whose box meets a batch frame (plus
               entities without a measurable box) and only the block definitions they can use, so the entities
               read are byte-identical to the source. Pass A reads each batch's index (legend) and map regions;
               pass B classifies, builds, writes and checks the batch's plates with every other plate present as
               context (its index rows, map region, lease and alignment — no entities). An entity is owned by
               exactly the plate that owns it in a single pass; elsewhere it is 'foreign'. A plate is converted
               whole: a plate larger than the batch size makes a larger batch (reported).
  5. merge     plate KMZs, the combined KMZ and shapefiles (built in the batch that holds the reference and all
               year plates), traceability, ledger completeness against the index, issues, statuses and a
               top-level report. Per-batch reports are kept under batches/.

Cancellation is checked while streaming (between chunks, also inside one huge entity), between / inside stages
and batches. Each stage records time, working-set and private-memory peaks and what it processed.
"""
from __future__ import annotations

import collections
import copy
import gc
import json
import math
import os
import shutil
import sqlite3
import time
from pathlib import Path

from shapely.geometry import Point, box

from . import ENGINE_VERSION

LINKED = (b"VERTEX", b"SEQEND", b"ATTRIB")
TEXT_TYPES = ("TEXT", "MTEXT")
POLY_TYPES = ("LWPOLYLINE", "POLYLINE")


# ------------------------------------------------------------------ memory and stages
from .memory import Sampler, peak_mb as peak_rss_mb, rss_mb  # noqa: E402


class Stages:
    """Time and memory per stage: RSS before / after, the stage's own peak (sampled), the process peak."""

    def __init__(self, log):
        self.rows, self.log, self.t0 = [], log, time.monotonic()
        self.facts = {}                                     # bytes / entities a stage processed (filled by the stage)

    def run(self, name, fn, *a, **k):
        t, m0 = time.monotonic(), rss_mb()
        self.log(f"Batched — {name}")
        ok = False
        smp = Sampler()
        try:
            with smp:
                out = fn(*a, **k)
                gc.collect()
            ok = True
            return out
        finally:                                            # an interrupted stage is recorded too (probe, cancel)
            from .memory import peak_private_mb, private_mb
            self.rows.append({"stage": name if ok else f"{name} — INTERRUPTED", "seconds": round(time.monotonic() - t, 2),
                              "rss_before_mb": _r(m0), "rss_after_mb": _r(rss_mb()), "stage_peak_mb": _r(smp.peak_mb),
                              "process_peak_mb": _r(peak_rss_mb()), "private_after_mb": _r(private_mb()),
                              "stage_private_peak_mb": _r(smp.private_peak_mb), "process_private_peak_mb": _r(peak_private_mb()),
                              "facts": dict(self.facts)})
            self.facts.clear()


def _r(x):
    return None if x is None else round(x, 1)


# ------------------------------------------------------------------ 1. streaming index
CHUNK = 4 * 2 ** 20
CANCEL_EVERY = 8 * 2 ** 20
BUFFER_CAP = 8 * 2 ** 20           # a record of a type without a streaming parser is kept up to this size for ezdxf
COMPACT_MIN_VERTICES = 100         # skeleton: POLYLINEs with at least this many vertices are written in compact form
ENT_COLS = ("ord", "handle", "type", "layer", "start", "end", "x0", "y0", "x1", "y1", "closedish", "bulge", "tcol", "parsed",
            "defer", "nv", "pflags", "blk", "allblk", "aci", "ltype", "why")


class DXFIndex:
    """On-disk index of every model-space entity: byte range, type, handle, layer, colour, linetype, vertex count,
    flags and a conservative box (see dxfscan for how each type is measured without holding it).

    One read of the file does everything: SHA-256 (whole file), the section map, the layer table, the block table
    (extents, byte ranges, nesting) and the entity index. Paper-space entities (group 67 = 1) are counted but not
    indexed — the single pass reads model space only. INSERT / DIMENSION boxes need block extents; they are stored
    as parameters during the scan and resolved afterwards from the block table (no second read, no ezdxf)."""

    def __init__(self, path, db_path, cancel=None, log=print):
        self.path, self.db_path, self.cancel, self.log = str(path), str(db_path), cancel, log
        self.size = os.path.getsize(self.path)
        self.db = None
        self.structure_doc = None          # kept for callers of engine <= 1.3; never loaded now
        self.paperspace = 0
        self.sections = {}
        self.timing = {}
        self.blocks = {}
        self.layers = []
        self.largest = []
        self.last_subset = {}
        self.facts = {}

    def close(self):
        """Release the SQLite file (Windows cannot delete an open file)."""
        if self.db is not None:
            try:
                self.db.close()
            except Exception:
                pass
        self.db = None
        self.structure_doc = None

    def _check(self):
        if self.cancel:
            self.cancel()

    def build(self):
        import hashlib
        from .dxfscan import Scanner
        from .source import EngineError
        t0 = time.monotonic()
        with open(self.path, "rb") as fh:
            if fh.read(32).startswith(b"AutoCAD Binary DXF"):
                raise EngineError("Ye file padhi nahi ja rahi (binary DXF). Apne IT/QP se ASCII DXF maangiye.")
        self._check()
        db = self.db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("CREATE TABLE ents (ord INTEGER PRIMARY KEY, handle TEXT, type TEXT, layer TEXT, start INTEGER, end INTEGER, "
                   "x0 REAL, y0 REAL, x1 REAL, y1 REAL, closedish INTEGER, bulge INTEGER, tcol INTEGER, parsed INTEGER, defer TEXT, "
                   "nv INTEGER, pflags INTEGER, blk TEXT, allblk INTEGER, aci INTEGER, ltype TEXT, why TEXT)")
        db.execute("CREATE TABLE bins (blk TEXT, defer TEXT)")
        sha = hashlib.sha256()
        rows, brows = [], []
        n = [0]
        ins = "INSERT INTO ents VALUES (" + ",".join("?" * len(ENT_COLS)) + ")"

        def on_entity(E):
            poly = E.kind in ("lw", "pl")
            b = E.box or (None, None, None, None)
            rows.append((n[0], E.handle, E.typ, E.layer if E.layer is not None else "0", E.start, E.end, b[0], b[1], b[2], b[3],
                         E.closedish, E.bulge, E.tcol, E.parsed, json.dumps(E.defer) if E.defer is not None else None,
                         E.n if poly else None, E.flags if poly else None, E.blk, E.allblk, E.aci, E.ltype, E.failed))
            n[0] += 1
            if len(rows) >= 5000:
                db.executemany(ins, rows)
                rows.clear()

        def on_nested(B, defer):
            brows.append((B["tags"].get(2, b"").decode(sc.enc, "surrogateescape").upper(), json.dumps(defer)))
            if len(brows) >= 5000:
                db.executemany("INSERT INTO bins VALUES (?,?)", brows)
                brows.clear()

        sc = Scanner(self.path, self.size, CHUNK, CANCEL_EVERY, self._check, self.log, on_entity, on_nested, _ezdxf_box, BUFFER_CAP)
        sc.facts = self.facts
        sc.run(sha)
        self.facts.update({"bytes read": sc.bytes_read, "entities indexed": n[0], "largest entity MB": round(sc.max_entity_bytes / 2 ** 20, 2)})
        if rows:
            db.executemany(ins, rows)
        if brows:
            db.executemany("INSERT INTO bins VALUES (?,?)", brows)
        if sc.ents_start is None or sc.ents_end is None:
            raise EngineError("ENTITIES section not found — not a complete DXF.")
        self.timing["scan_s"] = round(time.monotonic() - t0, 2)
        self.sha256 = sha.hexdigest()
        self.count = n[0]
        self.paperspace = sc.paperspace
        self.sections = dict(sc.sections)
        self.sections["after ENTITIES (OBJECTS …)"] = self.size - sc.ents_end
        self.ents_start, self.ents_end = sc.ents_start, sc.ents_end
        self.blocks_start, self.blocks_end = sc.blocks_start, sc.blocks_end
        self.blocks, self.layers, self.largest = sc.blocks, sc.layers, sc.largest
        self.version, self.encoding = sc.version, sc.enc
        self.max_entity_bytes = sc.max_entity_bytes
        missing = db.execute("SELECT COUNT(*) FROM ents WHERE handle IS NULL").fetchone()[0]
        dup = db.execute("SELECT COUNT(*) FROM (SELECT handle FROM ents GROUP BY handle HAVING COUNT(*) > 1)").fetchone()[0]
        if missing or dup:
            raise EngineError(f"Batched mode needs a unique handle on every entity ({missing} without, {dup} repeated — e.g. DXF R12 "
                              "saved without handles). Save the DXF again from CAD (R2000 or newer) or use single-pass mode.")
        self.parse_failures = db.execute("SELECT COUNT(*) FROM ents WHERE parsed IN (0, 3)").fetchone()[0]
        db.execute("CREATE INDEX ents_type ON ents(type)")
        db.execute("CREATE INDEX bins_blk ON bins(blk)")
        db.execute("CREATE TABLE ledger (handle TEXT, hk INTEGER, type TEXT, layer TEXT, plate TEXT, disposition TEXT, reason TEXT, batch INTEGER)")
        db.execute("CREATE INDEX ents_handle ON ents(handle)")
        db.commit()
        return self

    # ------------------------------------------------------------------ block extents
    def resolve_blocks(self, structure_path=None):
        """Turn the stored INSERT / DIMENSION parameters into boxes, from the block table read during the scan."""
        t0 = time.monotonic()
        self._check()
        self.log(f'   block definitions: {self.sections.get("BLOCKS", 0) / 2 ** 20:.1f} MB, {len(self.blocks)} blocks')
        self._bmemo, self._visiting = {}, set()
        upd, unk = [], []
        cur = self.db.execute("SELECT ord, defer FROM ents WHERE defer IS NOT NULL")
        while True:
            chunk = cur.fetchmany(5000)
            if not chunk:
                break
            for ord_, defer in chunk:
                st, val = self._deferred(json.loads(defer))
                if st == "unk":
                    unk.append((f"unmeasured block content: {val} — not measured, sent to every batch", ord_))
                else:
                    upd.append((*(val[:4] if val else (None, None, None, None)), ord_))
            self.db.executemany("UPDATE ents SET x0=?, y0=?, x1=?, y1=? WHERE ord=?", upd)
            # parsed = 4: an INSERT / DIMENSION whose block (at any nesting depth) holds an unmeasured child. No box,
            # never a partial one: it goes to every batch until its bounds are known.
            self.db.executemany("UPDATE ents SET x0=NULL, y0=NULL, x1=NULL, y1=NULL, parsed=4, why=? WHERE ord=?", unk)
            upd.clear()
            unk.clear()
            self._check()
        self.db.commit()
        self.parse_failures = self.db.execute("SELECT COUNT(*) FROM ents WHERE parsed IN (0, 3, 4)").fetchone()[0]
        self.timing["blocks_s"] = round(time.monotonic() - t0, 2)

    def deferred_box(self, d):
        """XY box of an INSERT / DIMENSION, or None when it has none (no geometry, or unmeasured block content)."""
        st, val = self._deferred(d)
        return val[:4] if st == "ok" and val else None

    def _deferred(self, d):
        """("ok", (x0, y0, x1, y1, z0, z1) or None) | ("unk", reason).

        INSERT: a circle around the insertion point holding the scaled block extents (any rotation), widened by the
        MINSERT grid, plus attribute positions. For an extrusion along ±Z the block's Z cannot reach XY and the
        circle uses the XY extents and max(|xscale|, |yscale|) as in v5.2. A tilted extrusion turns block Z into XY:
        the bound is then a sphere of the 3D block extents times the largest of the three scales. DIMENSION: its
        geometry block (drawn in world coordinates). A block with unmeasured content makes its parents unknown."""
        if d is None:
            return "unk", "INSERT / DIMENSION record without parameters"
        b = self._block(d["block"]) if d.get("block") else ("none", None)
        if b[0] == "unk":
            return b
        if d["kind"] == "dim":
            if b[0] == "ok":
                return "ok", b[1]
            pts = d["pts"]
            return "ok", ((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts), 0.0, 0.0)
                          if pts else None)
        x, y = d["ins"]
        z = d.get("z", 0.0)
        pts = [(x, y)] + [tuple(a) for a in d["att"]]
        zs = [z] + list(d.get("attz") or [])
        if b[0] == "ok":
            (x0, y0, x1, y1, z0, z1), (bx, by, bz) = b[1], b[2]
            rxy = max(math.hypot(px - bx, py - by) for px in (x0, x1) for py in (y0, y1))
            dz = max(abs(z0 - bz), abs(z1 - bz))
            sz = d.get("sz", 1.0)
            if d.get("tilt"):
                R = math.hypot(rxy, dz) * max(d["s"], sz) + d["g"]
                pts += [(x - R, y - R), (x + R, y + R)]
                zs += [z - R, z + R]
            else:
                R = rxy * d["s"] + d["g"]
                pts += [(x - R, y - R), (x + R, y + R)]
                zs += [z - dz * sz, z + dz * sz]
        return "ok", (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts), min(zs), max(zs))

    def _block(self, name):
        """("ok", (x0, y0, x1, y1, z0, z1), base) | ("unk", reason) | ("none", None) for a missing or empty block."""
        from .dxfscan import union, zunion
        key = (name or "").upper()
        if key in self._bmemo:
            return self._bmemo[key]
        B = self.blocks.get(key)
        if B is None:
            self._bmemo[key] = ("none", None)
            return self._bmemo[key]
        label = f'block "{B.get("name", key)}"'
        base = tuple(B["base"]) + (0.0,) * (3 - len(B["base"]))
        if B.get("unk"):
            more = f' (+{B["unk_n"] - len(B["unk"])} more)' if B["unk_n"] > len(B["unk"]) else ""
            res = ("unk", f'{label} > {"; ".join(B["unk"])}{more}')
            self._bmemo[key] = res
            return res
        if key in self._visiting:                          # a block that contains itself: its own entities only
            return ("ok", (*B["box"], *(B.get("z") or (0.0, 0.0))), base) if B["box"] else ("none", None)
        self._visiting.add(key)
        box_, zr = B["box"], B.get("z")
        res = None
        for (defer,) in self.db.execute("SELECT defer FROM bins WHERE blk = ?", (key,)).fetchall():
            st, val = self._deferred(json.loads(defer))
            if st == "unk":
                res = ("unk", f"{label} > {val}")
                break
            if val:
                box_ = union(box_, val[:4])
                zr = zunion(zr, val[4:6])
        self._visiting.discard(key)
        if res is None:
            res = ("ok", (*box_, *(zr or (0.0, 0.0))), base) if box_ else ("none", None)
        self._bmemo[key] = res
        return res

    def needed_blocks(self, where=None, params=()):
        """Block definitions the chosen entities can use (INSERT / DIMENSION names and everything nested in them).
        None = all blocks (an entity or block of a type that may refer to blocks in other ways)."""
        w = f" WHERE ({where})" if where else ""
        if self.db.execute(f"SELECT COALESCE(MAX(allblk), 0) FROM ents{w}", params).fetchone()[0]:
            return None
        names = {r[0].upper() for r in self.db.execute(f"SELECT DISTINCT blk FROM ents{w}{' AND' if w else ' WHERE'} blk IS NOT NULL", params)}
        keep, stack = set(), list(names)
        while stack:
            k = stack.pop()
            if k in keep:
                continue
            keep.add(k)
            B = self.blocks.get(k)
            if B is None:
                continue
            if B["allblk"]:
                return None
            stack.extend(B["refs"])
        return keep

    def write_subset(self, out_path, where=None, params=(), blocks="needed", compact_min=None):
        """A new DXF: the file's head with only the block definitions the chosen entities need (blocks="needed"),
        the chosen entity byte ranges in file order, and the file's tail. compact_min: 2D / 3D POLYLINEs with at least
        that many vertices are written as LWPOLYLINE with the same handle, layer, colour, linetype, closed flag and the
        same x, y vertex strings and bulges (used for the global-analysis skeleton only, never for exported geometry)."""
        keep = self.needed_blocks(where, params) if blocks == "needed" and self.blocks_start is not None else None
        q = "SELECT start, end, type, nv, pflags FROM ents" + (f" WHERE {where}" if where else "") + " ORDER BY ord"
        n = size = compact = compact_max = 0
        kept_blocks = None
        with open(self.path, "rb") as src, open(out_path, "wb") as dst:
            if keep is None:
                _copy_range(src, dst, 0, self.ents_start)
            else:
                _copy_range(src, dst, 0, self.blocks_start)
                kept_blocks = 0
                for k, B in sorted(self.blocks.items(), key=lambda kv: kv[1]["start"]):
                    if k in keep or k.startswith("*MODEL_SPACE") or k.startswith("*PAPER_SPACE"):
                        if B.get("end") is not None:
                            _copy_range(src, dst, B["start"], B["end"])
                            kept_blocks += 1
                _copy_range(src, dst, self.blocks_end, self.ents_start)
            for start, end, typ, nv, pflags in self.db.execute(q, params):
                if compact_min is not None and typ == "POLYLINE" and nv is not None and nv >= compact_min and not (pflags or 0) & (16 | 64):
                    _transcode_polyline(src, start, end, dst, nv, self._check)
                    compact += 1
                    compact_max = max(compact_max, nv)
                else:
                    _copy_range(src, dst, start, end)
                n += 1
                size += end - start
                if n % 20000 == 0:
                    self._check()
            src.seek(self.ents_end)
            shutil.copyfileobj(src, dst, 1 << 20)
        self.last_subset = {"entities": n, "source_bytes": size, "file_bytes": os.path.getsize(out_path),
                            "blocks_kept": kept_blocks if kept_blocks is not None else len(self.blocks), "blocks_total": len(self.blocks),
                            "compact_polylines": compact, "compact_max_vertices": compact_max}
        return n, size


def _copy_range(src, dst, start, end):
    src.seek(start)
    left = end - start
    while left > 0:
        b = src.read(min(left, 1 << 20))
        if not b:
            break
        dst.write(b)
        left -= len(b)


def _py_encoding(name):
    try:
        from ezdxf.tools.codepage import toencoding
        return toencoding(name)
    except Exception:
        return "cp1252"


def _ezdxf_box(typ, groups, enc):
    """Box of a (small) record of a type without a streaming parser, through ezdxf. None = not measurable."""
    try:
        from ezdxf import bbox
        from ezdxf.entities import factory
        from ezdxf.lldxf.extendedtags import ExtendedTags
        ents = []
        for lines in groups:
            text = b"\n".join(lines).decode(enc or "utf-8", errors="surrogateescape").replace("\r", "") + "\n"
            ents.append(factory.load(ExtendedTags.from_text(text)))
        main = ents[0]
        layer = main.dxf.get("layer", "0")
        tcol = main.dxf.get("true_color") is not None
        if typ in TEXT_TYPES:
            p = main.dxf.insert
            return layer, (p.x, p.y, p.x, p.y), tcol, (p.z, p.z)
        out = zr = None
        for fast in (True, False):                          # control-point hull and the flattened curve: both inside
            try:
                b = bbox.extents([main], fast=fast)
            except Exception:
                continue
            if b.has_data:
                bb = (b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y)
                out = bb if out is None else (min(out[0], bb[0]), min(out[1], bb[1]), max(out[2], bb[2]), max(out[3], bb[3]))
                zr = (b.extmin.z, b.extmax.z) if zr is None else (min(zr[0], b.extmin.z), max(zr[1], b.extmax.z))
        return layer, out, tcol, zr
    except Exception:
        return None


_PL_COPY = {5, 330, 67, 410, 8, 6, 62, 420, 430, 440, 370, 48, 60}


def _transcode_polyline(src, start, end, dst, nv, check=None):
    """Write the POLYLINE at [start, end) as an LWPOLYLINE, streaming (never more than one chunk in memory)."""
    from .dxfscan import codes_of
    src.seek(start)
    left, carry = end - start, b""
    rec = None
    head, flags, elev, extr = [], 0, None, []
    vx = vy = vb = None
    vf = 0
    written = 0
    started = False

    def flush_vertex():
        nonlocal written
        if vf & 128 and not vf & 64:
            return
        if vx is None or vy is None:
            return
        out = b" 10\n" + vx + b"\n 20\n" + vy + b"\n"
        if vb is not None and float(vb) != 0.0:
            out += b" 42\n" + vb + b"\n"
        dst.write(out)
        written += 1

    def write_head():
        dst.write(b"  0\nLWPOLYLINE\n")
        for c, v in head:
            if c == 5:
                dst.write(b"  5\n" + v + b"\n")
        for c, v in head:
            if c == 330:
                dst.write(b"330\n" + v + b"\n")
        dst.write(b"100\nAcDbEntity\n")
        for c, v in head:
            if c not in (5, 330):
                dst.write(str(c).rjust(3).encode() + b"\n" + v + b"\n")
        dst.write(b"100\nAcDbPolyline\n 90\n%d\n 70\n%d\n" % (nv, (1 if flags & 1 else 0) | (128 if flags & 128 else 0)))
        if elev is not None and not flags & 8:
            dst.write(b" 38\n" + elev + b"\n")

    while left > 0 or carry:
        blk = src.read(min(left, 4 << 20)) if left > 0 else b""
        left -= len(blk)
        data = carry + blk
        lines = data.split(b"\n")
        carry = lines.pop() if left > 0 else b""
        if len(lines) % 2:
            carry = lines.pop() + b"\n" + carry if left > 0 else b""
        codes, vals = lines[0::2], lines[1::2]
        for c, v in zip(codes_of(codes), vals):
            v = v.rstrip(b"\r")
            if c == 0:
                if rec == "vertex":
                    flush_vertex()
                t = v.strip()
                if rec is None:
                    rec = "main"
                    continue
                if not started:
                    write_head()
                    started = True
                rec = "vertex" if t == b"VERTEX" else "other"
                vx = vy = vb = None
                vf = 0
                continue
            if rec == "main":
                if c in _PL_COPY:
                    head.append((c, v))
                elif c == 70:
                    flags = int(v)
                elif c == 30:
                    elev = v.strip()
                elif c in (210, 220, 230):
                    extr.append((c, v.strip()))
            elif rec == "vertex":
                if c == 10:
                    vx = v.strip()
                elif c == 20:
                    vy = v.strip()
                elif c == 42:
                    vb = v.strip()
                elif c == 70:
                    vf = int(v)
        if check:
            check()
        if not blk and left <= 0:
            break
    if rec == "vertex":
        flush_vertex()
    if not started:
        write_head()
    if not flags & 8:
        for c, v in extr:
            dst.write(str(c).encode() + b"\n" + v + b"\n")
    if written != nv:
        from .source import EngineError
        raise EngineError(f"internal: compact POLYLINE wrote {written} vertices, the index counted {nv}")


def build_index(path, work, cancel=None, log=print, facts=None):
    """Stage 1 + 2: one streaming read (hash, sections, tables, blocks, entity index), then INSERT / DIMENSION boxes
    from the block table. facts (dict) is kept up to date with the bytes read and entities indexed, so an
    interrupted run still reports how far it got."""
    ix = DXFIndex(path, Path(work) / "index.sqlite", cancel, log)
    ix.facts = facts if facts is not None else {}
    try:
        ix.build()
        ix.resolve_blocks()
    except BaseException:
        ix.close()
        raise
    return ix


# ------------------------------------------------------------------ 3. global analysis on a skeleton
GLOBAL_ATTRS = ["unit_to_m", "unit_to_m_inv", "units_name", "title_area_ha", "title_area_raw", "mine", "reference", "lease_report",
                "labels", "controls", "control_conflicts", "ctrl_epsg", "ctrl_utm", "correspondence", "calibration", "R", "t", "zone",
                "utm_epsg", "fit", "printed_fit", "corr", "supplied", "pillar_mismatch", "zone_test", "already_utm", "coord_log",
                "skipped", "excluded", "non_plan_sheets"]
DROP_PLATE_KEYS = ("texts", "cands", "raw", "raw_text", "region")


SKELETON_WHERE = ("type IN ('TEXT','MTEXT') OR (type IN ('LWPOLYLINE','POLYLINE') AND closedish = 1 "
                  "AND (pflags IS NULL OR (pflags & 80) = 0))")
SKELETON_REASON = ("texts (plate titles, mine details, coordinate labels, pillar letters) and closed or nearly closed 2D / 3D "
                   "polylines (plate frames, lease candidates) — the only entities the global steps read; open polylines, other "
                   "types and polygon / polyface meshes (no outline) are left to the batches")


def global_analysis(ix, work, rules, mapping, params, log, cancel, facts=None):
    """Plates, units, mine details, lease, coordinate controls, alignment and georeferencing, on a skeleton DXF
    narrowed with the index (SKELETON_REASON). Large POLYLINE rings are read in compact form (LWPOLYLINE with the
    same vertices: ezdxf keeps 40 bytes per vertex instead of ~1 KB per VERTEX entity); the skeleton carries only
    the block definitions its entities use (none)."""
    from .source import Drawing
    skel = Path(work) / "skeleton.dxf"
    meshes = ix.db.execute("SELECT COUNT(*) FROM ents WHERE type = 'POLYLINE' AND closedish = 1 AND (pflags & 80) != 0").fetchone()[0]
    n, size = ix.write_subset(skel, where=SKELETON_WHERE, compact_min=params.skeleton_compact_vertices)
    sub = dict(ix.last_subset)
    log(f"   skeleton: {n} texts and closed polylines ({size / 2 ** 20:.1f} MB of source; {sub['compact_polylines']} large POLYLINEs "
        f"in compact form; {sub['blocks_kept']} of {sub['blocks_total']} block definitions)")
    info = {"skeleton_entities": n, "skeleton_mb": round(size / 2 ** 20, 2), "skeleton_file_mb": round(sub["file_bytes"] / 2 ** 20, 2),
            "skeleton_compact_polylines": sub["compact_polylines"], "skeleton_compact_max_vertices": sub["compact_max_vertices"],
            "skeleton_blocks_kept": sub["blocks_kept"], "skeleton_meshes_left_out": meshes, "skeleton_reason": SKELETON_REASON}
    if facts is not None:
        facts.update({"skeleton entities": n, "skeleton source MB": info["skeleton_mb"], "skeleton file MB": info["skeleton_file_mb"],
                      "compact POLYLINEs": sub["compact_polylines"], "block definitions kept": f'{sub["blocks_kept"]} of {sub["blocks_total"]}'})
    D = Drawing(skel, rules, mapping, params, log)
    D.cancel_cb = cancel
    D.source_name = os.path.basename(ix.path)
    D._skeleton_steps = True
    D.read(size_ok=True)
    D.sha256, D.audit = ix.sha256, dict(ix.audit)
    D.check_cancel()
    D.find_plates()
    D.check_cancel()
    D.detect_units()
    D.read_mine_info()
    D.check_cancel()
    from . import lease as LS
    LS.select(D, cancel=D.check_cancel)
    from .source import EngineError
    if not D.plates:
        raise EngineError("Kisi bhi plate par lease boundary nahi mili / align nahi hui: " + "; ".join(f'{s["title"]}: {s["reason"]}' for s in D.skipped.values()))
    D.check_units()
    for p in D.plates.values():
        p["region"] = p["lease_poly"].buffer(params.region_buffer_m * D.unit_to_m_inv)
    D.check_cancel()
    D.read_pillars()
    D.copy_test()
    D.check_cancel()
    D.georeference()                                       # GeorefNeeded propagates with the skeleton drawing
    D.skeleton_info = info
    return D, info


def freeze(D):
    """Global state of the skeleton run, without any entity object."""
    g = {k: copy.deepcopy(getattr(D, k)) for k in GLOBAL_ATTRS if hasattr(D, k)}
    plates = collections.OrderedDict()
    for k, p in D.plates.items():
        q = {kk: v for kk, v in p.items() if kk not in DROP_PLATE_KEYS}
        if "lease_cand" in q:
            q["lease_cand"] = {kk: v for kk, v in q["lease_cand"].items() if kk in ("handle", "vertex_letters", "ring", "evidence", "corr", "unit_at_corr")}
        plates[k] = copy.deepcopy(q)
    return g, plates, list(D.decisions)


# ------------------------------------------------------------------ 4. batches
def plan_batches(ix, plates, glob, params):
    """Group plates into batches by the source bytes that meet their frames."""
    sizes = {}
    for k, p in plates.items():
        x0, y0, x1, y1 = p["box"].bounds
        m = 0.01 * math.hypot(x1 - x0, y1 - y0)
        r = ix.db.execute("SELECT COALESCE(SUM(end - start), 0), COUNT(*) FROM ents WHERE x1 >= ? AND x0 <= ? AND y1 >= ? AND y0 <= ?",
                          (x0 - m, x1 + m, y0 - m, y1 + m)).fetchone()
        sizes[k] = (r[0] / 2 ** 20, r[1])
    limit = params.batch_mb
    order = list(plates)
    batches = []
    g0 = []
    if params.batched_combined:
        g0 = [k for k in order if k == glob["reference"] or plates[k]["kind"] == "year"]
        for k in order:                                    # plates that may hold the five-year pit limit, while room is left
            if k not in g0 and plates[k]["kind"] in ("layout", "conceptual", "closure") and sum(sizes[x][0] for x in g0) + sizes[k][0] <= limit:
                g0.append(k)
        g0 = [k for k in order if k in g0]
        batches.append({"plates": g0, "combined": True, "shp": "full"})
    cur, cur_mb = [], 0.0
    for k in order:
        if k in g0:
            continue
        if cur and cur_mb + sizes[k][0] > limit:
            batches.append({"plates": cur, "combined": False, "shp": None})
            cur, cur_mb = [], 0.0
        cur.append(k)
        cur_mb += sizes[k][0]
    if cur:
        batches.append({"plates": cur, "combined": False, "shp": None})
    if not params.batched_combined:
        for b in batches:
            if glob["reference"] in b["plates"]:
                b["shp"] = "lease_only"
    for i, b in enumerate(batches):
        b["id"] = i + 1
        b["source_mb"] = round(sum(sizes[k][0] for k in b["plates"]), 2)
        b["over_budget"] = b["source_mb"] > limit
    return batches, sizes


def plate_composition(ix, plates):
    """Per plate (entities whose box meets its frame): MB by type and the largest entity. One plate is still
    converted whole, so this — not the file size — says how much a batch holding it has to read."""
    out = {}
    for k, p in plates.items():
        x0, y0, x1, y1 = p["box"].bounds
        m = 0.01 * math.hypot(x1 - x0, y1 - y0)
        w = "x1 >= ? AND x0 <= ? AND y1 >= ? AND y0 <= ?"
        a = (x0 - m, x1 + m, y0 - m, y1 + m)
        by_type = {t: round(b / 2 ** 20, 2) for t, b in ix.db.execute(f"SELECT type, SUM(end - start) FROM ents WHERE {w} GROUP BY type "
                                                                       "ORDER BY SUM(end - start) DESC LIMIT 6", a)}
        big = ix.db.execute(f"SELECT handle, type, end - start, nv FROM ents WHERE {w} ORDER BY end - start DESC LIMIT 1", a).fetchone()
        out[k] = {"mb_by_type": by_type, "largest": {"handle": big[0], "type": big[1], "mb": round(big[2] / 2 ** 20, 2), "vertices": big[3]} if big else None}
    return out


def _batch_cond(plates, keys):
    """SQL condition (and its parameters) for the entities of a batch: box meets a plate frame (+1 %)."""
    boxes = []
    for k in keys:
        x0, y0, x1, y1 = plates[k]["box"].bounds
        m = 0.01 * math.hypot(x1 - x0, y1 - y0)
        boxes.append((x0 - m, x1 + m, y0 - m, y1 + m))
    cond = " OR ".join("(x1 >= ? AND x0 <= ? AND y1 >= ? AND y0 <= ?)" for _ in boxes)
    return cond, [v for (a, b_, c, d) in boxes for v in (a, b_, c, d)]


def batch_subset(ix, plates, keys, path, facts=None, bulk_batch=None):
    """The batch's DXF. bulk_batch: tiled extraction — leave out that batch's bulk entities (read in tiles)."""
    cond, params = _batch_cond(plates, keys)
    where = f"(x0 IS NULL OR {cond})"
    if bulk_batch is not None:
        where += " AND ord NOT IN (SELECT ord FROM bulk WHERE batch = ?)"
        params = params + [bulk_batch]
    n, size = ix.write_subset(path, where=where, params=params)
    if facts is not None:
        sub = ix.last_subset
        facts.update({"subset entities": n, "subset source MB": round(size / 2 ** 20, 2),
                      "block definitions kept": f'{sub["blocks_kept"]} of {sub["blocks_total"]}'})
    return n, size


# ------------------------------------------------------------------ 4'. tiled extraction (within a batch)
TILE_KEEP_TYPES = ("TEXT", "MTEXT", "ACAD_PROXY_ENTITY")


def tiled(params):
    return bool(getattr(params, "tile_extraction", False))


def select_bulk(ix, plates, batch):
    """Bulk entities of a batch: measured non-text entities (texts, proxies and unmeasured entities stay in the
    base drawing). Legend-window entities are taken out again by prune_bulk once the headings are known."""
    db = ix.db
    db.execute("CREATE TABLE IF NOT EXISTS bulk (batch INTEGER, ord INTEGER, tile INTEGER, PRIMARY KEY (batch, ord))")
    db.execute("DELETE FROM bulk WHERE batch = ?", (batch["id"],))
    cond, prm = _batch_cond(plates, batch["plates"])
    q = ",".join("?" * len(TILE_KEEP_TYPES))
    db.execute(f"INSERT INTO bulk SELECT ?, ord, NULL FROM ents WHERE ({cond}) AND x0 IS NOT NULL AND parsed IN (1, 2) "
               f"AND type NOT IN ({q})", [batch["id"]] + prm + list(TILE_KEEP_TYPES))
    db.commit()


def prune_bulk(ix, batch, windows):
    """Keep in the base drawing every entity whose box meets a legend window (Drawing.swatch_windows). Returns
    how many were moved back to the base."""
    n = 0
    for x0, y0, x1, y1 in windows:
        m = 1e-6 * max(1.0, abs(x0), abs(x1), abs(y0), abs(y1))
        cur = ix.db.execute("DELETE FROM bulk WHERE batch = ? AND ord IN (SELECT ord FROM ents WHERE x1 >= ? AND x0 <= ? "
                            "AND y1 >= ? AND y0 <= ?)", (batch["id"], x0 - m, x1 + m, y0 - m, y1 + m))
        n += cur.rowcount
    ix.db.commit()
    return n


def assign_tiles(ix, batch, tile_mb):
    """Split the bulk of a batch into tiles of about tile_mb source MB, in file order (one entity larger than
    that is a tile of its own). Tiles are an extraction detail, not a semantic boundary."""
    limit = max(1, int(tile_mb * 2 ** 20))
    rows = ix.db.execute("SELECT b.ord, e.end - e.start FROM bulk b JOIN ents e ON e.ord = b.ord WHERE b.batch = ? ORDER BY b.ord",
                         (batch["id"],)).fetchall()
    upd, tile, acc = [], 0, 0
    for ord_, nb in rows:
        if acc and acc + nb > limit:
            tile += 1
            acc = 0
        upd.append((tile, batch["id"], ord_))
        acc += nb
    ix.db.executemany("UPDATE bulk SET tile = ? WHERE batch = ? AND ord = ?", upd)
    ix.db.commit()
    return (tile + 1) if rows else 0, sum(nb for _, nb in rows)


class _Stub:
    """What later whole-drawing checks read from an entity that was read in a tile and released: handle and type
    (conservation count) and, for an INSERT, its block name and attribute tags (preflight.run_checks)."""
    __slots__ = ("dxf", "_t", "attribs")

    def __init__(self, e):
        typ = e.dxftype()
        self._t = typ
        self.dxf = _StubDxf(e.dxf.handle, e.dxf.name if typ == "INSERT" else None)
        self.attribs = [_StubAttrib(a.dxf.tag) for a in e.attribs] if typ == "INSERT" else []

    def dxftype(self):
        return self._t


class _StubDxf:
    __slots__ = ("handle", "name")

    def __init__(self, handle, name=None):
        self.handle, self.name = handle, name


class _StubAttrib:
    __slots__ = ("dxf",)

    def __init__(self, tag):
        self.dxf = _StubTag(tag)


class _StubTag:
    __slots__ = ("tag",)

    def __init__(self, tag):
        self.tag = tag


def extract_tiles(ix, work, D, C, batch, params, log, cancel, facts=None):
    """Read the batch's bulk tile by tile: each tile is a small DXF (its entities + the blocks they need), loaded,
    disposed exactly as cut_regions would (Drawing._dispose), map content built straight into the plate store
    (Classifier.add_prebuilt), then released. Only one tile document is in memory at a time.
    A cancel is noticed while a tile is read (dxf_read) and every 200 entities while it is disposed, not only between
    tiles; a line every 15 s says how many tiles are done (batch 1 of the 1.75 GB drawing had none for 376 s)."""
    import dxf_read
    from .checks import _fine_extractor
    from .source import _BB_CACHE, EngineError, _bb
    from .util import hkey
    ntiles = batch.get("tiles", 0)
    windows = batch.get("windows", [])
    saved = (D.doc, D.extractor)
    stubs, n_map, n_all = [], 0, 0
    D.collect_raw = False
    said = time.monotonic()
    try:
        for t in range(ntiles):
            if time.monotonic() - said >= 15:
                said = time.monotonic()
                log(f"   batch {batch['id']}: {t} of {ntiles} tile(s) read, {n_all} entities so far")
            if cancel:
                cancel()
            path = Path(work) / f"batch{batch['id']}_tile{t}.dxf"
            ix.write_subset(path, where="ord IN (SELECT ord FROM bulk WHERE batch = ? AND tile = ?)", params=(batch["id"], t))
            doc = dxf_read.readfile(str(path), cancel=cancel)
            D.doc, D.extractor = doc, None
            fine = _fine_extractor(D, params)
            for e in sorted(doc.modelspace(), key=lambda e: hkey(e.dxf.handle)):
                if cancel and n_all % 200 == 0:
                    cancel()
                h, typ = e.dxf.handle, e.dxftype()
                b = _bb(e)
                if b is not None:
                    c = b.center
                    if any(x0 <= c.x <= x1 and y0 <= c.y <= y1 for x0, y0, x1, y1 in windows):
                        raise EngineError(f"Tiled extraction: {typ} {h} is inside a legend window but was read in a tile "
                                          "(its streamed box and ezdxf box disagree). Run again with tile_extraction = False.")
                hit = D._dispose(e)
                if hit is not None:
                    C.add_prebuilt(hit["key"], e, doc, fine)
                    n_map += 1
                D.geom_cache.pop(h, None)
                stubs.append(_Stub(e))
                n_all += 1
            del doc, fine, e
            D.doc, D.extractor = saved
            _BB_CACHE.clear()
            gc.collect()
            try:
                path.unlink()
            except OSError:
                pass
    finally:
        D.doc, D.extractor = saved
        D.collect_raw = True
        _BB_CACHE.clear()
    D.finish_cut(stubs)
    if facts is not None:
        facts.update({"tiles": ntiles, "tile entities": n_all, "tile map entities": n_map})
    log(f"   batch {batch['id']}: {n_all} entities read in {ntiles} tile(s), {n_map} of them map content")


def batch_drawing(subset, rules, mapping, params, log, cancel, glob, plates, keys, context_extra, ix):
    """A Drawing for one batch: its own plates with their entities; every other converted plate as context."""
    from .source import Drawing
    D = Drawing(subset, rules, mapping, params, log)
    D.cancel_cb = cancel
    D.source_name = os.path.basename(ix.path)
    D.read(size_ok=True)
    for k, v in glob.items():
        setattr(D, k, copy.deepcopy(v))
    D.sha256 = ix.sha256
    D.audit = dict(ix.audit)
    if getattr(D, "utm_epsg", None):
        D._make_transformers()
    D.plate_order = list(plates)
    D.plates = collections.OrderedDict()
    D.context_plates = collections.OrderedDict()
    for k, base in plates.items():
        p = copy.deepcopy(base)
        if k in keys:
            p["texts"] = [t for t in D.texts if p["box"].contains(Point(D.tpos(t)))]
            D.plates[k] = p
        else:
            p.update(copy.deepcopy(context_extra.get(k, {})))
            p.setdefault("legend_rows", [])
            p.setdefault("legend", [])
            p.setdefault("year_colours", {})
            if p.get("align"):
                import numpy as np
                p["to_ref"] = (np.asarray(p["align"]["R"], float), np.asarray(p["align"]["t"], float))
            D.context_plates[k] = p
    for p in D.plates.values():
        p["region"] = p["lease_poly"].buffer(params.region_buffer_m * D.unit_to_m_inv)
    D.read_pillars()
    D.read_legends()
    return D


def pass_a(ix, work, glob, plates, batch, rules, mapping, params, log, cancel, facts=None):
    sub = Path(work) / f"batch{batch['id']}.dxf"
    if tiled(params):
        # base drawing = the batch without its bulk; entities near a legend heading go back to the base (the legend
        # reader scans them). Headings are texts, always in the base, so one re-read at most.
        select_bulk(ix, plates, batch)
        for attempt in range(2):
            n, size = batch_subset(ix, plates, batch["plates"], sub, facts, bulk_batch=batch["id"])
            D = batch_drawing(sub, rules, mapping, params, log, cancel, glob, plates, batch["plates"], {}, ix)
            batch["windows"] = D.swatch_windows()
            if not prune_bulk(ix, batch, batch["windows"]):
                break
            del D
            gc.collect()
            D = None
        if D is None:
            n, size = batch_subset(ix, plates, batch["plates"], sub, facts, bulk_batch=batch["id"])
            D = batch_drawing(sub, rules, mapping, params, log, cancel, glob, plates, batch["plates"], {}, ix)
        batch["tiles"], bulk_bytes = assign_tiles(ix, batch, params.tile_mb)
        batch["bulk_mb"] = round(bulk_bytes / 2 ** 20, 2)
        if facts is not None:
            facts.update({"bulk MB (read in tiles)": batch["bulk_mb"], "tiles": batch["tiles"]})
    else:
        n, size = batch_subset(ix, plates, batch["plates"], sub, facts)
        D = batch_drawing(sub, rules, mapping, params, log, cancel, glob, plates, batch["plates"], {}, ix)
    batch["entities"], batch["subset_mb"] = n, round(size / 2 ** 20, 2)
    out = {}
    for k, p in D.plates.items():
        reg, _ = D.map_extent(p)
        out[k] = {"legend_rows": p["legend_rows"], "legend": p["legend"], "year_colours": p["year_colours"],
                  "legend_rejected": p.get("legend_rejected", []), "region": reg, "map_buffer_m": p.get("map_buffer_m"),
                  "pillar_texts": p.get("pillar_texts", []), "vertex_letters": p.get("vertex_letters")}
    del D
    gc.collect()
    return out


class _BatchStep(dict):
    """The job's step record seen from inside one batch: every name set here is prefixed with the batch, so a
    cancelled or failed job says which sub-stage stopped (e.g. "batch 1 pass B: reading the bulk in tiles")."""

    def __init__(self, outer, batch_id, label="pass B"):
        super().__init__(name=f"batch {batch_id} {label}")
        self.outer, self.prefix = outer, f"batch {batch_id} {label}: "
        self._sync()

    def __setitem__(self, k, v):
        super().__setitem__(k, self.prefix + v if k == "name" else v)
        self._sync()

    def _sync(self):
        if self.outer is not None:
            self.outer["name"] = dict.__getitem__(self, "name")


def pass_b(ix, work, glob, plates, batch, context, rules, mapping, params, log, cancel, overlays, facts=None, step=None):
    from .classify import Classifier
    from .pipeline import _run_into
    step = _BatchStep(step, batch["id"])
    sub = Path(work) / f"batch{batch['id']}.dxf"
    if facts is not None:
        facts.update({"subset entities": batch.get("entities"), "subset source MB": batch.get("subset_mb")})
    step["name"] = "reading the base drawing"
    D = batch_drawing(sub, rules, mapping, params, log, cancel, glob, plates, batch["plates"], context, ix)
    D.cut_regions()
    C = Classifier(D, params)
    C.store_dir = C._own_dir = str(Path(work) / f"batch{batch['id']}_stores")
    os.makedirs(C.store_dir, exist_ok=True)
    try:
        # the classifier and its plate stores are owned here for their whole life: tile extraction, classification,
        # writing and checks; a failure or cancellation anywhere in between still closes every connection and
        # removes the files (Windows cannot delete batch_work while a SQLite file is open)
        if tiled(params):
            step["name"] = "reading the bulk in tiles"
            extract_tiles(ix, work, D, C, batch, params, log, cancel, facts)
        D.copy_test()
        D.check_cancel()
        step["name"] = "classifying"
        C.run(log)
        bdir = Path(work) / f"batch{batch['id']}_out"
        bdir.mkdir(exist_ok=True)
        R = _run_into(str(sub), bdir, mapping, rules, params, log, overlays, step, cancel=cancel, prepared=(D, C), batch=batch)
    finally:
        left = C.close()
        if left:
            log(f"   batch {batch['id']}: temporary plate-store files still in use, not removed: {left}")
    summary = {
        "out": str(bdir), "verdict": R["verdict"], "issues": R["issues"], "kmz": {k: {kk: v[kk] for kk in ("path", "stats", "checks", "issues", "source_invalid", "holes_merged", "pillars") if kk in v}
                                                                                 for k, v in R["kmz"].items()},
        "combined": ({kk: R["combined"][kk] for kk in ("path", "stats", "checks", "issues")} | {"years": R["combined"]["info"]["years"]}) if R.get("combined") else None,
        "combined_failure": R.get("combined_failure"), "plate_failures": R.get("plate_failures", {}), "shp": R["shp"], "shp_checks": R.get("shp_checks", []),
        "written": R.get("written", {}), "checks8": R["checks8"], "unassigned_m2": R.get("unassigned_m2"),
        "drawing_facts": R.get("drawing_facts"),
        "decisions": list(D.decisions), "runtime": R.get("runtime"), "year_colours": dict(D.year_colours),
        "coverage": dict(collections.Counter("UNRESOLVED (kept under its layer)" if it["feat"] == "UNRESOLVED" else "excluded on purpose"
                                             if it["feat"] == "EXCLUDED" else f'resolved ({it["conf"]})' for pk in D.plates for it in C.items[pk])),
        "new_signatures": {json.dumps(list(k)): v for k, v in C.new_signatures.items()},
    }
    # per-entity records go to disk, so memory does not grow with the number of batches
    import csv
    from .util import hkey
    plate_rows, _ = R.get("_trace") or ({}, [])
    for k, rows in plate_rows.items():
        with open(Path(work) / f"trace_{k}.csv", "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(rows)
    ix.db.executemany("INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?)",
                      ((h, hkey(h), v["type"], v["layer"], v["plate"], v["disposition"], v["reason"], batch["id"])
                       for h, v in D.ledger.items() if v["disposition"] != "foreign"))
    ix.db.commit()
    summary["trace_plates"] = list(plate_rows)
    del D, C, R, plate_rows
    gc.collect()
    try:
        sub.unlink()                                       # our own temporary subset
    except OSError:
        pass
    return summary


def pass_checks(ix, work, glob, plates, batch, context, rules, mapping, params, log, cancel, facts=None, step=None,
                evidence=None, evidence_labels=None):
    """Pre-flight for one batch: the same base drawing, context, tiles and plate stores as pass B, the same
    classification, then the drafting checks of a single-pass pre-flight (report.collect_issues without outputs).
    No KMZ, shapefile or overlay is written. -> {"issues", "corrections" (this batch's DWG_CORRECTIONS text), "plates"}"""
    from .classify import Classifier
    from .features import Builder
    from .pipeline import plate_scope, signature_rows
    from .preflight import drawing_facts
    from .report import collect_issues, write_dwg_corrections
    step = _BatchStep(step, batch["id"], "checks")
    sub = Path(work) / f"batch{batch['id']}.dxf"
    if facts is not None:
        facts.update({"subset entities": batch.get("entities"), "subset source MB": batch.get("subset_mb")})
    step["name"] = "reading the base drawing"
    D = batch_drawing(sub, rules, mapping, params, log, cancel, glob, plates, batch["plates"], context, ix)
    D.cut_regions()
    C = Classifier(D, params)
    C.store_dir = C._own_dir = str(Path(work) / f"batch{batch['id']}_stores")
    os.makedirs(C.store_dir, exist_ok=True)
    md = Path(work) / f"batch{batch['id']}_DWG_CORRECTIONS.md"
    try:
        if tiled(params):
            step["name"] = "reading the bulk in tiles"
            extract_tiles(ix, work, D, C, batch, params, log, cancel, facts)
        D.copy_test()
        D.check_cancel()
        step["name"] = "classifying"
        C.run(log)
        D.check_cancel()
        step["name"] = "drafting checks"
        issues = collect_issues(D, C, None, Builder(D, C, params), whole=False)
        facts = drawing_facts(D)
        write_dwg_corrections(D, C, issues, md)
        scope = plate_scope(D)
        sigs = [row for _k, row in signature_rows(D, C)]
        ev = None
        if evidence is not None:                           # review evidence from this batch's plates, while they are loaded
            step["name"] = "review evidence"
            from . import review_evidence
            ev = review_evidence.build(D, C, list(C.new_signatures), evidence, cancel=cancel, log=log,
                                       shared=evidence_labels)
        sha = D.sha256
    finally:
        left = C.close()
        if left:
            log(f"   batch {batch['id']}: temporary plate-store files still in use, not removed: {left}")
    text = md.read_text(encoding="utf-8")
    del D, C
    gc.collect()
    for f in (sub, md):
        try:
            f.unlink()                                     # our own temporary files
        except OSError:
            pass
    return {"issues": issues, "corrections": text, "plates": scope, "facts": facts, "signatures": sigs, "evidence": ev,
            "source_sha256": sha}


def year_split_issue(batches, year_plates, what):
    """Strict batches can put year plates in different batches; the year checks across plates (a year's lines
    redrawn on a later plate) then compare only plates of the same batch. Said, not hidden."""
    split = [b for b in batches if any(year_plates.get(k) for k in b["plates"])]
    if len(split) < 2:
        return []
    return [{"flag": "🟡", "kind": "review", "what": "Year plates checked in separate batches", "where": ", ".join(f'batch {b["id"]}' for b in split),
             "detail": "a year's lines are compared only between plates of the same batch (strict batches); "
                       "lines of a year redrawn differently on a plate in another batch are not found here",
             "fix": f"Run {what} without strict batches to compare every year plate."}]


def preflight_batched(dxf, work, mapping, rules, params, log, step, cancel=None, evidence_dir=None):
    """Pre-flight of a large drawing in bounded memory: the batched export's streaming index, global analysis,
    batch plan and pass A (same calibration, plates and context), then pass_checks per batch instead of pass B.
    Issues found in several batches (whole-drawing items) are listed once. The temporary folder is removed.
    -> {"issues", "batches", "corrections" [(batch, plates, text)], "plates" (scope rows), "stages", "peak_rss_mb"}"""
    from .preflight import merge_facts, whole_drawing_issues
    stages = Stages(log)
    R = run_batched(dxf, None, mapping, rules, params, log, False, step, cancel=cancel, work=work, until="checks", stages=stages,
                    evidence=evidence_dir, evidence_labels={})        # example labels continue from batch to batch
    # whole-drawing items once, from every batch's facts (a batch alone sees only its share of the drawing)
    whole = whole_drawing_issues(merge_facts(res["facts"] for res in R["checks"]))
    issues, seen = list(whole), set()
    for res in R["checks"]:
        for i in res["issues"]:
            k = (i["flag"], i["what"], i["where"], i["detail"])
            if k not in seen:
                seen.add(k)
                issues.append(i)
    if R["parse_failures"]:
        issues.append({"flag": "🟡", "kind": "review", "what": "Entities whose box could not be measured while streaming", "where": "whole drawing",
                       "detail": f'{R["parse_failures"]} entities — checked in every batch so none is missed', "fix": "—"})
    issues += year_split_issue(R["batches"], R["year_plates"], "the pre-flight")
    from .pipeline import merge_signature_rows
    return {"issues": issues, "whole": whole, "batches": R["batches"], "plates": [r for res in R["checks"] for r in res["plates"]],
            "corrections": [(b["id"], b["plates"], res["corrections"]) for b, res in zip(R["batches"], R["checks"])],
            "stages": stages.rows, "peak_rss_mb": _r(peak_rss_mb()),
            "signatures": merge_signature_rows(res.get("signatures") or [] for res in R["checks"]),
            "evidence": _merged_evidence(R["checks"]) if evidence_dir is not None else None,
            "source_sha256": next((res.get("source_sha256") for res in R["checks"]), None)}


def _merged_evidence(checks):
    """{signature key: evidence} over every batch: a signature found in several batches is merged."""
    from .review_evidence import merge
    keys = []
    for res in checks:
        for k in (res.get("evidence") or {}):
            if k not in keys:
                keys.append(k)
    return {k: merge([(res.get("evidence") or {}).get(k) for res in checks]) for k in keys}


# ------------------------------------------------------------------ 5. merge
def merge(ix, skeleton_D, glob, plates, batches, summaries, out, params, stages, overlays, provenance):
    from .report import (STATUS_NOTE, TRACE_HEADER, YEAR_STATUS_LABEL, coordinate_section, issue_order, lease_section,
                         ledger_rows, md_table, verdict, verdict_text, write_trace_csv)
    from .checks import output_hashes
    from .params import describe_large
    out = Path(out)
    # files: plate folders, combined, shapefiles, per-batch reports
    for b, s in zip(batches, summaries):
        bout = Path(s["out"])
        for k, v in s["kmz"].items():
            d = Path(v["path"]).parent
            dest = out / d.name
            if dest.exists():                              # two plates with the same title
                dest = out / f"{d.name}__{k}"
            shutil.move(str(d), str(dest))
            v["path"] = str(dest / Path(v["path"]).name)
        if s.get("combined"):
            d = Path(s["combined"]["path"]).parent
            shutil.move(str(d), str(out / d.name))
            s["combined"]["path"] = str(out / d.name / Path(s["combined"]["path"]).name)
        if (bout / "SHAPEFILES").is_dir() and any((bout / "SHAPEFILES").iterdir()):
            shutil.move(str(bout / "SHAPEFILES"), str(out / "SHAPEFILES"))
            s["shp"]["zips"] = {n: str(out / "SHAPEFILES" / Path(z).name) for n, z in s["shp"]["zips"].items()}
        rep = out / "batches" / f"batch{b['id']}"
        rep.mkdir(parents=True, exist_ok=True)
        for f in sorted(bout.iterdir()):
            shutil.move(str(f), str(rep / f.name))
    # ledger: every indexed entity exactly once (records on disk, not in memory)
    db = ix.db
    conflicts = [r[0] for r in db.execute("SELECT handle FROM ledger GROUP BY handle "
                                          "HAVING COUNT(DISTINCT disposition || '|' || COALESCE(plate, '')) > 1 LIMIT 50")]
    skipped = glob.get("skipped", {})
    nonplan = glob.get("non_plan_sheets", [])
    excl_map = dict(skeleton_D.mapping.get("exclude_handles", {}))
    from .util import hkey
    rows = []
    for handle, typ, layer, x0, y0, x1, y1 in db.execute("SELECT handle, type, layer, x0, y0, x1, y1 FROM ents "
                                                         "WHERE handle NOT IN (SELECT handle FROM ledger) ORDER BY ord"):
        if handle in excl_map:
            disp, why = "excluded", excl_map[handle] or "excluded by the mapping file"
        elif any(handle == sp.get("frame") for sp in skipped.values()):
            disp, why = "not_converted", "frame of a plate that was not converted"
        elif any(handle == ns["frame"] for ns in nonplan):
            ns = next(ns for ns in nonplan if ns["frame"] == handle)
            disp, why = "sheet", f'frame of sheet "{ns["title"]}" (plate {ns["plate_no"] or "—"}), which has no plan view'
        else:
            c = Point((x0 + x1) / 2, (y0 + y1) / 2) if x0 is not None else None
            sk = next((k for k, sp in skipped.items() if c is not None and sp.get("box") is not None and sp["box"].contains(c)), None)
            ns = next((ns for ns in nonplan if c is not None and ns["box"].contains(c)), None) if not sk else None
            if sk:
                disp, why = "not_converted", f'inside plate "{skipped[sk]["title"]}", which was not converted: {skipped[sk]["reason"]}'
            elif ns is not None:
                disp, why = "sheet", f'on sheet "{ns["title"]}" (plate {ns["plate_no"] or "—"}), which has no plan view — not georeferenced'
            else:
                disp, why = "outside", "outside every plate frame"
        rows.append((handle, hkey(handle), typ, layer, None, disp, why, 0))
        if len(rows) >= 5000:
            db.executemany("INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?)", rows)
            rows.clear()
    db.executemany("INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?)", rows)
    db.commit()
    n_index = db.execute("SELECT COUNT(*) FROM ents").fetchone()[0]
    n_led = db.execute("SELECT COUNT(DISTINCT handle) FROM ledger").fetchone()[0]
    ledger_ok = n_index == n_led and not conflicts
    disp_counts = dict(db.execute("SELECT disposition, COUNT(*) FROM (SELECT handle, MIN(disposition) AS disposition FROM ledger GROUP BY handle) "
                                  "GROUP BY disposition").fetchall())
    handles = None
    # issues and verdict; whole-drawing drafting items once, from every batch's facts (a batch sees only its share)
    from .preflight import merge_facts, whole_drawing_issues
    from .report import whole_drawing_corrections
    facts = [s["drawing_facts"] for s in summaries if s.get("drawing_facts")]
    whole = whole_drawing_issues(merge_facts(facts)) if facts else []
    issues, seen = list(whole), set()
    for s in summaries:
        for i in s["issues"]:
            k = (i["flag"], i["what"], i["where"], i["detail"])
            if k not in seen:
                seen.add(k)
                issues.append(i)
    if not ledger_ok:
        issues.append({"flag": "🔴", "kind": "output", "what": "Batched ledger check failed (an entity is missing or owned twice)", "where": "whole drawing",
                       "detail": f"{n_index} indexed, {n_led} in the ledger, {len(conflicts)} owned by two batches: {conflicts[:8]}",
                       "fix": "Tool bug — report developer ko bhejein."})
    if ix.parse_failures:
        issues.append({"flag": "🟡", "kind": "review", "what": "Entities whose box could not be measured while streaming", "where": "whole drawing",
                       "detail": f"{ix.parse_failures} entities — sent to every batch so none is missed (owned once)", "fix": "—"})
    over = [b for b in batches if b["over_budget"]]
    if over:
        def why(b):
            if len(b["plates"]) == 1:
                return (f'{b["source_mb"]} MB > {params.batch_mb} MB: this one plate is larger than the batch size ('
                        + (f"its geometry is read in tiles of {params.tile_mb:g} MB; its KMZ and checks are built for the whole plate)"
                           if params.tile_extraction else "a plate is converted whole: tiled reading is off)"))
            return (f'{b["source_mb"]} MB > {params.batch_mb} MB ({len(b["plates"])} plates: reference and year plates are kept together '
                    f'for the combined KMZ and the year shapefiles)')
        issues.append({"flag": "🟡", "kind": "review", "what": "A batch is larger than the batch size limit", "where": ", ".join(f'batch {b["id"]}' for b in over),
                       "detail": "; ".join(why(b) for b in over),
                       "fix": (("Reading is bounded by tiles; writing the plate KMZ and its two-way checks still holds that plate's "
                                "whole output (not streamed yet). " if params.tile_extraction else
                                "Tiled reading is switched off (--no-tiles), and splitting one plate is otherwise not implemented: "
                                "such a batch needs memory for the whole plate. ")
                               if any(len(b["plates"]) == 1 for b in over) else "")
                       + ("For strictly bounded batches set batched_combined = False (combined KMZ and Working/Dump shapefiles are then not produced)."
                          if any(len(b["plates"]) > 1 for b in over) else "")})
    issues += year_split_issue(batches, {k: p["kind"] == "year" for k, p in plates.items()}, "the export")
    if not params.batched_combined:
        issues.append({"flag": "🟡", "kind": "review", "what": "Combined KMZ and year shapefiles not produced (batched_combined = False)", "where": "job",
                       "detail": "plate KMZs and Lease / Pillar shapefiles are complete", "fix": "Run with batched_combined = True if memory allows."})
    v = verdict(issues)
    kmz = {k: v_ for s in summaries for k, v_ in s["kmz"].items()}
    plate_failures = {k: v_ for s in summaries for k, v_ in s["plate_failures"].items()}
    combined = next((s["combined"] for s in summaries if s.get("combined")), None)
    combined_failure = next((s["combined_failure"] for s in summaries if s.get("combined_failure")), None)
    shp = next((s["shp"] for b, s in zip(batches, summaries) if s["shp"].get("zips")), {"zips": {}, "areas": {}})
    written = {k: w for s in summaries for k, w in s["written"].items()}
    # traceability (same layout as a single pass: plates in drawing order, then every non-map entity)
    import csv
    titles = {k: (p["title"], p["plate_no"]) for k, p in plates.items()}
    base = os.path.basename(ix.path)
    with open(out / "traceability.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(TRACE_HEADER)
        for k in plates:
            f = Path(ix.db_path).parent / f"trace_{k}.csv"
            if f.exists():
                with open(f, newline="", encoding="utf-8") as src:
                    w.writerows(csv.reader(src))
        for h, typ, layer, plate, disp, why in db.execute(
                "SELECT handle, type, layer, plate, disposition, reason FROM ledger WHERE rowid IN (SELECT MIN(rowid) FROM ledger GROUP BY handle) "
                "AND disposition NOT IN ('map', 'foreign') ORDER BY hk"):
            t = titles.get(plate)
            w.writerow([base, t[0] if t else "(no plate)", t[1] if t else "", layer, h, typ, "", "", "", disp.upper(), "— (not converted)",
                        "", "", "", why])
    # decisions
    decs, dseen = [], set()
    for d in list(skeleton_D.decisions) + [d for s in summaries for d in s["decisions"]]:
        k = (d["case"], d["plate"], d["text"], d.get("handle"))
        if k not in dseen:
            dseen.add(k)
            decs.append(d)
    (out / "decisions.json").write_text(json.dumps(decs, ensure_ascii=False, indent=1), encoding="utf-8")
    # new signatures (summed)
    sig = collections.Counter()
    for s in summaries:
        for k, n in s["new_signatures"].items():
            sig[k] += n
    (out / "new_signatures_summary.json").write_text(json.dumps([{"signature": json.loads(k), "count": n} for k, n in sig.most_common()],
                                                                ensure_ascii=False, indent=1), encoding="utf-8")
    from .pipeline import write_mapping_draft
    skeleton_D.year_colours = summaries[0]["year_colours"] if summaries else {}
    write_mapping_draft(skeleton_D, out / "mapping_draft.json")
    # statuses
    failed = []
    if not ledger_ok:
        failed.append("source ledger")
    for s in summaries:
        cons = {k: x for k, x in s["checks8"]["conservation"].items() if k != "_ledger"}
        if not s["checks8"]["conservation"].get("_ledger", {}).get("ok", False):
            failed.append("batch ledger")
        if not all(x["ok"] for x in cons.values()):
            failed.append("conservation")
        rewritten = {d["handle"] for d in s["decisions"] if d["case"] == 26 and d.get("handle")}
        if any(f[0] not in rewritten for x in s["checks8"]["roundtrip"].values() for f in x["fails"]):
            failed.append("round trip")
        if not s["checks8"]["projection"]["ok"]:
            failed.append("projection")
        if not s["checks8"]["area"]["ok"]:
            failed.append("planar/geodesic area")
    if not all(w["ok"] for w in written.values()):
        failed.append("written KMZ")
    if glob.get("pillar_mismatch") or (glob["fit"].get("rms") == glob["fit"].get("rms") and glob["fit"]["rms"] > params.fit_red_rms_m):
        failed.append("coordinate controls")
    if not glob.get("lease_report", {}).get("established", True):
        failed.append("lease boundary not established")
    failed = sorted(set(failed))
    requested = list(plates) + list(skipped)
    has_years = any(p["kind"] == "year" for p in plates.values())
    # strict batches leave out deliverables of the full set on purpose: said so, never counted as a complete package
    omitted = (["combined all-year KMZ and Working/Dump year shapefiles — not produced (strict batches, --strict-batches)"]
               if has_years and not params.batched_combined and combined is None else [])
    files_complete = not (skipped or plate_failures or combined_failure or omitted or (params.batched_combined and combined is None and has_years))
    review = [i for i in issues if i["flag"] in ("🔴", "🟡")]
    statuses = {
        "files": {"complete": files_complete, "plates_requested": len(requested), "plates_exported": len(kmz),
                  "not_exported": {k: v_["reason"][:200] for k, v_ in skipped.items()} | plate_failures, "omitted": omitted,
                  "year_shapefiles": dict(shp.get("year_status", {}))},
        "checks": {"passed": not failed, "failed": failed},
        "review": {"required": True, "items": len(review), "why": "Professional (QP) review is always required; the engine checks internal consistency only."},
        "submission": {"assessed": False, "note": "Suitability for submission is NOT assessed: the destination profile is a draft not verified against the portal."},
    }
    runtime = {"mode": "batched", "stages": stages.rows, "peak_rss_mb": _r(peak_rss_mb()), "input_mb": round(ix.size / 2 ** 20, 2),
               "entities": ix.count, "batches": [{k: b[k] for k in ("id", "plates", "source_mb", "subset_mb", "entities", "over_budget", "combined", "shp")
                                                  if k in b} for b in batches]}
    # year shapefiles: why each Working_YearN exists or not, in its own section (the QP list below is capped at 200
    # items, and a year whose working was not recognised must stay visible as a review item, never read as "no working")
    ys_all, areas = dict(shp.get("year_status", {})), shp.get("areas", {})
    ys_review = [n for n, ys in sorted(ys_all.items()) if ys.get("review")]
    year_lab = YEAR_STATUS_LABEL
    year_md = ("\n## Year shapefiles (Working_YearN)\n\nA missing year file is explained here. A review state is not evidence that "
               "the year has no working, and it is not a failed export.\n\n"
               + md_table(["File", "Plate", "Status", "Area ha [DERIVED]", "Why"],
                          [(n, ys.get("plate") or "—", year_lab.get(ys["status"], ys["status"]),
                            f"{areas[n]:.4f}" if areas.get(n) else "—", ys.get("detail") or "—") for n, ys in sorted(ys_all.items())])
               ) if ys_all else ""
    # report
    L = []
    head, simple = verdict_text(v, issues)
    L += [head, simple + "\n",
          f'Mode: **batched** (bounded memory). Engine {ENGINE_VERSION}, deterministic. Input SHA-256 `{ix.sha256[:16]}…`, '
          f'{ix.size / 2 ** 20:.1f} MB, {ix.count} entities, {len(batches)} batches (limit {params.batch_mb} MB of source per batch).\n',
          "## QP action list (only 🟡 / 🔴 items)\n",
          md_table(["Flag", "Type", "Item", "Where", "What to check"],
                   [(i["flag"], i.get("kind", ""), i["what"], i["where"], i["detail"][:300])
                    for i in sorted(issues, key=issue_order)[:200]])
          + (f"\nFirst 200 of {len(issues)} items (🔴 first). Every item is in its batch report (`batches/batchN/QA_REPORT.md`) "
             "and in `DWG_CORRECTIONS.md`.\n" if len(issues) > 200 else "")
          if issues else "Nothing to check.\n",
          "\n## Job status (four separate answers)\n",
          md_table(["Question", "Answer", "Detail"], [
              ("1. Were all requested files produced?", "yes" if files_complete else "NO — job incomplete",
               f'{len(kmz)} of {len(requested)} plates exported' + ("; combined KMZ: " + ("yes" if combined else "no"))
               + "".join(f"; {o}" for o in omitted)
               + (f'; year file(s) not produced because their working was not recognised or encloses no new area — review '
                  f'required, not a failed export: {", ".join(ys_review)} (see "Year shapefiles")' if ys_review else "")),
              ("2. Did the geometry and coordinate checks pass?", "yes" if not failed else "NO", ", ".join(failed) or "all passed"),
              ("3. Is professional review required?", "yes", f'{len(review)} flagged item(s).'),
              ("4. Is it suitable for submission?", "not assessed", statuses["submission"]["note"])]),
          ("\nSheets without a plan title (listed, not converted — their only text mentioning PLAN is title-block wording; "
           "their entities are recorded as sheet content): "
           + "; ".join(f'{s_["plate_no"] or "—"} "{s_["title"]}"' for s_ in glob.get("non_plan_sheets", [])) + ".\n")
          if glob.get("non_plan_sheets") else "",
          year_md,
          "\n## Batches\n",
          md_table(["Batch", "Plates", "Source MB (entities meeting the frames)", "Subset MB", "Entities", "Combined / shapefiles", "Over limit"],
                   [(b["id"], ", ".join(plates[k]["plate_no"] or k for k in b["plates"]), b["source_mb"], b.get("subset_mb"), b.get("entities"),
                     f'{"yes" if b["combined"] else "no"} / {b["shp"] or "no"}', "yes" if b["over_budget"] else "no") for b in batches]),
          "\nEach batch report (index mapping, per-plate results, two-way checks, decision log) is in `batches/batchN/QA_REPORT.md`.\n",
          f"\nMemory settings: {describe_large(params, True)}.\n",
          f'\n## Source ledger (whole drawing)\n\n{"PASS" if ledger_ok else "FAIL"} — {n_index} indexed entities, {n_led} with one disposition: '
          + ", ".join(f"{k} {n}" for k, n in sorted(disp_counts.items())) + "\n"]
    L += lease_section(skeleton_D)
    L += coordinate_section(skeleton_D)
    L.append("\n## Geometry fidelity (written KMZ parsed back)\n")
    L.append(md_table(["Plate", "Result", "Placemarks", "Lease vertices KMZ/source", "Lease max vertex diff"],
                      [(plates[k]["plate_no"] or k, "PASS" if w["ok"] else "FAIL", w["placemarks"],
                        f'{(w.get("lease") or {}).get("vertices_kmz", "—")}/{(w.get("lease") or {}).get("vertices_source", "—")}',
                        f'{(w.get("lease") or {}).get("max_vertex_m", float("nan")) * 1000:.3f} mm') for k, w in written.items()]))
    cov = collections.Counter()
    for s in summaries:
        cov.update(s["coverage"])
    L.append("\n## Classification coverage\n")
    L.append(md_table(["Class", "Entities"], sorted(cov.items())))
    L.append("\n## Accuracy\n\n**Geographic accuracy against an independent survey: not measured.**\n")
    L.append("\n## Runtime and resources\n")
    from .memory import fmt
    from .memory import private_kind
    L.append(f"Private memory = {private_kind()}.\n")
    L.append(md_table(["Stage", "Seconds", "RSS before", "RSS after", "Stage peak (sampled)", "Process peak so far", "Private stage peak", "Processed"],
                      [(r["stage"], r["seconds"], fmt(r["rss_before_mb"]), fmt(r["rss_after_mb"]), fmt(r["stage_peak_mb"]), fmt(r["process_peak_mb"]),
                        fmt(r.get("stage_private_peak_mb")), "; ".join(f"{k}: {v}" for k, v in (r.get("facts") or {}).items()) or "—")
                       for r in stages.rows]))
    fx = _index_facts(ix)
    L.append(f'\nIndex: {fx["file_mb"]} MB read in {fx["scan_s"]} s ({fx["scan_mb_per_s"]} MB/s), block extents {fx["blocks_s"]} s; sections (MB): '
             + ", ".join(f"{k} {v}" for k, v in fx["sections_mb"].items()) + f'; paper-space entities not converted (as in a single pass): '
             f'{fx["paper_space_entities_not_indexed"]}; largest entity {fx["largest_entity_mb"]} MB; boxes measured: '
             + ", ".join(f"{k} {v}" for k, v in fx["measured_by"].items())
             + ("; unmeasured (no box, sent to every batch): " + ", ".join(f"{k} {v}" for k, v in fx["unmeasured"].items()) if fx["unmeasured"] else "")
             + ".\n")
    si = getattr(skeleton_D, "skeleton_info", None)
    if si:
        L.append(f'\nGlobal analysis skeleton: {si["skeleton_entities"]} entities ({si["skeleton_mb"]} MB of source, file {si["skeleton_file_mb"]} MB); '
                 f'{si["skeleton_compact_polylines"]} POLYLINEs read in compact form (same vertices, as LWPOLYLINE, analysis only); '
                 f'meshes left out: {si["skeleton_meshes_left_out"]}. Why only these: {si["skeleton_reason"]}.\n')
    L.append(f'\nPeak memory of the whole process: {fmt(runtime["peak_rss_mb"])}.\n')
    L.append("\n> " + STATUS_NOTE + "\n")
    (out / "QA_REPORT.md").write_text("\n".join(L), encoding="utf-8")
    # DWG corrections (concatenated, no repetition of whole-drawing items)
    parts = []
    for b in batches:
        p = out / "batches" / f"batch{b['id']}" / "DWG_CORRECTIONS.md"
        if p.exists():
            parts.append(f"\n\n<!-- batch {b['id']}: plates {', '.join(b['plates'])} -->\n\n" + p.read_text(encoding="utf-8"))
    (out / "DWG_CORRECTIONS.md").write_text("# DWG corrections (batched run — whole drawing, then one section per batch)\n"
                                            + whole_drawing_corrections(whole) + "".join(parts), encoding="utf-8")
    hashes = output_hashes(out)
    manifest = {"engine": ENGINE_VERSION, "mode": "batched", "input": os.path.basename(ix.path), "input_sha256": ix.sha256, "verdict": v,
                "statuses": statuses, "complete": files_complete, "plates_not_converted": {k: v_["reason"] for k, v_ in skipped.items()},
                "plate_export_failures": plate_failures, "params": params.as_dict(), "config_sha256": provenance.get("config_sha256"),
                "batches": runtime["batches"], "outputs_sha256": hashes,
                "plates": {k: {"title": p["title"], "plate_no": p["plate_no"], "kind": p["kind"], "year": p.get("year")} for k, p in plates.items()},
                "non_plan_sheets": [{"title": s["title"], "plate_no": s["plate_no"], "frame": s["frame"]} for s in glob.get("non_plan_sheets", [])]}
    (out / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return {"verdict": v, "issues": issues, "statuses": statuses, "kmz": kmz, "combined": combined, "combined_failure": combined_failure,
            "plate_failures": plate_failures, "shp": shp, "written": written, "runtime": runtime, "hashes": hashes, "out": str(out),
            "ledger_ok": ledger_ok, "batches": batches, "mode": "batched"}


# ------------------------------------------------------------------ entry point
def remove_tree(path, tries=5):
    """Delete our own temporary directory. On Windows a file can stay locked for a moment after it is closed
    (antivirus, indexer): retry, and clear read-only flags. Returns True when the directory is gone."""
    path = Path(path)

    def onerror(func, p, exc):
        try:
            os.chmod(p, 0o700)
            func(p)
        except Exception:
            pass
    import sys as _sys
    for i in range(tries):
        if not path.exists():
            return True
        gc.collect()
        if _sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=onerror)
        else:
            shutil.rmtree(path, onerror=onerror)
        if not path.exists():
            return True
        time.sleep(0.2 * (i + 1))
    return not path.exists()


def run_batched(dxf, out, mapping, rules, params, log, overlays, step, cancel=None, provenance=None, work=None, until=None, stages=None,
                evidence=None, evidence_labels=None):
    """Everything between job creation and publication, for one large drawing.
    until = "index" | "global" | "plan" | "passA" stops after that stage (probe); "checks" runs the pre-flight checks
    per batch instead of pass B and merge (preflight_batched; out is not used); None runs to the end.
    The index connection and every temporary file are released on success, failure and cancellation."""
    from .params import describe_large, effective
    params = effective(params, True)
    log(f"   settings: {describe_large(params, True)}")
    work = Path(work or (Path(out).parent / "batch_work"))
    work.mkdir(parents=True, exist_ok=True)
    stages = stages or Stages(log)
    ix = None

    def chk():
        if cancel:
            cancel()
    try:
        chk()
        step["name"] = "indexing the drawing (streaming)"
        ix = stages.run("1-2 stream index + block extents", build_index, dxf, work, chk, log, stages.facts)
        ix.audit = _audit(ix)
        gc.collect()
        probe = {"index": _index_facts(ix)}
        if until == "index":
            return {"probe": probe, "stages": stages.rows}
        step["name"] = "global analysis (plates, lease, coordinates, alignment)"
        D0, info = stages.run("3 global analysis on the skeleton", global_analysis, ix, work, rules, mapping, params, log, chk, stages.facts)
        glob, plates, _ = freeze(D0)
        glob["audit"] = ix.audit
        D0.doc = None
        D0.entities = []
        D0.texts = []
        for p in D0.plates.values():
            for k in ("texts", "cands", "raw", "raw_text"):
                p.pop(k, None)
        gc.collect()
        probe["global"] = {"plates": {k: {"title": p["title"], "plate_no": p["plate_no"], "kind": p["kind"]} for k, p in plates.items()},
                           "skipped": {k: v["title"] + ": " + v["reason"][:200] for k, v in glob.get("skipped", {}).items()},
                           "reference": glob["reference"], "lease_method": glob["lease_report"].get("method"),
                           "fit": {k: glob["fit"].get(k) for k in ("method", "rms", "rot_deg", "scale")}, **info}
        if until == "global":
            return {"probe": probe, "stages": stages.rows}
        step["name"] = "planning batches"
        batches, sizes = plan_batches(ix, plates, glob, params)
        log("   batches: " + "; ".join(f'{b["id"]}: {", ".join(plates[k]["plate_no"] or k for k in b["plates"])} ({b["source_mb"]} MB)' for b in batches))
        probe["plan"] = {"plate_source_mb": {k: round(v[0], 2) for k, v in sizes.items()}, "plate_entities": {k: v[1] for k, v in sizes.items()},
                         "plate_composition": plate_composition(ix, plates) if until == "plan" else {},
                         "batches": [{k: b[k] for k in ("id", "plates", "source_mb", "over_budget", "combined", "shp")} for b in batches]}
        if until == "plan":
            return {"probe": probe, "stages": stages.rows}
        context = {}
        for b in batches:
            step["name"] = f"batch {b['id']} pass A (index and map regions)"
            chk()
            context.update(stages.run(f"4A batch {b['id']}/{len(batches)}: index and map regions ({len(b['plates'])} plates)", pass_a, ix, work,
                                      glob, plates, b, rules, mapping, params, log, chk, stages.facts))
        if until == "passA":
            probe["passA"] = {"batches": [{k: b.get(k) for k in ("id", "plates", "source_mb", "subset_mb", "entities")} for b in batches]}
            return {"probe": probe, "stages": stages.rows}
        if until == "checks":
            checks = []
            for b in batches:
                step["name"] = f"batch {b['id']} checks (classify, drafting checks)"
                chk()
                checks.append(stages.run(f"4C batch {b['id']}/{len(batches)}: classify, drafting checks", pass_checks, ix, work, glob,
                                         plates, b, context, rules, mapping, params, log, chk, stages.facts, step=step,
                                         evidence=evidence, evidence_labels=evidence_labels))
            return {"checks": checks, "stages": stages.rows, "parse_failures": ix.parse_failures,
                    "year_plates": {k: p["kind"] == "year" for k, p in plates.items()},
                    "batches": [{k: b.get(k) for k in ("id", "plates", "source_mb", "subset_mb", "entities", "over_budget")} for b in batches]}
        out = Path(out)
        summaries = []
        for b in batches:
            step["name"] = f"batch {b['id']} pass B (classify, build, write, check)"
            chk()
            summaries.append(stages.run(f"4B batch {b['id']}/{len(batches)}: classify, build, write, check", pass_b, ix, work, glob, plates, b,
                                        context, rules, mapping, params, log, chk, overlays, stages.facts, step=step))
        step["name"] = "merging the batches"
        R = stages.run("5 merge", merge, ix, D0, glob, plates, batches, summaries, out, params, stages, overlays, provenance or {})
        R["runtime"]["stages"] = stages.rows
        R["runtime"]["index"] = probe["index"]
        return R
    finally:
        if ix is not None:
            ix.close()
        ix = None
        gc.collect()
        if not remove_tree(work):
            log(f"   could not remove the temporary folder {work} (a file is still in use); delete it when the app is closed")


def _index_facts(ix):
    unmeasured = dict(ix.db.execute("SELECT CASE parsed WHEN 3 THEN 'too large for the bounded fallback' "
                                    "WHEN 4 THEN 'block with unmeasured content' ELSE 'unreadable' END, COUNT(*) "
                                    "FROM ents WHERE parsed IN (0, 3, 4) GROUP BY parsed").fetchall())
    by_parse = dict(ix.db.execute("SELECT CASE parsed WHEN 2 THEN 'streamed' WHEN 1 THEN 'ezdxf (record <= cap)' ELSE 'unmeasured' END, "
                                  "COUNT(*) FROM ents GROUP BY parsed").fetchall())
    return {"file_mb": round(ix.size / 2 ** 20, 1), "file_bytes": ix.size, "entities": ix.count,
            "paper_space_entities_not_indexed": ix.paperspace,
            "sections_mb": {k: round(v / 2 ** 20, 2) for k, v in ix.sections.items()}, "parse_failures": ix.parse_failures,
            "unmeasured": unmeasured, "measured_by": by_parse, "blocks": len(ix.blocks),
            "largest_entity_mb": round(getattr(ix, "max_entity_bytes", 0) / 2 ** 20, 2),
            "largest_entities": [{"handle": h, "type": t, "mb": round(b / 2 ** 20, 2), "vertices": v} for b, h, t, v in ix.largest[:10]],
            "scan_s": ix.timing.get("scan_s"), "blocks_s": ix.timing.get("blocks_s"),
            "scan_mb_per_s": round(ix.size / 2 ** 20 / ix.timing["scan_s"], 1) if ix.timing.get("scan_s") else None,
            "types": dict(sorted(ix.audit["entity_types"].items(), key=lambda kv: -kv[1])[:15]) if getattr(ix, "audit", None) else {}}


def _audit(ix):
    rows = ix.db.execute("SELECT type, layer, COUNT(*) FROM ents GROUP BY type, layer").fetchall()
    types = collections.Counter()
    for t, l, n in rows:
        types[t] += n
    layers = list(ix.layers)
    blocks = sum(1 for k in ix.blocks if not k.startswith("*"))
    nested = sum(B["inserts"] for k, B in ix.blocks.items() if not (k.startswith("*MODEL_SPACE") or k.startswith("*PAPER_SPACE")))
    bulge = ix.db.execute("SELECT COUNT(*) FROM ents WHERE bulge = 1").fetchone()[0] > 0
    tcol = ix.db.execute("SELECT COUNT(*) FROM ents WHERE tcol = 1").fetchone()[0] > 0
    return {"file": os.path.basename(ix.path), "sha256": ix.sha256, "dxf_version": getattr(ix, "version", ""),
            "insunits": None, "entities": ix.count, "entity_types": dict(types),
            "by_type_layer": {f"{t} | {l}": n for t, l, n in sorted(rows)}, "layers": layers,
            "frozen_or_off_layers": [l["name"] for l in layers if l["frozen"] or not l["on"]], "blocks": blocks,
            "nested_inserts_in_blocks": nested, "proxy_entities": types.get("ACAD_PROXY_ENTITY", 0),
            "bulge_present": bulge, "true_colour_present": tcol, "mode": "batched",
            "paper_space_entities_not_converted": ix.paperspace, "sections_mb": {k: round(v / 2 ** 20, 2) for k, v in ix.sections.items()}}


# ------------------------------------------------------------------ stage-by-stage probe of a large drawing
def probe(dxf, out_dir, until="plan", params=None, mapping=None, rules=None, log=print, cancel=None):
    """Run batched mode up to one stage (index | global | plan | passA) and write PROBE_REPORT.md and probe.json:
    time and memory per stage, file sections, entity types, plates and their source size, the batch plan and the
    memory a batch is likely to need. Nothing is published; temporary files are removed (also on Ctrl+C)."""
    from .memory import fmt, peak_mb
    from .params import DEFAULT
    from .pipeline import load_mapping, load_rules
    from .params import effective
    params = effective(params or DEFAULT, True)
    rules = rules if isinstance(rules, dict) else load_rules(rules)
    mapping = mapping if isinstance(mapping, (dict, type(None))) else load_mapping(mapping)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    work = out / f"probe_work_{time.strftime('%Y%m%d-%H%M%S')}"
    t0 = time.monotonic()
    status, err, res = "completed", None, {"probe": {}, "stages": []}
    last = {"line": None}
    user_log = log

    def log(msg):                                            # keep the last progress line for an interrupted run
        if "indexing:" in str(msg) or str(msg).startswith(("Batched — ", "   batch ")):
            last["line"] = str(msg).strip()
        user_log(msg)

    stg = Stages(log)
    try:
        res = run_batched(dxf, out / "unused", mapping, rules, params, log, False, {"name": ""}, cancel=cancel, work=work, until=until,
                          stages=stg)
    except BaseException as exc:                             # Ctrl+C, cancel, error: report what was measured
        status = "cancelled" if type(exc).__name__ in ("KeyboardInterrupt", "CancelledError", "Cancelled") else "failed"
        err = f"{type(exc).__name__}: {exc}"
        if status == "failed" and not isinstance(exc, Exception):
            raise
    finally:
        remove_tree(work)
    pr, st = res.get("probe", {}), stg.rows
    plan = pr.get("plan", {})
    est = []
    for b in plan.get("batches", []):
        est.append({"batch": b["id"], "source_mb": b["source_mb"], "rough_peak_gb": round((b["source_mb"] * 31 + 400) / 1024, 1)})
    from .memory import private_kind
    rep = {"file": os.path.basename(str(dxf)), "until": until, "status": status, "error": err, "last_progress": last["line"] if status != "completed" else None,
           "seconds": round(time.monotonic() - t0, 1), "engine": ENGINE_VERSION,
           "process_peak_mb": _r(peak_mb()), "private_memory": private_kind(), "stages": st, **pr, "rough_batch_memory": est,
           "rough_note": ("ROUGH GUIDE ONLY, not a limit: about 31 MB of RAM per MB of batch source + 0.4 GB, the average of synthetic and "
                          "real plans in pass B. It varies with the entity mix (a POLYLINE costs ~1 KB per VERTEX in ezdxf); measure with "
                          "--until passA and a full run")}
    (out / "probe.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")

    def facts(r):
        f = r.get("facts") or {}
        return "; ".join(f"{k}: {v}" for k, v in f.items()) or "—"
    L = [f"# Batched-mode probe — {rep['file']}\n", f"Engine {ENGINE_VERSION}. Requested stage: **{until}** — status **{status}**" + (f" ({err})" if err else "")
         + f", {rep['seconds']} s, process peak {fmt(rep['process_peak_mb'])}.\n"]
    if rep["last_progress"]:
        L.append(f"Last progress before it stopped: `{rep['last_progress']}`\n")
    L += ["## Stages\n", f"Private memory = {private_kind()}.\n",
          "| Stage | Seconds | RSS before | RSS after | Stage peak | Process peak | Private after | Private stage peak | Processed |",
          "|---|---|---|---|---|---|---|---|---|"]
    L += [f'| {r["stage"]} | {r["seconds"]} | {fmt(r["rss_before_mb"])} | {fmt(r["rss_after_mb"])} | {fmt(r["stage_peak_mb"])} | '
          f'{fmt(r["process_peak_mb"])} | {fmt(r.get("private_after_mb"))} | {fmt(r.get("stage_private_peak_mb"))} | {facts(r)} |' for r in st]
    if pr.get("index"):
        fx = pr["index"]
        L += ["\n## File\n", f'{fx["file_mb"]} MB, {fx["entities"]} model-space entities ({fx["paper_space_entities_not_indexed"]} paper-space not converted), '
              f'scan {fx["scan_s"]} s ({fx["scan_mb_per_s"]} MB/s), block extents {fx["blocks_s"]} s, {fx.get("blocks", 0)} block definitions.\n',
              "Sections (MB): " + ", ".join(f"{k} {v}" for k, v in fx["sections_mb"].items()) + "\n",
              "Most frequent types: " + ", ".join(f"{k} {v}" for k, v in fx["types"].items()) + "\n",
              "How boxes were measured: " + ", ".join(f"{k} {v}" for k, v in fx.get("measured_by", {}).items())
              + ("; unmeasured (no box → sent to every batch): " + ", ".join(f"{k} {v}" for k, v in fx["unmeasured"].items()) if fx.get("unmeasured") else "") + "\n",
              "\nLargest entities (memory while indexing does not depend on these):\n",
              "| Handle | Type | MB | Vertices |", "|---|---|---|---|"]
        L += [f'| {e["handle"]} | {e["type"]} | {e["mb"]} | {e["vertices"] if e["vertices"] is not None else "—"} |' for e in fx.get("largest_entities", [])]
    if pr.get("global"):
        g = pr["global"]
        L += ["\n## Global analysis\n", f'Skeleton: {g.get("skeleton_entities")} entities, {g.get("skeleton_mb")} MB of source, file '
              f'{g.get("skeleton_file_mb")} MB; {g.get("skeleton_compact_polylines")} POLYLINEs read in compact form (largest '
              f'{g.get("skeleton_compact_max_vertices")} vertices); meshes left out: {g.get("skeleton_meshes_left_out")}.\n',
              f'Why only these: {g.get("skeleton_reason")}.\n',
              "\n## Plates\n", f'Reference: {g["reference"]}; lease: {g["lease_method"]}; fit: {g["fit"]}\n']
        comp = plan.get("plate_composition", {})
        L += ["| Plate | No. | Kind | Source MB meeting its frame | Entities | Largest entity | MB by type |", "|---|---|---|---|---|---|---|"]
        for k, v in g["plates"].items():
            c = comp.get(k) or {}
            big = c.get("largest")
            L.append(f'| {v["title"]} | {v["plate_no"]} | {v["kind"]} | {plan.get("plate_source_mb", {}).get(k, "—")} | '
                     f'{plan.get("plate_entities", {}).get(k, "—")} | '
                     + (f'{big["type"]} {big["handle"]}, {big["mb"]} MB' + (f', {big["vertices"]} vertices' if big.get("vertices") else "") if big else "—")
                     + " | " + (", ".join(f"{t} {mb}" for t, mb in c.get("mb_by_type", {}).items()) or "—") + " |")
        if g.get("skipped"):
            L += ["\nNot converted: " + "; ".join(g["skipped"].values()) + "\n"]
    if plan:
        L += ["\n## Batch plan\n", "| Batch | Plates | Source MB | Over the limit | Rough guide to peak memory |", "|---|---|---|---|---|"]
        L += [f'| {b["id"]} | {", ".join(b["plates"])} | {b["source_mb"]} | {"yes" if b["over_budget"] else "no"} | '
              f'~{next(e["rough_peak_gb"] for e in est if e["batch"] == b["id"])} GB |' for b in plan["batches"]]
        alone = [b for b in plan["batches"] if b["over_budget"] and len(b["plates"]) == 1]
        L += [f"\n{rep['rough_note']}.\n"]
        if alone:
            L += [f"\n**{len(alone)} plate(s) exceed the batch size on their own** ({', '.join(b['plates'][0] for b in alone)}): a plate is still "
                  "converted whole (splitting one plate into pieces is not implemented yet), so its batch reads all of its source.\n"]
    (out / "PROBE_REPORT.md").write_text("\n".join(L), encoding="utf-8")
    return rep
