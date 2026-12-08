# dev_hub — 本机 PC(A) 中枢：MCP 部署与采日志

开发在 **B**，测试在 **C**；**B↔C 不通**时由本机 **A** 经 SSH 中转。日常入口是 **Cursor MCP**。

| 文档 | 内容 |
|------|------|
| **[docs/DESIGN.md](./docs/DESIGN.md)** | 实现方案：拓扑图、时序图、分工、工具面 |
| **[docs/DEPLOY.md](./docs/DEPLOY.md)** | 部署：依赖、MCP、Cursor 配置、**跨平台与入库约定** |
| 本文 | 目录结构、快速使用、密码/密钥、配置字段 |

```text
Cursor 模型  --MCP-->  本机 A(dev_hub)  --SSH-->  B
                              +--SSH-->  C
```

**跨平台：** 核心为纯 Python（`pathlib` + `paramiko`），Windows / macOS / Linux 均可。  
**可入库：** `.cursor/mcp.json` 使用 `${workspaceFolder}`，不写盘符绝对路径。详见 [DEPLOY.md](./docs/DEPLOY.md)。

### 定位：MCP = 传输桥

- **`hosts` 可配多台**测试机（C208、C209…），模型用 `host_ref` 选择  
- **部署/日志默认动态**：模型自己决定命令；MCP 提供 `transfer`（B→A→C 传文件）和 `run_on_host`（在 B/C 执行）  
- **`targets` 可选**：只有你想「一键配方」时才写 `artifact`/`deploy`/`logs`  
- 桥接模式请保持 `defaults.allow_arbitrary_run: true`（否则命令被白名单拦住）

---

## 目录结构

```text
dev_hub/
├── README.md
├── requirements.txt
├── pyproject.toml            # 可选：pip install -e .
├── run_mcp.py                # Cursor MCP 薄入口
├── run_cli.py                # 调试 CLI 薄入口
├── config/
│   ├── example.json          # 模板（入库）
│   └── local.json            # 本机配置（不入库）
├── docs/
│   ├── DESIGN.md
│   └── DEPLOY.md
└── src/hub/                  # 核心包
    ├── paths.py / config.py / ssh.py
    ├── service.py
    ├── mcp_app.py / cli.py
    └── __main__.py
```

---

## 一次配置（摘要）

详情见 **[docs/DEPLOY.md](./docs/DEPLOY.md)**。在仓库根打开 Cursor。

```bash
cd dev_hub
python -m pip install -r requirements.txt
cp config/example.json config/local.json
# 编辑 config/local.json：填 C 的 password，改产物 / 部署 / 日志

python run_cli.py status board208
```

项目 [`.cursor/mcp.json`](../.cursor/mcp.json) 已配置为：

```json
"command": "python",
"args": ["${workspaceFolder}/dev_hub/run_mcp.py"]
```

**重启 Cursor** 后启用 **dev-hub**。要求 PATH 中有 `python`（仅有 `python3` 时见 DEPLOY）。

| 工具（主） | 作用 |
|------|------|
| `list_hosts` | 有哪些 B/C |
| `probe_host` | 探连通 |
| `transfer` | 经 A 拷文件（B↔C 不通时必用） |
| `run_on_host` | 在 B 或 C 上执行任意部署/日志命令 |
| 工具（可选配方） | `list_targets` / `deploy` / `fetch_logs` / `status` |

> MCP **必须在本机 A 跑**。  
> **Remote-SSH 到 38 的窗口默认没有本机 MCP**（Cursor 会在远端起进程）。  
> 简单：本机窗口调 MCP；或本机**双击** `scripts/bridge.bat`（启动/停止/状态/日志），38 用 url 配置，见 [DEPLOY.md](./docs/DEPLOY.md)。  
> MCP 调用审计日志：`logs/dev_hub/mcp/calls-*.log`。

### 调试 CLI

```bash
python run_cli.py list
python run_cli.py status board208
python run_cli.py deploy board208
python run_cli.py logs board208
python run_cli.py run board208 "uptime"
```

---

## 登录方式：密码（推荐）或密钥

`hosts` 条目：**有 `password` 就只走密码**。

| 写法 | 含义 |
|------|------|
| `"password": "…"` | 用户名密码 |
| `"identity": "~/.ssh/某私钥"` | 指定私钥（`~` 各平台会展开） |
| 两者都空 | 默认密钥 / agent / `~/.ssh/config` |

```json
"C208": {
  "host": "10.254.208.3",
  "user": "root",
  "password": "你的密码",
  "port": 22
}
```

`config/local.json` 已 gitignore，勿提交密码。

---

## 若必须用密钥

**Windows (PowerShell):**

```powershell
ssh-keygen -t ed25519 -f $env:USERPROFILE\.ssh\id_ed25519_device -N ""
Get-Content $env:USERPROFILE\.ssh\id_ed25519_device.pub | ssh USER@IP "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
ssh -i $env:USERPROFILE\.ssh\id_ed25519_device USER@IP hostname
```

**macOS / Linux:**

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_device -N ""
ssh-copy-id -i ~/.ssh/id_ed25519_device.pub USER@IP
# 或：
# cat ~/.ssh/id_ed25519_device.pub | ssh USER@IP "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
ssh -i ~/.ssh/id_ed25519_device USER@IP hostname
```

配置里写 `"identity": "~/.ssh/id_ed25519_device"`，不要同时填 `password`。  
主机密钥变更：`ssh-keygen -R <IP>`。

---

## 配置字段（`config/local.json`）

| 字段 | 含义 |
|------|------|
| `hosts.*.password` / `identity` | 认证（密码优先） |
| `targets.*.host` | 指向某个 C |
| `targets.*.build_host` | 产物所在 B，默认 `B` |
| `targets.*.artifact` | `from_B` / `to_C` |
| `targets.*.deploy` / `logs` | 部署命令与采日志 |
| `targets.*.allow_commands` | `run_on_c` 白名单 |
| `defaults.allow_arbitrary_run` | 放开任意命令（默认 false） |

加板子：只改 `config/local.json`。日志落盘：仓库根下 `logs/dev_hub/<target>/<时间>/`。

---

## 和 `pc_jump` 的关系

B 连不回 A 时不要用跳板；用本 MCP。见 [docs/DESIGN.md](./docs/DESIGN.md)、[pc_jump/38-devices.md](../pc_jump/38-devices.md)。

---

**版本：** 0.4  
**最后更新：** 2026-12-08
