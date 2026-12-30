"""The 7.5 m barrier in Google Earth files that lack it.

The line is worked out from the lease boundary in the same file: 7.5 m inside it all round, with corners like those a draughtsman gets with OFFSET. (In four
real drawings whose files lacked it, the barrier was drawn on nearly every plate, within centimetres of where this puts it, only on a layer that did not say
what it is.) It is a line this program made, not one read from the drawing, and the file says so. The width is the one the plans name in their legend; it was
not found in the rule books read for Distance checks (docs/TERRAIN_PLAN_20261225.md), so the Qualified Person confirms it.

A file may hold many plans (all plans together, the five years): each plan is looked at by itself. A barrier that is there is never changed or doubled;
when it comes too near to the lease line, that is said. Everything else in the file stays as it is, byte for byte."""
from __future__ import annotations

import os
import re
import shutil
import zipfile
from pathlib import Path
from xml.parsers import expat

from survey.raster import SurveyError

WIDTH = 7.5                                      # m inside the lease line
TOO_NEAR = 6.5                                   # m: a drawn barrier nearer than this to the lease line is reported
NAME = "7.5 M. STATUTORY BARRIER"
COPIES = "7.5 m barrier"                         # the folder for the copies of files that were chosen by hand
MAX_MB = 300
_LEASE = re.compile(r"\bLEASE\b.*\b(BOUNDARY|LINE|LIMIT|AREA)\b|^\W*((MINE|MINING)\W+)?LEASE\W*$", re.I)
_OTHER = re.compile(r"EXIST|ADJ|NEIGH|NEAR|OTHER|SURROUND|\bOLD\b|BARRIER|PILLAR|\d\s*M\b", re.I)            # another lease, or a line measured from it
_BARRIER = re.compile(r"\bBARRIER\b|\b7[.,]5\s*M?\b.*\b(STATUTORY|SAFETY|ZONE|BOUNDARY|LEASE)\b", re.I)
_NO_BARRIER = re.compile(r"CRASH|GATE|ROAD|NOISE|CHECK|PLANT|TREE|GREEN|FENC|WALL|DRAIN", re.I)               # "plantation in the 7.5 m barrier" is not the line
_PLAN = re.compile(r"\b(YEAR|PLATE|PLAN)\b", re.I)


def is_barrier(name):
    return bool(_BARRIER.search(name or "") and not _NO_BARRIER.search(name or ""))


def is_lease(name):
    return bool(_LEASE.search(name or "") and not _OTHER.search(name or ""))


# ------------------------------------------------------------------------------------------------ reading: what lies where in the file
class _Node:
    """A folder of the file ('box') or one shape ('mark'), with its place in bytes."""

    def __init__(self, tag, start, up):
        self.tag, self.start, self.up, self.end = tag, start, up, start
        self.name, self.hidden, self.kids, self.shapes = "", False, [], []
        self.box = tag.rpartition(":")[2] != "Placemark"

    def walk(self):
        yield self
        for k in self.kids:
            yield from k.walk()

    def over(self):
        n = self.up
        while n is not None:
            yield n
            n = n.up


