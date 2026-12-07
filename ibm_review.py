"""IBM signature review as a service, independent of Tk.

The IBM window and the guided workflow call these functions; they never parse log text for business state.

* prepare   load_review(job)            rows of a job's unknown signatures, single-pass or batched
* rules     effective_rules(base)       the rule library a run uses: base library + this user's saved decisions
* save      save_decisions(base, rows)  validates every row, writes once, returns a SaveSummary; never writes a
                                        shipped or chosen rule library file (only the user's decision store)
* request   RunRequest                  what a job was started with, stored in job.json, so it can be rebuilt
* state     job_summary / job_staleness / compare_jobs

Decisions keep the engine's own format (rulebook.add_decision: signature, feature, by, date, scope, source SHA-256,
plate kinds, note) and the engine's precedence: base-library decisions first, then the user's in the order saved,
exactly as if they had been appended to the library file. Unresolved items stay unresolved until a person decides;
nothing here assigns a category.
"""
from __future__ import annotations

import copy
import dataclasses
import datetime as _dt
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

USER_DATA_ENV = "MINEPLAN_USER_DATA"
DECISIONS_SCHEMA = "mineplan-ibm-decisions/1"
REQUEST_SCHEMA = "mineplan-run-request/1"
SIG_KEYS = ("type", "layer", "aci", "true_color", "lt_class", "pattern", "block")


# ---------------------------------------------------------------------------------------------- small helpers
def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def _atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_json(obj):
    return _sha256_bytes(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))


_FILE_HASHES = {}


def file_sha256(path):
    """SHA-256 of a file, cached by (path, size, modification time) so a 1.75 GB drawing is hashed once per change."""
    p = Path(path)
    st = p.stat()
    key = (str(p.resolve()), st.st_size, st.st_mtime_ns)
    if key not in _FILE_HASHES:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        _FILE_HASHES[key] = h.hexdigest()
    return _FILE_HASHES[key]


def signature_of(row):
    return tuple(row.get(k) for k in SIG_KEYS)


def _decision_key(d):
    return json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------------------------- rule stores
def shipped_rules_dir():
    from ibm_engine.pipeline import RULES_DIR
    return Path(RULES_DIR)


def default_base_rules():
    return shipped_rules_dir() / "default_template.json"


def user_data_dir():
    """Writable per-user folder: %APPDATA%\\MinePlan Earth on Windows; MINEPLAN_USER_DATA overrides it."""
    env = os.environ.get(USER_DATA_ENV, "").strip()
    if env:
        return Path(env)
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "MinePlan Earth"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "mineplan-earth"


def is_shipped(path):
    try:
        return Path(path).resolve().parent == shipped_rules_dir().resolve()
    except OSError:
        return False


def _template_of(rules):
    name = str(rules.get("template") or "default")
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:60] or "default"


def decisions_path(rules):
    """The user's decision store for a rule library's drafting template."""
    return user_data_dir() / "ibm_rules" / f"{_template_of(rules)}.decisions.json"


def load_decision_store(path):
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"The decision store {path} cannot be read; it was left unchanged: {exc}") from exc
    try:
        doc = json.loads(text)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"The decision store {path} is damaged; it was left unchanged: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("schema") != DECISIONS_SCHEMA or not isinstance(doc.get("decisions"), list):
        raise ValueError(f"The decision store {path} is not a MinePlan Earth decision file; it was left unchanged.")
    return doc


@dataclass
class RuleSources:
    """Where the rules of a run come from (shown in the window, stored in the run request)."""
    base_path: str
    base_sha256: str
    base_version: object
    base_decisions: int
    store_path: str
    store_exists: bool
    store_revision: int
    user_decisions_applied: int
    not_applicable: list = field(default_factory=list)   # user decisions whose feature this library does not have
    effective_sha256: str = ""
    decisions: int = 0                                   # decisions the run receives (base + user)

    def line(self):
        where = f"{self.user_decisions_applied} of your saved decisions (revision {self.store_revision}) from {self.store_path}" \
            if self.store_exists else f"no saved decisions yet (they will be kept in {self.store_path})"
        extra = f"; {len(self.not_applicable)} saved decision(s) name a category this library does not have and are not used" \
            if self.not_applicable else ""
        return f"Rule library: {self.base_path} ({self.base_decisions} decision(s) inside it); {where}{extra}."

    def record(self):
        return {"base_path": self.base_path, "base_sha256": self.base_sha256, "base_version": self.base_version,
                "store_path": self.store_path, "store_revision": self.store_revision,
                "user_decisions_applied": self.user_decisions_applied, "decisions": self.decisions,
                "rules_sha256": self.effective_sha256}


def decision_conflicts(decisions):
    """Messages for decisions that cannot both hold: the same signature and scope (and drawing), overlapping plate
    kinds and different categories. The classifier would silently apply whichever comes first, so a rule set with
    such a pair is refused instead (rulebook.add_decision never creates one)."""
    groups = {}
    for d in decisions:
        scope = d.get("scope", "template")
        key = (json.dumps(d.get("signature"), sort_keys=True), scope, d.get("source_sha256") if scope == "drawing" else None)
        groups.setdefault(key, []).append(d)
    out = []
    for (sig, scope, _sha), ds in groups.items():
        for a in range(len(ds)):
            for b in range(a + 1, len(ds)):
                d, e = ds[a], ds[b]
                if d.get("feature") == e.get("feature"):
                    continue
                ka = set(d["plate_kinds"]) if d.get("plate_kinds") else None
                kb = set(e["plate_kinds"]) if e.get("plate_kinds") else None
                if ka is not None and kb is not None and not ka & kb:
                    continue
                s_ = json.loads(sig) or {}
                out.append(f'{s_.get("type")} on layer {s_.get("layer")} (colour {s_.get("aci")}) is decided as {d.get("feature")} '
                           f'(by {d.get("by")}, {d.get("date")}) and as {e.get("feature")} (by {e.get("by")}, {e.get("date")}) '
                           f'for the same {scope} scope and plate kinds')
    return out


