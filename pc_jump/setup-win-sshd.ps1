# ==============================================================================
# setup-win-sshd.ps1 — Windows 10 / 11 一键开启 OpenSSH Server 跳板脚本
#
# 使用方法（在你的 Windows PC 上操作）：
#   以【管理员身份】打开 PowerShell，执行：
#   powershell -ExecutionPolicy Bypass -File .\setup-win-sshd.ps1
# ==============================================================================

$ErrorActionPreference = 'Stop'

Write-Host "=== Windows OpenSSH 跳板服务配置脚本 ===" -ForegroundColor Cyan

# 1. 检查管理员权限；若不是管理员，自动弹 UAC 提权重跑
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "[提示] 当前不是管理员，正在请求提权（请在弹出的 UAC 窗口点「是」）..." -ForegroundColor Yellow
    $scriptPath = if ($PSCommandPath) { $PSCommandPath } else { $MyInvocation.MyCommand.Path }
    try {
        Start-Process -FilePath "powershell.exe" `
            -Verb RunAs `
            -ArgumentList @(
                '-NoProfile',
                '-ExecutionPolicy', 'Bypass',
                '-File', "`"$scriptPath`""
            ) `
            -Wait
        exit $LASTEXITCODE
    } catch {
        Write-Host "[错误] 提权失败或你取消了 UAC。请右键 PowerShell →【以管理员身份运行】后再执行：" -ForegroundColor Red
        Write-Host "  powershell -ExecutionPolicy Bypass -File `"$scriptPath`"" -ForegroundColor White
        exit 1
    }
}

# 2. 检查并安装 OpenSSH Server
$sshdService = Get-Service -Name sshd -ErrorAction SilentlyContinue
if ($null -eq $sshdService) {
    Write-Host "[1/3] 未检测到 sshd 服务，正在安装 Windows OpenSSH Server 组件（可能需要 1~2 分钟）..." -ForegroundColor Yellow
    $cap = Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH.Server*'
    if ($null -eq $cap) {
        Write-Host "[错误] 未找到 OpenSSH.Server 系统组件，请通过 Windows 设置 -> 可选功能 手动添加 OpenSSH 服务器。" -ForegroundColor Red
        exit 1
    }
    Add-WindowsCapability -Online -Name $cap.Name | Out-Null
    Write-Host "[ OK ] OpenSSH Server 安装完成。" -ForegroundColor Green
} else {
    Write-Host "[1/3] 已检测到 OpenSSH Server 服务 (sshd)。" -ForegroundColor Green
}

# 3. 启动 sshd 并设为开机自启
Write-Host "[2/3] 正在启动 sshd 服务并设置开机自启..." -ForegroundColor Cyan
Set-Service -Name sshd -StartupType 'Automatic'
Start-Service -Name sshd
Write-Host "[ OK ] sshd 服务正在运行（开机自动启动）。" -ForegroundColor Green

# 4. 确保 Windows 防火墙放行 TCP 22 端口
Write-Host "[3/3] 正在检查防火墙规则 (TCP 22)..." -ForegroundColor Cyan
$fwRule = Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue
if ($null -eq $fwRule) {
    New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' `
        -DisplayName 'OpenSSH Server (sshd)' `
        -Enabled True `
        -Direction Inbound `
        -Protocol TCP `
        -Action Allow `
        -LocalPort 22 | Out-Null
    Write-Host "[ OK ] 已新建并启用防火墙放行规则 (TCP 22)。" -ForegroundColor Green
} else {
    Enable-NetFirewallRule -Name "OpenSSH-Server-In-TCP" | Out-Null
    Write-Host "[ OK ] 防火墙放行规则已启用 (TCP 22)。" -ForegroundColor Green
}

# 5. 获取当前用户名与 Tailscale IP，打印下一步命令
$winUser = $env:USERNAME
$tsIp = ""
if (Get-Command tailscale -ErrorAction SilentlyContinue) {
    try {
        $tsIp = (& tailscale ip -4 2>$null | Select-Object -First 1).Trim()
    } catch {}
}
if ([string]::IsNullOrWhiteSpace($tsIp)) {
    $tsAddr = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.InterfaceAlias -match 'Tailscale' -or $_.IPAddress -like '100.*' } |
        Select-Object -First 1
    if ($null -ne $tsAddr) {
        $tsIp = $tsAddr.IPAddress
    }
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host " Windows PC 跳板准备就绪！" -ForegroundColor Green
Write-Host "   Windows 用户名 : $winUser"
if (-not [string]::IsNullOrWhiteSpace($tsIp)) {
    Write-Host "   Tailscale IP   : $tsIp"
    Write-Host ""
    Write-Host " 接下来回到 Linux 设备，执行以下命令即可完成绑定：" -ForegroundColor Yellow
    Write-Host "   /home/lht/sync/pc_jump/pc-jump.sh setup --pc-ip $tsIp --pc-user `"$winUser`"" -ForegroundColor White
} else {
    Write-Host "   Tailscale IP   : （请在任务栏右下角 Tailscale 图标查看 100.x.x.x 地址）"
    Write-Host ""
    Write-Host " 接下来回到 Linux 设备，执行以下命令即可完成绑定：" -ForegroundColor Yellow
    Write-Host "   /home/lht/sync/pc_jump/pc-jump.sh setup --pc-ip <你的PC_Tailscale_IP> --pc-user `"$winUser`"" -ForegroundColor White
}
Write-Host "==========================================================" -ForegroundColor Green
