"""fit_window: the design size scales with the display and never exceeds the screen (validation F6/F7)."""
from __future__ import annotations

import pytest

from ui_layout import TITLE_AND_TASKBAR_PX, fit_window


class FakeWindow:
    def __init__(self, dpi, screen):
        self.dpi, self.screen = dpi, screen
        self.geo = self.min = None

    def winfo_fpixels(self, _):
        return self.dpi

    def winfo_screenwidth(self):
        return self.screen[0]

    def winfo_screenheight(self):
        return self.screen[1]

    def geometry(self, g):
        self.geo = g

    def minsize(self, w, h):
        self.min = (w, h)


@pytest.mark.parametrize("dpi, screen, size, minimum", [
    (96, (1920, 1080), (1320, 900), (1040, 700)),              # 100 % on a desktop: the design size
    (120, (1920, 1080), (1650, 990), (1300, 875)),             # 125 %: scaled, height limited by the screen
    (96, (1366, 768), (1320, 678), (1040, 678)),               # small laptop: never taller than the screen
    (144, (1920, 1080), (1904, 990), (1560, 990)),             # 150 %: limited to the screen, minimum too
])
def test_fit_window_scales_and_stays_on_screen(dpi, screen, size, minimum):
    w = FakeWindow(dpi, screen)
    assert fit_window(w, 1320, 900, 1040, 700) == size
    assert w.geo == f"{size[0]}x{size[1]}" and w.min == minimum
    assert size[1] <= screen[1] - TITLE_AND_TASKBAR_PX and size[0] <= screen[0]
