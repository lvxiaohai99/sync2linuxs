#!/usr/bin/env bash
# ==============================================================================
# pc-jump.sh — 通过 Tailscale 上的 Windows PC 进行 SSH / SCP 跳转管理脚本
#
# 功能概览:
#   1. 自动发现 Tailscale 网络中的 Windows PC 节点（也可手动指定 IP）
#   2. 一键推送本机 SSH 公钥到 Windows OpenSSH Server（自动兼容管理员组与无 BOM 编码）
#   3. 自动管理 ~/.ssh/config 的 ProxyJump 规则（配置后直接 ssh/scp 目标 IP 即可透明跳转）
#   4. 支持随时增删目标跳转网段/IP、连通性诊断、以及临时 ssh/scp/端口转发命令
# ==============================================================================

set -euo pipefail

SCRIPT_NAME="$(basename "$0")"
SSH_DIR="${PC_JUMP_SSH_DIR:-$HOME/.ssh}"
SSH_CONFIG="${PC_JUMP_SSH_CONFIG:-$SSH_DIR/config}"
STATE_FILE="${PC_JUMP_STATE_FILE:-$SSH_DIR/pc_jump.conf}"

MARKER_BEGIN="# >>> pc-jump managed start >>>"
MARKER_END="# <<< pc-jump managed end <<<"

DEFAULT_ALIAS="win-pc"
DEFAULT_PORT="22"
DEFAULT_ROUTES="10.255.10.* 192.168.3.* 10.254.208.*"

# 颜色输出
if [[ -t 1 ]]; then
    C_GREEN='\033[0;32m'
    C_YELLOW='\033[1;33m'
    C_RED='\033[0;31m'
    C_CYAN='\033[0;36m'
    C_BOLD='\033[1m'
    C_RESET='\033[0m'
else
    C_GREEN='' C_YELLOW='' C_RED='' C_CYAN='' C_BOLD='' C_RESET=''
fi

info()  { printf "${C_CYAN}[INFO]${C_RESET} %s\n" "$*"; }
ok()    { printf "${C_GREEN}[ OK ]${C_RESET} %s\n" "$*"; }
warn()  { printf "${C_YELLOW}[WARN]${C_RESET} %s\n" "$*" >&2; }
err()   { printf "${C_RED}[ERR ]${C_RESET} %s\n" "$*" >&2; }
die()   { err "$*"; exit 1; }

usage() {
    cat <<EOF
${C_BOLD}用法:${C_RESET}
  $SCRIPT_NAME <子命令> [参数...]

${C_BOLD}核心配置命令:${C_RESET}
  setup [选项]                初始化或更新 Windows PC 跳板配置（推荐首次使用）
      --pc-ip <IP>              Windows PC 的 Tailscale IP（如 100.x.x.x）
      --pc-user <用户名>        Windows PC 的登录用户名
      --pc-port <端口>          Windows PC 的 SSH 端口（默认: 22）
      --alias <别名>            SSH 跳板主机别名（默认: win-pc）
      --routes "<规则列表>"     走 PC 跳转的目标网段/IP，空格分隔
                                （默认: "${DEFAULT_ROUTES}"）
      --no-copy-key             跳过向 Windows PC 推送免密公钥
      --non-interactive         非交互模式（缺少必填参数时直接报错）

  add <IP或通配网段...>       追加需要通过 PC 跳转的目标（例: $SCRIPT_NAME add 192.168.1.* 10.0.0.8）
  remove <IP或通配网段...>    移除已配置的跳转目标（例: $SCRIPT_NAME remove 192.168.1.*）
  copy-key                    单独将本机 SSH 公钥推送到 Windows PC（免密登录修复）
  status                      查看当前 PC 跳板配置与已生效的目标网段
  test [目标IP[:端口]]        测试本机 -> PC 跳板连通性，可选探测目标内网设备端口可达性
  uninstall                   从 ~/.ssh/config 移除本脚本托管的跳转配置

${C_BOLD}快捷跳转命令（即使目标不在自动网段规则中也可随时使用）:${C_RESET}
  ssh [ssh参数...] <目标>     强制经由 PC 跳板执行 ssh（例: $SCRIPT_NAME ssh root@10.255.10.38）
  scp [scp参数...]            强制经由 PC 跳板执行 scp（例: $SCRIPT_NAME scp a.bin root@10.255.10.38:/tmp/）
  forward <本地端口> <目标IP:目标端口>
                              通过 PC 将内网设备的任意 TCP 端口映射到本地
                              （例: $SCRIPT_NAME forward 8080 192.168.3.1:80）

${C_BOLD}快速上手示例:${C_RESET}
  1. 交互式向导配置:
     ./$SCRIPT_NAME setup
  2. 一行命令直接配置:
     ./$SCRIPT_NAME setup --pc-ip 100.64.0.10 --pc-user Administrator
  3. 配置完成后，直接在任意终端使用原生命令自动跳转:
     ssh root@10.255.10.38
     scp ./demo.tar.gz root@10.255.10.38:/tmp/
     ssh admin@192.168.3.1
EOF
}

