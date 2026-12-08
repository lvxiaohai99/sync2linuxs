# 部署文档：dev_hub MCP Server + Cursor 配置

面向本机 **PC(A)**。按顺序做完后，Cursor 里应能直接调用 `deploy` / `fetch_logs` 等工具。

方案背景见 [DESIGN.md](./DESIGN.md)。日常用法见 [README.md](../README.md)。

**可入库：** 下文与 `.cursor/mcp.json` **不写本机绝对路径**，使用 `${workspaceFolder}` 与 PATH 中的 `python`。

---

## 跨平台说明

| 层 | Windows | macOS / Linux |
|----|---------|----------------|
| 核心代码 `src/hub/` | 支持（`pathlib` + `paramiko`） | 支持 |
| 配置 `~/.ssh/...`、`~/sync/...` | 支持（会展开用户目录） | 支持 |
| CLI `run_cli.py` | `python run_cli.py …` | `python3 run_cli.py …`（或 `python`） |
| Cursor MCP | PATH 里要有 `python` | PATH 里要有 `python`（可做 `python`→`python3` 别名） |

当前**已按跨平台落地**：不依赖 `D:\…` 之类路径。若本机只有 `python3`，任选其一：

- 安装/配置使 `python` 可用，或  
- 把 `.cursor/mcp.json` 里 `"command": "python"` 改成 `"python3"`（仅本机，勿把个人路径提交回去），或  
- `pip install -e ./dev_hub` 后把 command 改成 `"dev-hub-mcp"`（见下文可选方式）

---

## 前提

- **Python 3.10+**，且终端里能运行 `python --version`（或按上表改用 `python3`）
- 用 Cursor 打开**仓库根目录**（含 `.cursor/mcp.json` 与 `dev_hub/` 的那一层）
- A 能 SSH 到开发机 B、测试机 C
- Cursor 桌面版已安装

---

## 第一步：安装 Python 依赖

在仓库根目录：

```bash
cd dev_hub
python -m pip install -r requirements.txt
# 若命令是 python3：
# python3 -m pip install -r requirements.txt
```

可选（推荐团队统一）：可编辑安装，得到 `dev-hub` / `dev-hub-mcp` 命令：

```bash
python -m pip install -e .
```

自检：

```bash
python -c "from mcp.server.mcpserver import MCPServer; import paramiko; print('deps ok')"
```

---

## 第二步：准备配置文件

```bash
cd dev_hub
cp config/example.json config/local.json
# Windows PowerShell 也可用：
# Copy-Item config\example.json config\local.json
```

编辑 `config/local.json`：

1. **B**：地址、用户、`identity` 或密码  
2. **C**：地址、用户、**`password`**（推荐）或 `identity`  
3. **targets**：产物路径、`deploy`、`logs`  

`config/local.json` **已 gitignore，勿提交**。也可用环境变量 `DEV_HUB_CONFIG` 指向任意配置文件（可用 `${userHome}/...` 等，勿写死盘符）。

CLI 验证：

```bash
python run_cli.py list
python run_cli.py status board208
```

`status` 里 `"ok": true` 即表示连上 C。

---

## 第三步：注册 MCP Server（给 Cursor）

本 MCP 是 **stdio 本地进程**：不装系统服务，也不用常开终端。Cursor 需要工具时会自动启动。

### 方式 A：项目级（推荐，已入库）

仓库根 [`.cursor/mcp.json`](../../.cursor/mcp.json)：

```json
{
  "mcpServers": {
    "dev-hub": {
      "command": "python",
      "args": ["${workspaceFolder}/dev_hub/run_mcp.py"],
      "env": {
        "PYTHONUTF8": "1"
      }
    }
  }
}
```

说明：

- `${workspaceFolder}` = 含 `.cursor/mcp.json` 的项目根，**跨机器可入库**
- 正斜杠 `/` 在 Cursor 插值后各平台可用；也可用 `${workspaceFolder}${/}dev_hub${/}run_mcp.py`
- `command` 使用 PATH 中的 `python`，不写绝对路径
- 可选环境变量：`DEV_HUB_CONFIG`（自定义配置文件路径）

改完后 **重启 Cursor**，或在 MCP 面板重新启用 **dev-hub**。

### 方式 B：可编辑安装后的命令名

```bash
cd dev_hub && python -m pip install -e .
```

然后 `.cursor/mcp.json` 可改为：

```json
{
  "mcpServers": {
    "dev-hub": {
      "command": "dev-hub-mcp",
      "env": { "PYTHONUTF8": "1" }
    }
  }
}
```

需保证安装后的 Scripts/`bin` 在 PATH 中（跨平台一致）。

### 方式 C：用户全局配置

把同样一段放进 `~/.cursor/mcp.json`。仍建议用 `${workspaceFolder}`，不要写死盘符。