def effective_rules(base_path=None, store=None, require_store=False):
    """(rules dict, RuleSources): the base library with saved decisions appended (base decisions first, then the
    store's in the order saved: the classifier's precedence). The base file is only read. A saved decision already
    present in the base (a migrated copy) is not repeated.

    store: the decision store to use; None = this user's store for the library's template (what the app uses), or
    a path to a store file. require_store: refuse when that store does not exist (an explicitly requested store is
    never treated as empty). A damaged or foreign store file, and conflicting decisions, are refused (ValueError)."""
    base_path = Path(base_path or default_base_rules())
    raw = base_path.read_bytes()
    base = json.loads(raw.decode("utf-8"))
    rules = copy.deepcopy(base)
    rules.setdefault("decisions", [])
    store = Path(store) if store else decisions_path(base)
    doc = load_decision_store(store)
    if doc is None and require_store:
        raise ValueError(f"No decision store at {store}. Nothing was converted. Save review decisions in the app first, "
                         "give the path of an existing store, or run without --decisions to use the rule library alone.")
    have = {_decision_key(d) for d in rules["decisions"]}
    applied, not_applicable = 0, []
    for d in (doc or {}).get("decisions", []):
        if d.get("feature") not in rules.get("features", {}):
            not_applicable.append(d)
            continue
        if _decision_key(d) in have:
            continue
        rules["decisions"].append(copy.deepcopy(d))
        have.add(_decision_key(d))
        applied += 1
    conflicts = decision_conflicts(rules["decisions"])
    if conflicts:
        raise ValueError(f"The rule library {base_path} and the decision store {store} hold conflicting decisions; nothing "
                         "was converted and no file was changed. Remove one decision of each pair:\n  "
                         + "\n  ".join(conflicts[:10]) + (f"\n  … and {len(conflicts) - 10} more" if len(conflicts) > 10 else ""))
    src = RuleSources(base_path=str(base_path), base_sha256=_sha256_bytes(raw), base_version=base.get("version"),
                      base_decisions=len(base.get("decisions", [])), store_path=str(store), store_exists=doc is not None,
                      store_revision=int((doc or {}).get("revision", 0)), user_decisions_applied=applied,
                      not_applicable=not_applicable, effective_sha256=_sha256_json(rules),
                      decisions=len(rules["decisions"]))
    return rules, src


# ---------------------------------------------------------------------------------------------- jobs
def job_dir_of(path):
    """The jobs/<id> folder for a job folder, its output folder or a file inside it; None if there is none."""
    p = Path(path)
    for cand in [p] + list(p.parents)[:4]:
        if (cand / "job.json").is_file():
            return cand
    return None


def output_dir_of(job_dir):
    job_dir = Path(job_dir)
    meta = _read_json(job_dir / "job.json", {}) or {}
    if meta.get("output"):
        out = job_dir.parent.parent / meta["output"]
        if out.is_dir():
            return out
    for name in ("output", "output_INCOMPLETE", "partial_output_DO_NOT_USE"):
        if (job_dir / name).is_dir():
            return job_dir / name
    return None


def current_job(out_root):
    """jobs/<id> named by <out_root>/CURRENT.json (the last published result), or None."""
    cur = _read_json(Path(out_root) / "CURRENT.json", {}) or {}
    if not cur.get("job_id"):
        return None
    d = Path(out_root) / "jobs" / cur["job_id"]
    return d if d.is_dir() else None


# ---------------------------------------------------------------------------------------------- prepare review
@dataclass
class Review:
    job_dir: str | None
    output_dir: str
    rows: list
    source_sha256: str | None
    mode: str
    files: list
    evidence_dir: str | None = None              # the check whose review_evidence.json describes these rows
    evidence_note: str = ""                      # where the evidence comes from, or why there is none
    evidence_refused: bool = False               # a check's evidence exists but does not fit this job (see find_evidence)

    @property
    def unresolved_items(self):
        return sum(int(r.get("count") or 0) for r in self.rows)


def load_review(path):
    """Unknown signatures of a job or a check, ready for review, with the check's review evidence attached (see
    attach_evidence)."""
    review = _load_rows(path)
    if (Path(path) / "PREFLIGHT.json").is_file():          # a check folder: its own evidence
        attach_evidence(review, Path(path), "made by this check")
    elif review.job_dir:                                    # a job: a check of the same drawing AND configuration only
        folder, note, refused = find_evidence(Path(review.job_dir).parent.parent, review.source_sha256, review.job_dir)
        if folder is not None:
            attach_evidence(review, folder, note)
        else:
            review.evidence_note, review.evidence_refused = note, refused
    return review


