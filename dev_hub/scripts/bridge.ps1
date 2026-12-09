# ==============================================================================
# bridge.ps1 — 远程 MCP 桥：启动 / 停止 / 状态 / 看日志
#
#   powershell -ExecutionPolicy Bypass -File .\scripts\bridge.ps1 start
#   powershell -ExecutionPolicy Bypass -File .\scripts\bridge.ps1 stop
#   powershell -ExecutionPolicy Bypass -File .\scripts\bridge.ps1 status
#   powershell -ExecutionPolicy Bypass -File .\scripts\bridge.ps1 logs [-Tail 50]
#   powershell -ExecutionPolicy Bypass -File .\scripts\bridge.ps1 menu
# ==============================================================================

param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "status", "logs", "menu", "help", "")]
    [string]$Action = "",

    [string]$Remote = "lvhaitao@10.255.10.38",
    [int]$Port = 8765,
    [string]$Python = "python",
    [int]$Tail = 40
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$RunDir = Join-Path $Root ".run"
$StateFile = Join-Path $RunDir "bridge.json"
$HttpEntry = Join-Path $Root "run_mcp_http.py"
$BridgeLog = Join-Path $RunDir "bridge-console.log"
$RepoRoot = Split-Path -Parent $Root
$McpLogDir = Join-Path $RepoRoot "logs\dev_hub\mcp"

function Write-Info([string]$msg) { Write-Host "[dev-hub] $msg" -ForegroundColor Cyan }
function Write-Ok([string]$msg) { Write-Host "[dev-hub] $msg" -ForegroundColor Green }
function Write-Warn([string]$msg) { Write-Host "[dev-hub] $msg" -ForegroundColor Yellow }
function Write-Err([string]$msg) { Write-Host "[dev-hub] $msg" -ForegroundColor Red }

function Ensure-RunDir {
    if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir -Force | Out-Null }
}

