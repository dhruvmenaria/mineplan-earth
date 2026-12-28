"""Plan sheets as true-scale PDFs: the surface plan, and the year-wise draft (an overview and a page for every year end).

Both use the frame of the section sheets (survey.drawings): 1:500, 1:1000 or 1:2000, a 25 cm scale bar, the names, purpose and
date MCDR 2017 rule 31(1) asks for (NOT STATED where missing), true north, and a DRAFT note. The map part has the
coordinate grid of the elevation file (or the image's own metres), contours when there is an elevation file, and
only accepted features. Rule 32(1)(a) asks a surface plan for the boundary pillars with latitude and longitude: accepted
points of the category 'marker / reference (unverified)' are listed with theirs, as drawn on the photo, not as surveyed.
What nobody drew is not on the sheet, and the sheet says so.
"""
from __future__ import annotations

import math
import os

from survey.drawings import (BAR, BORDER, HEAD, INK, MUTED, SCALES, SHEETS, STRIP, _label_places, _mix, _tmp, nice_step, particulars,
                             scale_bar, sheet_page, year_colours)
from survey.export import _replace_atomic, _with_suffix
from survey.raster import SurveyError

PANEL, EDGE = 92, 7                       # millimetres: the panel right of the map, room for coordinate labels
CONTOUR = "#a98d6b"
FILLED = "#6b5a45"
DUMP = "#666666"
MARKER = "marker / reference (unverified)"
# category: colour (the palette's order), fill share, hatch. Names on the map and the legend carry the identity too.
STYLE = {"road / track": ("#f47230", 0.35, None), "structure": ("#6a4ce2", 0.45, None), "vegetation": ("#008a17", 0.18, ".."),
         "disturbed / excavated ground": ("#257de0", 0.18, None), "water (candidate)": ("#00b894", 0.4, None),
         "stockpile (candidate)": ("#f2a600", 0.3, "xx"), MARKER: ("#191919", 0.0, None)}
OTHER = ("#666666", 0.08, None)
SMALL = (5000, 10000)                                     # only for maps to look at: see choose()


def choose(area, scale=None, small=False):
    """(sheet, scale) for an area in metres: the most detailed scale on the smallest useful sheet, A3 or larger. small: a site too large for
    1:2000 may be drawn at 1:5000 or 1:10000 (a map to look at, not a plan the rules want at a larger scale)."""
    if scale is not None and scale not in SCALES + (SMALL if small else ()):
        raise SurveyError("The scale must be 1:500, 1:1000 or 1:2000" + (", 1:5000 or 1:10000." if small else "."))
    x0, y0, x1, y1 = area
    order = ([(s, scale) for s in ("A3", "A2", "A1", "A0")] if scale else
             [("A3", 500), ("A3", 1000), ("A2", 1000), ("A1", 1000), ("A2", 2000), ("A1", 2000), ("A0", 2000)]
             + ([(s, k) for k in SMALL for s in ("A3", "A2", "A1", "A0")] if small else []))
    for s, k in order:
        w, h = map_size(s)
        if (x1 - x0) / k * 1000 <= w - 6 and (y1 - y0) / k * 1000 <= h - 6:
            return s, k
    raise SurveyError(f"This area ({x1 - x0:,.0f} × {y1 - y0:,.0f} m) does not fit an A0 sheet at 1:{scale or (SMALL[-1] if small else 2000)}. Choose a smaller area.")


def map_size(sheet):
    W, H = SHEETS[sheet]
    return W - 2 * BORDER - PANEL - 2 * EDGE, H - 2 * BORDER - STRIP - BAR - HEAD - EDGE


def frame_of(area, scale=None, small=False):
    """The bounds of the ground the whole map part of the sheet covers, `area` in its middle."""
    size, k = choose(area, scale, small)
    w, h = map_size(size)
    cx, cy = (area[0] + area[2]) / 2, (area[1] + area[3]) / 2
    return cx - w * k / 2000, cy - h * k / 2000, cx + w * k / 2000, cy + h * k / 2000


