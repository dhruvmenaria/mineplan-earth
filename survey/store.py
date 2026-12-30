"""The survey project: one SQLite file (*.mpsurvey) per surveyed image.

It records the source image by path and identity (size, modification time, sampled fingerprint, dimensions and the
georeferencing the file declared when it was added) — the raster is referenced, never copied — the positioning in
use, settings, and the reviewed feature layer with its history.

Features are stored in PIXEL coordinates of the source (survey.geo convention), exactly as drawn, so an image without
positioning still keeps its work; geographic coordinates are derived on export from the recorded positioning. Status
is draft, accepted or rejected. Export reads only accepted features from this same store: a review decision cannot be
saved to one place and exported from another. Every change is one SQLite transaction and leaves a history row (the
previous state included), so an interrupted save leaves the last committed state.
"""
from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from survey import SURVEY_VERSION
from survey.geo import Positioning
from survey.raster import SourceInfo, SurveyError, same_source

SCHEMA_VERSION = 2                # 2: polygon holes, feature origin, proposals (M2); version 1 files are migrated
SUFFIX = ".mpsurvey"
MAX_SCORECARDS = 30
KINDS = ("point", "line", "polygon")
STATUSES = ("draft", "accepted", "rejected")
CATEGORIES = ("road / track", "structure", "vegetation", "disturbed / excavated ground", "water (candidate)",
              "stockpile (candidate)", "marker / reference (unverified)", "other", "unknown")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS features(
    uid TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('point', 'line', 'polygon')),
    name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('draft', 'accepted', 'rejected')),
    coords TEXT NOT NULL,
    created TEXT NOT NULL, modified TEXT NOT NULL, reviewed TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    holes TEXT NOT NULL DEFAULT '[]',
    origin TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS history(
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT, action TEXT NOT NULL, at TEXT NOT NULL, detail TEXT NOT NULL);
""" + """
CREATE TABLE IF NOT EXISTS proposals(
    uid TEXT PRIMARY KEY, key TEXT NOT NULL, method TEXT NOT NULL, method_version TEXT NOT NULL,
    params TEXT NOT NULL, prompt TEXT NOT NULL, patch TEXT NOT NULL, source_fingerprint TEXT NOT NULL,
    outer TEXT NOT NULL, holes TEXT NOT NULL, metrics TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending', 'accepted', 'rejected', 'discarded')),
    feature_uid TEXT, created TEXT NOT NULL, decided TEXT);
