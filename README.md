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
| `conflict_mode` | `keep-both` / `newer` / `a-wins` / `b-wins` |
| `key_file` | SSH 私钥；没有就 `""` |
| `password` | 无密钥时的 SSH 密码 |
| `schedule.times` | 定时同步时间（Windows 计划任务 / Mac·Linux cron） |

完整示例见 [config.example.json](config.example.json)。

---

## 常用命令

| 目的 | Windows | macOS | Linux |
|------|---------|-------|-------|
| 同步 | `.\scripts\windows\sync.ps1` | `./scripts/macos/sync.sh` | `./scripts/linux/sync.sh` |
| 强制删除同步 | `.\scripts\windows\sync-force.ps1` | `./scripts/macos/sync-force.sh` | `./scripts/linux/sync-force.sh` |
| 重建基准 | `.\scripts\windows\test-resync.ps1` | `./scripts/macos/test-resync.sh` | `./scripts/linux/test-resync.sh` |
| 部署 | `.\scripts\windows\deploy.ps1` | `./scripts/macos/deploy.sh` | `./scripts/linux/deploy.sh` |

```bash
python scripts/sync.py --dry-run
python scripts/sync.py --show-config
```

---

## 依赖

1. Python 3  
2. rclone（首次运行按 OS 自动下载到 `bin/`，见 [bin/README.md](bin/README.md)）  
3. `config.json` 中配置好密钥或密码  

---

## 更多文档

- [docs/syncignore.md](docs/syncignore.md) — 排除规则说明  
- [docs/testing.md](docs/testing.md) — 测试步骤  
- [docs/design.md](docs/design.md) — 早期方案设计（参考）  

---

**版本：** 2.3  
**最后更新：** 2026-11-04
