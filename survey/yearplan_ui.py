"""The 'Year-wise plan' step: benches, cover, tonnes and years are typed (nothing is assumed), the draft is worked out on the
app's worker, shown as a table and as map layers, and saved as CSV and DXF."""
from __future__ import annotations

import hashlib
import re
import time
import tkinter as tk
import uuid
from tkinter import messagebox, ttk

from guided_ui import Page, open_path
from survey.drawings import SCALES
from survey.setbacks import LEASE
from survey.terrain_ui import _write_csv
from survey.ui import SheetFields, _scroll_body
from survey.wastedump import NEAR_PIT
from survey.yearplan import OLD_PIT, SIDES

NO_DUMP = "(no dump chosen)"
FIELDS = (
    ("Pit and benches in the mineral", (("floor_rl", "Deepest floor (RL, m)"), ("bench_h", "Bench height (m)"), ("berm_w", "Bench width (m)"),
                                        ("face_deg", "Face slope (degrees)"), ("min_width", "Narrowest working width (m, optional)"))),
    ("Soil and cover, dug first and apart", (("cover_m", "Cover thickness (m, 0 = none)"), ("topsoil_m", "of which topsoil (m)"),
                                             ("cover_bench_h", "Bench height (m)"), ("cover_berm_w", "Bench width (m)"),
                                             ("cover_face_deg", "Face slope (degrees)"), ("ahead_m", "Kept ahead of the mineral (m)"))),
    ("Mineral, years and production", (("density", "Density (t/m³)"), ("recovery_pct", "Recovery (%)"), ("swell", "Swell factor (optional)"),
                                       ("years", "Number of years"), ("first_year", "First year (like 2027-28)"),
                                       ("target_t", "Target (ROM t a year; blank = share evenly)"), ("max_t", "Limit (ROM t a year, optional)"))),
    ("Haul road into the pit (leave blank for none)", (("road_width", "Full width with drain and bund (m)"), ("road_grade", "Gradient, 1 in …"),
                                                       ("road_radius", "Tightest turn, on the centre line (m)"))),
    ("Backfilling the worked-out part (leave blank for none)", (("fill_top", "Top of the fill (RL, m)"), ("fill_slope", "Its side slope (degrees)"),
                                                                ("fill_keep", "Kept behind the digging (m)"))))
NAMES = {k: t.split(" (")[0] for _g, rows in FIELDS for k, t in rows} | {
    "road_width": "Haul road width", "road_grade": "Haul road gradient, 1 in", "road_radius": "Haul road tightest turn", "fill_top": "Top of the fill",
    "fill_slope": "Side slope of the fill", "fill_keep": "Fill kept behind the digging", "dump_top": "Top of the dump",
    "dump_slope": "Side slope of the dump", "dump_lift": "Height of the dump's terraces", "dump_berm": "Width of the dump's terraces"}
ENTRY = tuple(f"{s} side" for s in SIDES)


def number(var, name, needed=False, whole=False):
    from survey.gcp import parse_coordinate
    t = var.get().strip()
    if not t:
        if needed:
            raise ValueError(f"State the {name[0].lower() + name[1:]}.")
        return None
    try:
        v = parse_coordinate(t, False, "x")           # 108,396 is a number; 2,5 is refused, never read as 25
    except Exception as exc:
        raise ValueError(f"{name}: {exc}") from None
    if whole and v != int(v):
        raise ValueError(f"{name} must be a whole number.")
    return int(v) if whole else v


