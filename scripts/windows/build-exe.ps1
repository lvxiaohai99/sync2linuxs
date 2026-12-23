#Requires -Version 5.1
<#
.SYNOPSIS
  把「双服务器目录同步」图形界面打包成 Windows exe（PyInstaller 单文件）。

.DESCRIPTION
  产物在项目根目录 dist\sync2linuxs\ ，整个文件夹拷走就能用：
    sync2linuxs.exe        图形界面（双击打开，无黑窗口）
    config.example.json    配置模板（首次打开会自动生成 config.json）
    .syncignore            同步排除规则
  rclone 已直接打进 exe（打包前项目里没有 bin\rclone.exe 会自动下载），所以单个 exe 就能用。
  如果 exe 旁边另有 bin\rclone.exe，会优先用旁边这个（方便你临时换版本）。
    logs\                  运行日志

  config.json 默认不会打进包里（里面可能有密码）。需要把当前配置一起带走：加 -IncludeConfig。

.PARAMETER WithCli
  另外再打一个命令行版 sync2linuxs-cli.exe（带黑窗口，用法同 python scripts/sync.py）。

.PARAMETER IncludeConfig
  把项目根目录的 config.json 也复制进 dist（注意：可能含密码，别发给别人）。

.EXAMPLE
  .\scripts\windows\build-exe.ps1
  .\scripts\windows\build-exe.ps1 -WithCli
  .\scripts\windows\build-exe.ps1 -IncludeConfig
#>
param(
    [switch]$WithCli,
    [switch]$IncludeConfig
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Scripts     = Join-Path $ProjectRoot 'scripts'
$BuildDir    = Join-Path $ProjectRoot 'build'
$OutDir      = Join-Path $ProjectRoot 'dist\sync2linuxs'
$ExeName     = 'sync2linuxs'
Set-Location $ProjectRoot

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "[失败] $msg" -ForegroundColor Red; exit 1 }

# 同一时间只允许一个打包在跑。两个打包同时写 dist\sync2linuxs.exe，会把 exe 写坏，
# 双击就报 "Failed to load Python DLL ... python313.dll"。
$buildLock = New-Object System.Threading.Mutex($false, 'Global\sync2linuxs-build-exe')
if (-not $buildLock.WaitOne(0)) {
    Fail '已经有另一个打包正在运行（可能是别的终端窗口）。等它结束后再打，否则 exe 会被写坏。'
}

# 正在运行的 exe 会被占用，覆盖时容易写出残缺文件，先让用户关掉
$running = Get-Process -Name 'sync2linuxs', 'sync2linuxs-cli' -ErrorAction SilentlyContinue
if ($running) {
    Fail '检测到 sync2linuxs.exe 还在运行。请先关掉它（包括任务栏里的窗口），再重新打包。'
}

# ---------- 1. 检查 Python ----------
Step '检查 Python'
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { Fail '找不到 python，请先安装 Python 3.9 以上并加入 PATH。' }
Write-Host ("    " + (& python --version 2>&1))

# ---------- 2. 检查/安装依赖 ----------
# 需要：pyinstaller（打包）、ttkbootstrap（界面主题）、paramiko（密码登录时对齐链接/权限）
Step '检查打包依赖（缺什么装什么）'
$needs = @(
    @{ Module = 'PyInstaller';  Package = 'pyinstaller' },
    @{ Module = 'ttkbootstrap'; Package = 'ttkbootstrap>=1.10' },
    @{ Module = 'paramiko';     Package = 'paramiko' }
)
foreach ($n in $needs) {
    & python -c "import $($n.Module)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "    安装 $($n.Package) …"
        & python -m pip install --quiet $n.Package
        if ($LASTEXITCODE -ne 0) { Fail "安装 $($n.Package) 失败，请检查网络后重试。" }
    }
}

