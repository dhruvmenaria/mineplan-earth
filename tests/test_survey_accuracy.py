"""The accuracy check (survey.accuracy, survey.accuracysheet): surveyors' lists of many kinds are read right or refused in words, errors put into made-up
ground come out as they were put in and are called what they are, ordinary scatter raises no alarm, nothing is left out silently, and the report's text
stays on the paper."""
from __future__ import annotations

import io
import math
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from shapely.geometry import box  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from survey import accuracy as A  # noqa: E402
from survey import accuracysheet as R  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey.raster import SurveyError  # noqa: E402
from test_survey_terrain import X0, Y0, at, dem, grid  # noqa: E402

NAMES = (("mine", "Name of mine"), ("holder", "Lease holder"), ("purpose", "Purpose"), ("survey_date", "Date of survey"))
THREE = [(X0 + 10.5, Y0 - 20.25, 300.1), (X0 + 100.123, Y0 - 50.5, 299.9), (X0 + 110, Y0 - 100, 300.0)]


@pytest.fixture()
def flat(tmp_path):
    x, _y = grid()
    return T.inspect_dem(dem(tmp_path / "flat.tif", 300 + 0 * x), "DTM", "EGM96")


def given(err, x=None, y=None, limit=0.10, own=0.02, role=A.INDEPENDENT, datum="EGM96", kind="DTM", **k):
    """The result for points whose file is out by err (one value a point)."""
    n = len(err)
    x = np.linspace(0, 200, n) if x is None else x
    y = (np.arange(n) * 77.0) % 200 if y is None else y
    pts = [dict(name=f"P{i}", x=float(a), y=float(b), z=300.0, file=300.0 + float(e), why="", slope=0.01, rough=0.01, use=True, reason="", code="") | k.get(f"P{i}", {})
           for i, (a, b, e) in enumerate(zip(x, y, err))]
    return A.judge(dict(points=pts, typed=dict(datum=datum, role=role, own=own, limit=limit), dem=dict(name="f.tif", kind=kind, datum="EGM96", cell=[0.5, 0.5])))


def said(j):
    return " ".join(j["notes"])


# ------------------------------------------------------------------------------------------------ the list
def _dms(v, letter):
    d = int(v)
    m = int((v - d) * 60)
    return f"{d}°{m}'{((v - d) * 60 - m) * 60:.6f}\"\"{letter}"


def _xlsx(rows):
    b, shared, body = io.BytesIO(), [], ""
    for i, r in enumerate(rows, 1):
        body += f'<row r="{i}">'
        for k, v in enumerate(r):
            if isinstance(v, str) and v:
                shared.append(v)
                body += f'<c r="{chr(65 + k)}{i}" t="s"><v>{len(shared) - 1}</v></c>'
            elif v != "":
                body += f'<c r="{chr(65 + k)}{i}"><v>{v!r}</v></c>'
        body += "</row>"
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
    return b.getvalue()


def _lonlat():
    from pyproj import Transformer
    t = Transformer.from_crs(32643, 4326, always_xy=True)
    return [(*t.transform(a, b), c) for a, b, c in THREE]