def stated(rec):
    """The typed values of a saved plan with their full names, in the groups of the page: [(group, [(name, value)])]. '' = left blank."""
    typed, out = rec["typed"], []
    clean = lambda t: re.sub(r" \(\)", "", re.sub(r"[,;]? ?(optional|blank = [^)]*|0 = none|like 2027-28)", "", t))
    for group, rows in FIELDS:
        group, lines = group.split(" (")[0], [(clean(t), typed.get(k, "")) for k, t in rows]
        if rows[0][0] == "road_width":
            lines = lines + [("Enters the pit at", rec["entry_name"])] if rec.get("road_spec") else [("Haul road", "none in this plan")]
        elif rows[0][0] == "fill_top" and not rec.get("fill_spec"):
            lines = [("Backfilling", "none in this plan")]
        elif rows[0][0] == "density":
            lines = [(t, v or ("none: what the pit holds is shared evenly" if k == "target_t" else "")) for (k, _t), (t, v) in zip(rows, lines)]
            lines.append(("The working starts from", rec["start"] if rec["start"] == OLD_PIT else f"{rec['start']} side"))
        out.append((group, lines))
    spec = rec.get("dump_spec")
    units = {"dump_top": " (RL, m)", "dump_slope": " (degrees)", "dump_lift": " (m)", "dump_berm": " (m)"}
    out.append(("Waste dump", [(NAMES[k] + u, typed.get(k, "")) for k, u in units.items()]
                + [("Dumping starts at the", spec["start"] if spec["start"] == NEAR_PIT else f"{spec['start']} side")] if spec else
                [("Waste dump", "its area only" if rec.get("dump") else "none in this plan")]))
    return out


