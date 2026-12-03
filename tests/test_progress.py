"""Progress must reach completion without confusing single- and double-digit steps."""
from types import SimpleNamespace

import pytest

from ibm_dialog import _progress_of


@pytest.mark.parametrize("line,last,expected", [
    ("Step 1 — reading the drawing", 0, 0.03),
    ("Step 11b — combined KMZ", 0.55, 0.70),
    ("Step 13 — checks", 0.55, 0.78),
    ("Step 14 — two-way checks", 0.78, 0.85),
    ("Step 15 — report written", 0.85, 1.0),
    ("Step 1 — repeated stage", 0.85, 0.85),
])
def test_single_pass_progress_matches_the_whole_step_number(line, last, expected):
    assert _progress_of(line, last) == expected


def test_completed_operation_reaches_full_progress_without_a_final_progress_event():
    from app import App

    bar = {"value": 0.55}
    seen = []
    owner = SimpleNamespace(progressbar=bar, _finish=lambda: seen.append("finished"))
    App._handle_event(owner, "done", (lambda result: seen.append((result, bar["value"])), "result"))
    assert bar["value"] == 1
    assert seen == ["finished", ("result", 1)]


def test_cancelled_operation_does_not_claim_full_progress():
    from app import App

    bar = {"value": 0.55}
    states = []
    owner = SimpleNamespace(progressbar=bar, _finish=lambda: None, status=SimpleNamespace(set=states.append))
    App._handle_event(owner, "cancelled", None)
    assert bar["value"] == 0.55
    assert states == ["Cancelled."]