def test_surveyors_lists_of_many_kinds_are_read_right(flat, tmp_path):
    ll, row = _lonlat(), lambda sep, f: "\n".join(sep.join(str(v) for v in f(i, *p)) for i, p in enumerate(THREE))
    lists = {
        "point, east, north, height": (row(",", lambda i, a, b, c: (f"A{i}", a, b, c, "GCP")), ""),
        "north before east": (row(",", lambda i, a, b, c: (f"A{i}", b, a, c)), ""),
        "spaces": (row("   ", lambda i, a, b, c: (f"A{i}", a, b, c)), ""),
        "no names, tabs": (row("\t", lambda i, a, b, c: (a, b, c)), ""),
        "names are numbers": (row(";", lambda i, a, b, c: (i + 1, a, b, c)), ""),
        "titles above the heads": ("Survey of the mine,,,,,\n,,,,,\nS.No.,Point ID,Easting (m),Northing (m),Elevation (MSL),Remarks\n"
                                   + row(",", lambda i, a, b, c: (i, f"A{i}", a, b, c, "road")), ""),
        "x is north": ("Name,X,Y,RL\n" + row(",", lambda i, a, b, c: (f"A{i}", b, a, c)), ""),
        "commas between lakhs": ("P,E,N,H\n" + row(",", lambda i, a, b, c: (f"A{i}", f'"5,00,{a - 500000:07.3f}"', f'"26,99,{b - 2699000:07.3f}"', c)), ""),
        "both kinds of position": ("P,Latitude,Longitude,Easting,Northing,MSL height,Geoid height\n"
                                   + "\n".join(f"A{i},{b},{a},{e},{n},{z},-60" for i, ((a, b, _), (e, n, z)) in enumerate(zip(ll, THREE))), ""),
        "degrees": ("P,Lat,Long,RL\n" + "\n".join(f"A{i},{b:.9f},{a:.9f},{c}" for i, (a, b, c) in enumerate(ll)), "4326"),
        "degrees without heads": ("\n".join(f"A{i},{b:.9f},{a:.9f},{c}" for i, (a, b, c) in enumerate(ll)), "EPSG:4326"),
        "degrees, minutes, seconds": ("P,Latitude,Longitude,Height\n" + "\n".join(f'A{i},"{_dms(b, "N")}","{_dms(a, "E")}",{c}' for i, (a, b, c) in enumerate(ll)), "EPSG:4326"),
    }
    for name, (text, crs) in lists.items():
        for enc in ("utf-8-sig", "utf-16"):
            p = tmp_path / "list.csv"
            p.write_bytes(text.encode(enc))
            r = A.read_points(p, flat, crs)
            assert [(q["x"], q["y"], q["z"]) for q in r["points"]] == [pytest.approx(t, abs=2e-3) for t in THREE], name
            if name != "no names, tabs":
                assert [q["name"][-1] for q in r["points"]] in (["0", "1", "2"], ["1", "2", "3"]), name
        swapped = any("the other way round" in q for q in r["notes"])
        assert swapped == (name in ("north before east", "x is north", "degrees without heads")), name
    p = tmp_path / "list.xlsx"
    p.write_bytes(_xlsx([["List"], [], ["S.No", "GCP ID", "Easting", "Northing", "", "Elevation"]] + [[i + 1, f"G{i}", a, b, "", c] for i, (a, b, c) in enumerate(THREE)]))
    r = A.read_points(p, flat)
    assert [(q["name"], q["x"], q["z"]) for q in r["points"]] == [(f"G{i}", pytest.approx(a), c) for i, (a, _b, c) in enumerate(THREE)]


def test_lists_that_cannot_be_right_are_refused_in_words(flat, tmp_path):
    ll = _lonlat()
    degrees = "\n".join(f"A{i},{b:.9f},{a:.9f},{c}" for i, (a, b, c) in enumerate(ll))
    for text, crs, why in (("", "", "is empty"), ("hello\nworld a b", "", "Name them in its first line"), ("P,Lat,Long,RL\n" + degrees, "", "Type its coordinate system first"),
                           ("P,E,N,Ellipsoidal height,MSL height\nA,500010,2699990,240,300", "", "more than one height column"),
                           ("P,E,N,H\nA,400000,2600000,300", "", "None of the points lies on flat.tif"), ("P;E;N;H\nA;500010,5;2699990,5;300,1", "", "use a dot for decimals"),
                           ("P,E,N,H\nA,500010,2699990,300", "4326", "no latitude and longitude columns"), ("P,E,N,H\nA,500010,2699990,300", "nonsense", "not a coordinate reference system"),
                           ("a\x00b,1,2,3", "", "not a text file")):
        p = tmp_path / "list.csv"
        p.write_text(text, encoding="utf-8")
        with pytest.raises(SurveyError, match=re.escape(why)):
            A.read_points(p, flat, crs)
    for name, raw in (("old.xls", b"\xd0\xcf\x11\xe0aaaa"), ("broken.xlsx", b"PK\x03\x04rubbish")):
        (tmp_path / name).write_bytes(raw)
        with pytest.raises(SurveyError, match="Excel"):
            A.read_points(tmp_path / name, flat)
    with pytest.raises(SurveyError, match="No file"):
        A.read_points(tmp_path / "none.csv", flat)
    # lines that cannot be read are counted and named, repeated ones used once
    p.write_text("P,E,N,H\n" + "\n".join(f",{a},{b},{c}" for a, b, c in THREE + THREE[:1]) + "\nA9,xx,5,3\nA8,,,\nA7,500010,2699990,\n", encoding="utf-8")
    r = A.read_points(p, flat)
    assert len(r["points"]) == 3 and "3 of the 7 lines" in r["notes"][1] and "line 6" in r["notes"][1] and "used once: 1" in r["notes"][0]
    p.write_text("P,E,N,H\n" + "A,500010,2699990,300\n" * (A.MAX_POINTS + 1), encoding="utf-8")
    with pytest.raises(SurveyError, match="at most"):
        A.read_points(p, flat)