class _Map:
    """One sheet with its map axes; keeps names from being printed on top of each other."""

    def __init__(self, title, area, sheet, ctx, scale, notes, small=False):
        self.size, self.k = choose(area, scale, small)
        W, H = SHEETS[self.size]
        self.fig, self.page, self.pt = sheet_page(self.size, title)
        w, h = map_size(self.size)
        self.x0, self.y0, self.w, self.h = BORDER + EDGE, BORDER + STRIP + BAR + EDGE - 1, w, h
        ax = self.ax = self.fig.add_axes([self.x0 / W, self.y0 / H, w / W, h / H])
        self.frame = frame_of(area, scale, small)
        ax.set_xlim(self.frame[0], self.frame[2])
        ax.set_ylim(self.frame[1], self.frame[3])
        for sp in ax.spines.values():
            sp.set_color(INK)
            sp.set_linewidth(0.6)
        step = nice_step(45 * self.k / 1000)
        xs = [i * step for i in range(math.ceil(self.frame[0] / step), math.floor(self.frame[2] / step) + 1)]
        ys = [i * step for i in range(math.ceil(self.frame[1] / step), math.floor(self.frame[3] / step) + 1)]
        ax.set_xticks(xs, [f"{v:.0f} E" for v in xs])
        ax.set_yticks(ys, [f"{v:.0f} N" for v in ys], rotation=90, va="center")
        ax.tick_params(labelsize=5.5, colors=MUTED, width=0.4, length=1.5, pad=1)
        for x in xs:
            ax.plot([x] * len(ys), ys, ls="none", marker="+", ms=5, mew=0.4, color=MUTED, zorder=1.5)
        scale_bar(self.page, self.pt, W, self.k)
        self.strip = lambda notes: particulars(self.page, self.pt, W, sheet, f"1:{self.k} ({self.size} sheet)", ctx["dem"],
                                               [f"Grid: {ctx['crs_label']}."] + notes, 2)
        if notes is not None:                           # None: the caller writes the strip when the panel is done
            self.strip(notes)
        self.px, self.py = W - BORDER - PANEL + 3, H - BORDER - HEAD - 3          # the panel's writing position
        self._north(ctx["north"], W, H)
        self.names, self.left_out = [], 0

    def _north(self, deg, W, H):
        from matplotlib.patches import FancyArrowPatch
        n, x, y = math.radians(deg), W - BORDER - 14, H - BORDER - HEAD - 16
        self.page.add_patch(FancyArrowPatch((x - 7 * math.sin(n), y - 7 * math.cos(n)), (x + 7 * math.sin(n), y + 7 * math.cos(n)),
                                            arrowstyle="-|>", mutation_scale=9, lw=1, color=INK))
        self.page.text(x, y - 11, "true north", ha="center", **dict(self.pt, fontsize=6))
        self.page.text(x, y - 14, f"{abs(deg):.2f}° {'east' if deg > 0 else 'west'} of grid", ha="center", **dict(self.pt, fontsize=5.5, color=MUTED))

    def mm(self, m):
        return m / self.k * 1000

    def place(self, g, text, size=6):
        """Print a name inside a shape: in its middle, else in the largest of nine parts where there is room."""
        from shapely.geometry import box
        g = g.intersection(box(*self.frame))
        if g.is_empty:
            return
        x0, y0, x1, y1 = g.bounds
        w, h = (x1 - x0) / 3, (y1 - y0) / 3
        parts = [g.intersection(box(x0 + i * w, y0 + j * h, x0 + (i + 1) * w, y0 + (j + 1) * h)) for i in range(3) for j in range(3)]
        line = g.area == 0
        for q in [g] + sorted((q for q in parts if not q.is_empty), key=lambda q: -(q.length if line else q.area)):
            c = q.interpolate(0.5, normalized=True) if q.geom_type == "LineString" else q.representative_point()
            if self.name(c.x, c.y, text, size):
                return
        self.left_out += 1

    def name(self, x, y, text, size=6):
        """Print a name unless it would leave the map or cover another one; True when printed."""
        px, py = self.mm(x - self.frame[0]), self.mm(y - self.frame[1])
        w, h = 0.21 * size * len(text) + 0.8, 0.45 * size
        box = (px - w / 2, py - h / 2, px + w / 2, py + h / 2)
        if box[0] < 0 or box[1] < 0 or box[2] > self.w or box[3] > self.h or any(
                box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in self.names):
            return False
        self.names.append(box)
        self.ax.text(x, y, text, ha="center", va="center", color=INK, fontsize=size, zorder=6,
                     bbox=dict(boxstyle="square,pad=0.12", fc="white", ec="none", alpha=0.8))
        return True

    def area(self, g, colour, share, hatch=None, lw=0.6, ls="-", z=2, fill_z=None):
        """fill_z: where the fill goes when it must not cover the contours (they are at 1.8); None: right under the outline."""
        from matplotlib.patches import PathPatch
        from matplotlib.path import Path as P
        from shapely.geometry.polygon import orient
        g = orient(g)                                   # a hole stays empty only when it runs the other way round than its outline
        verts, codes = [], []
        for ring in (g.exterior, *g.interiors):
            c = list(ring.coords)
            verts += c
            codes += [P.MOVETO] + [P.LINETO] * (len(c) - 2) + [P.CLOSEPOLY]
        path = P(verts, codes)
        if share > 0 or hatch:
            self.ax.add_patch(PathPatch(path, fc=_mix(colour, share) if share > 0 else "none", ec=colour, hatch=hatch, lw=0, zorder=z if fill_z is None else fill_z))
        self.ax.add_patch(PathPatch(path, fc="none", ec=colour, lw=lw, ls=ls, zorder=z + 0.1))

    def contours(self, c):
        for q in (c or {}).get("lines", []):
            self.ax.plot(*zip(*q["coords"]), color=CONTOUR, lw=0.5 if q["index"] else 0.25, zorder=1.8)
        for q in (c or {}).get("lines", []):
            if q["index"]:
                for x, y, a in _label_places(q["coords"], 160 * self.k / 1000):
                    if self.frame[0] < x < self.frame[2] and self.frame[1] < y < self.frame[3]:
                        self.ax.text(x, y, f"{q['rl']:g}", rotation=a, ha="center", va="center", fontsize=4.8, color="#7a5f3d", zorder=1.9,
                                     bbox=dict(boxstyle="square,pad=0.1", fc="white", ec="none"))

    # ------------------------------------------------------------------ the panel
    def heading(self, text):
        self.py -= 3
        self.page.text(self.px, self.py, text, **dict(self.pt, fontsize=8, weight="bold"))
        self.py -= 5

    def key(self, text, colour, share, hatch=None, lw=0.8, ls="-", line=False):
        from matplotlib.patches import Rectangle
        if line:
            self.page.plot([self.px, self.px + 8], [self.py] * 2, color=colour, lw=lw, ls=ls)
        else:
            self.page.add_patch(Rectangle((self.px, self.py - 1.4), 8, 2.8, fc=_mix(colour, share) if share > 0 else "white", ec=colour, lw=0.5,
                                          ls=ls, hatch=hatch))
        self.page.text(self.px + 10, self.py, text[:44], **dict(self.pt, fontsize=6.8))
        self.py -= 4.4

    def table(self, head, rows, widths, right=True, size=6.0, pitch=3.5):
        """Rows of text in columns; widths in millimetres. Rows move closer (to 2.3 mm) before any is left out. Returns how many
        did not fit above the title strip."""
        floor = BORDER + STRIP + BAR + 5
        pitch = max(2.3, min(pitch, (self.py - 3.8 - floor) / max(1, len(rows))))
        def put(cells, weight="normal", colour=INK):
            x = self.px
            for i, (c, w) in enumerate(zip(cells, widths)):
                r = right and i > 0
                self.page.text(x + (w if r else 0), self.py, str(c), ha="right" if r else "left",
                               **dict(self.pt, fontsize=size, weight=weight, color=colour))
                x += w
        put(head, colour=MUTED)
        self.py -= 1.8
        self.page.plot([self.px, self.px + sum(widths)], [self.py] * 2, color=MUTED, lw=0.4)
        self.py -= 2
        for n, r in enumerate(rows):
            if self.py < floor - 0.1:
                return len(rows) - n
            put(r, weight="bold" if r[0] == "TOTAL" else "normal")
            self.py -= pitch
        return 0

    def write(self, notes, size=5.6, pitch=2.9):
        """Notes under the table, each one whole; returns those the panel has no room for."""
        import textwrap
        wrapped = [textwrap.wrap(n, 68, initial_indent="• ", subsequent_indent="   ") for n in notes]
        for i, lines in enumerate(wrapped):
            if self.py - 8 * (i == 0) - pitch * (len(lines) - 1) < BORDER + STRIP + BAR + 5:
                return notes[i:]
            if i == 0:
                self.heading("Notes")
            for ln in lines:
                self.page.text(self.px, self.py, ln, **dict(self.pt, fontsize=size))
                self.py -= pitch
            self.py -= 0.8
        return []

    def footnote(self, *texts):
        """What was left out, under the panel; and the free name count."""
        t = [f"{self.left_out} name(s) left out for space"] * bool(self.left_out) + [q for q in texts if q]
        if t:
            self.page.text(self.px, BORDER + STRIP + BAR + 1, "; ".join(t), **dict(self.pt, fontsize=5.5, color=MUTED))


