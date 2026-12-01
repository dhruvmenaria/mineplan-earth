"""Per-plate context store for bounded within-plate processing (see docs/WITHIN_PLATE_INVENTORY.md).

The resolution cascade in classify.py is order-dependent and transitive, so it cannot be split into tiles. It can
run over *compact records* while the geometry stays on disk. This module is that store:

* items: one compact record per entity (handle, type, layer, colours, …) in memory, in handle order (`seq`).
  Shape, extracted geometry and hatch polygon are on disk (SQLite), loaded on demand through a byte-bounded cache.
* texts: position records, in handle order.
* an R-tree on item boxes and text positions (SQLite stores R-tree boxes as 32-bit floats rounded outwards, so a
  stored box only ever grows: the prefilter stays a superset). Every spatial question the cascade asks ("within d", "nearest within
  d", "contained in", "first text in handle order within d") is answered by an R-tree prefilter on the box expanded
  by d, then the exact shapely test on the real geometry. For these predicates, the prefilter cannot drop a true
  answer, so the result and tie-breaks are identical to the brute-force loops over the whole plate.

Ordering is (hkey(handle), insertion order) — the same as Python's stable `sorted(..., key=hkey)` over the same
insertion order. Batched mode requires unique handles, so insertion order only matters for invalid handles.

Geometry is serialised with WKB (doubles stored exactly, so distances are bit-identical) and pickle for the
extracted geometry lists. The store file is written and read by the same job only: it is never loaded from
elsewhere.
"""
from __future__ import annotations

import collections
import os
import pickle
import sqlite3

from shapely import wkb
from shapely.prepared import prep

from .util import hkey

INF = float("inf")


