#!/usr/bin/env bash
# macOS：确认后强制同步（绕过 max-delete）
# 其余参数原样传给 sync.sh，例如：
#   ./scripts/macos/sync-force.sh --path utils --mirror a-to-b --no-exclude
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

echo ""
echo "============================================================"
echo "  强制同步（--force，可叠加 --path / --mirror / --no-exclude）"
echo "============================================================"
echo ""
echo "作用：绕过删除保护。风险：删错难恢复。"
echo "额外参数: ${*:-（无）}"
echo ""
read -r -p "确认强制执行？请输入 YES（其他任意内容则取消）: " answer
if [[ "$answer" != "YES" ]]; then
  echo "已取消。"
  exit 0
fi

exec "$HERE/sync.sh" --force "$@"
