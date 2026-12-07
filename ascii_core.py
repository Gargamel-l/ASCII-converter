"""GIF decoding, ASCII conversion and exports."""

from __future__ import annotations

import base64
import colorsys
from dataclasses import asdict, dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
import threading
from typing import Callable
import warnings
import zipfile
import zlib

from PIL import GifImagePlugin, Image, ImageDraw, ImageEnhance, ImageFont, UnidentifiedImageError


ROOT = Path(__file__).resolve().parent
DEFAULT_CHARS = " .,:;irsXA253hMHGS#9B&@"
LEVELS = (0, 95, 135, 175, 215, 255)
PALETTE = (
    [(0, 0, 0), (128, 0, 0), (0, 128, 0), (128, 128, 0),
     (0, 0, 128), (128, 0, 128), (0, 128, 128), (192, 192, 192),
     (128, 128, 128), (255, 0, 0), (0, 255, 0), (255, 255, 0),
     (0, 0, 255), (255, 0, 255), (0, 255, 255), (255, 255, 255)]
    + [(r, g, b) for r in LEVELS for g in LEVELS for b in LEVELS]
    + [(8 + i * 10,) * 3 for i in range(24)]
)
PALETTE_HEX = ["#%02x%02x%02x" % color for color in PALETTE]
PALETTE_IMAGE = Image.new("P", (1, 1))
PALETTE_IMAGE.putpalette([channel for color in PALETTE for channel in color])
Progress = Callable[[float, str], None]


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Options:
    columns: int = 200
    mode: str = "color"
    background: str = "#000000"
    chars: str = DEFAULT_CHARS
    brightness: float = 1.0
    contrast: float = 1.1
    gamma: float = 0.85
    invert: bool = False
    speed: float = 1.0
    frame_step: int = 1
    font_size: int = 10
    text: str = ""
    text_scale: float = 0.04
    effect: str = "wave"

    @classmethod
    def parse(cls, values: dict | None = None) -> Options:
        values = values or {}
        if not isinstance(values, dict):
            raise ValueError("Некорректные настройки.")
        unknown = set(values) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError("Неизвестные настройки: " + ", ".join(sorted(unknown)))
        try:
            options = cls(**values)
            for name, low, high in (
                ("columns", 32, 400), ("frame_step", 1, 20), ("font_size", 6, 20),
            ):
                value = getattr(options, name)
                if type(value) is not int or not low <= value <= high:
                    raise ValueError(f"{name}: допустимые значения {low}–{high}.")
            for name, low, high in (
                ("brightness", 0.25, 3), ("contrast", 0.25, 3),
                ("gamma", 0.2, 3), ("speed", 0.25, 4),
                ("text_scale", 0.01, 0.15),
            ):
                value = getattr(options, name)
                if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                    raise ValueError(f"{name}: допустимые значения {low}–{high}.")
            if options.mode not in ("color", "gray", "mono"):
                raise ValueError("Неизвестный цветовой режим.")
            if options.background not in ("#000000", "#ffffff"):
                raise ValueError("Выбери чёрный или белый фон.")
            if not isinstance(options.chars, str) or not 2 <= len(options.chars) <= 100:
                raise ValueError("В наборе должно быть от 2 до 100 символов.")
            if any(not 32 <= ord(char) <= 126 for char in options.chars):
                raise ValueError("Набор должен состоять из печатных ASCII-символов.")
            if type(options.invert) is not bool:
                raise ValueError("Некорректное значение инверсии.")
            if not isinstance(options.text, str) or len(options.text) > 250:
                raise ValueError("Текст сверху — не более 250 символов.")
            if any(ord(char) < 32 for char in options.text):
                raise ValueError("Текст сверху должен быть в одну строку.")
            if options.effect not in ("wave", "scroll", "static"):
                raise ValueError("Неизвестная анимация текста.")
            return options
        except (TypeError, AttributeError) as error:
            raise ValueError("Некорректные настройки.") from error


@dataclass
class Animation:
    columns: int
    rows: int
    frames: list[bytes]
    durations: list[int]
    options: Options
    source_name: str
    source_size: tuple[int, int]
    source_frames: int

    def cells(self, index: int) -> bytes:
        return zlib.decompress(self.frames[index])

    def metadata(self) -> dict:
        return {
            "columns": self.columns, "rows": self.rows,
            "frame_count": len(self.frames), "durations": self.durations,
            "duration_ms": sum(self.durations), "options": asdict(self.options),
            "source_name": self.source_name, "source_size": self.source_size,
            "source_frames": self.source_frames, "palette": PALETTE_HEX,
        }


def check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled("Операция отменена.")


def grid_size(size: tuple[int, int], columns: int) -> tuple[int, int]:
    width, height = size
    rows = max(1, round(columns * height / width * 0.5))
    if rows > 240:
        columns = max(1, round(columns * 240 / rows))
        rows = 240
    return columns, rows


