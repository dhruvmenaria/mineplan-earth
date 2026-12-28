"""How good an elevation file is: its heights against points measured on the ground with DGPS or a total station.

* read_points(): the surveyor's list (CSV, text or .xlsx) in the elevation file's coordinates. Column names decide what is east, north and
  height; without names the usual orders are tried and the one that lies on the file is taken, and it is said. Nothing is guessed about the
  coordinate system: it is that of the elevation file, or what the user types.
* measure(): the file's level at each point, and how steep and uneven the ground is within 3 m of it.
* judge(): the differences file − measured in figures (mean, median, scatter, RMSE, the largest), what they look like (one wrong point, the same
  difference everywhere, a tilt, a bowl) and what is open. It is worked out from the saved points each time it is shown, so it cannot go stale.

What the figures follow: the ASPRS Positional Accuracy Standards, Edition 2, Version 2 (2024). At least 30 checkpoints, or it must be said that there
are fewer (7.14, 7.16.1); on open, even ground, 3 m or more from a step (7.13); a mean error of less than a quarter of the RMSE asked for and nothing
beyond three times that RMSE (7.2); no point left out without a reason (C.9); the points' own error added in squares (7.12.4). IBM's procedure for
drone surveys (MCDR 2017 rule 34A(5), version 2 of March 2023) asks for ground control points and an RMSE report but names no limit for heights, so
the limit here is what the user states, or none.

Points that were used to make the file (control points) only show how well it was fitted to them; that is not an independent check, and it is said.
"""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from pathlib import Path

import numpy as np

from survey.raster import SurveyError

ENOUGH = 30                     # checkpoints the ASPRS standard asks for
MAX_POINTS, MAX_BYTES = 2000, 20 * 2 ** 20
AROUND = 3.0                    # metres round a point that should be even
STEEP, STEP = 0.2, 0.25         # the app's own marks: slope (1 in 5), and unevenness in metres, above which a point says less
ROLES = ("not stated", "NOT used to make the file", "used to make the file")
INDEPENDENT, CONTROL = ROLES[1], ROLES[2]
OK, OUT, OPEN = "within the limit", "OUTSIDE the limit", "too few points to judge"
NOWHERE, NO_HEIGHT = "outside the file", "no height there"


# ------------------------------------------------------------------------------------------------ the surveyor's list
def _xlsx(path):
    """The rows of the first sheet that has any, as texts; {row number: [cells]} order kept. Only values: no formulas are worked out."""
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if sum(i.file_size for i in z.infolist()) > 10 * MAX_BYTES:
                raise SurveyError(f"{Path(path).name} is too large for a list of points.")
            shared = []
            if "xl/sharedStrings.xml" in names:
                shared = ["".join(t.text or "" for t in si.iter(ns + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(ns + "si")]
            sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n)[0]))
            for name in sheets:
                rows = []
                for r in ET.fromstring(z.read(name)).iter(ns + "row"):
                    cells = {}
                    for i, c in enumerate(r.iter(ns + "c")):
                        letters = re.match(r"[A-Z]+", c.get("r") or "")
                        at = i
                        if letters:
                            at = 0
                            for ch in letters[0]:
                                at = at * 26 + ord(ch) - 64
                            at -= 1
                        if at > 200:
                            continue
                        v = c.find(ns + "v")
                        cells[at] = ("".join(t.text or "" for t in c.iter(ns + "t")) if c.get("t") == "inlineStr" else "" if v is None or v.text is None else
                                     shared[int(v.text)] if c.get("t") == "s" else v.text)
                    rows.append((int(r.get("r") or len(rows) + 1), [cells.get(k, "").strip() for k in range(max(cells, default=-1) + 1)]))
                if any(any(q) for _n, q in rows):
                    return rows
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, ValueError) as exc:
        raise SurveyError(f"{Path(path).name} is not a readable Excel file. In Excel, save the list as CSV.") from exc
    return []


