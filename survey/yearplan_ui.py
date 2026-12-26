"""The 'Year-wise plan' step: benches, cover, tonnes and years are typed (nothing is assumed), the draft is worked out on the
app's worker, shown as a table and as map layers, and saved as CSV and DXF."""
from __future__ import annotations

import hashlib
import time
import tkinter as tk
import uuid
from tkinter import messagebox, ttk

from guided_ui import Page, open_path
from survey.terrain_ui import _write_csv
from survey.ui import _scroll_body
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
                                       ("target_t", "Target (ROM t a year; blank = share evenly)"), ("max_t", "Limit (ROM t a year, optional)"))))
NAMES = {k: t.split(" (")[0] for _g, rows in FIELDS for k, t in rows}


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
        q = ttk.Frame(r)
        q.grid(row=2, column=1, columnspan=3, sticky="w", padx=6)
        for k, t in (("dump_top", "top of the dump (RL, m)"), ("dump_slope", "its side slope (degrees)")):
            self.vars[k] = tk.StringVar()
            ttk.Label(q, text=t).pack(side="left", padx=(0, 4))
            ttk.Entry(q, textvariable=self.vars[k], width=8).pack(side="left", padx=(0, 12))
        self._uids = {}
        for title, rows in FIELDS:
            f = ttk.LabelFrame(b, text=title, padding=8)
            f.pack(fill="x", pady=(8, 0))
            for i, (k, t) in enumerate(rows):
                self.vars[k] = tk.StringVar()
                ttk.Label(f, text=t).grid(row=i // 2, column=2 * (i % 2), sticky="w", padx=(0, 4), pady=2)
                ttk.Entry(f, textvariable=self.vars[k], width=10).grid(row=i // 2, column=2 * (i % 2) + 1, sticky="w", padx=(0, 18))
        r = ttk.Frame(b)
        r.pack(anchor="w", pady=(10, 0))
        ttk.Button(r, text="Work out the plan", command=self.run).pack(side="left")
        ttk.Button(r, text="Show the years on the map", command=self.show_years).pack(side="left", padx=6)
        ttk.Button(r, text="Save CSV and DXF", command=self.save).pack(side="left")
        self.head = tk.Label(b, anchor="w", justify="left", wraplength=860, padx=8, pady=6, bg="#eef5f6", fg="#18333b")
        self.head.pack(fill="x", pady=(8, 4))
        cols = (("year", "Year", 80), ("rom", "ROM (t)", 90), ("sale", "Saleable (t)", 95), ("moves", "Moves out (m)", 100),
                ("cover", "Cover (m³)", 90), ("waste", "Rejects (m³)", 90), ("room", "Dump room, total (m³)", 145), ("deep", "Deepest RL", 85))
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
                 if k not in ("years", "first_year", "dump_top", "dump_slope")}
            target, most = v.pop("target_t"), v.pop("max_t")
            v["topsoil_m"], v["min_width"] = v["topsoil_m"] or 0.0, v["min_width"] or 0.0
            design = Y.Design(**v).check()
            years = number(self.vars["years"], NAMES["years"], needed=True, whole=True)
            first = self.vars["first_year"].get().strip()
            Y.year_names(first, max(1, min(years, 30)))
            top = number(self.vars["dump_top"], "Top of the dump", needed=dump is not None)
            slope = number(self.vars["dump_slope"], "Side slope of the dump", needed=dump is not None)
            limit, worked = ss.on_dem(pit, info), ss.worked_ground(pit, info)
            area = ss.on_dem(dump, info) if dump else None
            check = self._distance_inputs(pit)
        except Exception as exc:
            self._error(exc)
            return
        start, path, when = self.start.get(), ss.project.path, time.strftime("%Y-%m-%d %H:%M:%S")
        typed = {k: var.get().strip() for k, var in self.vars.items()}
        name = ss.project.feature(pit).name

        def work(token, log, progress):
            def tick(f):
                token.check()
                progress(f, "Year-wise plan: laying out benches and years…")
            p = Y.plan(info, limit, design, years, start, target, most, worked, first, tick=tick)
            room = None
            if area is not None:
                room = Y.dump_room(info, area, top, slope)
                p["findings"] = Y.waste_balance(p, room["room_m3"], area, limit) + p["findings"]
            p["findings"] = check() + p["findings"]
            return p, room

        def done(res):
            p, room = res
            if not (ss.active and ss.project.path == path):
                return
            keys = ("years", "total", "findings", "holds_t", "left_t", "target_t", "max_t", "asked_years", "start", "cell_m", "design")
            ss.save_yearplan(dict({k: p[k] for k in keys}, when=when, pit=pit, name=name, dump=dump, room=room, typed=typed,
                                  dem_name=info.name, datum=info.datum))
            self.made = {"when": when, "plan": p, "info": info, "limit": limit, "dump": area}
            t = p["total"]
            self.app.status.set(f"Plan for {name}: {t['rom_t']:,.0f} t ROM in {len(p['years'])} year(s).")
            self.shell.refresh()
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    def _distance_inputs(self, pit):
        """A function giving the findings of the distance checks for this pit (step 6), with its inputs read now."""
        from survey import setbacks as S
        st = self.ss.setback_state()
        if st["rules"] not in S.RULES:
            return lambda: ["The distances to roads, buildings and the lease boundary are not checked: do step 6 for this pit limit."]
        working, near, frame, _back = self.ss.setback_inputs(pit)

        def fn():
            c = S.check(working, near, st["rules"], frame=frame, margin=st["margin"], barrier=st["barrier"],
                        barrier_source=st["barrier_source"])
            n = c["counts"]
            out = [f"This pit limit is TOO CLOSE to {n[S.TOO_CLOSE]} feature(s): see step 6 before using the plan."] if n[S.TOO_CLOSE] else []
            if n[S.CONFIRM] + n[S.NO_RULE]:
                out.append(f"{n[S.CONFIRM] + n[S.NO_RULE]} distance(s) are still to be confirmed in step 6.")
            if not any(q["kind"] == S.LEASE for q in c["rows"]):
                out.append("No lease boundary is marked in step 6, so digging outside the lease is not checked.")
            return out
        return fn

    def _current(self):
        """This session's plan with its grids, when it is the saved one and still holds; else says what to do."""
        rec = self.ss.yearplan() if self.ss.active else None
        if rec and self.made and self.made["when"] == rec["when"] and not rec["stale"]:
            return rec, self.made
        messagebox.showinfo("Year-wise plan", "Press 'Work out the plan' first: the drawings are made from a fresh plan.", parent=self)
        return None

    def show_years(self):
        got = None if self.app.busy else self._current()
        if not got:
            return
        rec, made = got
        p, info = made["plan"], made["info"]

        def work(token, log, progress):
            from survey.yearplan import year_shapes
            progress(0.3, "Year-wise plan: outlining the years…")
            return [_layer(rec, info, y["year"], year_shapes(p, i), i) for i, y in enumerate(p["years"])]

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
        rec, made = got
        folder = self.ss.project.folder / "plans"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"year_plan_{time.strftime('%Y%m%d-%H%M%S')}"

        def work(token, log, progress):
            from survey.drawings import plan_dxf
            from survey.yearplan import year_shapes
            progress(0.3, "Year-wise plan: writing the files…")
            p = made["plan"]
            keys = ["rom_t", "saleable_t", "mineral_m3", "cover_m3", "topsoil_m3", "waste_m3", "dump_room_m3", "topsoil_room_m3", "area_m2",
                    "deepest_rl", "advance_m"]
            rows = [[y["year"], *(y.get(k) for k in keys)] for y in p["years"]]
            rows.append(["TOTAL", *(p["total"].get(k) for k in keys)])
            rows += [["NOTE", f] for f in p["findings"]]
            rows += [["VALUE", f"{NAMES.get(k, k)}: {v}"] for k, v in rec["typed"].items() if v]
            rows += [["VALUE", f"Heights: {rec['dem_name']}, reference {rec['datum'] or 'NOT STATED'}; starts from the {rec['start']}"],
                     ["NOTE", "DRAFT for the mining engineer, not a mine plan. Rejects and cover without topsoil go to the dump; topsoil is "
                              "stored apart."]]
            _write_csv(out.with_suffix(".csv"), ["year", *keys], rows)
            plan_dxf([(y["year"], year_shapes(p, i)) for i, y in enumerate(p["years"])], made["limit"], made["dump"], made["info"], out,
                     f"Year-wise draft of {rec['name']}")
            return out

        def done(res):
            self.app.status.set(f"Saved {res}.csv and .dxf")
            open_path(folder, self)
        self.app._run(work, done, on_stop=lambda status, msg: self._error((msg or status).splitlines()[0]))

    # ------------------------------------------------------------------ display
    def refresh(self):
        ss = self.ss
        path = ss.project.path if ss.active else None
        rec = ss.yearplan() if ss.active else None
        feats = ss.project.features("accepted") if ss.active else []
        self._uids = {f"{f.name}  ({f.category or 'no category'})  {f.uid[:4]}": f.uid for f in feats if f.kind == "polygon"}
        label = {u: t for t, u in self._uids.items()}
        self.pit_box.configure(values=list(self._uids))
        self.dump_box.configure(values=[NO_DUMP, *self._uids])
        if path != self._proj:                          # another project: its own values, nothing carried over
            self._proj, self.made, self._shown = path, None, None
            for k, v in self.vars.items():
                v.set((rec or {}).get("typed", {}).get(k, ""))
            self.pit.set(label.get((rec or {}).get("pit"), ""))
            self.dump.set(label.get((rec or {}).get("dump"), NO_DUMP))
            self.start.set((rec or {}).get("start", OLD_PIT))
        if self.pit.get() not in self._uids:
            self.pit.set(next(iter(self._uids), ""))
        if self.dump.get() not in self._uids:
            self.dump.set(NO_DUMP)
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
                                                 n(y["waste_m3"]), n(total), n(y["deepest_rl"], "{:g}")))
        t = rec["total"]
        self.table.insert("", "end", values=("TOTAL", n(t["rom_t"]), n(t["saleable_t"]), "", n(t["cover_m3"]), n(t["waste_m3"]),
                                             n(t.get("dump_room_m3")), ""))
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


def _layer(rec, info, year, shapes, i):
    """One year as an overlay record, or None when nothing is dug."""
    if not shapes:
        return None
    feats = [{"kind": "polygon", "coords": [list(c) for c in q["geom"].exterior.coords[:-1]],
              "holes": [[list(c) for c in h.coords[:-1]] for h in q["geom"].interiors],
              "name": f"{year} RL {q['rl']:g}" if q["rl"] is not None else f"{year} cover", "layer": f"plan {year}", "description": "",
              "category": "", "note": f"year-wise draft of {rec['when']}", "i": k} for k, q in enumerate(shapes)]
    key = f"plan|{rec['pit']}|{rec['when']}|{i}"
    return {"id": uuid.uuid4().hex[:10], "name": f"Plan {year} ({rec['name']})", "path": info.path, "format": "PLAN", "shown": True,
            "sha256": hashlib.sha256(key.encode()).hexdigest(), "crs": info.crs_wkt, "crs_label": info.crs_label, "features": feats,
            "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "report": {"features": len(feats), "vertices": sum(len(f["coords"]) for f in feats), "kinds": {"polygon": len(feats)}}}
