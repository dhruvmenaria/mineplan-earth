"""Widget-free state of the guided workflow: one drawing, its settings, its check and the job it shows.

The Tk shell (guided_ui.py) renders this state. Workers never change it: they post their results to the Tk thread,
which calls the methods here. Everything a result depends on is part of the run request (drawing, rule library and the
user's saved decisions, mapping, processing options), so:

* a check result belongs to exactly one request key; a different drawing or setting means "not checked";
* the shown job is reported out of date (ibm_review.job_staleness) when the request a conversion would use now differs
  from the job's own, and it stays on disk until a new job succeeds (CURRENT.json moves only then);
* one operation at a time: begin() refuses a second start, and an operation's request is frozen when it starts.

States: empty → drawing_selected → analysing → checks_ready → review_pending → exporting → completed, plus failed,
cancelled and out_of_date. They are derived from the facts above, never stored separately.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import ibm_review

STATE_LABELS = {
    "empty": "No drawing",
    "drawing_selected": "Drawing selected — not checked yet",
    "analysing": "Checking the drawing…",
    "checks_ready": "Checked — ready to export",
    "review_pending": "Review decisions not saved yet",
    "exporting": "Exporting…",
    "completed": "Export complete",
    "out_of_date": "Results need rebuilding",
    "failed": "Last run failed",
    "cancelled": "Last run cancelled",
}
MODES = {"auto": "Auto (batched above 150 MB)", "batched": "Batched (bounded memory)", "single": "Single pass (whole drawing)"}


@dataclass(frozen=True)
class Settings:
    """Everything besides the drawing that a conversion of the mining-plan package is started with."""
    out_root: str = ""
    rules_base: str = ""
    mapping: str | None = None
    mode: str = "auto"
    tiles: bool = True
    strict: bool = False
    overlays: bool = True
    dwg_converter: str = ""

    def params(self):
        from ibm_engine.params import DEFAULT
        return dataclasses.replace(DEFAULT, batched_mode=self.mode, tile_extraction=bool(self.tiles),
                                   batched_combined=not self.strict)


def default_out_root(source):
    p = Path(source)
    return str(p.with_name(p.stem + "_IBM_KMZ"))


def omitted_by_strict():
    """What strict batches leave out, said before a run starts (and recorded by the engine after it)."""
    return ["the combined all-year KMZ (PROPOSED_ALL_YEAR_COMBINED)", "the year Working shapefiles (Working_YearN)"]


class BusyError(RuntimeError):
    pass


def key_of_record(rec):
    """Request key of a request record (RunRequest.record, as kept in job.json and PREFLIGHT.json): everything that
    changes a check or a conversion's content; the output folder, overlay pictures and the DWG backend path do not."""
    r = dict(rec or {})
    r["rules_sha256"] = (r.pop("rules", None) or {}).get("rules_sha256")
    for k in ("out_root", "overlays", "dwg_converter"):
        r.pop(k, None)
    return hashlib.sha256(json.dumps(r, sort_keys=True, default=str).encode()).hexdigest()


CHECK_RESULT = "CHECK_RESULT.json"


def find_check(out_root, key):
    """The newest completed check under <out_root>/preflight/ made with this request key, or None."""
    root = Path(out_root or "") / "preflight"
    if not out_root or not root.is_dir():
        return None
    for d in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        meta = ibm_review._read_json(d / "PREFLIGHT.json", {}) or {}
        if meta.get("status") != "completed" or not meta.get("request") or key_of_record(meta["request"]) != key:
            continue
        # A request can be unchanged across a renderer upgrade. Old batched evidence had mismatched labels;
        # reuse only current evidence, so selecting that drawing causes a fresh check after the upgrade.
        evidence = ibm_review._evidence_doc(d)
        if not evidence or evidence.get('schema') != ibm_review.REUSABLE_EVIDENCE or \
                (evidence.get('provenance') or {}).get('evidence_schema') != ibm_review.REUSABLE_EVIDENCE:
            continue
        res = ibm_review._read_json(d / CHECK_RESULT, None)
        if res:
            return res
    return None