class PlateStore:
    def __init__(self, path, cache_bytes=64 * 2 ** 20):
        self.path = str(path)
        if os.path.exists(self.path):
            raise FileExistsError(f"plate store already exists: {self.path}")
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA journal_mode=OFF")
        self.db.execute("PRAGMA synchronous=OFF")
        self.db.execute("CREATE TABLE geom (ins INTEGER PRIMARY KEY, shape BLOB, geoms BLOB, hpoly BLOB)")
        self.db.execute("CREATE VIRTUAL TABLE item_r USING rtree(seq, x0, x1, y0, y1)")
        self.db.execute("CREATE VIRTUAL TABLE text_r USING rtree(seq, x0, x1, y0, y1)")
        self._items = []           # compact records, insertion order until freeze()
        self._texts = []
        self._ins_of_seq = None    # seq -> insertion id (geometry row)
        self.frozen = False
        self.cache_bytes = cache_bytes
        self._cache = collections.OrderedDict()   # (kind, seq) -> (object, nbytes)
        self._cached = 0
        self.stats = collections.Counter()

    # ------------------------------------------------------------------ building
    def add_item(self, rec, shape, geoms=None, hpoly=None):
        """rec: compact attributes (must hold "h"). shape: shapely geometry (may be empty / None)."""
        if self.frozen:
            raise RuntimeError("store is frozen")
        ins = len(self._items)
        r = dict(rec)
        if shape is not None and not shape.is_empty:
            b = shape.bounds
            r["box"] = b
            r["length"] = shape.length
        else:
            r["box"] = None
            r["length"] = 0.0
        self._items.append(r)
        self.db.execute("INSERT INTO geom VALUES (?,?,?,?)",
                        (ins, wkb.dumps(shape) if shape is not None else None,
                         pickle.dumps(geoms, protocol=pickle.HIGHEST_PROTOCOL) if geoms is not None else None,
                         wkb.dumps(hpoly) if hpoly is not None else None))
        return ins

    def add_text(self, rec):
        """rec must hold "h" and "pos" = (x, y)."""
        if self.frozen:
            raise RuntimeError("store is frozen")
        self._texts.append(dict(rec))

    def freeze(self):
        """Fix handle order (seq) and build the R-trees. Records are read-only afterwards except feature state."""
        order = sorted(range(len(self._items)), key=lambda i: hkey(self._items[i]["h"]))
        self._items = [self._items[i] for i in order]
        self._ins_of_seq = order
        rows = []
        for seq, r in enumerate(self._items):
            r["seq"] = seq
            if r["box"] is not None:
                x0, y0, x1, y1 = r["box"]
                rows.append((seq, x0, x1, y0, y1))
        self.db.executemany("INSERT INTO item_r VALUES (?,?,?,?,?)", rows)
        self._texts.sort(key=lambda t: hkey(t["h"]))
        rows = []
        for seq, t in enumerate(self._texts):
            t["seq"] = seq
            x, y = t["pos"]
            rows.append((seq, x, x, y, y))
        self.db.executemany("INSERT INTO text_r VALUES (?,?,?,?,?)", rows)
        self.db.commit()
        self.frozen = True
        return self

    def close(self):
        if self.db is not None:
            self.db.close()
        self.db = None
        self._cache.clear()
        self._cached = 0

    # ------------------------------------------------------------------ records
    @property
    def items(self):
        return self._items

    @property
    def texts(self):
        return self._texts

    # ------------------------------------------------------------------ geometry on demand
    def _load(self, kind, seq):
        key = (kind, seq)
        hit = self._cache.get(key)
        if hit is not None:
            self._cache.move_to_end(key)
            self.stats["cache_hits"] += 1
            return hit[0]
        self.stats["loads"] += 1
        col = {"shape": "shape", "geoms": "geoms", "hpoly": "hpoly"}[kind]
        blob = self.db.execute(f"SELECT {col} FROM geom WHERE ins = ?", (self._ins_of_seq[seq],)).fetchone()[0]
        if blob is None:
            obj = None
        elif kind == "geoms":
            obj = pickle.loads(blob)
        else:
            obj = wkb.loads(blob)
        n = len(blob) if blob is not None else 0
        if n <= self.cache_bytes:
            self._cache[key] = (obj, n)
            self._cached += n
            while self._cached > self.cache_bytes:
                _, (_, m) = self._cache.popitem(last=False)
                self._cached -= m
                self.stats["evictions"] += 1
        self.stats["peak_cached_bytes"] = max(self.stats["peak_cached_bytes"], self._cached)
        return obj

    def shape(self, seq):
        return self._load("shape", seq)

    def geoms(self, seq):
        return self._load("geoms", seq)

    def hpoly(self, seq):
        return self._load("hpoly", seq)

    # ------------------------------------------------------------------ spatial queries
    def _box_query(self, table, bounds, d):
        x0, y0, x1, y1 = bounds
        return sorted(r[0] for r in self.db.execute(
            f"SELECT seq FROM {table} WHERE x1 >= ? AND x0 <= ? AND y1 >= ? AND y0 <= ?", (x0 - d, x1 + d, y0 - d, y1 + d)))

    def item_candidates(self, bounds, d=0.0):
        """Item seqs (handle order) whose box meets `bounds` expanded by d. A superset of every item within d."""
        return self._box_query("item_r", bounds, d)

    def within(self, geom, d, strict=False, pred=None, of="shape"):
        """[(distance, seq)] in handle order for items with distance(geom) <= d (or < d when strict).
        pred(record) filters before geometry is loaded. of = "shape" | "hpoly"."""
        out = []
        load = self.shape if of == "shape" else self.hpoly
        for seq in self.item_candidates(geom.bounds, d):
            r = self._items[seq]
            if pred is not None and not pred(r):
                continue
            g = load(seq)
            if g is None or g.is_empty:
                continue
            dd = g.distance(geom)
            if dd < d or (not strict and dd == d):
                out.append((dd, seq))
        return out

    def nearest(self, geom, d, strict=False, pred=None, of="shape"):
        """(distance, seq) with the least (distance, handle order) within d, or None. This is both the
        `min(..., key=(distance, hkey))` rule and the 'strict < keeps the first in handle order' rule."""
        hits = self.within(geom, d, strict, pred, of)
        return min(hits) if hits else None

    def contained_in(self, poly, pred=None):
        """Item seqs (handle order) whose shape lies inside poly (poly.contains(shape))."""
        prepared = prep(poly)
        out = []
        for seq in self.item_candidates(poly.bounds, 0.0):
            r = self._items[seq]
            if pred is not None and not pred(r):
                continue
            g = self.shape(seq)
            if g is not None and not g.is_empty and prepared.contains(g):
                out.append(seq)
        return out

    def texts_within(self, geom, d, strict=True, pred=None):
        """[(distance, text seq)] in text handle order with distance(geom, text position) < d (<= when not strict)."""
        from shapely.geometry import Point
        x0, y0, x1, y1 = geom.bounds
        out = []
        for seq in self._box_query("text_r", (x0, y0, x1, y1), d):
            t = self._texts[seq]
            if pred is not None and not pred(t):
                continue
            dd = geom.distance(Point(t["pos"]))
            if dd < d or (not strict and dd == d):
                out.append((dd, seq))
        return out

    def texts_in(self, poly, pred=None):
        """Text seqs (handle order) whose position lies inside poly."""
        from shapely.geometry import Point
        out = []
        for seq in self._box_query("text_r", poly.bounds, 0.0):
            t = self._texts[seq]
            if (pred is None or pred(t)) and poly.contains(Point(t["pos"])):
                out.append(seq)
        return out

    def pairs_within(self, seqs, d):
        """Pairs (i, j), i < j in handle order, of the given items with distance < d (features.pit_groups)."""
        want = set(seqs)
        out = []
        for i in sorted(want):
            gi = self.shape(i)
            if gi is None or gi.is_empty:
                continue
            for dd, j in self.within(gi, d, strict=True, pred=lambda r: r["seq"] in want and r["seq"] > i):
                out.append((i, j))
        return out