ensure_ssh_dir() {
    mkdir -p "$SSH_DIR"
    chmod 700 "$SSH_DIR"
    if [[ ! -f "$SSH_CONFIG" ]]; then
        touch "$SSH_CONFIG"
    fi
    chmod 600 "$SSH_CONFIG"
}

load_state() {
    PC_ALIAS="$DEFAULT_ALIAS"
    PC_IP=""
    PC_USER=""
    PC_PORT="$DEFAULT_PORT"
    PC_ROUTES="$DEFAULT_ROUTES"
    if [[ -f "$STATE_FILE" ]]; then
        # shellcheck disable=SC1090
        source "$STATE_FILE"
    fi
}

save_state() {
    ensure_ssh_dir
    cat > "$STATE_FILE" <<EOF
PC_ALIAS=$(printf '%q' "$PC_ALIAS")
PC_IP=$(printf '%q' "$PC_IP")
PC_USER=$(printf '%q' "$PC_USER")
PC_PORT=$(printf '%q' "$PC_PORT")
PC_ROUTES=$(printf '%q' "$PC_ROUTES")
EOF
    chmod 600 "$STATE_FILE"
}

require_configured() {
    load_state
    if [[ -z "${PC_IP:-}" || -z "${PC_USER:-}" ]]; then
        die "尚未完成 PC 跳板配置，请先运行: ./$SCRIPT_NAME setup"
    fi
}

# 规范化并去重空格/逗号分隔的路由通配列表
normalize_routes() {
    local raw="$*"
    raw="${raw//,/ }"
    local out=()
    local item existing found
    for item in $raw; do
        [[ -z "$item" ]] && continue
        found=0
        for existing in "${out[@]:-}"; do
            if [[ "$existing" == "$item" ]]; then
                found=1
                break
            fi
        done
        if [[ $found -eq 0 ]]; then
            out+=("$item")
        fi
    done
    echo "${out[*]:-}"
}

# 生成受管配置块内容
render_managed_block() {
    cat <<EOF
${MARKER_BEGIN}
# 由 pc-jump.sh 自动生成与维护，请勿手动修改标记行文字
Host ${PC_ALIAS}
    HostName ${PC_IP}
    User "${PC_USER}"
    Port ${PC_PORT}
    ProxyJump none
    ServerAliveInterval 30
    ServerAliveCountMax 3

EOF
    if [[ -n "${PC_ROUTES// /}" ]]; then
        cat <<EOF
Host !${PC_ALIAS} !${PC_IP} ${PC_ROUTES}
    ProxyJump ${PC_ALIAS}
    ServerAliveInterval 30
    ServerAliveCountMax 3
EOF
    fi
    printf "%s\n" "${MARKER_END}"
}

