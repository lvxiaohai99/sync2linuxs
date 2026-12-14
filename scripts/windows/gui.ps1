#Requires -Version 5.1
<#
.SYNOPSIS
  打开双服务器目录同步图形界面（浏览 A/B 目录，选择同步/复制/移动）
#>
$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$GuiPy = Join-Path $ProjectRoot 'scripts\gui.py'
Set-Location $ProjectRoot
python $GuiPy @args
exit $LASTEXITCODE
