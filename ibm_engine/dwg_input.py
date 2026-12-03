"""DWG input: converted to DXF with the app's existing ODA File Converter / LibreDWG backend
(vendor/cad_to_gis.py). The engine itself only ever reads DXF."""
from __future__ import annotations

import contextlib
from pathlib import Path


@contextlib.contextmanager
def as_dxf(path, dwg_converter="", log=print, cancel=None):
    p = Path(path)
    if p.suffix.lower() == ".dxf":
        yield p
        return
    if p.suffix.lower() != ".dwg":
        raise ValueError(f"Use a .dxf or .dwg file (got {p.suffix}).")
    from vendor import cad_to_gis as cad
    job = cad.ConversionJob(input_paths=(str(p),), output_directory=str(p.parent), dwg_converter=dwg_converter or None)
    with cad.prepared_cad_input(p, job, None, cancel or cad.CancellationToken(), log) as (dxf, engine):
        log(f"DWG converted to DXF with {engine}")
        yield Path(dxf)
