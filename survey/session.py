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
