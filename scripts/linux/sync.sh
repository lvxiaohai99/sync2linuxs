#!/usr/bin/env bash
# Linux 日常同步入口 → scripts/sync.py
#
# 用法示例：
#   ./scripts/linux/sync.sh
#   ./scripts/linux/sync.sh --path utils --conflict a-wins
#   ./scripts/linux/sync.sh --path ops --path x509 --conflict a-wins
#   ./scripts/linux/sync.sh --path ops,x509 --conflict a-wins
#   ./scripts/linux/sync.sh --path utils --mirror a-to-b --force
#   ./scripts/linux/sync.sh --path utils --mirror a-to-b --force --no-exclude
#
# 参数（与 Windows / macOS / sync.py 一致）：
#   --path DIR[,DIR...] 只同步 sync 下子目录（可重复或逗号分隔）
#   --conflict MODE     双向冲突：keep-both|newer|a-wins|b-wins
#   --mirror a-to-b|b-to-a  强制单向整目录覆盖
#   --no-exclude        忽略 .syncignore（完整镜像）
#   --force             允许大批量删除
#   --resync            重建基准
#   --dry-run           只打印命令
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