EVIDENCE_FILE = "review_evidence.json"
EVIDENCE_SCHEMAS = ("mineplan-review-evidence/1", "mineplan-review-evidence/2",
                    "mineplan-review-evidence/3")   # readable for a check's own review
REUSABLE_EVIDENCE = "mineplan-review-evidence/3"   # the only schema a job may reuse: provenance, and labels kept as drawn
RECHECK = "Run the check again to see pictures and evidence made with this job's drawing and configuration."


def _evidence_doc(folder):
    doc = _read_json(Path(folder) / EVIDENCE_FILE, None)
    if not isinstance(doc, dict) or doc.get("schema") not in EVIDENCE_SCHEMAS or not isinstance(doc.get("rows"), dict):
        return None
    return doc


def evidence_compatibility(doc, job_dir):
    """Why a check's evidence must not be shown for this job ([] = it may). Pictures, plate kinds, variants and the
    'Applies on' choices come from the check's own plates and classification, so correct handles are not enough: the
    check and the job must have the same drawing content (SHA-256), the same engine and evidence version, and the
    same configuration hash (the engine's config_hash over the rule library and saved decisions as content, the
    mapping as content and every processing setting). Missing provenance on either side refuses."""
    prov = doc.get("provenance") if isinstance(doc, dict) else None
    need = ("source_sha256", "config_sha256", "engine", "evidence_schema")
    if not isinstance(prov, dict) or not all(prov.get(k) for k in need):
        return ["the check does not record the configuration its evidence was made with (made by an earlier version)"]
    meta = _read_json(Path(job_dir) / "job.json", {}) or {}
    if not meta.get("source_sha256") or not meta.get("config_sha256") or not meta.get("engine"):
        return ["the job does not record its drawing, configuration or engine"]
    out = output_dir_of(job_dir)
    man = (_read_json(out / "run_manifest.json", {}) or {}) if out else {}
    reasons = []
    if prov["source_sha256"] != meta["source_sha256"]:
        reasons.append("the check is of another drawing (different SHA-256)")
    if prov["evidence_schema"] != REUSABLE_EVIDENCE:
        reasons.append(f"the evidence is of another version ({prov['evidence_schema']})")
    if prov["engine"] != meta["engine"]:
        reasons.append(f"the check was made by engine {prov['engine']}, the job by engine {meta['engine']}")
    if prov["config_sha256"] != meta["config_sha256"]:
        detail = []
        req, creq = meta.get("request") or {}, prov.get("request") or {}
        jrules = (req.get("rules") or {}).get("rules_sha256") or man.get("rules_sha256")
        if jrules and prov.get("rules_sha256") and jrules != prov["rules_sha256"]:
            crev, jrev = (creq.get("rules") or {}).get("store_revision"), (req.get("rules") or {}).get("store_revision")
            detail.append("the rule library or the saved decisions differ"
                          + (f" (decision store revision {crev} at the check, {jrev} for the job)"
                             if crev is not None and jrev is not None and crev != jrev else ""))
        if ("mapping_sha256" in req or "mapping_sha256" in creq) and req.get("mapping_sha256") != creq.get("mapping_sha256"):
            detail.append("the mapping differs")
        elif req and creq and bool(req.get("mapping")) != bool(creq.get("mapping")):
            detail.append("the mapping differs")
        jparams = man.get("params")
        if isinstance(jparams, dict) and isinstance(prov.get("params"), dict) and jparams != prov["params"]:
            keys = sorted(k for k in set(jparams) | set(prov["params"]) if jparams.get(k) != prov["params"].get(k))
            detail.append("processing settings differ (" + ", ".join(keys[:6]) + (" …" if len(keys) > 6 else "") + ")")
        reasons.append("the configuration differs: " + ("; ".join(detail) if detail else
                                                        "rule library, saved decisions, mapping or settings"))
    return reasons


def find_evidence(out_root, source_sha256, job_dir):
    """(check folder or None, note, refused): the newest completed check under <out_root>/preflight/ whose evidence
    fits this job (evidence_compatibility). When checks of the same drawing exist but none fits, nothing is reused:
    refused is True and the note says why (from the newest such check) and to run the check again."""
    root = Path(out_root) / "preflight"
    same = []
    if source_sha256 and root.is_dir():
        for d in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
            meta = _read_json(d / "PREFLIGHT.json", {}) or {}
            doc = _evidence_doc(d) if meta.get("status") == "completed" else None
            if doc and doc.get("source_sha256") == source_sha256:
                same.append((d, doc))
    if not same:
        return None, ("no check of this drawing in this output folder has review evidence; run the check (Checks) to "
                      "get examples and pictures"), False
    for d, doc in same:
        if not evidence_compatibility(doc, job_dir):
            return d, f"made by the check {d.name} of the same drawing and configuration", False
    d, doc = same[0]
    why = "; ".join(evidence_compatibility(doc, job_dir))
    return None, (f"pictures and evidence are withheld: the newest check of this drawing ({d.name}) does not fit this job — "
                  f"{why}. {RECHECK}"), True