# ---------- 3. 打包函数 ----------
function Invoke-PyInstaller {
    param(
        [string]$Name,
        [string]$Entry,
        [bool]$Windowed
    )
    $piArgs = @(
        '-m', 'PyInstaller',
        '--noconfirm', '--clean', '--onefile',
        '--name', $Name,
        '--paths', $Scripts,
        '--distpath', $OutDir,
        '--workpath', (Join-Path $BuildDir $Name),
        '--specpath', $BuildDir,
        '--collect-all', 'ttkbootstrap',
        '--hidden-import', 'paramiko',
        '--exclude-module', 'numpy', '--exclude-module', 'pandas', '--exclude-module', 'matplotlib',
        '--exclude-module', 'scipy', '--exclude-module', 'IPython', '--exclude-module', 'pytest',
        '--add-data', ((Join-Path $ProjectRoot 'config.example.json') + ';.'),
        # rclone 直接打进 exe，运行时从内置副本启动，不用另外下载
        '--add-binary', ((Join-Path $ProjectRoot 'bin\rclone.exe') + ';bin')
    )
    if ($Windowed) { $piArgs += '--windowed' } else { $piArgs += '--console' }
    $piArgs += $Entry

    # PyInstaller 把进度写到 stderr，PowerShell 5.1 会误当成错误，所以这里临时放宽
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & python @piArgs 2>&1 | ForEach-Object { Write-Host "    $_" }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    if ($code -ne 0) {
        Fail "打包 $Name 失败（exit $code）。如果提示拒绝访问，请先关掉正在运行的 $Name.exe 再重试。"
    }
}

# ---------- 4. 打包 ----------
if (-not (Test-Path (Join-Path $ProjectRoot 'config.example.json'))) { Fail '缺少 config.example.json。' }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

# 打包前必须有 bin\rclone.exe（要塞进 exe）；没有就先自动下载
$rcloneSrc = Join-Path $ProjectRoot 'bin\rclone.exe'
if (-not (Test-Path $rcloneSrc)) {
    Step '项目里没有 bin\rclone.exe，先自动下载（要联网）'
    $dl = "import sys; sys.path.insert(0, r'$Scripts'); import sync; " +
          "sync.download_rclone(sync.PROJECT_ROOT / 'bin', sync.DEFAULT_RCLONE_VERSION)"
    & python -c $dl
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $rcloneSrc)) {
        Fail '下载 rclone 失败。请检查网络，或手动把 rclone.exe 放到项目的 bin\ 目录后重试。'
    }
}

Step "打包图形界面 → $ExeName.exe"
Invoke-PyInstaller -Name $ExeName -Entry (Join-Path $Scripts 'gui.py') -Windowed $true

if ($WithCli) {
    Step "打包命令行版 → $ExeName-cli.exe"
    Invoke-PyInstaller -Name "$ExeName-cli" -Entry (Join-Path $Scripts 'sync.py') -Windowed $false
}

# ---------- 5. 把运行需要的文件放到 exe 旁边 ----------
Step '复制配套文件'
Copy-Item (Join-Path $ProjectRoot 'config.example.json') $OutDir -Force
$ignoreFile = Join-Path $ProjectRoot '.syncignore'
if (Test-Path $ignoreFile) { Copy-Item $ignoreFile $OutDir -Force }
else { Write-Host '    [提示] 没找到 .syncignore，exe 旁边就不带排除规则。' -ForegroundColor Yellow }

Write-Host '    rclone 已内置在 exe 里，不需要再带 bin\ 文件夹'
# 旧版本打包留下的 bin\ 不再需要；如果还被占用就留着不管
$oldBin = Join-Path $OutDir 'bin'
if (Test-Path $oldBin) { Remove-Item $oldBin -Recurse -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path (Join-Path $OutDir 'logs') | Out-Null

if ($IncludeConfig) {
    $cfg = Join-Path $ProjectRoot 'config.json'
    if (Test-Path $cfg) {
        Copy-Item $cfg $OutDir -Force
        Write-Host '    已带上 config.json（里面可能有密码，别发给别人）' -ForegroundColor Yellow
    } else {
        Write-Host '    [提示] 项目里没有 config.json，已跳过。' -ForegroundColor Yellow
    }
}

# ---------- 6. 结果 ----------
Step '完成'
Get-ChildItem $OutDir -File | ForEach-Object {
    Write-Host ("    {0,-28} {1,8:N1} MB" -f $_.Name, ($_.Length / 1MB))
}
Write-Host ''
Write-Host "输出目录: $OutDir" -ForegroundColor Green
Write-Host '双击 sync2linuxs.exe 即可打开。首次打开请点「配置服务器」填写 A/B 地址。' -ForegroundColor Green
exit 0