def _read(data):
    """The folders and shapes of KML bytes. Coordinates are kept only for shapes that may be a lease line or a barrier."""
    root = _Node("kml", 0, None)
    path, here, text = [], [root], []
    p = expat.ParserCreate()
    p.buffer_text = True
    wanted = lambda n: not n.name or is_lease(n.name) or is_barrier(n.name)

    def start(tag, _attrs):
        t = tag.rpartition(":")[2]
        if t in ("Folder", "Document", "Placemark"):
            n = _Node(tag, p.CurrentByteIndex, here[-1])
            here[-1].kids.append(n)
            here.append(n)
        elif t in ("Polygon", "LineString", "LinearRing") and not here[-1].box and not (t == "LinearRing" and "Polygon" in path):
            here[-1].shapes.append([t != "LineString", []])
        path.append(t)
        text.clear()

    def end(tag):
        t = path.pop()
        n, up = here[-1], path[-1] if path else ""
        if t in ("Folder", "Document", "Placemark"):
            n.end = data.index(b">", p.CurrentByteIndex) + 1
            here.pop()
            if not n.box and not wanted(n):
                n.shapes = []
        elif t == "name" and up in ("Folder", "Document", "Placemark"):
            n.name = "".join(text).strip()
        elif t == "visibility" and up in ("Folder", "Document", "Placemark"):
            n.hidden = "".join(text).strip() in ("0", "false")
        elif t == "coordinates" and up in ("LinearRing", "LineString") and not n.box and n.shapes and wanted(n):
            ring = []
            for q in "".join(text).split():
                x, y = q.split(",")[:2]
                ring.append((float(x), float(y)))
            n.shapes[-1][1].append(ring)

    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, text.append
    try:
        p.Parse(data, True)
    except (expat.ExpatError, ValueError) as exc:
        raise SurveyError(f"it is not readable KML ({exc})") from exc
    return root


# ------------------------------------------------------------------------------------------------ the line
def _metres(ring):
    """Longitude/latitude to true metres around the lease, and back."""
    from pyproj import Transformer
    x, y = (sum(c) / len(ring) for c in zip(*ring))
    crs = f"+proj=aeqd +lat_0={y:.9f} +lon_0={x:.9f} +datum=WGS84 +units=m"
    return Transformer.from_crs(4326, crs, always_xy=True), Transformer.from_crs(crs, 4326, always_xy=True)


def _lease_of(marks, t):
    """The one lease outline that the shapes of a plan give, in metres; SurveyError when there is none or more than one."""
    from shapely.geometry import Polygon
    found = []
    for n in marks:
        for closed, rings in n.shapes:
            ring = [t.transform(*q) for q in rings[0]] if rings else []
            if len(ring) < 4 or (not closed and (ring[0][0] - ring[-1][0]) ** 2 + (ring[0][1] - ring[-1][1]) ** 2 > 1):
                continue
            g = Polygon(ring, [[t.transform(*q) for q in h] for h in rings[1:] if len(h) >= 4])
            if not g.is_valid or g.area < 1:
                raise SurveyError("its lease line crosses itself")
            if not any(g.symmetric_difference(o).area < 0.01 * o.area for o in found):
                found.append(g)
    if not found:
        raise SurveyError("its lease line is not closed")
    if len(found) > 1:
        raise SurveyError(f"it shows {len(found)} different lease outlines")
    return found[0]


def inside(lease, width=WIDTH):
    """The outline(s) that keep the width from the lease line; SurveyError when the lease is too narrow."""
    g = lease.buffer(-width, join_style="mitre")
    parts = [q for q in getattr(g, "geoms", [g]) if q.area >= 1]
    if not parts:
        raise SurveyError(f"the lease is too narrow: nothing is left {width:g} m inside its line")
    return parts


def _written(parts, back, prefix, hidden):
    """The lines as a folder of the file. Plain ASCII, and the elements in the order the KML standard asks for."""
    see = f"<{prefix}visibility>0</{prefix}visibility>" if hidden else ""
    ring = lambda r: (f"<{prefix}LinearRing><{prefix}coordinates>" + " ".join("%.8f,%.8f,0" % back.transform(*q) for q in r.coords)
                      + f"</{prefix}coordinates></{prefix}LinearRing>")
    said = (f"Worked out by MinePlan Earth: {WIDTH:g} m inside the lease boundary of this file. It was not read from the drawing. "
            "DRAFT: a Qualified Person must check the line and its width.")
    e = lambda tag, body: f"<{prefix}{tag}>{body}</{prefix}{tag}>"
    marks = "".join("\n" + e("Placemark", e("name", NAME) + see + e("description", said)
                    + e("Style", e("LineStyle", e("color", "ff0000ff") + e("width", "2")) + e("PolyStyle", e("fill", "0")))
                    + e("Polygon", e("tessellate", "1") + e("outerBoundaryIs", ring(g.exterior)) + "".join(e("innerBoundaryIs", ring(h)) for h in g.interiors)))
                    for g in parts)
    return ("\n" + e("Folder", e("name", NAME) + see + e("open", "0") + e("Snippet", f"Worked out {WIDTH:g} m inside the lease boundary, not read from the drawing")
                     + marks + "\n") + "\n").encode("ascii")


