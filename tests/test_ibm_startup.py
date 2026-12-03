"""An older local environment must not leave an empty IBM window on import failure."""
import builtins
from types import SimpleNamespace

import pytest


def test_missing_engine_dependency_does_not_create_a_window(monkeypatch):
    import ibm_dialog

    real_import = builtins.__import__
    windows = []

    def missing_pipeline(name, *args, **kwargs):
        if name == "ibm_engine.pipeline":
            raise ModuleNotFoundError("No module named 'shapefile'", name="shapefile")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_pipeline)
    monkeypatch.setattr(ibm_dialog.tk.Toplevel, "__init__", lambda *a, **k: windows.append(True))
    with pytest.raises(ModuleNotFoundError, match="shapefile"):
        ibm_dialog.IBMDialog(object())
    assert not windows


def test_ibm_button_explains_how_to_repair_missing_dependency(monkeypatch):
    import app
    import ibm_dialog

    messages, statuses, logs = [], [], []
    owner = SimpleNamespace(status=SimpleNamespace(set=statuses.append), _log=logs.append)

    def unavailable(*args, **kwargs):
        raise ModuleNotFoundError("No module named 'shapefile'", name="shapefile")

    monkeypatch.setattr(ibm_dialog, "IBMDialog", unavailable)
    monkeypatch.setattr(app.messagebox, "showerror", lambda *a, **k: messages.append((a, k)))
    assert app.App._ibm_plan(owner) is None
    assert "Setup or Repair.cmd" in messages[0][0][1]
    assert "shapefile" in messages[0][0][1]
    assert messages[0][1]["parent"] is owner
    assert statuses and logs
    assert not hasattr(owner, "_ibm_dialog")
