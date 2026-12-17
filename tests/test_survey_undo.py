"""Undo/redo of the review layer (store.Project): drawing, editing, status changes and deletes are undone and redone
exactly (order kept), a proposal decision is undone together with the feature it made, a group is one step, a new
change clears redo, a change made elsewhere blocks undo without touching the project, and every undo/redo is in
the history. Synthetic data only."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import assist, geo, raster  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.store import Project  # noqa: E402


@pytest.fixture
def proj(tmp_path):
    info = raster.inspect(SS.scene(tmp_path / "s.tif"))
    p = Project.create(tmp_path / "s.mpsurvey", info, geo.from_source(info))
    yield p, info
    p.close()


def _state(p):
    return [f.to_dict() for f in p.features()]


def test_every_change_is_undone_and_redone_exactly(proj):
    p, info = proj
    states = [_state(p)]
    a = p.add_feature("polygon", [[10, 10], [100, 10], [100, 100]], name="A")
    states.append(_state(p))
    b = p.add_feature("line", [[5, 5], [50, 50]], name="B")
    states.append(_state(p))
    c = p.add_feature("point", [[7, 7]], name="C")
    states.append(_state(p))
    p.set_status(a, "accepted")
    states.append(_state(p))
    p.edit(a, name="A2", note="n")
    states.append(_state(p))
    p.edit(a, coords=[[10, 10], [120, 10], [100, 100]])
    states.append(_state(p))
    p.delete(b)                                                     # B is in the middle of the drawing order
    states.append(_state(p))
    assert p.can_undo() == "delete B" and p.can_redo() is None
    for want in reversed(states[:-1]):
        assert p.undo() is not None
        assert _state(p) == want                                     # exactly, B back between A and C
    assert p.undo() is None and p.can_redo() == "draw polygon"
    for want in states[1:]:
        assert p.redo() is not None
        assert _state(p) == want
    assert p.redo() is None
    p.undo()
    p.edit(a, name="other")                                         # a new change clears redo
    assert p.can_redo() is None
    acts = [h["action"] for h in p.history()]
    assert acts.count("undo") == len(states) and acts.count("redo") == len(states) - 1


def test_a_proposal_decision_is_undone_with_its_feature(proj):
    p, info = proj
    rec = assist.propose(info, None, (250, 150, 650, 450), seeds=[(320, 220)])
    pr = p.add_proposal(rec)
    fid = p.decide_proposal(pr["uid"], "accept", name="pit")
    assert p.proposal(pr["uid"])["status"] == "accepted" and p.can_undo() == "proposal accepted"
    p.undo()
    assert p.proposal(pr["uid"])["status"] == "pending" and p.features() == []
    assert p.pending_proposal()["uid"] == pr["uid"]
    p.redo()
    assert p.proposal(pr["uid"])["status"] == "accepted" and p.feature(fid).origin.startswith("proposal:")
    p.undo()
    p.decide_proposal(pr["uid"], "reject")
    p.undo()
    assert p.proposal(pr["uid"])["status"] == "pending" and p.rejected_proposal(pr["key"]) is None


def test_a_group_is_one_step(proj):
    p, info = proj
    with p.group("import from x.kml"):
        for i in range(5):
            p.add_feature("point", [[10 + i, 10]], name=f"p{i}")
    assert p.can_undo() == "import from x.kml" and len(p.features()) == 5
    p.undo()
    assert p.features() == [] and p.can_undo() is None
    p.redo()
    assert [f.name for f in p.features()] == [f"p{i}" for i in range(5)]


def test_a_change_made_elsewhere_blocks_undo_safely(proj, tmp_path):
    p, info = proj
    a = p.add_feature("polygon", [[10, 10], [100, 10], [100, 100]], name="A")
    p.edit(a, name="A2")
    other = Project.open(p.path)                                     # e.g. another window or a worker connection
    try:
        other.edit(a, name="changed elsewhere")
    finally:
        other.close()
    before = _state(p)
    with pytest.raises(SurveyError, match="changed since"):
        p.undo()
    assert _state(p) == before and p.can_undo() is None and p.can_redo() is None


def test_the_undo_list_is_bounded(proj, monkeypatch):
    p, info = proj
    monkeypatch.setattr(Project, "MAX_UNDO", 3)
    for i in range(6):
        p.add_feature("point", [[10 + i, 10]], name=f"p{i}")
    n = 0
    while p.undo():
        n += 1
    assert n == 3 and [f.name for f in p.features()] == ["p0", "p1", "p2"]
