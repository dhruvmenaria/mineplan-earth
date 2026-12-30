"""One survey folder -> plan drawings and Google Earth files, with the separate program "MinePlan Generator".

That program is not part of this one and none of its code is here. It lies in a folder of its own with its own Python; it is
started as a process (survey/folderplan_run.py), told what to do in a small file, and answers line by line. What this program
adds is what the other cannot know: the pits, dumps, roads and buildings a person drew on the photo and accepted. Without
them it guesses the pits and dumps from the heights alone. Where a Google Earth file it made lacks the 7.5 m barrier, that line is worked out from the
lease line in the same file and added here (survey/barrier.py).

Nothing here is read from the photo by itself, and no figure is invented: what the folder does not give is named."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from survey.raster import SurveyError

ENV = "MINEPLAN_GENERATOR"
RUNNER = Path(__file__).with_name("folderplan_run.py")
OUTPUT = "MinePlan Output"                       # the other program keeps its results and the typed values here
PIT, DUMP = "EXIST. PIT", "EXIST. DUMP"
SETUP = ("The plan maker (MinePlan Generator) was not found on this PC. Press 'Where is the plan maker…' and choose its folder: the one that holds "
         "app.py and the folder core. It needs its own Python environment in a folder .venv; its README says how to make it.")


# ------------------------------------------------------------------------------------------------ where the other program is
def _settings():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "MinePlan Earth" / "plan_maker.json"


def _python_of(folder):
    exe = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
    return next((p for p in (folder / ".venv" / exe, folder / "venv" / exe, folder.parent / "venv" / exe) if p.is_file()), None)


def is_engine(folder):
    return (Path(folder) / "core" / "plan_set.py").is_file()


def engine():
    """(folder, its Python) of the plan maker; SurveyError with what to do when there is none."""
    found = []
    if os.environ.get(ENV):
        found.append(Path(os.environ[ENV]))
    try:
        found.append(Path(json.loads(_settings().read_text(encoding="utf-8"))["folder"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    here = Path(__file__).resolve().parents[1]
    found += [here / "local_data" / "mineplan-generator", here.parent / "mineplan-generator"]
    folder = next((p for p in found if is_engine(p)), None)
    if folder is None:
        raise SurveyError(SETUP)
    py = _python_of(folder)
    if py is None:
        raise SurveyError(f"The plan maker is in {folder}, but it has no Python environment (.venv) there. Its README says how to make it.")
    return folder, py


def remember(folder):
    """Keep the plan maker's folder for the next start. Returns what engine() then finds."""
    folder = Path(folder)
    if not is_engine(folder):
        raise SurveyError(f"{folder} is not the plan maker's folder: it holds no core/plan_set.py.")
    p = _settings()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"folder": str(folder.resolve())}), encoding="utf-8")
    return engine()


# ------------------------------------------------------------------------------------------------ what was drawn on the photo
_PLANNED = re.compile(r"\b(limit|lease|boundary|ultimate|prop|proposed|plan|planned|barrier|unchanged|section|final|year)\b", re.I)
_STRUCTURES = (("CRUSHER", r"crush"), ("OFFICE", r"office"), ("WEIGH BRIDGE", r"weigh|way ?bridge"), ("LABOUR SHED", r"labou?r"), ("SHED", r"shed|store"),
               ("HOUSE", r"house|hut|home"), ("TEMPLE", r"temple|mandir"), ("SCHOOL", r"school"), ("ROOM", r"room|cabin"))
# by the words of the name: (row, what the shape must be, the words)
_NAMED = ((DUMP, ("polygon",), r"\b(dump|dumps|ob|overburden|waste|reject)\b"), (PIT, ("polygon",), r"\b(pit|pits|quarry)\b"),
          ("EXIST. ROAD", ("line", "polygon"), r"\b(road|rasta|track|highway|haul)\b"),
          ("EXIST. ELECTRIC LINE", ("line",), r"\b(electric|power|ht|lt)\b"), ("EXIST. WALL", ("line",), r"\b(wall|fence|fencing)\b"),
          ("EXIST. NALA", ("line", "polygon"), r"\b(nala|nallah|drain|canal|stream|river)\b"), ("EXIST. WELL", ("polygon",), r"\bwell\b"))
_BY_CATEGORY = {"road / track": ("EXIST. ROAD", ("line", "polygon")), "disturbed / excavated ground": (PIT, ("polygon",)),
                "stockpile (candidate)": ("EXIST. MINERAL STACK", ("polygon",)), "vegetation": ("EXIST. TREES", ("polygon",))}


