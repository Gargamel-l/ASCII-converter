"""Standalone ASCII animation. Python 3.10+, standard library only."""

import base64
from bisect import bisect_right
import colorsys
from functools import lru_cache
import math
import time
import tkinter as tk
from tkinter import font
import zlib


MESSAGE = __USER_MESSAGE__
SPEED = 1.0
FONT_PIXELS = 7

DATA = __ANIMATION_DATA__
FRAMES = __ANIMATION_FRAMES__
ENDS = []
for duration in DATA["durations"]:
    ENDS.append((ENDS[-1] if ENDS else 0) + duration)


@lru_cache(maxsize=24)
def frame_text(index):
    raw = zlib.decompress(base64.b85decode(FRAMES[index]))
    width, height = DATA["columns"], DATA["rows"]
    lines, colors = [], {}
    for y in range(height):
        offset = y * width * 2
        row = raw[offset:offset + width * 2]
        lines.append(row[::2].decode("ascii"))
        start = 0
        while start < width:
            color = row[start * 2 + 1]
            end = start + 1
            while end < width and row[end * 2 + 1] == color:
                end += 1
            colors.setdefault(color, []).extend((f"{y + 1}.{start}", f"{y + 1}.{end}"))
            start = end
    return "\n".join(lines), colors


class Player:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("ASCII Animation")
        self.root.configure(bg=DATA["background"])
        self.root.geometry(f"{min(1320, self.root.winfo_screenwidth() - 70)}x{min(1050, self.root.winfo_screenheight() - 100)}")
        family = "Consolas" if "Consolas" in font.families() else "Courier"
        self.face = font.Font(family=family, size=-FONT_PIXELS)
        self.banner = tk.Canvas(self.root, height=65 if MESSAGE else 0, bg=DATA["background"], highlightthickness=0)
        self.banner.pack(fill="x")
        container = tk.Frame(self.root, bg=DATA["background"])
        container.pack(fill="both", expand=True)
        self.view = tk.Text(container, font=self.face, bg=DATA["background"], wrap="none", borderwidth=0, padx=0, pady=0, highlightthickness=0, state="disabled")
        horizontal = tk.Scrollbar(container, orient="horizontal", command=self.view.xview)
        vertical = tk.Scrollbar(container, orient="vertical", command=self.view.yview)
        self.view.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        horizontal.pack(side="bottom", fill="x")
        vertical.pack(side="right", fill="y")
        self.view.pack(fill="both", expand=True)
        for index, color in enumerate(DATA["palette"]):
            self.view.tag_configure(str(index), foreground=color)
        tk.Label(self.root, text="F11 — полный экран   Пробел — пауза   + / - — шрифт   Esc — выход", bg=DATA["background"], fg="#888888").pack(pady=5)
        self.root.bind("<Escape>", lambda event: self.root.destroy())
        self.root.bind("<F11>", self.fullscreen)
        self.root.bind("<space>", self.pause)
        self.root.bind("<plus>", lambda event: self.zoom(1))
        self.root.bind("<equal>", lambda event: self.zoom(1))
        self.root.bind("<minus>", lambda event: self.zoom(-1))
        self.started = time.monotonic()
        self.paused_at = None
        self.previous = None

    def fullscreen(self, event=None):
        self.root.attributes("-fullscreen", not self.root.attributes("-fullscreen"))

    def zoom(self, delta):
        size = min(24, max(4, -self.face.cget("size") + delta))
        self.face.configure(size=-size)

    def pause(self, event=None):
        if self.paused_at is None:
            self.paused_at = time.monotonic()
        else:
            self.started += time.monotonic() - self.paused_at
            self.paused_at = None
        return "break"

    def title(self, seconds):
        self.banner.delete("all")
        if not MESSAGE:
            return
        width = self.banner.winfo_width()
        step = 18
        total = len(MESSAGE) * step
        origin = (width - total) / 2
        if DATA["effect"] == "scroll" or total > width - 24:
            origin = width - (seconds * 100) % (total + width * 1.25)
        for index, char in enumerate(MESSAGE):
            y = 30
            if DATA["effect"] == "wave":
                y += math.sin(seconds * 4 - index * 0.5) * 8
            channels = colorsys.hsv_to_rgb((index * 0.055 + seconds * 0.12) % 1, 0.55, 1)
            color = "#%02x%02x%02x" % tuple(round(c * 255) for c in channels)
            if DATA["mode"] != "color":
                color = "#000000" if DATA["background"] == "#ffffff" else "#ffffff"
            self.banner.create_text(origin + index * step, y, text=char, font=("Consolas", 22, "bold"), fill=color, anchor="w")

    def tick(self):
        now = self.paused_at if self.paused_at is not None else time.monotonic()
        elapsed = (now - self.started) * max(0.01, SPEED)
        index = min(len(FRAMES) - 1, bisect_right(ENDS, (elapsed * 1000) % ENDS[-1]))
        if index != self.previous:
            text, colors = frame_text(index)
            self.view.configure(state="normal")
            self.view.delete("1.0", "end")
            self.view.insert("1.0", text)
            for color, spans in colors.items():
                self.view.tag_add(str(color), *spans)
            self.view.configure(state="disabled")
            self.previous = index
        self.title(elapsed)
        self.root.after(25, self.tick)

    def run(self):
        self.root.after(50, self.tick)
        self.root.mainloop()


if __name__ == "__main__":
    Player().run()
