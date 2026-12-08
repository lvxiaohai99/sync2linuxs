#Requires -Version 5.1
<#
.SYNOPSIS
  Windows 日常同步入口 → 调用 scripts/sync.py

.PARAMETER Path
  只同步 sync 下的子目录。可多个，例如：
    -Path ops,x509
    -Path ops -Path x509

.PARAMETER Conflict
  双向同步时，冲突以谁为准：keep-both / newer / a-wins / b-wins
  （只影响「两边都改过」的文件，不是整目录强制覆盖）

.PARAMETER Mirror
  强制单向覆盖整目录：
    a-to-b = A→B，目标 B 完全变成 A（B 多出来的会删）
    b-to-a = B→A，目标 A 完全变成 B
  可与 -Path 一起用：只强制覆盖该文件夹

.PARAMETER NoFilter
  忽略 .syncignore，本次不做排除过滤（完整镜像；常与 -Mirror 联用）
#>
param(
    [switch]$ForceLargeDelete,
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

# PowerShell 要用 -Resync，不能写 --resync（后者常被当成 -Path 的值，导致 python 报 --path expected one argument）
$realPaths = New-Object System.Collections.Generic.List[string]
foreach ($p in $Path) {
    if (-not $p) { continue }
    switch -Regex ($p.Trim()) {
        '^(--?)resync$' { $Resync = $true; continue }
        '^(--?)force$' { $ForceLargeDelete = $true; continue }
        '^(--?)dry-?run$' { $DryRun = $true; continue }
        '^(--?)no-?filter$' { $NoFilter = $true; continue }
        '^(--?)no-?exclude$' { $NoFilter = $true; continue }
        '^-' {
            Write-Host "[ERROR] 参数写法不对: $p" -ForegroundColor Red
            Write-Host "Windows 请用 PowerShell 风格，例如:" -ForegroundColor Yellow
            Write-Host "  .\sync.ps1 -Resync"
            Write-Host "  .\sync.ps1 -Path ops,x509 -Conflict newer"
            Write-Host "不要写 --resync / --path（那是 Linux/python 直调写法）。"
            exit 2
        }
        default { [void]$realPaths.Add($p) }
    }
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
if ($NoFilter) { $argsList += '--no-exclude' }
foreach ($p in $realPaths) {
    $argsList += @('--path', $p)
}
if ($Conflict) { $argsList += @('--conflict', $Conflict) }
if ($Mirror) { $argsList += @('--mirror', $Mirror.ToLower()) }

& $py.Exe @argsList
exit $LASTEXITCODE