function Read-State {
    if (-not (Test-Path $StateFile)) { return $null }
    try {
        return Get-Content $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Write-State($obj) {
    Ensure-RunDir
    $obj | ConvertTo-Json -Depth 5 | Set-Content -Path $StateFile -Encoding UTF8
}

function Test-PidAlive([int]$procId) {
    if ($procId -le 0) { return $false }
    try {
        $p = Get-Process -Id $procId -ErrorAction Stop
        return $null -ne $p
    } catch {
        return $false
    }
}

function Test-PortListen([int]$p) {
    try {
        $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue |
            Select-Object -First 1
        return $null -ne $c
    } catch {
        return $false
    }
}

function Get-PortOwnerPid([int]$p) {
    try {
        $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($null -eq $c) { return 0 }
        return [int]$c.OwningProcess
    } catch {
        return 0
    }
}

function Wait-PortListen([int]$p, [int]$TimeoutSec = 20) {
    # Windows 上 python 启动器可能先退出再拉起子进程；以端口监听为准，不要死盯 Start-Process 的 PID
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $owner = Get-PortOwnerPid $p
        if ($owner -gt 0) { return $owner }
        Start-Sleep -Milliseconds 500
    }
    return 0
}

function Stop-Pid([int]$procId, [string]$name) {
    if (-not (Test-PidAlive $procId)) {
        Write-Warn "$name pid=$procId 已不在"
        return
    }
    try {
        Stop-Process -Id $procId -Force -ErrorAction Stop
        Write-Ok "已停止 $name pid=$procId"
    } catch {
        Write-Warn "停止 $name pid=$procId 失败: $($_.Exception.Message)"
    }
}

function Invoke-BridgeStop {
    $st = Read-State
    if ($null -eq $st) {
        Write-Warn "无状态文件，尝试按端口清理..."
    } else {
        if ($st.ssh_pid) { Stop-Pid ([int]$st.ssh_pid) "ssh-tunnel" }
        if ($st.http_pid) { Stop-Pid ([int]$st.http_pid) "http-mcp" }
    }
    # 兜底：杀掉占用端口的 python run_mcp_http / 对应 ssh -R
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match 'run_mcp_http\.py' } |
        ForEach-Object {
            Write-Warn "兜底结束 python MCP pid=$($_.ProcessId)"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match "-R" -and $_.CommandLine -match "$Port" } |
        ForEach-Object {
            Write-Warn "兜底结束 ssh 隧道 pid=$($_.ProcessId)"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    if (Test-Path $StateFile) { Remove-Item $StateFile -Force -ErrorAction SilentlyContinue }
    Write-Ok "stop 完成"
}

function Invoke-BridgeStart {
    Ensure-RunDir
    $st = Read-State
    if ($null -ne $st) {
        $httpAlive = Test-PidAlive ([int]$st.http_pid)
        $sshAlive = Test-PidAlive ([int]$st.ssh_pid)
        $portOk = Test-PortListen $Port
        if ($httpAlive -and $sshAlive -and $portOk) {
            Write-Ok "桥已在运行 (http=$($st.http_pid) ssh=$($st.ssh_pid) port=$Port)"
            return
        }
        Write-Warn "发现残留状态，先 stop 再 start..."
        Invoke-BridgeStop
    }

    Write-Info "project: $Root"
    Write-Info "start HTTP MCP 127.0.0.1:$Port ..."

    $httpOut = Join-Path $RunDir "http-mcp.out.log"
    $httpErr = Join-Path $RunDir "http-mcp.err.log"
    # 先清掉可能占用端口的孤儿进程（上次误判失败时可能已起来）
    $orphan = Get-PortOwnerPid $Port
    if ($orphan -gt 0) {
        Write-Warn "端口 $Port 已被占用 (pid=$orphan)，先结束后再启动"
        Stop-Pid $orphan "http-mcp(orphan)"
        Start-Sleep -Milliseconds 800
    }

    $http = Start-Process -FilePath $Python `
        -ArgumentList @($HttpEntry, "--port", "$Port") `
        -WorkingDirectory $Root `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $httpOut `
        -RedirectStandardError $httpErr

    Write-Info "等待 HTTP MCP 监听 127.0.0.1:$Port ..."
    $httpPid = Wait-PortListen $Port 25
    if ($httpPid -le 0) {
        Write-Err "HTTP MCP 启动失败（端口未监听）。查看: $httpErr"
        if (Test-Path $httpErr) { Get-Content $httpErr -Tail 40 }
        if (Test-PidAlive $http.Id) { Stop-Pid $http.Id "http-mcp" }
        exit 1
    }
    Write-Ok "HTTP MCP pid=$httpPid port=$Port"

    Write-Info "start reverse tunnel -> $Remote ..."
    $sshOut = Join-Path $RunDir "ssh-tunnel.out.log"
    $sshErr = Join-Path $RunDir "ssh-tunnel.err.log"
    $sshArgs = @(
        "-N",
        "-o", "BatchMode=yes",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-R", "127.0.0.1:${Port}:127.0.0.1:${Port}",
        $Remote
    )
    $ssh = Start-Process -FilePath "ssh" `
        -ArgumentList $sshArgs `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $sshOut `
        -RedirectStandardError $sshErr

    Start-Sleep -Seconds 2
    if (-not (Test-PidAlive $ssh.Id)) {
        Write-Err "SSH 隧道启动失败。查看: $sshErr"
        if (Test-Path $sshErr) { Get-Content $sshErr -Tail 30 }
        Stop-Pid $httpPid "http-mcp"
        exit 1
    }
    Write-Ok "SSH tunnel pid=$($ssh.Id)  ($Remote 上 127.0.0.1:$Port -> 本机 MCP)"

    $state = [ordered]@{
        port      = $Port
        remote    = $Remote
        http_pid  = $httpPid
        ssh_pid   = $ssh.Id
        started_at = (Get-Date).ToString("s")
        http_out  = $httpOut
        http_err  = $httpErr
        ssh_out   = $sshOut
        ssh_err   = $sshErr
        mcp_log_dir = $McpLogDir
    }
    Write-State $state
    Add-Content -Path $BridgeLog -Value "$(Get-Date -Format o) START http=$httpPid ssh=$($ssh.Id) port=$Port remote=$Remote" -Encoding UTF8

    Write-Ok "桥接已在后台运行。可用: bridge.ps1 status / stop / logs"
    Write-Host ""
    Write-Host "38 上 ~/.cursor/mcp.json:" -ForegroundColor Cyan
    Write-Host @"
{
  "mcpServers": {
    "dev-hub": { "url": "http://127.0.0.1:$Port/mcp" }
  }
}
"@
}

function Invoke-BridgeStatus {
    $st = Read-State
    Write-Host "======== bridge status ========" -ForegroundColor Cyan
    if ($null -eq $st) {
        Write-Warn "未运行（无 $StateFile）"
    } else {
        $httpAlive = Test-PidAlive ([int]$st.http_pid)
        $sshAlive = Test-PidAlive ([int]$st.ssh_pid)
        $portOk = Test-PortListen ([int]$st.port)
        Write-Host "started_at : $($st.started_at)"
        Write-Host "remote     : $($st.remote)"
        Write-Host "port       : $($st.port)  listen=$(if($portOk){'YES'}else{'NO'})"
        Write-Host "http_pid   : $($st.http_pid)  alive=$(if($httpAlive){'YES'}else{'NO'})"
        Write-Host "ssh_pid    : $($st.ssh_pid)  alive=$(if($sshAlive){'YES'}else{'NO'})"
        Write-Host "mcp_logs   : $($st.mcp_log_dir)"
        if ($httpAlive -and $sshAlive -and $portOk) {
            Write-Ok "整体: RUNNING"
        } else {
            Write-Err "整体: DEGRADED（建议 stop 后再 start）"
        }
    }
    Write-Host ""
    Write-Host "---- 本机端口 $Port ----"
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Format-Table LocalAddress, LocalPort, State, OwningProcess -AutoSize
    Write-Host "---- 最近 MCP 调用（若有）----"
    Show-McpLogs -Lines 8
}

function Show-McpLogs([int]$Lines = 40) {
    if (-not (Test-Path $McpLogDir)) {
        Write-Warn "尚无 MCP 调用日志目录: $McpLogDir"
        Write-Host "（调用过 list_hosts / run_on_host 等后会出现 calls-YYYYMMDD.log）"
        return
    }
    $latest = Get-ChildItem $McpLogDir -Filter "calls-*.log" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if ($null -eq $latest) {
        Write-Warn "目录在，但还没有 calls-*.log"
        return
    }
    Write-Host "file: $($latest.FullName) (tail $Lines)" -ForegroundColor DarkGray
    Get-Content $latest.FullName -Tail $Lines -Encoding UTF8
    Write-Host ""
    Write-Host "桥进程日志: $RunDir\http-mcp.err.log / ssh-tunnel.err.log" -ForegroundColor DarkGray
}

function Invoke-BridgeLogs {
    Show-McpLogs -Lines $Tail
    Write-Host "======== bridge process logs ========" -ForegroundColor Cyan
    foreach ($f in @("http-mcp.err.log", "ssh-tunnel.err.log", "bridge-console.log")) {
        $p = Join-Path $RunDir $f
        if (Test-Path $p) {
            Write-Host "--- $f ---" -ForegroundColor Yellow
            Get-Content $p -Tail 20 -Encoding UTF8 -ErrorAction SilentlyContinue
        }
    }
}

function Show-Menu {
    while ($true) {
        Write-Host ""
        Write-Host "======== dev-hub 远程 MCP 桥 ========" -ForegroundColor Cyan
        Write-Host "  1) start   启动（后台）"
        Write-Host "  2) stop    停止"
        Write-Host "  3) status  状态"
        Write-Host "  4) logs    MCP 调用日志 + 进程日志"
        Write-Host "  0) exit"
        Write-Host "===================================="
        $c = Read-Host "请选择"
        switch ($c) {
            "1" { Invoke-BridgeStart }
            "2" { Invoke-BridgeStop }
            "3" { Invoke-BridgeStatus }
            "4" { Invoke-BridgeLogs }
            "0" { return }
            default { Write-Warn "无效选项" }
        }
        if ($c -in @("1", "2", "3", "4")) {
            Write-Host ""
            Read-Host "按回车继续" | Out-Null
        }
    }
}

function Show-Help {
    Write-Host @"
dev-hub remote MCP bridge

Usage:
  bridge.bat                  Interactive menu (double-click)
  bridge.bat start            Start HTTP MCP + SSH reverse tunnel (background)
  bridge.bat stop             Stop bridge
  bridge.bat status           Show process / port status
  bridge.bat logs [-Tail N]   Tail MCP call logs + process logs (default N=40)
  bridge.bat help | -h        Show this help

Optional (PowerShell):
  bridge.ps1 start -Remote lvhaitao@10.255.10.38 -Port 8765 -Python python

MCP audit logs:  <repo>/logs/dev_hub/mcp/calls-YYYYMMDD.log
Bridge state:    <dev_hub>/.run/bridge.json
"@
}

# ---- main ----
if ([string]::IsNullOrWhiteSpace($Action)) { $Action = "menu" }

switch ($Action) {
    "start"  { Invoke-BridgeStart }
    "stop"   { Invoke-BridgeStop }
    "status" { Invoke-BridgeStatus }
    "logs"   { Invoke-BridgeLogs }
    "menu"   { Show-Menu }
    "help"   { Show-Help }
}
