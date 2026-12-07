import ast
import base64
from dataclasses import replace
import http.client
import io
import json
import re
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import zipfile
import zlib

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ascii_core import Options, Cancelled, convert_file, convert_frame, export_gif, export_player, export_text, grid_size, render_frame, render_size, title_font_size, player_source
from ascii_converter import AppState, LocalServer


def fixture(path):
    palette = [0, 0, 0, 255, 40, 40, 40, 230, 120, 80, 120, 255] + [0] * (768 - 12)
    frames = []
    for index in range(4):
        image = Image.new("P", (80, 60), 0)
        image.putpalette(palette)
        draw = ImageDraw.Draw(image)
        draw.rectangle((8 + index * 12, 8, 24 + index * 12, 32), fill=index % 3 + 1)
        frames.append(image)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=[40, 80, 120, 160], transparency=0, disposal=[2, 3, 2, 2], loop=0, optimize=False)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "input.gif"
        fixture(self.source)
        self.options = Options(columns=80, font_size=6, text="МЯУ!")
        self.animation = convert_file(self.source, self.options)

    def tearDown(self):
        self.temp.cleanup()

    def test_disposal_transparency_and_variable_timing(self):
        self.assertEqual(self.animation.durations, [40, 80, 120, 160])
        self.assertEqual((self.animation.columns, self.animation.rows), (80, 30))
        with Image.open(self.source) as source:
            for index in range(4):
                source.seek(index)
                expected = convert_frame(source.convert("RGBA"), (80, 30), self.options)
                self.assertEqual(self.animation.cells(index), expected)
                self.assertTrue(all(32 <= char <= 126 for char in expected[::2]))
                self.assertEqual(expected[0], 32)
        self.assertEqual(len(set(self.animation.frames)), 4)

    def test_step_preserves_skipped_time_and_speed(self):
        result = convert_file(self.source, replace(self.options, frame_step=2, speed=2))
        self.assertEqual(result.durations, [60, 140])
        self.assertEqual(len(result.frames), 2)

    def test_static_input_and_portrait_cap(self):
        source = self.root / "static.png"
        Image.new("RGBA", (20, 2000), (240, 20, 90, 255)).save(source)
        result = convert_file(source, Options(columns=400))
        self.assertEqual(result.rows, 240)
        self.assertLess(result.columns, 400)
        self.assertEqual(result.durations, [100])
        self.assertEqual(grid_size((100, 100), 400), (400, 200))

    def test_animated_webp_and_apng_timings(self):
        frames = [Image.new("RGBA", (40, 30), color) for color in ("red", "green", "blue")]
        webp = self.root / "animated.webp"
        frames[0].save(webp, save_all=True, append_images=frames[1:], duration=[60, 130, 70], lossless=True, loop=0)
        result = convert_file(webp, Options(columns=40))
        self.assertEqual(result.durations, [60, 130, 70])
        self.assertEqual(len(result.frames), 3)
        apng = self.root / "animated.png"
        poster = Image.new("RGBA", (40, 30), "white")
        poster.save(apng, save_all=True, append_images=frames, default_image=True, duration=[60, 130, 70], loop=0)
        result = convert_file(apng, Options(columns=40))
        self.assertEqual(result.durations, [60, 130, 70])
        self.assertEqual(len(result.frames), 3)

    def test_high_detail_and_gray_palette(self):
        source = self.root / "square.png"
        Image.new("RGB", (40, 40), "orange").save(source)
        result = convert_file(source, Options(columns=400, mode="gray"))
        self.assertEqual((result.columns, result.rows), (400, 200))
        self.assertEqual(len(result.cells(0)), 400 * 200 * 2)
        self.assertTrue(all(232 <= color <= 255 for color in result.cells(0)[1::2]))

    def test_monochrome_and_white_background(self):
        white = Options(columns=80, mode="mono", background="#ffffff")
        result = convert_file(self.source, white)
        self.assertEqual(set(result.cells(0)[1::2]), {16})
        image = render_frame(result, 0)
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))

    def test_title_scales_with_grid_and_pixel_size(self):
        small = convert_file(self.source, replace(self.options, columns=100, font_size=10, text_scale=0.04))
        large = convert_file(self.source, replace(self.options, columns=200, font_size=10, text_scale=0.04))
        a, b = render_size(small), render_size(large)
        self.assertEqual(b[0], a[0] * 2)
        self.assertEqual(b[4], a[4] * 2)
        self.assertEqual(title_font_size(b[0], large.options), title_font_size(a[0], small.options) * 2)
        wider_text = replace(large, options=replace(large.options, text_scale=0.08))
        self.assertEqual(render_size(wider_text)[4], b[4] * 2)

    def test_gif_export_timing_dimensions_and_loop(self):
        path = self.root / "output.gif"
        export_gif(self.animation, path)
        with Image.open(path) as output:
            self.assertEqual(output.size, render_size(self.animation)[:2])
            self.assertEqual(output.n_frames, 4)
            self.assertEqual(output.info["loop"], 0)
            durations = []
            for index in range(4):
                output.seek(index)
                durations.append(output.info["duration"])
            self.assertEqual(durations, self.animation.durations)

    def test_player_is_standalone_and_payload_is_exact(self):
        path = self.root / "player.py"
        export_player(self.animation, path)
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        constants = {}
        for item in tree.body:
            if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name) and item.targets[0].id in ("MESSAGE", "DATA", "FRAMES"):
                constants[item.targets[0].id] = ast.literal_eval(item.value)
        self.assertEqual(constants["MESSAGE"], self.options.text)
        self.assertEqual(constants["DATA"]["durations"], self.animation.durations)
        for index, value in enumerate(constants["FRAMES"]):
            self.assertEqual(zlib.decompress(base64.b85decode(value)), self.animation.cells(index))
        imports = {item.module for item in ast.walk(tree) if isinstance(item, ast.ImportFrom)}
        self.assertNotIn("PIL", imports)
        self.assertNotIn("tkinter", imports)
        self.assertNotIn("tkinter", source)
        archive = self.root / "player.zip"
        export_player(self.animation, archive)
        with zipfile.ZipFile(archive) as result:
            self.assertIn("start.bat", result.namelist())
            compile(result.read("ascii_player.py"), "ascii_player.py", "exec")

    def test_console_resize_controls_and_restore(self):
        animation = convert_file(self.source, replace(self.options, columns=400))
        module = types.ModuleType("generated_player")
        exec(compile(player_source(animation), "generated_player.py", "exec"), module.__dict__)
        for columns, rows in ((80, 24), (160, 65), (240, 150), (20, 8)):
            output = module.render(0, 1, columns, rows)
            plain = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", output)
            self.assertEqual(len(plain.splitlines()), rows - 1)
            self.assertTrue(all(len(line) == columns - 1 for line in plain.splitlines()))
            _, y, width, height, _, _ = module.layout(columns - 1, rows - 1)
            self.assertLessEqual(y + height, rows - 2)
        self.assertGreater(module.layout(240, 150)[2], module.layout(80, 24)[2])
        self.assertGreater(module.layout(240, 150)[5], module.layout(80, 24)[5])

        class Output(io.StringIO):
            def isatty(self):
                return True

        class Clock:
            value = 0
            def monotonic(self):
                return self.value
            def sleep(self, duration):
                self.value += max(0.05, duration)

        class Keys:
            restored = False
            def __init__(self):
                self.values = iter(([" "], ["+"], [" "], [], ["-"], ["\x1b"]))
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.restored = True
            def read(self):
                return next(self.values)

        clock, output, keys = Clock(), Output(), Keys()
        with patch.object(module, "Keyboard", return_value=keys), patch.object(module, "enable_ansi", return_value=None), patch.object(module.sys, "stdout", output), patch.object(module.time, "monotonic", clock.monotonic), patch.object(module.time, "sleep", clock.sleep), patch.object(module.shutil, "get_terminal_size", return_value=(100, 40)):
            module.main()
        self.assertTrue(keys.restored)
        self.assertIn("PAUSED", output.getvalue())
        self.assertTrue(output.getvalue().endswith(module.ESC + "?1049l"))
        self.assertIn(module.ESC + "?25h", output.getvalue())

    def test_text_export_and_cancellation_keep_existing_file(self):
        path = self.root / "text.zip"
        export_text(self.animation, path)
        with zipfile.ZipFile(path) as archive:
            metadata = json.loads(archive.read("animation.json"))
            self.assertEqual(metadata["durations"], self.animation.durations)
            rows = archive.read("frame_00000.txt").decode().splitlines()
            self.assertEqual(len(rows), self.animation.rows)
        cancel = threading.Event()
        target = self.root / "cancel.gif"
        target.write_bytes(b"old-result")
        def progress(value, message):
            cancel.set()
        with self.assertRaises(Cancelled):
            export_gif(self.animation, target, progress=progress, cancel=cancel)
        self.assertEqual(target.read_bytes(), b"old-result")
        self.assertFalse(target.with_name("cancel.gif.part").exists())

    def test_invalid_settings_and_bad_input(self):
        for values in ({"columns": 0}, {"speed": 0}, {"speed": float("nan")}, {"chars": "а"}, {"mode": "unknown"}, {"invert": "no"}):
            with self.assertRaises(ValueError):
                Options.parse(values)
        broken = self.root / "bad.gif"
        broken.write_bytes(b"not a GIF")
        with self.assertRaises(Exception):
            convert_file(broken, self.options)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = AppState(self.root)
        self.server = LocalServer(("127.0.0.1", 0), self.state)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, method, path, body=None, token=True, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        headers = {"X-ASCII-Token": self.state.token} if token else {}
        if origin:
            headers["Origin"] = origin
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def wait(self, task_id):
        for _ in range(100):
            _, _, body = self.request("GET", "/api/state?id=" + task_id)
            state = json.loads(body)
            if state["status"] != "working":
                return state
            time.sleep(0.02)
        self.fail("Worker did not finish")

    def test_auth_upload_frame_and_export(self):
        self.assertEqual(self.request("GET", "/api/state?id=x", token=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/shutdown", origin="https://example.com")[0], 403)
        self.assertEqual(self.request("GET", "/../../etc/passwd")[0], 404)
        source = self.root / "sample.gif"
        fixture(source)
        params = urlencode({"name": "Тест.gif", "options": json.dumps({"columns": 80})})
        status, _, data = self.request("POST", "/api/convert?" + params, source.read_bytes())
        self.assertEqual(status, 200)
        task_id = json.loads(data)["id"]
        ready = self.wait(task_id)
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(ready["animation"]["frame_count"], 4)
        status, headers, raw = self.request("GET", f"/api/frame?id={task_id}&index=0")
        self.assertEqual(headers["Content-Encoding"], "deflate")
        self.assertEqual(len(zlib.decompress(raw)), 80 * 30 * 2)
        status, _, response = self.request("POST", f"/api/export?id={task_id}&format=python")
        export_id = json.loads(response)["id"]
        self.assertEqual(self.wait(export_id)["status"], "ready")
        status, headers, data = self.request("GET", "/download?id=" + export_id)
        self.assertEqual(status, 200)
        self.assertTrue(data.startswith(b"PK"))

    def test_pruning_keeps_recent_animation(self):
        source = self.root / "sample.gif"
        fixture(source)
        current = self.state.create()
        current.animation = convert_file(source, Options(columns=40))
        current.status = "ready"
        for _ in range(20):
            task = self.state.create()
            task.status = "ready"
        self.assertIs(self.state.get(current.id), current)
        self.assertLessEqual(len(self.state.tasks), 12)


if __name__ == "__main__":
    unittest.main()