DASHES = ("-", (0, (5, 2)), (0, (1.5, 1.5)), (0, (7, 2, 1.5, 2)))
HATCHES = (None, "////", "....", "xxxx")


def _looks(feats):
    """{what a feature is: (colour, share, hatch, dash, is a line)}. The kind stated for the distance checks comes before the category;
    kinds that share a category share its colour and differ in hatch or dashes."""
    groups = {}
    for f in feats:
        line = f["geom"].geom_type != "Polygon"
        groups.setdefault((STYLE.get(f["category"], OTHER), line), set()).add(_what(f))
    out = {}
    for ((colour, share, hatch), line), texts in groups.items():
        for i, t in enumerate(sorted(texts)):
            out[t, line] = (colour, share, hatch if i == 0 else HATCHES[i % 4], DASHES[i % 4] if line else "-", line)
    return out


def _what(f):
    from survey.setbacks import IGNORE
    kind = "" if f["kind"] == IGNORE else f["kind"]
    return kind or (f["category"] if f["category"] not in ("", "other") else "other, named on the map")


def _features(m, ctx, quiet=False):
    """Draw the accepted features that fall on the sheet, large ones first; returns the legend: {text: look}."""
    import shapely
    from shapely.geometry import box
    frame, items = box(*m.frame), {}
    feats = [f for f in ctx["features"] if f["geom"].intersects(frame)]
    lease = [f for f in feats if f["kind"] == "lease boundary"]
    for f in lease:
        look = (INK, 0, None, (0, (8, 2, 1.5, 2)), True)
        if f["geom"].geom_type == "Polygon":
            m.area(f["geom"], INK, 0, lw=1.4, ls=look[3], z=4)
        else:
            m.ax.plot(*zip(*f["geom"].coords), color=INK, lw=1.4, ls=look[3], zorder=4)
        items["lease boundary"] = look
    rest = [f for f in feats if f not in lease]
    points = [f for f in rest if f["geom"].geom_type == "Point"]
    shapes = sorted((f for f in rest if f not in points), key=lambda f: -f["geom"].area)
    looks = _looks(shapes)
    for f in points:                                   # their names first: they have the least choice of place
        g, colour = f["geom"], "#8a8a8a" if quiet else STYLE.get(f["category"], OTHER)[0]
        m.ax.plot(g.x, g.y, marker="^", ms=3.5, color=colour, mec="white", mew=0.4, zorder=5, ls="none")
        if not quiet:
            items["marks and other points"] = (INK, None, None, "^", True)
            d = 2.6 * m.k / 1000
            if not any(m.name(g.x, g.y + s * d, f["name"][:22], 5.5) for s in (1, -1)):
                m.left_out += 1
    for i, f in enumerate(shapes):
        g = f["geom"]
        line = g.geom_type != "Polygon"
        if quiet:
            items["existing features"] = ("#8a8a8a", 0, None, "-", False)
            m.ax.plot(*zip(*g.coords), color="#8a8a8a", lw=0.6, zorder=3) if line else m.area(g, "#8a8a8a", 0, lw=0.5)
            continue
        text = _what(f)
        colour, share, hatch, dash, _l = look = looks[text, line]
        items[text + (" (line)" if line and (text, False) in looks else "")] = look
        if line:
            m.ax.plot(*zip(*g.coords), color=colour, lw=1.2, ls=dash, zorder=3)
            m.place(g, f["name"][:28])
        else:
            m.area(g, colour, share, hatch, lw=0.8, fill_z=1.4)
            if m.mm(1) ** 2 * g.area > 60:             # the name goes where no smaller shape lies on top
                inner = [q["geom"] for q in shapes[i + 1:] if q["geom"].geom_type == "Polygon" and q["geom"].intersects(g)]
                free = g.difference(shapely.union_all(inner)) if inner else g
                m.place(g if free.is_empty else free, f["name"][:28])
            else:
                m.left_out += 1
    return items


