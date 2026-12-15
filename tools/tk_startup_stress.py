"""Start and close Tk many times in one process, and record everything about any start that fails.

    python tools/tk_startup_stress.py [--rounds 300] [--app] [--out DIR] [--load-files N]

Written for the Windows full-suite run of 7 December 2026: 11 setup errors because Tk could not read its installed
ttk/scrollbar.tcl while the guided app was created; the file was present afterwards and the tests passed on rerun.
A Tcl "couldn't read file" error ends with the operating system's reason, and that reason separates the causes:

  permission denied            the file was locked or being replaced (antivirus or indexer scan, an installer)
  too many open files          the process ran out of file handles (something leaks them)
  no such file or directory    the library path itself was wrong at that moment (environment or working folder)
  not enough memory / other    the system was short of resources

Each round creates a Tk root (or with --app the real MinePlan App, as the guided-UI tests do), checks that the ttk
library is loaded, and destroys it. On a failure it records: the exact error and the operating system's reason; the
Tcl and Tk library folders; whether Python can open and read the same file at that moment; the process's open handles,
GDI/USER objects and memory on Windows (open files on Linux); live threads; and whether an immediate second start
succeeds (transient) or fails again (persistent). --load-files keeps N other files open meanwhile, to test exhaustion.
Results go to tk_startup_stress.json in --out. Nothing is installed or changed.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import platform
import re
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def windows_counts():
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    h = k32.GetCurrentProcess()
    n = wintypes.DWORD()
    k32.GetProcessHandleCount(h, ctypes.byref(n))

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
    return {"handles": n.value, "gdi_objects": u32.GetGuiResources(h, 0), "user_objects": u32.GetGuiResources(h, 1),
            "working_set_mb": round(pmc.WorkingSetSize / 2 ** 20, 1), "private_mb": round(pmc.PrivateUsage / 2 ** 20, 1)}


def process_state():
    s = {"threads": sorted(t.name for t in threading.enumerate()), "cwd": os.getcwd(),
         "TCL_LIBRARY": os.environ.get("TCL_LIBRARY"), "TK_LIBRARY": os.environ.get("TK_LIBRARY")}
    if os.name == "nt":
        s.update(windows_counts())
    else:
        try:
            s["open_files"] = len(os.listdir("/proc/self/fd"))
        except OSError:
            pass
    return s


def library_folders():
    """The Tcl and Tk library folders of this Python, from a probe interpreter (None if even that fails)."""
    import tkinter
    try:
        t = tkinter.Tcl()
        tcl = t.eval("info library")
        return {"tcl_library": tcl, "tk_library_expected": str(Path(tcl).parent / f"tk{tkinter.TkVersion}")}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def file_named(message):
    m = re.search(r'couldn\'t read file "([^"]+)"', message)
    return m.group(1) if m else None


def probe_file(path):
    if not path:
        return None
    p = Path(path)
    out = {"path": path, "exists": p.exists()}
    try:
        st = p.stat()
        out.update(size=st.st_size, mtime=st.st_mtime)
        with open(p, "rb") as f:
            out["python_read_bytes"] = len(f.read())
    except OSError as exc:
        out["python_error"] = f"{type(exc).__name__}: errno {exc.errno} {exc.strerror}"
    return out


def start(use_app):
    import tkinter
    if use_app:
        import app as appmod
        root = appmod.App()
        root.withdraw()
    else:
        from tkinter import ttk
        root = tkinter.Tk()
        root.withdraw()
        ttk.Scrollbar(root)                               # the ttk scrollbar the guided app builds
    loaded = root.tk.call("info", "commands", "::ttk::scrollbar")
    return root, bool(loaded)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=300)
    ap.add_argument("--app", action="store_true", help="start the real MinePlan App each round (as the guided-UI tests)")
    ap.add_argument("--out", type=Path, default=Path("."))
    ap.add_argument("--load-files", type=int, default=0, help="keep this many other files open during the rounds")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    import tkinter
    held = []
    for i in range(a.load_files):
        held.append(open(__file__, "rb"))
    result = {"python": sys.version, "platform": platform.platform(), "tk": tkinter.TkVersion, "tcl": tkinter.TclVersion,
              "rounds": a.rounds, "app": a.app, "held_files": len(held), "libraries": library_folders(),
              "state_before": process_state(), "failures": []}
    t0 = time.perf_counter()
    ok = 0
    for i in range(a.rounds):
        try:
            root, loaded = start(a.app)
            if not loaded:
                raise RuntimeError("ttk::scrollbar is not defined after start")
            root.destroy()
            ok += 1
        except Exception as exc:
            msg = str(exc)
            fail = {"round": i, "error": f"{type(exc).__name__}: {msg}", "traceback": traceback.format_exc(limit=6),
                    "os_reason": msg.rsplit(": ", 1)[-1] if "couldn't read file" in msg else None,
                    "file": probe_file(file_named(msg)), "state": process_state()}
            try:
                root2, loaded2 = start(a.app)
                root2.destroy()
                fail["immediate_retry"] = "succeeded" if loaded2 else "started without ttk"
            except Exception as exc2:
                fail["immediate_retry"] = f"failed again: {type(exc2).__name__}: {exc2}"
            result["failures"].append(fail)
            print(f"round {i}: {fail['error']} | retry {fail['immediate_retry']}", flush=True)
        if i % 50 == 0:
            gc.collect()
    for f in held:
        f.close()
    result.update(succeeded=ok, seconds=round(time.perf_counter() - t0, 1), state_after=process_state())
    (a.out / "tk_startup_stress.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"{ok} of {a.rounds} starts succeeded; {len(result['failures'])} failed. Written to {a.out / 'tk_startup_stress.json'}")
    return 0 if not result["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
