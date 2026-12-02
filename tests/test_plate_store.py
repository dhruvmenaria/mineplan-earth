"""PlateStore answers every spatial question of the resolution cascade exactly like the brute-force loops it
replaces (docs/WITHIN_PLATE_INVENTORY.md): same hits, same order, same tie-breaks, with geometry on disk."""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest
from shapely.geometry import LineString, Point, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ibm_engine.plate_store import PlateStore  # noqa: E402
from ibm_engine.util import hkey  # noqa: E402

X0, Y0 = 512_345.0, 2_712_345.0           # UTM-sized coordinates: float32 R-tree rounding must not lose hits


def _random_items(rnd, n):
    out = []
    handles = rnd.sample(range(0x20, 0x20 + 20 * n), n)
    for h in handles:
        kind = rnd.choice(["line", "ring", "point"])
        cx, cy = X0 + rnd.uniform(0, 2000), Y0 + rnd.uniform(0, 2000)
        if kind == "point":
            g = Point(cx, cy)
            geoms = [("point", [(cx, cy)])]
        elif kind == "line":
            pts = [(cx + rnd.uniform(-60, 60), cy + rnd.uniform(-60, 60)) for _ in range(rnd.randint(2, 30))]
            g = LineString(pts)
            geoms = [("line", pts)]
        else:
            r = rnd.uniform(1, 80)
            pts = [(cx + r * rnd.uniform(0.5, 1), cy), (cx, cy + r), (cx - r, cy), (cx, cy - r * rnd.uniform(0.5, 1)), (cx + r * rnd.uniform(0.5, 1), cy)]
            g = LineString(pts)
            geoms = [("ring", pts)]
        out.append(({"h": format(h, "X"), "aci": rnd.choice([1, 3, 7]), "t": kind}, g, geoms))
    return out


@pytest.fixture
def built(tmp_path):
    rnd = random.Random(20261201)
    items = _random_items(rnd, 400)
    texts = [{"h": format(0x9000 + i, "X"), "pos": (X0 + rnd.uniform(0, 2000), Y0 + rnd.uniform(0, 2000)), "aci": rnd.choice([1, 7])}
             for i in rnd.sample(range(3000), 300)]
    S = PlateStore(tmp_path / "plate.sqlite", cache_bytes=8 * 1024)     # tiny cache: forces reloads from disk
    for rec, g, geoms in items:
        S.add_item(dict(rec), g, geoms, hpoly=Polygon(geoms[0][1]) if rec["t"] == "ring" else None)
    for t in texts:
        S.add_text(t)
    S.freeze()
    brute = sorted(items, key=lambda x: hkey(x[0]["h"]))
    yield S, brute, sorted(texts, key=lambda t: hkey(t["h"])), rnd
    S.close()


def test_handle_order_and_roundtrip(built):
    S, brute, texts, _ = built
    assert [r["h"] for r in S.items] == [x[0]["h"] for x in brute]
    assert [t["h"] for t in S.texts] == [t["h"] for t in texts]
    for seq, (rec, g, geoms) in enumerate(brute):
        assert S.shape(seq).equals_exact(g, 0.0)
        assert S.geoms(seq) == geoms
        assert S.items[seq]["_box"] == g.bounds
    assert S.stats["evictions"] > 0 and S.stats["peak_cached_bytes"] <= 8 * 1024


@pytest.mark.parametrize("strict", [False, True])
def test_within_and_nearest_match_brute_force(built, strict):
    S, brute, _, rnd = built
    for _ in range(150):
        q = Point(X0 + rnd.uniform(-50, 2050), Y0 + rnd.uniform(-50, 2050)).buffer(rnd.choice([0, 0, 3]))
        d = rnd.choice([0.0, 0.5, 2.0, 15.0, 120.0])
        pred = (lambda r: r["aci"] == 7) if rnd.random() < 0.5 else None
        exp = [(g.distance(q), i) for i, (rec, g, _) in enumerate(brute)
               if (pred is None or pred(rec)) and (g.distance(q) < d or (not strict and g.distance(q) == d))]
        assert S.within(q, d, strict=strict, pred=pred) == exp
        # min (distance, hkey) == "strict < keeps the first in handle order" loop
        best = None
        for i, (rec, g, _) in enumerate(brute):
            if pred is not None and not pred(rec):
                continue
            dd = g.distance(q)
            if (dd < d or (not strict and dd == d)) and (best is None or dd < best[0]):
                best = (dd, i)
        assert S.nearest(q, d, strict=strict, pred=pred) == best