# 更新 ~/.ssh/config 中的托管区块（若首次写入则置于文件顶部，避免被末尾 Host * 覆盖）
apply_ssh_config() {
    ensure_ssh_dir
    local block_file tmp_file
    block_file="$(mktemp)"
    tmp_file="$(mktemp)"
    trap 'rm -f "${block_file:-}" "${tmp_file:-}"' RETURN

    render_managed_block > "$block_file"

    if grep -qF "$MARKER_BEGIN" "$SSH_CONFIG" 2>/dev/null; then
        awk -v begin="$MARKER_BEGIN" -v end="$MARKER_END" -v bfile="$block_file" '
            $0 == begin {
                while ((getline line < bfile) > 0) print line
                close(bfile)
                in_block = 1
                next
            }
            $0 == end && in_block {
                in_block = 0
                next
            }
            !in_block { print }
        ' "$SSH_CONFIG" > "$tmp_file"
    else
        cat "$block_file" > "$tmp_file"
        if [[ -s "$SSH_CONFIG" ]]; then
            printf "\n" >> "$tmp_file"
            cat "$SSH_CONFIG" >> "$tmp_file"
        fi
    fi

    mv "$tmp_file" "$SSH_CONFIG"
    chmod 600 "$SSH_CONFIG"
}

remove_ssh_config_block() {
    [[ -f "$SSH_CONFIG" ]] || return 0
    if ! grep -qF "$MARKER_BEGIN" "$SSH_CONFIG" 2>/dev/null; then
        return 0
    fi
    local tmp_file
    tmp_file="$(mktemp)"
    awk -v begin="$MARKER_BEGIN" -v end="$MARKER_END" '
        $0 == begin { in_block = 1; next }
        $0 == end && in_block { in_block = 0; next }
        !in_block { print }
    ' "$SSH_CONFIG" > "$tmp_file"
    mv "$tmp_file" "$SSH_CONFIG"
    chmod 600 "$SSH_CONFIG"
}

# 尝试从 tailscale status 发现 Windows 节点
discover_tailscale_windows_peers() {
    if ! command -v tailscale >/dev/null 2>&1; then
        return 0
    fi
    local ts_out
    if ! ts_out="$(tailscale status 2>/dev/null)"; then
        return 0
    fi
    # 输出格式: IP Hostname User OS Status...
    awk '$4 == "windows" { print $1 "\t" $2 "\t" $5 }' <<< "$ts_out"
}

# 获取或生成本机 SSH 公钥
ensure_local_pubkey() {
    ensure_ssh_dir
    local pub=""
    local candidate
    for candidate in "$SSH_DIR/id_ed25519.pub" "$SSH_DIR/id_ecdsa.pub" "$SSH_DIR/id_rsa.pub"; do
        if [[ -f "$candidate" ]]; then
            pub="$candidate"
            break
        fi
    done

    if [[ -z "$pub" ]]; then
        info "未检测到本机 SSH 密钥，正在自动生成 ed25519 密钥对..." >&2
        ssh-keygen -t ed25519 -N "" -f "$SSH_DIR/id_ed25519" -C "$(whoami)@$(hostname)" >&2
        pub="$SSH_DIR/id_ed25519.pub"
    fi
    echo "$pub"
}

# 向 Windows OpenSSH Server 安全推送公钥（无 BOM UTF-8 + 自动处理管理员组 administrators_authorized_keys）
deploy_pubkey_to_windows() {
    local pub_file pub_content pub_b64 ps_script ps_encoded
    pub_file="$(ensure_local_pubkey)"
    pub_content="$(tr -d '\r\n' < "$pub_file")"
    [[ -n "$pub_content" ]] || die "公钥文件为空: $pub_file"

    pub_b64="$(printf '%s' "$pub_content" | base64 -w 0)"

    read -r -d '' ps_script <<EOF || true
\$ErrorActionPreference = 'Stop'
\$utf8NoBom = New-Object System.Text.UTF8Encoding(\$false)
\$pubKey = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('${pub_b64}')).Trim()

