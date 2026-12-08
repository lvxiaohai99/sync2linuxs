#Requires -Version 5.1
# 清空 bisync 状态并强制 --resync（可叠加 -Path / -Mirror 等）
param(
    [switch]$ForceLargeDelete,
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

Write-Host "========== 强制 resync =========="
if ($env:LOCALAPPDATA) {
    $stateDir = Join-Path $env:LOCALAPPDATA 'rclone\bisync'
} else {
    $stateDir = Join-Path $env:HOME '.cache/rclone/bisync'
}

if (Test-Path $stateDir) {
    Write-Host "清空状态目录: $stateDir"
    Get-ChildItem $stateDir -Force -ErrorAction SilentlyContinue |
        Remove-Item -Force -Recurse -ErrorAction SilentlyContinue
}

$splat = @{ Resync = $true }
if ($ForceLargeDelete) { $splat.ForceLargeDelete = $true }
if ($DryRun) { $splat.DryRun = $true }
if ($NoFilter) { $splat.NoFilter = $true }
if ($Path) { $splat.Path = $Path }
if ($Conflict) { $splat.Conflict = $Conflict }
if ($Mirror) { $splat.Mirror = $Mirror }

& (Join-Path $Here 'sync.ps1') @splat
exit $LASTEXITCODE