def convert_frame(frame: Image.Image, size: tuple[int, int], options: Options) -> bytes:
    rgba = frame.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    alpha = rgba.getchannel("A").tobytes()
    rgb = Image.new("RGB", size, options.background)
    rgb.paste(rgba, mask=rgba.getchannel("A"))
    rgb = ImageEnhance.Contrast(rgb).enhance(options.contrast)
    rgb = ImageEnhance.Brightness(rgb).enhance(options.brightness)
    luminance = rgb.convert("L").tobytes()
    indices = rgb.quantize(palette=PALETTE_IMAGE, dither=Image.Dither.NONE).tobytes()
    white = options.background == "#ffffff"
    reverse = options.invert != white
    lut = [
        ord(options.chars[round((1 - (i / 255) ** options.gamma if reverse else (i / 255) ** options.gamma) * (len(options.chars) - 1))])
        for i in range(256)
    ]
    packed = bytearray(size[0] * size[1] * 2)
    for index, (level, color, opacity) in enumerate(zip(luminance, indices, alpha)):
        char = lut[level] if opacity >= 32 else 32
        if options.mode == "mono":
            color = 16 if white else 231
        elif options.mode == "gray":
            color = 232 + round(level / 255 * 23)
        packed[index * 2] = char
        packed[index * 2 + 1] = color
    return bytes(packed)


def convert_file(
    path: Path, options: Options, *, source_name: str | None = None,
    progress: Progress | None = None, cancel: threading.Event | None = None,
) -> Animation:
    options = Options.parse(asdict(options))
    frames, durations = [], []
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            opened = Image.open(path)
        except UnidentifiedImageError as error:
            raise ValueError("Не удалось открыть изображение. Выбери исправный GIF, WebP, APNG, PNG или JPG.") from error
        with opened as source:
            first = 1 if source.info.get("default_image", False) else 0
            count = getattr(source, "n_frames", 1) - first
            size = grid_size(source.size, options.columns)
            source_size = source.size
            for index in range(count):
                check_cancel(cancel)
                source.seek(index + first)
                source.load()
                duration = max(10, int(source.info.get("duration", 100) or 100))
                if index % options.frame_step == 0:
                    # Pillow composes GIF disposal and transparency on seek().
                    cells = convert_frame(source.convert("RGBA"), size, options)
                    frames.append(zlib.compress(cells, 6))
                    durations.append(duration)
                else:
                    durations[-1] += duration
                if progress:
                    progress((index + 1) / count, f"Кадр {index + 1} из {count}")
    durations = [max(10, round(duration / options.speed / 10) * 10) for duration in durations]
    return Animation(*size, frames, durations, options, source_name or path.name, source_size, count)


@lru_cache(maxsize=24)
def load_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = (
        ROOT / "fonts" / "DejaVuSansMono.ttf",
        Path("C:/Windows/Fonts/consola.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/System/Library/Fonts/Menlo.ttc"),
    )
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.truetype("DejaVuSansMono.ttf", size)


def title_font_size(width: int, options: Options) -> int:
    return max(8, round(width * options.text_scale))


def render_size(animation: Animation) -> tuple[int, int, int, int, int]:
    font = load_font(animation.options.font_size)
    cell_width = max(1, round(font.getlength("M")))
    cell_height = cell_width * 2
    width = animation.columns * cell_width
    header = round(title_font_size(width, animation.options) * 2.5) if animation.options.text else 0
    return width, animation.rows * cell_height + header, cell_width, cell_height, header


@lru_cache(maxsize=2048)
def glyph_mask(char: int, font_size: int, width: int, height: int) -> Image.Image:
    mask = Image.new("L", (width, height))
    ImageDraw.Draw(mask).text((0, 0), chr(char), font=load_font(font_size), fill=255)
    return mask


def draw_title(image: Image.Image, animation: Animation, seconds: float, header: int) -> None:
    options = animation.options
    if not options.text:
        return
    size = title_font_size(image.width, options)
    font = load_font(size)
    advance = font.getlength("M")
    total = advance * len(options.text)
    origins = [(image.width - total) / 2]
    if options.effect == "scroll" or total > image.width - 24:
        cycle = total + image.width * 0.25
        start = image.width - (seconds * image.width * 0.08) % (cycle + image.width)
        origins = [start]
    draw = ImageDraw.Draw(image)
    for origin in origins:
        for index, char in enumerate(options.text):
            y = header / 3
            if options.effect == "wave":
                y += math.sin(seconds * 4 - index * 0.5) * size * 0.3
            rgb = colorsys.hsv_to_rgb((index * 0.055 + seconds * 0.12) % 1, 0.55, 1)
            color = tuple(round(channel * 255) for channel in rgb)
            if options.mode != "color":
                color = (0, 0, 0) if options.background == "#ffffff" else (255, 255, 255)
            draw.text((origin + index * advance, y), char, font=font, fill=color)


def render_frame(animation: Animation, index: int, seconds: float | None = None) -> Image.Image:
    width, height, cell_width, cell_height, header = render_size(animation)
    image = Image.new("RGB", (width, height), animation.options.background)
    cells = animation.cells(index)
    for offset in range(0, len(cells), 2):
        char, color = cells[offset], cells[offset + 1]
        if char == 32:
            continue
        pixel = offset // 2
        x, y = pixel % animation.columns, pixel // animation.columns
        mask = glyph_mask(char, animation.options.font_size, cell_width, cell_height)
        image.paste(PALETTE[color], (x * cell_width, header + y * cell_height), mask)
    draw_title(image, animation, sum(animation.durations[:index]) / 1000 if seconds is None else seconds, header)
    return image