# ------------------------------------------------------------------------------------------------ the file at the points
def test_levels_and_the_ground_round_the_points(tmp_path):
    x, y = grid()
    z = 300 + 0.05 * x + 3.0 * (y > 80)                                              # even slope, a 3 m step at y = 80
    z[(x > 100) & (y < 20)] = -10000.0
    z += 0.4 * x * ((y > 40) & (y < 60)) - 0.4 * 50 * ((y > 40) & (y < 60))          # a steep band
    d = T.inspect_dem(dem(tmp_path / "d.tif", z), "DTM", "EGM96")
    p = lambda name, a, b: dict(name=name, x=X0 + a, y=Y0 - b, z=300.0, code="")
    even, step, steep, hole, off = A.measure(d, [p("even", 20.3, 20.7), p("step", 30, 78.5), p("steep", 30.2, 50), p("hole", 110, 10), p("off", 500, 10)])
    assert even["file"] == pytest.approx(300 + 0.05 * 20.3, abs=1e-3) and even["slope"] == pytest.approx(0.05, abs=1e-3) and A.awkward(even) == ""
    assert A.awkward(step) == "near a step or edge" and A.awkward(steep) == "on steep ground" and steep["slope"] == pytest.approx(0.45, abs=0.01)
    assert (hole["file"], hole["why"]) == (None, A.NO_HEIGHT) and (off["file"], off["why"]) == (None, A.NOWHERE)
    j = A.judge(dict(points=[even, step, steep, hole, off], typed=dict(datum="EGM96", role=A.INDEPENDENT, own=None, limit=None), dem=d.to_dict()))
    assert j["n"] == 3 and len(j["lost"]) == 2 and "hole" in said(j) and "off" in said(j) and "2 of the points lie on steep ground" in said(j)


# ------------------------------------------------------------------------------------------------ the figures
def test_the_figures_against_a_check_by_hand():
    e = [0.03, -0.01, 0.05, 0.01, -0.04]
    j = given(e, limit=0.1, own=0.02)
    s = j["stats"]
    assert s["mean"] == pytest.approx(0.008) and s["median"] == pytest.approx(0.01) and s["rmse"] == pytest.approx(math.sqrt(sum(v * v for v in e) / 5))
    assert s["sd"] == pytest.approx(np.std(e, ddof=1)) and (s["low"], s["high"]) == pytest.approx((-0.04, 0.05)) and j["total"] == pytest.approx(math.hypot(s["rmse"], 0.02))
    assert j["verdict"] == A.OK and j["upto"] > j["total"] and "ONLY 5 points" in said(j)
    assert given(e, limit=0.03)["verdict"] == A.OUT and given(e, limit=None)["verdict"] is None and given(e[:4], limit=0.1)["verdict"] == A.OPEN


def test_what_is_wrong_with_a_file_is_called_by_its_name():
    rng = np.random.default_rng(5)
    x, y = rng.uniform(0, 200, 40), rng.uniform(0, 200, 40)
    e = rng.normal(0, 0.02, 40)
    assert given(e, x, y)["notes"] == []                                             # 40 good points, all stated: nothing to say
    t = said(given(e + 0.06, x, y))
    assert "too high: not chance" in t and "a quarter of your limit" in t and "different zeros" not in t
    j = given(e - 62.0, x, y)
    assert j["constant"] == pytest.approx(-62, abs=0.02) and re.search(r"about 6[12]\.\d\d m too low", said(j)) and "different zeros" in said(j) and not j["bad"] and j["verdict"] == A.OUT
    assert "the length of the pole" in said(given(e + 2.0, x, y))
    t = said(given(e + 0.0015 * (y - 100), x, y))
    assert re.search(r"about 1[3-7] cm every 100 m: the file gets too high towards the north\.", t) and "bowl" not in t
    t = said(given(e + 2e-5 * ((x - 100) ** 2 + (y - 100) ** 2), x, y))
    assert "bends like a bowl" in t and "its middle lies about" in t and "too low" in t and "tilted" not in t
    t = said(given(e + 2e-5 * ((x - 100) ** 2 + (y - 100) ** 2) + 0.004 * x, x, y))
    assert "bends like a bowl" in t and "towards the east" in t                      # both at once
    e[7] = 1.2
    j = given(e, x, y, limit=None)
    assert j["bad"] == ["P7"] and "P7 (+1.20 m)" in said(j) and "far beyond the scatter" in said(j) and j["stats"]["n"] == 40       # named, not dropped
    assert "more than three times your limit" in said(given(e, x, y))


