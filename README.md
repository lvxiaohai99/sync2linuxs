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
    ├── gui.py             # 图形界面：双栏目录 + 同步/复制/移动 + 服务器配置
    ├── windows/           # Windows 专用
    │   ├── sync.ps1
    │   ├── gui.ps1
    │   ├── deploy.ps1
    │   ├── sync-force.ps1
    │   └── test-resync.ps1
    ├── macos/             # macOS 专用
    │   ├── deploy.sh
    │   ├── sync.sh
    │   ├── gui.sh
    │   ├── sync-force.sh
    │   └── test-resync.sh
    └── linux/             # Linux 专用
        ├── deploy.sh
        ├── sync.sh
        ├── gui.sh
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

### 图形界面（推荐更灵活操作）

双栏列出服务器 A / B 的 `sync` 目录，可选双向同步、单向镜像、复制、移动，并在界面里改服务器地址。复制默认不删目标端多余文件；勾选 **复制时删除多余** 后，目标端多出来的文件会被删掉，效果类似覆盖：

```powershell
# Windows
.\scripts\windows\gui.ps1
```

```bash
# macOS / Linux
./scripts/macos/gui.sh
./scripts/linux/gui.sh

# 或任意系统
python scripts/gui.py
python scripts/sync.py --gui
```

界面内：**文件 → 服务器配置** 可改 hosts / 用户 / 端口 / 密钥或密码 / sync_dir / 冲突策略；点「连接/刷新」后双击目录进入，再选操作范围（当前目录 / 选中项 / 整仓）执行。  
两侧列表**只允许选中一侧**：点左侧会清掉右侧高亮，点右侧会清掉左侧。操作路径就是这一侧当前选中的文件夹。执行前请看确认框里的 path。

注意有两个不同的 `utils`：
- `sync/utils` → 顶层独立仓库（路径 `utils`）
- `sync/jgzd_git/utils` → `jgzd_git` 里的另一个仓库（路径 `jgzd_git/utils`）
点哪个同步哪个；看 `git status` 也要进对应目录。