function Add-KeyNoBom([string]\$Path, [string]\$Key) {
    \$lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath \$Path) {
        \$raw = [System.IO.File]::ReadAllText(\$Path, \$utf8NoBom)
        foreach (\$l in (\$raw -split "\r?\n")) {
            \$t = \$l.Trim()
            if (\$t.Length -gt 0) { [void]\$lines.Add(\$t) }
        }
    }
    if (-not \$lines.Contains(\$Key)) {
        [void]\$lines.Add(\$Key)
    }
    [System.IO.File]::WriteAllText(\$Path, (\$lines -join "\`n") + "\`n", \$utf8NoBom)
}

\$uDir = Join-Path \$env:USERPROFILE '.ssh'
if (-not (Test-Path -LiteralPath \$uDir)) {
    New-Item -ItemType Directory -Path \$uDir -Force | Out-Null
}
Add-KeyNoBom (Join-Path \$uDir 'authorized_keys') \$pubKey

\$p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (\$p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    \$pDir = Join-Path \$env:ProgramData 'ssh'
    if (Test-Path -LiteralPath \$pDir) {
        \$aFile = Join-Path \$pDir 'administrators_authorized_keys'
        Add-KeyNoBom \$aFile \$pubKey
        icacls.exe \$aFile /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
    }
}
Write-Output 'PC_JUMP_KEY_OK'
EOF

    ps_encoded="$(printf '%s' "$ps_script" | iconv -f UTF-8 -t UTF-16LE | base64 -w 0)"

    info "正在将本机公钥 ($(basename "$pub_file")) 推送至 Windows PC (${PC_USER}@${PC_IP}:${PC_PORT})..."
    info "若尚未免密，接下来请按提示输入一次 Windows 登录密码："

    local remote_out
    if remote_out="$(ssh -p "$PC_PORT" \
        -o ProxyJump=none \
        -o ConnectTimeout=10 \
        -o StrictHostKeyChecking=accept-new \
        "${PC_USER}@${PC_IP}" \
        "powershell -NoProfile -NonInteractive -EncodedCommand ${ps_encoded}")"; then
        if grep -q "PC_JUMP_KEY_OK" <<< "$remote_out"; then
            ok "Windows PC 免密登录公钥配置成功！"
            return 0
        fi
    fi

    warn "公钥自动推送未成功完成。请确认 Windows PC 已运行 setup-win-sshd.ps1 开启 OpenSSH 服务，稍后可运行 './$SCRIPT_NAME copy-key' 重试。"
    return 1
}