def _table(path):
    """[(line number, [cells])] of a list in CSV, text or .xlsx."""
    p = Path(path)
    if not p.is_file():
        raise SurveyError(f"No file at {p}.")
    if p.stat().st_size > MAX_BYTES:
        raise SurveyError(f"{p.name} is too large for a list of points.")
    if p.suffix.lower() == ".xlsx":
        return _xlsx(p)
    data = p.read_bytes()
    if data[:4] == b"\xd0\xcf\x11\xe0" or data[:2] == b"PK":
        raise SurveyError(f"{p.name}: open it in Excel and save it as .xlsx or CSV.")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", "replace")
    if "\x00" in text:
        raise SurveyError(f"{p.name} is not a text file. Choose the surveyor's list as CSV, text or .xlsx.")
    lines = [(i, q) for i, q in enumerate(text.splitlines(), 1) if q.strip() and not q.lstrip().startswith("#")]
    best = None
    for sep in ("\t", ";", ","):
        rows = [(i, [c.strip() for c in next(csv.reader(io.StringIO(q), delimiter=sep), [])]) for i, q in lines]
        good = sum(len([c for c in q if c]) >= 3 for _i, q in rows)
        if good >= 0.6 * len(rows) and (best is None or good > best[0]):
            best = (good, rows)
    return best[1] if best else [(i, q.split()) for i, q in lines]


def _role(head):
    """What a column holds, from its name; '' when the name says nothing known."""
    t = re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)|\[.*?\]", "", head.lower()))
    if not t:
        t = re.sub(r"[^a-z0-9]", "", head.lower())
    for tail in ("metres", "meters", "metre", "meter", "mtrs", "mtr", "utm", "wgs84", "m"):
        if t.endswith(tail) and len(t) > len(tail) and t != "rlm":
            t = t[:-len(tail)]
            break
    t = t[3:] if t.startswith("utm") and len(t) > 3 else t
    if re.search(r"antenna|geoid|undulation|separation|pole|rod|instrument|accuracy|error|rms|sd$|quality|hdop|vdop|pdop", t):
        return ""
    if "easting" in t or t in ("e", "east", "x"):
        return "e"
    if "northing" in t or t in ("n", "north", "y"):
        return "n"
    if "longitude" in t or t in ("lon", "long", "lng"):
        return "lon"
    if "latitude" in t or t == "lat":
        return "lat"
    if "elev" in t or "height" in t or "altitude" in t or t in ("z", "h", "rl", "level", "reducedlevel", "msl", "alt", "hgt", "ht", "rlm"):
        return "z"
    if t in ("name", "id", "p", "pno", "point", "pointid", "pointno", "pointname", "pointnumber", "pt", "ptid", "ptno", "gcp", "gcpid", "gcpno", "gcpname", "station", "stationid", "label", "no"):
        return "name"
    if t in ("sno", "srno", "slno", "sr", "sl", "serialno", "serialnumber"):
        return "serial"
    return "code" if t in ("code", "description", "desc", "remark", "remarks", "feature", "note", "notes", "type") else ""


def _number(text, geographic=False, axis="x"):
    from survey.gcp import parse_coordinate
    if re.fullmatch(r"\s*[-+]?\d{1,2}(,\d{2})+,\d{3}(\.\d+)?\s*", text):                                # 27,00,010.5: lakhs
        text = text.replace(",", "")
    return parse_coordinate(text, geographic, axis)


def _is_number(text):
    try:
        _number(text)
        return True
    except SurveyError:
        return False


def _layouts(rows):
    """([{role: column}], index of the first row with points, heads or None): the ways the columns may be meant."""
    for i, (_n, cells) in enumerate(rows[:20]):
        roles = [_role(c) for c in cells]
        if "z" in roles and ({"e", "n"} <= set(roles) or {"lon", "lat"} <= set(roles)):
            for r, what in (("z", "height"), ("e", "east"), ("n", "north")):
                same = [c for c, q in zip(cells, roles) if q == r]
                if len(same) > 1:
                    raise SurveyError(f"The list has more than one {what} column ({', '.join(same)}). Keep only the one that belongs with the elevation file.")
            at = {r: roles.index(r) for r in ("e", "n", "lon", "lat", "z", "name", "serial", "code") if r in roles}
            at.setdefault("name", at.get("serial"))
            return [at], i + 1, cells
    first = rows[0][1]
    if sum(_is_number(c) for c in first) < 3:
        raise SurveyError("The columns of this list are not understood. Name them in its first line: point, east, north, height "
                          "(or point, latitude, longitude, height).")
    out = []
    if len(first) >= 4 and all(_is_number(c) for c in first[1:4]):
        out.append({"name": 0, "e": 1, "n": 2, "z": 3, "code": 4})
    if all(_is_number(c) for c in first[:3]):
        out.append({"name": None, "e": 0, "n": 1, "z": 2, "code": 3})
    if not out:
        raise SurveyError("The columns of this list are not understood. Name them in its first line: point, east, north, height.")
    return out, 0, None


