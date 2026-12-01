"""params.plate_store = True (item geometry on disk, cascade queries through plate_store.py) must produce byte-identical
deliverables to the in-memory classifier, in single-pass and batched mode, even with a tiny geometry cache."""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine.checks import output_hashes  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.pipeline import run  # noqa: E402


def _hashes(dxf, out, **kw):
    R = run(dxf, out, params=dataclasses.replace(DEFAULT, **kw), log=lambda s: None, overlays=False)
    return R["verdict"], {k: v for k, v in output_hashes(R["out"]).items()}


@pytest.mark.parametrize("variant", ["basic", "large"])
def test_plate_store_matches_in_memory(tmp_path, variant):
    if variant == "basic":
        dxf = SYN.make_plan(str(tmp_path / "p.dxf"))
    else:
        dxf = SYN.make_large_plan(str(tmp_path / "p.dxf"), contours_per_plate=150)
    ref = _hashes(dxf, tmp_path / "mem", batched_mode="single")
    assert ref[1], "the reference run wrote deliverables"
    assert _hashes(dxf, tmp_path / "store", batched_mode="single", plate_store=True) == ref
    assert _hashes(dxf, tmp_path / "tiny", batched_mode="single", plate_store=True, plate_store_cache_mb=0.01) == ref


def test_plate_store_batched_matches(tmp_path):
    dxf = SYN.make_plan(str(tmp_path / "b.dxf"))
    ref = _hashes(dxf, tmp_path / "mem", batched_mode="batched", batch_mb=0.05)
    assert _hashes(dxf, tmp_path / "store", batched_mode="batched", batch_mb=0.05, plate_store=True) == ref


def test_plate_store_files_are_removed(tmp_path, monkeypatch):
    import tempfile
    made = []
    real = tempfile.mkdtemp

    def spy(*a, **k):
        d = real(*a, **k)
        made.append(d)
        return d
    monkeypatch.setattr(tempfile, "mkdtemp", spy)
    dxf = SYN.make_plan(str(tmp_path / "c.dxf"))
    _hashes(dxf, tmp_path / "o", batched_mode="single", plate_store=True)
    stores = [d for d in made if "mineplan-plates-" in d]
    assert stores and not any(Path(d).exists() for d in stores)
