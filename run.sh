#!/usr/bin/env bash
# Arranca el servidor. En Termux usa "python"; en Linux suele ser "python3".
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
exec "$PY" -m app.server --port "${1:-8080}"