def _legend(m, items):
    for text, (colour, share, hatch, dash, line) in sorted(items.items(), key=lambda q: (q[0] != "lease boundary", q[0])):
        if dash == "^":
            m.page.plot([m.px + 4], [m.py], marker="^", ms=3.5, color=colour, ls="none")
            m.page.text(m.px + 10, m.py, text, **dict(m.pt, fontsize=6.8))
            m.py -= 4.4
        else:
            m.key(text, colour, share, hatch, ls=dash, line=line, lw=1.4 if text == "lease boundary" else 1.0)


def ground_lines(dem, area, interval=None, scale=None, smooth_m=0.5):
    """(contours, note) for the whole map part of a sheet over `area` (bounds). interval None: the smallest of 0.5, 1, 2, 5 and 10 m that gives at
    most 25 levels (10 m is the most MCDR 2017 rule 32(1)(b)(vi) allows). Ground without contours is a note, not an error."""
    import numpy as np
    from shapely.geometry import box
    from survey.contours import contours
    from survey.terrain import read_surface
    a, _b, c, _d, e, f = dem.transform
    extent = box(c, f + dem.height * e, c + dem.width * a, f)
    ground, asked = box(*frame_of(area, scale)).intersection(extent), box(*area)
    have = asked.intersection(extent).area / asked.area
    if have <= 0:
        return None, "No contours: the elevation file does not cover this area."
    note = "" if have > 0.999 else f"The elevation file covers {have * 100:.0f} % of the chosen area: no contours elsewhere."
    try:
        if interval is None:
            z = read_surface(dem, ground.bounds, margin=0, max_cells=100_000).z
            lo, hi = np.nanpercentile(z, [1, 99])
            interval = next((i for i in (0.5, 1, 2, 5) if (hi - lo) / i <= 25), 10)
        return contours(dem, ground, interval, smooth_m), note
    except SurveyError as exc:
        return None, f"No contours: {exc}"


