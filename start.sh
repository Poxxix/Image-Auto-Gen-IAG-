#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [ ! -x ".venv/bin/python" ]; then
  echo "[INFO] .venv not found — running ./setup.sh first..."
  bash ./setup.sh
fi

if [ ! -f "frontend/dist/index.html" ] || [ -n "$(find frontend/src -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]; then
  echo "[INFO] Building latest frontend UI bundle..."
  npm --prefix frontend run build
fi

exec ./.venv/bin/python app.py "$@"