class SurveyPlanPage(Page):
    title = "Year-wise plan"

    def __init__(self, shell):
        super().__init__(shell)
        self.ss = shell.survey
        self.made = None                      # this session's plan with its grids: {'when', 'plan', 'info', …}
        b = _scroll_body(self)
        ttk.Label(b, wraplength=860, style="Muted.TLabel", text=(
            "A first draft of what is dug each year inside a pit limit you drew. The pit is laid out in benches, soil and other "
            "cover are dug in benches of their own ahead of the mineral, and every year ends with a pit that follows the same bench "
            "rules. Take the figures from the lease papers: nothing is filled in for you. It is a starting point for the "
            "mining engineer, not a mine plan.")).pack(anchor="w", pady=(2, 8))
        r = ttk.Frame(b)
        r.pack(anchor="w")
        self.pit, self.dump, self.start = tk.StringVar(), tk.StringVar(value=NO_DUMP), tk.StringVar(value=OLD_PIT)
        ttk.Label(r, text="Pit limit").grid(row=0, column=0, sticky="w")
        self.pit_box = ttk.Combobox(r, textvariable=self.pit, state="readonly", width=46)
        self.pit_box.grid(row=0, column=1, padx=6, pady=2)
        ttk.Label(r, text="start from the").grid(row=0, column=2, padx=(8, 4))
        ttk.Combobox(r, textvariable=self.start, values=(OLD_PIT, *SIDES), state="readonly", width=11).grid(row=0, column=3)
        ttk.Label(r, text="Waste dump").grid(row=1, column=0, sticky="w")
        self.dump_box = ttk.Combobox(r, textvariable=self.dump, state="readonly", width=46)
        self.dump_box.grid(row=1, column=1, padx=6, pady=2)
        self.vars = {}
        for row, fields in ((2, (("dump_top", "top of the dump (RL, m)"), ("dump_slope", "its side slope (degrees)"))),
                            (3, (("dump_lift", "terraces: height (m)"), ("dump_berm", "width (m)")))):
            q = ttk.Frame(r)
            q.grid(row=row, column=1, columnspan=3, sticky="w", padx=6, pady=(0, 2))
            for k, t in fields:
                self.vars[k] = tk.StringVar()
                ttk.Label(q, text=t).pack(side="left", padx=(0, 4))
                ttk.Entry(q, textvariable=self.vars[k], width=8).pack(side="left", padx=(0, 12))
        self.dump_from = tk.StringVar(value=NEAR_PIT)
        ttk.Label(q, text="dumping starts at the").pack(side="left", padx=(0, 4))
        self.dump_from_box = ttk.Combobox(q, textvariable=self.dump_from, values=(NEAR_PIT, *ENTRY), state="readonly", width=15)
        self.dump_from_box.pack(side="left")
        self._uids, self._entries = {}, {}
        for title, rows in FIELDS:
            f = ttk.LabelFrame(b, text=title, padding=8)
            f.pack(fill="x", pady=(8, 0))
            for i, (k, t) in enumerate(rows):
                self.vars[k] = tk.StringVar()
                ttk.Label(f, text=t).grid(row=i // 2, column=2 * (i % 2), sticky="w", padx=(0, 4), pady=2)
                ttk.Entry(f, textvariable=self.vars[k], width=10).grid(row=i // 2, column=2 * (i % 2) + 1, sticky="w", padx=(0, 18))
            if rows[0][0] == "road_width":
                self.entry = tk.StringVar(value=ENTRY[0])
                ttk.Label(f, text="Enters the pit at").grid(row=1, column=2, sticky="w", padx=(0, 4))
                self.entry_box = ttk.Combobox(f, textvariable=self.entry, state="readonly", width=30)
                self.entry_box.grid(row=1, column=3, sticky="w")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(10, 0))
        ttk.Button(r, text="Work out the plan", command=self.run).pack(side="left")
        ttk.Button(r, text="Show the years on the map", command=self.show_years).pack(side="left", padx=6)
        ttk.Button(r, text="Save CSV and DXF", command=self.save).pack(side="left")
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Make the plan sheets (PDF)", command=self.make_sheets).pack(side="left")
        ttk.Label(r, text="scale").pack(side="left", padx=(8, 4))
        self.scale = tk.StringVar(value="automatic")
        ttk.Combobox(r, textvariable=self.scale, values=("automatic", *(f"1:{v}" for v in SCALES)), state="readonly", width=10).pack(side="left")
        ttk.Label(r, text="one page for all years, then one for each year end", style="Muted.TLabel").pack(side="left", padx=8)
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(6, 0))
        ttk.Button(r, text="Make the plan report (PDF)", command=self.make_report).pack(side="left")
        ttk.Label(r, text="tables, waste, distance checks, open points and all drawings in one file", style="Muted.TLabel").pack(side="left", padx=8)
        self.sheet_fields = SheetFields(b, self.ss)                # the names printed on the sheets and the report
        self.sheet_fields.pack(anchor="w", pady=(6, 0))
        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(8, 4))
        cols = (("year", "Year", 74), ("rom", "ROM (t)", 84), ("sale", "Saleable (t)", 88), ("moves", "Moves out (m)", 94), ("cover", "Cover (m³)", 84),
                ("waste", "Rejects (m³)", 84), ("back", "Filled back (m³)", 100), ("room", "For the dump, total (m³)", 146), ("heap", "Dump RL", 62), ("deep", "Pit RL", 54))
        self.table = ttk.Treeview(b, columns=[c for c, _t, _w in cols], show="headings", height=7, selectmode="none")
        for c, t, w in cols:
            self.table.heading(c, text=t)
            self.table.column(c, width=w, anchor="w" if c == "year" else "e", stretch=c == "room")
        self.table.pack(fill="x")
        self.notes = ttk.Label(b, wraplength=860, justify="left")
        self.notes.pack(anchor="w", pady=(6, 0))
        self._proj, self._shown = None, None

    # ------------------------------------------------------------------ actions
    def _error(self, text):
        messagebox.showerror("Year-wise plan", str(text), parent=self)

    def run(self):
        ss = self.ss
        if self.app.busy or not ss.active:
            return
        from survey import yearplan as Y
        from survey.backfill import Fill
        from survey.haulroad import HaulRoad
        from survey.setbacks import plan_notes
        from survey.wastedump import Dump, add_dump
        try:
            info = ss.dem()
            if info is None:
                raise ValueError("Choose the elevation file (DSM or DTM) in step 5 first.")
            pit = self._uids.get(self.pit.get())
            if pit is None:
                raise ValueError("Draw the final edge of the pit as a polygon in Map & review and accept it, then choose it here.")
            dump = self._uids.get(self.dump.get())
            if dump == pit:
                raise ValueError("The dump cannot be the pit limit itself.")
            v = {k: number(var, NAMES.get(k, k)) for k, var in self.vars.items()
                 if k not in ("years", "first_year") and not k.startswith("dump_")}
            road = {k: v.pop("road_" + k) for k in ("width", "grade", "radius")}
            fill = {k: v.pop("fill_" + t) for k, t in (("top_rl", "top"), ("slope_deg", "slope"), ("keep_m", "keep"))}
            road, fill = (q if any(x is not None for x in q.values()) else None for q in (road, fill))
            target, most = v.pop("target_t"), v.pop("max_t")
            v["topsoil_m"], v["min_width"] = v["topsoil_m"] or 0.0, v["min_width"] or 0.0
            design = Y.Design(**v).check()
            years = number(self.vars["years"], NAMES["years"], needed=True, whole=True)
            first = self.vars["first_year"].get().strip()
            Y.year_names(first, max(1, min(years, 30)))
            heap = {k: number(self.vars["dump_" + t], NAMES["dump_" + t], needed=dump is not None and t in ("top", "slope"))
                    for k, t in (("top_rl", "top"), ("slope_deg", "slope"), ("lift_m", "lift"), ("berm_m", "berm"))}
            heap = dict(heap, start=self.dump_from.get() if self.dump_from.get() == NEAR_PIT else self.dump_from.get().removesuffix(" side"))
            if dump:
                Dump(**heap).check()
            limit, worked = ss.on_dem(pit, info), ss.worked_ground(pit, info)
            area, lease = ss.on_dem(dump, info) if dump else None, ss.lease_area(info)
            entry = self._entries.get(self.entry.get()) if road else None
            if road:
                road.update(side="" if entry else self.entry.get().removesuffix(" side"), at=ss.road_entry(entry, limit, info) if entry else None)
                HaulRoad(**road).check()
            if fill:
                Fill(**fill).check(design)
            check = self._distance_check(pit)
        except Exception as exc:
            self._error(exc)
            return
        start, path, when = self.start.get(), ss.project.path, time.strftime("%Y-%m-%d %H:%M:%S")
        typed = {k: var.get().strip() for k, var in self.vars.items()}
        name, where = ss.project.feature(pit).name, ss.project.feature(entry).name if entry else self.entry.get()

        def work(token, log, progress):
            def tick(f):
                token.check()
                progress(f, "Year-wise plan: laying out " + ("the haul road, " if road else "") + "benches and years…")
            p = Y.plan(info, limit, design, years, start, target, most, worked, first, tick=tick, road=HaulRoad(**road) if road else None,
                       fill=Fill(**fill) if fill else None)
            room = None
            if area is not None:
                progress(0.97, "Year-wise plan: building up the dump…")
                room = {"room_m3": add_dump(p, info, area, Dump(**heap), limit, lease).rooms[-1]}
            p["findings"] = plan_notes(check()) + p["findings"]
            return p, room

        def done(res):
            p, room = res
            if not (ss.active and ss.project.path == path):
                return
            keys = ("years", "total", "findings", "holds_t", "left_t", "target_t", "max_t", "asked_years", "start", "cell_m", "design")
            ss.save_yearplan(dict({k: p[k] for k in keys}, when=when, pit=pit, name=name, dump=dump, room=room, typed=typed,
                                  road_spec=road, road_from=entry, entry_name=where, fill_spec=fill,
                                  dump_spec=heap if dump else None, dem_name=info.name, datum=info.datum))
            self.made = {"when": when, "plan": p, "info": info, "limit": limit, "dump": area}
            t = p["total"]
            self.app.status.set(f"Plan for {name}: {t['rom_t']:,.0f} t ROM in {len(p['years'])} year(s).")
            self.shell.refresh()
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def _distance_check(self, pit):
        """A function giving the distance checks of step 6 for this pit, with its inputs read now; None when no rules are chosen there."""
        from survey import setbacks as S
        st = self.ss.setback_state()
        if st["rules"] not in S.RULES:
            return lambda: None
        working, near, frame, _back = self.ss.setback_inputs(pit)
        return lambda: S.check(working, near, st["rules"], frame=frame, margin=st["margin"], barrier=st["barrier"], barrier_source=st["barrier_source"])

    def source(self):
        """A function giving the saved plan with its grids (worked out again from the typed values when it is not in memory), to
        be called on the worker; its .rec is the saved record. None when there is no plan that still holds."""
        ss = self.ss
        rec = ss.yearplan() if ss.active else None
        if not rec or rec["stale"]:
            return None
        if not (self.made and self.made["when"] == rec["when"]):
            info = ss.dem()
            limit, worked = ss.on_dem(rec["pit"], info), ss.worked_ground(rec["pit"], info)
            area = ss.on_dem(rec["dump"], info) if rec.get("dump") else None

        def give():
            if not (self.made and self.made["when"] == rec["when"]):
                from survey.yearplan import replan
                p = replan(info, limit, worked, rec, area)
                for y, old in zip(p["years"], rec["years"]):
                    y.update(old)
                p["findings"] = rec["findings"]
                self.made = {"when": rec["when"], "plan": p, "info": info, "limit": limit, "dump": area}
            return self.made
        give.rec = rec
        return give

    def _current(self):
        try:
            got = self.source()
        except Exception as exc:
            self._error(exc)
            return None
        if got is None:
            messagebox.showinfo("Year-wise plan", "Press 'Work out the plan' first: the drawings are made from a plan that still holds.",
                                parent=self)
        return got

    def show_years(self):
        got = None if self.app.busy else self._current()
        if not got:
            return
        rec = got.rec

        def work(token, log, progress):
            from survey.wastedump import dump_shapes
            from survey.yearplan import fill_shapes, road_shape, year_shapes
            progress(0.3, "Year-wise plan: outlining the years…")
            made = got()
            p, info = made["plan"], made["info"]
            n, road = len(p["years"]), road_shape(p)
            out = [_layer(rec, info, y["year"], year_shapes(p, i), i) for i, y in enumerate(p["years"])]
            out.append(_layer(rec, info, "fill", [dict(q, what="fill") for q in fill_shapes(p, n - 1)], n))
            out.append(_layer(rec, info, "haul road", [{"what": "road", "geom": g} for g in getattr(road["geom"], "geoms", [road["geom"]])]
                              if road else [], n + 1, road and road["line"]))
            out.append(_layer(rec, info, "dump", dump_shapes(p, n - 1), n + 2))
            return out

        def done(records):
            self.ss.show_plan_layers([r for r in records if r])
            self.shell.refresh()
            self.shell.show("survey_map")
            mp = self.shell.pages["survey_map"]
            mp.select(rec["pit"])
            mp.zoom_to()
            mp.set_status("Each year is an overlay layer: hide or show it under Survey image → Overlay layers.")
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def save(self):
        got = None if self.app.busy else self._current()
        if not got:
            return
        rec = got.rec
        folder = self.ss.project.folder / "plans"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"year_plan_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey.drawings import plan_dxf
            from survey.wastedump import dump_foot, dump_shapes
            from survey.yearplan import fill_shapes, road_shape, year_shapes
            progress(0.3, "Year-wise plan: writing the files…")
            made = got()
            p = made["plan"]
            keys = ["rom_t", "saleable_t", "mineral_m3", "cover_m3", "topsoil_m3", "waste_m3", "dump_room_m3", "topsoil_room_m3", "area_m2",
                    "deepest_rl", "advance_m", "waste_loose_m3", "backfill_m3", "road_rl", "road_m", "dump_m3", "dump_rl", "dump_area_m2", "dump_ready_m2"]
            rows = [[y["year"], *(y.get(k) for k in keys)] for y in p["years"]]
            rows.append(["TOTAL", *(p["total"].get(k) for k in keys)])
            rows += [["NOTE", f] for f in p["findings"]]
            rows += [["VALUE", f"{NAMES.get(k, k)}: {v}"] for k, v in rec["typed"].items() if v]
            rows += [["VALUE", f"Heights: {rec['dem_name']}, reference {rec['datum'] or 'NOT STATED'}; starts from the {rec['start']}"],
                     *([["VALUE", f"Haul road enters at: {rec['entry_name']}"]] if rec.get("road_spec") else []),
                     *([["VALUE", f"Dumping starts at the: {rec['dump_spec']['start']}"]] if rec.get("dump_spec") else []),
                     ["NOTE", "DRAFT for the mining engineer, not a mine plan. Rejects and cover without topsoil go to the dump; topsoil is "
                              "stored apart."]]
            _write_csv(out.with_suffix(".csv"), ["year", *keys], rows)
            plan_dxf([(y["year"], year_shapes(p, i)) for i, y in enumerate(p["years"])], made["limit"], made["dump"], made["info"], out,
                     f"Year-wise draft of {rec['name']}", road_shape(p), [(y["year"], fill_shapes(p, i)) for i, y in enumerate(p["years"])],
                     [(y["year"], dump_shapes(p, i), dump_foot(p, i)) for i, y in enumerate(p["years"])])
            return out

        def done(res):
            self.app.status.set(f"Saved {res}.csv and .dxf")
            open_path(folder, self)
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def make_sheets(self):
        got = None if self.app.busy else self._current()
        if not got:
            return
        ss, rec = self.ss, got.rec
        try:
            sheet, ctx = self._sheet_context(rec)
        except Exception as exc:
            self._error(exc)
            return
        scale = self._scale()
        out = ss.project.folder / "plans" / f"year_plan_sheets_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey import plansheet as S
            progress(0.1, "Plan sheets: reading the plan and the ground…")
            made = got()
            ctx.update(limit=made["limit"], dump_geom=made["dump"])
            ctx["area"] = S.year_area(ctx, made["limit"], made["dump"], scale)
            S.choose(ctx["area"], scale)
            ctx["contours"], ctx["contour_note"] = S.ground_lines(made["info"], ctx["area"], scale=scale)

            def tick(f):
                token.check()
                progress(0.3 + 0.7 * f, "Plan sheets: drawing the pages…")
            return S.year_plan_pdf(ctx, out, sheet, made["plan"], scale, tick)

        def done(res):
            pdf, pages = res
            q = pages[0]
            self.app.status.set(f"Saved {pdf}: {len(pages)} pages, {q['sheet']} at 1:{q['scale']}. Print at 100 %. " + SheetFields.missing(sheet)
                                + (" Fill them in below the buttons." if SheetFields.missing(sheet) else ""))
            open_path(pdf, self)
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def _scale(self):
        return None if self.scale.get() == "automatic" else int(self.scale.get()[2:])

    def _sheet_context(self, rec):
        """What the sheets print and show: the names, and survey.session.sheet_inputs with the plan's own names."""
        self.sheet_fields.save()
        return self.ss.sheet(), dict(self.ss.sheet_inputs(self.ss.dem()), pit=rec["pit"], dump=rec.get("dump"), name=rec["name"], when=rec["when"])

    def make_report(self):
        got = None if self.app.busy else self._current()
        if not got:
            return
        from survey.accuracy import line as accuracy_line
        ss, rec = self.ss, got.rec
        try:
            sheet, ctx = self._sheet_context(rec)
            info, georef, image, pyramid = ss.dem(), ss.georef(), ss.read_info, ss.pyramid
            check, lease = self._distance_check(rec["pit"]), ss.lease_area(info)
            now = {f.uid: f for f in ss.project.features("accepted")}
            drawn = [u for u in dict.fromkeys(r["uid"] for r in ss.terrain_results() if r["what"] == "section") if u in now and now[u].kind == "line"]
            sections = sorted(((now[u].name, ss.section_inputs(u, info, without=(rec["pit"],))) for u in drawn), key=lambda q: q[0])
            shapes = [("lease boundary", now[u].geometry()) for u, k in ss.setback_state()["kinds"].items()
                      if k.get("kind") == LEASE and u in now and now[u].kind == "polygon"]
            shapes += [(t, now[u].geometry()) for t, u in (("pit limit", rec["pit"]), ("waste dump", rec.get("dump"))) if u]
            middle = georef.pixel_to_lonlat(*now[rec["pit"]].geometry().centroid.coords[0])
            checked = ss.accuracy(info)[1]
            data = dict(rec=rec, sheet=sheet, names=SheetFields.FIELDS, dem=info, stated=stated(rec), accuracy=checked,
                        sources=[("Survey image", f"{ss.info.name}, {ss.info.width:,} × {ss.info.height:,} pixels"),
                                 ("Position of the image", f"{ss.positioning.origin}; {georef.crs_label}"),
                                 ("Elevation file", f"{info.name}, {info.kind}, cells of {info.cell[0]:.2f} m"), ("Height reference", info.datum),
                                 ("Checked against points measured on the ground", accuracy_line(checked)),
                                 ("Grid of the drawings", info.crs_label), ("Cells the plan is worked out on", f"{rec['cell_m']:.2f} m")])
        except Exception as exc:
            self._error(exc)
            return
        scale, out = self._scale(), ss.project.folder / "reports" / f"plan_report_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey import planreport as R
            from survey.plansheet import _dms
            progress(0.05, "Plan report: reading the plan and the ground…")
            made = got()
            p, limit, dump = made["plan"], made["limit"], made["dump"]
            ctx.update(limit=limit, dump_geom=dump)
            size = lambda g: f"{g.area:,.0f} m² ({g.area / 1e4:.2f} ha)"
            data["sources"] += [("Area of the pit limit", size(limit)), *([("Area drawn for the dump", size(dump))] if dump is not None else []),
                                *([("Area of the lease, as drawn", f"{size(lease)}; not the area in the lease deed")] if lease is not None else [])]
            heap = p["grid"].get("dump")
            data.update(road=p["road"], checks=check(), dump_foot=heap.foot if heap is not None else None,
                        dump_out_m2=dump.difference(lease).area if dump is not None and lease is not None else 0.0,
                        place=f"{_dms(middle[1], 'NS')}, {_dms(middle[0], 'EW')}", photo=R.site_picture(image, pyramid, georef, shapes))
            progress(0.2, "Plan report: contours and sections…")
            pages, data["left_out"] = R.drawings(made, rec, ctx, sheet, sections, lease, scale)

            def tick(f):
                token.check()
                progress(0.3 + 0.7 * f, "Plan report: drawing the pages…")
            return (*R.write(out, data, pages, tick), data["left_out"])

        def done(res):
            pdf, pages, points, first, left = res
            self.app.status.set(f"Saved {pdf}: {len(pages)} pages, {points} open points"
                                + (f", {len(first)} to be settled first. " if first else ". ") + SheetFields.missing(sheet)
                                + (f" Not in it: {'; '.join(t.split(':')[0].lower() for t in left)} (the report says why)." if left else ""))
            open_path(pdf, self)
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        self.sheet_fields.load()
        path = ss.project.path if ss.active else None
        rec = ss.yearplan() if ss.active else None
        feats = ss.project.features("accepted") if ss.active else []
        self._uids = {f"{f.name}  ({f.category or 'no category'})  {f.uid[:4]}": f.uid for f in feats if f.kind == "polygon"}
        label = {u: t for t, u in self._uids.items()}
        self.pit_box.configure(values=list(self._uids))
        self.dump_box.configure(values=[NO_DUMP, *self._uids])
        self._entries = {f"{f.name}  ({f.category or 'no category'})  {f.uid[:4]}": f.uid for f in feats if f.kind != "polygon"}
        self.entry_box.configure(values=[*ENTRY, *self._entries])
        if path != self._proj:                          # another project: its own values, nothing carried over
            self._proj, self.made, self._shown = path, None, None
            for k, v in self.vars.items():
                v.set((rec or {}).get("typed", {}).get(k, ""))
            self.pit.set(label.get((rec or {}).get("pit"), ""))
            self.dump.set(label.get((rec or {}).get("dump"), NO_DUMP))
            self.start.set((rec or {}).get("start", OLD_PIT))
            spec, came = (rec or {}).get("road_spec") or {}, (rec or {}).get("road_from")
            self.entry.set(next((t for t, u in self._entries.items() if u == came), f"{spec.get('side') or 'north'} side"))
            side = ((rec or {}).get("dump_spec") or {}).get("start", NEAR_PIT)
            self.dump_from.set(side if side == NEAR_PIT else f"{side} side")
        if self.pit.get() not in self._uids:
            self.pit.set(next(iter(self._uids), ""))
        if self.dump.get() not in self._uids:
            self.dump.set(NO_DUMP)
        if self.entry.get() not in (*ENTRY, *self._entries):
            self.entry.set(ENTRY[0])
        sig = (rec["when"], rec["stale"]) if rec else None
        if sig == self._shown and self.head.cget("text"):
            return
        self._shown = sig
        self.table.delete(*self.table.get_children())
        if not rec:
            self.head.configure(text="No plan worked out yet.", bg="#eef5f6", fg="#18333b")
            self.notes.configure(text="")
            return
        n = lambda v, f="{:,.0f}": "—" if v is None else f.format(v)
        total = 0.0
        for y in rec["years"]:
            total = None if y["dump_room_m3"] is None or total is None else total + y["dump_room_m3"]
            self.table.insert("", "end", values=(y["year"], n(y["rom_t"]), n(y["saleable_t"]), n(y["advance_m"], "{:.1f}"), n(y["cover_m3"]),
                                                 n(y["waste_m3"]), n(y.get("backfill_m3")), n(total), n(y.get("dump_rl"), "{:.1f}"), n(y["deepest_rl"], "{:g}")))
        t = rec["total"]
        self.table.insert("", "end", values=("TOTAL", n(t["rom_t"]), n(t["saleable_t"]), "", n(t["cover_m3"]), n(t["waste_m3"]),
                                             n(t.get("backfill_m3")), n(t.get("dump_room_m3")), "", ""))
        room = f" The dump holds {rec['room']['room_m3']:,.0f} m³." if rec.get("room") else ""
        self.head.configure(bg="#fff4e5" if rec["stale"] else "#eef5f6", fg="#7a3d00" if rec["stale"] else "#18333b", text=(
            ("⚠ OUT OF DATE: a shape, the heights or the positioning changed. Work it out again.\n" if rec["stale"] else "")
            + f"DRAFT for {rec['name']}, worked out {rec['when']}: this pit holds {rec['holds_t']:,.0f} t ROM within its benches."
            + room))
        self.notes.configure(text="\n".join("• " + f for f in rec["findings"]))

    def primary(self):
        if not self.ss.active:
            return "Add survey image…", self.shell.pages["survey"].choose
        return "Work out the plan", self.run


