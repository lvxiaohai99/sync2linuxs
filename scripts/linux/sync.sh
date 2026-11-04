#!/usr/bin/env bash
# Linux 日常同步入口 → scripts/sync.py
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[ERROR] 未找到 python3" >&2
  exit 2
fi

exec "$PY" "$ROOT/scripts/sync.py" "$@"
