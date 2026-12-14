#!/usr/bin/env bash
# 打开双服务器目录同步图形界面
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

exec "$PY" "$ROOT/scripts/gui.py" "$@"
