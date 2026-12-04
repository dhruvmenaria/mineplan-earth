"""Test-wide settings: the user's own data folder (saved IBM review decisions) is a fresh temporary folder, so no test
reads or writes the decisions of the person running the tests."""
from __future__ import annotations

import os
import tempfile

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