def attach_evidence(review, folder, note):
    """Give each row its evidence (row["evidence"], pictures relative to row["evidence_dir"]). A check made before
    review evidence existed has none; the review says so instead of showing nothing."""
    from ibm_engine.review_evidence import sig_id
    doc = _evidence_doc(folder)
    if doc is None:
        review.evidence_note = ("this check has no review evidence (it was made by an earlier version, or with evidence "
                                "switched off); run the check again to get examples and pictures")
        return review
    if review.source_sha256 and doc.get("source_sha256") and doc["source_sha256"] != review.source_sha256:
        review.evidence_note = "the evidence found is of another drawing and is not used"
        return review
    for r in review.rows:
        ev = doc["rows"].get(sig_id(signature_of(r)))
        if ev is not None:
            r["evidence"], r["evidence_dir"] = ev, str(folder)
    review.evidence_dir, review.evidence_note = str(folder), note
    return review


def _load_rows(path):
    """Unknown signatures of a job or a check. Single-pass jobs and checks have new_signatures.json; batched jobs keep
    one per batch under batches/batchN/ (the top level only has new_signatures_summary.json, without handles or the
    drawing's SHA-256). Batch rows are merged by signature: counts added, plates and handles joined; previews keep
    their path relative to the output folder."""
    job = job_dir_of(path)
    out = output_dir_of(job) if job else None
    out = Path(out or path)
    top = out / "new_signatures.json"
    if top.is_file():
        rows = _read_json(top, [])
        return Review(str(job) if job else None, str(out), rows, next((r.get("source_sha256") for r in rows), None),
                      "single-pass", [str(top)])
    files = sorted((out / "batches").glob("batch*/new_signatures.json"), key=lambda p: (len(p.parent.name), p.parent.name))
    if not files:
        if (out / "new_signatures_summary.json").is_file():
            raise ValueError("This output has only a signature summary (no per-batch lists), so its signatures cannot be "
                             "reviewed here. Convert the drawing again to get a reviewable list.")
        raise FileNotFoundError(f"No list of unknown signatures in {out}.")
    merged, order = {}, []
    for f in files:
        for r in _read_json(f, []):
            k = signature_of(r)
            if k not in merged:
                row = copy.deepcopy(r)
                row["plates"] = {p: list(h) for p, h in (r.get("plates") or {}).items()}
                if r.get("preview"):
                    row["preview"] = str(Path("batches") / f.parent.name / r["preview"]).replace("\\", "/")
                row["batches"] = [f.parent.name]
                merged[k] = row
                order.append(k)
                continue
            row = merged[k]
            row["count"] = int(row.get("count") or 0) + int(r.get("count") or 0)
            for p, hs in (r.get("plates") or {}).items():
                have = row["plates"].setdefault(p, [])
                have.extend(h for h in hs if h not in have)
            if not row.get("preview") and r.get("preview"):
                row["preview"] = str(Path("batches") / f.parent.name / r["preview"]).replace("\\", "/")
            row["batches"].append(f.parent.name)
            if row.get("source_sha256") != r.get("source_sha256"):
                row["source_sha256"] = None              # never guess which drawing a decision belongs to
    rows = sorted((merged[k] for k in order), key=lambda r: (-int(r.get("count") or 0), str(signature_of(r))))
    return Review(str(job) if job else None, str(out), rows, next((r.get("source_sha256") for r in rows), None),
                  "batched", [str(f) for f in files])


def unresolved_items(output_dir):
    """Map items no rule or index could classify, counted per plate (the sum of the signature rows), or None when the
    output has no signature list."""
    out = Path(output_dir)
    top = out / "new_signatures.json"
    if top.is_file():
        return sum(int(r.get("count") or 0) for r in _read_json(top, []))
    summary = out / "new_signatures_summary.json"
    if summary.is_file():
        return sum(int(r.get("count") or 0) for r in _read_json(summary, []))
    return None


# ---------------------------------------------------------------------------------------------- save decisions
@dataclass
class SaveSummary:
    saved: list = field(default_factory=list)       # rows that became new decisions
    unchanged: list = field(default_factory=list)   # rows already decided the same way
    skipped: list = field(default_factory=list)     # (row, why) left unresolved on purpose
    rejected: list = field(default_factory=list)    # (row, why) refused (conflict, unknown category, no drawing hash)
    store_path: str = ""
    revision_before: int = 0
    revision_after: int = 0
    migrated: int = 0                               # decisions copied from the base library when the store was created
    written: bool = False

    @property
    def objects_saved(self):
        return sum(int(r.get("count") or 0) for r in self.saved)

    def lines(self):
        def name(r):
            return f'{r.get("type")} on layer {r.get("layer")} (colour {r.get("aci")}, {r.get("count")} item(s))'
        L = []
        if self.saved:
            L.append(f"Saved {len(self.saved)} decision(s) covering {self.objects_saved} item(s) "
                     f"(decision store revision {self.revision_before} → {self.revision_after}).")
        else:
            L.append("No decision was saved.")
        if self.unchanged:
            L.append(f"Unchanged: {len(self.unchanged)} row(s) were already decided the same way.")
        if self.skipped:
            L.append(f"Skipped: {len(self.skipped)} row(s) — no category chosen; they stay unresolved.")
        if self.rejected:
            L.append(f"Rejected: {len(self.rejected)} row(s):")
            L += [f"  • {name(r)}: {why}" for r, why in self.rejected[:12]]
            if len(self.rejected) > 12:
                L.append(f"  … and {len(self.rejected) - 12} more.")
        if not self.saved:
            if self.skipped and not (self.unchanged or self.rejected):
                L.append("Selecting rows does not decide them. Choose a category for the rows you are sure about, "
                         "press Assign to selected, then save.")
            elif self.unchanged and not (self.skipped or self.rejected):
                L.append("Nothing new to save: the export already uses these decisions if it was converted after they were saved.")
        if self.migrated:
            L.append(f"{self.migrated} decision(s) already stored inside the rule library were copied into your decision store, "
                     "so an app update cannot lose them. The rule library file itself was not changed.")
        if self.written:
            L.append(f"Decision store: {self.store_path}")
            L.append("The existing export does not change until it is rebuilt.")
        return L