### 手动拉起（仅排查）

```bash
python dev_hub/run_mcp.py
# 或在 dev_hub 目录下：
# python run_mcp.py
```

stderr 应出现：`dev-hub MCP server starting (stdio)`。用 `Ctrl+C` 结束。

---

## 第四步：在 Cursor 里确认

1. 打开**仓库根**工作区（不是只开 `dev_hub` 子目录，否则 `${workspaceFolder}` 可能对不上）  
2. **Settings → MCP**，**dev-hub** 为已启用  
3. 工具列表：`list_targets` / `status` / `deploy` / `fetch_logs` / `run_on_c`  
4. 对话：「用 dev-hub 的 list_targets，再 status board208」

### Remote-SSH 连 B（38）时为什么看不到 MCP？

**Cursor 限制：** 走 Remote-SSH 时，stdio 型的 MCP（`command`/`args`）会在**远端 B** 上启动，不会用你本机 A 的进程。

因此：

- 本机窗口：项目里 `.cursor/mcp.json`（stdio）→ 正常  
- 连到 38 的窗口：不会自动出现「跑在 A 上」的 dev-hub；若硬在 38 起 stdio，也**到不了测试机 C**

#### 做法一（最简单）

- **写代码**：Remote-SSH 到 38  
- **部署/采日志**：回到**本机**打开的仓库窗口，让 Agent 调 MCP  

两窗口并用即可。

#### 做法二（远端窗口也要用 MCP）：本机 HTTP + 反向隧道

1. **本机 A** 启动桥（HTTP MCP + 把端口反代到 38）：

**双击：** `dev_hub\scripts\bridge.bat` → 菜单（启动/停止/状态/日志）。

命令行：

```powershell
cd dev_hub\scripts
.\bridge.bat start     # 后台启动 HTTP MCP + SSH 隧道
.\bridge.bat status    # 查进程 / 端口
.\bridge.bat logs      # MCP 调用日志 + 进程日志
.\bridge.bat stop      # 停止
# 默认 Remote=lvhaitao@10.255.10.38  Port=8765
```

MCP 每次工具调用会写入：`logs/dev_hub/mcp/calls-YYYYMMDD.log`（JSON 行，含耗时/参数摘要/结果预览）。

2. **在 38 上**写用户级 MCP（推荐，避免和本机 stdio 配置冲突），例如 `~/.cursor/mcp.json`：

```json
{
  "mcpServers": {
    "dev-hub": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

模板见 [`config/mcp.remote.example.json`](../config/mcp.remote.example.json)。

3. 在 **Remote-SSH 窗口**重启 Cursor / 重载 MCP，应能看到 **dev-hub**（url 型）。

原理：MCP 仍在 A 执行 SSH 到 B/C；38 只是通过 `localhost:8765` 隧道把请求转回 A。

---

## 第五步：验收清单

| 步骤 | 操作 | 期望 |
|------|------|------|
| 依赖 | `pip install -r requirements.txt` | 无报错 |
| 配置 | `config/local.json` | 含真实密码或密钥 |
| CLI | `python run_cli.py status board208` | `"ok": true` |
| MCP | 面板 **dev-hub** | 已启用 |
| 路径 | `.cursor/mcp.json` | 无本机绝对路径 |
| 模型 | list_targets / status | tool call 成功 |

---

## 常见问题

**MCP Failed to start / 找不到 python**  
终端执行 `python --version`。没有则安装 Python 并加入 PATH，或把 mcp.json 的 `command` 改为本机可用的 `python3`（个人改动勿强推绝对路径入库）。

**打开了错误的工作区根**  
必须打开含 `.cursor/` 与 `dev_hub/` 的仓库根，否则 `${workspaceFolder}/dev_hub/run_mcp.py` 会找不到文件。

**status 失败**  
先用 `python run_cli.py status board208`；改密码或 `ssh-keygen -R <IP>`。

**改了 local.json 不生效**  
MCP 面板 Disable→Enable，或重启 Cursor。

**换机器**  
装依赖 → 复制/新建 `config/local.json` → 保证 `python` 在 PATH → 重启 Cursor。**无需改 mcp.json 路径。**

---

## 文件一览

| 文件 | 作用 | 是否入库 |
|------|------|----------|
| `.cursor/mcp.json` | Cursor 注册（相对工作区） | 是 |
| `run_mcp.py` / `run_cli.py` | 薄入口 | 是 |
| `src/hub/` | 核心包 | 是 |
| `config/example.json` | 配置模板 | 是 |
| `config/local.json` | 本机密钥/密码 | **否** |
| `pyproject.toml` | 可选 `pip install -e .` | 是 |
| `requirements.txt` | 依赖 | 是 |

---

**版本：** 0.4  
**最后更新：** 2026-12-08  