def test_ordinary_scatter_raises_no_alarm():
    """400 honest files: hardly any is called bad, and the 'may be up to' figure covers the true error about as often as it should."""
    rng, seen = np.random.default_rng(1), dict(bad=0, tilt=0, bowl=0, mean=0, covered=0)
    for _ in range(400):
        n = int(rng.integers(5, 60))
        j = given(rng.normal(0, 0.05, n), rng.uniform(0, 300, n), rng.uniform(0, 300, n), limit=None, own=None)
        t = said(j)
        seen = {k: seen[k] + v for k, v in dict(bad=bool(j["bad"]), tilt="tilted" in t, bowl="bowl" in t, mean="On average" in t, covered=j["upto"] >= 0.05).items()}
    assert max(seen[k] for k in ("bad", "tilt", "bowl", "mean")) <= 12 and 370 <= seen["covered"] <= 398, seen


def test_points_left_out_and_points_that_prove_nothing_are_said():
    e = np.r_[np.full(9, 0.02), 0.5]
    j = given(e, P9=dict(use=False, reason="a heap was moved"))
    assert j["n"] == 9 and j["every"]["n"] == 10 and j["stats"]["rmse"] == pytest.approx(0.02) and j["every"]["rmse"] == pytest.approx(math.sqrt(np.mean(e ** 2)))
    assert "P9 (+50 cm): a heap was moved. With it the RMSE is 16 cm" in said(j)
    assert "NOT how good it is elsewhere" in said(given(e, role=A.CONTROL)) and "NOT an independent check" in A.line(given(e, role=A.CONTROL))
    assert "not stated whether these points were used" in said(given(e, role="")) and "not stated whether independent" in A.line(given(e, role=""))
    assert "9 independent points" in A.line(j) and "within the limit of 10 cm" in A.line(j)
    t = said(given(e, datum="", own=None))
    assert "height reference of the points is not stated" in t and "own error is not in the figures" in t
    assert "two references (points: MSL; file: EGM96)" in said(given(e, datum="MSL")) and "at least twice as exact" in said(given(e, own=0.08))
    assert "under a tree" in said(given(e, kind="DSM"))
    none = given([0.1, 0.1], P0=dict(file=None, why=A.NOWHERE), P1=dict(file=None, why=A.NO_HEIGHT))
    assert none["stats"] is None and none["verdict"] is None and "NOT CHECKED" in A.line(none) and "NOT CHECKED" in A.line(None)


def test_what_it_means_for_the_volumes():
    j = given(np.r_[np.full(6, 0.05), np.full(6, 0.07)], x=np.tile([10.0, 90.0, 50.0], 4), y=np.repeat([10.0, 90.0, 50.0, 30.0], 3), own=None)
    near, far = A.areas(j, [("Pit", box(20, 20, 80, 80)), ("Far dump", box(500, 500, 600, 600))])
    assert near["mean_m3"] == pytest.approx(0.06 * 3600) and near["rmse_m3"] == pytest.approx(j["stats"]["rmse"] * 3600) and near["inside"] == 2 and near["share"] == 1
    assert far["share"] == 0 and "Far dump" in A.beyond([near, far]) and "Pit" not in A.beyond([near, far])


def test_control_points_as_the_procedure_counts_them():
    assert [A.control_points(ha * 1e4) for ha in (4, 99, 100, 278, 478)] == [4, 4, 5, 14, 24]      # 278 ha and 478 ha are the procedure's own examples


# ------------------------------------------------------------------------------------------------ the report, the layers, the CSV
def facts(j, **k):
    return dict(dict(result=j, list=dict(name="points.csv", crs="EPSG:32643", how="east = E, north = N, height = RL", notes=[]), typed=dict(datum="EGM96"), when="26-12-2026", sheet={},
                     names=NAMES, shapes=[("Final pit", box(20, 20, 120, 120))], lease=box(0, 0, 200, 200), lease_m2=4e4), **k)


def flat_text(data):
    return " ".join(" ".join(w for p in R.text_pages(data) for w in p.words).split())


