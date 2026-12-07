#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [ ! -x .venv/bin/python ]; then
    python3 -m venv --system-site-packages .venv
fi
if ! .venv/bin/python -c 'from PIL import Image; import PIL; assert (10,4) <= tuple(int(x) for x in PIL.__version__.split(".")[:2]) < (13,0)' 2>/dev/null; then
    .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python ascii_converter.py