cmd_setup() {
    load_state

    local arg_ip="" arg_user="" arg_port="" arg_alias="" arg_routes=""
    local copy_key=1 interactive=1

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --pc-ip)      arg_ip="${2:-}"; shift 2 ;;
            --pc-user)    arg_user="${2:-}"; shift 2 ;;
            --pc-port)    arg_port="${2:-}"; shift 2 ;;
            --alias)      arg_alias="${2:-}"; shift 2 ;;
            --routes)     arg_routes="${2:-}"; shift 2 ;;
            --no-copy-key) copy_key=0; shift ;;
            --non-interactive) interactive=0; shift ;;
            -h|--help)    usage; exit 0 ;;
            *)            die "未知参数: $1（运行 ./$SCRIPT_NAME --help 查看帮助）" ;;
        esac
    done

    [[ -n "$arg_alias" ]] && PC_ALIAS="$arg_alias"
    [[ -n "$arg_port" ]]  && PC_PORT="$arg_port"
    [[ -n "$arg_routes" ]] && PC_ROUTES="$arg_routes"

    if [[ $interactive -eq 1 ]]; then
        printf "\n${C_BOLD}=== Windows PC Tailscale SSH 跳板配置向导 ===${C_RESET}\n"

        local peers default_ip="$PC_IP"
        peers="$(discover_tailscale_windows_peers || true)"
        if [[ -n "$peers" ]]; then
            info "在当前 Tailscale 网络中发现以下 Windows 设备："
            while IFS=$'\t' read -r pip phost pstatus; do
                printf "    - %-16s  主机名: %-20s (%s)\n" "$pip" "$phost" "$pstatus"
                [[ -z "$default_ip" ]] && default_ip="$pip"
            done <<< "$peers"
        fi

        if [[ -n "$arg_ip" ]]; then
            PC_IP="$arg_ip"
        else
            read -r -p "请输入 Windows PC 的 Tailscale IP [${default_ip:-例如 100.x.x.x}]: " input_ip
            PC_IP="${input_ip:-$default_ip}"
        fi

        if [[ -n "$arg_user" ]]; then
            PC_USER="$arg_user"
        else
            read -r -p "请输入 Windows PC 的登录用户名 [${PC_USER:-在 PC 上运行 whoami 查看，若有域/微软账号通常取目录名}]: " input_user
            PC_USER="${input_user:-$PC_USER}"
        fi

        if [[ -z "$arg_port" ]]; then
            read -r -p "请输入 Windows PC 的 SSH 端口 [${PC_PORT}]: " input_port
            PC_PORT="${input_port:-$PC_PORT}"
        fi

        if [[ -z "$arg_routes" ]]; then
            read -r -p "请输入需通过 PC 跳转的目标网段/IP（空格分隔） [${PC_ROUTES}]: " input_routes
            PC_ROUTES="${input_routes:-$PC_ROUTES}"
        fi
    else
        [[ -n "$arg_ip" ]]   && PC_IP="$arg_ip"
        [[ -n "$arg_user" ]] && PC_USER="$arg_user"
    fi

    [[ -n "${PC_IP:-}" ]]   || die "必须提供 Windows PC 的 Tailscale IP (--pc-ip)"
    [[ -n "${PC_USER:-}" ]] || die "必须提供 Windows PC 的登录用户名 (--pc-user)"
    PC_ROUTES="$(normalize_routes "$PC_ROUTES")"

    save_state
    apply_ssh_config
    ok "已将 ProxyJump 规则写入 $SSH_CONFIG"

    if [[ $copy_key -eq 1 ]]; then
        if [[ $interactive -eq 1 ]]; then
            read -r -p "是否现在将本机 SSH 公钥推送到 Windows PC 以开启免密跳转？[Y/n]: " yn
            yn="${yn:-Y}"
            if [[ "$yn" =~ ^[Yy]$ ]]; then
                deploy_pubkey_to_windows || true
            fi
        else
            deploy_pubkey_to_windows || true
        fi
    fi

    printf "\n"
    cmd_status
    printf "\n${C_GREEN}${C_BOLD}配置完成！现在你可以直接在终端运行：${C_RESET}\n"
    printf "  ssh <目标用户名>@10.255.10.38\n"
    printf "  scp <本地文件> <目标用户名>@10.255.10.38:/tmp/\n"
    printf "  ssh <目标用户名>@192.168.3.1\n\n"
}

