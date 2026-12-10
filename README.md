# sync2linuxs — 双服务器目录同步

本机（Windows / macOS / Linux）中转，用 rclone bisync 双向同步两台服务器目录。

**仓库：** https://github.com/lvxiaohai99/sync2linuxs

## 目录结构

```
sync2linuxs/
├── README.md
├── config.example.json    # 配置模板 → 复制为 config.json
├── config.json            # 本机配置（不提交 Git）
├── .syncignore            # 同步排除规则
├── bin/                   # rclone（按系统自动下载）
├── docs/                  # 详细文档
├── logs/                  # 运行日志
├── dev_hub/               # 本机 MCP：B 开发 → A 部署 C / 采日志（B↔C 不通时用）
├── pc_jump/               # 旧：B 经 PC 跳 C（需 B 能连回 PC）
├── plugin_export_helper/  # Chrome 扩展：把已安装/商店扩展导出到本机
└── scripts/
    ├── sync.py            # 跨平台核心（所有入口最终都调它）
    ├── windows/           # Windows 专用
    │   ├── sync.ps1
    │   ├── deploy.ps1
    │   ├── sync-force.ps1
    │   └── test-resync.ps1
    ├── macos/             # macOS 专用
    │   ├── deploy.sh
    │   ├── sync.sh
    │   ├── sync-force.sh
    │   └── test-resync.sh
    └── linux/             # Linux 专用
        ├── deploy.sh
        ├── sync.sh
        ├── sync-force.sh
        └── test-resync.sh
```

**怎么记：** 打开 `scripts/`，进你电脑对应的系统文件夹，运行里面的命令。

---

## 快速开始

```bash
cp config.example.json config.json
# 编辑 config.json：hosts / user / key_file 或 password / conflict_mode
```

**登录：有密钥用密钥，没有密钥用密码。**

```json
"key_file": "~/.ssh/xxx",   // 有文件 → 密钥
"password": ""              // key 为空时填 SSH 密码
```

### Windows

```powershell
# 管理员部署（写 rclone 配置 + 计划任务；缺 rclone 会自动下载）
powershell -ExecutionPolicy Bypass -File .\scripts\windows\deploy.ps1

# 日常同步
.\scripts\windows\sync.ps1
```

### macOS

```bash
chmod +x scripts/macos/*.sh
./scripts/macos/deploy.sh    # 写 rclone 配置 + 首次同步 + 按 config.json 装 cron
./scripts/macos/sync.sh      # 日常同步
```

### Linux

```bash
chmod +x scripts/linux/*.sh
./scripts/linux/deploy.sh    # 写 rclone 配置 + 首次同步 + 按 config.json 装 cron
./scripts/linux/sync.sh      # 日常同步
```

任意系统也可直接：

```bash
python scripts/sync.py
```

---

## 配置（config.json）

| 字段 | 含义 |
|------|------|
| `hosts` | 多 IP，按顺序探测，谁通连谁 |
| `sync_dir` | 远端目录名，默认 `sync` → `~/sync` |
| `conflict_mode` | 默认冲突策略：`keep-both` / `newer` / `a-wins` / `b-wins`（含 `--resync` 时的 `--resync-mode`，否则裸 resync 会固定偏 A） |
| `preserve_exec` | 默认可不写（当作 `true`）：同步成功后对齐脚本可执行权限（`+x`）。rclone SFTP 本身不保权限，关了会丢 |
| `key_file` | SSH 私钥；没有就 `""` |
| `password` | 无密钥时的 SSH 密码（若用密码且要对齐 `+x`，需本机 `pip install paramiko`） |
| `schedule.times` | 定时同步时间（Windows 计划任务 / Mac·Linux cron） |

完整示例见 [config.example.json](config.example.json)。

### 手动指定目录 / 冲突谁赢 / 强制单向覆盖

日常整仓仍是**双向**同步。需要时可以只同步某个子目录，或强制让一边完全覆盖另一边：

三端参数一致（核心都是 `scripts/sync.py`）：

```powershell
# Windows
.\scripts\windows\sync.ps1 -Path utils -Conflict a-wins
.\scripts\windows\sync.ps1 -Path ops,x509 -Conflict a-wins
.\scripts\windows\sync.ps1 -Path utils -Mirror a-to-b -ForceLargeDelete
.\scripts\windows\sync.ps1 -Path utils -Mirror a-to-b -ForceLargeDelete -NoFilter
```

```bash
# macOS
./scripts/macos/sync.sh --path utils --conflict a-wins
./scripts/macos/sync.sh --path ops,x509 --conflict a-wins
./scripts/macos/sync.sh --path utils --mirror a-to-b --force
./scripts/macos/sync.sh --path utils --mirror a-to-b --force --no-exclude

# Linux
./scripts/linux/sync.sh --path utils --conflict a-wins
./scripts/linux/sync.sh --path ops --path x509 --conflict a-wins
./scripts/linux/sync.sh --path utils --mirror a-to-b --force
./scripts/linux/sync.sh --path utils --mirror a-to-b --force --no-exclude

# 或任意系统直接：
python scripts/sync.py --path utils --mirror a-to-b --force --no-exclude
python scripts/sync.py --path ops,x509 --conflict a-wins
```

