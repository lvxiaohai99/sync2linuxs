#!/usr/bin/env bash
# macOS 一键部署 → scripts/sync.py --deploy（写配置 + 首次同步 + cron）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
cd "$ROOT"
chmod +x "$HERE"/*.sh 2>/dev/null || true

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[ERROR] 未找到 python3" >&2
  exit 2
fi

exec "$PY" "$ROOT/scripts/sync.py" --deploy "$@"
