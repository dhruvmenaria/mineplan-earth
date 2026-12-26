"""The plan report (survey.planreport): its figures are the plan's and are added up again before printing, nothing missing or doubtful is
hidden, all text stays on the paper, and the drawings in the same PDF keep their true scale."""
from __future__ import annotations

import copy
import io
import re
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rasterio")
from shapely.geometry import LineString, Polygon, box  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
import survey_synth as SS  # noqa: E402
from survey import planreport as R  # noqa: E402
from survey import setbacks as S  # noqa: E402
from survey import terrain as T  # noqa: E402
from survey import yearplan as Y  # noqa: E402
from survey.backfill import Fill  # noqa: E402
from survey.haulroad import HaulRoad  # noqa: E402
from survey.raster import SurveyError, inspect  # noqa: E402
from survey.wastedump import Dump, add_dump  # noqa: E402
from test_survey_plansheet import DESIGN, context, feat  # noqa: E402
from test_survey_terrain import at, dem, grid  # noqa: E402

NAMES = (("mine", "Name of mine"), ("holder", "Lease holder"), ("purpose", "Purpose"), ("survey_date", "Date of survey"))
PIT, YARD = at(5, 5, 85, 115), at(88, 5, 118, 115)
HEAP = dict(top_rl=312, slope_deg=35, lift_m=4, berm_m=3, start="pit side")


def record(p, room=None, **k):
    keys = ("years", "total", "findings", "holds_t", "left_t", "target_t", "max_t", "asked_years", "start", "cell_m", "design")
    return dict({q: copy.deepcopy(p[q]) for q in keys}, when="2026-12-26 10:00:00", pit="p", name="Final pit", dump=None, room=room, entry_name="", dump_spec=None) | k


def facts(rec, info, **k):
    return dict(dict(rec=rec, road=None, sheet={}, names=NAMES, dem=info, stated=[("Pit", [("Bench height (m)", "3"), ("Width (m)", "")])],
                     sources=[("Height reference", info.datum)], checks=None, dump_foot=None, dump_out_m2=0.0, place="", photo=None, left_out=[]), **k)


def text_pages(data, drawings=()):
    return [make() for make in R.pages(data, drawings)[:len(R.pages(data, drawings)) - len(drawings)]]


def said(data):
    return " ".join(" ".join(w for q in text_pages(data) for w in q.words).split())


@pytest.fixture(scope="module")
def ground(tmp_path_factory):
    x, _y = grid()
    return T.inspect_dem(dem(tmp_path_factory.mktemp("g") / "g.tif", np.full(x.shape, 300.0)), "DTM", "EGM96")


@pytest.fixture(scope="module")
def full(ground):
    """A plan with a haul road, a fill and a dump: (plan, saved record, facts)."""
    import dataclasses
    d = dataclasses.replace(DESIGN, min_width=6.0)
    p = Y.plan(ground, PIT, d, 3, start="west", max_t=200_000, first_year="2027-28", road=HaulRoad(6, 10, 6, "east"), fill=Fill(300, 35, 8))
    heap = add_dump(p, ground, YARD, Dump(**HEAP), PIT)
    rec = record(p, {"room_m3": heap.rooms[-1]}, dump="d", dump_spec=HEAP, entry_name="east side")
    return p, rec, facts(rec, ground, road=p["road"], dump_foot=heap.foot, sheet=dict(mine="Test mine", holder="A", purpose="B", survey_date="C"))


def test_the_figures_are_the_plans_and_waste_balances(full):
    p, rec, data = full
    t = said(data)
    for r in p["years"]:
        for k in ("rom_t", "saleable_t", "mineral_m3", "cover_m3", "topsoil_m3", "backfill_m3", "dump_m3", "dump_area_m2"):
            assert f"{r[k]:,.0f}" in t, (r["year"], k)
        assert f"{r['dump_rl']:.1f}" in t and f"{r['road_rl']:.1f}" in t
        loose = (r["waste_m3"] + r["cover_m3"] - r["topsoil_m3"]) * DESIGN.swell                 # by hand, from the volumes in the ground
        assert f"{loose:,.0f}" in t and loose == pytest.approx(r["backfill_m3"] + r["dump_room_m3"], abs=1)
    assert f"This draft digs {p['total']['rom_t']:,.0f} t ROM ({p['total']['saleable_t']:,.0f} t saleable) in 3 years, 2027-28 to 2029-30, down to RL 291" in t
    assert f"{p['road']['length_m']:,.0f} m, {p['road']['way']}" in t
    # every finding of the plan is an open point, except the distances, which are checked again
    points = R.open_points(data)
    assert all(f in points for f in p["findings"]) and not any(S.is_plan_note(f) for f in points)
    assert "step 5" not in t and "step 6" not in t and "step 7" not in t                         # the reader does not have the app


