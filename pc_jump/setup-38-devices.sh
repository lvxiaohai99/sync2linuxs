#!/usr/bin/env bash
# ==============================================================================
# setup-38-devices.sh — 在开发机 10.255.10.38 上新增「经 Windows PC 访问设备」路由
#
# 不修改 pc-jump.sh / setup-win-sshd.ps1，只调用现有命令追加网段。
#
# 拓扑（本机 PC 不走 Tailscale，用 38 能直连的局域网/组网 IP）：
#   38  --局域网/ZeroTier等-->  Windows PC  --局域网-->  设备
#   设备常见地址：192.168.3.1 / 172.20.65.* / 10.254.208.3
#
# 用法（在 38 上执行）：
#   cd ~/sync/pc_jump
#   chmod +x setup-38-devices.sh
#   ./setup-38-devices.sh
#
# 首次尚未做过 pc-jump setup 时，必须指定 PC 的「38 能 ping 通」的地址，例如：
#   ./setup-38-devices.sh --pc-ip 172.20.28.99 --pc-user lvhaitao
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PC_JUMP="${SCRIPT_DIR}/pc-jump.sh"

# 本次要追加/写入的设备网段（不含 10.255.10.*，避免在 38 上访问同网段绕路）
DEVICE_ROUTES=(
    "192.168.3.*"
    "172.20.65.*"
    "10.254.208.*"
)

# 默认跳板：本机 WLAN 地址（不用 Tailscale / ZeroTier）。若 38 ping 不通请改成实际可达 IP。
DEFAULT_PC_IP="172.20.28.99"
DEFAULT_PC_USER="lvhaitao"

PC_IP=""
PC_USER=""
PC_PORT="22"

usage() {
    cat <<EOF
用法: $0 [--pc-ip <PC可达IP>] [--pc-user <Windows用户名>] [--pc-port <端口>]

说明:
  - PC 跳板请用 38 能直连的地址（局域网 / ZeroTier 等），不要用 Tailscale 100.x。
  - 若 38 上已跑过 ./pc-jump.sh setup，本脚本只追加设备网段。
  - 若尚未 setup，需提供 --pc-ip 与 --pc-user（或使用下面默认值）。

本机 PC 当前地址（在 38 上先 ping 通再用作 --pc-ip）:
  172.20.28.99     WLAN（脚本默认，你指定的 PC 地址）
  192.168.3.100    以太网（设备 192.168.3 网段）
  192.168.3.105    以太网
  192.168.1.103    以太网
  192.168.193.62   ZeroTier（仅当 38 也在该组网时才可用）

示例:
  $0 --pc-ip ${DEFAULT_PC_IP} --pc-user ${DEFAULT_PC_USER}
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --pc-ip)   PC_IP="$2"; shift 2 ;;
        --pc-user) PC_USER="$2"; shift 2 ;;
        --pc-port) PC_PORT="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "[ERR ] 未知参数: $1" >&2; usage; exit 1 ;;
    esac
done

[[ -f "$PC_JUMP" ]] || { echo "[ERR ] 找不到 $PC_JUMP" >&2; exit 1; }
chmod +x "$PC_JUMP" 2>/dev/null || true

STATE_FILE="${PC_JUMP_STATE_FILE:-$HOME/.ssh/pc_jump.conf}"

echo "[INFO] 目标设备网段: ${DEVICE_ROUTES[*]}"
echo "[INFO] 跳板不使用 Tailscale，请确认 --pc-ip 是 38→PC 直连地址"

if [[ -f "$STATE_FILE" ]]; then
    # 若已有配置但用户显式传了新的 pc-ip，则用 setup 更新跳板地址并带上设备网段
    if [[ -n "$PC_IP" ]]; then
        PC_USER="${PC_USER:-$DEFAULT_PC_USER}"
        echo "[INFO] 已有配置，按指定跳板更新: ${PC_USER}@${PC_IP}:${PC_PORT}"
        # 合并已有路由 + 设备路由（交由 pc-jump setup 的 --routes 全量写入）
        # shellcheck disable=SC1090
        source "$STATE_FILE"
        MERGED="$(printf '%s %s\n' "${PC_ROUTES:-}" "${DEVICE_ROUTES[*]}" | tr ' ' '\n' | awk 'NF && !seen[$0]++' | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
        "$PC_JUMP" setup \
            --pc-ip "$PC_IP" \
            --pc-user "$PC_USER" \
            --pc-port "$PC_PORT" \
            --routes "$MERGED" \
            --non-interactive
    else
        echo "[INFO] 检测到已有 pc-jump 配置，追加设备网段…"
        "$PC_JUMP" add "${DEVICE_ROUTES[@]}"
    fi
else
    PC_IP="${PC_IP:-$DEFAULT_PC_IP}"
    PC_USER="${PC_USER:-$DEFAULT_PC_USER}"
    echo "[INFO] 首次配置：跳板=${PC_USER}@${PC_IP}:${PC_PORT}（直连，非 Tailscale）"
    echo "[INFO] 路由=${DEVICE_ROUTES[*]}"
    "$PC_JUMP" setup \
        --pc-ip "$PC_IP" \
        --pc-user "$PC_USER" \
        --pc-port "$PC_PORT" \
        --routes "${DEVICE_ROUTES[*]}" \
        --non-interactive
fi

echo
echo "[ OK ] 配置完成。在 38 上可直接："
echo "  ssh root@192.168.3.1"
echo "  ssh root@172.20.65.10"
echo "  ssh root@10.254.208.3"
echo
echo "建议先探测："
echo "  $PC_JUMP test"
echo "  $PC_JUMP test 192.168.3.1:22"
echo "  $PC_JUMP test 10.254.208.3:22"
echo "  $PC_JUMP test 172.20.65.10:22"
