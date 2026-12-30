"""One survey folder to plans and KML (survey.folderplan, survey.folder_ui): the shapes drawn on the photo reach the separate plan maker in the right
place, typed figures are kept without losing others, a failure or Cancel leaves nothing behind, and the page shows what was made.

The plan maker is a program of its own and is not in this repository. A small stand-in with the same functions answers here; the last test uses the real
one where MINEPLAN_GENERATOR names its folder."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parent))
from vendor import cad_to_gis as cad  # noqa: E402
import survey_synth as SS  # noqa: E402
from survey import folderplan as F  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from survey.session import SurveySession  # noqa: E402
from test_survey_ui import _pump, _resize, _show, app, shell  # noqa: E402, F401

STAND_IN = {
    "__init__": "__version__ = 'stand-in'\n",
    "util": "class InputError(Exception):\n    pass\n",
    "georef": """
from types import SimpleNamespace as N
from pyproj import Transformer
def make_pillars(rows):
    t = Transformer.from_crs(4326, 32643, always_xy=True)
    out = [N(name=r['name'], lat=float(r['lat']), lon=float(r['lon'])) for r in rows]
    for p in out:
        p.E, p.N = t.transform(p.lon, p.lat)
    return out, 32643
""",
    "standard_template": "def pillars_epsg(pillars):\n    return 32643\n",
    "ground": """
def pits_and_dumps(dtm, lease, d2p=(0, 0)):
    return {'pit': [lease.buffer(-1)] * 46, 'dump': [lease.buffer(-2)] * 63}
def outlines(dtm, lease, d2p=(0, 0)):
    return pits_and_dumps(dtm, lease), 'guessed from the heights'
""",
    "scheme_values": """
def features(values):
    return [dict(f, coords=[tuple(p) for p in f['coords']]) for f in values.get('features') or []]
""",
    "requirements": """
import csv
from pathlib import Path
from types import SimpleNamespace as N
def check_folder(scan, progress=None):
    f = Path(scan.folder) / 'pillars.csv'
    rows = list(csv.DictReader(f.open())) if f.exists() else []
    need = N(item='Lease pillars', status='OK' if rows else 'NEEDED', detail=f'{len(rows)} pillars', action='', short='', todo='')
    return [need], N(pillars=N(rows=rows))
""",
    "summary_doc": """
from types import SimpleNamespace as N
Made = N
def make_summary(m):
    p = m.plans.out + '/SUMMARY.docx'
    open(p, 'w').close()
    return p
""",
    "plan_set": """
import json, os, time
from pathlib import Path
from types import SimpleNamespace as N
from shapely.geometry import Polygon
from .util import InputError
def scan_folder(folder):
    p = Path(folder)
    got = lambda n: str(p / n) if (p / n).exists() else ''
    return N(folder=str(p), ortho=got('ORTHO.tif'), orthos=[], dtm=got('DTM.tif'), drawing=got('old.dxf'), notes=['a note'])
def build_plan_set(scan, out, progress=None):
    from .georef import make_pillars
    from .ground import outlines
    from .requirements import check_folder
    from . import scheme_values as SV
    print('words on the screen')
    Path(out, 'half.txt').write_text('x')
    if Path(scan.folder, 'slow').exists():
        for i in range(600):
            progress(0.5, 'waiting')
            with open(Path(scan.folder, 'beat'), 'ab', buffering=0) as fh:
                fh.write(b'.')
            time.sleep(0.05)
    if Path(scan.folder, 'bad').exists():
        raise InputError('The pillars are 12 km from the drone survey.')
    if Path(scan.folder, 'broken').exists():
        raise KeyError('E')
    lease = Polygon([(p.E, p.N) for p in make_pillars(check_folder(scan)[1].pillars.rows)[0]])
    found, how = outlines(scan.dtm, lease)
    feats = SV.features({})
    lines = [how] + [f['source'] for f in feats] if not scan.drawing else ['from the old plan']
    Path(out, 'got.json').write_text(json.dumps({'pit': [[q.area, *q.centroid.coords[0], len(q.interiors)] for q in found['pit']], 'dump': len(found['dump']), 'features': feats}))
    return N(out=out, dxfs=[('SURFACE PLAN', out + '/S.dxf'), ('PROPOSED FIRST YEAR WORKING PLAN', out + '/Y1.dxf')], lines=lines, sections=[], tables=[],
             report=out + '/report.txt', todo=['Type the EC limit.'], warnings=[])