| 参数 | 含义 |
|------|------|
| `-Path` / `--path` | 只处理 `~/sync` 下这些子目录（可多个：`ops,x509` 或重复传参） |
| `-Conflict` / `--conflict` | **双向**时：冲突文件谁赢（`a-wins` / `b-wins` / `newer` / `keep-both`） |
| `-Mirror` / `--mirror` | **强制单向整目录覆盖**：`a-to-b`=A→B，`b-to-a`=B→A |
| `-NoFilter` / `--no-exclude` | 忽略 `.syncignore`，本次不做排除（完整镜像） |
| `-ForceLargeDelete` / `--force` | 允许大批量删除目标端多余文件 |

区别（很重要）：

- `-Conflict a-wins`：两边都改过的文件才听 A；不是整文件夹强推  
- `-Mirror a-to-b`：指定范围内，**全部以 A 为准**，B 会变成和 A 一样（默认仍受 `.syncignore` 限制）  
- `-Mirror` + `-NoFilter`：连过滤也不要，真正完整镜像  

单向覆盖后，若还要继续日常双向同步，对该路径再跑一次带 `-Resync` 的同步以重建基准。

---

## 常用命令

| 目的 | Windows | macOS | Linux |
|------|---------|-------|-------|
| 同步 | `.\scripts\windows\sync.ps1` | `./scripts/macos/sync.sh` | `./scripts/linux/sync.sh` |
| 指定目录（双向） | `.\scripts\windows\sync.ps1 -Path ops,x509 -Conflict a-wins` | `./scripts/macos/sync.sh --path ops,x509 --conflict a-wins` | `./scripts/linux/sync.sh --path ops,x509 --conflict a-wins` |
| 强制单向覆盖 | `.\scripts\windows\sync.ps1 -Path 子目录 -Mirror a-to-b` | `./scripts/macos/sync.sh --path 子目录 --mirror a-to-b` | `./scripts/linux/sync.sh --path 子目录 --mirror a-to-b` |
| 完整镜像（无过滤） | `.\scripts\windows\sync.ps1 -Path 子目录 -Mirror a-to-b -ForceLargeDelete -NoFilter` | `./scripts/macos/sync.sh --path 子目录 --mirror a-to-b --force --no-exclude` | `./scripts/linux/sync.sh --path 子目录 --mirror a-to-b --force --no-exclude` |
| 强制删除同步 | `.\scripts\windows\sync-force.ps1`（可再加 `-Path`/`-Mirror`） | `./scripts/macos/sync-force.sh --path ... --mirror ...` | `./scripts/linux/sync-force.sh --path ... --mirror ...` |
| 重建基准 | `.\scripts\windows\test-resync.ps1`（可加 `-Path`） | `./scripts/macos/test-resync.sh --path ...` | `./scripts/linux/test-resync.sh --path ...` |
| 部署 | `.\scripts\windows\deploy.ps1` | `./scripts/macos/deploy.sh` | `./scripts/linux/deploy.sh` |

```bash
python scripts/sync.py --dry-run
python scripts/sync.py --show-config
python scripts/sync.py --path git_code --mirror a-to-b
python scripts/sync.py --path git_code/bsp_repo/rootfs-emmc --conflict a-wins
```

---

## 依赖

1. Python 3  
2. rclone（首次运行按 OS 自动下载到 `bin/`，见 [bin/README.md](bin/README.md)）  
3. `config.json` 中配置好密钥或密码  

---

## 更多文档

- [dev_hub/README.md](dev_hub/README.md) — **MCP 中枢**：开发机 B → 本机部署测试机 C / 采日志（B↔C 不通时）  
- [dev_hub/docs/DESIGN.md](dev_hub/docs/DESIGN.md) — 实现方案（拓扑、工具面、为何在 A 跑）  
- [dev_hub/docs/DEPLOY.md](dev_hub/docs/DEPLOY.md) — **MCP / Cursor 部署与配置**（相对路径、跨平台）  
- [pc_jump/README.md](pc_jump/README.md) — 旧跳板方案（需 B 能连回 PC）  
- [plugin_export_helper/README.md](plugin_export_helper/README.md) — Chrome 插件本地导出助手（安装与使用）  
- [docs/syncignore.md](docs/syncignore.md) — 排除规则说明  
- [docs/testing.md](docs/testing.md) — 测试步骤  
- [docs/design.md](docs/design.md) — 早期方案设计（参考）  
- [docs/diagrams/](docs/diagrams/) — PlantUML 时序图（含车机休眠/唤醒示例）  

---

**版本：** 2.9  
**最后更新：** 2026-12-10

### 近期说明

- `.so` 等编译产物默认不同步（见 `.syncignore`）
- `rootfs` **仍同步**；排除坏链接/运行时目录（见 `.syncignore`）
- Windows / macOS / Linux **同一套参数**：`--path`、`--conflict`、`--mirror`、`--no-exclude`、`--force`、`--resync`
- 改完 `.syncignore` 或上次失败后，对该范围重建：`./scripts/<系统>/... --path git_code --resync`
- **可执行权限**：同步成功后会自动对齐 `+x`（一边有则两边都有；并对 `*.sh` 等脚本兜底）。不需要可设 `"preserve_exec": false`
- 权限对齐经 SSH stdin 传路径（避免 Windows 命令行过长），输出按 UTF-8 解码（避免 GBK 报错）