def _layer(rec, info, year, shapes, i, line=None):
    """One year (or the fill, or the haul road with its centre line) as an overlay record, or None when there is nothing."""
    if not shapes:
        return None
    feats = [{"kind": "polygon", "coords": [list(c) for c in q["geom"].exterior.coords[:-1]],
              "holes": [[list(c) for c in h.coords[:-1]] for h in q["geom"].interiors],
              "name": (f"filled to RL {q['rl']:.1f}" if q["what"] == "fill" else f"dump RL {q['rl']:g}" if q["what"] == "flat" else
                       "dump side" if q["what"] == "slope" else f"{year} RL {q['rl']:g}" if q["what"] == "floor" else
                       year if year == "haul road" else f"{year} {'haul road' if q['what'] == 'road' else 'cover'}"), "layer": f"plan {year}", "description": "",
              "category": "", "note": f"year-wise draft of {rec['when']}", "i": k} for k, q in enumerate(shapes)]
    if line:
        feats.append(dict(feats[0], kind="line", coords=[[x, y] for x, y, _rl in line], holes=[], name="haul road centre line", i=len(feats)))
    key = f"plan|{rec['pit']}|{rec['when']}|{i}"
    return {"id": uuid.uuid4().hex[:10], "name": f"Plan {year} ({rec['name']})", "path": info.path, "format": "PLAN", "shown": True,
            "sha256": hashlib.sha256(key.encode()).hexdigest(), "crs": info.crs_wkt, "crs_label": info.crs_label, "features": feats,
            "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "report": {"features": len(feats), "vertices": sum(len(f["coords"]) for f in feats), "kinds": {"polygon": len(shapes), **({"line": 1} if line else {})}}}