def make_plate_kmls(path, out, dtm_path='', names=None):
    if path.endswith('Y1.dxf'):
        raise InputError('no INDEX')
    os.makedirs(out, exist_ok=True)
    k = out + '/S.kml'
    line = Path(dtm_path).with_name('line.txt').read_text()
    shape = lambda name: f'<Placemark><name>{name}</name><LineString><coordinates>{line} {line.split()[0]}</coordinates></LineString></Placemark>'
    drawn = shape('7.5M. STATUTORY BARRIER') if Path(dtm_path).with_name('drawn').exists() else ''
    Path(k).write_text(f'<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>S</name>{shape("LEASE BOUNDARY")}{drawn}</Document></kml>')
    items = [('LEASE BOUNDARY', 'OK', 1), ('7.5M. STATUTORY BARRIER', 'OK' if drawn else 'NOT FOUND', bool(drawn)), ('GRID LINE', 'NOT FOUND', 0)]
    return [N(kml=k, items=items, error='', skipped='', off_m=0.0)]
def make_all_plans(krs):
    return None
"""}


@pytest.fixture
def maker(tmp_path, monkeypatch):
    folder = tmp_path / "maker"
    (folder / "core").mkdir(parents=True)
    for n, text in STAND_IN.items():
        (folder / "core" / f"{n}.py").write_text(text, encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv(F.ENV, str(folder))
    monkeypatch.setattr(F, "_python_of", lambda _f: Path(sys.executable))
    return folder


@pytest.fixture
def site(tmp_path):
    """A photo with accepted shapes, and the folder of the lease it shows: (session, folder, image path)."""
    folder = tmp_path / "lease 1"
    folder.mkdir()
    img = SS.geotiff(folder / "ORTHO.tif", width=1200, height=1000)
    ss = SurveySession()
    ss.open_image(str(img), str(tmp_path / "p" / "photo.mpsurvey"))
    g = ss.georef()
    corners = [g.pixel_to_lonlat(x, y) for x, y in ((100, 100), (1100, 100), (1100, 900), (100, 900))]
    (folder / "pillars.csv").write_text("name,lat,lon\n" + "\n".join(f"{n},{la:.9f},{lo:.9f}" for n, (lo, la) in zip("ABCD", corners)), encoding="utf-8")
    (folder / "DTM.tif").write_bytes(b"")
    (folder / "line.txt").write_text(" ".join(f"{lo:.9f},{la:.9f}" for lo, la in corners), encoding="utf-8")
    yield ss, folder, img
    ss.close()


def draw(ss, kind, pts, name, category="other", status="accepted", **k):
    uid = ss.project.add_feature(kind, pts, name=name, category=category, **k)
    ss.project.set_status(uid, status)
    return uid


def ring(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


# ------------------------------------------------------------------------------------------------ what a shape is
@pytest.mark.parametrize("name,category,kind,row", [
    ("Pit 1", "other", "polygon", F.PIT), ("South quarry", "disturbed / excavated ground", "polygon", F.PIT), ("", "disturbed / excavated ground", "polygon", F.PIT),
    ("Dump D-2", "stockpile (candidate)", "polygon", F.DUMP), ("OB heap", "other", "polygon", F.DUMP), ("Heap", "stockpile (candidate)", "polygon", "EXIST. MINERAL STACK"),
    ("West road", "road / track", "line", "EXIST. ROAD"), ("", "road / track", "polygon", "EXIST. ROAD"), ("Site office", "structure", "polygon", "EXIST. OFFICE"),
    ("Crusher plant", "structure", "polygon", "EXIST. CRUSHER"), ("B7", "structure", "polygon", "EXIST. BUILDING"), ("", "water (candidate)", "polygon", "EXIST. POND"),
    ("HT line", "other", "line", "EXIST. ELECTRIC LINE"), ("", "vegetation", "polygon", "EXIST. TREES"),
    # plans and limits are not what stands on the ground today
    ("Pit limit", "other", "polygon", ""), ("Lease boundary", "other", "polygon", ""), ("Prop. dump", "other", "polygon", ""), ("Unchanged ground", "road / track", "polygon", ""),
    ("Pit 1", "other", "line", ""), ("Stone", "other", "polygon", ""), ("", "unknown", "polygon", ""), ("Pillar A", "marker / reference (unverified)", "point", "")])
def test_what_a_drawn_shape_is_on_the_plan(name, category, kind, row):
    assert F.row_of(name, category, kind) == row


def test_only_accepted_shapes_go_with_their_place_holes_and_width(site):
    ss, _folder, _img = site
    draw(ss, "polygon", ring(300, 300, 600, 600), "Pit 1", holes=[ring(400, 400, 450, 450)])
    road = draw(ss, "line", [[200, 200], [900, 250]], "West road", "road / track")
    draw(ss, "line", [[200, 800], [900, 850]], "Track", "road / track")
    lease = draw(ss, "polygon", ring(100, 100, 1100, 900), "Pit of the owner")
    ss.project.add_feature("polygon", ring(700, 700, 800, 800), name="Pit 2", category="other")            # a draft
    ss.set_setback_kind(road, "public road", 11.0)
    ss.set_setback_kind(lease, "lease boundary")
    got, left = F.drawn(ss, 6.0)
    assert [(q["row"], q["name"], q["width_m"]) for q in got] == [(F.PIT, "Pit 1", None), ("EXIST. ROAD", "West road", 11.0), ("EXIST. ROAD", "Track", 6.0)]
    assert left == ["Pit of the owner"] and len(got[0]["holes"]) == 1
    lo, la = ss.georef().pixel_to_lonlat(300, 300)
    assert min(abs(p[0] - lo) + abs(p[1] - la) for p in got[0]["lonlat"]) < 1e-9


# ------------------------------------------------------------------------------------------------ the folder and the plan maker
def test_the_drawn_shapes_take_the_place_of_the_guessed_ones(maker, site):
    ss, folder, _img = site
    before = SS.folder_state(folder)
    c = F.check(folder)
    assert c["pillars"] == 4 and c["ortho"].endswith("ORTHO.tif") and c["version"] == "stand-in" and c["needs"][0]["status"] == "OK"
    draw(ss, "polygon", ring(300, 300, 600, 600), "Pit 1", holes=[ring(400, 400, 450, 450)])
    draw(ss, "line", [[200, 200], [900, 250]], "West road", "road / track")
    shapes, _left = F.drawn(ss, 6.0)
    shapes.append({"row": "EXIST. OFFICE", "name": "another site", "kind": "area", "lonlat": [[10, 50], [10.001, 50], [10.001, 50.001], [10, 50]], "holes": [], "width_m": None})
    steps = []
    r = F.make(folder, shapes, progress=lambda p, t: steps.append(p))
    got = json.loads(Path(r["out"], "got.json").read_text())
    from shapely.geometry import Polygon
    from pyproj import Transformer
    t = Transformer.from_crs(4326, 32643, always_xy=True)
    true = Polygon([t.transform(*p) for p in shapes[0]["lonlat"]], [[t.transform(*p) for p in h] for h in shapes[0]["holes"]])
    (area, x, y, holes), = got["pit"]
    assert area == pytest.approx(true.area, rel=1e-6) and (x, y) == pytest.approx(true.centroid.coords[0], abs=1e-3) and holes == 1 and got["dump"] == 0
    assert [(f["name"], f["width_m"], f["kind"]) for f in got["features"]] == [("EXIST. ROAD", 6.0, "line")]
    assert r["used"] == ["1 pit(s)", "EXIST. ROAD"] and r["away"] == ["another site"]
    assert [bool(p["kml"]) for p in r["plans"]] == [True, False] and r["plans"][1]["error"] == "no INDEX" and r["plans"][0]["missing"] == ["GRID LINE"]
    # the barrier the plan maker did not find is worked out from the lease line; the file it made says so
    assert [p["barrier"] for p in r["plans"]] == ["added", ""] and "added to 1 of 1 files" in r["notes"][0] and "not read from the drawing" in r["notes"][1] and len(r["notes"]) == 2
    from survey import barrier, overlay
    lease, line = (Polygon([t.transform(*c) for c in q["coords"]]) for q in overlay.read_file(r["plans"][0]["kml"])["features"])
    assert line.exterior.distance(lease.exterior) == pytest.approx(barrier.WIDTH, abs=0.01) and lease.contains(line)
    assert r["summary"].endswith("SUMMARY.docx") and steps == sorted(steps) and steps[-1] > 0.9
    after = SS.folder_state(folder)
    assert {k: v for k, v in after.items() if F.OUTPUT not in str(k)} == before                              # the survey's own files are untouched
    # without leave to use them, the pits are the guessed ones again; the road still goes
    got = json.loads(Path(F.make(folder, shapes, use_drawn=False)["out"], "got.json").read_text())
    assert len(got["pit"]) == 46 and len(got["features"]) == 1
    (folder / "drawn").write_text("")                                                                       # a drawn one stays, but not without a word:
    r = F.make(folder)                                                                                      # here it lies on the lease line itself
    assert r["plans"][0]["barrier"] == "drawn" and len(r["notes"]) == 1 and "as near as 0.0 m" in r["notes"][0]


def test_an_old_plan_in_the_folder_goes_first_and_that_is_said(maker, site):
    ss, folder, _img = site
    (folder / "old.dxf").write_text("x")
    draw(ss, "polygon", ring(300, 300, 600, 600), "Pit 1")
    r = F.make(folder, F.drawn(ss)[0])
    assert r["used"] == [] and any("older plan drawing" in t for t in r["notes"])


def test_a_failure_says_why_and_leaves_nothing_behind(maker, site):
    _ss, folder, _img = site
    for flag, words in (("bad", "^The pillars are 12 km from the drone survey"), ("broken", "The plan maker failed: KeyError")):
        (folder / flag).write_text("")
        with pytest.raises(SurveyError, match=words):
            F.make(folder)
        (folder / flag).unlink()
    assert list((folder / F.OUTPUT).iterdir()) == []
    (maker / "core" / "plan_set.py").write_text("import os\nos._exit(3)\n")
    with pytest.raises(SurveyError, match="stopped before it was done"):
        F.check(folder)
    with pytest.raises(SurveyError, match="Folder not found"):
        F.check(folder / "nowhere")


def test_cancel_stops_the_program_and_takes_its_half_files_away(maker, site):
    _ss, folder, _img = site
    (folder / "slow").write_text("")
    token, beat, when = cad.CancellationToken(), folder / "beat", []

    def cancel():                                                                                         # once it is at work, however long the start takes
        until = time.monotonic() + 60
        while time.monotonic() < until and not (beat.exists() and beat.stat().st_size > 3):
            time.sleep(0.05)
        when.append(time.monotonic())
        token.cancel()
    threading.Thread(target=cancel, daemon=True).start()
    with pytest.raises(cad.CancelledError):
        F.make(folder, token=token)
    assert time.monotonic() - when[0] < 15 and list((folder / F.OUTPUT).iterdir()) == []
    size = beat.stat().st_size
    time.sleep(0.5)
    assert size > 3 and beat.stat().st_size == size                                                       # really stopped, not only left alone


def test_where_the_plan_maker_is(maker, tmp_path, monkeypatch):
    assert F.engine()[0] == maker
    monkeypatch.delenv(F.ENV)
    monkeypatch.setattr(F, "__file__", str(tmp_path / "app" / "survey" / "folderplan.py"))
    with pytest.raises(SurveyError, match="was not found on this PC"):
        F.engine()
    with pytest.raises(SurveyError, match="no core/plan_set.py"):
        F.remember(tmp_path)
    F.remember(maker)
    assert F.engine()[0] == maker.resolve()
    monkeypatch.undo()
    assert F._python_of(tmp_path) is None


# ------------------------------------------------------------------------------------------------ typed figures
def test_typed_figures_join_those_already_kept(tmp_path):
    f = tmp_path / F.OUTPUT / "scheme_values.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"lease": {"ml_no": "1/2000", "tehsil": "T"}, "design": {"face_deg": 70, "bench_h": "3"}, "geology": {"layers": [1]},
                             "years": [{"rom_t": 5, "mineral_t": 5, "floor_rl": 310}]}), encoding="utf-8")
    d = F.save_values(tmp_path, {"ml_no": "", "mineral": "Granite", "area_ha": "4.5"}, {"bench_h": "6"},
                      [{"mineral_t": "70,000", "reject_t": "30000", "ob_t": ""}, {"mineral_t": "80000"}, {}, {}, {}])
    assert d == json.loads(f.read_text(encoding="utf-8")) == F.typed_values(tmp_path)
    assert d["lease"] == {"tehsil": "T", "mineral": "Granite", "area_ha": "4.5"} and d["design"] == {"face_deg": 70, "bench_h": "6"} and d["geology"] == {"layers": [1]}
    assert d["years"] == [{"floor_rl": 310, "rom_t": "100000", "mineral_t": "70000", "reject_t": "30000", "ob_t": "0"},
                          {"rom_t": "80000", "mineral_t": "80000", "reject_t": "0", "ob_t": "0"}]
    for bad, words in (([{"mineral_t": "many"}], "Year 1, Mineral"), ([{}, {"mineral_t": "5"}], "year before it"), ([{"ob_t": "5"}], "type the mineral too"),
                       ([{"mineral_t": "-4"}], "not a number")):
        with pytest.raises(SurveyError, match=words):
            F.save_values(tmp_path, {}, {}, bad)
    assert F.typed_values(tmp_path) == d
    # only what was changed is written: the rest may have been typed in the other window meanwhile
    d = F.save_values(tmp_path, {"village": "V"}, {}, None)
    assert d["lease"] == {"tehsil": "T", "mineral": "Granite", "area_ha": "4.5", "village": "V"} and len(d["years"]) == 2 and d["design"]["bench_h"] == "6"


def test_the_plan_makers_own_window_is_started_from_its_folder(maker, tmp_path):
    with pytest.raises(SurveyError, match="no app.py"):
        F.open_window()
    (maker / "app.py").write_text("import core.plan_set, os\nopen('started', 'w').write(os.getcwd())\n")
    assert F.open_window().wait(30) == 0 and (maker / "started").read_text() == str(maker)


# ------------------------------------------------------------------------------------------------ the page
def test_the_page_from_the_folder_to_a_layer_on_the_photo(maker, site, shell, monkeypatch):  # noqa: F811
    from tkinter import filedialog
    ss, folder, img = site
    project = ss.project.path
    draw(ss, "polygon", ring(300, 300, 600, 600), "Pit 1")
    draw(ss, "polygon", ring(300, 300, 900, 800), "Pit limit")
    ss.close()
    a, p = shell.app, shell.pages["survey_folder"]
    _show(a)
    try:
        shell.show("survey_folder")
        assert shell.primary_btn.cget("text") == "Choose the survey folder…" and "Nothing made yet" in p.head.cget("text")
        monkeypatch.setattr(filedialog, "askdirectory", lambda **k: str(folder))
        shell._primary()
        _pump(a)
        assert p.needs.item(p.needs.get_children()[0], "values")[:2] == ("Lease pillars", "✓ found") and "⚠ a note" in p.folder_lbl.cget("text")
        assert "Nothing is drawn" in p.drawn_lbl.cget("text") and shell.primary_btn.cget("text") == "Make the plans and KML files"
        shell.open_survey_image(str(img), project_path=str(project))
        _pump(a)
        shell.show("survey_folder")
        assert "EXIST. PIT: 1 (Pit 1)" in p.drawn_lbl.cget("text") and "Pit limit" in p.drawn_lbl.cget("text").split("Not used")[1]
        p.vars["ml_no"].set("7/2001")
        p.years[0]["mineral_t"].set("lots")
        shell._primary()
        assert "Year 1, Mineral" in shell.boxes["error"][-1][1] and not a.busy
        p.years[0]["mineral_t"].set("50000")
        F.save_values(folder, {"village": "typed in the other window"}, {}, None)
        shell._primary()
        _pump(a)
        assert F.typed_values(folder)["lease"] == {"ml_no": "7/2001", "village": "typed in the other window"} and "From the photo: 1 pit(s)" in p.head.cget("text")
        rows = [p.plans.item(q, "values") for q in p.plans.get_children()]
        assert rows[0][0] == "Surface Plan" and "✓ made; 7.5 m barrier added; nothing drawn for: GRID LINE" in rows[0][2] and "✗ no INDEX" in rows[1][2]
        assert "Type the EC limit." in p.todo.cget("text") and str(p.after[3].cget("state")) == "disabled" and str(p.after[4].cget("state")) == "normal"
        assert "✓" in shell.nav_buttons["survey_folder"].cget("text")
        p.show_on_photo()
        _pump(a)
        assert shell.current == "survey_map" and [o["name"] for o in shell.survey.overlays()] == ["S.kml"] and shell.survey.overlays()[0]["coverage"]
        # files made before: the barrier goes into copies, and the page says into which
        from survey import barrier
        shell.show("survey_folder")
        p.barrier_out, old = "", folder / "older.kml"
        monkeypatch.setattr(filedialog, "askopenfilenames", lambda **k: ())
        p.add_barrier()
        assert not a.busy
        old.write_text(Path(p.result["plans"][0]["kml"]).read_text().split("<Folder>")[0].rstrip() + "</Document></kml>")
        monkeypatch.setattr(filedialog, "askopenfilenames", lambda **k: (str(old),))
        text = old.read_text()
        p.add_barrier()
        _pump(a)
        assert "added to 1 of 1 files" in p.barrier_lbl.cget("text") and str(p.barrier_btn.cget("state")) == "normal" and old.read_text() == text
        assert barrier.NAME in (folder / barrier.COPIES / "older.kml").read_text() and p.barrier_out == str(folder / barrier.COPIES)
        # a folder that lacks the heights cannot be started, and a failure is shown in the maker's own words
        (folder / "DTM.tif").unlink()
        shell.show("survey_folder")
        p.vars["district"].set("typed and not saved yet")
        p.look_again()
        _pump(a)
        assert p.vars["district"].get() == F.typed_values(folder)["lease"]["district"] == "typed and not saved yet"
        assert shell.primary_btn.cget("text") == "Look at the folder again" and "still missing" in a.status.get()
        (folder / "DTM.tif").write_bytes(b"")
        (folder / "bad").write_text("")
        shell._primary()
        _pump(a)
        shell._primary()
        _pump(a)
        before = len(shell.boxes["error"])
        shell._primary()
        _pump(a)
        assert "12 km from the drone survey" in shell.boxes["error"][-1][1] and len(shell.boxes["error"]) == before + 1              # said once
        _resize(a, *a.wm_minsize())
        for name in ("survey_folder", "advanced"):                                                        # the longer menu still fits the smallest window
            b = shell.nav_buttons[name]
            assert b.winfo_ismapped() and b.winfo_rooty() + b.winfo_height() <= a.winfo_rooty() + a.winfo_height() + 1, name

        def inside(w):
            return [c for q in w.winfo_children() for c in [q, *inside(q)]]
        small = [(str(c.cget("text")), c.winfo_ismapped(), c.winfo_width(), c.winfo_reqwidth()) for c in inside(p._scroll_canvas)      # Tk hides or cuts what
                 if c.winfo_class() in ("TButton", "TCheckbutton") and not (c.winfo_ismapped() and c.winfo_width() >= c.winfo_reqwidth())]   # does not fit
        assert not small, small
    finally:
        a.withdraw()
        a.attributes("-alpha", 1.0)
        p.folder, p.found, p.result = "", None, None


def test_the_page_suggests_and_only_what_is_accepted_is_used(maker, tmp_path, shell, monkeypatch):  # noqa: F811
    """Folder -> photo with the lease line and the suggested pit -> accept -> plans, and what was judged stays judged."""
    import numpy as np
    import rasterio
    from pyproj import Transformer
    from survey import roads
    folder, (x0, y0) = tmp_path / "lease 2", (500000.0, 2800000.0)
    folder.mkdir()
    SS.geotiff(folder / "ORTHO.tif", width=800, height=600, transform=rasterio.transform.from_origin(x0, y0, 0.5, 0.5))
    y, x = np.mgrid[0:300, 0:400] + 0.5
    side = np.minimum.reduce([x - 120, 240 - x, y - 100, 190 - y])                                         # a pit of 120 x 90 m with steep sides
    with rasterio.open(folder / "DTM.tif", "w", driver="GTiff", width=400, height=300, count=1, dtype="float32", crs="EPSG:32643",
                       transform=rasterio.transform.from_origin(x0, y0, 1, 1)) as ds:
        bund = np.where((abs(y - 225) > 3.5) & (abs(y - 225) < 5), 0.7, 0)                                 # and a road south of it, 8 cells wide, from edge to edge
        ds.write((300 + 0.01 * x - np.clip(side * 2, 0, 9) + bund).astype("float32"), 1)
    t = Transformer.from_crs(32643, 4326, always_xy=True)
    ll = [t.transform(x0 + u, y0 - v) for u, v in ((50, 50), (350, 50), (350, 250), (50, 250))]
    (folder / "pillars.csv").write_text("name,lat,lon\n" + "\n".join(f"{n},{la:.9f},{lo:.9f}" for n, (lo, la) in zip("ABCD", ll)), encoding="utf-8")
    (folder / "line.txt").write_text(" ".join(f"{lo:.9f},{la:.9f}" for lo, la in ll), encoding="utf-8")
    a, p = shell.app, shell.pages["survey_folder"]
    _show(a)
    try:
        shell.show("survey_folder")
        p.look(str(folder))
        _pump(a)
        assert "disabled" in str(p.again_btn.cget("state"))
        p.open_photo()
        _pump(a)
        project = shell.survey.project
        assert shell.boxes["error"] == []
        assert [f.name for f in project.features()] == ["Lease boundary", "Pillar A", "Pillar B", "Pillar C", "Pillar D", "Pit 1", "Road 1"]
        assert "The lease line through 4 pillars was drawn" in a.status.get() and "1 pit and 1 road suggested as drafts" in a.status.get()
        assert shell.current in ("survey", "survey_map") and shell.boxes["error"] == []
        shell.show("survey_folder")
        rows = {p.drafts.item(u, "values")[0]: u for u in p.drafts.get_children()}
        assert len(rows) == 7 and "Still drafts, so not used: Pit 1, Road 1" in p.drawn_lbl.cget("text") and "Pillar A" not in p.drawn_lbl.cget("text")
        p.drafts.selection_set([rows["Pit 1"]])
        p.show_shape()
        assert shell.current == "survey_map" and shell.pages["survey_map"].selected == rows["Pit 1"]
        shell.show("survey_folder")
        p.drafts.selection_set(list(rows.values()))
        a.update()
        p.judge("accepted")
        assert project.counts()["accepted"] == 7 and "EXIST. PIT: 1 (Pit 1)\nEXIST. ROAD: 1 (Road 1)" in p.drawn_lbl.cget("text") and "drafts" not in p.drawn_lbl.cget("text")
        project.undo()
        assert project.counts()["draft"] == 7                                                             # one step
        project.redo()
        shell._primary()
        _pump(a)
        assert "From the photo: 1 pit(s)" in p.head.cget("text")
        got = json.loads(Path(p.result["out"], "got.json").read_text())
        assert len(got["pit"]) == 1 and got["pit"][0][0] == pytest.approx(120 * 90, rel=0.05)
        (way,) = got["features"]                                                                          # the road, as wide as the heights show it
        assert (way["name"], way["kind"], way["width_m"]) == ("EXIST. ROAD", "line", pytest.approx(8, abs=0.6)) and way["coords"][0][1] == pytest.approx(y0 - 225, abs=2)
        # opened again: nothing is drawn twice; asked again: the accepted pit is known
        p.open_photo()
        _pump(a)
        assert len(shell.survey.project.features()) == 7
        shell.show("survey_folder")
        p.suggest()
        _pump(a)
        assert "2 already drawn" in a.status.get() and len(shell.survey.project.features()) == 7 and shell.boxes["error"] == []
        # heights that are too coarse for roads do not cost the pit
        project = shell.survey.project
        project.delete(rows["Pit 1"])
        monkeypatch.setattr(roads, "COARSEST_M", 0.9)
        p.suggest()
        _pump(a)
        assert "1 pit suggested as drafts" in a.status.get() and "Roads are not suggested here" in a.status.get() and shell.boxes["error"] == []
        assert [f.name for f in project.features()][-2:] == ["Road 1", "Pit 1"]
    finally:
        a.withdraw()
        a.attributes("-alpha", 1.0)
        p.folder, p.found, p.result = "", None, None


# ------------------------------------------------------------------------------------------------ the real program, where it is
@pytest.mark.skipif(not os.environ.get(F.ENV), reason=f"{F.ENV} does not name the folder of MinePlan Generator")
def test_with_the_real_plan_maker(tmp_path, monkeypatch):
    import numpy as np
    import rasterio
    from pyproj import Transformer
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    folder, (x0, y0) = tmp_path / "lease", (500000.0, 2800000.0)
    folder.mkdir()
    y, x = np.mgrid[0:800, 0:800] * 0.5
    z = 300 + 6 * np.sin(x / 25) * np.cos(y / 30)                                                         # uneven ground, no pit in it
    with rasterio.open(folder / "SITE_DTM.tif", "w", driver="GTiff", width=800, height=800, count=1, dtype="float32", crs="EPSG:32643",
                       transform=rasterio.transform.from_origin(x0, y0 + 400, 0.5, 0.5)) as ds:
        ds.write(z.astype("float32"), 1)
    t = Transformer.from_crs(32643, 4326, always_xy=True)
    ll = lambda pts: [list(t.transform(x0 + a, y0 + b)) for a, b in pts]
    (folder / "pillar_coordinates.csv").write_text("Pillar,Latitude,Longitude\n" + "\n".join(
        f"{n},{la:.9f},{lo:.9f}" for n, (lo, la) in zip("ABCD", ll([(80, 80), (320, 80), (320, 320), (80, 320)]))), encoding="utf-8")
    pit = [(150, 150), (250, 150), (250, 230), (150, 230)]
    shapes = [dict(row=F.PIT, name="Pit 1", kind="area", lonlat=ll([*pit, pit[0]]), holes=[], width_m=None),
              dict(row="EXIST. ROAD", name="Road", kind="line", lonlat=ll([(100, 100), (300, 110)]), holes=[], width_m=6)]
    r = F.make(folder, shapes)
    assert r["used"] == ["1 pit(s)", "EXIST. ROAD"] and r["plans"][0]["title"] == "SURFACE PLAN" and r["plans"][0]["kml"] and r["summary"]
    from survey import overlay
    feats = overlay.read_file(r["plans"][0]["kml"])["features"]
    from shapely.geometry import Polygon
    back = Transformer.from_crs(4326, 32643, always_xy=True)
    want = Polygon([(x0 + a, y0 + b) for a, b in pit])
    rings = [Polygon([back.transform(*p[:2]) for p in f["coords"]]) for f in feats if f["kind"] == "polygon"]
    assert sum(1 for q in rings if q.hausdorff_distance(want) < 0.1) == 1                                 # where it was drawn, and once
    assert sum(1 for f in feats if f["kind"] == "polygon" and f["name"].startswith(("PIT-", "DUMP-"))) == 1  # not those the heights would give