def export_gif(animation: Animation, path: Path, progress: Progress | None = None, cancel=None) -> None:
    temporary = path.with_name(path.name + ".part")
    try:
        with temporary.open("wb") as output:
            for index, duration in enumerate(animation.durations):
                check_cancel(cancel)
                image = render_frame(animation, index).quantize(palette=PALETTE_IMAGE, dither=Image.Dither.NONE)
                if index == 0:
                    header, _ = GifImagePlugin.getheader(image, info={"loop": 0, "background": 15 if animation.options.background == "#ffffff" else 0})
                    for block in header:
                        output.write(block)
                remaining = duration
                while remaining:
                    check_cancel(cancel)
                    piece = min(655350, remaining)
                    for block in GifImagePlugin.getdata(image, duration=piece, disposal=2, include_color_table=True):
                        output.write(block)
                    remaining -= piece
                if progress:
                    progress((index + 1) / len(animation.frames), f"Сохраняю кадр {index + 1} из {len(animation.frames)}")
            output.write(b";")
        check_cancel(cancel)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@lru_cache(maxsize=512)
def title_glyph(char: str) -> list[str]:
    image = Image.new("L", (6, 11))
    ImageDraw.Draw(image).text((0, -1), char, font=load_font(9), fill=255)
    image = image.resize((5, 7), Image.Resampling.LANCZOS)
    return ["".join("#" if image.getpixel((x, y)) >= 70 else " " for x in range(5)) for y in range(7)]


def player_source(animation: Animation) -> str:
    template = (ROOT / "player_template.py").read_text(encoding="utf-8")
    payload = {
        "columns": animation.columns, "rows": animation.rows,
        "durations": animation.durations, "palette": PALETTE_HEX,
        "background": animation.options.background, "effect": animation.options.effect,
        "mode": animation.options.mode,
        "text_scale": animation.options.text_scale,
        "glyphs": {char: title_glyph(char) for char in dict.fromkeys(
            "".join(chr(code) for code in range(32, 127))
            + "".join(chr(code) for code in range(0x400, 0x450))
            + animation.options.text
        )},
    }
    frames = [base64.b85encode(frame).decode("ascii") for frame in animation.frames]
    source = template.replace("__ANIMATION_DATA__", repr(payload))
    source = source.replace("__ANIMATION_FRAMES__", repr(frames))
    source = source.replace("__USER_MESSAGE__", repr(animation.options.text))
    compile(source, "ascii_player.py", "exec")
    return source


def export_player(animation: Animation, path: Path, progress=None, cancel=None) -> None:
    check_cancel(cancel)
    source = player_source(animation)
    temporary = path.with_name(path.name + ".part")
    try:
        if path.suffix.lower() == ".py":
            temporary.write_text(source, encoding="utf-8")
        else:
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("ascii_player.py", source)
                archive.writestr("start.bat", PLAYER_BAT)
                archive.writestr("README.txt", "Положи файлы в одну папку и открой start.bat.\nАнимация запускается в консоли. Python 3.10+; сторонние библиотеки не нужны.\nMESSAGE в начале скрипта — текст сверху. SPEED — скорость.\nПробел — пауза, + / - — скорость, Esc или Ctrl+C — выход.\nРазмер картинки и текста подстраивается под окно терминала.\nДля большей детализации разверни терминал или уменьши размер его шрифта.\n")
        check_cancel(cancel)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    if progress:
        progress(1, "Консольный плеер готов")


def export_text(animation: Animation, path: Path, progress=None, cancel=None) -> None:
    temporary = path.with_name(path.name + ".part")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("animation.json", json.dumps(animation.metadata(), ensure_ascii=False, indent=2))
            for index in range(len(animation.frames)):
                check_cancel(cancel)
                chars = animation.cells(index)[::2].decode("ascii")
                text = "\n".join(chars[start:start + animation.columns] for start in range(0, len(chars), animation.columns))
                archive.writestr(f"frame_{index:05d}.txt", text)
                if progress:
                    progress((index + 1) / len(animation.frames), f"Кадр {index + 1}")
        check_cancel(cancel)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


PLAYER_BAT = """@echo off
setlocal
cd /d "%~dp0"
set "ASCII_PYTHON="
for %%V in (315 314 313 312 311 310) do if not defined ASCII_PYTHON if exist "%LOCALAPPDATA%\\Programs\\Python\\Python%%V\\python.exe" set "ASCII_PYTHON=%LOCALAPPDATA%\\Programs\\Python\\Python%%V\\python.exe"
if defined ASCII_PYTHON goto local_python
py -3 -u ascii_player.py
goto finished
:local_python
"%ASCII_PYTHON%" -u ascii_player.py
:finished
if errorlevel 1 pause
""".replace("\n", "\r\n")
