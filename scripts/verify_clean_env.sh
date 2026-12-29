#!/usr/bin/env bash
# Authoritative local gate (no cloud CI, Q3-A): full clean venv in a throwaway directory.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ROOT/.venv-check"

rm -rf "$VENV"
python -m venv "$VENV"
PYTHON="$VENV/bin/python"

"$PYTHON" -m pip install --upgrade pip
(cd "$ROOT" && "$PYTHON" -m pip install -e ".[dev,api,driver]")

"$PYTHON" -m ruff check .
"$PYTHON" -m ruff format --check .
"$PYTHON" -m mypy .
"$PYTHON" -m pytest -q

echo "CLEAN ENV OK"
