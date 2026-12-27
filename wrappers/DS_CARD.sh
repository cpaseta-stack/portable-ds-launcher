#!/usr/bin/env bash
# Portable kit root = directory containing this script. Avoids .pyc/__pycache__.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export PYTHONDONTWRITEBYTECODE=1
if command -v portable-ds-launcher >/dev/null 2>&1; then
    exec portable-ds-launcher --root "$SCRIPT_DIR" "$@"
elif python3 -c "import portable_ds_launcher" >/dev/null 2>&1; then
    exec python3 -m portable_ds_launcher --root "$SCRIPT_DIR" "$@"
else
    cd "$SCRIPT_DIR"
    exec python3 launcher.py "$@"
fi