cmd_add() {
    require_configured
    [[ $# -gt 0 ]] || die "请指定至少一个目标 IP 或通配网段，例如: ./$SCRIPT_NAME add 192.168.1.*"
    PC_ROUTES="$(normalize_routes "$PC_ROUTES $*")"
    save_state
    apply_ssh_config
    ok "已更新跳转目标网段: ${PC_ROUTES}"
}

cmd_remove() {
    require_configured
    [[ $# -gt 0 ]] || die "请指定要移除的目标 IP 或通配网段，例如: ./$SCRIPT_NAME remove 192.168.1.*"
    local current=($PC_ROUTES)
    local kept=()
    local item rm_item skip
    for item in "${current[@]:-}"; do
        skip=0
        for rm_item in "$@"; do
            if [[ "$item" == "$rm_item" ]]; then
                skip=1
                break
            fi
        done
        [[ $skip -eq 0 ]] && kept+=("$item")
    done
    PC_ROUTES="${kept[*]:-}"
    save_state
    apply_ssh_config
    ok "已移除指定规则，当前剩余跳转目标: ${PC_ROUTES:-（无）}"
}

cmd_status() {
    if [[ ! -f "$STATE_FILE" ]]; then
        warn "当前尚未配置 PC 跳板（未找到 $STATE_FILE）。"
        info "运行 './$SCRIPT_NAME setup' 开始配置。"
        return 0
    fi
    load_state
    printf "${C_BOLD}当前 PC 跳板状态:${C_RESET}\n"
    printf "  跳板别名   : %s\n" "$PC_ALIAS"
    printf "  PC 地址    : %s:%s (用户: %s)\n" "$PC_IP" "$PC_PORT" "$PC_USER"
    printf "  自动跳转段 : %s\n" "${PC_ROUTES:-（未设置自动网段，仍可使用 ./$SCRIPT_NAME ssh 手动跳转）}"
    if grep -qF "$MARKER_BEGIN" "$SSH_CONFIG" 2>/dev/null; then
        printf "  SSH 配置   : ${C_GREEN}已生效${C_RESET} (%s)\n" "$SSH_CONFIG"
    else
        printf "  SSH 配置   : ${C_YELLOW}未写入${C_RESET} (%s)\n" "$SSH_CONFIG"
    fi
}

cmd_test() {
    require_configured
    local target="${1:-}"

    info "[1/2] 正在测试本机 -> Windows PC (${PC_USER}@${PC_IP}:${PC_PORT}) SSH 跳板连通性..."
    local pc_hostname
    if pc_hostname="$(ssh -p "$PC_PORT" -o ProxyJump=none -o BatchMode=yes -o ConnectTimeout=8 "${PC_USER}@${PC_IP}" hostname 2>/dev/null)"; then
        pc_hostname="$(tr -d '\r\n' <<< "$pc_hostname")"
        ok "Windows PC 免密 SSH 跳板连接正常（远端主机名: ${pc_hostname}）"
    else
        warn "免密连接失败，尝试交互式验证连接..."
        if pc_hostname="$(ssh -p "$PC_PORT" -o ProxyJump=none -o ConnectTimeout=8 "${PC_USER}@${PC_IP}" hostname)"; then
            pc_hostname="$(tr -d '\r\n' <<< "$pc_hostname")"
            ok "Windows PC 密码连接成功（远端主机名: ${pc_hostname}）。建议运行 './$SCRIPT_NAME copy-key' 开启免密跳转。"
        else
            die "无法连接 Windows PC 的 SSH 服务，请确认 PC 在线且已在 PC 上以管理员身份运行 setup-win-sshd.ps1"
        fi
    fi

    if [[ -n "$target" ]]; then
        local t_host="$target"
        local t_port="22"
        # 剥离可能带有的 user@
        t_host="${t_host#*@}"
        if [[ "$t_host" == *:* ]]; then
            t_port="${t_host##*:}"
            t_host="${t_host%:*}"
        fi
        [[ "$t_host" =~ ^[A-Za-z0-9._-]+$ ]] || die "非法的目标主机地址: $t_host"
        [[ "$t_port" =~ ^[0-9]+$ ]] || die "非法的目标端口号: $t_port"

        info "[2/2] 正在通过 Windows PC 探测内网目标 ${t_host}:${t_port} 的 TCP 可达性..."
        local probe_ps probe_enc probe_out
        probe_ps="\$c = New-Object System.Net.Sockets.TcpClient; \$iar = \$c.BeginConnect('${t_host}', ${t_port}, \$null, \$null); if (\$iar.AsyncWaitHandle.WaitOne(4000, \$false) -and \$c.Connected) { \$c.Close(); Write-Output 'REACHABLE' } else { \$c.Close(); Write-Output 'UNREACHABLE' }"
        probe_enc="$(printf '%s' "$probe_ps" | iconv -f UTF-8 -t UTF-16LE | base64 -w 0)"

        probe_out="$(ssh -p "$PC_PORT" -o ProxyJump=none -o ConnectTimeout=8 "${PC_USER}@${PC_IP}" \
            "powershell -NoProfile -NonInteractive -EncodedCommand ${probe_enc}")"
        if grep -q "REACHABLE" <<< "$probe_out"; then
            ok "探测成功！Windows PC 可以连通 ${t_host}:${t_port}，现在可直接 'ssh <用户>@${t_host}' 登录。"
        else
            err "探测失败：Windows PC 无法连通 ${t_host}:${t_port}（请检查 PC 是否已连接对应内网或目标设备端口是否开放）。"
            exit 1
        fi
    else
        info "[2/2] 未指定内网探测目标。你也可以运行: ./$SCRIPT_NAME test 10.255.10.38 或 ./$SCRIPT_NAME test 192.168.3.1:80"
    fi
}

cmd_ssh() {
    require_configured
    [[ $# -gt 0 ]] || die "用法: ./$SCRIPT_NAME ssh [ssh选项...] <user@target_ip>"
    if grep -qF "$MARKER_BEGIN" "$SSH_CONFIG" 2>/dev/null; then
        exec ssh -J "${PC_ALIAS}" "$@"
    else
        exec ssh -J "${PC_USER}@${PC_IP}:${PC_PORT}" "$@"
    fi
}

cmd_scp() {
    require_configured
    [[ $# -gt 0 ]] || die "用法: ./$SCRIPT_NAME scp [scp选项...] <源> <目标>"
    if grep -qF "$MARKER_BEGIN" "$SSH_CONFIG" 2>/dev/null; then
        exec scp -o "ProxyJump=${PC_ALIAS}" "$@"
    else
        exec scp -o "ProxyJump=${PC_USER}@${PC_IP}:${PC_PORT}" "$@"
    fi
}

cmd_forward() {
    require_configured
    [[ $# -eq 2 ]] || die "用法: ./$SCRIPT_NAME forward <本地端口> <目标IP:目标端口>（例: ./$SCRIPT_NAME forward 8080 192.168.3.1:80）"
    local local_port="$1"
    local remote_spec="$2"
    [[ "$local_port" =~ ^[0-9]+$ ]] || die "本地端口必须是数字: $local_port"
    [[ "$remote_spec" == *:* ]] || die "目标格式应为 <目标IP:目标端口>，例如 192.168.3.1:80"

    info "正在建立端口转发: 127.0.0.1:${local_port}  -->  Windows PC (${PC_IP})  -->  ${remote_spec}"
    info "保持此终端运行即可访问 127.0.0.1:${local_port}，按 Ctrl+C 停止转发。"
    exec ssh -N -L "127.0.0.1:${local_port}:${remote_spec}" -p "$PC_PORT" -o ProxyJump=none "${PC_USER}@${PC_IP}"
}

cmd_uninstall() {
    remove_ssh_config_block
    rm -f "$STATE_FILE"
    ok "已从 $SSH_CONFIG 移除 pc-jump 托管规则并清理状态文件。"
}

main() {
    local subcmd="${1:-}"
    if [[ -z "$subcmd" ]]; then
        usage
        exit 0
    fi
    shift || true

    case "$subcmd" in
        setup)      cmd_setup "$@" ;;
        add)        cmd_add "$@" ;;
        remove|rm)  cmd_remove "$@" ;;
        copy-key)   require_configured; deploy_pubkey_to_windows ;;
        status)     cmd_status ;;
        test)       cmd_test "$@" ;;
        ssh)        cmd_ssh "$@" ;;
        scp)        cmd_scp "$@" ;;
        forward)    cmd_forward "$@" ;;
        uninstall)  cmd_uninstall ;;
        -h|--help|help) usage ;;
        *)          die "未知子命令: $subcmd（运行 ./$SCRIPT_NAME --help 查看帮助）" ;;
    esac
}

main "$@"