def _extent(dem):
    a, _b, c, _d, e, f = dem.transform
    return min(c, c + dem.width * a), min(f, f + dem.height * e), max(c, c + dem.width * a), max(f, f + dem.height * e)


def read_points(path, dem, crs_text=""):
    """{'points': [{'name', 'x', 'y', 'z', 'code'}] in the elevation file's coordinates, 'crs': their coordinate system, 'how': how the columns were
    read, 'notes': what was not read}. crs_text: the coordinate system of the list; '' = that of the elevation file."""
    from pyproj import CRS, Transformer
    from survey.geo import _crs_label, parse_crs
    name, rows = Path(path).name, [(i, q) for i, q in _table(path) if any(q)]
    if not rows:
        raise SurveyError(f"{name} is empty.")
    layouts, start, heads = _layouts(rows)
    own = CRS.from_wkt(dem.crs_wkt)
    crs = parse_crs(crs_text) if (crs_text or "").strip() else None
    if heads and "e" not in layouts[0] and crs is None:
        raise SurveyError("This list is in latitude and longitude. Type its coordinate system first (EPSG:4326 for WGS 84), then choose the list again.")
    geo = bool(crs is not None and crs.is_geographic)
    if geo and heads and "lon" not in layouts[0]:
        raise SurveyError(f"{name} has no latitude and longitude columns, but {_crs_label(crs)} is in degrees. Type the coordinate system of its east and north.")
    crs = crs or own
    there = None if crs.to_2d().equals(own) else Transformer.from_crs(crs, own, always_xy=True)
    x0, y0, x1, y1 = _extent(dem)
    body, tries = rows[start:], []
    if len(body) > MAX_POINTS:
        raise SurveyError(f"{name} has {len(body):,} lines; a check takes at most {MAX_POINTS:,} points.")
    for at in layouts:
        ce, cn = (at["lon"], at["lat"]) if geo and "lon" in at else (at["e"], at["n"])
        for swapped in (False, True):
            a, b = (cn, ce) if swapped else (ce, cn)
            pts, bad = [], []
            for line, q in body:
                cell = lambda k: q[k] if k is not None and k < len(q) else ""
                try:
                    if not cell(at["z"]):
                        raise SurveyError("no height")
                    x, y, z = _number(cell(a), geo, "x"), _number(cell(b), geo, "y"), _number(cell(at["z"]))
                except SurveyError as exc:
                    bad.append((line, str(exc)))
                    continue
                pts.append({"name": cell(at.get("name")) or f"line {line}", "x": x, "y": y, "z": z, "code": cell(at.get("code"))})
            if pts and there is not None:
                X, Y = there.transform([p["x"] for p in pts], [p["y"] for p in pts])
                for p, x, y in zip(pts, X, Y):
                    p["x"], p["y"] = float(x), float(y)
            on = sum(x0 <= p["x"] <= x1 and y0 <= p["y"] <= y1 for p in pts)
            tries.append((on, -len(tries), pts, bad, swapped, at))
    on, _k, pts, bad, swapped, at = max(tries, key=lambda t: t[:2])
    if not pts:
        raise SurveyError(f"No point could be read from {name}. Line {bad[0][0]}: {bad[0][1]}")
    if not on:
        p = tries[0][2][0] if tries[0][2] else pts[0]
        raise SurveyError(f"None of the points lies on {dem.name}. The first one is at {p['x']:,.0f} E, {p['y']:,.0f} N; the file covers {x0:,.0f} to {x1:,.0f} E and "
                          f"{y0:,.0f} to {y1:,.0f} N ({dem.crs_label}). Type the coordinate system of the list, or choose the list of this site.")
    notes, seen, keep = [], set(), []
    for p in pts:
        k = ("" if p["name"].startswith("line ") else p["name"], round(p["x"], 3), round(p["y"], 3), round(p["z"], 3))
        if k not in seen:
            seen.add(k)
            keep.append(p)
    if len(keep) < len(pts):
        notes.append(f"Repeated in the list and used once: {len(pts) - len(keep)} of its lines.")
    if bad:
        notes.append(f"NOT READ, {len(bad)} of the {len(body)} lines: " + "; ".join(f"line {i} ({why.rstrip('.')})" for i, why in bad[:4]) + ("; …" if len(bad) > 4 else "") + ".")
    if swapped:
        notes.append("In the list east and north stand the other way round; only so do the points lie on the file.")
    c = {k: (heads[v] if heads else f"column {v + 1}") for k, v in at.items() if v is not None and k != "serial"}
    e, n = (c["lon"], c["lat"]) if geo and "lon" in at else (c["e"], c["n"])
    e, n = (n, e) if swapped else (e, n)
    return {"points": keep, "crs": _crs_label(crs), "notes": notes, "how": f"east = {e}, north = {n}, height = {c['z']}"}


