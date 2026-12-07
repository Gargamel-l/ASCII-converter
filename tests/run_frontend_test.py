"""Run the HTTP server and client-controller integration tests together."""

from pathlib import Path
import subprocess
import sys
import tempfile

from test_converter import fixture


root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as directory:
    gif = Path(directory) / "fixture.gif"
    fixture(gif)
    server = subprocess.Popen(
        [sys.executable, "-u", "ascii_converter.py", "--no-browser"],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        for line in server.stdout:
            if line.startswith("http://"):
                result = subprocess.run(
                    ["node", str(root / "tests/test_frontend.cjs"), line.strip(), str(gif)],
                    cwd=root, check=False,
                )
                raise SystemExit(result.returncode)
        raise RuntimeError("The local server did not start")
    finally:
        server.terminate()
        server.wait(timeout=10)
