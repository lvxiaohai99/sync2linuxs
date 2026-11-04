#Requires -Version 5.1

<#
.SYNOPSIS
    Windows 一键部署（读项目根目录 config.json）
    非管理员时会弹出 UAC，自动用管理员权限重跑（创建计划任务需要）。
#>

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# 创建计划任务需要管理员：未提权则弹 UAC 重开自己
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "需要管理员权限创建计划任务，即将弹出 UAC 确认框…" -ForegroundColor Yellow
    $argList = @(
        '-NoProfile'
        '-ExecutionPolicy', 'Bypass'
        '-File', "`"$PSCommandPath`""
    )
    try {
        Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $argList -Wait
        exit $LASTEXITCODE
    } catch {
        Write-Host "已取消或提权失败。也可右键 PowerShell →「以管理员身份运行」后再执行本脚本。" -ForegroundColor Red
        exit 1
    }
}

# scripts/windows → 项目根目录
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$ConfigPath = Join-Path $ProjectDir 'config.json'
$ExampleConfig = Join-Path $ProjectDir 'config.example.json'
$SyncScript = Join-Path $PSScriptRoot 'sync.ps1'
$SyncPy = Join-Path $ProjectDir 'scripts\sync.py'
$ScriptsDir = Join-Path $ProjectDir 'scripts'
$LogDir = Join-Path $ProjectDir 'logs'
$ForceScript = Join-Path $PSScriptRoot 'sync-force.ps1'

if (-not (Test-Path $ConfigPath)) {
    if (Test-Path $ExampleConfig) {
        Copy-Item $ExampleConfig $ConfigPath
        Write-Host "已从 config.example.json 生成 config.json，请先按本机修改后再重新运行 deploy。" -ForegroundColor Yellow
        exit 1
    }
    throw "缺少 config.json"
}

$cfg = Get-Content $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
$ServerA = $cfg.servers.A
$ServerB = $cfg.servers.B
$SyncDir = $cfg.sync_dir
$TaskName = $cfg.schedule.task_name
$TaskTimes = @($cfg.schedule.times)
$RcloneExe = if ($cfg.rclone.bin) { $cfg.rclone.bin } else { Join-Path $ProjectDir 'bin\rclone.exe' }

function Expand-UserPath([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return $p }
    $p = $p -replace '^~', $env:USERPROFILE
    return [Environment]::ExpandEnvironmentVariables($p)
}

$deployLog = Join-Path $LogDir ("deploy-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
New-Item -ItemType Directory -Force $LogDir | Out-Null

function Write-Log([string]$msg, [string]$level = 'INFO') {
    $colors = @{ INFO = 'White'; OK = 'Green'; WARN = 'Yellow'; ERROR = 'Red'; STEP = 'Cyan' }
    $line = "{0} [{1,-5}] {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $level, $msg
    Add-Content -Path $deployLog -Value $line -Encoding UTF8
    Write-Host $line -ForegroundColor $colors[$level]
}

function Test-Port([string]$hostName, [int]$port = 22) {
    return Test-NetConnection -ComputerName $hostName -Port $port -InformationLevel Quiet -WarningAction SilentlyContinue
}

function Get-Reachable([object]$server) {
    $port = 22
    if ($server.port) { $port = [int]$server.port }
    foreach ($h in @($server.hosts)) {
        if (Test-Port $h $port) { return $h }
        Write-Log "  $($server.label) 地址 $h 不可达" 'WARN'
    }
    return $null
}

function Test-HasKey([object]$server) {
    $kf = [string]$server.key_file
    if ([string]::IsNullOrWhiteSpace($kf)) { return $false }
    return (Test-Path (Expand-UserPath $kf))
}

function Test-HasPassword([object]$server) {
    return -not [string]::IsNullOrWhiteSpace([string]$server.password) -or
           -not [string]::IsNullOrWhiteSpace([string]$server.pass_obscured)
}

try {
    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor Cyan
    Write-Host " 双服务器目录同步 - 一键部署（配置: config.json）" -ForegroundColor Cyan
    Write-Host ("=" * 70) -ForegroundColor Cyan
    Write-Host ""

    if (-not (Get-Command python -ErrorAction SilentlyContinue) -and -not (Get-Command python3 -ErrorAction SilentlyContinue)) {
        throw "需要 Python 3（scripts/sync.py）。请安装并加入 PATH。"
    }

    Write-Log "检查 / 自动安装 rclone（按本机 OS 下载到 bin/）..." 'INFO'
    $found = & python -c "import sys; sys.path.insert(0, r'$ScriptsDir'); import sync; print(sync.find_rclone(sync.load_config()))"
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace("$found")) {
        throw "rclone 自动下载/查找失败，见 bin/README.md"
    }
    $RcloneExe = "$found".Trim()
    Write-Log "  ✓ rclone: $RcloneExe" 'OK'

    Write-Log "`n[步骤 1/5] 检查连通性与认证配置" 'STEP'
    $hostA = Get-Reachable $ServerA
    if (-not $hostA) { throw "服务器 A 全部地址不可达: $($ServerA.hosts -join ', ')" }
    Write-Log "  ✓ 服务器 A 使用: $hostA" 'OK'

    $hostB = Get-Reachable $ServerB
    if (-not $hostB) { throw "服务器 B 全部地址不可达: $($ServerB.hosts -join ', ')" }
    Write-Log "  ✓ 服务器 B 使用: $hostB" 'OK'

    foreach ($pair in @(@('A', $ServerA), @('B', $ServerB))) {
        $name = $pair[0]; $srv = $pair[1]
        if (-not (Test-HasKey $srv) -and -not (Test-HasPassword $srv)) {
            throw "服务器 $name 未配置认证：请在 config.json 填写 key_file 或 password"
        }
        if (Test-HasKey $srv) {
            Write-Log "  ✓ 服务器 $name 将使用 SSH 私钥" 'OK'
        } else {
            Write-Log "  ✓ 服务器 $name 将使用密码登录" 'OK'
        }
    }

    Write-Log "`n[步骤 2/5] 写入 rclone 配置" 'STEP'
    & python $SyncPy --write-rclone-config
    if ($LASTEXITCODE -ne 0) { throw "写入 rclone.conf 失败" }

    & $RcloneExe lsd "$($ServerA.remote):" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "rclone 连 A 失败（检查用户名/密钥或密码）" }
    Write-Log "  ✓ rclone A OK" 'OK'
    & $RcloneExe lsd "$($ServerB.remote):" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "rclone 连 B 失败（检查用户名/密钥或密码）" }
    Write-Log "  ✓ rclone B OK" 'OK'

    & $RcloneExe mkdir "$($ServerA.remote):$SyncDir" 2>&1 | Out-Null
    & $RcloneExe mkdir "$($ServerB.remote):$SyncDir" 2>&1 | Out-Null
    Write-Log "  ✓ 远端同步目录就绪" 'OK'

    Write-Log "`n[步骤 3/5] 首次同步 (sync.py --resync)" 'STEP'
    $bisyncState = Join-Path $env:LOCALAPPDATA 'rclone\bisync'
    if (Test-Path $bisyncState) {
        Remove-Item "$bisyncState\*" -Force -ErrorAction SilentlyContinue
    }
    & powershell -NoProfile -ExecutionPolicy Bypass -File $SyncScript -Resync
    if ($LASTEXITCODE -ne 0) { throw "首次同步失败，见 logs/" }
    Write-Log "  ✓ 首次同步完成" 'OK'

    Write-Log "`n[步骤 4/5] 创建计划任务" 'STEP'
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$SyncScript`""
    $triggers = foreach ($t in $TaskTimes) {
        $tr = New-ScheduledTaskTrigger -Daily -At $t
        $tr.Enabled = $true
        $tr
    }
    $settings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable -DontStopOnIdleEnd `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 60) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Highest
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers `
        -Settings $settings -Principal $principal `
        -Description "bisync A/B（config.json）；每天 $($TaskTimes -join '、')" | Out-Null
    Write-Log "  ✓ 任务 $TaskName ；每天 $($TaskTimes -join '、')" 'OK'

    Write-Log "`n[步骤 5/5] 验证" 'STEP'
    $task = Get-ScheduledTask -TaskName $TaskName
    Write-Log "  ✓ 任务状态: $($task.State)" 'OK'

    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor Green
    Write-Host " 部署完成。以后改 IP/策略/目录：只编辑项目根目录 config.json" -ForegroundColor Green
    Write-Host ("=" * 70) -ForegroundColor Green
    Write-Host "手动同步:  powershell -File `"$SyncScript`""
    Write-Host "强制删除:  powershell -File `"$ForceScript`""
    Write-Host "配置文件:  $ConfigPath"
}
catch {
    Write-Log "部署失败: $_" 'ERROR'
    Write-Host "日志: $deployLog" -ForegroundColor Red
    exit 1
}
