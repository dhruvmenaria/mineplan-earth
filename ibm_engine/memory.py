"""Process memory, measured the same way on Windows, Linux and macOS, without extra packages.

rss_mb()          current resident set size / working set (MB), or None when it cannot be read
peak_mb()         process-lifetime peak of it (MB), or None
private_mb()      private memory: Windows commit charge (PrivateUsage / PagefileUsage); Linux resident anonymous
                  memory (RssAnon); None elsewhere
peak_private_mb() Windows: process-lifetime peak commit charge (PeakPagefileUsage); None elsewhere
Sampler           a background thread that samples both, so that each stage gets its own peaks.

A value that cannot be measured is reported as None ("not measured"), never as 0.
"""
from __future__ import annotations

import os
import sys
import threading
import time


def _windows_counters():
    """(working set, peak working set) in bytes via K32GetProcessMemoryInfo, or None."""
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.GetCurrentProcess.argtypes = []
    fn = getattr(k32, "K32GetProcessMemoryInfo", None)
    if fn is None:                                          # very old Windows: psapi.dll
        fn = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    fn.restype = wintypes.BOOL
    fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    c = PROCESS_MEMORY_COUNTERS()
    c.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    if not fn(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    if c.WorkingSetSize <= 0:
        return None
    return c.WorkingSetSize, c.PeakWorkingSetSize, c.PagefileUsage, c.PeakPagefileUsage


def rss_mb():
    try:
        if sys.platform == "win32":
            r = _windows_counters()
            return r[0] / 2 ** 20 if r else None
        if os.path.exists("/proc/self/statm"):
            with open("/proc/self/statm") as fh:
                return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2 ** 20
        import resource                                      # macOS: no current RSS without psutil
        import subprocess
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, timeout=5).stdout
        return int(out.strip()) / 1024 if out.strip() else None
    except Exception:
        return None


def peak_mb():
    try:
        if sys.platform == "win32":
            r = _windows_counters()
            return r[1] / 2 ** 20 if r else None
        if os.path.exists("/proc/self/status"):            # Linux: high-water mark of this process image (VmHWM);
            with open("/proc/self/status") as fh:          # ru_maxrss would carry over a parent's peak across exec
                for line in fh:
                    if line.startswith("VmHWM:"):
                        return int(line.split()[1]) / 1024
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 2 ** 20 if sys.platform == "darwin" else r / 1024
    except Exception:
        return None


def private_mb():
    try:
        if sys.platform == "win32":
            r = _windows_counters()
            return r[2] / 2 ** 20 if r and r[2] > 0 else None
        if os.path.exists("/proc/self/status"):
            with open("/proc/self/status") as fh:
                for line in fh:
                    if line.startswith("RssAnon:"):
                        return int(line.split()[1]) / 1024
        return None
    except Exception:
        return None


def peak_private_mb():
    try:
        if sys.platform == "win32":
            r = _windows_counters()
            return r[3] / 2 ** 20 if r and r[3] > 0 else None
        return None
    except Exception:
        return None


def private_kind():
    return ("commit charge" if sys.platform == "win32" else "resident anonymous (RssAnon)" if os.path.exists("/proc/self/status")
            else "not available")


class Sampler:
    """with Sampler() as s: ...   s.peak_mb / s.private_peak_mb = highest sampled values during the block (None if
    not measurable)."""

    def __init__(self, interval=0.2):
        self.interval, self.peak_mb, self.private_peak_mb, self._stop = interval, None, None, threading.Event()

    def _take(self):
        v = rss_mb()
        if v is not None and (self.peak_mb is None or v > self.peak_mb):
            self.peak_mb = v
        p = private_mb()
        if p is not None and (self.private_peak_mb is None or p > self.private_peak_mb):
            self.private_peak_mb = p

    def _loop(self):
        while not self._stop.wait(self.interval):
            self._take()

    def __enter__(self):
        self._take()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=2)
        self._take()
        return False


def fmt(v):
    return "not measured" if v is None else f"{v:.0f} MB"