def test_the_report_says_what_was_found_and_what_was_asked():
    rng = np.random.default_rng(2)
    t = flat_text(facts(given(np.tile([0.08, -0.08], 6), P3=dict(use=False, reason="on a car"))))
    for q in ("How good the heights are", "At 11 points the file is out by", "within the stated limit of 10 cm, but with so few points the true figure may be up to", "on a car",
              "With the points left out", "Final pit", "stated: NOT used to make the file", "at least 4 for the 4.0 ha", "names no limit for the error", "Only heights were checked",
              "Not stated for this report: name of mine, lease holder, purpose, date of survey"):
        assert q in t, q
    many = flat_text(facts(given(np.tile([0.095, -0.095], 60))))
    assert "within the stated limit of 10 cm, but the true figure may be up to" in many and "so few" not in many
    assert "step 5" not in t and "step 9" not in t                                  # the reader does not have the app
    assert "MORE than the stated limit" in flat_text(facts(given(rng.normal(0, 0.3, 40)))) and "NOT MET" in flat_text(facts(given(rng.normal(0, 0.03, 40), role=A.CONTROL)))
    assert "No limit was stated" in flat_text(facts(given([0.01] * 6, limit=None))) and "too few to judge" in flat_text(facts(given([0.01] * 3)))
    t = flat_text(facts(given([0.1], P0=dict(file=None, why=A.NOWHERE)), shapes=[], lease=None, lease_m2=None))
    assert "Nothing can be said" in t and "Not known." in t


def test_all_text_stays_on_the_paper(tmp_path):
    from matplotlib.backends.backend_pdf import PdfFile, RendererPdf
    from survey import planreport as P
    rng, long = np.random.default_rng(3), "Averyveryverylongnamewithoutanyspace" * 4
    n = 300
    j = given(rng.normal(0, 0.05, n), rng.uniform(0, 900, n), rng.uniform(0, 500, n), P1=dict(name=long, code=long), P2=dict(use=False, reason="$x$ " + "a long reason " * 30))
    j["dem"]["name"] = long
    data = facts(j, sheet=dict(mine=long * 5, holder="$a$ $b^", purpose="P " * 800), shapes=[(long, box(0, 0, 300, 300))] + [(f"House {i}", box(i * 20, 0, i * 20 + 9, 9)) for i in range(24)],
                 list=dict(name=long, crs="EPSG:32643", how="how " * 60, notes=["NOT READ " * 40]))
    pages, pdf = R.text_pages(data), RendererPdf(PdfFile(io.BytesIO()), 72, P.H / 25.4, P.W / 25.4)
    for no, q in enumerate(pages):
        put = []
        for t in q.ax.texts:
            if not t.get_text():
                continue
            w = pdf.get_text_width_height_descent(t.get_text(), t.get_fontproperties(), False)[0] * 25.4 / 72
            (x, y), right = t.get_position(), t.get_ha() == "right"
            x0 = x - w if right else x
            assert x0 >= P.SIDE - 0.1 and x0 + w <= P.W - P.SIDE + 0.6 and 10 < y < P.H - 10 and not t.get_parse_math(), (no, t.get_text())
            put.append((x0, y, x0 + w, y + 0.25 * t.get_fontsize(), t.get_text()))
        over = [(a[4], b[4]) for i, a in enumerate(put) for b in put[:i] if a[0] < b[2] - 0.1 and b[0] < a[2] - 0.1 and a[1] < b[3] and b[1] < a[3]]
        assert over == [], (no, over[:3])
    # in the picture no figure stands on another, and the largest error has its figure
    ax = next(a for q in pages for a in q.fig.axes[1:])
    x0, x1 = ax.get_xlim()
    k, boxes = ax.get_position().width * P.W / (x1 - x0), []
    for t in ax.texts:
        w = pdf.get_text_width_height_descent(t.get_text(), t.get_fontproperties(), False)[0] * 25.4 / 72
        (x, y) = t.get_position()
        boxes.append(((x - x0) * k - w / 2, y * k, (x - x0) * k + w / 2, y * k + 0.25 * t.get_fontsize(), t.get_text()))
    assert len(boxes) > 60 and [(a[4], b[4]) for i, a in enumerate(boxes) for b in boxes[:i] if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]] == []
    worst = max((p for p in j["points"]), key=lambda p: abs(p["diff"]))
    assert f"{100 * worst['diff']:+.0f}".replace("-", "−") in {t.get_text() for t in ax.texts}
    out, info = R.write(tmp_path / "a", data)
    raw = out.read_bytes()
    assert out.name == "a.pdf" and len(re.findall(rb"/Type /Page\b", raw)) == len(info) == len(pages) and list(tmp_path.iterdir()) == [out]