开源 UI 主题（[ttkbootstrap](https://github.com/israel-dryer/ttkbootstrap)，可选）：

```bash
pip install -r scripts/requirements-gui.txt
```

安装后重启 GUI，在 **视图 → 主题** 切换 Nord / Catppuccin / Solarized / Tokyo Night 等；偏好保存在 `gui_prefs.json`。

---

## 配置（config.json）

| 字段 | 含义 |
|------|------|
| `hosts` | 多 IP，按顺序探测，谁通连谁 |
| `sync_dir` | 远端目录名，默认 `sync` → `~/sync` |
| `conflict_mode` | 默认冲突策略：`keep-both` / `newer` / `a-wins` / `b-wins`（含 `--resync` 时的 `--resync-mode`，否则裸 resync 会固定偏 A） |
| `preserve_links` | 默认 `true`：rclone **跳过跟随**符号链接，同步后再用 SSH 把两边真实 symlink 对齐（稳定版 SFTP 不能直接保留真链接）。复制/移动会在传输前记下源端链接 |
| `preserve_exec` | 默认 `true`：同步后再对齐文件权限。rclone SFTP 写不了 mode。复制/移动会在传输前记下源端权限，移动删源后仍按这份记录写回目标端 |
| `key_file` | SSH 私钥；没有就 `""` |
| `password` | 无密钥时的 SSH 密码（若用密码且要对齐链接/`+x`，需本机 `pip install paramiko`） |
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
python scripts/sync.py --path utils --transfer copy-a-to-b --delete-extra --force
```

| 参数 | 含义 |
|------|------|
| `-Path` / `--path` | 只处理 `~/sync` 下这些子目录（可多个：`ops,x509` 或重复传参） |
| `-Conflict` / `--conflict` | **双向**时：冲突文件谁赢（`a-wins` / `b-wins` / `newer` / `keep-both`） |
| `-Mirror` / `--mirror` | **强制单向整目录覆盖**：`a-to-b`=A→B，`b-to-a`=B→A |
| `-NoFilter` / `--no-exclude` | 忽略 `.syncignore`，本次不做排除（完整镜像） |
| `-ForceLargeDelete` / `--force` | 允许大批量删除目标端多余文件 |
| `--transfer copy-a-to-b --delete-extra` | 复制并删除目标端多余文件（类似覆盖；不勾 `--force` 时删除数量有上限） |

区别（很重要）：

- `-Conflict a-wins`：两边都改过的文件才听 A；不是整文件夹强推  
- `-Mirror a-to-b`：指定范围内，**代码/动态库等以 A 为准**。`.syncignore` 里的编译产物**内容不同步**，但 **A 没有的目录会从 B 删掉**（避免 B 多出 `fun_test`、多余 `build` 这类空壳）。两边都有的 `build/` 内部文件仍各自保留。  
- `-Mirror` + `-NoFilter`：连过滤也不要，真正完整镜像  

单向覆盖后，若还要继续日常双向同步，对该路径再跑一次带 `-Resync` 的同步以重建基准。

---

## 常用命令

| 目的 | Windows | macOS | Linux |
|------|---------|-------|-------|
| 图形界面 | `.\scripts\windows\gui.ps1` | `./scripts/macos/gui.sh` | `./scripts/linux/gui.sh` |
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

**版本：** 2.14  
**最后更新：** 2026-12-17

### 近期说明

- **关闭同步窗口会立刻结束后台算目录大小的任务**。以前窗口关了，终端还要等这些 rclone 算完，看起来像程序没退出。
- **双向同步 / 镜像也会在传输前记下权限，并按完整权限写回**。以前只补 `+x`，而且收尾超时后仍显示“全部完成”。现在权限记录失败会取消本次同步；收尾失败会明确报失败。
- **复制可勾选「复制时删除多余」**：目标端有、源端没有的文件会被删掉，效果类似覆盖。不勾选时，复制仍保留目标端多出来的文件。
- **复制/移动会保留源端文件权限和符号链接**：rclone 传文件时不带 Linux 权限。旧逻辑在传输结束后再扫源端；「移动」这时已经删掉源文件，目标端脚本会丢掉 `+x`，Git 就会显示“已修改”。现在传输前先记下源端权限和链接，完成后再写回目标端。权限记录失败时，移动会取消，避免源文件删了却补不回属性。
- `.so` 等编译产物默认不同步（见 `.syncignore`）
- `rootfs` **仍同步**；排除坏链接/运行时目录（见 `.syncignore`）
- Windows / macOS / Linux **同一套参数**：`--path`、`--conflict`、`--mirror`、`--no-exclude`、`--force`、`--resync`、`--transfer`、`--delete-extra`
- 改完 `.syncignore` 或上次失败后，对该范围重建：`./scripts/<系统>/... --path git_code --resync`
- **符号链接 / 可执行权限**：rclone SFTP 不能可靠保留真 symlink 与 mode。现默认 `skip_links` + 同步后 SSH 对齐（`preserve_links` / `preserve_exec`）。双向会合并两边再写回；**单向镜像只按源端对齐、只写目标端**（避免把 B 上多出来的链接写回 A）。刚升级建议对本范围 `-Resync` 一次
- 权限/链接对齐经 SSH **二进制** stdin 传路径（避免 Windows 把 `\n` 变成 `\r\n` 导致链接目标带 `\r`、git 误报修改）；可执行位只给「本来就是 +x」的文件，不再对全部 `*.sh` 兜底加权限
- 若同步后 A 上 git 一片「修改」但 B 干净：多半是旧版收尾弄脏了链接/`+x`，或双向把旧的 `.git/index`（对照表）留下来。先用 `git diff` 看是不是真改了内容：只有权限/对照表问题时，可用 `git reset`（不丢文件）或 `git reset --hard`（会丢未提交改动）清干净
- **`sync/utils` 与 `jgzd_git/utils` 是两个仓库**。前者若在提交后又改过源码（未 `git commit`），两边同步后 `git status` 仍会显示「修改」——这是未入库改动，不是同步失败
- **同步后一边干净、另一边大量 `deleted`**：常见是排除规则没把文件拷过去（如 `.clangd`、`*.out`、`*.bin`，以及规则里的 `dist/` 会挡住 `third_party/dist/*.zip`）。提交对象其实已经同步到了，在缺文件那台执行 `git checkout HEAD -- .`（或只检出缺失路径）即可从本机 `.git` 恢复工作区；以后若要以 A 磁盘为准且包含这些文件，需对该次同步关掉排除或调整 `.syncignore`
- **镜像覆盖后目录树对齐**：排除规则不传 `build/`、`*.a` 等内容，但会删掉目标端多出来的目录（源端已没有的 `tests/fun_test`、对方没有的 `build/`）。两边都有的 `build/` 内部产物仍不同步
- **收尾对齐链接**：SSH 带心跳与超时（避免卡在「对齐符号链接」）；扫描时跳过 `build/`、`install/` 等排除目录