def row_of(name, category, kind):
    """The row of the plan's INDEX that a drawn shape belongs to, or '' when it is nothing that stands on the ground today."""
    if _PLANNED.search(name or ""):
        return ""
    for row, kinds, words in _NAMED:
        if re.search(words, name or "", re.I):
            return row if kind in kinds else ""
    if category == "structure":
        return "EXIST. " + next((w for w, rx in _STRUCTURES if re.search(rx, name or "", re.I)), "BUILDING") if kind == "polygon" else ""
    if category == "water (candidate)":
        return "EXIST. POND" if kind == "polygon" else "EXIST. NALA" if kind == "line" else ""
    row, kinds = _BY_CATEGORY.get(category, ("", ()))
    return row if kind in kinds else ""


def drawn(ss, road_width=None):
    """(shapes for the plan maker, [names left out]) from the accepted shapes of the open image. A road drawn as a line needs a width: its own from
    Distance checks, else road_width."""
    from survey.setbacks import LEASE
    if ss is None or not ss.active:
        return [], []
    g = ss.georef()
    if g is None:
        return [], [f.name or f.kind for f in ss.project.features() if f.status == "accepted"]
    kinds, out, left = ss.setback_state()["kinds"], [], []
    for f in ss.project.features():
        if f.status != "accepted":
            continue
        said = kinds.get(f.uid) or {}
        row = "" if said.get("kind") == LEASE else row_of(f.name, f.category, f.kind)
        if not row:
            if not f.origin.startswith("pillars:"):           # the lease line and the pillars come from the folder itself
                left.append(f.name or f.kind)
            continue
        ll = g.to_lonlat(f.geometry())
        width = (said.get("width_m") or road_width) if row == "EXIST. ROAD" and f.kind == "line" else None
        rings = [list(map(list, ll.coords))] if f.kind == "line" else [list(map(list, r.coords)) for r in (ll.exterior, *ll.interiors)]
        out.append({"row": row, "name": f.name, "kind": "line" if f.kind == "line" else "area", "lonlat": rings[0], "holes": rings[1:], "width_m": width})
    return out, left


# ------------------------------------------------------------------------------------------------ the figures typed for the folder
LEASE_FIELDS = (("ml_no", "M.L. No."), ("lessee", "Lessee"), ("mineral", "Mineral"), ("mineral_class", "Mineral class"), ("village", "Village"),
                ("district", "District"), ("area_ha", "Lease area (ha)"), ("ec_tpa", "EC limit (t a year)"))
DESIGN_FIELDS = (("bench_h", "Bench height (m)"), ("bench_w", "Bench width (m)"), ("density", "Density (t/m³)"), ("dump_near", "Dump near pillar"))
YEAR_FIELDS = (("mineral_t", "Mineral (t)"), ("reject_t", "Reject (t)"), ("ob_t", "Overburden (t)"))
NUMBERS = {"area_ha", "ec_tpa", "bench_h", "bench_w", "density", "mineral_t", "reject_t", "ob_t"}


def _values_file(folder):
    return Path(folder) / OUTPUT / "scheme_values.json"