class Session:
    def __init__(self, rules_base=None):
        self.source = None                       # absolute path of the drawing the user chose
        self.settings = Settings(rules_base=str(rules_base or ibm_review.default_base_rules()))
        self.out_root_chosen = False             # the user picked the output folder (kept when the drawing changes)
        self.check = None                        # {"key", "result", "dir", "finished"} of the check of this request
        self.job = None                          # the job the Results page shows (jobs/<id>)
        self.operation = None                    # {"kind", "started", "request", "key"} while something runs
        self.outcome = None                      # {"kind", "status", "message"} of the last run that did not succeed
        self.pending_decisions = 0               # review assignments made but not saved
        self._job_reasons = None                 # cached staleness of self.job for the current request
        self._job_reasons_key = None
        self._listeners = []

    # ------------------------------------------------------------------ observers
    def subscribe(self, fn):
        self._listeners.append(fn)
        return fn

    def _changed(self, what):
        self._job_reasons = None
        for fn in list(self._listeners):
            fn(what)

    # ------------------------------------------------------------------ request
    def request(self):
        if not self.source:
            return None
        s = self.settings
        return ibm_review.RunRequest(source=self.source, out_root=s.out_root, rules_base=s.rules_base, mapping=s.mapping,
                                     params=s.params().as_dict(), overlays=s.overlays, dwg_converter=s.dwg_converter)

    def request_key(self):
        """Identity of what a check or conversion started now would use: the drawing (path, size, modification time),
        the rule library and saved decisions, the mapping and the processing options."""
        req = self.request()
        if req is None:
            return None
        try:
            _rules, src = ibm_review.effective_rules(req.rules_base)
        except (OSError, ValueError):
            src = None
        try:
            msha = ibm_review.file_sha256(req.mapping) if req.mapping else None
        except OSError:
            msha = "unreadable"
        return key_of_record(req.record(src, msha))

    # ------------------------------------------------------------------ changes
    def set_source(self, path):
        """A new drawing: its check, review and shown result start again. The output folder follows the drawing
        unless the user chose one; the shown result is that folder's current (published) job, if any."""
        path = str(Path(path).expanduser().resolve())
        if self.operation:
            raise BusyError("Wait for the current operation to finish or cancel it first.")
        self.source = path
        if not self.out_root_chosen:
            self.settings = dataclasses.replace(self.settings, out_root=default_out_root(path))
        self.check = None
        self.outcome = None
        self.pending_decisions = 0
        self.job = self._current_job_for_source()
        self._changed("source")

    def update_settings(self, **changes):
        if self.operation:
            raise BusyError("Settings cannot change while an operation runs.")
        if "out_root" in changes:
            self.out_root_chosen = True
        new = dataclasses.replace(self.settings, **changes)
        if new == self.settings:
            return
        moved = new.out_root != self.settings.out_root
        self.settings = new                      # a check made with other settings is kept but no longer valid
        if moved:
            self.job = self._current_job_for_source()
        self._changed("settings")

    def decisions_changed(self):
        """Saved review decisions change the rules a conversion uses: the check and the shown job are re-evaluated."""
        self.pending_decisions = 0
        self._changed("decisions")

    def set_pending(self, n):
        if n != self.pending_decisions:
            self.pending_decisions = n
            self._changed("pending")

    def _current_job_for_source(self):
        out = self.settings.out_root
        job = ibm_review.current_job(out) if out and Path(out).is_dir() else None
        if job is None or not self.source:
            return None
        try:
            if Path(ibm_review.request_of_job(job).source).resolve() != Path(self.source):
                return None                      # that folder's result is of another drawing
        except ValueError:
            meta = ibm_review._read_json(Path(job) / "job.json", {}) or {}
            if Path(str(meta.get("source", ""))).name != Path(self.source).name:
                return None
        return job

    # ------------------------------------------------------------------ operations
    def begin(self, kind):
        """Start an operation ('check' or 'export' or 'rebuild'); its request is frozen here. Refuses a second start."""
        if self.operation:
            raise BusyError(f"{self.operation['kind'].capitalize()} is already running.")
        req = self.request()
        if req is None:
            raise ValueError("Choose a drawing first.")
        self.operation = {"kind": kind, "started": time.time(), "request": req, "key": self.request_key()}
        self.outcome = None
        self._changed("operation")
        return self.operation

    def finish_check(self, op, result):
        self.operation = None
        self.check = {"key": op["key"], "result": result, "dir": result.get("dir"), "finished": time.time()}
        self._changed("check")

    def finish_export(self, op, job_dir, published=True, message=None):
        self.operation = None
        if published and job_dir:
            self.job = Path(job_dir)
        else:
            self.outcome = {"kind": op["kind"], "status": "incomplete", "message": message or "not published"}
        self._changed("export")

    def stopped(self, op, status, message=""):
        """A cancelled or failed operation: nothing it would have produced replaces what is shown."""
        self.operation = None
        self.outcome = {"kind": op["kind"] if op else "operation", "status": status, "message": message}
        self._changed("stopped")

    # ------------------------------------------------------------------ derived
    def job_reasons(self):
        """Why the shown job does not match what a conversion would use now ([] when current)."""
        if self.job is None:
            return []
        # The source, mapping or decisions can change outside this session. The request key uses cheap source
        # metadata and small rule/mapping hashes, never reads the large drawing on the Tk thread.
        key = (str(self.job), self.request_key(), self.settings.overlays)
        if self._job_reasons is None or key != self._job_reasons_key:
            req = self.request()
            reasons = ibm_review.job_staleness(self.job, request=req, hash_source=False) if req else []
            try:
                old = ibm_review.request_of_job(self.job)
                if req is not None and old.overlays != req.overlays:
                    reasons.append("the overlay-pictures option changed")
            except ValueError:
                pass
            self._job_reasons = reasons
            self._job_reasons_key = key
        return list(self._job_reasons)

    @property
    def check_valid(self):
        return bool(self.check) and self.check.get("key") == self.request_key()

    @property
    def state(self):
        if self.operation:
            return "analysing" if self.operation["kind"] == "check" else "exporting"
        if not self.source:
            return "empty"
        if self.outcome and self.outcome["status"] in ("failed", "cancelled"):
            return self.outcome["status"]
        if self.pending_decisions:
            return "review_pending"
        if self.job is not None:
            return "out_of_date" if self.job_reasons() else "completed"
        if self.outcome and self.outcome["status"] == "incomplete":
            return "failed"
        if self.check_valid:
            return "checks_ready"
        return "drawing_selected"

    @property
    def state_label(self):
        return STATE_LABELS[self.state]
