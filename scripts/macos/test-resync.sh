#!/usr/bin/env bash
# macOS：清空 bisync 状态并 --resync
# 可叠加参数，例如：./scripts/macos/test-resync.sh --path utils
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
STATE="${HOME}/Library/Caches/rclone/bisync"

echo "========== 强制 resync =========="
if [[ -d "$STATE" ]]; then
  echo "清空状态目录: $STATE"
  rm -rf "$STATE"/* 2>/dev/null || true
fi

exec "$HERE/sync.sh" --resync "$@"
