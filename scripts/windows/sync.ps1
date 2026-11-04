#Requires -Version 5.1
<#
.SYNOPSIS
  Windows 日常同步入口 → 调用 scripts/sync.py
#>
param(
    [switch]$ForceLargeDelete,
    [switch]$Resync,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
# scripts/windows → 项目根目录
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$SyncPy = Join-Path $ProjectRoot 'scripts\sync.py'

function Find-Python {
    foreach ($name in @('python', 'python3', 'py')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) {
            if ($name -eq 'py') { return @{ Exe = $cmd.Source; Prefix = @('-3') } }
            return @{ Exe = $cmd.Source; Prefix = @() }
        }
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    Write-Host "[ERROR] 未找到 Python 3。请安装并加入 PATH。" -ForegroundColor Red
    exit 2
}

$argsList = @() + $py.Prefix + @($SyncPy)
if ($ForceLargeDelete) { $argsList += '--force' }
if ($Resync) { $argsList += '--resync' }
if ($DryRun) { $argsList += '--dry-run' }

& $py.Exe @argsList
exit $LASTEXITCODE