def surface_plan(ctx, sheet, scale=None):
    """The surface-plan figure. ctx (survey.session.sheet_inputs): dem or None, crs_label, north, area (bounds), features, markers;
    and from ground_lines: contours or None, contour_note."""
    notes = ["Only features drawn and accepted by the reviewer are shown; what nobody drew is not on this plan.",
             "Traced on the drone photo: positions are as good as the photo's positioning, not a boundary survey."]
    if not any(f["kind"] == "lease boundary" for f in ctx["features"]):
        notes.append("NO LEASE BOUNDARY is marked in this project.")
    c = ctx.get("contours")
    notes += _contour_notes(ctx)
    m = _Map("SURFACE PLAN", ctx["area"], sheet, ctx, scale, notes)
    m.contours(c)
    items = _features(m, ctx)
    m.py -= 26
    m.heading("Legend")
    _legend(m, items)
    if c:
        m.key(f"contour every {c['interval']:g} m, every fifth heavier", CONTOUR, 0, line=True, lw=0.5)
    more = 0
    if ctx["markers"]:
        m.heading("Marks and pillars (as drawn, not surveyed)")
        more = m.table(["Name", "Latitude", "Longitude"], [[q["name"][:16], _dms(q["lat"], "NS"), _dms(q["lon"], "EW")] for q in ctx["markers"]],
                       (28, 28, 28))
    m.footnote(f"{more} mark(s) not listed" if more else "")
    return m