# ------------------------------------------------------------------------------------------------ the file at the points
def measure(dem, points, tick=None):
    """The points with 'file' (the file's level, None without one), 'why' (why not), 'slope' and 'rough' of the ground within 3 m, and 'use'."""
    from shapely.geometry import Point
    from survey.terrain import filled, read_surface
    x0, y0, x1, y1 = _extent(dem)
    out = []
    for i, p in enumerate(points):
        x, y, q = p["x"], p["y"], dict(p, file=None, why="", slope=None, rough=None, use=True, reason="")
        out.append(q)
        if tick and i % 20 == 0:
            tick(i / len(points))
        if not (x0 < x < x1 and y0 < y < y1):
            q["why"] = NOWHERE
            continue
        s = read_surface(dem, (x - AROUND, y - AROUND, x + AROUND, y + AROUND), margin=2)
        z = float(s.sample(np.array([x]), np.array([y]))[0])
        if not math.isfinite(z):
            q["why"] = NO_HEIGHT
            continue
        q["file"], q["smooth"] = z, filled(dem, Point(x, y).buffer(1.5 * max(dem.cell)))[1] > 0.5
        X, Y = np.meshgrid(*s.centres())
        near = np.isfinite(s.z) & (np.hypot(X - x, Y - y) <= max(AROUND, 1.6 * max(s.dx, s.dy)))
        if near.sum() >= 5:
            A = np.column_stack([X[near] - x, Y[near] - y, np.ones(near.sum())])
            co = np.linalg.lstsq(A, s.z[near], rcond=None)[0]
            q["slope"] = float(np.hypot(co[0], co[1]))
            q["rough"] = float(np.percentile(np.abs(s.z[near] - A @ co), 98))
    return out


def awkward(p):
    """Why a point says less about the file: steep or uneven ground, or heights that were probably not measured ('' = open and even)."""
    if p.get("smooth"):
        return "in a smooth patch: water or a filled gap?"
    if p["slope"] is None:
        return ""
    if p["rough"] > STEP:
        return "near a step or edge"
    return "on steep ground" if p["slope"] > STEEP else ""


# ------------------------------------------------------------------------------------------------ the figures
def _stats(d):
    d = np.asarray(d, float)
    return {"n": int(len(d)), "mean": float(d.mean()), "median": float(np.median(d)), "sd": float(d.std(ddof=1)) if len(d) > 1 else None,
            "rmse": float(np.sqrt(np.mean(d ** 2))), "low": float(d.min()), "high": float(d.max())}


def _upto(s):
    """The RMSE that the true one stays below about 95 times out of 100, given the figures s of few points; None below five points. The scatter may be larger than
    the one found (chi-square, after Wilson and Hilferty); the mean is taken as found."""
    if s["n"] < 5:
        return None
    k = 2 / (9 * (s["n"] - 1))
    return math.sqrt(s["mean"] ** 2 + s["sd"] ** 2 / (1 - k - 1.6449 * math.sqrt(k)) ** 3)


def _way(dx, dy):
    return ("east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east")[int(round(math.atan2(dy, dx) / (math.pi / 4))) % 8]


def cm(v, sign=False):
    """Metres as printed: centimetres up to one metre, then metres."""
    s = "+" if sign and v >= 0.0005 else "−" if sign and v <= -0.0005 else ""
    v = abs(v)
    return f"{s}{100 * v:.1f} cm" if v < 0.0995 else f"{s}{100 * v:.0f} cm" if v < 0.995 else f"{s}{v:.2f} m"


