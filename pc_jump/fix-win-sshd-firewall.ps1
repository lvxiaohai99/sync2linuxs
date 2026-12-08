# ==============================================================================
# fix-win-sshd-firewall.ps1 — 放行所有网络配置文件的 SSH 入站（含公用 WLAN）
#
# 现象：38 等机器 ping 得通 PC，但 ssh PC:22 超时。
# 原因：setup 建的 OpenSSH 防火墙规则默认只在「专用网络」生效，
#       Wi‑Fi 常被标成「公用网络」，入站 22 被拦。
#
# 用法（本机管理员 PowerShell）：
#   powershell -ExecutionPolicy Bypass -File .\fix-win-sshd-firewall.ps1
# 不修改 setup-win-sshd.ps1。
# ==============================================================================

$ErrorActionPreference = 'Stop'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $scriptPath = if ($PSCommandPath) { $PSCommandPath } else { $MyInvocation.MyCommand.Path }
    Start-Process powershell -Verb RunAs -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',"`"$scriptPath`"") -Wait
    exit $LASTEXITCODE
}

$sshd = Get-Service sshd -ErrorAction SilentlyContinue
if ($null -eq $sshd) {
    Write-Host "[错误] 未安装 sshd，请先运行 setup-win-sshd.ps1" -ForegroundColor Red
    exit 1
}
if ($sshd.Status -ne 'Running') {
    Start-Service sshd
}

$rule = Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue
if ($null -eq $rule) {
    New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' `
        -DisplayName 'OpenSSH Server (sshd)' `
        -Enabled True -Direction Inbound -Protocol TCP `
        -Action Allow -LocalPort 22 -Profile Any | Out-Null
    Write-Host "[ OK ] 已新建防火墙规则，配置文件=Any" -ForegroundColor Green
} else {
    Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -Profile Any -Enabled True
    Write-Host "[ OK ] 已将 OpenSSH-Server-In-TCP 改为 Profile=Any" -ForegroundColor Green
}

Get-NetFirewallRule -DisplayName '*OpenSSH*' -Direction Inbound -ErrorAction SilentlyContinue |
    ForEach-Object { Set-NetFirewallRule -Name $_.Name -Profile Any -Enabled True }

Write-Host ""
Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' | Format-List Name,Enabled,Profile,Direction,Action
Write-Host "本机监听:" -ForegroundColor Cyan
Get-NetTCPConnection -LocalPort 22 -State Listen -ErrorAction SilentlyContinue |
    Format-Table LocalAddress,LocalPort,State -AutoSize
Write-Host "请回 38 再测:  ./pc-jump.sh test" -ForegroundColor Yellow