def _contour_notes(ctx):
    c = ctx.get("contours")
    if not c:
        return [ctx.get("contour_note") or "No contours: no elevation file was used."]
    return ([f"Contours every {c['interval']:g} m, ground smoothed {c['smooth_m']:g} m."] + c["warnings"] + [ctx["contour_note"]] * bool(ctx.get("contour_note"))
            + (["Heights from a DSM: over trees, sheds and vehicles the contours follow their tops."] if ctx["dem"].kind != "DTM" else []))


def _dms(v, letters):
    """26°55'30.51"N, to a hundredth of a second (about 0.3 m)."""
    t = round(abs(v) * 360000)
    return f"{t // 360000}°{t // 6000 % 60:02d}'{t % 6000 / 100:05.2f}\"{letters[0] if v >= 0 else letters[1]}"


def year_area(ctx, p_limit, dump=None, scale=None, margin=12.0):
    """The bounds a year-wise sheet shows: pit and dump, and the lease as well when that needs no larger sheet or smaller scale."""
    import shapely
    near = shapely.union_all([g for g in (p_limit, dump) if g is not None]).buffer(margin).bounds
    lease = [f["geom"] for f in ctx["features"] if f["kind"] == "lease boundary"]
    wide = shapely.union_all([shapely.box(*near), *lease]).bounds
    try:
        return wide if choose(wide, scale) == choose(near, scale) else near
    except SurveyError:
        return near


