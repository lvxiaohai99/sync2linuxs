#Requires -Version 5.1
<#
.SYNOPSIS
  删除保护触发后，确认再强制同步
#>
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot

Write-Host ""
Write-Host "============================================================" -ForegroundColor Yellow
Write-Host "  强制同步（rclone bisync --force）" -ForegroundColor Yellow
Write-Host "============================================================" -ForegroundColor Yellow
Write-Host ""
Write-Host "作用：绕过 --max-delete 保护。风险：删错难恢复。策略见 config.json 的 conflict_mode。"
Write-Host ""

$answer = Read-Host "确认强制执行？请输入 YES（其他任意内容则取消）"
if ($answer -ne 'YES') {
    Write-Host "已取消。" -ForegroundColor Green
    exit 0
}

& (Join-Path $Here 'sync.ps1') -ForceLargeDelete
exit $LASTEXITCODE
