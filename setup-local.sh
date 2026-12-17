#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python test_splice.py
if command -v codex >/dev/null; then
  codex mcp add splice-local -- "$PWD/.venv/bin/python" "$PWD/server.py"
fi
if command -v claude >/dev/null; then
  claude mcp add --scope user --transport stdio splice-local -- "$PWD/.venv/bin/python" "$PWD/server.py"
fi
