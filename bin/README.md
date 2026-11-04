# rclone 工具目录

**仓库里不提交各系统的 rclone 二进制**（每个约 80MB+，且 Windows / macOS / Linux 各不相同）。

## 会不会自动下载？

**会。** 运行 `python scripts/sync.py`、各系统入口脚本（如 `scripts/windows/deploy.ps1`）时，如果本机找不到 rclone，`sync.py` 会按**当前操作系统**自动从官网下载到本目录：

| 系统 | 下载到 |
|------|--------|
| Windows | `bin/rclone.exe` |
| macOS | `bin/rclone` |
| Linux | `bin/rclone` |

因此 Git 里看不到「其他系统的文件」是正常的：每台电脑只下载自己需要的那一份。

也可不放本目录：若系统 PATH 里已有 `rclone`（如 `brew install rclone`），会直接使用。

## 手动下载（可选）

### Windows

```powershell
cd $PSScriptRoot
$ver = 'v1.75.1'
$url = "https://downloads.rclone.org/$ver/rclone-$ver-windows-amd64.zip"
$zip = Join-Path $env:TEMP 'rclone.zip'
Invoke-WebRequest -Uri $url -OutFile $zip
Expand-Archive -Path $zip -DestinationPath $env:TEMP -Force
Copy-Item (Join-Path $env:TEMP "rclone-$ver-windows-amd64\rclone.exe") -Destination .\rclone.exe -Force
.\rclone.exe version
```

### macOS

```bash
brew install rclone
# 或放到本目录：从 https://rclone.org/downloads/ 下 macOS 包后
# cp /path/to/rclone ./rclone && chmod +x ./rclone
```

### Linux

```bash
ver=v1.75.1
curl -L "https://downloads.rclone.org/$ver/rclone-$ver-linux-amd64.zip" -o /tmp/rclone.zip
unzip /tmp/rclone.zip -d /tmp
cp /tmp/rclone-$ver-linux-amd64/rclone ./rclone
chmod +x ./rclone
./rclone version
```

## 配置

`config.json`：

```json
"rclone": {
  "bin": "",
  "version": "v1.75.1",
  "extra_args": []
}
```

- `bin`：自定义可执行文件路径（留空则用 `bin/` 或 PATH）  
- `version`：自动下载时使用的版本号  
