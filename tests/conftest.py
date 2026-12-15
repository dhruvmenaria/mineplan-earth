"""Test-wide settings: the user's own data folder (saved IBM review decisions) is a fresh temporary folder, so no test
reads or writes the decisions of the person running the tests."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def _private_user_data():
    old = os.environ.get("MINEPLAN_USER_DATA")
    with tempfile.TemporaryDirectory(prefix="mineplan-user-") as d:
        os.environ["MINEPLAN_USER_DATA"] = d
        yield d
    if old is None:
        os.environ.pop("MINEPLAN_USER_DATA", None)
    else:
        os.environ["MINEPLAN_USER_DATA"] = old


@pytest.fixture(scope="session")
def shared_app():
    """The real App, started once for the whole test process and reset by each module that uses it (tests/tk_start.py):
    a Tk interpreter started after an earlier one in the same process is where Windows start-ups have failed."""
    sys.path.insert(0, str(Path(__file__).parent))
    from tk_start import start_app
    a = start_app(pytest, "shared app")
    yield a
    try:
        a.destroy()
    except Exception:
        pass
