#!/usr/bin/env bash
# macOS：确认后强制同步（绕过 max-delete）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

echo ""
echo "============================================================"
echo "  强制同步（rclone bisync --force）"
echo "============================================================"
echo ""
echo "作用：绕过 --max-delete 保护。风险：删错难恢复。"
echo ""
read -r -p "确认强制执行？请输入 YES（其他任意内容则取消）: " answer
if [[ "$answer" != "YES" ]]; then
  echo "已取消。"
  exit 0
fi

exec "$HERE/sync.sh" --force
