"""Window sizes and action rows that stay usable at the default size, on small screens and with display scaling.

Validation report of 3 December 2026, F6 and F7: the signature-review form and the main window's export actions
were cut off at the default window size and only appeared when the window was maximised. The app is DPI aware,
so Tk scales fonts with the display while a fixed "1320x900" stays in physical pixels; and an expanding area
packed before a footer takes the footer's space first.

* fit_window: the design size (at 96 dpi) scaled with the display, never larger than the screen.
* FlowRow: buttons left to right, wrapping onto another row instead of being clipped at the window edge.
Callers pack footers and action rows (side="bottom") before the expanding area, so they keep their space.
"""
from __future__ import annotations

from tkinter import ttk

TITLE_AND_TASKBAR_PX = 90      # vertical room kept free for the title bar and the Windows taskbar
SIDE_MARGIN_PX = 16


def display_scale(win):
    """Display scale relative to 96 dpi (1.0 at 100 %, 1.5 at 150 %); never below 1."""
    try:
        return max(1.0, float(win.winfo_fpixels("1i")) / 96.0)
    except Exception:
        return 1.0


def fit_window(win, width, height, min_width, min_height, center=False):
    """Size win for this display: (width x height) and the minimum size, given at 96 dpi, are scaled with the
    display and limited to the screen. Returns the (width, height) set."""
    scale = display_scale(win)
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    w = max(200, min(int(width * scale), sw - SIDE_MARGIN_PX))
    h = max(200, min(int(height * scale), sh - TITLE_AND_TASKBAR_PX))
    pos = f"+{max(0, (sw - w) // 2)}+{max(0, (sh - TITLE_AND_TASKBAR_PX - h) // 2)}" if center else ""
    win.geometry(f"{w}x{h}{pos}")
    win.minsize(min(int(min_width * scale), w), min(int(min_height * scale), h))
    return w, h


class FlowRow(ttk.Frame):
    """A row of widgets laid out left to right that wraps onto further rows when it is narrower than the widgets
    need, so no action is ever hidden past the window edge. Add children with add(widget) (created with this frame
    as their parent); the frame asks for the height of the rows it currently needs."""

    def __init__(self, master, gap=6, **kw):
        super().__init__(master, **kw)
        self.gap = gap
        self.items = []
        self._laid = None
        self.bind("<Configure>", lambda _e: self.reflow())

    def add(self, widget, gap_before=None):
        self.items.append((widget, self.gap if gap_before is None else gap_before))
        self.reflow()
        return widget

    def rows(self):
        """The widgets of each row as laid out now (for tests and diagnostics)."""
        out = {}
        for w, _ in self.items:
            try:
                out.setdefault(int(w.place_info().get("y", 0)), []).append(w)
            except Exception:
                pass
        return [out[y] for y in sorted(out)]

    def reflow(self):
        width = self.winfo_width()
        if width <= 1:                                   # not mapped yet: lay out for the requested width
            width = sum(w.winfo_reqwidth() + g for w, g in self.items) or 1
        x = y = row_h = 0
        layout = []
        for w, g in self.items:
            rw, rh = w.winfo_reqwidth(), w.winfo_reqheight()
            if x and x + g + rw > width:
                x, y, row_h = 0, y + row_h + self.gap, 0
            elif x:
                x += g
            layout.append((w, x, y))
            x += rw
            row_h = max(row_h, rh)
        height = y + row_h
        key = (width, tuple((id(w), xx, yy) for w, xx, yy in layout), height)
        if key == self._laid:
            return
        self._laid = key
        for w, xx, yy in layout:
            w.place(x=xx, y=yy)
        self.configure(height=max(height, 1))
