"""A Tk start failure in a test is recorded and still fails (tests/tk_start.py); a missing display skips. The record
says which cause it was, so an intermittent Windows start failure (7 December 2026: ttk/scrollbar.tcl unreadable while
the guided app started) can be told apart next time: a locked file, exhausted handles, a wrong library path."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import tk_start  # noqa: E402
import tk_startup_stress as S  # noqa: E402

tk = pytest.importorskip("tkinter")


def _failing_app(message):
    class App:
        def __init__(self):
            raise tk.TclError(message)
    return App


class _StandInRoot:
    """Stands in for the plain Tk start the record makes after a failure: no real interpreter is started here."""
    def withdraw(self):
        pass

    def destroy(self):
        pass


def test_a_start_failure_is_recorded_and_still_fails(monkeypatch, tmp_path):
    import app as appmod
    from tkinter import ttk
    monkeypatch.setattr(tk, "Tk", _StandInRoot)
    monkeypatch.setattr(ttk, "Scrollbar", lambda root: None)
    monkeypatch.setenv("MINEPLAN_TK_DIAG", str(tmp_path))
    missing = tmp_path / "tk8.6" / "ttk" / "scrollbar.tcl"
    monkeypatch.setattr(appmod, "App", _failing_app(f'couldn\'t read file "{missing.as_posix()}": permission denied'))
    with pytest.raises(tk.TclError) as raised:
        tk_start.start_app(pytest, "test_tk_start")
    text = str(raised.value)
    assert "permission denied" in text and "Tk start-up failure recorded in" in text
    rec = json.loads(next(tmp_path.glob("mineplan-tk-start-failure-*.json")).read_text(encoding="utf-8"))
    assert rec["os_reason"] == "permission denied"
    assert rec["file"]["path"] == missing.as_posix() and rec["file"]["exists"] is False
    assert rec["where"] == "test_tk_start" and "threads" in rec["state"]
    assert rec["immediate_retry"] == "a plain Tk start straight after succeeded (transient)"


def test_a_missing_display_skips(monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod, "App", _failing_app("no display name and no $DISPLAY environment variable"))
    with pytest.raises(pytest.skip.Exception):
        tk_start.start_app(pytest, "test_tk_start")


@pytest.mark.parametrize("message, reason", [
    ('couldn\'t read file "C:/Python312/tcl/tk8.6/ttk/scrollbar.tcl": permission denied', "permission denied"),
    ('couldn\'t read file "C:/Python312/tcl/tk8.6/ttk/scrollbar.tcl": too many open files', "too many open files"),
    ('couldn\'t read file "C:/Python312/tcl/tk8.6/ttk/scrollbar.tcl": no such file or directory', "no such file or directory"),
])
def test_the_stress_tool_names_the_file_and_the_reason(message, reason):
    assert S.file_named(message) == "C:/Python312/tcl/tk8.6/ttk/scrollbar.tcl"
    assert message.rsplit(": ", 1)[-1] == reason


@pytest.mark.skipif(not __import__("os").environ.get("MINEPLAN_TK_STRESS"),
                    reason="starts Tk five more times in this process; set MINEPLAN_TK_STRESS=1 to run it")
def test_the_stress_tool_starts_tk_repeatedly(tmp_path):
    try:
        tk.Tk().destroy()
    except tk.TclError as exc:
        pytest.skip(f"no display for Tk: {exc}")
    assert S.main(["--rounds", "5", "--out", str(tmp_path)]) == 0
    rec = json.loads((tmp_path / "tk_startup_stress.json").read_text(encoding="utf-8"))
    assert rec["succeeded"] == 5 and rec["failures"] == []


def test_the_app_is_started_once_per_test_process(shared_app):
    """Every module that uses the App shares this one (conftest.shared_app): no further Tk interpreter is started."""
    assert tk_start.STARTS["started"] == 1
    assert shared_app.winfo_exists()
