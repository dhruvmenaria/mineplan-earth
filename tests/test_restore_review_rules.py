import importlib.util
import json
from pathlib import Path

import pytest
import review_rules

spec = importlib.util.spec_from_file_location("restore_review_rules_tool",
    Path(__file__).resolve().parents[1] / "tools" / "restore_review_rules.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def sample(tmp_path):
    old = tmp_path / "old" / "mine.dxf"
    old.parent.mkdir()
    old.write_bytes(b"synthetic drawing identity only")
    rules = [{"scope": "entity", "entity_handle": "A1", "category": "ROAD"}]
    backup = review_rules.save_rules(old, rules, tmp_path / "backup")
    moved = tmp_path / "new" / "mine.dxf"
    moved.parent.mkdir()
    moved.write_bytes(old.read_bytes())
    return backup, moved, rules


def test_restore_rebinds_path_and_preserves_rules(tmp_path):
    backup, moved, rules = sample(tmp_path)
    before = backup.read_bytes()
    target, changed = tool.restore(backup, moved, tmp_path / "restored")
    assert changed and target == review_rules.rule_path(moved, tmp_path / "restored")
    assert review_rules.load_document(moved, tmp_path / "restored")["rules"] == rules
    assert json.loads(target.read_text())["source_path"] == str(moved.resolve())
    assert backup.read_bytes() == before


def test_changed_drawing_is_refused(tmp_path):
    backup, moved, _ = sample(tmp_path)
    moved.write_bytes(b"a different drawing")
    with pytest.raises(ValueError, match="do not match"):
        tool.restore(backup, moved, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_conflicting_destination_is_not_overwritten(tmp_path):
    backup, moved, _ = sample(tmp_path)
    target = review_rules.save_rules(moved, [{"category": "PIT"}], tmp_path / "restored")
    before = target.read_bytes()
    with pytest.raises(FileExistsError):
        tool.restore(backup, moved, tmp_path / "restored")
    assert target.read_bytes() == before


def test_repeated_restore_is_a_noop(tmp_path):
    backup, moved, _ = sample(tmp_path)
    target, _ = tool.restore(backup, moved, tmp_path / "restored")
    before = target.stat().st_mtime_ns
    path, changed = tool.restore(backup, moved, tmp_path / "restored")
    assert path == target and not changed and target.stat().st_mtime_ns == before


def test_invalid_backup_is_refused(tmp_path):
    backup, moved, _ = sample(tmp_path)
    document = json.loads(backup.read_text())
    document["rules"] = ["not a rule object"]
    backup.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="list of objects"):
        tool.restore(backup, moved, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