def test_figures_that_do_not_agree_are_refused(full):
    _p, rec, data = full
    R.check_sums(rec)
    for path, by in ((("total", "rom_t"), 50), (("years", 1, "saleable_t"), 50), (("years", 2, "dump_room_m3"), 50), (("years", 0, "cover_m3"), 50),
                     (("years", 1, "dump_m3"), 5e6)):
        bad = copy.deepcopy(rec)
        q = bad
        for k in path[:-1]:
            q = q[k]
        q[path[-1]] += by
        with pytest.raises(SurveyError, match="do not add up"):
            R.pages(dict(data, rec=bad))


def test_what_is_missing_is_printed_as_missing(ground):
    import dataclasses
    p = Y.plan(ground, PIT, dataclasses.replace(DESIGN, swell=None), 2, start="west", first_year="2027-28")
    info = dataclasses.replace(ground, datum="", kind="DSM")
    t = said(facts(record(p), info))
    assert t.count("NOT STATED") == 5 and "not stated" in t                                      # four names and the height reference
    assert "Room needed on a dump m³" in said(facts(record(Y.plan(ground, PIT, DESIGN, 2, start="west"), entry_name="x"), ground))      # no dump, no fill
    for q in ("name of mine, lease holder, purpose, date of survey", "height reference of the elevation file is not stated", "No yearly limit was stated",
              "No swell factor was stated", "No dump area was chosen", "NOT CHECKED. No rules were chosen", "No haul road was stated",
              "have not been checked", "Not in this plan"):
        assert q in t, q
    assert "MCDR 2017:" not in t                                                                 # only the rule books that are named


def test_distances_and_what_must_be_settled_first(full, ground):
    _p, rec, data = full
    track = LineString([(PIT.bounds[2] + 6, PIT.bounds[1]), (PIT.bounds[2] + 6, PIT.bounds[3])])
    n = lambda uid, geom, category, kind: dict(uid=uid, name=uid, geom=geom, status="accepted", category=category, kind=kind, width_m=None)
    near = [n("Track", track, "road / track", "village road"), n("Hut", at(-30, 5, -20, 10), "structure", ""),
            n("Lease", at(8, 0, 120, 120), "other", S.LEASE)]
    c = S.check(PIT, near, S.RAJASTHAN)
    assert c["counts"][S.TOO_CLOSE] == 2 and c["counts"][S.CONFIRM] == 1
    d = dict(data, checks=c, dump_out_m2=77.0)
    first = R.urgent(d)
    assert [q.split(":")[0] for q in first[:1]] == ["The pit limit goes outside the lease boundary"]
    assert "The pit limit is too close to Track." in first and "77 m² of the dump lies outside the lease boundary." in first
    t = said(d)
    assert "To be settled before this plan is used" in t and "Track (village road) is TOO CLOSE: 4.0 m short." in t and "kind not stated" in t
    assert "RMMCR 2017 rule 28(1)(xvii)" in t and "outside" in t and S.RAJASTHAN in t
    assert "MCDR 2017 does not apply to minor minerals" in t and "The rules chosen here are for a minor mineral" in t
    assert any("77 m² of the dump lies OUTSIDE" in q for q in R.open_points(d))
    # a dump line kept from the day the plan was worked out does not stand beside today's
    old = dict(d, rec=dict(rec, findings=["999 m² of the dump lies OUTSIDE the lease boundary.", *rec["findings"]]), dump_out_m2=0.0)
    assert not any("OUTSIDE the lease" in q for q in R.open_points(old))
    assert "is too close" not in said(dict(data, checks=S.check(PIT, [], S.RAJASTHAN)))


def test_what_is_known_of_the_accuracy_of_the_heights(full):
    from test_survey_accuracy import given
    data = full[2]
    bare = said(data)
    assert "has not been checked against points measured on the ground" in bare and not any("points measured" in q for q in R.urgent(data))
    good = dict(data, accuracy=given(np.tile([0.03, -0.03], 20)))
    assert "at 40 independent points" in said(good) and "has not been checked against points" not in said(good)
    assert not any("elevation file" in q for q in R.urgent(good))
    out = dict(data, accuracy=given(np.tile([0.3, -0.3], 20)))
    assert any("elevation file is out by 30 cm (RMSE), more than the limit of 10 cm" in q for q in R.urgent(out)) and "more than the limit of 10 cm" in said(out)
    zero = dict(data, accuracy=given(np.tile([-61.98, -62.02], 20), limit=None))
    assert any("lies about −62.00 m from the points measured on the ground" in q and "every RL is in doubt" in q for q in R.urgent(zero))