def _shape(x, y, d):
    """What the differences have in common over the ground: [sentence] about a tilt and a bowl."""
    n, out = len(d), []
    if n < 8:
        return out
    X, Y = x - x.mean(), y - y.mean()
    size = max(np.hypot(X, Y).max(), 1e-9)
    X, Y = X / size, Y / size
    if np.linalg.svd(np.column_stack([X, Y]), compute_uv=False)[-1] < 0.15 * math.sqrt(n):               # nearly on one line
        return out
    left = lambda A: (lambda co: (co, float(np.sum((d - A @ co) ** 2))))(np.linalg.lstsq(A, d, rcond=None)[0])
    one = np.ones(n)
    flat = float(np.sum((d - d.mean()) ** 2))
    co, plane = left(np.column_stack([X, Y, one]))
    r2 = X ** 2 + Y ** 2
    co2, bowl = left(np.column_stack([X, Y, one, r2]))
    floor, bent = n * 0.002 ** 2, 0.0                                                                   # 2 mm: nothing measured is better
    if n >= 12 and (plane - bowl) / (max(bowl, floor) / (n - 4)) > 8 + 60 / (n - 4) and abs(co2[3]) * np.ptp(r2) > 0.05:
        rise = co2[3] * np.ptp(r2)
        out.append(f"The file bends like a bowl: against the edges its middle lies about {cm(abs(rise))} too {'low' if rise > 0 else 'high'}. This is typical of a "
                   "drone survey with too few control points.")
        bent = 2 * abs(co2[3])
        co, plane, flat = co2, bowl, float(np.sum((d - np.column_stack([one, r2]) @ np.linalg.lstsq(np.column_stack([one, r2]), d, rcond=None)[0]) ** 2))
    k = np.hypot(co[0], co[1])
    along = (X * co[0] + Y * co[1]) / max(k, 1e-12)
    if k <= 0.5 * bent:                                      # a bowl whose lowest or highest place is not quite in the middle of the points: no tilt
        return out
    if (flat - plane) / 2 / (max(plane, floor) / (n - 3)) > 5.5 + 40 / (n - 3) and k * np.ptp(along) > 0.05:
        out.append(f"The error changes steadily, by about {cm(k / size * 100)} every 100 m: the file gets too high towards the {_way(co[0], co[1])}. It is tilted, "
                   "often because control points are missing on one side.")
    return out


