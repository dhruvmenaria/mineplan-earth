"""Distance checks (survey.setbacks): the limits of both rule books on exact made-up shapes, what is not stated is never
passed by guessing (kind, width, a building marked as a point), doubt near the limit, the lease boundary and a
stated barrier, and what could not be seen is said."""
from __future__ import annotations

import pytest

pytest.importorskip("rasterio")
from shapely.geometry import LineString, Point, box  # noqa: E402

from survey import setbacks as S  # noqa: E402
from survey.raster import SurveyError  # noqa: E402

PIT = box(0, 0, 100, 100)
ROAD, HOUSE, WATER = "road / track", "structure", "water (candidate)"


def one(geom, kind="", category="other", rules=S.RAJASTHAN, **k):
    return S.check_one(PIT, geom, kind, category, rules, **k)


def strip(gap, wide=6):
    """A north-south strip whose near edge is `gap` metres east of the pit."""
    return box(100 + gap, -200, 100 + gap + wide, 300)


@pytest.mark.parametrize("rules,kind,need", [
    (S.RAJASTHAN, "public road", 45), (S.RAJASTHAN, "village road", 10), (S.RAJASTHAN, "mines approach road", 10),
    (S.RAJASTHAN, "railway line", 45), (S.RAJASTHAN, "reservoir or canal", 45), (S.RAJASTHAN, "inhabited site", 45),
    (S.RAJASTHAN, "public building or place", 45), (S.CENTRAL, "railway line", 50), (S.CENTRAL, "village road", 10),
    (S.CENTRAL, "public building or place", 50), (S.CENTRAL, "reservoir or canal", 50)])
def test_the_published_distances(rules, kind, need):
    short, enough = one(strip(need - 5), kind, rules=rules), one(strip(need + 5), kind, rules=rules)
    assert short["status"] == S.TOO_CLOSE and short["need_m"] == need and "5.0 m short" in short["why"]
    assert short["zone"].area == pytest.approx(500) and "rule" in short["clause"]
    assert enough["status"] == S.OK and enough["zone"] is None and enough["gap_m"] == pytest.approx(need + 5)
    assert one(strip(need + 0.5), kind, rules=rules)["status"] == S.CONFIRM          # inside the doubt margin
    assert one(strip(need - 0.5), kind, rules=rules)["status"] == S.CONFIRM


def test_a_kind_that_is_not_stated_is_never_passed_by_guessing():
    near, middle, far = (one(strip(d), "", ROAD) for d in (5, 25, 60))
    assert near["status"] == middle["status"] == S.CONFIRM and far["status"] == S.OK
    assert "45 m if it is a public road" in middle["why"] and "village" not in middle["why"]
    assert "10 m if it is a village road" in near["why"] and "if it is an inhabited site" in one(strip(20), "", HOUSE)["why"]
    assert one(strip(20), "", HOUSE)["status"] == S.CONFIRM and one(strip(20), "", WATER)["status"] == S.CONFIRM
    assert one(strip(1), "", "vegetation") is None and one(strip(1), S.IGNORE, ROAD) is None


def test_a_road_drawn_as_a_line_needs_its_width():
    line = LineString([(113, -200), (113, 300)])                    # its centre is 13 m from the pit
    r = one(line, "village road")
    assert r["status"] == S.CONFIRM and "less than 3.0 m" in r["why"]
    assert one(line, "village road", width=5)["status"] == S.CONFIRM    # edge at 10.5 m: inside the doubt margin
    assert one(line, "village road", width=3)["status"] == S.OK         # edge at 11.5 m
    assert one(line, "village road", width=10)["status"] == S.TOO_CLOSE  # edge at 8 m
    assert one(LineString([(108, 0), (108, 9)]), "village road")["status"] == S.TOO_CLOSE   # the centre is too close
    assert one(LineString([(145, 0), (145, 9)]), "village road")["status"] == S.OK          # no road is that wide
    assert one(Point(150, 50), "inhabited site")["status"] == S.CONFIRM
    assert one(Point(180, 50), "inhabited site")["status"] == S.OK


def test_doubtful_readings_are_questions_not_findings():
    own = one(strip(12), "lessee's own building")
    assert own["status"] == S.CONFIRM and "Qualified Person" in own["why"]
    assert one(strip(20), "public road", rules=S.CENTRAL)["status"] == S.CONFIRM
    assert "revenue record" in one(strip(4), "cart track")["why"]
    assert one(strip(2), "power line")["status"] == S.NO_RULE
    over = one(LineString([(50, -50), (50, 150)]), "power line")
    assert over["status"] == S.CONFIRM and "runs over it" in over["why"]
    assert one(strip(2), "mines approach road", rules=S.CENTRAL)["status"] == S.NO_RULE
    rope = LineString([(50, -50), (50, 150)])
    assert one(rope, "ropeway (under it)")["status"] == S.TOO_CLOSE and one(strip(1), "ropeway (under it)")["status"] == S.OK


def _n(geom, kind="", category="other", status="accepted", name="n", **k):
    return dict(uid=name, name=name, geom=geom, kind=kind, category=category, status=status, **k)


def test_the_lease_the_barrier_and_what_cannot_be_seen():
    lease = box(-20, -20, 95, 120)                                   # the pit runs 5 m over its east side
    r = S.check(PIT, [_n(lease, S.LEASE)], S.RAJASTHAN)
    assert r["rows"][0]["status"] == S.TOO_CLOSE and "500 m²" in r["rows"][0]["why"] and r["rows"][0]["gap_m"] == pytest.approx(-5)
    inside = box(-20, -20, 106, 120)
    ok = S.check(PIT, [_n(inside, S.LEASE)], S.RAJASTHAN)["rows"][0]
    assert ok["status"] == S.OK and "no barrier width was stated" in ok["why"]
    b = S.check(PIT, [_n(inside, S.LEASE)], S.RAJASTHAN, barrier=7.5, barrier_source="lease deed")["rows"][0]
    assert b["status"] == S.TOO_CLOSE and "lease deed" in b["clause"] and b["zone"].area == pytest.approx(150)
    with pytest.raises(SurveyError, match="where the figure comes from"):
        S.check(PIT, [], S.RAJASTHAN, barrier=7.5)
    out = S.check(PIT, [_n(strip(5), "", ROAD, "draft"), _n(strip(30), "public road", name="far"),
                        _n(strip(3), "village road", name="near"), _n(strip(9), "", "vegetation", name="tree")],
                  S.RAJASTHAN, frame=box(-300, -300, 120, 400))
    text = " ".join(out["warnings"])
    assert "No lease boundary" in text and "ends 20 m" in text and "1 draft" in text and "Only the 2 drawn" in text
    assert [q["name"] for q in out["rows"]] == ["far", "near"] and out["counts"][S.TOO_CLOSE] == 2   # worst first
    with pytest.raises(SurveyError, match="not a polygon"):
        S.check(PIT, [_n(LineString([(0, 0), (1, 1)]), S.LEASE)], S.RAJASTHAN)
