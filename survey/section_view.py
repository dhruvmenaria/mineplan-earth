"""An on-screen section: the measured ground, cuts (cover and mineral apart), crossings, and a crosshair that reads the
distance and level under the pointer. Heights may be drawn larger than distances; the factor is always written."""
from __future__ import annotations

import bisect
import tkinter as tk

from survey.drawings import COVER, GRID, INK, MINERAL, MUTED, _rl_range, _runs, ends, nice_step

LEFT, RIGHT, TOP, BOTTOM = 62, 16, 44, 40


def _tint(colour, share):
    """The colour mixed with white, as the PDF's see-through fills look (Tk has no transparency)."""
    v = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(255 - (255 - c) * share):02x}" for c in v)


COVER_FILL, MINERAL_FILL = _tint(COVER, 0.75), _tint(MINERAL, 0.55)


class SectionView(tk.Canvas):
    def __init__(self, master, height=250):
        super().__init__(master, height=height, bg="white", highlightthickness=1, highlightbackground="#d5dbe0")
        self.sec, self.map = None, None
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda e: self.delete("hover"))

    def show(self, sec, empty="Choose an accepted line and press 'Draw section'."):
        self.sec, self.empty = sec, empty
        self.draw()

    def draw(self):
        self.delete("all")
        W, H = self.winfo_width(), self.winfo_height()
        if W < 200:
            return
        s = self.sec
        if not s:
            self.map = None
            self.create_text(W / 2, H / 2, text=getattr(self, "empty", ""), fill=MUTED, font=("Segoe UI", 9))
            return
        lo, hi = _rl_range(s, 0.5)
        w, h = W - LEFT - RIGHT, H - TOP - BOTTOM
        sx = w / s["length_m"]
        times = max([n for n in (1, 2, 3, 5, 10, 20) if (hi - lo) * sx * n <= h] or [0])
        if not times:                                   # a high, short section: narrower, still at natural scale
            times, sx = 1, h / (hi - lo)
        sy, base = sx * times, H - BOTTOM
        X, Y = (lambda d: LEFT + d * sx), (lambda z: base - (z - lo) * sy)
        self.map = (sx, sy, lo, base, times)
        small = ("Segoe UI", 8)
        step = nice_step(max(18 / sy, 0.1))
        k = -(-lo // step)
        while k * step <= hi + 1e-9:
            y = Y(k * step)
            self.create_line(LEFT, y, X(s["length_m"]), y, fill=GRID)
            self.create_text(LEFT - 6, y, text=f"RL {k * step:g}", anchor="e", fill=MUTED, font=small)
            k += 1
        self.create_line(LEFT, base, X(s["length_m"]), base, fill=MUTED)
        step, m = nice_step(max(70 / sx, 0.1)), 0.0
        while m <= s["length_m"]:
            self.create_line(X(m), base, X(m), base + 4, fill=MUTED)
            self.create_text(X(m), base + 6, text=f"{m:g} m", anchor="n", fill=MUTED, font=small)
            m += step
        for c in s["cuts"]:
            d = c["chainage"]
            for hi_, lo_, col in ((c["mid"], c["bottom"], MINERAL_FILL), (c["top"], c["mid"], COVER_FILL)):
                if col == COVER_FILL and c["cover_m2"] <= 0:
                    continue
                pts = [(X(a), Y(b)) for a, b in zip(d, hi_)] + [(X(a), Y(b)) for a, b in zip(d[::-1], lo_[::-1])]
                self.create_polygon([v for p in pts for v in p], fill=col, outline="")
            self.create_line([v for a, b in zip(d, c["mid"]) for v in (X(a), Y(b))], fill="white", width=2)
            edge = [(d[0], c["top"][0]), *zip(d, c["bottom"]), (d[-1], c["top"][-1])]
            self.create_line([v for a, b in edge for v in (X(a), Y(b))], fill=INK, dash=(5, 3))
        for run in _runs(s["chainage"], s["rl"]):
            self.create_line([v for a, b in run for v in (X(a), Y(b))], fill=INK, width=2)
        last = -1e9
        for q in s["crossings"]:
            for m in {q["from"], q["to"]}:
                self.create_line(X(m), TOP - 8, X(m), TOP - 2, fill=MUTED)
            if q["to"] > q["from"]:
                self.create_line(X(q["from"]), TOP - 8, X(q["to"]), TOP - 8, fill=MUTED)
            x = X((q["from"] + q["to"]) / 2)
            if x - last > 6 * min(len(q["name"]), 18) + 10:
                self.create_text(x, TOP - 10, text=q["name"][:18], anchor="s", fill=INK, font=small)
                last = x
        a, b = ends(s["name"])
        self.create_text(LEFT, 10, text=a, fill=INK, font=("Segoe UI", 10, "bold"))
        self.create_text(X(s["length_m"]), 10, text=b, fill=INK, font=("Segoe UI", 10, "bold"))
        note = "natural scale" if times == 1 else f"heights drawn {times}× larger than distances"
        self.create_text(W - RIGHT, H - 4, text=note, anchor="se", fill=MUTED, font=small)
        x = LEFT
        for col, t in ((COVER_FILL, "cover"), (MINERAL_FILL, "mineral ground")) if s["cuts"] else ():
            self.create_rectangle(x, H - 13, x + 14, H - 5, fill=col, outline="")
            self.create_text(x + 18, H - 9, text=t, anchor="w", fill=INK, font=small)
            x += 26 + 7 * len(t)

    def read(self, x):
        """(chainage, level or None) under canvas position x, or None outside the section."""
        if not (self.sec and self.map):
            return None
        d = (x - LEFT) / self.map[0]
        if not 0 <= d <= self.sec["length_m"]:
            return None
        ch = self.sec["chainage"]
        i = min(max(bisect.bisect_left(ch, d), 1), len(ch) - 1)
        i = i if ch[i] - d < d - ch[i - 1] else i - 1
        return ch[i], self.sec["rl"][i]

    def _hover(self, e):
        self.delete("hover")
        got = self.read(e.x)
        if got is None:
            return
        d, z = got
        sx, sy, lo, base, _t = self.map
        x = LEFT + d * sx
        self.create_line(x, TOP, x, base, fill=MUTED, dash=(2, 2), tags="hover")
        text = f"{d:,.1f} m   " + (f"RL {z:.2f}" if z is not None else "no height data")
        for c in self.sec["cuts"]:
            if z is not None and c["chainage"][0] <= d <= c["chainage"][-1]:
                text += f"   dig {max(0.0, z - c['floor_rl']):.1f} m to RL {c['floor_rl']:g}"
        if z is not None:
            y = base - (z - lo) * sy
            self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=INK, outline="white", width=2, tags="hover")
        left = x < self.winfo_width() / 2
        t = self.create_text(x + (8 if left else -8), TOP + 4, text=text, anchor="nw" if left else "ne", fill=INK,
                             font=("Segoe UI", 9), tags="hover")
        x0, y0, x1, y1 = self.bbox(t)
        self.tag_raise(t, self.create_rectangle(x0 - 4, y0 - 2, x1 + 4, y1 + 2, fill="white", outline="#d5dbe0", tags="hover"))
