"""Component identity includes holes, even where block parts share an outer ring."""
import test_roundtrip_components as T
import pytest
from ibm_engine import checks, matching


def parts(*hole_sets):
    return [T.block("AB12", [{"kind": "poly", "pts": T.A, "holes": holes} for holes in hole_sets])]


def test_duplicate_outline_with_different_holes_cannot_replace_another_part(tmp_path):
    left, right = [T.sq(14, 19, 1)], [T.sq(24, 19, 1)]
    source = parts(left, right)
    intact = T.check(source, T.kmz(tmp_path, [("AB12", T.polygon([T.A, *left])),
                                            ("AB12", T.polygon([T.A, *right]))], "intact.kmz"))
    assert intact["ok"], intact["fails"]
    corrupted = T.check(source, T.kmz(tmp_path, [("AB12", T.polygon([T.A, *left])),
                                               ("AB12", T.polygon([T.A, *left]))], "duplicate.kmz"))
    assert not corrupted["ok"], "the same holed part was accepted as two different source parts"


def test_intact_parts_with_equal_outline_area_and_centroid_keep_their_holes(tmp_path):
    horizontal = [T.sq(14, 19, 1), T.sq(24, 19, 1)]
    vertical = [T.sq(19, 14, 1), T.sq(19, 24, 1)]
    source = parts(horizontal, vertical)
    for index, holes in enumerate(((horizontal, vertical), (vertical, horizontal))):
        result = T.check(source, T.kmz(tmp_path, [("AB12", T.polygon([T.A, *hs])) for hs in holes], f"intact-{index}.kmz"))
        assert result["ok"], result["fails"]


def test_cancellation_is_observed_inside_component_pairing(monkeypatch):
    active = False
    original = matching.max_pairing

    def pairing(*args, **kwargs):
        nonlocal active
        active = True
        try:
            return original(*args, **kwargs)
        finally:
            active = False

    class Cancelled(RuntimeError):
        pass

    def cancel():
        if active:
            raise Cancelled("cancel requested during component pairing")

    monkeypatch.setattr(matching, "max_pairing", pairing)
    candidates = tuple(range(600))
    with pytest.raises(Cancelled):
        checks.component_accounting(T.drawing(), {"AB12": T.hatch("AB12", [T.A])},
                                    {"AB12": [600, True, [candidates] * 600]}, {"AB12"}, lambda _: [], cancel)
