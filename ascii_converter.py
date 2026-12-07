"""Local GIF-to-ASCII app and command-line converter."""

from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import threading
from urllib.parse import parse_qs, quote, urlsplit
import uuid
import webbrowser

try:
    from ascii_core import (
        Animation, Cancelled, Options, convert_file, export_gif,
        export_player, export_text, render_size, title_font_size,
    )
except ModuleNotFoundError as error:
    if error.name == "PIL":
        raise SystemExit("Нужна библиотека Pillow. Открой start.bat или выполни: python -m pip install -r requirements.txt") from error
    raise


ROOT = Path(__file__).resolve().parent
MAX_UPLOAD = 100 * 1024 * 1024
EXPORTERS = {"gif": export_gif, "python": export_player, "text": export_text}


@dataclass
class Task:
    id: str
    status: str = "working"
    progress: float = 0
    message: str = "Подготовка…"
    cancel: threading.Event = field(default_factory=threading.Event)
    animation: Animation | None = None
    output: Path | None = None
    filename: str = ""

    def update(self, progress: float, message: str):
        self.progress = progress
        self.message = message

    def state(self) -> dict:
        data = {"id": self.id, "status": self.status, "progress": self.progress, "message": self.message}
        if self.animation is not None and self.status == "ready":
            data["animation"] = self.animation.metadata()
            width, height, _, _, header = render_size(self.animation)
            data["animation"]["output_size"] = [width, height]
            data["animation"]["title_size"] = title_font_size(width, self.animation.options)
            data["animation"]["header_height"] = header
        if self.output is not None and self.status == "ready":
            data["filename"] = self.filename
            data["size"] = self.output.stat().st_size
        return data