def test_exact_threshold_ties(tmp_path):
    """Hits exactly at distance d: kept with <=, dropped with <; equal distances resolved by handle order."""
    S = PlateStore(tmp_path / "t.sqlite")
    S.add_item({"h": "2B"}, LineString([(X0 + 10, Y0), (X0 + 10, Y0 + 5)]))
    S.add_item({"h": "1A"}, LineString([(X0 - 10, Y0), (X0 - 10, Y0 + 5)]))
    S.add_item({"h": "3C"}, Point(X0, Y0 + 10))
    S.freeze()
    q = Point(X0, Y0)
    assert [s for _, s in S.within(q, 10.0)] == [0, 1, 2]
    assert S.within(q, 10.0, strict=True) == []
    assert S.nearest(q, 10.0) == (10.0, 0) and S.items[0]["h"] == "1A"
    S.close()


def test_containment_and_texts_match_brute_force(built):
    S, brute, texts, rnd = built
    for _ in range(60):
        cx, cy = X0 + rnd.uniform(0, 2000), Y0 + rnd.uniform(0, 2000)
        poly = Point(cx, cy).buffer(rnd.uniform(5, 300))
        assert S.contained_in(poly) == [i for i, (_, g, _) in enumerate(brute) if poly.contains(g)]
        assert S.texts_in(poly) == [i for i, t in enumerate(texts) if poly.contains(Point(t["pos"]))]
        d = rnd.choice([3.0, 12.0, 40.0])
        geom = brute[rnd.randrange(len(brute))][1]
        assert S.texts_within(geom, d) == [(geom.distance(Point(t["pos"])), i) for i, t in enumerate(texts)
                                           if geom.distance(Point(t["pos"])) < d]


def test_pairs_within_matches_all_pairs(built):
    S, brute, _, rnd = built
    seqs = sorted(rnd.sample(range(len(brute)), 120))
    exp = [(i, j) for a, i in enumerate(seqs) for j in seqs[a + 1:] if brute[i][1].distance(brute[j][1]) < 25.0]
    assert sorted(S.pairs_within(seqs, 25.0)) == exp


def test_hpoly_queries(built):
    S, brute, _, rnd = built
    rings = [i for i, (rec, _, _) in enumerate(brute) if rec["t"] == "ring"]
    q = Point(X0 + 1000, Y0 + 1000)
    exp = [(Polygon(brute[i][2][0][1]).distance(q), i) for i in rings if Polygon(brute[i][2][0][1]).distance(q) <= 300]
    assert S.within(q, 300, of="hpoly", pred=lambda r: r["t"] == "ring") == exp


def test_store_is_new_and_frozen(tmp_path):
    p = tmp_path / "x.sqlite"
    S = PlateStore(p)
    S.freeze()
    with pytest.raises(RuntimeError):
        S.add_item({"h": "1"}, Point(0, 0))
    S.close()
    with pytest.raises(FileExistsError):
        PlateStore(p)


def test_shared_cache_bounds_all_stores(tmp_path):
    """A batch's plates share one geometry budget (estimated memory, not serialised bytes); closing a store
    releases its entries."""
    from ibm_engine.plate_store import COST, GeometryCache
    rnd = random.Random(3)
    cache = GeometryCache(64 * 1024)
    stores = []
    for k in range(3):
        S = PlateStore(tmp_path / f"p{k}.sqlite", cache=cache)
        for rec, g, geoms in _random_items(rnd, 150):
            S.add_item(dict(rec), g, geoms)
        S.freeze()
        stores.append(S)
    for S in stores:
        for seq in range(len(S.items)):
            S.shape(seq)
            S.geoms(seq)
            assert cache.cached <= cache.max_bytes
    assert cache.peak <= cache.max_bytes and sum(S.stats["evictions"] for S in stores) > 0
    assert COST["geoms"] > COST["shape"] >= 1
    before = cache.cached
    stores[2].close()
    assert cache.cached < before and not any(k[0] == stores[2]._uid for k in cache._d)
    for S in stores[:2]:
        S.close()
    assert cache.cached == 0