def test_a_full_dump_and_a_broken_plan_come_first(full):
    _p, rec, data = full
    bad, fits = copy.deepcopy(rec), copy.deepcopy(rec)
    over = sum(r["dump_room_m3"] - r["dump_m3"] for r in rec["years"])                             # this yard is too small for the plan's waste
    assert over > 1000 and any(q.startswith("The dump is full in") for q in rec["findings"])
    for r in fits["years"]:
        r["dump_m3"] = r["dump_room_m3"]
    fits["total"]["dump_m3"] = sum(r["dump_m3"] for r in fits["years"])
    bad["findings"].insert(0, "INTERNAL CHECK FAILED for 2028-29: a face is higher than one bench. Do not use this plan.")
    first, t = R.urgent(dict(data, rec=bad)), said(dict(data, rec=bad))
    assert first[0].startswith("INTERNAL CHECK FAILED") and f"{over:,.0f} m³ of waste finds no room on the dump." in first
    assert "NO ROOM FOR m³" in t and "NO ROOM FOR m³" not in said(dict(data, rec=fits)) and not any("finds no room" in q for q in R.urgent(dict(data, rec=fits)))


def test_all_text_stays_on_the_paper(ground, full):
    """Thirty years, names of any length and signs that mean something else to the drawing library."""
    from matplotlib.backends.backend_pdf import PdfFile, RendererPdf
    p = Y.plan(ground, PIT, DESIGN, 12, start="west", first_year="2027-28", max_t=150_000)
    rec, long = record(p, name="Final pit $x$ of " + "the northern part " * 4), "Averyveryverylongnamewithoutanyspace" * 5
    n = [dict(uid=str(i), name=long if i == 0 else f"House {i} $5", geom=at(-20 - i, 5, -15, 10), status="accepted", category="structure", kind="", width_m=None)
         for i in range(40)]
    n += [dict(n[0], uid=f"n{i}", name=long, geom=at(2, 5, 4, 10), kind="public building or place") for i in range(5)]
    data = facts(rec, ground, checks=S.check(PIT, n, S.RAJASTHAN), sheet=dict(mine=long * 9, holder="B $a$ $b^", purpose="C " * 2000, survey_date="D " * 900),
                 photo=dict(rgba=None, box=(0, 0, 100, 60), shapes=[("pit limit", box(10, 10, 50, 50))], m_per_px=0.5, note="Outlines only. " + "too large " * 40),
                 left_out=["Sections: " + "too long " * 60])
    pages = text_pages(data, [(f"end of year {i}", None) for i in range(45)])
    r = RendererPdf(PdfFile(io.BytesIO()), 72, R.H / 25.4, R.W / 25.4)
    for no, q in enumerate(pages):
        for t in q.ax.texts:
            w = r.get_text_width_height_descent(t.get_text(), t.get_fontproperties(), False)[0] * 25.4 / 72 if t.get_text() else 0
            x, y = t.get_position()
            x0 = x - w if t.get_ha() == "right" else x
            assert x0 >= R.SIDE - 0.1 and x0 + w <= R.W - R.SIDE + 0.6 and 10 < y < R.H - 10, (no, t.get_text(), x0, w)
            assert not t.get_parse_math()
        # nothing is printed over anything else
        put = []
        for t in q.ax.texts:
            if t.get_text():
                w = r.get_text_width_height_descent(t.get_text(), t.get_fontproperties(), False)[0] * 25.4 / 72
                (x, y), tall = t.get_position(), 0.25 * t.get_fontsize()                            # the height of the letters, in millimetres
                put.append((x - w if t.get_ha() == "right" else x, y, x if t.get_ha() == "right" else x + w, y + tall, t.get_text()))
        over = [(a[4], b[4]) for i, a in enumerate(put) for b in put[:i] if a[0] < b[2] - 0.1 and b[0] < a[2] - 0.1 and a[1] < b[3] and b[1] < a[3]]
        assert over == [], (no, over[:3])
    assert pages[0].words.count("Contents") == 1 and any(q.startswith("Drawings (45)") for q in pages[0].words)
    assert f"page 1 of {len(pages) + 45}" in pages[0].words


def test_tables_repeat_their_heads_and_keep_the_total_with_a_year():
    for rows in range(1, 90):
        f = R.Flow("head")
        f.table([("Year", 90, "l"), ("t", 90, "r")], [[f"y{i}", str(i)] for i in range(rows)] + [["TOTAL", "all"]], total=True)
        assert all(q.words[1] == "Year" for q in f.pages)
        last = f.pages[-1].words
        assert last.count("TOTAL") == 1 and f"y{rows - 1}" in last
        assert sum(w.startswith("y") for q in f.pages for w in q.words) == rows