def judge(rec):
    """The result of a check. rec: points (from measure, with 'use' and 'reason'), typed {'datum', 'role', 'own', 'limit'} and dem {'name', 'kind', 'datum', 'cell'}.

    diff = file − measured: + means the file is too high. The points left out by the user are not in the figures, but they are named with the reason and
    'every' has the figures with them."""
    typed, dem = rec["typed"], rec["dem"]
    limit, own, role = typed.get("limit"), typed.get("own"), typed.get("role") or ROLES[0]
    pts = [dict(p, diff=None if p["file"] is None else p["file"] - p["z"], awkward=awkward(p) if p["file"] is not None else "", bad=False) for p in rec["points"]]
    have = [p for p in pts if p["diff"] is not None]
    used, left = [p for p in have if p["use"]], [p for p in have if not p["use"]]
    lost = [p for p in pts if p["diff"] is None]
    out = {"points": pts, "n": len(used), "left": left, "lost": lost, "limit": limit, "own": own, "role": role, "independent": role == INDEPENDENT, "dem": dem,
           "stats": None, "every": None, "total": None, "upto": None, "verdict": None, "bad": [], "constant": None, "hull": None, "levels": None}
    notes = out["notes"] = []
    if not used:
        notes.append("None of the points has a height in the file, so nothing is known about its accuracy.")
        return out
    d = np.array([p["diff"] for p in used])
    s = out["stats"] = _stats(d)
    if left:
        out["every"] = _stats([p["diff"] for p in have])
    out["total"] = math.hypot(s["rmse"], own or 0.0)
    out["upto"] = None if s["n"] < 5 else math.hypot(_upto(s), own or 0.0)
    out["levels"] = [min(p["z"] for p in used), max(p["z"] for p in used)]
    scatter = 1.4826 * float(np.median(np.abs(d - s["median"])))
    if limit is not None or len(d) >= 4:
        far = 3 * limit if limit is not None else max(0.10, (4 + 15 / len(d)) * scatter)
        for p in used:
            p["bad"] = abs(p["diff"] - s["median"]) > far
    out["bad"] = [p["name"] for p in used if p["bad"]]
    good = [p for p in used if not p["bad"]]
    if limit is not None:
        out["verdict"] = OUT if out["total"] > limit else OPEN if s["n"] < 5 else OK

    # what has to be settled comes first
    if out["bad"]:
        worst = sorted((p for p in used if p["bad"]), key=lambda p: -abs(p["diff"] - s["median"]))
        rule = f"by more than three times your limit of {cm(limit)}" if limit is not None else "far beyond the scatter of the rest"
        notes.append("Does not fit the other points: " + ", ".join(f"{p['name']} ({cm(p['diff'], True)}{', ' + p['awkward'] if p['awkward'] else ''})" for p in worst[:6])
                     + (f" and {len(worst) - 6} more" if len(worst) > 6 else "") + f", {rule}. Find out why (a wrong number in the list, ground that changed since, a tree or a "
                     "wall). Leave a point out only with a reason."
                     + (f" At the other {len(good)} points the RMSE is {cm(math.hypot(_stats([p['diff'] for p in good])['rmse'], own or 0.0))}." if len(good) > 1 else ""))
    if good:
        g = np.array([p["diff"] for p in good])
        mid, sd = float(np.median(g)), float(g.std(ddof=1)) if len(g) > 1 else 0.0
        if len(g) >= 3 and abs(mid) > 0.5 and abs(mid) > 5 * max(scatter, 0.01):
            out["constant"] = mid
            notes.append(f"The file lies about {cm(mid)} too {'high' if mid > 0 else 'low'} at almost every point. A survey is not out like that by chance: the two heights are "
                         "measured from different zeros (mean sea level and ellipsoid, or two bench marks), or the length of the pole was not taken off. "
                         "Settle this before using any level.")
        elif len(g) >= 3 and abs(g.mean()) > 0.02 and abs(g.mean()) * math.sqrt(len(g)) > 3 * max(sd, 0.005):
            part = limit is not None and abs(g.mean()) > 0.25 * limit
            notes.append(f"On average the file lies{', without the points that do not fit,' if out['bad'] else ''} {cm(abs(g.mean()))} too {'high' if g.mean() > 0 else 'low'}: not chance, but the same error over the whole file"
                         + (", and more than a quarter of your limit" if part else "") + ". Whoever made the file can find and take it out.")
        notes += _shape(np.array([p["x"] for p in good]), np.array([p["y"] for p in good]), g)
    if role == CONTROL:
        notes.append("These points were used to make the file. The figures show how well it was fitted to them, NOT how good it is elsewhere: measure other points for that.")
    elif role != INDEPENDENT:
        notes.append("It is not stated whether these points were used to make the file. If they were, this is not an independent check.")
    if s["n"] < ENOUGH:
        notes.append(f"ONLY {s['n']} point{'s' * (s['n'] != 1)}: the ASPRS standard asks for at least {ENOUGH}. "
                     + (f"With so few the true RMSE may be up to {cm(out['upto'])}." if out["upto"] else "So few say almost nothing about the rest of the file."))
    soft = [p["name"] for p in used if p.get("smooth")]
    if soft:
        notes.append(f"{', '.join(soft[:6])}{'…' if len(soft) > 6 else ''} lie{'s' * (len(soft) == 1)} where the file is far smoother than elsewhere, as over still water, or in a gap that the "
                     "survey software filled with heights of its own. The heights of the file are probably not measured in such places, and nothing should be worked out there.")
    odd = [p for p in used if p["awkward"] and not p.get("smooth")]
    if odd:
        rest = [p["diff"] for p in used if not p["awkward"]]
        notes.append(f"{len(odd)} of the points lie{'s' * (len(odd) == 1)} on steep ground or near a step, where a small shift sideways looks like an error in height"
                     + (f". Without {'it' if len(odd) == 1 else 'them'} the RMSE is {cm(_stats(rest)['rmse'])}." if len(rest) >= 3 else "."))
    if left:
        notes.append(f"Left out by the user: " + "; ".join(f"{p['name']} ({cm(p['diff'], True)}): {p['reason'] or 'NO REASON GIVEN'}" for p in left) +
                     f". With {'it' if len(left) == 1 else 'them'} the RMSE is {cm(out['every']['rmse'])}.")
    if len(pts) >= 4:                                         # a digit too many in the list
        mx, my = np.median([p["x"] for p in pts]), np.median([p["y"] for p in pts])
        away = [(p, math.hypot(p["x"] - mx, p["y"] - my)) for p in lost]
        away = [(p, r) for p, r in away if r > 100_000]
        for p, r in away[:4]:
            notes.append(f"{p['name']} ({p['x']:,.0f} E, {p['y']:,.0f} N) lies {r / 1000:,.0f} km from the other points: probably a wrong number in the list.")
        lost = [p for p in lost if all(p is not q for q, _r in away)]
    if lost:
        for why, t in ((NOWHERE, "outside the file"), (NO_HEIGHT, "where the file has no height")):
            q = [p["name"] for p in lost if p["why"] == why]
            if q:
                notes.append(f"{len(q)} point{'s lie' if len(q) != 1 else ' lies'} {t} and say{'s' * (len(q) == 1)} nothing: {', '.join(q[:8])}{'…' if len(q) > 8 else ''}.")
    a, b = (typed.get("datum") or "").strip(), (dem.get("datum") or "").strip()
    if not a or not b:
        notes.append(f"The height reference of {'the points' if not a else 'the file'}{' and of the file' if not a and not b else ''} is not stated. The check only holds when both are "
                     "measured from the same zero.")
    elif a.lower() != b.lower():
        notes.append(f"The heights are given from two references (points: {a}; file: {b}). The difference between them is in every figure here.")
    if own is None:
        notes.append("How exact the points themselves are is not stated, so their own error is not in the figures. The standard asks for points at least twice as exact as the file.")
    elif limit is not None and own > limit / 2:
        notes.append(f"The points are exact to {cm(own)}; the standard asks for at least twice as exact as your limit of {cm(limit)}.")
    if dem.get("kind") != "DTM":
        notes.append("The file shows the top of everything (DSM): a point under a tree or beside a wall looks wrong although the file is right." if dem.get("kind") == "DSM" else
                     "It is not stated whether the file is a DSM or a DTM.")
    if len(used) >= 3:
        from shapely.geometry import MultiPoint
        h = MultiPoint([(p["x"], p["y"]) for p in used]).convex_hull
        if h.geom_type == "Polygon":
            out["hull"] = [[float(a), float(b)] for a, b in h.exterior.coords[:-1]]
    return out