def year_plan(ctx, sheet, p, page, scale=None):
    """The year-wise figure. page: None for the overview, else the index of the year whose end it shows. ctx as for surface_plan, and
    pit, dump (uids), limit, dump_geom, name (of the pit limit), when."""
    import shapely
    from survey.wastedump import dump_shapes, dumped
    from survey.yearplan import end_shapes, fill_shapes, opened, road_shape, year_shapes
    years, cols = p["years"], year_colours(len(p["years"]))
    last = len(years) - 1 if page is None else page
    title = "YEAR-WISE PLAN — ALL YEARS" if page is None else f"YEAR-WISE PLAN — END OF {years[page]['year']}"
    notes = [f"A first draft worked out {ctx['when']} for the mining engineer, not a mine plan.",
             ("Colour: the year in which the ground is first dug. " if page is None else "Colour: dug in this year; grey: dug before. ")
             + f"Thin lines: benches at the end of {years[last]['year']}, with the level of each floor."] + _contour_notes(ctx)
    m = _Map(title, ctx["area"], sheet, ctx, scale, None)
    back = fill_shapes(p, last)
    filled = shapely.union_all([q["geom"] for q in back])

    def label(g, text, size, least=0):                  # on the part that is not filled back, if that part can hold it
        seen = g.difference(filled)
        if m.mm(1) ** 2 * seen.area > least:
            m.place(seen, text, size)
        elif not least:
            m.place(g, text, size)
    m.contours(ctx.get("contours"))
    heap, new = dump_shapes(p, last), dumped(p, page) if page is not None else []
    if ctx["dump_geom"] is not None and p["grid"].get("dump") is None:                 # a plan without the dump worked out: only its area
        m.area(ctx["dump_geom"], DUMP, 0.12, "xx", lw=0.8, z=2.2)
        m.place(ctx["dump_geom"], "waste dump")
    elif ctx["dump_geom"] is not None:
        m.area(ctx["dump_geom"], DUMP, 0, lw=0.8, ls=(0, (4, 2)), z=2.2)
        for q in sorted(heap, key=lambda q: -q["geom"].area):
            m.area(q["geom"], DUMP, 0.12 if q["what"] == "flat" else 0.4, "xx" if q["what"] == "flat" else None, lw=0, z=2.2)
        for g in new:
            m.area(g, cols[page], 0.3, "xx", lw=0, z=2.25)
        for q in heap:
            m.area(q["geom"], INK, 0, lw=0.35, z=3)
        for q in heap:
            if q["what"] == "flat" and m.mm(1) ** 2 * q["geom"].area > 90:
                m.place(q["geom"], f"dump RL {q['rl']:g}", 5.5)
    items = _features(m, dict(ctx, features=[f for f in ctx["features"] if f["uid"] not in (ctx["pit"], ctx["dump"])]), quiet=True)
    if page is None:
        first = opened(p)
        for i, g in first:
            m.area(g, cols[i], 0.5, lw=0.3, z=2.4)
        for i in range(len(years)):                     # the year is written on its ground: colour is not the only sign
            g = max((g for k, g in first if k == i), key=lambda g: g.area, default=None)
            if g is not None:
                label(g, years[i]["year"], 6)
    else:
        for q in end_shapes(p, page):
            m.area(q["geom"], "#9a9a9a", 0.25, lw=0, z=2.3)
        for q in year_shapes(p, page):
            soil = q["what"] == "cover"
            m.area(q["geom"], cols[page], 0.2 if soil else 0.55, "////" if soil else None, lw=0, z=2.4)
    ends = sorted(end_shapes(p, last), key=lambda q: -q["geom"].area)
    for q in ends:
        m.area(q["geom"], INK, 0, lw=0.35, z=3)
    road = road_shape(p, page)
    for q in back:                                      # over the floors it covers
        m.area(q["geom"], FILLED, 0.16 if page is None else 0.3, "....", lw=0.9, z=3.2)
    done, apart = shapely.Polygon(), []
    if road is not None:
        for g in getattr(road["geom"], "geoms", [road["geom"]]):
            m.area(g, INK, 0.04, lw=0.6, z=3.4)
        m.ax.plot(*zip(*[q[:2] for q in road["line"]]), color=INK, lw=0.4, ls=(0, (6, 3)), zorder=3.5)
        done = road["geom"]
        x, y, rl = road["line"][-1]
        if not m.name(x, y, f"road RL {rl:g}" if abs(rl - round(rl, 1)) < 1e-6 else f"road RL {rl:.1f}", 5.5):
            m.left_out += 1
    for q in (q for q in ends if q["what"] == "road"):  # dug already, but the road from the entrance does not reach it yet
        rest = q["geom"].difference(done.buffer(1))
        apart += [g for g in getattr(rest, "geoms", [rest]) if g.area > 3 * p["road"]["width"]]
    for g in apart:
        m.area(g, INK, 0.04, lw=0.6, ls=(0, (3, 2)), z=3.4)
    for q in back:
        if m.mm(1) ** 2 * q["geom"].area > 90:
            m.place(q["geom"], f"filled to RL {q['rl']:.1f}", 5.5)
    for q in ends:
        if q["rl"] is not None:
            label(q["geom"], f"RL {q['rl']:g}", 5.5, 90)
    m.area(ctx["limit"], INK, 0, lw=1.3, z=4)
    m.py -= 26
    m.heading("Legend")
    m.key(f"pit limit: {ctx['name']}", INK, 0, line=True, lw=1.3)
    _legend(m, items)
    if ctx["dump_geom"] is not None:
        if p["grid"].get("dump") is None:
            m.key("waste dump", DUMP, 0.12, "xx")
        else:
            m.key("edge of the dump area", DUMP, 0, line=True, ls=(0, (4, 2)))
        if heap:
            m.key("waste dump: top and terraces", DUMP, 0.12, "xx")
            m.key("waste dump: sides", DUMP, 0.4)
        if new:
            m.key(f"put on the dump in {years[page]['year']}", cols[page], 0.3, "xx")
    if page is None:
        few = len(years) <= 8                           # more years: one colour getting stronger, and the names on the map
        for y, c in list(zip(years, cols)) if few else [(years[0], cols[0]), (years[-1], cols[-1])]:
            m.key(f"first dug in {y['year']}" + ("" if few else " (first)" if y is years[0] else " (last)"), c, 0.5)
    else:
        m.key(f"dug in {years[page]['year']}", cols[page], 0.55)
        if any(q["what"] == "cover" for q in year_shapes(p, page)):
            m.key("cover only, dug first", cols[page], 0.2, "////")
        if page:
            m.key("dug in earlier years", "#9a9a9a", 0.25)
    if road is not None:
        r = p["road"]
        m.key(f"haul road {r['width']:g} m wide, 1 in {r['grade']:g}", INK, 0.04)
    if apart:
        m.key("haul road, part not joined yet", INK, 0.04, ls=(0, (3, 2)))
    if back:
        m.key("waste filled back by then" if page is not None else "waste filled back by the end", FILLED, 0.3, "....")
    if ctx.get("contours"):
        m.key(f"ground today, every {ctx['contours']['interval']:g} m", CONTOUR, 0, line=True, lw=0.5)
    n = lambda v: "—" if v is None else f"{v:,.0f}"
    m.heading("Quantities" + ("" if page is None else f" to the end of {years[page]['year']}"))
    rows, room = [], 0.0
    keys = ["rom_t", "saleable_t", "cover_m3", "waste_m3"] + ["backfill_m3"] * (p["grid"].get("fills") is not None)
    for y in years[:last + 1]:
        room = None if room is None or y["dump_room_m3"] is None else room + y["dump_room_m3"]
        rows.append([y["year"], *(n(y[k]) for k in keys), n(room)])
    t = [sum(y[k] for y in years[:last + 1]) for k in keys]
    head = ["Year", "ROM t", "Saleable t", "Cover m³", "Rejects m³"] + ["Filled m³"] * (len(keys) > 4) + ["Dump room*"]
    more = m.table(head, rows + [["TOTAL", *map(n, t), ""]], (13, 14, 14, 14, 14, 16) if len(keys) == 4 else (11, 12.5, 12.5, 12, 12, 12, 13),
                   size=5.3 if len(keys) == 4 else 4.9)
    m.page.text(m.px, m.py - 1, "* m³ of dump needed by the end of that year, topsoil apart", **dict(m.pt, fontsize=5, color=MUTED))
    m.py -= 4
    m.strip(notes + m.write(p["findings"]))
    m.footnote(f"{more} row(s) of the table do not fit: see the CSV" if more else "")
    return m