def save_decisions(base_path, rows, by, date=None):
    """Save every row whose 'feature' is filled in as a decision in the user's decision store for the base library's
    template. Every row is checked before anything is written; a conflicting or invalid row is reported and the
    others are still saved. Rows without a category are skipped (never guessed). The base library is only read."""
    from ibm_engine import rulebook
    base_path = Path(base_path or default_base_rules())
    base = json.loads(base_path.read_text(encoding="utf-8"))
    rules, _src = effective_rules(base_path)
    store = decisions_path(base)
    doc = load_decision_store(store)
    summary = SaveSummary(store_path=str(store), revision_before=int((doc or {}).get("revision", 0)))
    chosen = [r for r in rows if (r.get("feature") or "").strip()]
    if chosen and not (by or "").strip():
        raise ValueError("Write your name in 'Decided by' — every decision keeps who decided and when.")
    scratch = copy.deepcopy(rules)
    before = len(scratch.get("decisions", []))
    for r in rows:
        feature = (r.get("feature") or "").strip()
        if not feature:
            summary.skipped.append((r, "no category chosen"))
            continue
        try:
            added = rulebook.add_decision(scratch, r, feature, by, date=date, scope=r.get("scope") or "drawing",
                                          source_sha256=r.get("source_sha256"), plate_kinds=r.get("plate_kinds"))
        except ValueError as exc:
            summary.rejected.append((r, str(exc)))
            continue
        (summary.saved if added else summary.unchanged).append(r)
    new = scratch.get("decisions", [])[before:]
    if not new:
        summary.revision_after = summary.revision_before
        return summary
    if doc is None:
        migrated = [copy.deepcopy(d) for d in base.get("decisions", [])]
        doc = {"schema": DECISIONS_SCHEMA, "template": base.get("template", "default"), "revision": 0, "decisions": migrated,
               "history": [], "migrated_from": ({"path": str(base_path), "sha256": file_sha256(base_path),
                                                 "decisions": len(migrated), "date": _dt.date.today().isoformat()}
                                                if migrated else None)}
        summary.migrated = len(migrated)
    doc["decisions"].extend(new)
    doc["revision"] = int(doc.get("revision", 0)) + 1
    doc.setdefault("history", []).append({"revision": doc["revision"], "date": date or _dt.date.today().isoformat(),
                                          "by": by.strip(), "added": len(new), "base_library": str(base_path)})
    _atomic_json(store, doc)
    summary.revision_after, summary.written = doc["revision"], True
    return summary


def describe_assignment(rows):
    """What assigning one category to these rows covers, for the confirmation of a multi-row assignment."""
    objects = sum(int(r.get("count") or 0) for r in rows)
    plates = sorted({p for r in rows for p in (r.get("plates") or {})})
    kinds = sorted({f'{r.get("type")} / {r.get("layer")} / colour {r.get("aci")}' for r in rows})
    head = f"{len(rows)} signature row(s), {objects} item(s) on plate(s) {', '.join(plates) or '—'}"
    shown = kinds[:10] + ([f"… and {len(kinds) - 10} more kinds"] if len(kinds) > 10 else [])
    return head, shown


# ---------------------------------------------------------------------------------------------- run requests
@dataclass(frozen=True)
class RunRequest:
    """What a conversion is started with. Stored in job.json, so the job can be rebuilt with the same input and
    settings after its review decisions are saved."""
    source: str                 # the drawing the user chose (DXF, or DWG converted by the installed backend)
    out_root: str
    rules_base: str             # base rule library (only read); the user's decisions for its template are added
    mapping: str | None = None
    params: dict = field(default_factory=dict)
    overlays: bool = True
    dwg_converter: str = ""
    decisions_store: str | None = None   # None: the user's store for the library's template; else that store file

    def engine_params(self):
        from ibm_engine.params import DEFAULT, Params
        known = {f.name for f in dataclasses.fields(Params)}
        return dataclasses.replace(DEFAULT, **{k: v for k, v in (self.params or {}).items() if k in known})

    def record(self, sources=None, mapping_sha256=None):
        rec = {"schema": REQUEST_SCHEMA, "source": self.source, "out_root": self.out_root, "rules_base": self.rules_base,
               "mapping": self.mapping, "params": dict(self.params), "overlays": bool(self.overlays),
               "dwg_converter": self.dwg_converter}
        if self.decisions_store:
            rec["decisions_store"] = self.decisions_store
        if sources is not None:
            rec["rules"] = sources.record()
        if mapping_sha256:
            rec["mapping_sha256"] = mapping_sha256
        try:                                            # a cheap change check for the drawing (no hashing on the UI thread)
            st = Path(self.source).stat()
            rec["source_size"], rec["source_mtime_ns"] = st.st_size, st.st_mtime_ns
        except OSError:
            pass
        return rec

    @classmethod
    def from_record(cls, rec):
        if not rec or rec.get("schema") != REQUEST_SCHEMA:
            raise ValueError("This job was not started with a recorded request (older version).")
        return cls(source=rec["source"], out_root=rec["out_root"], rules_base=rec["rules_base"], mapping=rec.get("mapping"),
                   params=dict(rec.get("params") or {}), overlays=bool(rec.get("overlays", True)),
                   dwg_converter=rec.get("dwg_converter") or "", decisions_store=rec.get("decisions_store"))