def typed_values(folder):
    try:
        d = json.loads(_values_file(folder).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _value(key, text, label):
    text = str(text or "").strip()
    if key not in NUMBERS or not text:
        return text
    try:
        v = float(text.replace(",", ""))
    except ValueError:
        v = -1.0
    if not 0 <= v < 1e12 or (v == 0 and key not in ("reject_t", "ob_t")):
        raise SurveyError(f"{label}: {text!r} is not a number that can be used here.")
    return f"{v:.10g}"


def save_values(folder, lease, design, years):
    """Put the typed figures with those the plan maker already keeps for this folder. Give only the fields that were changed, and years=None when no year
    was: an emptied field is taken out, everything else stays, also what was typed in the plan maker's own window meanwhile."""
    d = typed_values(folder)
    for part, fields, new in (("lease", LEASE_FIELDS, lease), ("design", DESIGN_FIELDS, design)):
        old = dict(d.get(part) or {})
        for k, label in fields:
            if k not in new:
                continue
            v = _value(k, new[k], label)
            old.pop(k, None)
            if v:
                old[k] = v
        d[part] = old
    rows, was = [], list(d.get("years") or [])
    for i, y in enumerate(years or ()):
        new = {k: _value(k, y.get(k), f"Year {i + 1}, {label}") for k, label in YEAR_FIELDS}
        if not new["mineral_t"]:
            if new["reject_t"] or new["ob_t"]:
                raise SurveyError(f"Year {i + 1}: type the mineral too, not only the waste.")
            continue
        if len(rows) < i:
            raise SurveyError(f"Year {i + 1} has figures but the year before it has none.")
        old = {k: v for k, v in (was[i] if i < len(was) and isinstance(was[i], dict) else {}).items() if k not in ("rom_t", *new)}
        rows.append({**old, "rom_t": f"{float(new['mineral_t']) + float(new['reject_t'] or 0):.10g}", **{k: v or "0" for k, v in new.items()}})
    if years is not None:
        d["years"] = rows + was[len(years):] if len(rows) == len(years) else rows
    p = _values_file(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return d


# ------------------------------------------------------------------------------------------------ running it
def _clean_env():
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    return dict(env, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")


def open_window():
    """Start the plan maker's own window: geology, financial rates and other papers are typed there."""
    folder, py = engine()
    if not (folder / "app.py").is_file():
        raise SurveyError(f"The plan maker in {folder} has no app.py to start.")
    return subprocess.Popen([str(py), "app.py"], cwd=str(folder), env=_clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def run(job, token=None, progress=None, log=None):
    """Give the plan maker one job ({'do': 'check' | 'make', 'folder': …}) and return its answer. Cancel stops the process."""
    folder, py = engine()
    quiet = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
    # -P: the folder of the starter is not searched for modules, so none of this program's files can stand in for the other's
    proc = subprocess.Popen([str(py), "-P", str(RUNNER), str(folder)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=str(folder), env=_clean_env(), text=True, encoding="utf-8", errors="replace", **quiet)
    lines, said = queue.Queue(), []

    def read(stream, put):
        for q in stream:
            put(q)
        put(None)
    readers = [threading.Thread(target=read, args=a, daemon=True)
               for a in ((proc.stdout, lines.put), (proc.stderr, lambda q: said.append(q) if q else None))]
    for t in readers:
        t.start()
    answer = None
    try:
        try:
            proc.stdin.write(json.dumps(job))
            proc.stdin.close()
        except OSError:
            pass                                            # it ended at once: the reason is in what it said
        while True:
            if token is not None:
                token.check()
            try:
                q = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if q is None:
                break
            try:
                m = json.loads(q)
            except ValueError:
                continue
            if "p" in m and progress:
                progress(min(max(float(m["p"]), 0.0), 1.0), str(m.get("t", "")))
            elif "done" in m or "error" in m:
                answer = m
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
        for t in readers:                                   # .venv's python.exe starts the real one: its last word is out when both have ended
            t.join(10)
    if log and said:
        log("Plan maker: " + "".join(said)[-4000:])
    if answer is None:
        last = next((q.strip() for q in reversed(said) if q.strip()), "it ended without a word")
        raise SurveyError(f"The plan maker stopped before it was done: {last[:300]}")
    if "error" in answer:
        raise SurveyError(str(answer["error"]))
    return answer["done"]


def check(folder, token=None, progress=None, log=None):
    """What the folder gives and what is missing: {'needs', 'ortho', 'dtm', 'drawing', 'notes', 'pillars', 'version'}."""
    if not Path(folder).is_dir():
        raise SurveyError(f"Folder not found: {folder}")
    return run({"do": "check", "folder": str(folder)}, token, progress, log)


def make(folder, shapes=(), use_drawn=True, token=None, progress=None, log=None):
    """Plans, Google Earth files and the summary of one folder, in a new folder below '<folder>/MinePlan Output'. When it is cancelled or fails, that new
    folder is taken away again; the files of the survey are never changed. Each plan of the answer says under 'barrier' whether its 7.5 m barrier was
    'drawn', 'added' here, or '' (neither)."""
    name = time.strftime("%Y-%m-%d_%H%M%S")
    base = next(p for p in (Path(folder) / OUTPUT / (name + (f"_{i}" if i else "")) for i in range(1000)) if not p.exists())
    base.mkdir(parents=True)
    try:
        res = run({"do": "make", "folder": str(folder), "out": str(base), "shapes": list(shapes), "use_drawn": bool(use_drawn)}, token, progress, log)
        _barriers(res, base, token)
        return res
    except BaseException:
        shutil.rmtree(base, ignore_errors=True)
        raise


def _barriers(res, base, token):
    """Put the 7.5 m barrier into the new Google Earth files that lack it, also those with several plans, and say so in the answer."""
    from survey import barrier as B
    rows = B.add_to_files(sorted((base / "KML").glob("*.kml")), token=token)
    by = {Path(r["file"]).resolve(): r for r in rows}
    for p in res["plans"]:
        r = by.get(Path(p["kml"]).resolve()) if p["kml"] else None
        p["barrier"] = "" if r is None else "added" if r["added"] else "drawn" if r["there"] else ""
        if p["barrier"] == "added":
            p["missing"] = [n for n in p["missing"] if not B.is_barrier(n)]
    res["notes"] = [*res["notes"], *B.in_words(rows, had_too=False)]
    if any(r["added"] for r in rows):
        res["notes"].append("The added barrier was not read from the drawing. Look whether the DXF plan shows it too, and draw it there if not.")


if __name__ == "__main__":
    sys.exit("This is a part of MinePlan Earth: start app.py.")
