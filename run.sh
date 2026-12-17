#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ -x ".venv/bin/python" ]; then
    exec ".venv/bin/python" main.py "$@"
fi

PY_CMD=""
if command -v python3 >/dev/null 2>&1; then
    PY_CMD="python3"
elif command -v python >/dev/null 2>&1; then
    PY_CMD="python"
else
    echo "[ERROR] Python 3.10+ was not found. Please install Python 3 first."
    exit 1
fi

echo "[RetroArch Companion] First-time setup: creating .venv and installing dependencies..."
"$PY_CMD" -m venv .venv
".venv/bin/python" -m pip install -r requirements.txt
exec ".venv/bin/python" main.py "$@"