def prepare_run(request):
    """(rules dict, mapping dict, params, record) for pipeline.run / preflight: the effective rules and the request
    record that job.json keeps."""
    from ibm_engine.pipeline import load_mapping
    rules, sources = effective_rules(request.rules_base, store=request.decisions_store,
                                     require_store=bool(request.decisions_store))
    mapping = load_mapping(request.mapping) if request.mapping else None
    msha = file_sha256(request.mapping) if request.mapping else None
    return rules, mapping, request.engine_params(), request.record(sources, msha)


def request_of_job(job_dir):
    meta = _read_json(Path(job_dir) / "job.json", {}) or {}
    return RunRequest.from_record(meta.get("request"))


# ---------------------------------------------------------------------------------------------- state of a job
def job_summary(job_dir):
    """Structured facts about one job, from its own records (job.json, run_manifest.json, signature lists)."""
    job_dir = Path(job_dir)
    meta = _read_json(job_dir / "job.json", {}) or {}
    out = output_dir_of(job_dir)
    man = _read_json(out / "run_manifest.json", {}) if out else {}
    man = man or {}
    req = meta.get("request") or {}
    return {
        "job_id": meta.get("job_id") or job_dir.name, "job_dir": str(job_dir), "status": meta.get("status"),
        "finished": meta.get("finished"), "source": req.get("source") or meta.get("source"),
        "source_sha256": meta.get("source_sha256"), "config_sha256": meta.get("config_sha256"),
        "engine": meta.get("engine"), "mode": meta.get("mode"), "verdict": meta.get("verdict"),
        "output_dir": str(out) if out else None, "published": meta.get("status") == "succeeded",
        "unresolved_items": unresolved_items(out) if out else None,
        "rules_decisions": (req.get("rules") or {}).get("decisions", man.get("rules_decisions")),
        "rules_sha256": (req.get("rules") or {}).get("rules_sha256", man.get("rules_sha256")),
        "params": man.get("params"), "request": req or None,
        "statuses": meta.get("statuses"),
    }


def job_staleness(job_dir, request=None, hash_source=True):
    """Why a job's result no longer matches what a conversion would use now: [] when it is current.
    Compares the job's recorded drawing and configuration hashes with the drawing, rule library, saved decisions,
    mapping and parameters a rebuild would use (the engine's own config_hash). hash_source=False (the window) only
    compares the drawing's size and modification time with those recorded when the job started."""
    from ibm_engine.pipeline import config_hash
    meta = _read_json(Path(job_dir) / "job.json", {}) or {}
    try:
        request = request or request_of_job(job_dir)
    except ValueError:
        return []                                       # nothing recorded to compare with: not claimed either way
    reasons = []
    try:
        rules, mapping, params, rec = prepare_run(request)
    except (OSError, ValueError) as exc:
        return [f"the rule library or mapping can no longer be read ({exc})"]
    old = (meta.get("request") or {}).get("rules") or {}
    if config_hash(rules, mapping, params) != meta.get("config_sha256"):
        new = rec.get("rules") or {}
        if old.get("store_revision") != new.get("store_revision") or old.get("rules_sha256") != new.get("rules_sha256"):
            if old.get("base_sha256") and old.get("base_sha256") != new.get("base_sha256"):
                reasons.append("the rule library file changed")
            if old.get("store_revision") != new.get("store_revision"):
                reasons.append(f"review decisions were saved (decision store revision {old.get('store_revision', 0)} → "
                               f"{new.get('store_revision', 0)})")
        if (meta.get("request") or {}).get("mapping_sha256") != rec.get("mapping_sha256"):
            reasons.append("the mapping file changed")
        if not reasons:
            reasons.append("the engine or its settings changed")
    req = meta.get("request") or {}
    try:
        src = Path(request.source)
        if not src.is_file():
            reasons.append("the drawing can no longer be found")
        elif not hash_source:
            st = src.stat()
            if "source_size" in req and (st.st_size, st.st_mtime_ns) != (req["source_size"], req.get("source_mtime_ns")):
                reasons.append("the drawing file was modified after this job started")
        elif meta.get("source_sha256") and src.suffix.lower() == ".dxf" and file_sha256(src) != meta["source_sha256"]:
            reasons.append("the drawing file changed")
    except OSError:
        reasons.append("the drawing can no longer be read")
    return reasons


def compare_jobs(before, after):
    """Unresolved items before → after, only when the two jobs differ in their rules alone (same drawing, engine,
    parameters and mapping). Returns {"comparable", "why_not", ...counts}."""
    why = []
    if before.get("source_sha256") != after.get("source_sha256"):
        why.append("different drawing")
    if before.get("engine") != after.get("engine"):
        why.append("different engine version")
    if before.get("params") != after.get("params"):
        why.append("different processing settings")
    rb, ra = before.get("request") or {}, after.get("request") or {}
    if rb.get("mapping_sha256") != ra.get("mapping_sha256"):
        why.append("different mapping file")
    if before.get("unresolved_items") is None or after.get("unresolved_items") is None:
        why.append("an unresolved-item count is missing")
    return {"comparable": not why, "why_not": why,
            "unresolved_before": before.get("unresolved_items"), "unresolved_after": after.get("unresolved_items"),
            "decisions_before": before.get("rules_decisions"), "decisions_after": after.get("rules_decisions")}


