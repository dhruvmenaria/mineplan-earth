"""Starting the real App in a test, with a record when Tk fails to start.

The Windows full-suite run of 7 December 2026 had 11 setup errors: Tk could not read its installed ttk/scrollbar.tcl
while the guided app was created, and the tests passed on rerun. test_entry_points already notes that Tk can fail to
start a second interpreter in the same process. When a start fails for any reason but a missing display, this writes
what tools/tk_startup_stress.py records: the exact Tcl error and the operating system's reason, whether Python can read
the named file at that moment, the process's handles, GDI/USER objects and memory, live threads, how many Tk
interpreters this process has started, and whether a second start straight away works. The test still fails: a start
failure is never retried away or skipped.

The suite starts the App once per test process (conftest.shared_app) and resets it between modules, instead of starting
a new Tk interpreter in every module: both failures seen on Windows were Tk start-ups after an earlier interpreter in the
same process (the audit of 9 December 2026 found five such starts per run and no leaked roots, threads or files)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

STARTS = {"app": 0, "started": 0}          # attempts, and starts that succeeded


def diagnostics_folder():
    return Path(os.environ.get("MINEPLAN_TK_DIAG") or tempfile.gettempdir())


def record_failure(exc, where):
    """Write the diagnostics of a failed Tk start and return (path, one-line summary)."""
    import tkinter
    import tk_startup_stress as S
    msg = str(exc)
    rec = {"where": where, "error": f"{type(exc).__name__}: {msg}", "traceback": traceback.format_exc(limit=8),
           "os_reason": msg.rsplit(": ", 1)[-1] if "couldn't read file" in msg else None,
           "file": S.probe_file(S.file_named(msg)), "app_starts_in_this_process": STARTS["app"],
           "state": S.process_state(), "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        root = tkinter.Tk()
        root.withdraw()
        from tkinter import ttk
        ttk.Scrollbar(root)
        root.destroy()
        rec["immediate_retry"] = "a plain Tk start straight after succeeded (transient)"
    except Exception as again:
        rec["immediate_retry"] = f"a plain Tk start straight after failed too: {type(again).__name__}: {again}"
    path = diagnostics_folder() / f"mineplan-tk-start-failure-{os.getpid()}-{int(time.time() * 1000)}.json"
    try:
        path.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    except OSError as werr:
        path = Path(f"(not written: {werr})")
    summary = f"reason: {rec['os_reason'] or msg[:120]}; {rec['immediate_retry']}; app starts before: {STARTS['app']}"
    return path, summary


def start_app(pytest, where):
    """The real App, withdrawn. No display: skip. Any other Tk start failure: diagnostics written, then the error."""
    tk = pytest.importorskip("tkinter")
    import app as appmod
    try:
        a = appmod.App()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(f"no display for Tk: {exc}")
        path, summary = record_failure(exc, where)
        raise tk.TclError(f"{exc}\n[Tk start-up failure recorded in {path}: {summary}]") from exc
    finally:
        STARTS["app"] += 1
    STARTS["started"] += 1
    a.withdraw()
    return a


def reset_app(app):
    """Back to the launch state between modules: no dialog windows, a new session on the drawing step, withdrawn."""
    import tkinter as tk
    app.update()
    for w in list(app.winfo_children()):
        if isinstance(w, tk.Toplevel):
            try:
                w.destroy()
            except tk.TclError:
                pass
    shell = getattr(app, "shell", None)
    if shell is not None and not app.busy:
        shell.new_session()
    app.withdraw()
    app.update()
