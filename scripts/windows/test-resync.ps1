#Requires -Version 5.1
# 清空 bisync 状态并强制 --resync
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

& (Join-Path $Here 'sync.ps1') -Resync
exit $LASTEXITCODE