def _write(out_path, pages, tick=None):
    from matplotlib import rc_context
    from matplotlib.backends.backend_pdf import PdfPages
    out = _with_suffix(out_path, ".pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp, info = _tmp(out), []
    try:
        with rc_context({"pdf.fonttype": 42, "font.family": "DejaVu Sans", "hatch.linewidth": 0.3, "text.parse_math": False}), PdfPages(tmp) as pdf:
            for i, make in enumerate(pages):
                if tick:
                    tick(i / len(pages))
                m = make()
                pdf.savefig(m.fig)
                info.append({"sheet": m.size, "scale": m.k, "names_left_out": m.left_out})
        _replace_atomic(tmp, out)
    finally:
        if tmp.exists():
            os.unlink(tmp)
    return out, info


def surface_plan_pdf(ctx, out_path, sheet, scale=None, tick=None):
    """Writes the surface plan; returns (path, [{'sheet', 'scale', 'names_left_out'}])."""
    return _write(out_path, [lambda: surface_plan(ctx, sheet, scale)], tick)


def year_plan_pdf(ctx, out_path, sheet, p, scale=None, tick=None):
    """An overview page and one page for each year end, all at one scale; returns (path, [one record a page])."""
    return _write(out_path, [lambda i=i: year_plan(ctx, sheet, p, i, scale) for i in (None, *range(len(p["years"])))], tick)


__all__ = ["surface_plan_pdf", "year_plan_pdf", "surface_plan", "year_plan", "year_area", "ground_lines", "frame_of", "choose"]