def test_layers_and_csv(flat):
    j = given([0.05, -0.05, 0.02, 0.3, 0.1], P3=dict(use=False, reason="a tree"), P4=dict(file=None, why=A.NO_HEIGHT))
    got = R.layers(j, flat, "points.csv")
    assert [(q["name"].split(" (")[0], len(q["features"])) for q in got] == [("Height file too high", 2), ("Height file too low", 1), ("Points not counted", 2)]
    assert got[0]["features"][0]["name"] == "P0: +5.0 cm" and all(q["format"] == "POINTS" and q["crs"] == flat.crs_wkt for q in got) and len({q["colour"] for q in got}) == 3
    head, rows = R.csv_rows(j)
    assert head[5:8] == ["file_m", "difference_m", "counted"] and [q[7] for q in rows[:5]] == ["yes", "yes", "yes", "no", "no"] and "a tree" in rows[3][8]
    assert next(q for q in rows if q[1] == "RMSE")[6] == pytest.approx(j["stats"]["rmse"]) and rows[-1][0] == "NOTE"


def test_the_other_reports_say_whether_the_heights_were_checked():
    from survey import comparesheet, planreport
    from test_survey_compare import AREAS, NEW, OLD, facts as two, flat as joined, said as pages
    assert planreport.A is A and "Checked against measured points" in Path(comparesheet.__file__).read_text(encoding="utf-8")
    side = {"name": "a.tif", "kind": "DTM", "datum": "EGM96", "date": OLD}
    zero = dict(dug_m3=0.0, put_m3=0.0, sure_m3=None, all_net_m3=0.0, changed_m2=0.0, area_m2=1e4, missing_m2=0.0, deepest_m=0.0, highest_m=0.0, have_m2=1e4)
    r = dict(earlier=side, later=dict(side, date=NEW), days=151, cell_m=0.5, limit_m=0.1, typed_limit=True, shift_m=None, noise_m=None, spread_m=None, blocks=0, unchanged_m2=0.0, rows=[],
             whole=zero, rest=None, places=[], place_count=0, notes=[], plan=None, plan_words=[])
    assert AREAS and joined(pages(two({"record": r}))).count("NOT CHECKED against points measured on the ground") == 2
    t = joined(pages(two({"record": r}, accuracy=[given([0.03] * 6), None])))
    assert "at 6 independent points" in t and t.count("NOT CHECKED against") == 1


def test_a_point_on_made_up_heights_and_a_wrong_number_in_the_list_are_explained(tmp_path):
    """Both from a real list of 32 points: one lay 51 m off in a gap filled by the survey software, one had a digit too many."""
    from test_survey_terrain import flown_with_a_gap
    d = T.inspect_dem(dem(tmp_path / "gap.tif", flown_with_a_gap()), "DSM", "EGM96")
    ground = lambda x: 300 + 0.05 * x
    rows = [(f"P{i}", x, y, ground(x)) for i, (x, y) in enumerate([(20, 20), (180, 25), (30, 170), (175, 180), (60, 100), (150, 90)])] + [("GAP", 100, 100, ground(100) - 9)]
    text = "\n".join(f"{n},{X0 + x:.3f},{Y0 - y:.3f},{z:.3f}\t" for n, x, y, z in rows) + f"\nTYPO,{X0 + 50:.3f},{(Y0 - 50) * 10:.3f},302.5"
    (tmp_path / "list.txt").write_text(text, encoding="utf-8")
    got = A.read_points(tmp_path / "list.txt", d)
    j = A.judge({"points": A.measure(d, got["points"]), "typed": {"datum": "EGM96", "role": A.INDEPENDENT, "own": 0.02, "limit": None}, "dem": {"name": "gap.tif", "kind": "DSM", "datum": "EGM96"}})
    said_ = " ".join(j["notes"])
    assert j["bad"] == ["GAP"] and "GAP (+11.00 m, in a smooth patch: water or a filled gap?)" in said_ and "GAP lies where the file is far smoother" in said_
    assert [p["name"] for p in j["points"] if p.get("smooth")] == ["GAP"] and "steep ground" not in said_
    assert j["stats"]["rmse"] > 4 and re.search(r"At the other 6 points the RMSE is \d(\.\d)? cm\.", said_)       # one bad point does not hide the rest
    assert re.search(r"TYPO \(.*\) lies [\d,]+ km from the other points: probably a wrong number", said_) and "outside the file" not in said_
    assert "smooth patch" in R.remark(next(p for p in j["points"] if p["name"] == "GAP"))
