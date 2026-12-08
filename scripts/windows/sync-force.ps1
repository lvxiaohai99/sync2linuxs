#Requires -Version 5.1
<#
.SYNOPSIS
  删除保护触发后，确认再强制同步（可叠加 Path/Mirror/NoFilter 等）
#>
param(
    [switch]$Resync,
    [switch]$DryRun,
    [switch]$NoFilter,
    [string[]]$Path = @(),
    [ValidateSet("", "keep-both", "newer", "a-wins", "b-wins")]
    [string]$Conflict = "",
    [ValidateSet("", "a-to-b", "b-to-a", "a", "b", "A", "B")]
    [string]$Mirror = ""
)

$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot

Write-Host ""
Write-Host "============================================================" -ForegroundColor Yellow
Write-Host "  强制同步（--force，可叠加 -Path / -Mirror / -NoFilter）" -ForegroundColor Yellow
Write-Host "============================================================" -ForegroundColor Yellow
Write-Host ""
Write-Host "作用：绕过 --max-delete 保护。风险：删错难恢复。"
Write-Host ""

$answer = Read-Host "确认强制执行？请输入 YES（其他任意内容则取消）"
if ($answer -ne 'YES') {
    Write-Host "已取消。" -ForegroundColor Green
    exit 0
}

$splat = @{ ForceLargeDelete = $true }
if ($Resync) { $splat.Resync = $true }
if ($DryRun) { $splat.DryRun = $true }
if ($NoFilter) { $splat.NoFilter = $true }
if ($Path) { $splat.Path = $Path }
if ($Conflict) { $splat.Conflict = $Conflict }
if ($Mirror) { $splat.Mirror = $Mirror }

& (Join-Path $Here 'sync.ps1') @splat
exit $LASTEXITCODE
