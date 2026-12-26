"""Contour and section files (survey.drawings): DXF contours at their level, KMZ lines on the right place, section DXF in
distance / RL, and PDF sheets whose paper scale is measured, with the sheet and scale chosen by the rule's three
scales, NOT STATED where nothing was given, and refusals that leave no file."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
import ezdxf  # noqa: E402
from shapely.geometry import LineString  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from survey import contours as C  # noqa: E402
from survey import drawings as D  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_contours import cone  # noqa: E402
from test_survey_terrain import X0, Y0, at, dem, grid, heap  # noqa: E402

PLAN = {"north": 0.0, "frame": at(0, 0, 120, 120), "polygons": []}


@pytest.fixture
def ground(tmp_path):
    x, y = grid()
    return T.inspect_dem(dem(tmp_path / "g.tif", cone(x, y)), "DTM", "EGM96")


def test_contour_files_carry_the_level_and_the_place(ground, tmp_path):
    c = C.contours(ground, at(5, 5, 115, 115), 1.0)
    p = D.contours_dxf(c, ground, tmp_path / "out" / "lines")
    doc = ezdxf.readfile(str(p))
    got = list(doc.modelspace().query("LWPOLYLINE"))
    assert len(got) == len(c["lines"]) and p.with_suffix(".prj").is_file() and doc.header["$INSUNITS"] == 6
    ring = next(e for e in got if e.dxf.elevation == 305)
    assert ring.dxf.layer == "MP_CONTOUR_INDEX" and ring.closed
    r = np.hypot(*(np.array(ring.get_points("xy")) - (X0 + 60, Y0 - 60)).T)
    assert r == pytest.approx(21, abs=0.15)
    assert {t.dxf.text for t in doc.modelspace().query("TEXT")} == {"295", "300", "305"}
    assert "EGM96" in doc.header.custom_vars.get("MINEPLAN_HEIGHTS")
    from pyproj import Transformer
    from survey.overlay import read_kml
    feats, _ = read_kml(D.contours_kmz(c, ground, tmp_path / "out" / "lines"))
    back = Transformer.from_crs(4326, 32643, always_xy=True)
    e, n = back.transform(*np.array(next(f for f in feats if f["name"] == "RL 305")["coords"]).T)
    assert np.hypot(e - X0 - 60, n - Y0 + 60) == pytest.approx(21, abs=0.15)
    assert not list((tmp_path / "out").glob("partial-*"))


def _section(ground, x0=10, x1=110, **k):
    return C.section(ground, LineString([(X0 + x0, Y0 - 60), (X0 + x1, Y0 - 60)]), "Section B", **k)


def test_a_sheet_is_really_at_its_scale(ground):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    s = _section(ground, cuts=[dict(name="Y1", geom=at(30, 40, 90, 80), floor_rl=297.0, cover_m=1.0, worked=[])],
                 features=[dict(name="Pit", category="", geom=at(30, 40, 90, 80))])
    for asked, want in ((None, ("A4", 500)), (1000, ("A4", 1000))):
        fig, ax, info = D._figure(s, ground, {"mine": "M"}, PLAN, asked)
        FigureCanvasAgg(fig).draw()
        assert (info["sheet"], info["scale"]) == want
        assert tuple(fig.get_size_inches() * 25.4) == pytest.approx(D.SHEETS[want[0]])
        mm = (ax.transData.transform([(50, 300), (60, 310)]) / fig.dpi) * 25.4
        assert mm[1] - mm[0] == pytest.approx((10000 / want[1],) * 2)              # 10 m along and 10 m up, on paper
        texts = " ".join(t.get_text() for a in fig.axes for t in a.texts)
        assert "SECTION B–B'" in texts and "NOT STATED" in texts and "DRAFT" in texts and f"1:{want[1]}" in texts and "Pit" in texts
        bar = [p.get_width() for p in fig.axes[0].patches if p.get_width() == 25]
        assert sum(bar) == 250                                                      # the 25 cm scale bar


def test_sheet_choice_and_section_letters():
    s = lambda L, h=20: {"name": "S", "length_m": L, "min_rl": 300, "max_rl": 300 + h, "cuts": []}
    assert D.choose_sheet(s(100)) == ("A4", 500) and D.choose_sheet(s(180)) == ("A3", 500)
    assert D.choose_sheet(s(350)) == ("A3", 1000) and D.choose_sheet(s(700)) == ("A3", 2000)
    assert D.choose_sheet(s(1500)) == ("A1", 2000) and D.choose_sheet(s(700), 1000) == ("A1", 1000)
    with pytest.raises(SurveyError, match="shorter pieces"):
        D.choose_sheet(s(5000))
    with pytest.raises(SurveyError, match="1:500, 1:1000 or 1:2000"):
        D.choose_sheet(s(100), 750)
    assert D.ends("Section A") == ("A", "A'") and D.ends("X-Y") == ("X", "Y") and D.ends("") == ("A", "A'")
    assert [D.nice_step(v) for v in (0.3, 1, 2.1, 7, 30)] == pytest.approx([0.5, 1, 5, 10, 50])


def test_section_files(ground, tmp_path, monkeypatch):
    a, b = _section(ground), _section(ground, 20, 80)
    p = D.sections_dxf([a, b], ground, tmp_path / "s")
    lines = [np.array(e.get_points("xy")) for e in ezdxf.readfile(str(p)).modelspace().query('LWPOLYLINE[layer=="MP_SECTION_GROUND"]')]
    assert len(lines) == 2 and np.ptp(lines[0][:, 0]) == pytest.approx(100) and lines[1][0, 0] == pytest.approx(140)
    assert lines[0][:, 1].max() == pytest.approx(310.1, abs=0.15)                   # the cone's top, as a level
    pdf, info = D.sections_pdf([a, b], ground, tmp_path / "s", {}, PLAN)
    data = pdf.read_bytes()
    assert data.startswith(b"%PDF") and data.count(b"/Type /Page ") + data.count(b"/Type /Page\n") >= 2 and len(info) == 2
    with pytest.raises(SurveyError, match="shorter pieces"):
        D.sections_pdf([dict(a, length_m=9000.0)], ground, tmp_path / "t", {}, PLAN)
    monkeypatch.setattr(D.np, "allclose", lambda *q, **k: False)
    with pytest.raises(SurveyError, match="nothing was written"):
        D.sections_dxf([a], ground, tmp_path / "u")
    assert sorted(q.name for q in tmp_path.iterdir()) == ["g.tif", "s.dxf", "s.pdf"]
