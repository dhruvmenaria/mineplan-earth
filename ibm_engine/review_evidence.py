"""Review evidence for unknown signatures, made where the drawing is already classified (the pre-flight).

A row of new_signatures.json says only "this type, layer, colour and line type was not explained". A reviewer without
AutoCAD cannot decide from that. For every row this module records what the classified drawing already knows, and
draws bounded pictures of a few examples:

* how many objects the row is and on which plates, and its VARIANTS: groups of its objects that differ in plate kind,
  shape (closed outline, open line, point, hatched area, symbol) or in the index meanings that fit them. Several
  variants are reported as a possible ambiguity: a shared style does not mean a shared meaning;
* up to MAX_EXAMPLES representative objects, chosen deterministically to cover different variants and plates, each
  with its plate and plate kind, shape, length / area, the reason it stayed unresolved, the index meanings that fit
  it (if any), the texts written next to it and its handle;
* the index entries of the row's plates that share its colour or its line type (listed, never chosen);
* pictures: a zoomed window around each example (the example red, same-style objects orange, other drawn objects
  grey, the lease boundary black, nearby texts) and an overview of each of up to MAX_OVERVIEWS plates with every
  object of the row marked.

Bounds. Nothing here reads the drawing again. Single-pass checks use the items already in memory; batched checks use
the plate stores (R-tree box query, geometry loaded through the bounded geometry cache). An example window draws at
most MAX_CONTEXT objects (thinned evenly in handle order beyond that, and said on the picture) and at most
MAX_PICTURE_VERTICES vertices, each object at most MAX_OBJECT_VERTICES (sampled endpoints and paths; said on the
picture, recorded in the example's "drawing" statistics); an overview marks at
most MAX_MARKERS objects from their stored boxes (no geometry is loaded for it). Pictures are made for the first
MAX_ROWS_WITH_PICTURES rows (most objects first). A picture that cannot be drawn is reported with its reason; the
facts stay. Geometry, classification and coordinates are only read, never changed.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .util import hkey

SIG_FIELDS = ("type", "layer", "aci", "true_color", "lt_class", "pattern", "block")
MAX_EXAMPLES = 3
MAX_OVERVIEWS = 2
MAX_CONTEXT = 2500
MAX_MARKERS = 3000
MAX_ROWS_WITH_PICTURES = 40
MAX_OBJECT_VERTICES = 20_000   # hard total across all paths of one object; sampled for drawing only
MAX_PICTURE_VERTICES = 200_000  # one review picture: objects that no longer fit are not drawn (and said)
CONTEXT_M = 25.0               # least margin around an example, metres
NEAR_TEXTS = 8
FOLDER = "review_evidence"
FILE = "review_evidence.json"
SCHEMA = "mineplan-review-evidence/3"   # /2 added "provenance"; /3: labels given once and kept by the merge. A job
                                        # reuses only /3 evidence: older batched evidence could carry mismatched labels
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_EXAMPLES_TOTAL = 9         # one style over all batches of a large drawing (each batch picks up to MAX_EXAMPLES)
MAX_OVERVIEWS_TOTAL = 4        # likewise for plate overviews


def label(n):
    """The n-th example label of a row: A, B, C … Labels are given once, when an example is chosen, and are the ones
    drawn on its picture, written in the metadata and drawn beside its box on plate overviews."""
    return LETTERS[n] if n < len(LETTERS) else f"Z{n - len(LETTERS) + 2}"


def sig_id(key):
    return hashlib.sha1(json.dumps(list(key), default=str).encode("utf-8")).hexdigest()[:12]


def key_of_row(row):
    return tuple(row.get(f) for f in SIG_FIELDS)


# ---------------------------------------------------------------------------------------------- drawing helper
def vertex_count(it, children=False):
    """Vertices plot_item would draw for an item (all its lines, rings, hatch boundaries and points)."""
    n = sum(len(r) for k, g in it["geoms"] for r in (g["rings"] if k == "hatch" else [g]))
    if children:
        n += sum(len(ch.get("pts") or []) for ch in it.get("children") or [] if ch.get("kind") != "text")
    return n


def _limited_paths(paths, budget):
    """Fit all paths into a hard vertex budget without joining disconnected lines. Keep endpoints of retained
    lines; if even endpoints do not fit, retain evenly spaced paths. Only drawing copies are sampled."""
    if sum(len(r) for r in paths) <= budget:
        return paths
    if budget <= 0:
        return []
    if sum(min(2, len(r)) for r in paths) > budget:
        count = min(len(paths), max(1, budget // 2))
        paths = [paths[i * len(paths) // count] for i in range(count)]
    minima = [min(2, len(r)) for r in paths]
    if sum(minima) > budget:
        return []
    room = [len(r) - m for r, m in zip(paths, minima)]
    total = sum(room)
    remaining = budget - sum(minima)
    quotas = [m + min(n, remaining * n // total if total else 0) for m, n in zip(minima, room)]
    left = budget - sum(quotas)
    for i, r in enumerate(paths):
        if not left:
            break
        add = min(left, len(r) - quotas[i])
        quotas[i] += add
        left -= add
    return [r if q >= len(r) else [r[i * (len(r) - 1) // (q - 1)] for i in range(q)]
            for r, q in zip(paths, quotas)]


def plot_item(ax, it, color, lw, zorder, points=True, children=False, max_vertices=None):
    """Draw one classifier item's extracted geometry: lines and rings, hatch boundaries, and (points=True) single
    points. pipeline._signature_preview draws with it too. children=True also draws the line work of a block
    insert's children, so a symbol is visible. max_vertices (review pictures only): an item with more vertices is
    drawn within a shared budget across all paths; None (the export's preview) draws every vertex, as before.
    -> (vertices drawn, simplified)."""
    paths = [r for k, g in it["geoms"] for r in (g["rings"] if k == "hatch" else [g])
             if len(r) >= 2 or (len(r) == 1 and points)]
    if children:
        paths += [ch["pts"] for ch in it.get("children") or []
                  if ch.get("kind") != "text" and len(ch.get("pts") or []) >= 2]
    original = sum(len(r) for r in paths)
    if max_vertices is not None:
        paths = _limited_paths(paths, max(0, int(max_vertices)))
    drawn = 0
    for r in paths:
        if len(r) >= 2:
            xs, ys = zip(*r)
            ax.plot(xs, ys, color=color, lw=lw, zorder=zorder)
        else:
            ax.plot(*r[0], "o", color=color, zorder=zorder)
        drawn += len(r)
    return drawn, drawn < original


# ---------------------------------------------------------------------------------------------- facts
def _box(it):
    b = dict.get(it, "_box", None)
    if b is not None:
        return b
    s = dict.get(it, "shape", None)
    if s is None or s.is_empty:
        return None
    return s.bounds


def _shape_kind(it):
    if it["t"] == "HATCH":
        return "hatched area"
    if it["t"] == "INSERT":
        return "symbol (block)"
    if dict.get(it, "closed", False):
        return "closed outline"
    kinds = {k for k, _ in it["geoms"]}
    if kinds and kinds <= {"point"}:
        return "point"
    if "ring" in kinds:
        return "closed outline"
    return "open line"


def _measures(D, it, kind):
    """(length m, area m²) of an item from its geometry; area only for closed outlines and hatched areas."""
    u = D.unit_to_m
    length = area = None
    try:
        if kind == "hatched area":
            hp = it.get("hpoly")
            if hp is not None:
                area = hp.area * u * u
        else:
            s = it.get("shape")
            if s is not None and not s.is_empty:
                length = s.length * u
            if kind == "closed outline":
                from shapely.geometry import Polygon
                ring = next((g for k, g in it["geoms"] if k in ("ring", "line") and len(g) >= 3), None)
                if ring is not None:
                    area = abs(Polygon(ring).area) * u * u
    except Exception:                                  # a measure is a fact for the reviewer, never a reason to fail
        pass
    return (round(length, 2) if length is not None else None), (round(area, 2) if area is not None else None)


def _meanings(C, pk, it):
    out = []
    for c in it.get("cands") or []:
        label, own = C.fname(pk, c)
        out.append(f"{label}" + ("" if own else " (from another plate's index)"))
    return out


def _plate(D, pk):
    p = D.plates[pk]
    return {"plate": p["plate_no"] or pk, "title": p["title"], "kind": p["kind"]}


def _near_texts(D, pk, bounds, centre):
    x0, y0, x1, y1 = bounds
    found = []
    for t in D.plates[pk].get("raw_text") or []:
        try:
            x, y = D.tpos(t)
        except Exception:
            continue
        if x0 <= x <= x1 and y0 <= y <= y1:
            s = " ".join(str(D.tstr(t)).split())
            if s:
                found.append((math.dist((x, y), centre), t.dxf.handle, s[:60], (x, y)))
    found.sort()
    return found[:NEAR_TEXTS]


def _index_alike(D, plates, row):
    """Index entries of these plates whose swatch shares the row's colour, or its line type and family."""
    same_colour, same_lt = [], []
    for pk in plates:
        for r in D.plates[pk].get("legend_rows") or []:
            for sw in r.get("swatch") or []:
                if row.get("aci") is not None and sw.get("aci") == row.get("aci"):
                    same_colour.append(r["label"])
                    break
                if sw.get("lt_class") == row.get("lt_class") and sw.get("type") == row.get("type"):
                    same_lt.append(r["label"])
                    break
    dedup = lambda xs: list(dict.fromkeys(xs))[:12]  # noqa: E731
    return dedup(same_colour), dedup(same_lt)


# ---------------------------------------------------------------------------------------------- items of a plate
class _PlateItems:
    """Handle → item and window queries for one plate, from the plate store when there is one (R-tree on stored
    boxes, geometry through the bounded cache), else from the items in memory."""

    def __init__(self, C, pk):
        self.S = C.stores.get(pk) if getattr(C, "stores", None) else None
        self.items = self.S.items if self.S is not None else C.items.get(pk, [])
        self.by_h = {it["h"]: it for it in self.items}

    def window(self, bounds):
        if self.S is not None:
            return [self.S.items[s] for s in self.S.item_candidates(bounds)]
        x0, y0, x1, y1 = bounds
        out = []
        for it in self.items:
            b = _box(it)
            if b is not None and b[2] >= x0 and b[0] <= x1 and b[3] >= y0 and b[1] <= y1:
                out.append(it)
        return out


def _thin(items, cap):
    if cap <= 0:
        return [], bool(items)
    if len(items) <= cap:
        return items, False
    step = len(items) / cap
    return [items[int(i * step)] for i in range(cap)], True


# ---------------------------------------------------------------------------------------------- evidence
def build(D, C, keys, folder, pictures=True, cancel=None, log=None, shared=None):
    """{signature key: evidence} for the unknown signatures `keys` of classified drawing D / classifier C; pictures go
    to folder/FOLDER. cancel() is called between pictures.

    shared: {sig_id: {"examples": n, "overviews": n}} carried from batch to batch of one check (batched mode), so a
    style's example labels continue (A, B, C in batch 1, D, E … in a later batch) and the totals stay within
    MAX_EXAMPLES_TOTAL / MAX_OVERVIEWS_TOTAL. Nothing is relabelled or dropped afterwards (merge), so a picture,
    its metadata and the boxes on plate overviews always carry the same label. None: one batch (single pass)."""
    folder = Path(folder)
    shared = {} if shared is None else shared
    out = {}
    order = sorted(keys, key=lambda k: (-C.new_signatures.get(k, 0), str(k)))
    plates_cache = {}

    def plate_items(pk):
        if pk not in plates_cache:
            plates_cache[pk] = _PlateItems(C, pk)
        return plates_cache[pk]

    for n, k in enumerate(order):
        if cancel is not None:
            cancel()
        hits = C.new_sig_handles.get(k, [])
        row = dict(zip(SIG_FIELDS, k))
        sid = sig_id(k)
        facts = []
        for pk, h in hits:
            it = plate_items(pk).by_h.get(h)
            if it is None:
                continue
            kind = _shape_kind(it)
            facts.append({"pk": pk, "h": h, "it": it, "kind": kind, "plate_kind": D.plates[pk]["kind"],
                          "meanings": tuple(_meanings(C, pk, it)), "reason": it.get("note") or ""})
        variants = {}
        for f in facts:
            v = variants.setdefault((f["plate_kind"], f["kind"], f["meanings"]), [])
            v.append(f)
        vlist = sorted(variants.items(), key=lambda kv: (-len(kv[1]), str(kv[0])))
        var_out = []
        for (pkind, kind, meanings), fs in vlist:
            ms = [_measures(D, f["it"], kind) for f in fs[:200]]
            lens = [m[0] for m in ms if m[0] is not None]
            areas = [m[1] for m in ms if m[1] is not None]
            var_out.append({"plate_kind": pkind, "shape": kind, "index_meanings": list(meanings), "objects": len(fs),
                            "plates": sorted({D.plates[f["pk"]]["plate_no"] or f["pk"] for f in fs}),
                            "length_m": [min(lens), max(lens)] if lens else None,
                            "area_m2": [min(areas), max(areas)] if areas else None,
                            "reasons": sorted({f["reason"] for f in fs})[:3],
                            "handles": [f["h"] for f in fs[:6]]})
        # examples: one from each variant (largest first), then more from other plates, deterministic
        chosen, seen_pl = [], set()
        for _key, fs in vlist:
            if len(chosen) >= MAX_EXAMPLES:
                break
            chosen.append(fs[len(fs) // 2])
            seen_pl.add(fs[len(fs) // 2]["pk"])
        for f in facts:
            if len(chosen) >= MAX_EXAMPLES:
                break
            if f["pk"] not in seen_pl and f not in chosen:
                chosen.append(f)
                seen_pl.add(f["pk"])
        if len(chosen) < MAX_EXAMPLES:
            # then the longest and the shortest object of the row, so an unusually large or small object of this
            # style is seen on its own (lengths from the stored record or the shape in memory; no geometry is loaded)
            def length(f):
                n = dict.get(f["it"], "_len", None)
                if n is None:
                    sh = dict.get(f["it"], "shape", None)
                    n = sh.length if sh is not None and not sh.is_empty else 0.0
                return n
            ranked = sorted(facts, key=lambda f: (length(f), hkey(f["h"])))
            for f in (ranked[-1:] + ranked[:1]):
                if len(chosen) < MAX_EXAMPLES and f not in chosen:
                    chosen.append(f)
        ambiguity, scope_note = _ambiguity(var_out)
        plates = []
        for pk, _h in hits:
            if pk not in plates:
                plates.append(pk)
        colour, linetype = _index_alike(D, plates, row)
        ev = {"sig_id": sid, "signature": row, "objects": len(hits),
              "plates": {str(D.plates[pk]["plate_no"] or pk): sum(1 for p2, _ in hits if p2 == pk) for pk in plates},
              "plate_kinds": sorted({D.plates[pk]["kind"] for pk in plates}),
              "variants": var_out, "ambiguity": ambiguity, "scope_note": scope_note,
              "index_same_colour": colour, "index_same_linetype": linetype,
              "examples": [], "overviews": [], "pictures": "none"}
        draw = pictures and n < MAX_ROWS_WITH_PICTURES
        if pictures and not draw:
            ev["pictures_note"] = (f"pictures are made for the first {MAX_ROWS_WITH_PICTURES} rows (most objects first); "
                                   "this row has facts and handles only")
        used = shared.setdefault(sid, {"examples": 0, "overviews": 0})
        chosen = chosen[:max(0, MAX_EXAMPLES_TOTAL - used["examples"])]
        first = used["examples"]
        used["examples"] += len(chosen)
        for i, f in enumerate(chosen):
            if cancel is not None:
                cancel()
            it, pk = f["it"], f["pk"]
            length, area = _measures(D, it, f["kind"])
            b = _box(it)
            ex = {"letter": label(first + i), "handle": f["h"], **_plate(D, pk), "shape": f["kind"], "length_m": length,
                  "area_m2": area, "reason": f["reason"], "index_meanings": list(f["meanings"]),
                  "nearby_texts": [], "picture": None, "picture_note": None}
            if b is None:
                ex["picture_note"] = "this object has no measurable extent, so no window can be drawn around it"
            else:
                m = max(CONTEXT_M / D.unit_to_m, 0.6 * max(b[2] - b[0], b[3] - b[1]))
                win = (b[0] - m, b[1] - m, b[2] + m, b[3] + m)
                ex["window"] = [round(v, 3) for v in win]
                near = _near_texts(D, pk, win, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
                ex["nearby_texts"] = [{"text": s, "handle": th} for _d, th, s, _p in near]
                if draw:
                    try:
                        ex["picture"], ex["picture_note"], ex["drawing"] = _example_picture(
                            D, plate_items(pk), pk, it, k, win, near, ex, folder, sid)
                    except Exception as exc:          # a picture is evidence, never a reason for the check to fail
                        ex["picture_note"] = f"the picture could not be drawn ({type(exc).__name__}: {str(exc)[:120]})"
            ev["examples"].append(ex)
        if draw:
            room = max(0, min(MAX_OVERVIEWS, MAX_OVERVIEWS_TOTAL - used["overviews"]))
            for pk in sorted(plates, key=lambda p: -sum(1 for p2, _ in hits if p2 == p))[:room]:
                used["overviews"] += 1
                if cancel is not None:
                    cancel()
                try:
                    ev["overviews"].append(_overview_picture(D, plate_items(pk), pk, [h for p2, h in hits if p2 == pk],
                                                             [e for e in ev["examples"] if e.get("window") and e["plate"] ==
                                                              (D.plates[pk]["plate_no"] or pk)], folder, sid))
                except Exception as exc:
                    ev["overviews"].append({**_plate(D, pk), "picture": None,
                                            "picture_note": f"the overview could not be drawn ({type(exc).__name__}: "
                                                            f"{str(exc)[:120]})"})
            ev["pictures"] = "made" if any(e.get("picture") for e in ev["examples"] + ev["overviews"]) else "none"
        out[k] = ev
        if log is not None and draw and (n + 1) % 10 == 0:
            log(f"   review evidence: {n + 1} of {len(order)} signature rows")
    return out


def _fig():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def _example_picture(D, P, pk, target, key, win, near, ex, folder, sid):
    """One example window. Bounded twice: at most MAX_CONTEXT objects (thinned evenly in handle order), and at most
    MAX_PICTURE_VERTICES vertices, each object at most MAX_OBJECT_VERTICES (paths and vertices are sampled beyond
    that). The target and lease outline come first, then same-style objects and the rest; whatever is left out or
    simplified is said on the picture and recorded. -> (picture, note, drawing statistics)."""
    plt = _fig()
    items = [it for it in P.window(win) if not (it is target or it["h"] == target["h"])]
    total = len(items)
    same = sum(1 for it in items if _same_signature(it, key))
    items, thinned = _thin(items, MAX_CONTEXT)
    items.sort(key=lambda it: not _same_signature(it, key))     # same style first; handle order within each group
    fig, ax = plt.subplots(figsize=(4.4, 4.4))
    try:
        used, simp = plot_item(ax, target, "red", 2.6, 4, children=True,
                               max_vertices=min(MAX_OBJECT_VERTICES, MAX_PICTURE_VERTICES))
        simplified, drawn, over = int(simp), 0, 0
        lease = list(D.plates[pk]["lease_ring"])
        lease_vertices, lease_simplified = plot_item(
            ax, {"geoms": [("line", lease + [lease[0]])]}, "k", 1, 3,
            max_vertices=min(MAX_OBJECT_VERTICES, max(0, MAX_PICTURE_VERTICES - used)))
        used += lease_vertices
        for it in items:
            mine = _same_signature(it, key)
            want = min(vertex_count(it, children=mine), MAX_OBJECT_VERTICES)
            if used + want > MAX_PICTURE_VERTICES:
                over += 1
                continue
            v, simp = plot_item(ax, it, "#ef8a17" if mine else "0.8", 1.4 if mine else 0.5, 2 if mine else 1, points=mine,
                                children=mine, max_vertices=MAX_OBJECT_VERTICES)
            used, simplified, drawn = used + v, simplified + simp, drawn + 1
        for _d, _h, s, (x, y) in near:
            ax.text(x, y, s, fontsize=6, color="0.25", zorder=5, clip_on=True)
        ax.set_xlim(win[0], win[2])
        ax.set_ylim(win[1], win[3])
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        size = (win[2] - win[0]) * D.unit_to_m
        ax.set_title(f'Example {ex["letter"]}: plate {ex["plate"]} ({ex["kind"]}), handle {ex["handle"]}\n'
                     f'red = this object; orange = {same} other object(s) of this style here; window ≈ {size:.0f} m',
                     fontsize=7)
        notes = ([f"context thinned: {len(items)} of {total} objects drawn"] if thinned else []) + \
                ([f"{simplified} object(s) drawn simplified (not every vertex)"] if simplified else []) + \
                ([f"vertex limit reached: {over} object(s) not drawn"] if over else []) + \
                (["lease outline simplified by the vertex budget"] if lease_simplified else [])
        note = "; ".join(notes) or None
        if note:
            fig.text(0.5, 0.01, note, ha="center", fontsize=6, color="0.3")
        rel = f"{FOLDER}/{sid}_{_safe(ex['handle'])}.png"
        _save(fig, folder, rel)
    finally:
        plt.close(fig)
    return rel, note, {"objects_in_window": total, "objects_drawn": drawn, "simplified": simplified,
                       "not_drawn_vertex_limit": over, "vertices_drawn": used,
                       "lease_vertices_drawn": lease_vertices, "lease_simplified": lease_simplified}


def _overview_picture(D, P, pk, handles, examples, folder, sid):
    plt = _fig()
    hs = list(handles)
    windows = examples[:max(0, MAX_PICTURE_VERTICES // 5)]
    marked, thinned = _thin(hs, min(MAX_MARKERS, max(0, MAX_PICTURE_VERTICES - 5 * len(windows))))
    p = D.plates[pk]
    fig, ax = plt.subplots(figsize=(4.4, 4.4))
    try:
        xs, ys = [], []
        for h in marked:
            it = P.by_h.get(h)
            b = _box(it) if it is not None else None
            if b is not None:
                xs.append((b[0] + b[2]) / 2)
                ys.append((b[1] + b[3]) / 2)
        remaining = max(0, MAX_PICTURE_VERTICES - len(xs) - 5 * len(windows))
        outline_simplified = False
        reg = p.get("region")
        if reg is not None and not reg.is_empty:
            for poly in getattr(reg, "geoms", [reg]):
                n, simplified = plot_item(ax, {"geoms": [("line", poly.exterior.coords)]}, "0.75", 0.6, 1,
                                          max_vertices=min(MAX_OBJECT_VERTICES, remaining))
                remaining -= n
                outline_simplified |= simplified
        lease = list(p["lease_ring"])
        n, simplified = plot_item(ax, {"geoms": [("line", lease + [lease[0]])]}, "k", 1, 2,
                                  max_vertices=min(MAX_OBJECT_VERTICES, remaining))
        outline_simplified |= simplified
        ax.plot(xs, ys, "o", color="red", ms=3, zorder=3)
        for e in windows:
            x0, y0, x1, y1 = e["window"]
            ax.plot([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0], color="#1f6fb2", lw=1, zorder=4)
            ax.text(x0, y1, e["letter"], color="#1f6fb2", fontsize=8, va="bottom", zorder=5)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f'Plate {p["plate_no"] or pk} ({p["kind"]}): {len(hs)} object(s) of this style (red)\n'
                     f'blue boxes = example windows; black = lease boundary', fontsize=7)
        notes = ([f"{len(marked)} of {len(hs)} objects marked"] if thinned else []) + \
                (["outlines simplified by the vertex budget"] if outline_simplified else []) + \
                (["example windows omitted by the vertex budget"] if len(windows) < len(examples) else [])
        note = "; ".join(notes) or None
        if note:
            fig.text(0.5, 0.01, note, ha="center", fontsize=6, color="0.3")
        rel = f"{FOLDER}/{sid}_plate_{_safe(str(p['plate_no'] or pk))}.png"
        _save(fig, folder, rel)
    finally:
        plt.close(fig)
    return {**_plate(D, pk), "picture": rel, "picture_note": note, "objects": len(hs)}


def _ambiguity(variants):
    """(ambiguity, scope note). Ambiguity: the row's objects differ in shape or in the index meanings that fit them, so
    one category for all of them may be wrong. Scope note: they occur on plates of different kinds (not a conflict by
    itself; a decision can be limited to one kind)."""
    shapes = sorted({v["shape"] for v in variants})
    meanings = {tuple(v["index_meanings"]) for v in variants}
    kinds = sorted({v["plate_kind"] for v in variants})
    amb = ([f"its objects have different shapes ({', '.join(shapes)})"] if len(shapes) > 1 else []) + \
          (["different index meanings fit different objects"] if len(meanings) > 1 else [])
    note = (f"it occurs on plates of different kinds ({', '.join(kinds)}); a decision can be limited to one plate kind"
            if len(kinds) > 1 else None)
    return amb, note


DPI = 80              # the picture shown in the review panel
DPI_LARGE = 160       # the same picture with twice the detail, for Enlarge (<name>_large.png): a Tk image cannot be
                      # scaled down smoothly, so the panel gets its own sharp picture and the zoom view a detailed one


def large_name(rel):
    return rel[:-4] + "_large.png"


def _save(fig, folder, rel):
    (Path(folder) / FOLDER).mkdir(parents=True, exist_ok=True)
    fig.savefig(Path(folder) / rel, dpi=DPI, bbox_inches="tight")
    fig.savefig(Path(folder) / large_name(rel), dpi=DPI_LARGE, bbox_inches="tight")


def _same_signature(it, key):
    """True for an unresolved item of exactly this signature (the rows' grouping key)."""
    if it.get("feat") != "UNRESOLVED":
        return False
    sig = it.get("sig") or {}
    mine = (it["t"], it["layer"], it["aci"], sig.get("true_color"), sig.get("lt_class"), sig.get("pattern"), sig.get("block"))
    return mine == tuple(key)


def _safe(s):
    return "".join(c if c.isalnum() else "_" for c in str(s))[:40] or "x"


# ---------------------------------------------------------------------------------------------- merging and files
def merge(evs):
    """One evidence record from the records of several batches for the same signature (each batch holds whole
    plates, so plates and handles do not overlap)."""
    evs = [e for e in evs if e]
    if not evs:
        return None
    if len(evs) == 1:
        return evs[0]
    m = json.loads(json.dumps(evs[0]))
    m["objects"] = sum(e["objects"] for e in evs)
    m["plates"] = {k: v for e in evs for k, v in e["plates"].items()}
    m["plate_kinds"] = sorted({k for e in evs for k in e["plate_kinds"]})
    variants = {}
    for e in evs:
        for v in e["variants"]:
            key = (v["plate_kind"], v["shape"], tuple(v["index_meanings"]))
            if key not in variants:
                variants[key] = json.loads(json.dumps(v))
                continue
            w = variants[key]
            w["objects"] += v["objects"]
            w["plates"] = sorted(set(w["plates"]) | set(v["plates"]))
            for f in ("length_m", "area_m2"):
                if v.get(f):
                    w[f] = [min(w[f][0], v[f][0]), max(w[f][1], v[f][1])] if w.get(f) else v[f]
            w["reasons"] = sorted(set(w["reasons"]) | set(v["reasons"]))[:3]
            w["handles"] = (w["handles"] + v["handles"])[:6]
    m["variants"] = sorted(variants.values(), key=lambda v: (-v["objects"], v["plate_kind"], v["shape"]))
    # every example and overview exactly as drawn, in batch order (= label order): never relabelled or dropped, so
    # pictures, metadata and overview boxes agree (validation of 4-7 December 2026)
    m["examples"] = [x for e in evs for x in e["examples"]]
    m["overviews"] = [o for e in evs for o in e["overviews"]]
    m["index_same_colour"] = list(dict.fromkeys(x for e in evs for x in e["index_same_colour"]))[:12]
    m["index_same_linetype"] = list(dict.fromkeys(x for e in evs for x in e["index_same_linetype"]))[:12]
    m["ambiguity"], m["scope_note"] = _ambiguity(m["variants"])
    m["pictures"] = "made" if any(e.get("pictures") == "made" for e in evs) else evs[0].get("pictures", "none")
    return m


def provenance(source_sha256, rules, mapping, params, request=None):
    """What the evidence depends on, as content identities: the drawing (SHA-256), the engine's configuration hash
    (rule library and saved decisions as content, mapping as content, every processing setting, engine version),
    the components of that hash for explanations, and the evidence schema. A job may show this evidence only when
    its own drawing and configuration hash are the same (ibm_review.evidence_compatibility)."""
    from . import ENGINE_VERSION
    from .pipeline import config_hash

    def h(obj):
        return None if obj is None else hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
                                                      .encode("utf-8")).hexdigest()
    return {"source_sha256": source_sha256, "config_sha256": config_hash(rules, mapping, params), "engine": ENGINE_VERSION,
            "evidence_schema": SCHEMA, "rules_sha256": h(rules), "mapping_sha256": h(mapping), "params": params.as_dict(),
            "request": request}


def write(folder, evidence_by_key, source_sha256, pictures=True, provenance=None):
    """folder/review_evidence.json: {schema, source_sha256, provenance, rows: {sig_id: evidence}}."""
    doc = {"schema": SCHEMA, "source_sha256": source_sha256, "pictures": bool(pictures), "provenance": provenance,
           "limits": {"examples": MAX_EXAMPLES, "overviews": MAX_OVERVIEWS, "examples_total": MAX_EXAMPLES_TOTAL,
                      "overviews_total": MAX_OVERVIEWS_TOTAL, "context_objects": MAX_CONTEXT,
                      "markers": MAX_MARKERS, "rows_with_pictures": MAX_ROWS_WITH_PICTURES, "context_m": CONTEXT_M,
                      "object_vertices": MAX_OBJECT_VERTICES, "picture_vertices": MAX_PICTURE_VERTICES},
           "rows": {ev["sig_id"]: ev for ev in evidence_by_key.values() if ev}}
    with open(Path(folder) / FILE, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, default=str)
    return doc
