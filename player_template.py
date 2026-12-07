"""Standalone terminal ASCII animation. Python 3.10+, standard library only."""

import base64
from bisect import bisect_right
import ctypes
from functools import lru_cache
import math
import os
import shutil
import sys
import time
import zlib


MESSAGE = __USER_MESSAGE__
SPEED = 1.0
COLOR = True

DATA = __ANIMATION_DATA__
FRAMES = __ANIMATION_FRAMES__
ESC = "\033["
ENDS = []
for duration in DATA["durations"]:
    ENDS.append((ENDS[-1] if ENDS else 0) + duration)
RAINBOW = (213, 177, 141, 105, 81, 87, 123, 159, 219)


def clean_message():
    return " ".join(str(MESSAGE).split())


def title_height(body_width):
    if not clean_message():
        return 0
    rows = max(1, round(body_width * DATA["text_scale"] / 2))
    return rows if rows >= 5 else 1


def layout(width, height):
    available_width, available_height = max(1, width - 2), max(1, height - 1)
    header = 0
    for _ in range(3):
        scale = min(1.0, available_width / DATA["columns"], max(1, available_height - header) / DATA["rows"])
        body_width = max(1, min(available_width, round(DATA["columns"] * scale)))
        body_height = max(1, min(available_height - header, round(DATA["rows"] * scale)))
        font_rows = title_height(body_width)
        amplitude = max(1, round(font_rows * 0.15)) if font_rows and DATA["effect"] == "wave" else 0
        needed = font_rows + 2 * amplitude + 1 if font_rows else 0
        header = min(max(0, available_height - 1), max(header, needed))
    scale = min(1.0, available_width / DATA["columns"], max(1, available_height - header) / DATA["rows"])
    body_width = max(1, min(available_width, round(DATA["columns"] * scale)))
    body_height = max(1, min(max(1, available_height - header), round(DATA["rows"] * scale)))
    x = (width - body_width) // 2
    y = header + max(0, (available_height - header - body_height) // 2)
    return x, y, body_width, body_height, header, title_height(body_width)


@lru_cache(maxsize=8)
def frame_cells(index):
    data = zlib.decompress(base64.b85decode(FRAMES[index]))
    if len(data) != DATA["columns"] * DATA["rows"] * 2:
        raise ValueError("Damaged animation data. Export the player again.")
    return data


@lru_cache(maxsize=24)
def scaled_frame(index, width, height):
    source = frame_cells(index)
    result = bytearray(width * height * 2)
    for y in range(height):
        source_y = min(DATA["rows"] - 1, y * DATA["rows"] // height)
        for x in range(width):
            source_x = min(DATA["columns"] - 1, x * DATA["columns"] // width)
            offset = (source_y * DATA["columns"] + source_x) * 2
            target = (y * width + x) * 2
            result[target:target + 2] = source[offset:offset + 2]
    return bytes(result)


class Screen:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.cells = [[(" ", None)] * width for _ in range(height)]
        white = DATA["background"] == "#ffffff"
        self.reset = ESC + ("0;47;30m" if white else "0;40;37m")

    def put(self, x, y, char, color):
        if 0 <= x < self.width and 0 <= y < self.height and char != " ":
            self.cells[y][x] = char, color

    def render(self):
        lines = []
        for row in self.cells:
            line, previous = [], None
            for char, color in row:
                if COLOR and color != previous:
                    line.append(self.reset if color is None else f"{ESC}38;5;{color}m")
                    previous = color
                line.append(char)
            lines.append("".join(line) + self.reset)
        return ESC + "H" + self.reset + "\r\n".join(lines)


def draw_title(screen, body_width, header, font_rows, seconds):
    message = clean_message()
    if not message or not header:
        return
    font_rows = max(1, min(font_rows, header))
    large = font_rows >= 5
    glyph_width = max(1, round(font_rows * 1.2)) if large else 1
    advance = glyph_width + max(1, round(font_rows * 0.2)) if large else 1
    total = max(0, len(message) * advance - (advance - glyph_width))
    amplitude = max(1, round(font_rows * 0.15)) if DATA["effect"] == "wave" else 0
    origin = (screen.width - total) // 2
    if DATA["effect"] == "scroll" or total > body_width:
        cycle = total + max(8, body_width // 4)
        origin = (screen.width - body_width) // 2 + body_width - int(seconds * body_width * 0.08) % (cycle + body_width)
    for index, char in enumerate(message):
        x = origin + index * advance
        if x >= screen.width or x + glyph_width < 0:
            continue
        y = amplitude + round(math.sin(seconds * 4 - index * 0.5) * amplitude) if amplitude else 0
        color = RAINBOW[(index + int(seconds * 4)) % len(RAINBOW)]
        if DATA["mode"] != "color":
            color = 16 if DATA["background"] == "#ffffff" else 231
        if large:
            pattern = DATA["glyphs"].get(char, DATA["glyphs"]["?"])
            for row in range(font_rows):
                source_row = pattern[min(6, row * 7 // font_rows)]
                for column in range(glyph_width):
                    if source_row[min(4, column * 5 // glyph_width)] != " " and y + row < header:
                        screen.put(x + column, y + row, "#", color)
        else:
            printable = char if 32 <= ord(char) <= 126 or 0x400 <= ord(char) <= 0x44f else "?"
            if y < header:
                screen.put(x, y, printable, color)


def render(index, seconds, columns, lines, paused=False, speed=1.0):
    width, height = max(1, columns - 1), max(1, lines - 1)
    screen = Screen(width, height)
    x, y, body_width, body_height, header, font_rows = layout(width, height)
    cells = scaled_frame(index, body_width, body_height)
    for row in range(body_height):
        for column in range(body_width):
            offset = (row * body_width + column) * 2
            screen.put(x + column, y + row, chr(cells[offset]), cells[offset + 1])
    draw_title(screen, body_width, header, font_rows, seconds)
    hint = ("PAUSED" if paused else f"{speed:.2f}x") + "  Space: pause  +/-: speed  Esc/Ctrl+C: exit"
    hint = hint[:width]
    left = max(0, (width - len(hint)) // 2)
    for column, char in enumerate(hint):
        screen.put(left + column, height - 1, char, 245)
    return screen.render()


def enable_ansi():
    if os.name != "nt":
        return None
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    handle = kernel.GetStdHandle(-11 & 0xFFFFFFFF)
    mode = wintypes.DWORD()
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
        raise OSError("Open start.bat in Windows Terminal or PowerShell.")
    if not kernel.SetConsoleMode(handle, mode.value | 0x0004):
        raise OSError("This console does not support ANSI animation. Open Windows Terminal.")
    return kernel, handle, mode.value


class Keyboard:
    def __enter__(self):
        self.saved = None
        self.enabled = sys.stdin.isatty()
        if self.enabled and os.name != "nt":
            import termios
            import tty
            self.saved = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
        return self

    def read(self):
        if not self.enabled:
            return []
        keys = []
        if os.name == "nt":
            import msvcrt
            while msvcrt.kbhit():
                char = msvcrt.getwch()
                if char in ("\x00", "\xe0"):
                    msvcrt.getwch()
                else:
                    keys.append(char)
        else:
            import select
            while select.select([sys.stdin], [], [], 0)[0]:
                char = sys.stdin.read(1)
                if not char:
                    break
                keys.append(char)
        return keys

    def __exit__(self, *args):
        if self.saved is not None:
            import termios
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self.saved)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="")
    if not sys.stdout.isatty():
        print("Open start.bat or run: python ascii_player.py")
        return
    console = enable_ansi()
    elapsed, speed, paused = 0.0, max(0.01, float(SPEED)), False
    previous_time = time.monotonic()
    previous_size = None
    try:
        sys.stdout.write(ESC + "?1049h" + ESC + "?25l" + ESC + "2J")
        with Keyboard() as keyboard:
            running = True
            while running:
                now = time.monotonic()
                if not paused:
                    elapsed += (now - previous_time) * speed
                previous_time = now
                for char in keyboard.read():
                    if char in ("\x1b", "\x03", "q", "Q"):
                        running = False
                    elif char == " ":
                        paused = not paused
                    elif char in ("+", "="):
                        speed = min(4.0, speed + 0.25)
                    elif char == "-":
                        speed = max(0.25, speed - 0.25)
                if not running:
                    break
                size = shutil.get_terminal_size((120, 45))
                if size != previous_size:
                    sys.stdout.write(ESC + "2J")
                    previous_size = size
                index = min(len(FRAMES) - 1, bisect_right(ENDS, elapsed * 1000 % ENDS[-1]))
                sys.stdout.write(render(index, elapsed, *size, paused, speed))
                sys.stdout.flush()
                time.sleep(max(0, 1 / 24 - (time.monotonic() - now)))
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(ESC + "0m" + ESC + "?25h" + ESC + "?1049l")
        sys.stdout.flush()
        if console is not None:
            kernel, handle, original_mode = console
            kernel.SetConsoleMode(handle, original_mode)


if __name__ == "__main__":
    main()