# ---------------------------------------------------------------------------------------------- results overview
def deliverables(output_dir):
    """KMZ and shapefile ZIP files of an output folder (relative path, bytes), combined KMZ first."""
    out = Path(output_dir)
    files = [p for p in out.rglob("*") if p.is_file() and p.suffix.lower() in (".kmz", ".zip") and "batches" not in p.parts]
    files.sort(key=lambda p: (0 if "COMBINED" in p.name.upper() else 1 if p.suffix.lower() == ".kmz" else 2, str(p)))
    return [(str(p.relative_to(out)).replace("\\", "/"), p.stat().st_size) for p in files]


def google_earth_file(output_dir):
    """The KMZ to open first: the combined all-year KMZ when there is one, else the first plate KMZ."""
    kmz = [rel for rel, _ in deliverables(output_dir) if rel.lower().endswith(".kmz")]
    return Path(output_dir) / kmz[0] if kmz else None


def result_overview(job_dir):
    """The Results page's fields, each a separate answer: what was produced, what stays unresolved, what the engine
    checked, and what is NOT established (independent accuracy, professional review, submission suitability).
    Never one score; coverage is not presented as correctness."""
    s = job_summary(job_dir)
    out = Path(s["output_dir"]) if s["output_dir"] else None
    man = (_read_json(out / "run_manifest.json", {}) or {}) if out else {}
    st = s.get("statuses") or man.get("statuses") or {}
    files, checks = st.get("files") or {}, st.get("checks") or {}
    review, submission = st.get("review") or {}, st.get("submission") or {}
    req = s.get("request") or {}
    rules = req.get("rules") or {}
    F = []
    src = s.get("source") or "—"
    F.append(("Drawing", f"{Path(src).name} (SHA-256 {str(s.get('source_sha256') or '')[:12]}…)"))
    F.append(("Engine", f"IBM mining-plan engine {s.get('engine') or '—'} (experimental), {s.get('mode') or '—'}"))
    if rules:
        F.append(("Rules", f"{Path(rules.get('base_path') or '').name or '—'}: the run received {rules.get('decisions', '—')} "
                           f"decision(s), {rules.get('user_decisions_applied', 0)} from your decision store "
                           f"(revision {rules.get('store_revision', 0)})"))
    else:
        F.append(("Rules", f"{s.get('rules_decisions', '—')} decision(s) (rule source not recorded by this older job)"))
    F.append(("Job", f"{s['job_id']}, finished {s.get('finished') or '—'}"))
    F.append(("Output folder", str(out) if out else "—"))
    if files:
        done = f"{files.get('plates_exported', '—')} of {files.get('plates_requested', '—')} plate(s) exported"
        if files.get("complete"):
            F.append(("Output completeness", f"Complete: {done}."))
        else:
            gaps = [f"{k}: {v}" for k, v in (files.get("not_exported") or {}).items()] + list(files.get("omitted") or [])
            F.append(("Output completeness", f"INCOMPLETE: {done}. " + "; ".join(gaps)[:600]))
        years = files.get("year_shapefiles") or {}
        if years:
            from ibm_engine.report import YEAR_STATUS_LABEL
            F.append(("Year shapefiles", "; ".join(f"{n}: {YEAR_STATUS_LABEL.get(y.get('status'), y.get('status'))}"
                                                   + (" (review)" if y.get("review") else "") for n, y in sorted(years.items()))))
    n = s.get("unresolved_items")
    F.append(("Unresolved items", "not listed by this job" if n is None else
              f"{n} map item(s) kept unresolved, not guessed — review them" if n else "none: every map item matched the "
              "index, a rule or a saved decision"))
    F.append(("Classification coverage", "Not computed by this engine. Unresolved items are counted instead; an assigned "
                                         "category is not a check that it is right."))
    reds = man.get("red_reasons") or []
    F.append(("Drawing / geometry issues", f"Verdict {s.get('verdict') or '—'}; "
              + (f"{len(reds)} kind(s) of 🔴 item: " + "; ".join(reds)[:500] if reds else "no 🔴 item")
              + ". Details in QA_REPORT.md and DWG_CORRECTIONS.md."))
    failed = checks.get("failed") or []
    F.append(("Internal checks", "All passed (source ledger, conservation, round trip, projection, area, written KMZ, "
                                 "coordinate controls)" if checks.get("passed") else "FAILED: " + ", ".join(failed)))
    coord = "coordinate controls" not in failed and "lease boundary not established" not in failed
    F.append(("Coordinate evidence", ("The coordinate-control check passed: the placed lease agrees with the coordinates "
                                      "the drawing (or the mapping file) supplies. That is agreement with the drawing, not "
                                      "survey accuracy.") if coord and checks
              else "The coordinate-control check did not pass; see QA_REPORT.md." if checks else "—"))
    F.append(("Independent accuracy", "Not measured: no independent survey checkpoints or signed reference labels."))
    F.append(("Professional review", f"Required — {review.get('items', '—')} item(s) flagged. "
                                     f"{review.get('why') or 'The engine checks internal consistency only.'}"))
    F.append(("Submission suitability", submission.get("note") or "Not assessed."))
    return F