class AppState:
    def __init__(self, directory: Path, token: str | None = None):
        self.directory = directory
        self.token = token or secrets.token_urlsafe(32)
        self.tasks: OrderedDict[str, Task] = OrderedDict()
        self.lock = threading.Lock()
        self.threads: list[threading.Thread] = []

    def create(self) -> Task:
        with self.lock:
            if sum(task.status == "working" for task in self.tasks.values()) >= 3:
                raise ValueError("Дождись завершения текущей операции.")
            while len(self.tasks) >= 12:
                recent = [task.id for task in reversed(self.tasks.values()) if task.animation is not None]
                protected = set(recent[:2])
                oldest = next((key for key, task in self.tasks.items() if task.status != "working" and key not in protected), None)
                if oldest is None:
                    break
                self.tasks.pop(oldest)
                shutil.rmtree(self.directory / oldest, ignore_errors=True)
            task = Task(uuid.uuid4().hex)
            (self.directory / task.id).mkdir()
            self.tasks[task.id] = task
            return task

    def get(self, task_id: str) -> Task:
        with self.lock:
            if task_id not in self.tasks:
                raise KeyError("Операция не найдена. Открой GIF заново.")
            return self.tasks[task_id]

    @staticmethod
    def worker(task: Task, action):
        try:
            action()
            if task.cancel.is_set():
                raise Cancelled("Операция отменена.")
            task.progress = 1
            task.status = "ready"
            task.message = "Готово"
        except Cancelled:
            task.status = "cancelled"
            task.message = "Операция отменена"
        except Exception as error:
            task.status = "error"
            task.message = str(error) or type(error).__name__

    def convert(self, task: Task, path: Path, filename: str, options: Options):
        def action():
            task.animation = convert_file(path, options, source_name=filename, progress=task.update, cancel=task.cancel)
        self.start(task, action)

    def start(self, task: Task, action):
        thread = threading.Thread(target=self.worker, args=(task, action), daemon=True)
        with self.lock:
            self.threads = [item for item in self.threads if item.is_alive()]
            self.threads.append(thread)
            thread.start()

    def close(self):
        with self.lock:
            for task in self.tasks.values():
                task.cancel.set()
            threads = list(self.threads)
        for thread in threads:
            thread.join()

    def export(self, source: Task, kind: str) -> Task:
        if source.status != "ready" or source.animation is None:
            raise ValueError("Сначала конвертируй GIF.")
        if kind not in EXPORTERS:
            raise ValueError("Неизвестный формат экспорта.")
        task = self.create()
        animation = source.animation
        suffix = {"gif": ".gif", "python": ".zip", "text": ".zip"}[kind]
        stem = Path(animation.source_name.replace("\\", "/")).stem[:80]
        task.filename = (stem or "animation") + {"gif": "_ascii", "python": "_ascii_console", "text": "_ascii_frames"}[kind] + suffix
        output = self.directory / task.id / ("result" + suffix)

        def action():
            EXPORTERS[kind](animation, output, progress=task.update, cancel=task.cancel)
            task.output = output
        self.start(task, action)
        return task


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, state: AppState):
        self.state = state
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server: LocalServer

    def log_message(self, format, *args):
        pass

    def send_bytes(self, data: bytes, content_type: str, status=200, **headers):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)

    def json(self, data, status=200):
        self.send_bytes(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def request_data(self):
        parts = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        return parts.path, query

    def authorize(self, query):
        token = self.headers.get("X-ASCII-Token", "") or query.get("token", "")
        if not secrets.compare_digest(token, self.server.state.token):
            raise PermissionError("Нет доступа. Открой адрес из окна запуска конвертера.")
        origin = self.headers.get("Origin")
        host, port = self.server.server_address
        if origin and origin != f"http://{host}:{port}":
            raise PermissionError("Запрос с другого сайта отклонён.")

    def handle_errors(self, method):
        try:
            method()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except PermissionError as error:
            self.json({"error": str(error)}, 403)
        except KeyError as error:
            self.json({"error": str(error.args[0])}, 404)
        except (ValueError, json.JSONDecodeError) as error:
            self.json({"error": str(error)}, 400)
        except Exception as error:
            self.json({"error": str(error) or type(error).__name__}, 500)

    def do_GET(self):
        self.handle_errors(self.get)

    def get(self):
        path, query = self.request_data()
        static = {"/": "index.html", "/app.js": "app.js", "/styles.css": "styles.css", "/font.ttf": "../fonts/DejaVuSansMono.ttf"}
        if path in static:
            file = ROOT / "web" / static[path]
            content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            self.send_bytes(file.read_bytes(), content_type)
            return
        self.authorize(query)
        task = self.server.state.get(query.get("id", ""))
        if path == "/api/state":
            self.json(task.state())
        elif path == "/api/frame":
            if task.animation is None or task.status != "ready":
                raise ValueError("Анимация ещё не готова.")
            index = int(query.get("index", "0"))
            if not 0 <= index < len(task.animation.frames):
                raise ValueError("Кадр вне диапазона.")
            self.send_bytes(task.animation.frames[index], "application/octet-stream", Content_Encoding="deflate")
        elif path == "/download":
            if task.status != "ready" or task.output is None:
                raise ValueError("Экспорт ещё не готов.")
            self.send_response(200)
            self.send_header("Content-Type", "image/gif" if task.output.suffix == ".gif" else "application/zip")
            self.send_header("Content-Disposition", f"attachment; filename=ascii_result{task.output.suffix}; filename*=UTF-8''{quote(task.filename)}")
            self.send_header("Content-Length", str(task.output.stat().st_size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            with task.output.open("rb") as source:
                shutil.copyfileobj(source, self.wfile)
        else:
            raise KeyError("Страница не найдена.")

    def do_POST(self):
        self.handle_errors(self.post)

    def post(self):
        path, query = self.request_data()
        self.authorize(query)
        state = self.server.state
        if path == "/api/convert":
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_UPLOAD:
                raise ValueError("Выбери файл размером до 100 МБ.")
            options = Options.parse(json.loads(query.get("options", "{}")))
            filename = query.get("name", "animation.gif")[:200]
            task = state.create()
            source = state.directory / task.id / "input_image"
            try:
                remaining = length
                with source.open("wb") as output:
                    while remaining:
                        chunk = self.rfile.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise ValueError("Загрузка файла прервалась.")
                        output.write(chunk)
                        remaining -= len(chunk)
                state.convert(task, source, filename, options)
            except Exception:
                task.status = "error"
                raise
            self.json({"id": task.id})
        elif path == "/api/export":
            task = state.export(state.get(query.get("id", "")), query.get("format", "gif"))
            self.json({"id": task.id})
        elif path == "/api/cancel":
            state.get(query.get("id", "")).cancel.set()
            self.json({"ok": True})
        elif path == "/api/shutdown":
            with state.lock:
                for task in state.tasks.values():
                    task.cancel.set()
            self.json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            raise KeyError("Команда не найдена.")


def main():
    parser = argparse.ArgumentParser(description="GIF → ASCII: локальный конвертер")
    parser.add_argument("--input", type=Path, help="GIF или другое изображение для конвертации")
    parser.add_argument("--output", type=Path, help="Результат .gif, .py или .zip (TXT-кадры)")
    parser.add_argument("--columns", type=int, default=200)
    parser.add_argument("--mode", choices=("color", "gray", "mono"), default="color")
    parser.add_argument("--text", default="")
    parser.add_argument("--text-scale", type=float, default=0.04)
    parser.add_argument("--speed", type=float, default=1)
    parser.add_argument("--font-size", type=int, default=10)
    parser.add_argument("--frame-step", type=int, default=1)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.input:
        if not args.output:
            parser.error("Укажи --output.")
        if args.input.resolve() == args.output.resolve():
            parser.error("Исходный файл и результат должны иметь разные имена.")
        options = Options.parse({name: getattr(args, name) for name in ("columns", "mode", "text", "text_scale", "speed", "font_size", "frame_step")})
        animation = convert_file(args.input, options)
        extension = args.output.suffix.lower()
        exporter = {".gif": export_gif, ".py": export_player, ".zip": export_text}.get(extension)
        if exporter is None:
            parser.error("Формат результата: .gif, .py или .zip.")
        exporter(animation, args.output, progress=lambda value, message: print(f"\r{value:.0%} {message}", end="", flush=True))
        print(f"\nГотово: {args.output}")
        return
    with tempfile.TemporaryDirectory(prefix="gif_ascii_") as directory:
        state = AppState(Path(directory))
        with LocalServer(("127.0.0.1", args.port), state) as server:
            url = f"http://127.0.0.1:{server.server_port}/#{state.token}"
            print(f"\nGIF → ASCII Converter\n{url}\n\nНе закрывай это окно во время работы. Остановка: Ctrl+C.\n", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            try:
                server.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
            finally:
                state.close()


if __name__ == "__main__":
    main()