# ------------------------------------------------------------------------------------------------ putting it in
def add(data):
    """(KML bytes, {'added', 'there', 'why', 'near'}): how many plans got the line, how many had one, why it could not be made for others, and how near
    to the lease line a drawn one comes when that is too near (m)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise SurveyError("it is written in UTF-16, which is not read here")
    root = _read(data)
    leases, barriers = [], []
    for n in root.walk():
        if not n.box and n.shapes:
            (leases if is_lease(n.name) else barriers if is_barrier(n.name) else []).append(n)
    if not leases:
        raise SurveyError("it has no shape named LEASE BOUNDARY")
    holds = {id(b) for n in leases for b in n.over()}
    owner = {id(b): next((u for u in b.over() if id(u) in holds), root) for b in barriers}      # the smallest folder with a lease line around the barrier
    plans = {}
    for n in leases:
        legend = n.up
        if legend.up is not None and legend.up is not root and all(k.box or is_lease(k.name) for k in legend.kids):
            plans.setdefault(id(legend.up), (legend.up, legend, []))[2].append(n)
        else:
            plans.setdefault(id(legend), (legend, n, []))[2].append(n)
    res, put = {"added": 0, "there": 0, "why": [], "near": None}, []
    for plan, after, marks in plans.values():
        around = {id(plan), *(id(u) for u in plan.over()), id(after)}
        mine = [b for b in barriers if id(owner[id(b)]) in around]
        years = [k for k in plan.kids if k.box and _PLAN.search(k.name) and any(q.box for q in k.kids) and id(k) not in holds]
        by_year = len(years) > 1 and all(any(y in b.over() for y in years) for b in mine)          # drawn in years only: the other years lack it
        todo = [None] if not mine else [y for y in years if not any(y in b.over() for b in mine)] if by_year else []
        res["there"] += bool(mine)
        try:
            first = next((r[0] for n in marks for _c, r in n.shapes if r), None)
            if first is None:
                raise SurveyError("its lease line has no coordinates")
            t, back = _metres(first)
            lease = _lease_of(marks, t)
            if mine:
                near = _nearest(mine, lease, t)
                if near is not None and near < TOO_NEAR:
                    res["near"] = near if res["near"] is None else min(near, res["near"])
            if todo:
                if plan is root:
                    raise SurveyError("it is a single shape without a folder")
                parts = inside(lease)
                prefix = marks[0].tag.rpartition(":")[0]
                prefix += ":" if prefix else ""
                put += [(after.end, _written(parts, back, prefix, after.hidden)) if y is None else
                        (y.kids[0].start, _written(parts, back, prefix, y.kids[0].hidden)) for y in todo]
                res["added"] += len(todo)
        except SurveyError as exc:
            if todo:
                res["why"].append(str(exc))
    for at, new in sorted(put, key=lambda q: -q[0]):
        data = data[:at] + new + data[at:]
    return data, res


def _nearest(barriers, lease, t):
    """How near the best of the drawn barrier lines comes to the lease line, m. A second copy on the lease line itself is no reason to complain."""
    from shapely.geometry import LineString
    d = [LineString([t.transform(*q) for q in rings[0]]).distance(lease.boundary) for n in barriers for _c, rings in n.shapes if rings and len(rings[0]) > 1]
    return max(d, default=None)


def add_to_file(src, dst=None):
    """Put the barrier into a KML or KMZ file (dst: write there and leave src alone). Nothing is written when nothing was added. Returns what add() says."""
    src, dst = Path(src), Path(dst or src)
    if src.stat().st_size > MAX_MB * 2 ** 20:
        raise SurveyError(f"it is larger than {MAX_MB} MB")
    zipped = zipfile.is_zipfile(src)
    if zipped:
        with zipfile.ZipFile(src) as z:
            kmls = [n for n in z.namelist() if n.lower().endswith(".kml")]
            if not kmls:
                raise SurveyError("it holds no KML")
            main = "doc.kml" if "doc.kml" in kmls else kmls[0]
            if z.getinfo(main).file_size > MAX_MB * 2 ** 20:
                raise SurveyError(f"it is larger than {MAX_MB} MB")
            data = z.read(main)
    else:
        data = src.read_bytes()
    new, res = add(data)
    if not res["added"]:
        return res
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        if zipped:
            with zipfile.ZipFile(src) as z, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
                for i in z.infolist():
                    out.writestr(i, new if i.filename == main else z.read(i))
        else:
            tmp.write_bytes(new)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return res


def add_to_files(paths, copies=None, token=None, progress=None):
    """The same for several files, one row each: {'file', 'out' ('' when nothing was written), 'added', 'there', 'near', 'why'}. copies: the folder for the
    files that get a barrier, None: put it into the files themselves. A cancelled run takes a folder it made away again."""
    new, rows = copies is not None and not Path(copies).exists(), []
    try:
        _each(paths, copies, token, progress, rows)
    except BaseException:
        if new:
            shutil.rmtree(copies, ignore_errors=True)
        raise
    if new and Path(copies).is_dir() and not any(Path(copies).iterdir()):
        Path(copies).rmdir()
    return rows


def _each(paths, copies, token, progress, rows):
    for i, p in enumerate(map(Path, paths)):
        if token is not None:
            token.check()
        if progress:
            progress(i / max(len(paths), 1), p.name)
        row = {"file": str(p), "out": "", "added": 0, "there": 0, "near": None, "why": ""}
        try:
            dst = p
            if copies is not None:
                Path(copies).mkdir(parents=True, exist_ok=True)
                dst = Path(copies) / p.name
                if dst.exists():
                    raise SurveyError("a file of the same name is already in the new folder")
            got = add_to_file(p, dst)
            row.update(got, out=str(dst) if got["added"] else "", why="; ".join(dict.fromkeys(got["why"])))
        except Exception as exc:                                  # the other files get theirs all the same
            row["why"] = str(exc) or type(exc).__name__
        rows.append(row)


def new_folder(paths):
    """A folder for the copies beside the chosen files that does not exist yet."""
    base = Path(paths[0]).parent
    return next(p for p in (base / (COPIES + (f" {i}" if i else "")) for i in range(1000)) if not p.exists())


def in_words(rows, had_too=True):
    """What add_to_files did, as lines of text; had_too: also how many files needed nothing."""
    few = lambda q: ", ".join(q[:4]) + (f" and {len(q) - 4} more" if len(q) > 4 else "")
    name = lambda r: Path(r["file"]).name
    got, had = [r for r in rows if r["added"]], [r for r in rows if r["there"] and not r["added"] and not r["why"]]
    near, bad = [r for r in rows if r["near"] is not None], [r for r in rows if r["why"]]
    out = [f"7.5 m barrier added to {len(got)} of {len(rows)} files, worked out from their lease line: {few([name(r) for r in got])}."] if got else []
    out += [f"{len(had)} of {len(rows)} files already had a barrier."] if had and had_too else []
    out += [f"⚠ The barrier drawn in {few([name(r) for r in near])} comes as near as {min(r['near'] for r in near):.1f} m to the lease line. It was not "
            "changed. Either that line or a pillar's coordinates are wrong: check both."] if near else []
    out += [f"⚠ {name(r)}: {'not every plan got a barrier' if r['added'] else 'no barrier added'}, {r['why']}." for r in bad[:6]]
    return out + ([f"⚠ {len(bad) - 6} more could not get a barrier."] if len(bad) > 6 else [])