# ---------------------------------------------------------------------------------------------- evidence for a row
def evidence_pictures(row):
    """[(caption, path or None, note)] of a row: plate overviews first, then the examples."""
    ev = row.get("evidence") or {}
    base = Path(row.get("evidence_dir") or ".")
    out = []
    for o in ev.get("overviews") or []:
        out.append((f"Plate {o['plate']} ({o['kind']}): where the {o.get('objects', '')} object(s) of this style are",
                    base / o["picture"] if o.get("picture") else None, o.get("picture_note")))
    for e in ev.get("examples") or []:
        out.append((f"Example {e['letter']}: plate {e['plate']} ({e['kind']}), handle {e['handle']}",
                    base / e["picture"] if e.get("picture") else None, e.get("picture_note")))
    return out


def _span(r, unit):
    if not r:
        return None
    lo, hi = r
    return f"{lo:g} {unit}" if lo == hi else f"{lo:g}–{hi:g} {unit}"


def evidence_status(row):
    """Short status of a row's evidence for the table: mixed / examples / facts only / none."""
    ev = row.get("evidence")
    if not ev:
        return "none"
    if ev.get("ambiguity"):
        return "⚠ mixed"
    return "examples" if any(e.get("picture") for e in ev.get("examples") or []) else "facts only"


def row_plate_kinds(row):
    return list((row.get("evidence") or {}).get("plate_kinds") or [])


def describe_evidence(row, note=""):
    """Plain-text evidence of one row: one object or many, variants, ambiguity, index entries, examples, handles, and
    what to do when there is no evidence. Never suggests a category."""
    ev = row.get("evidence")
    plates = row.get("plates") or {}
    n = int(row.get("count") or 0)
    style = (f'{row.get("type")}, layer {row.get("layer")}, colour {row.get("aci")}, {row.get("lt_class")}'
             + (f', pattern {row["pattern"]}' if row.get("pattern") else "") + (f', block {row["block"]}' if row.get("block") else ""))
    per_plate = ", ".join(f"{p}: {len(h)}" for p, h in plates.items())
    L = []
    if n == 1:
        L.append(f"This row is ONE object ({style}) on plate {next(iter(plates), '—')}.")
    else:
        L.append(f"This row is {n} objects of one style ({style}) on {len(plates)} plate(s) ({per_plate}).")
        L.append(f"Assigning a category applies it to all {n} objects of this style in its scope. The same style does not "
                 "always mean the same thing: look at the examples first.")
    if ev:
        for a in ev.get("ambiguity") or []:
            L.append(f"⚠ Possible ambiguity: {a}. One category may be wrong for some of them: limit the decision with "
                     "'Applies on', or leave the row unresolved and ask the drafter to separate them (layer or colour).")
        if ev.get("scope_note"):
            L.append(f"Plate kinds: {ev['scope_note']} ('Applies on').")
        L.append("Variants:")
        for v in ev.get("variants") or []:
            size = ", ".join(x for x in (_span(v.get("length_m"), "m"), _span(v.get("area_m2"), "m²")) if x)
            meanings = "; ".join(v.get("index_meanings") or []) or "none"
            L.append(f"  • {v['objects']} × {v['shape']} on {v['plate_kind']} plate(s) {', '.join(map(str, v['plates']))}"
                     + (f" — {size}" if size else "") + f"; index meanings that fit: {meanings}")
        same_c, same_l = ev.get("index_same_colour") or [], ev.get("index_same_linetype") or []
        L.append("Index entries on these plates with the same colour: " + ("; ".join(same_c) if same_c else "none")
                 + ". With the same type and line type: " + ("; ".join(same_l) if same_l else "none")
                 + ". (Listed for comparison; not a suggestion.)")
        if ev.get("examples"):
            L.append("Examples:")
            for e in ev["examples"]:
                size = ", ".join(x for x in ((f"{e['length_m']:g} m" if e.get("length_m") is not None else ""),
                                             (f"{e['area_m2']:g} m²" if e.get("area_m2") is not None else "")) if x)
                texts = ", ".join(f'"{t["text"]}"' for t in e.get("nearby_texts") or []) or "none"
                L.append(f"  {e['letter']}  plate {e['plate']} ({e['kind']}), handle {e['handle']}: {e['shape']}"
                         + (f", {size}" if size else "") + f". Unresolved because: {e.get('reason') or '—'}."
                         + (f" Index meanings that fit: {'; '.join(e['index_meanings'])}." if e.get("index_meanings") else "")
                         + f" Texts nearby: {texts}." + (f" ({e['picture_note']})" if e.get("picture_note") else ""))
        if ev.get("pictures_note"):
            L.append(f"Pictures: {ev['pictures_note']}.")
    else:
        L.append("No examples or pictures for this row" + (f": {note}" if note else "") + ".")
        L.append("Instead: the handles below identify the objects in the drawing; an export with overlay pictures on "
                 "draws each plate with them in red; DWG_CORRECTIONS.md lists them for the drafter.")
    L.append("Leave unresolved keeps these objects in the export, listed as unresolved; nothing is guessed.")
    L.append("Handles: " + "; ".join(f"plate {p}: {', '.join(h[:10])}{' …' if len(h) > 10 else ''}"
                                    for p, h in plates.items()))
    if ev and note:
        L.append(f"Evidence: {note}.")
    return L