def areas(j, shapes):
    """What the error means for each area: [{'name', 'area_m2', 'mean_m3', 'rmse_m3', 'inside': points on it, 'share': part of it that the points surround}].
    shapes: [(name, polygon in the elevation file's coordinates)]."""
    from shapely.geometry import Point, Polygon
    if j["stats"] is None:
        return []
    used = [Point(p["x"], p["y"]) for p in j["points"] if p["diff"] is not None and p["use"]]
    hull = Polygon(j["hull"]) if j["hull"] else None
    return [{"name": name, "area_m2": float(g.area), "mean_m3": abs(j["stats"]["mean"]) * g.area, "rmse_m3": j["total"] * g.area, "inside": sum(g.covers(q) for q in used),
             "share": float(hull.intersection(g).area / g.area) if hull is not None else 0.0} for name, g in shapes]


def beyond(rows):
    """A sentence about the areas the points do not surround; '' when there is none."""
    out = [r["name"] for r in rows if r["share"] < 0.5 and r["inside"] < 3]
    return (f"The points do not surround {', '.join(out[:6])}{' and more' if len(out) > 6 else ''}: how good the heights are there was not measured." if out else "")


def line(j):
    """The check in one line, for other pages and reports. j: a result of judge(), or None."""
    if j is None:
        return "NOT CHECKED against points measured on the ground"
    if j["stats"] is None:
        return "NOT CHECKED: none of the points has a height in the file"
    kind = "independent point" if j["independent"] else "point"
    return (f"RMSE {cm(j['total'])} at {j['n']} {kind}{'s' * (j['n'] != 1)}, mean {cm(j['stats']['mean'], True)}"
            + (f"; {j['verdict']} of {cm(j['limit'])}" if j["verdict"] else "") + ("" if j["independent"] else "; NOT an independent check" if j["role"] == CONTROL else
                                                                               "; not stated whether independent"))


def control_points(lease_m2):
    """The least number of ground control points IBM's procedure asks for on a lease of this area: five per sq km or part of it, four below one."""
    km2 = lease_m2 / 1e6
    return 4 if km2 < 1 else math.ceil(5 * km2 - 1e-9)


__all__ = ["read_points", "measure", "judge", "areas", "beyond", "line", "awkward", "control_points", "cm", "ROLES", "INDEPENDENT", "CONTROL", "OK", "OUT", "OPEN"]
