"""The state of the survey workflow, without Tk: the opened image, its project, positioning, display overviews and
the tile worker. The Tk pages (survey.ui) render it; tests drive it directly.

Opening an image inspects it read-only and opens its survey project (creating it at the default place,
<image folder>/<stem>_survey/<stem>.mpsurvey, or a place the user chooses). An existing project at that place is used
only if it records the same image (identity check). Each opened image gets a new session id: tile results from a
previous image are ignored, and the previous worker is stopped and its handles closed on its own thread.

A checked fast copy (survey.fastcopy) linked in the project's settings replaces only where pixels are read from:
read_info is the original's identity with the copy's path, layout and stored overviews. A copy that no longer matches
is not used, and the reason is kept in fast_state.
"""
from __future__ import annotations

import itertools
from pathlib import Path

from survey import fastcopy, geo, pyramid, raster
from survey.raster import SurveyError
from survey.store import Project, default_project_path

_IDS = itertools.count(1)
OVERLAY_COLOURS = ("#ffd600", "#00e5ff", "#ff6d00", "#76ff03", "#f50057", "#ffffff")


class SurveySession:
    def __init__(self):
        self.info = None
        self.project = None
        self.pyramid = None
        self.worker = None
        self.session_id = 0
        self.source_state = ("none", "")
        self.last_export = None
        self.fast = None
        self.fast_state = ("none", "")
        self._listeners = []

    # ------------------------------------------------------------------ events
    def subscribe(self, fn):
        self._listeners.append(fn)

    def changed(self, what=""):
        for fn in list(self._listeners):
            fn(what)

    # ------------------------------------------------------------------ open / close
    @property
    def active(self):
        return self.project is not None

    def open_image(self, image_path, project_path=None):
        """Inspect the image and open (or create) its project. Returns the Project."""
        info = raster.inspect(image_path)
        ppath = Path(project_path) if project_path else default_project_path(image_path)
        if ppath.is_file():
            proj = Project.open(ppath)
            rec = proj.source
            if rec.fingerprint != info.fingerprint or rec.size != info.size:
                proj.close()
                raise SurveyError(f"The survey project {ppath} belongs to another image ({rec.name}). Choose another "
                                  "project folder.")
            if rec.path != info.path:
                proj.relocate(info.path)
        else:
            proj = Project.create(ppath, info, geo.from_source(info))
        self._install(proj, info)
        return proj

    def open_project(self, project_path):
        proj = Project.open(project_path)
        info = proj.source
        self._install(proj, info)
        return proj

    def _install(self, proj, info):
        self.stop_worker()
        if self.project is not None and self.project is not proj:
            self.project.close()
        self.project, self.info = proj, info
        self.session_id = next(_IDS)
        self.source_state = proj.check_source()
        if self.source_state[0] in ("ok", "georef-changed"):
            self.info = raster.inspect(info.path) if self.source_state[0] == "georef-changed" else info
        self.pyramid = pyramid.Pyramid.find(self.cache_root, self.info) if self.pixels_available else None
        self._load_fast()
        self.last_export = None
        self.changed("project")

    def relocate(self, image_path):
        self.project.relocate(image_path)
        self._install(self.project, self.project.source)

    def close(self):
        self.stop_worker()
        if self.project is not None:
            self.project.close()
        self.project = self.info = self.pyramid = self.fast = None
        self.source_state = ("none", "")
        self.fast_state = ("none", "")

    # ------------------------------------------------------------------ derived state
    @property
    def pixels_available(self):
        return self.source_state[0] in ("ok", "georef-changed")

    @property
    def positioning(self):
        return self.project.positioning if self.project else None

    def georef(self):
        """A Georef, or None when the image is not positioned (or the positioning needs review). Cached per
        positioning record (pyproj transformers are not rebuilt on every refresh)."""
        if not self.project:
            return None
        if self.source_state[0] == "georef-changed":
            return None
        import json
        pos = self.project.positioning
        key = json.dumps(pos.to_dict(), sort_keys=True)
        cached = getattr(self, "_georef_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        try:
            g = geo.georef(pos)
        except geo.PositioningRequired:
            g = None
        self._georef_cache = (key, g)
        return g

    def positioning_key(self):
        return (self.project.get("positioning") and str(self.project.get("positioning")), self.source_state[0]) if self.project else None

    @property
    def cache_root(self):
        if not self.project:
            return None
        custom = self.project.settings.get("display_cache")
        return Path(custom) if custom else self.project.folder / "display_cache"

    @property
    def needs_overviews(self):
        return bool(self.info and pyramid.needs_overviews(self.read_info) and self.pyramid is None)

    # ------------------------------------------------------------------ fast copy
    @property
    def read_info(self):
        """The SourceInfo pixel reads use: the fast copy's reading view when one is in use, else the original."""
        if self.fast is not None and self.info is not None:
            try:
                return self.fast.read_info(self.info)
            except Exception as exc:
                self.fast, self.fast_state = None, ("problem", f"The fast copy is not used: {exc}")
        return self.info

    @property
    def wants_fast_copy(self):
        """True when reading the original is slow (striped, or no overviews reaching one tile) and no copy is used."""
        i = self.info
        return bool(i and self.pixels_available and self.fast is None and (i.striped or pyramid.needs_overviews(i)))

    def _load_fast(self):
        self.fast, self.fast_state = None, ("none", "")
        path = self.project.settings.get("fast_copy") if self.project else None
        if not path or not self.pixels_available:
            return
        try:
            self.fast = fastcopy.FastCopy.load(path, self.info)
            self.fast.read_info(self.info)
            self.fast_state = ("ok", self.fast.describe())
        except Exception as exc:
            self.fast, self.fast_state = None, ("problem", f"The linked fast copy is not used: {exc}")

    def use_fast_copy(self, fc):
        """Link a checked fast copy (from fastcopy.make or one made earlier) to this project and read from it."""
        fc = fastcopy.FastCopy.load(fc.path if hasattr(fc, "path") else fc, self.info)
        self.project.update_settings(fast_copy=str(fc.path))
        self._load_fast()
        self.changed("fast-copy")
        return self.fast

    def stop_fast_copy(self):
        """Read from the original again (the copy file is left where it is)."""
        self.project.update_settings(fast_copy=None)
        self.fast, self.fast_state = None, ("none", "")
        self.changed("fast-copy")

    def settings(self):
        s = {"gdal_cache_mb": raster.default_cache_mb(), "tile_cache_mb": 192, "threads": 2}   # gentle on an unstable PC
        if self.project:
            s.update({k: v for k, v in self.project.settings.items() if k in s})
        return s

    # ------------------------------------------------------------------ positioning
    def supply_world_file(self, world_path, crs_text):
        pos = geo.from_world_file(self.info, world_path, crs_text)
        geo.georef(pos)                                   # refuse a degenerate one before saving it
        self.project.set_positioning(pos)
        if self.source_state[0] == "georef-changed":
            self.source_state = ("ok", "")
        self.changed("positioning")
        return pos

    def supply_crs(self, crs_text):
        pos = geo.with_user_crs(self.info, crs_text)
        geo.georef(pos)
        self.project.set_positioning(pos)
        self.changed("positioning")
        return pos

    def use_declared_positioning(self):
        """Accept what the file declares now (after a georeferencing change was reported)."""
        self.project.set_positioning(geo.from_source(self.info))
        from survey.store import _declared
        with self.project._tx():
            self.project._set("declared_positioning", _declared(self.info))
            self.project._log(None, "declared-positioning-accepted", _declared(self.info))
        self.source_state = ("ok", "")
        self.changed("positioning")

    # ------------------------------------------------------------------ heights and volumes (survey.terrain)
    MAX_TERRAIN = 200
    WORKED = "disturbed / excavated ground"

    def dem(self):
        """The project's DemInfo, or None. Raises SurveyError when the file is gone or is no longer the same."""
        return self._dem_file(self.project.get("dem") if self.project else None)

    @staticmethod
    def _dem_file(d):
        from survey.raster import fingerprint
        from survey.terrain import DemInfo
        if not d:
            return None
        info = DemInfo.from_dict(d)
        p = Path(info.path)
        if not p.is_file():
            raise SurveyError(f"The elevation file is not at {info.path}. Choose it again.")
        if p.stat().st_size != info.size or fingerprint(p) != info.fingerprint:
            raise SurveyError(f"{info.name} has changed since it was chosen. Choose it again.")
        return info

    def set_dem(self, info):
        """Use an inspected elevation model (survey.terrain.inspect_dem) in this project. Refused when it does not
        overlap the image at all: it would be another site's, or in the wrong coordinate system."""
        from shapely.geometry import box
        g = self.georef()
        if g is None:
            raise SurveyError("Position the image first: heights are looked up by position.")
        a, _b, c, _d, e, f = info.transform
        ground = box(c, f + info.height * e, c + info.width * a, f)
        frame = self._to_dem(box(0, 0, self.info.width, self.info.height), info)
        share = ground.intersection(frame).area / frame.area
        if share <= 0:
            raise SurveyError(f"{info.name} does not overlap this image. It belongs to another site, or one of the two is in "
                              "the wrong coordinate system.")
        with self.project._tx():
            self.project._set("dem", info.to_dict())
            self.project._log(None, "dem", {"name": info.name, "fingerprint": info.fingerprint, "datum": info.datum})
        self.changed("dem")
        return share

    def _to_dem(self, geom, info):
        import numpy as np
        import shapely
        from pyproj import CRS, Transformer
        g = self.georef()
        if g is None:
            raise SurveyError("Position the image first: heights are looked up by position.")
        planar, dst = g.to_crs(geom), CRS.from_wkt(info.crs_wkt)
        if g.crs.to_2d().equals(dst):
            return planar
        tr = Transformer.from_crs(g.crs, dst, always_xy=True)
        return shapely.transform(planar, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1])))

    def on_dem(self, uid, info):
        """An ACCEPTED feature's geometry in the elevation model's CRS."""
        f = self.project.feature(uid)
        if f.status != "accepted":
            raise SurveyError(f"{f.name} is {f.status}: accept it in Map & review before measuring it.")
        return self._to_dem(f.geometry(), info)

    def worked_ground(self, uid, info):
        """Accepted polygons of excavated ground other than `uid`: the cover is already gone there."""
        return [self._to_dem(f.geometry(), info) for f in self.project.features("accepted")
                if f.kind == "polygon" and f.category == self.WORKED and f.uid != uid]

    def _worked_shapes(self, uid):
        return [[f.coords, f.holes] for f in self.project.features("accepted")
                if f.kind == "polygon" and f.category == self.WORKED and f.uid != uid]

    def add_terrain_result(self, uid, what, result, info):
        import time
        f = self.project.feature(uid)
        rec = {"id": f"{time.time_ns():x}", "when": time.strftime("%Y-%m-%d %H:%M"), "uid": uid, "name": f.name, "what": what,
               "shape": [f.coords, f.holes], "positioning": str(self.positioning_key()), "dem": info.fingerprint,
               "dem_name": info.name, "datum": info.datum, "result": result,
               "worked": self._worked_shapes(uid) if what == "cut" and result.get("worked_used") else None}
        with self.project._tx():
            self.project._set("terrain", ((self.project.get("terrain") or []) + [rec])[-self.MAX_TERRAIN:])
            self.project._log(uid, f"terrain-{what}", {"id": rec["id"], "dem": info.name})
        self.changed("terrain")
        return rec

    def section_inputs(self, uid, info, without=()):
        """(line, features it may cross, current cuts, key plan) for survey.contours.section, in the model's CRS.
        without: polygons whose own cut is left out (the pit whose years are drawn instead)."""
        from shapely.geometry import box
        from survey.contours import true_north
        line = self.on_dem(uid, info)
        others = [f for f in self.project.features("accepted") if f.uid != uid and f.kind != "point"]
        geoms = {f.uid: self._to_dem(f.geometry(), info) for f in others}
        cuts, seen = [], set()
        for r in self.terrain_results():                         # the newest result of each polygon that still holds
            if r["what"] != "cut" or r["stale"] or r["uid"] in seen or r["uid"] not in geoms or r["uid"] in without:
                continue
            seen.add(r["uid"])
            q = r["result"]
            cuts.append(dict(name=r["name"], geom=geoms[r["uid"]], floor_rl=q["floor_rl"], cover_m=q["cover_m"],
                             worked=self.worked_ground(r["uid"], info) if q.get("worked_used", True) else []))
        x, y = line.coords[0]
        plan = {"north": true_north(info.crs_wkt, x, y), "frame": self._to_dem(box(0, 0, self.info.width, self.info.height), info),
                "polygons": [geoms[f.uid] for f in others if f.kind == "polygon"][:200]}
        return line, [dict(name=f.name, category=f.category, geom=geoms[f.uid]) for f in others], cuts, plan

    def sheet_inputs(self, info=None, area=None):
        """What a plan sheet shows (survey.plansheet), in metres: the accepted features with the kind stated for the distance
        checks, true north, the marks with latitude and longitude, and the bounds of `area` (a polygon's uid; None: the whole image).
        In the elevation file's grid when one is given, else in the image's own (or UTM when that is in degrees)."""
        from shapely.geometry import box
        from survey.contours import true_north
        from survey.export_dxf import _crs_for
        from survey.plansheet import MARKER
        g = self.georef()
        if g is None:
            raise SurveyError("Position the image first: a plan needs it for its scale and grid.")
        feats = self.project.features("accepted")
        if not feats:
            raise SurveyError("There are no accepted features to draw yet.")
        if info is not None:
            wkt, label, put = info.crs_wkt, info.crs_label, lambda q: self._to_dem(q, info)
        else:
            crs, put, label, _note = _crs_for(g, feats)
            if (crs.axis_info[0].unit_name if crs.axis_info else "") not in ("metre", "meter"):
                raise SurveyError(f"The image is positioned in {g.crs_label}, which is not in metres.")
            wkt = crs.to_wkt()
        kinds, out, marks = self.setback_state()["kinds"], [], []
        for f in feats:
            out.append(dict(uid=f.uid, name=f.name, category=f.category, kind=kinds.get(f.uid, {}).get("kind", ""), geom=put(f.geometry())))
            if f.kind == "point" and f.category == MARKER:
                lon, lat = g.pixel_to_lonlat(*f.coords[0])
                marks.append(dict(name=f.name, lat=float(lat), lon=float(lon)))
        frame = put(box(0, 0, self.info.width, self.info.height))
        x0, y0, x1, y1 = b = frame.bounds if area is None else next(q["geom"] for q in out if q["uid"] == area).bounds
        return dict(dem=info, crs_label=label, north=true_north(wkt, (x0 + x1) / 2, (y0 + y1) / 2), area=b, features=out,
                    markers=sorted(marks, key=lambda q: q["name"]))

    def sheet(self):
        """What the drawing sheets print: mine, holder, purpose, survey_date."""
        return dict({"mine": "", "holder": "", "purpose": "", "survey_date": ""}, **(self.project.get("sheet") or {}))

    def save_sheet(self, **kw):
        with self.project._tx():
            self.project._set("sheet", dict(self.sheet(), **kw))

    def terrain_results(self):
        """Saved results, newest first, each with 'stale': why it no longer holds ('' when it does)."""
        if not self.project:
            return []
        dem, pos = (self.project.get("dem") or {}).get("fingerprint"), str(self.positioning_key())
        now = {f.uid: f for f in self.project.features()}
        out = []
        for r in reversed(self.project.get("terrain") or []):
            f = now.get(r["uid"])
            why = ("feature deleted" if f is None else "shape changed" if [f.coords, f.holes] != r["shape"] else
                   "elevation file changed" if r["dem"] != dem else "positioning changed" if r["positioning"] != pos else
                   "year-wise plan changed" if r["result"].get("plan_when") and (
                       (self.project.get("yearplan") or {}).get("when") != r["result"]["plan_when"] or self.yearplan()["stale"]) else
                   "excavated ground changed" if r.get("worked") is not None and r["worked"] != self._worked_shapes(r["uid"])
                   else "")
            out.append(dict(r, stale=why))
        return out

    # ------------------------------------------------------------------ year-wise plan (survey.yearplan)
    def _plan_basis(self, pit, dump, entry=None):
        """Everything outside the typed values that a plan rests on; when it changes, the plan no longer holds. entry: the feature
        where the haul road comes in."""
        shapes = {f.uid: [f.coords, f.holes, f.status] for f in self.project.features()}
        return [shapes.get(pit), shapes.get(dump) if dump else None, self._worked_shapes(pit),
                (self.project.get("dem") or {}).get("fingerprint"), str(self.positioning_key())] + ([shapes.get(entry)] if entry else [])

    def lease_area(self, info):
        """The accepted polygons marked as the lease boundary in step 6, in the elevation model's CRS; None when there is none."""
        import shapely
        from survey.setbacks import LEASE
        kinds = self.setback_state()["kinds"]
        got = [self._to_dem(f.geometry(), info) for f in self.project.features("accepted")
               if f.kind == "polygon" and kinds.get(f.uid, {}).get("kind") == LEASE]
        return shapely.union_all(got) if got else None

    def road_entry(self, uid, limit, info):
        """(x, y) on the pit limit where the haul road enters, from an accepted point or line: where a line crosses the limit, else the
        place on the limit nearest to it."""
        from shapely.ops import nearest_points
        g, ring = self.on_dem(uid, info), limit.exterior
        hit = g.intersection(ring)
        q = nearest_points(ring, g if hit.is_empty else hit)[0]
        if q.distance(g) > 25:
            raise SurveyError(f"{self.project.feature(uid).name} lies {q.distance(g):,.0f} m from the pit limit: choose a point or a road that "
                              "comes to the edge of the pit.")
        return q.x, q.y

    def save_yearplan(self, rec):
        """Keep the latest plan (figures and typed values, not the grids)."""
        import json
        rec = json.loads(json.dumps(dict(rec, basis=self._plan_basis(rec["pit"], rec.get("dump"), rec.get("road_from")))))
        with self.project._tx():
            self.project._set("yearplan", rec)
            self.project._log(rec["pit"], "yearplan", {"when": rec["when"], "years": len(rec["years"]), "total": rec["total"]})
        self.changed("yearplan")

    def yearplan(self):
        """The latest plan with 'stale': whether something it rests on has changed, and 'newer_file': whether that is the elevation file alone (what
        was planned still stands beside what is dug later). None when there is none."""
        import json
        rec = self.project.get("yearplan") if self.project else None
        if not rec:
            return None
        now = json.loads(json.dumps(self._plan_basis(rec["pit"], rec.get("dump"), rec.get("road_from"))))
        rest = lambda b: b[:3] + b[4:]                           # the fourth is the elevation file: see _plan_basis
        return dict(rec, stale=rec["basis"] != now, newer_file=rec["basis"] != now and rest(rec["basis"]) == rest(now))

    # ------------------------------------------------------------------ two surveys (survey.compare)
    def other_dem(self):
        """The DemInfo of the survey the project's own is compared with, or None. Raises like dem()."""
        return self._dem_file((self.project.get("other_dem") or None) if self.project else None)

    def set_other_dem(self, info):
        with self.project._tx():
            self.project._set("other_dem", info.to_dict())
            self.project._log(None, "other_dem", {"name": info.name, "fingerprint": info.fingerprint, "datum": info.datum})
        self.changed("compare")

    # ------------------------------------------------------------------ accuracy of the elevation files (survey.accuracy)
    def save_accuracy(self, info, rec):
        """Keep the check of one elevation file: the points with the file's levels at them, and what was typed. info: its DemInfo or saved dict."""
        import json
        key = info["fingerprint"] if isinstance(info, dict) else info.fingerprint
        with self.project._tx():
            now = dict(self.project.get("accuracy") or {})
            now[key] = json.loads(json.dumps(rec))
            self.project._set("accuracy", now)
            self.project._log(None, "accuracy", {"when": rec["when"], "list": rec["list"]["name"], "points": len(rec["points"]),
                                                 "left_out": [[p["name"], p["reason"]] for p in rec["points"] if not p["use"]]})
        self.changed("accuracy")

    def accuracy(self, dem):
        """(saved check, its result from survey.accuracy.judge) of an elevation file given as DemInfo or as saved in the project; (None, None) without one."""
        from survey.accuracy import judge
        d = dem if isinstance(dem, dict) else dem.to_dict() if dem is not None else None
        rec = (self.project.get("accuracy") or {}).get(d["fingerprint"]) if self.project and d else None
        return (rec, judge(dict(rec, dem=d))) if rec else (None, None)

    def _compare_basis(self, rec):
        """What a comparison rests on besides the typed values: both files, the accepted polygons and their kinds, and the plan."""
        from survey.compare import LEAVE
        kinds, plan = self.setback_state()["kinds"], self.yearplan() if rec.get("year") is not None else None
        left = [sorted(f.uid for f in self.project.features("accepted") if f.kind == "polygon" and f.category in LEAVE)] if rec.get("leave") else []
        return [self.project.get("dem"), self.project.get("other_dem"), str(self.positioning_key()),
                sorted([f.uid, f.coords, f.holes, kinds.get(f.uid, {}).get("kind", "")] for f in self.project.features("accepted") if f.kind == "polygon"),
                [plan["when"], plan["stale"]] if plan else None, *left]

    def save_comparison(self, rec):
        """Keep the latest comparison (figures and typed values, not the grids)."""
        import json
        rec = json.loads(json.dumps(dict(rec, basis=self._compare_basis(rec))))
        with self.project._tx():
            self.project._set("compare", rec)
            self.project._log(None, "compare", {"when": rec["when"], "dug_m3": rec["record"]["whole"]["dug_m3"], "put_m3": rec["record"]["whole"]["put_m3"]})
        self.changed("compare")

    def comparison(self):
        """The latest comparison with 'stale': whether something it rests on has changed. None when there is none."""
        import json
        rec = self.project.get("compare") if self.project else None
        if not rec:
            return None
        return dict(rec, stale=rec["basis"] != json.loads(json.dumps(self._compare_basis(rec))))

    # ------------------------------------------------------------------ quantity register (survey.register)
    def register(self):
        """{'lines', 'weights' {area key: t/m³}} of this project."""
        d = (self.project.get("register") or {}) if self.project else {}
        return {"lines": list(d.get("lines") or []), "weights": dict(d.get("weights") or {})}

    def save_register(self, state, what, detail):
        """Keep the register; what was done to it goes into the project's history."""
        import json
        with self.project._tx():
            self.project._set("register", json.loads(json.dumps(state)))
            self.project._log(None, f"register-{what}", detail)
        self.changed("register")

    def register_line(self):
        """The comparison of step 8 as a line for the register. Raises when there is none or it no longer holds."""
        from survey import register as G
        from survey.accuracy import line as known
        from survey.compare import parse_date
        rec = self.comparison()
        if rec is None:
            raise SurveyError("Compare two surveys in step 8 first.")
        if rec["stale"]:
            raise SurveyError("The comparison of step 8 is out of date: a shape, a file, the plan or the positioning changed. Compare the two surveys again.")
        own, other = self.project.get("dem"), self.project.get("other_dem")
        pair = (own, other) if parse_date(rec["typed"]["date"]) < parse_date(rec["typed"]["other_date"]) else (other, own)
        return G.line(rec, [d["fingerprint"] for d in pair], [known(self.accuracy(d)[1]) for d in pair], G.place(own), self.project.name)

    # ------------------------------------------------------------------ the mine's books (survey.books)
    def books(self):
        """{'set': the stated values ({} when none), 'months': {'2026-04': {'t', 'waste_m3'}}} of this project."""
        d = (self.project.get("books") or {}) if self.project else {}
        return {"set": dict(d.get("set") or {}), "months": dict(d.get("months") or {})}

    def save_books(self, state, what, detail):
        import json
        with self.project._tx():
            self.project._set("books", json.loads(json.dumps(state)))
            self.project._log(None, f"books-{what}", detail)
        self.changed("books")

    def take_in_books(self, theirs, name):
        """Take in the books of another project of the site: only months that are not typed here, and its stated values when there are none here. Returns
        how many months."""
        if not theirs:
            return 0
        now = self.books()
        new = {k: v for k, v in (theirs.get("months") or {}).items() if k not in now["months"]}
        if not new and (now["set"] or not theirs.get("set")):
            return 0
        self.save_books({"set": now["set"] or theirs.get("set") or {}, "months": now["months"] | new}, "take-in", {"project": name, "months": sorted(new)})
        return len(new)

    def show_plan_layers(self, records, kind="PLAN"):
        """Put the years (or, kind CHANGE, the differences of two surveys; kind POINTS, the checkpoints) on the map as overlay layers, in place of the
        earlier ones of that kind."""
        for o in self.overlays():
            if o["format"] == kind:
                self.remove_overlay(o["id"])
        for r in records:
            self.add_overlay_record(r)

    # ------------------------------------------------------------------ distance checks (survey.setbacks)
    def setback_state(self):
        """{'rules', 'margin', 'barrier', 'barrier_source', 'kinds': {uid: {'kind', 'width_m'}}} of this project."""
        d = (self.project.get("setbacks") or {}) if self.project else {}
        return {"rules": d.get("rules", ""), "margin": d.get("margin", 1.0), "barrier": d.get("barrier"),
                "barrier_source": d.get("barrier_source", ""), "kinds": dict(d.get("kinds") or {})}

    def save_setbacks(self, **kw):
        d = dict(self.setback_state(), **kw)
        with self.project._tx():
            self.project._set("setbacks", d)
            self.project._log(None, "setbacks", {k: v for k, v in d.items() if k != "kinds"})
        self.changed("setbacks")

    def set_setback_kind(self, uid, kind, width_m=None):
        """State what a feature is for the distance checks ('' = not stated) and, for a line, its full width."""
        from survey.setbacks import KINDS
        f = self.project.feature(uid)
        if kind and kind not in KINDS:
            raise SurveyError(f"Unknown kind {kind!r}.")
        if width_m is not None and not 0 < width_m <= 200:
            raise SurveyError("The width must be between 0 and 200 m.")
        kinds = self.setback_state()["kinds"]
        kinds[uid] = {"kind": kind, "width_m": width_m if f.kind == "line" else None}
        self.save_setbacks(kinds=kinds)

    def setback_inputs(self, uid):
        """(working polygon, neighbours, image frame, back to pixels) in metres, for survey.setbacks.check."""
        import numpy as np
        import shapely
        from pyproj import CRS, Transformer
        from shapely.geometry import box
        from survey.export_dxf import _crs_for
        g = self.georef()
        if g is None:
            raise SurveyError("Position the image first: distances in metres need it.")
        f = self.project.feature(uid)
        if f.kind != "polygon" or f.status != "accepted":
            raise SurveyError("Choose an accepted polygon as the working.")
        crs, planar, _label, _note = _crs_for(g, [f])
        if (crs.axis_info[0].unit_name if crs.axis_info else "") not in ("metre", "meter"):
            raise SurveyError(f"The image is positioned in {g.crs_label}, which is not in metres.")
        kinds = self.setback_state()["kinds"]
        near = [dict(uid=o.uid, name=o.name, geom=planar(o.geometry()), status=o.status, category=o.category,
                     kind=kinds.get(o.uid, {}).get("kind", ""), width_m=kinds.get(o.uid, {}).get("width_m"))
                for o in self.project.features() if o.uid != uid and o.status != "rejected"]
        back = None if g.crs.is_projected else Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True)

        def to_pixels(geom):
            def fn(c):
                x, y = c[:, 0], c[:, 1]
                return np.column_stack(g.crs_to_pixel(x, y) if back is None else g.lonlat_to_pixel(*back.transform(x, y)))
            return shapely.transform(geom, fn)
        return planar(f.geometry()), near, planar(box(0, 0, self.info.width, self.info.height)), to_pixels

    # ------------------------------------------------------------------ control points (survey.gcp)
    def gcp_state(self):
        """(points, crs text, model) of the project's control-point work."""
        from survey.gcp import ControlPoint
        d = self.project.control_points()
        return [ControlPoint.from_dict(p) for p in d["points"]], d["crs"], d["model"]

    def save_gcps(self, points, crs, model):
        self.project.save_control_points(points, crs, model)
        self.changed("control-points")

    def fit_gcps(self):
        """The Fit of the saved control points (raises SurveyError when it cannot be made)."""
        from survey import gcp
        pts, crs, model = self.gcp_state()
        return gcp.fit(pts, crs, model, self.info.width, self.info.height)

    def apply_gcps(self):
        """Make the fit of the saved control points this project's positioning (user-supplied, unverified)."""
        from survey import gcp
        pts, crs, model = self.gcp_state()
        f = gcp.fit(pts, crs, model, self.info.width, self.info.height)
        pos = gcp.positioning(f, pts, crs)
        geo.georef(pos)
        self.project.set_positioning(pos)
        if self.source_state[0] == "georef-changed":
            self.source_state = ("ok", "")
        self.changed("positioning")
        return pos, f

    # ------------------------------------------------------------------ overlay layers (survey.overlay)
    def overlays(self):
        return self.project.overlay_index() if self.project else []

    def add_overlay(self, path, crs_text=""):
        """Read a vector file as an overlay, check how much of it falls on the image, and keep it in the project.
        Needs a positioned image. Returns (light record, coverage counts)."""
        from survey import overlay
        g = self.georef()
        if g is None:
            raise SurveyError("Overlays are placed through the image's positioning: position the image first (Survey "
                              "image → Supply positioning).")
        return self.add_overlay_record(overlay.read_file(path, crs_text))

    def add_overlay_record(self, rec):
        """Keep an overlay record read by survey.overlay.read_file (on a worker thread) in the project."""
        from survey import overlay
        g = self.georef()
        if g is None:
            raise SurveyError("Position the image first.")
        if any(o["sha256"] == rec["sha256"] for o in self.overlays()):
            raise SurveyError(f"{rec['name']} (the same file content) is already an overlay of this project.")
        cov = overlay.coverage(rec, g, self.info.width, self.info.height)
        rec["coverage"] = cov
        rec["colour"] = rec.get("colour") or OVERLAY_COLOURS[len(self.overlays()) % len(OVERLAY_COLOURS)]
        self.project.save_overlay(rec)
        self._overlay_cache = {}
        self.changed("overlays")
        return {k: v for k, v in rec.items() if k != "features"}, cov

    def overlay(self, oid):
        """The full overlay (cached per id)."""
        cache = getattr(self, "_overlay_full", None)
        if cache is None or cache.get("_project") != self.project.path:
            cache = self._overlay_full = {"_project": self.project.path}
        if oid not in cache:
            cache[oid] = self.project.load_overlay(oid)
        return cache[oid]

    def set_overlay_shown(self, oid, shown):
        self.project.update_overlay(oid, shown=bool(shown))
        self.changed("overlays")

    def remove_overlay(self, oid):
        self.project.delete_overlay(oid)
        getattr(self, "_overlay_full", {}).pop(oid, None)
        self._overlay_cache = {}
        self.changed("overlays")

    def placed_overlays(self):
        """[{'id', 'name', 'colour', 'items': [(kind, pixel coords, pixel holes, name, index)]}] of the SHOWN overlays,
        placed through the current positioning (cached per positioning). [] when the image is not positioned."""
        from survey import overlay as O
        g = self.georef()
        if g is None or not self.project:
            return []
        key = (str(self.project.path), self.positioning_key())
        cache = getattr(self, "_overlay_cache", None)
        if not cache or cache.get("_key") != key:
            cache = self._overlay_cache = {"_key": key}
        out = []
        for o in self.overlays():
            if not o.get("shown", True):
                continue
            if o["id"] not in cache:
                full = self.overlay(o["id"])
                cache[o["id"]] = [(f["kind"], c, h, f.get("name") or "", f["i"]) for f, c, h in O.place(full, g)]
            out.append({"id": o["id"], "name": o["name"], "colour": o.get("colour", OVERLAY_COLOURS[0]),
                        "thin": o.get("format") == "CONTOURS", "items": cache[o["id"]]})
        return out

    def import_overlay(self, oid, category=None):
        from survey import overlay as O
        g = self.georef()
        if g is None:
            raise SurveyError("Position the image first.")
        ov = self.overlay(oid)
        with self.project.group(f"import from {ov['name']}"):       # one undo step for the whole import
            res = O.import_features(self.project, ov, g, category=category)
        self.changed("features")
        return res

    # ------------------------------------------------------------------ undo / redo (features, proposal decisions)
    def undo(self):
        label = self.project.undo()
        self.changed("features")
        return label

    def redo(self):
        label = self.project.redo()
        self.changed("features")
        return label

    # ------------------------------------------------------------------ tiles
    def start_worker(self):
        from survey.tiles import TileWorker
        self.stop_worker()
        if not self.pixels_available:
            return None
        s = self.settings()
        self.session_id = next(_IDS)
        self.worker = TileWorker(self.read_info, self.pyramid, self.session_id, gdal_cache_mb=s["gdal_cache_mb"],
                                 tile_cache_mb=s["tile_cache_mb"], threads=s["threads"])
        return self.worker

    def stop_worker(self, timeout=3.0):
        w, self.worker = self.worker, None
        if w is not None:
            w.stop(timeout)

    def overviews_built(self, pyr):
        self.pyramid = pyr
        self.changed("overviews")