CREATE INDEX IF NOT EXISTS proposals_key ON proposals(key);
"""
_MIGRATE_1_2 = """
ALTER TABLE features ADD COLUMN holes TEXT NOT NULL DEFAULT '[]';
ALTER TABLE features ADD COLUMN origin TEXT NOT NULL DEFAULT '';
"""
_FEATURE_COLS = "uid, kind, name, category, note, status, coords, created, modified, reviewed, revision, holes, origin"
_PROPOSAL_COLS = ("uid, key, method, method_version, params, prompt, patch, source_fingerprint, outer, holes, metrics, "
                  "status, feature_uid, created, decided")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class Feature:
    uid: str
    kind: str
    name: str
    category: str
    note: str
    status: str
    coords: list                  # [[x, y], ...] source pixel coordinates; a polygon ring is not repeated at the end
    created: str
    modified: str
    reviewed: str | None
    revision: int
    holes: list = field(default_factory=list)   # polygon interior rings (pixel coordinates), e.g. from a proposal
    origin: str = ""                            # '' for drawn by hand; 'proposal:<uid> <method> v<version>' otherwise

    def geometry(self):
        """The shapely geometry in pixel space."""
        from shapely.geometry import LineString, Point, Polygon
        if self.kind == "point":
            return Point(self.coords[0])
        if self.kind == "line":
            return LineString(self.coords)
        return Polygon(self.coords, self.holes or None)

    def to_dict(self):
        return dict(self.__dict__)


def validate_holes(outer, holes, width, height):
    """Clean interior rings of a polygon: each needs three different vertices inside the image, and the polygon with
    its holes must be valid (holes inside the outer ring, not crossing). Returns the rings."""
    out = []
    for ring in holes or []:
        pts = validate("polygon", ring, width, height)
        out.append(pts)
    if out:
        from shapely.geometry import Polygon
        poly = Polygon(outer, out)
        if not poly.is_valid or poly.area <= 0:
            from shapely.validation import explain_validity
            raise SurveyError(f"The polygon's holes are not valid ({explain_validity(poly)}).")
    return out


MIN_AREA_PX = 0.01                  # smaller shapes collapse when written with 9 decimals of a degree
MIN_EDGE_PX = 1e-3


def validate(kind, coords, width, height):
    """Raise SurveyError unless `coords` make a valid feature of `kind` inside a width × height image."""
    from shapely.geometry import LineString
    if kind not in KINDS:
        raise SurveyError(f"Unknown feature kind {kind!r}.")
    try:
        pts = [(float(x), float(y)) for x, y in coords]
    except (TypeError, ValueError) as exc:
        raise SurveyError(f"Coordinates must be pairs of numbers: {exc}") from exc
    if not pts or not all(math.isfinite(v) for p in pts for v in p):
        raise SurveyError("A feature needs finite coordinates.")
    outside = [p for p in pts if not (0 <= p[0] <= width and 0 <= p[1] <= height)]
    if outside:
        raise SurveyError(f"{len(outside)} vertex/vertices lie outside the image ({width} × {height} pixels).")
    distinct = []
    for p in pts:
        if not distinct or (abs(p[0] - distinct[-1][0]) > 1e-9 or abs(p[1] - distinct[-1][1]) > 1e-9):
            distinct.append(p)
    if kind == "point":
        if len(pts) != 1:
            raise SurveyError("A point has exactly one coordinate.")
        return pts
    if kind == "line":
        if len(distinct) < 2 or LineString(distinct).length < MIN_EDGE_PX:
            raise SurveyError("A line needs at least two different vertices.")
        return distinct
    if len(distinct) > 1 and distinct[0] == distinct[-1]:
        distinct = distinct[:-1]
    if len(distinct) < 3:
        raise SurveyError("A polygon needs at least three different vertices.")
    from shapely.geometry import Polygon
    poly = Polygon(distinct)
    if poly.area < MIN_AREA_PX:
        raise SurveyError("The polygon has (almost) no area: its vertices are in a line or within a hundredth of a pixel.")
    if not poly.is_valid:
        from shapely.validation import explain_validity
        raise SurveyError(f"The polygon is not valid ({explain_validity(poly)}): its edges must not cross.")
    return distinct


class Project:
    """An open survey project. Use Project.create / Project.open; close() when done."""

    def __init__(self, path, con):
        self.path = Path(path)
        self.con = con
        self._undo, self._redo, self._group = [], [], None   # undo/redo of this connection, in memory

    # ------------------------------------------------------------------ open / create
    @classmethod
    def create(cls, path, info, positioning, settings=None):
        p = Path(path)
        if p.suffix.lower() != SUFFIX:
            p = p.with_suffix(SUFFIX)
        if p.exists():
            raise SurveyError(f"A survey project already exists at {p}. Open it instead.")
        p.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(p), isolation_level=None)
        try:
            con.executescript(_SCHEMA)
            proj = cls(p, con)
            with proj._tx():
                for k, v in (("schema_version", SCHEMA_VERSION), ("created", _now()), ("survey_version", SURVEY_VERSION),
                             ("source", info.to_dict()), ("declared_positioning", _declared(info)),
                             ("positioning", positioning.to_dict()), ("settings", settings or {})):
                    proj._set(k, v)
                proj._log(None, "create", {"source": info.path, "fingerprint": info.fingerprint,
                                           "positioning": positioning.kind})
            return proj
        except Exception:
            con.close()
            try:
                p.unlink()
            except OSError:
                pass
            raise

    @classmethod
    def open(cls, path):
        p = Path(path)
        if not p.is_file():
            raise SurveyError(f"No survey project at {p}.")
        con = sqlite3.connect(str(p), isolation_level=None)
        try:
            ver = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        except sqlite3.DatabaseError as exc:
            con.close()
            raise SurveyError(f"{p.name} is not a survey project: {exc}") from exc
        v = json.loads(ver[0]) if ver else None
        if v == 1:
            try:                                   # M1 project: add holes/origin and the proposals table, once
                con.execute("BEGIN IMMEDIATE")
                for stmt in [x for x in _MIGRATE_1_2.split(";") if x.strip()]:
                    con.execute(stmt)
                for stmt in [x for x in _SCHEMA.split(";") if "proposals" in x and x.strip()]:
                    con.execute(stmt)
                con.execute("UPDATE meta SET value=? WHERE key='schema_version'", (json.dumps(SCHEMA_VERSION),))
                con.execute("INSERT INTO history(uid, action, at, detail) VALUES(NULL, 'migrate', ?, ?)",
                            (_now(), json.dumps({"from": 1, "to": SCHEMA_VERSION})))
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                con.close()
                raise
        elif v != SCHEMA_VERSION:
            con.close()
            raise SurveyError(f"{p.name} has an unsupported project version {ver[0] if ver else 'none'}.")
        return cls(p, con)

    def close(self):
        try:
            self.con.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ meta
    def _tx(self):
        return _Tx(self.con)

    def _set(self, key, value):
        self.con.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, json.dumps(value)))

    def get(self, key, default=None):
        row = self.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def _log(self, uid, action, detail):
        self.con.execute("INSERT INTO history(uid, action, at, detail) VALUES(?, ?, ?, ?)",
                         (uid, action, _now(), json.dumps(detail)))

    def mark(self, key, value):
        """Keep one small fact about the project, with its time in the history."""
        with self._tx():
            self._set(key, value)
            self._log(None, key, value)

    def untouched(self, uid):
        """Whether nobody has changed or judged this shape since it was made."""
        row = self.con.execute("SELECT revision, status FROM features WHERE uid=?", (uid,)).fetchone()
        return bool(row) and row[0] == 1 and row[1] == "draft"

    @property
    def folder(self):
        return self.path.parent

    @property
    def name(self):
        return self.path.stem

    @property
    def source(self):
        return SourceInfo.from_dict(self.get("source"))

    @property
    def positioning(self):
        return Positioning.from_dict(self.get("positioning"))

    @property
    def settings(self):
        return self.get("settings", {}) or {}

    def update_settings(self, **kw):
        s = dict(self.settings)
        s.update(kw)
        with self._tx():
            self._set("settings", s)
            self._log(None, "settings", kw)

    def set_positioning(self, positioning):
        old = self.get("positioning")
        with self._tx():
            self._set("positioning", positioning.to_dict())
            self._log(None, "positioning", {"before": old, "after": positioning.to_dict()})

    def check_source(self):
        """(state, text): 'ok' when the recorded image is at its path unchanged; 'moved' when it is not there;
        'changed' when a different or modified file is there; 'georef-changed' when the same pixels now declare other
        georeferencing (a sidecar added or removed)."""
        info = self.source
        if not Path(info.path).is_file():
            return "moved", f"The image is not at {info.path}. Locate it (the same file is checked by its identity)."
        ok, why = same_source(info, info.path)
        if not ok:
            return "changed", f"The file at {info.path} is not the image of this project: {why}."
        from survey.raster import inspect
        now = inspect(info.path, with_fingerprint=False)
        if not _same_declared(_declared(now), self.get("declared_positioning")):
            return "georef-changed", ("The image now declares different georeferencing than when the project was "
                                      "created (a sidecar file was added, removed or changed). Review the positioning "
                                      "before exporting.")
        return "ok", ""

    def relocate(self, new_path):
        """Point the project at the same image in a new place (identity checked)."""
        info = self.source
        ok, why = same_source(info, new_path)
        if not ok:
            raise SurveyError(f"{Path(new_path).name} is not the image of this project: {why}.")
        d = info.to_dict()
        old = d["path"]
        d["path"] = str(Path(new_path).resolve())
        with self._tx():
            self._set("source", d)
            self._log(None, "relocate", {"from": old, "to": d["path"]})

    # ------------------------------------------------------------------ features
    def add_feature(self, kind, coords, name="", category="", note="", holes=None, origin=""):
        with self._tx():
            uid = self._insert_feature(kind, coords, name, category, note, holes, origin)
        self._note("feature", uid, None, self._snap_feature(uid),
                   f"{'import' if origin.startswith('import:') else 'draw'} {kind}")
        return uid

    def _insert_feature(self, kind, coords, name, category, note, holes, origin):
        info = self.source
        pts = validate(kind, coords, info.width, info.height)
        hl = validate_holes(pts, holes, info.width, info.height) if kind == "polygon" else []
        if holes and kind != "polygon":
            raise SurveyError("Only a polygon can have holes.")
        uid = uuid.uuid4().hex[:12]
        t = _now()
        self.con.execute("INSERT INTO features(uid, kind, name, category, note, status, coords, created, modified, "
                         "holes, origin) VALUES(?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
                         (uid, kind, name.strip() or f"{kind} {uid[:4]}", category.strip(), note.strip(),
                          json.dumps(pts), t, t, json.dumps(hl), origin))
        self._log(uid, "add", {"kind": kind, "coords": pts, "holes": hl, "name": name, "category": category,
                               "origin": origin})
        return uid

    def feature(self, uid):
        row = self.con.execute(f"SELECT {_FEATURE_COLS} FROM features WHERE uid=?", (uid,)).fetchone()
        if not row:
            raise SurveyError(f"No feature {uid} in this project.")
        return _feature(row)

    def features(self, status=None):
        q = (f"SELECT {_FEATURE_COLS} FROM features"
             + (" WHERE status=?" if status else "") + " ORDER BY rowid")       # the order they were drawn in
        return [_feature(r) for r in self.con.execute(q, (status,) if status else ())]

    def counts(self):
        out = {s: 0 for s in STATUSES}
        for s, n in self.con.execute("SELECT status, COUNT(*) FROM features GROUP BY status"):
            out[s] = n
        return out

    def edit(self, uid, **fields):
        """Change name, category, note, or the geometry (coords, and holes of a polygon). A changed geometry of an
        accepted feature returns it to draft (it must be reviewed again); changing only the words does not."""
        allowed = {"name", "category", "note", "coords", "holes"}
        bad = set(fields) - allowed
        if bad:
            raise SurveyError(f"Cannot edit {', '.join(sorted(bad))}.")
        f = self.feature(uid)
        if "holes" in fields and f.kind != "polygon" and fields["holes"]:
            raise SurveyError("Only a polygon can have holes.")
        new = dict(name=f.name, category=f.category, note=f.note, coords=f.coords, holes=f.holes)
        new.update({k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items()})
        info = self.source
        new["coords"] = [list(p) for p in validate(f.kind, new["coords"], info.width, info.height)]
        new["holes"] = ([[list(p) for p in r] for r in validate_holes(new["coords"], new["holes"], info.width, info.height)]
                        if f.kind == "polygon" else [])
        moved = new["coords"] != [list(p) for p in f.coords] or new["holes"] != [[list(p) for p in r] for r in f.holes]
        status = "draft" if (moved and f.status == "accepted") else f.status
        before = self._snap_feature(uid)
        with self._tx():
            self.con.execute("UPDATE features SET name=?, category=?, note=?, coords=?, holes=?, status=?, modified=?, "
                             "revision=revision+1 WHERE uid=?",
                             (new["name"], new["category"], new["note"], json.dumps(new["coords"]),
                              json.dumps(new["holes"]), status, _now(), uid))
            self._log(uid, "edit", {"before": f.to_dict(), "after": new, "geometry_changed": moved,
                                    "status_reset": status != f.status})
        self._note("feature", uid, before, self._snap_feature(uid), f"edit {'shape' if moved else 'details'} of {f.name}")
        return status

    def set_status(self, uid, status):
        if status not in STATUSES:
            raise SurveyError(f"Unknown status {status!r}.")
        f = self.feature(uid)
        if status == "accepted":
            info = self.source
            validate(f.kind, f.coords, info.width, info.height)
            if f.holes:
                validate_holes(f.coords, f.holes, info.width, info.height)
        before = self._snap_feature(uid)
        with self._tx():
            self.con.execute("UPDATE features SET status=?, reviewed=?, modified=?, revision=revision+1 WHERE uid=?",
                             (status, _now(), _now(), uid))
            self._log(uid, "status", {"before": f.status, "after": status})
        self._note("feature", uid, before, self._snap_feature(uid), f"mark {f.name} {status}")

    def delete(self, uid):
        f = self.feature(uid)
        before = self._snap_feature(uid)
        with self._tx():
            self.con.execute("DELETE FROM features WHERE uid=?", (uid,))
            self._log(uid, "delete", {"before": f.to_dict()})
        self._note("feature", uid, before, None, f"delete {f.name}")

    # ------------------------------------------------------------------ control points (survey.gcp)
    def control_points(self):
        """The control-point work of this project (kept between sessions, before and after it is applied):
        {'points': [ControlPoint dicts], 'crs': text, 'model': 'similarity' | 'affine'}."""
        d = self.get("control_points", None) or {}
        return {"points": list(d.get("points") or []), "crs": d.get("crs", ""), "model": d.get("model", "similarity")}

    def save_control_points(self, points, crs, model):
        d = {"points": [p if isinstance(p, dict) else p.to_dict() for p in points], "crs": (crs or "").strip(),
             "model": model}
        with self._tx():
            self._set("control_points", d)
            self._log(None, "control-points", {"count": len(d["points"]), "crs": d["crs"], "model": model})

    # ------------------------------------------------------------------ overlay layers (survey.overlay)
    # The index (light) and each overlay's features (in their original CRS) are separate meta keys, so listing the
    # overlays never loads their geometry.
    def overlay_index(self):
        return self.get("overlays", []) or []

    def save_overlay(self, rec):
        light = {k: v for k, v in rec.items() if k != "features"}
        idx = [o for o in self.overlay_index() if o["id"] != rec["id"]] + [light]
        with self._tx():
            self._set(f"overlay:{rec['id']}", rec["features"])
            self._set("overlays", idx)
            self._log(None, "overlay-add", {"id": rec["id"], "name": rec["name"], "sha256": rec["sha256"],
                                            "features": len(rec["features"]), "crs": rec["crs_label"]})

    def load_overlay(self, oid):
        light = next((o for o in self.overlay_index() if o["id"] == oid), None)
        if light is None:
            raise SurveyError(f"No overlay {oid} in this project.")
        return dict(light, features=self.get(f"overlay:{oid}", []) or [])

    def update_overlay(self, oid, **kw):
        idx = self.overlay_index()
        for o in idx:
            if o["id"] == oid:
                o.update(kw)
        with self._tx():
            self._set("overlays", idx)

    def delete_overlay(self, oid):
        idx = [o for o in self.overlay_index() if o["id"] != oid]
        with self._tx():
            self.con.execute("DELETE FROM meta WHERE key=?", (f"overlay:{oid}",))
            self._set("overlays", idx)
            self._log(None, "overlay-remove", {"id": oid})

    # ------------------------------------------------------------------ reference outlines and scorecards (M2)
    # Kept in `meta` (no schema change): the uids of hand-drawn polygons marked as references, and past scorecard
    # runs (newest last, at most MAX_SCORECARDS).
    def references(self):
        """Hand-drawn polygons marked as reference outlines, in drawing order (deleted features drop out)."""
        uids = set(self.get("reference_uids", []) or [])
        return [f for f in self.features() if f.uid in uids]

    def is_reference(self, uid):
        return uid in set(self.get("reference_uids", []) or [])

    def set_reference(self, uid, on=True):
        """Mark (or unmark) a feature as a reference outline for the Assist scorecard. Polygons drawn by hand or
        imported can be references; an outline that came from Assist cannot (it would score Assist against itself)."""
        f = self.feature(uid)
        if on and f.kind != "polygon":
            raise SurveyError("Only a polygon can be a reference outline (Assist proposes polygons).")
        if on and f.origin.startswith("suggest:"):
            raise SurveyError("This outline was suggested from the heights, so it is no reference. Draw the reference by hand with the Polygon tool.")
        if on and f.origin.startswith("proposal:"):
            raise SurveyError("This polygon came from an Assist proposal, so it cannot be a reference: Assist would be "
                              "scored against its own output. Draw the reference by hand with the Polygon tool (or "
                              "import a surveyed outline).")
        uids = [u for u in (self.get("reference_uids", []) or []) if u != uid] + ([uid] if on else [])
        with self._tx():
            self._set("reference_uids", uids)
            self._log(uid, "reference", {"on": bool(on)})

    def add_scorecard(self, run):
        runs = (self.get("scorecards", []) or []) + [run]
        with self._tx():
            self._set("scorecards", runs[-MAX_SCORECARDS:])
            self._log(None, "scorecard", {"id": run.get("id"), "method": run.get("method"),
                                          "summary": run.get("summary", {}).get("overall")})

    def scorecards(self):
        return self.get("scorecards", []) or []

    # ------------------------------------------------------------------ proposals (M2)
    def add_proposal(self, rec):
        """Store a proposal record (survey.assist.propose) as pending. A proposal whose key (method, version,
        parameters, source and prompt) was REJECTED before is not stored again: the rejected record is returned with
        status 'rejected', so a rejection never silently comes back."""
        old = self.rejected_proposal(rec["key"])
        if old is not None:
            return old
        uid = uuid.uuid4().hex[:12]
        with self._tx():
            self.con.execute("UPDATE proposals SET status='discarded', decided=? WHERE status='pending'", (_now(),))
            self.con.execute(f"INSERT INTO proposals({_PROPOSAL_COLS}) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', "
                             "NULL, ?, NULL)",
                             (uid, rec["key"], rec["method"], rec["method_version"], json.dumps(rec["params"]),
                              json.dumps(rec["prompt"]), json.dumps(rec["patch"]), rec["source_fingerprint"],
                              json.dumps(rec["outer"]), json.dumps(rec["holes"]), json.dumps(rec["metrics"]), _now()))
            self._log(uid, "proposal", {"method": rec["method"], "version": rec["method_version"], "key": rec["key"],
                                        "prompt": rec["prompt"], "metrics": rec["metrics"]})
        return self.proposal(uid)

    def proposal(self, uid):
        row = self.con.execute(f"SELECT {_PROPOSAL_COLS} FROM proposals WHERE uid=?", (uid,)).fetchone()
        if not row:
            raise SurveyError(f"No proposal {uid} in this project.")
        return _proposal(row)

    def proposals(self, status=None):
        q = f"SELECT {_PROPOSAL_COLS} FROM proposals" + (" WHERE status=?" if status else "") + " ORDER BY rowid"
        return [_proposal(r) for r in self.con.execute(q, (status,) if status else ())]

    def pending_proposal(self):
        p = self.proposals("pending")
        return p[-1] if p else None

    def rejected_proposal(self, key):
        row = self.con.execute(f"SELECT {_PROPOSAL_COLS} FROM proposals WHERE key=? AND status='rejected' "
                               "ORDER BY rowid DESC LIMIT 1", (key,)).fetchone()
        return _proposal(row) if row else None

    def decide_proposal(self, uid, decision, name="", category="", note=""):
        """accept: a DRAFT polygon feature (holes kept) is created from it, linked both ways; the reviewer still
        names, categorises and accepts that feature before it is exported. reject: remembered, never shown again for
        the same prompt and settings. discard: put aside without a rejection (e.g. retried with other settings)."""
        if decision not in ("accept", "reject", "discard"):
            raise SurveyError(f"Unknown decision {decision!r}.")
        pr = self.proposal(uid)
        if pr["status"] != "pending":
            raise SurveyError(f"Proposal {uid} was already {pr['status']}.")
        pbefore = self._snap_proposal(uid)
        with self._tx():
            fid = None
            if decision == "accept":
                fid = self._insert_feature("polygon", pr["outer"], name or f"proposal {uid[:4]}", category, note,
                                           pr["holes"], f"proposal:{uid} {pr['method']} v{pr['method_version']}")
            status = {"accept": "accepted", "reject": "rejected", "discard": "discarded"}[decision]
            self.con.execute("UPDATE proposals SET status=?, feature_uid=?, decided=? WHERE uid=?",
                             (status, fid, _now(), uid))
            self._log(uid, f"proposal-{status}", {"feature": fid})
        with self.group(f"proposal {status}"):
            self._note("proposal", uid, pbefore, self._snap_proposal(uid), "")
            if fid:
                self._note("feature", fid, None, self._snap_feature(fid), "")
        return fid

    # ------------------------------------------------------------------ undo / redo
    # Each change to a feature (and each proposal decision) is noted as (table, uid, state before, state after) once
    # its transaction has committed; a group (one user action, e.g. an import) is undone or redone as one transaction.
    # Undo first checks that every item is still in its 'after' state (redo: 'before'); if something changed it in
    # between, nothing is applied and the stacks are cleared. Kept in memory: closing the project ends them. The
    # history table keeps every change, undone or not.
    MAX_UNDO = 100

    def _snap_feature(self, uid):
        row = self.con.execute(f"SELECT rowid, {_FEATURE_COLS} FROM features WHERE uid=?", (uid,)).fetchone()
        if not row:
            return None
        return dict(zip(["rowid"] + [c.strip() for c in _FEATURE_COLS.split(",")], row))

    def _snap_proposal(self, uid):
        row = self.con.execute("SELECT status, feature_uid, decided FROM proposals WHERE uid=?", (uid,)).fetchone()
        return dict(zip(("status", "feature_uid", "decided"), row)) if row else None

    def _snap(self, table, uid):
        return self._snap_feature(uid) if table == "feature" else self._snap_proposal(uid)

    def _note(self, table, uid, before, after, label):
        if before == after:
            return
        item = (table, uid, before, after)
        if self._group is not None:
            self._group["items"].append(item)
            return
        self._undo.append({"label": label, "items": [item]})
        del self._undo[:-self.MAX_UNDO]
        self._redo.clear()

    @contextmanager
    def group(self, label):
        """Record everything inside as ONE undo step (nested groups join the outer one)."""
        if self._group is not None:
            yield
            return
        self._group = {"label": label, "items": []}
        try:
            yield
        finally:
            g, self._group = self._group, None
            if g["items"]:
                self._undo.append(g)
                del self._undo[:-self.MAX_UNDO]
                self._redo.clear()

    def can_undo(self):
        return self._undo[-1]["label"] if self._undo else None

    def can_redo(self):
        return self._redo[-1]["label"] if self._redo else None

    def undo(self):
        """Undo the last step. Returns its label, or None when there is nothing to undo."""
        return self._step(self._undo, self._redo, back=True)

    def redo(self):
        return self._step(self._redo, self._undo, back=False)

    def _step(self, src, dst, back):
        if not src:
            return None
        g = src[-1]
        items = list(reversed(g["items"])) if back else g["items"]
        for table, uid, before, after in items:
            if not _same_state(self._snap(table, uid), after if back else before):
                self._undo.clear()
                self._redo.clear()
                raise SurveyError(f"Cannot {'undo' if back else 'redo'} '{g['label']}': it was changed since. "
                                  "Undo history cleared; the project is unchanged.")
        with self._tx():
            for table, uid, before, after in items:
                self._apply(table, uid, before if back else after)
            self._log(None, "undo" if back else "redo", {"step": g["label"], "items": [(t, u) for t, u, _b, _a in items]})
        src.pop()
        dst.append(g)
        return g["label"]

    def _apply(self, table, uid, state):
        if table == "proposal":
            self.con.execute("UPDATE proposals SET status=?, feature_uid=?, decided=? WHERE uid=?",
                             (state["status"], state["feature_uid"], state["decided"], uid))
            return
        if state is None:
            self.con.execute("DELETE FROM features WHERE uid=?", (uid,))
            return
        cols = [c.strip() for c in _FEATURE_COLS.split(",")]
        if self.con.execute("SELECT 1 FROM features WHERE uid=?", (uid,)).fetchone():
            self.con.execute("UPDATE features SET " + ", ".join(f"{c}=?" for c in cols[1:]) + " WHERE uid=?",
                             [state[c] for c in cols[1:]] + [uid])
        else:                                       # back in its old place in the drawing order
            taken = self.con.execute("SELECT 1 FROM features WHERE rowid=?", (state["rowid"],)).fetchone()
            if taken:
                self.con.execute(f"INSERT INTO features({_FEATURE_COLS}) VALUES({', '.join('?' * len(cols))})",
                                 [state[c] for c in cols])
            else:
                self.con.execute(f"INSERT INTO features(rowid, {_FEATURE_COLS}) VALUES(?, {', '.join('?' * len(cols))})",
                                 [state["rowid"]] + [state[c] for c in cols])

    def history(self, uid=None):
        q = "SELECT id, uid, action, at, detail FROM history" + (" WHERE uid=?" if uid else "") + " ORDER BY id"
        return [{"id": i, "uid": u, "action": a, "at": t, "detail": json.loads(d)}
                for i, u, a, t, d in self.con.execute(q, (uid,) if uid else ())]


def _same_state(a, b):
    """Equal feature/proposal states, the row number aside (a restored row may get another one)."""
    if a is None or b is None:
        return a is b
    return {k: v for k, v in a.items() if k != "rowid"} == {k: v for k, v in b.items() if k != "rowid"}


class _Tx:
    def __init__(self, con):
        self.con = con

    def __enter__(self):
        self.con.execute("BEGIN IMMEDIATE")
        return self.con

    def __exit__(self, et, ev, tb):
        self.con.execute("ROLLBACK" if et else "COMMIT")
        return False


def _feature(row):
    uid, kind, name, category, note, status, coords, created, modified, reviewed, revision, holes, origin = row
    return Feature(uid, kind, name, category, note, status, json.loads(coords), created, modified, reviewed, revision,
                   json.loads(holes or "[]"), origin or "")


def _proposal(row):
    keys = [k.strip() for k in _PROPOSAL_COLS.split(",")]
    d = dict(zip(keys, row))
    for k in ("params", "prompt", "patch", "outer", "holes", "metrics"):
        d[k] = json.loads(d[k])
    return d


def _declared(info):
    """The georeferencing the file itself declares (to notice later changes). Sidecars are named by their role
    relative to the image (<stem>.jgw, <name>.aux.xml), so moving or renaming the image together with them is not
    a change."""
    return {"positioning": info.positioning, "transform": list(info.transform) if info.has_transform else None,
            "crs_wkt": info.crs_wkt, "files": _sidecar_roles(info.files)}


def _sidecar_roles(files):
    if not files:
        return []
    main = Path(files[0])
    out = []
    for f in files[1:]:
        n = Path(f).name
        if n.lower().startswith(main.name.lower()):
            out.append("<name>" + n[len(main.name):].lower())
        elif n.lower().startswith(main.stem.lower()):
            out.append("<stem>" + n[len(main.stem):].lower())
        else:
            out.append(n.lower())
    return sorted(out)


def _same_declared(a, b):
    """Same declared georeferencing: kind, files, transform (to 1e-9 relative) and CRS compared by meaning, so a newer
    GDAL writing the same CRS as different WKT text is not a change."""
    if not a or not b or a.get("positioning") != b.get("positioning") or a.get("files") != b.get("files"):
        return False
    ta, tb = a.get("transform"), b.get("transform")
    if (ta is None) != (tb is None):
        return False
    if ta is not None and any(abs(x - y) > 1e-9 * max(1.0, abs(x), abs(y)) for x, y in zip(ta, tb)):
        return False
    ca, cb = a.get("crs_wkt"), b.get("crs_wkt")
    if (ca is None) != (cb is None):
        return False
    if ca is not None and ca != cb:
        from pyproj import CRS
        try:
            return CRS.from_wkt(ca).equals(CRS.from_wkt(cb))
        except Exception:
            return False
    return True


def default_project_path(image_path):
    """<image folder>/<image stem>_survey/<image stem>.mpsurvey"""
    p = Path(image_path)
    return p.parent / f"{p.stem}_survey" / f"{p.stem}{SUFFIX}"