def test_wrapping_keeps_every_letter():
    for text in ("a few words of an ordinary finding, 12 m wide", "x" * 300, "", "two\nlines", "word " + "y" * 120 + " word"):
        lines = R.wrap(text, 40, 8)
        assert "".join("".join(lines).split()) == "".join(text.split())
        assert all(R._wide(q, 8, False) <= 40.01 for q in lines)


def test_one_pdf_with_text_pages_and_drawings_at_scale(full, ground, tmp_path):
    p, rec, data = full
    lease = at(0, 0, 120, 120)
    ctx = context([feat("p", PIT, "Final pit"), feat("d", YARD, "Dump"), feat("l", lease, "Lease", kind="lease boundary")], None, ground, pit="p", dump="d",
                  name="Final pit", when=rec["when"], limit=PIT, dump_geom=YARD)
    y = PIT.centroid.y
    plan = {"north": 0.0, "frame": None, "polygons": [PIT]}
    x0 = lease.bounds[0]
    sections = [("Section A", (LineString([(x0, y), (x0 + 119, y)]), [], [], plan)), ("Section B", (LineString([(x0, y - 9000), (x0 + 119, y - 9000)]), [], [], plan))]
    made = {"plan": p, "info": ground, "limit": PIT, "dump": YARD}
    pages, left = R.drawings(made, rec, ctx, data["sheet"], sections, lease)
    assert [t for t, _m in pages] == ["surface plan of the lease", "all years", "end of 2027-28", "end of 2028-29", "end of 2029-30", "section A–A'"]
    assert left == []                                                                             # section B does not touch the pit: not asked for
    out, info, points, first = R.write(tmp_path / "r", data, pages)
    raw = out.read_bytes()
    boxes = [tuple(round(float(v) * 25.4 / 72) for v in q.split()[2:4]) for q in re.findall(rb"/MediaBox \[([^\]]*)\]", raw)]
    boxes = [b for b in boxes if b != (0, 0)][-len(info):]
    texts = [q for q in info if q["scale"] is None]
    assert len(re.findall(rb"/Type /Page\b", raw)) == len(info) == len(texts) + 6 and points == len(R.open_points(data)) and first == R.urgent(data)
    assert boxes[:len(texts)] == [(210, 297)] * len(texts) and all(b[0] >= 297 and b[0] > b[1] for b in boxes[len(texts):])
    assert all(q["scale"] in (500, 1000, 2000) for q in info[len(texts):])
    assert list(tmp_path.iterdir()) == [out]                                                      # nothing half-written left behind
    # what cannot be drawn is said, and the rest is still made
    pages, left = R.drawings(made, rec, ctx, {}, [], None)
    assert len(pages) == 4 and [q.split(":")[0] for q in left] == ["Surface plan of the lease", "Sections"]
    pages, left = R.drawings(made, rec, ctx, {}, [], at(-3000, -3000, 3000, 3000))
    assert len(pages) == 4 and "does not fit an A0" in left[0]
    assert "does not fit an A0" in said(dict(data, left_out=left))


def test_the_site_picture_is_a_bounded_read(tmp_path):
    img = SS.geotiff(tmp_path / "s.tif", width=2400, height=2000, striped=False, overviews=[2, 4])
    info = inspect(str(img))

    class Geo:
        def measure(self, g):
            return {"length_m": g.length * 0.05}
    pit = Polygon([(600, 500), (1500, 500), (1500, 1400), (600, 1400)])
    q = R.site_picture(info, None, Geo(), [("lease boundary", box(300, 300, 2000, 1700)), ("pit limit", pit)], max_side=500)
    assert q["rgba"].shape[2] == 4 and max(q["rgba"].shape[:2]) <= 500 and q["rgba"][..., :3].std() > 0
    x0, y0, x1, y1 = q["box"]
    assert 0 <= x0 < 300 and 0 <= y0 < 300 and 2000 < x1 <= 2400 and 1700 < y1 <= 2000 and q["m_per_px"] == pytest.approx(0.05)
    assert "may not be north" in q["note"]


def test_a_photo_that_cannot_be_read_still_gives_the_outlines(monkeypatch, full, tmp_path):
    from survey import assist
    img = SS.geotiff(tmp_path / "s.tif", width=600, height=500)

    def refuse(*a, **k):
        raise assist.AssistError("This box is too large to read without display overviews. Build them.")
    monkeypatch.setattr(assist, "read_patch", refuse)
    q = R.site_picture(inspect(str(img)), None, None, [("pit limit", box(100, 100, 300, 300))])
    assert q["rgba"] is None and q["m_per_px"] is None and q["note"].startswith("Outlines only. This box is too large")
    page = text_pages(dict(full[2], photo=q))[0]
    assert q["note"] in page.words and "pit limit" in page.words and len(page.fig.axes) == 2
