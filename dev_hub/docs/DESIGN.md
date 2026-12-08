# 实现方案：MCP 优先的 A 中枢闭环

本文是已确认方案的设计说明（含架构图与时序图）。

入库约定：文档与 `.cursor/mcp.json` **不写本机绝对路径**；MCP 使用 `${workspaceFolder}`。核心代码跨 Windows / macOS / Linux（详见 [DEPLOY.md](./DEPLOY.md)）。

## 目标

尽量少让人敲命令：在 Cursor 里开发完，由模型通过 **MCP** 完成「部署到测试机」和「采集日志」；人主要写代码，以及偶尔改 `config/local.json`。

**MCP 为唯一操作入口**；CLI 只作调试，不是日常主界面。

## 角色与网络约束

| 代号 | 是谁 | 作用 |
|------|------|------|
| **A** | 本机 Windows PC（Cursor 所在机） | 唯一调度与执行中枢；跑 MCP；能 SSH 到 B、C |
| **B** | 开发服务器（如 `10.255.10.38`） | 写代码、编译出产物 |
| **C** | 测试设备（如 `10.254.208.3`） | 跑测试、出日志 |

硬约束：

- **A ↔ B、A ↔ C 通**；**B ↔ C 不通**
- **B 往往连不回 A**（网管策略），因此不做「B 经 A 跳 C」的跳板主方案
- 凡「部署到 C」「从 C 拉日志」，**执行点必须在 A**
- 即使 Cursor Remote-SSH 连着 B 写代码，**MCP 仍须跑在 A**，才能碰到 C

### 拓扑图

```mermaid
flowchart LR
  Model[Cursor_Model]
  MCP[MCP_on_A]
  B[Dev_B]
  C[Test_C]
  Model -->|"tool call"| MCP
  MCP -->|"SSH"| B
  MCP -->|"SSH"| C
  B -.-x|"不通"| C
```

```text
Cursor 模型
    |  MCP 工具调用（stdio）
    v
本机 A 上的 dev_hub MCP
    |-- SSH/SFTP --> B（取产物）
    +-- SSH/SFTP --> C（推送、执行、采日志）
```

## 人与模型怎么分工

| 谁 | 做什么 |
|----|--------|
| 人 | 开发意图、改代码；加设备 / 改产物路径时改 `config/local.json`；危险操作确认 |
| 模型 + MCP | `list_targets` → `deploy` →（必要时）`run_on_c` → `fetch_logs` → 读日志改代码 → 再 `deploy` |
| 配置文件 | 有哪些 C、产物从哪来、部署跑啥、日志采啥——**改配置不改 MCP 代码** |

目标体验：说「部署 board208 并看最近日志」，模型自己调工具，人不用记 ssh/scp。

## MCP 工具面：传输桥（主）+ 可选配方

MCP 负责 **连通与搬运**；**怎么部署、怎么看日志由模型决定**（可再靠项目文档/规则补充领域知识）。

| 工具 | 作用 |
|------|------|
| `list_hosts` | 列出已配置的 B/C（可多台测试机） |
| `probe_host(host_ref)` | SSH 是否通 |
| `transfer(from, path, to, path)` | 经 A 中转拷文件（B↔C 不通时） |
| `run_on_host(host_ref, command)` | 在 B 或 C 上执行命令（部署/日志/诊断） |
| `list_targets` / `deploy` / `fetch_logs` | **可选**配置配方，非必须 |

`defaults.allow_arbitrary_run: true`（桥接推荐）：模型可自由拼命令。  
为 `false` 时走 `allow_commands` 白名单。

## 配置：多机 + 可选配方

`hosts` 可写多台 C；`targets` 可省略或只作快捷方式：

```json
{
  "hosts": {
    "B": { "role": "dev", "host": "10.255.10.38", "user": "lvhaitao", "identity": "~/.ssh/id_rsa_38" },
    "C208": { "role": "test", "host": "10.254.208.3", "user": "root", "password": "你的密码" },
    "C209": { "role": "test", "host": "10.254.208.9", "user": "root", "password": "你的密码" }
  },
  "targets": {},
  "defaults": { "mode": "bridge", "allow_arbitrary_run": true }
}
```

加一台测试机 = 在 `hosts` 加一项。详见 [README.md](../README.md)。

## 少人工闭环（模型驱动）

```mermaid
sequenceDiagram
  participant You as You
  participant Model as Cursor_Model
  participant MCP as MCP_on_A
  participant B as Dev_B
  participant C as Test_C
  You->>Model: 部署并排查 board208
  Model->>MCP: deploy board208
  MCP->>B: 取产物
  MCP->>C: 推送并执行部署
  MCP-->>Model: 部署结果
  Model->>MCP: fetch_logs board208
  MCP->>C: 采集日志
  MCP-->>Model: 日志正文
  Model->>B: 改代码_RemoteSSH或同步
  Model->>MCP: deploy board208
  MCP-->>Model: 再次结果
  Model-->>You: 结论或需拍板的点
```

人只在「大改是否合并 / 是否允许危险命令」时介入。

## 实现结构（本目录）

```text
dev_hub/
├── run_mcp.py / run_cli.py   # 薄入口（给 Cursor / 调试）
├── config/                   # example.json + local.json
├── docs/                     # DESIGN / DEPLOY
└── src/hub/                  # 核心包
    ├── paths.py / config.py / ssh.py
    ├── service.py            # 业务编排
    ├── mcp_app.py / cli.py   # 对外适配
    └── __main__.py
```

| 路径 | 作用 |
|------|------|
| `run_mcp.py` | Cursor 拉起的 MCP 入口 |
| `src/hub/mcp_app.py` | 注册 MCP 工具 |
| `src/hub/service.py` | deploy / logs / status / run |
| `src/hub/ssh.py` | SSH/SFTP（密码或密钥） |
| `src/hub/config.py` | 读 `config/local.json` |
| `run_cli.py` | 调试 CLI |
| `.cursor/mcp.json`（仓库根） | 指向 `run_mcp.py` |

实现要点：

1. **MCP 为本、CLI 为辅**：SSH 编排在 `service`/`ssh`；Cursor 经本机 `mcp.json` 拉起 stdio Server  
2. **返回值面向模型**：tool result 带命令、退出码、截断后的日志  
3. **落盘可选**：`logs/dev_hub/...`，不依赖人去翻文件  
4. **旧 pc_jump**：B→A→C 在网策下常不可用，不作为本方案依赖  

## 明确不做

- 不以「人每天敲 ssh/scp」为主流程  
- 不以 B 上脚本直连 C，或以自建 HTTPS 网关为主路径  
- 不把 MCP 装在 B 上当执行端（B 到不了 C）  
- 旧 [`pc_jump`](../../pc_jump/) 仅当 B 能连回 A 时可用  

## 相关文档

- [DEPLOY.md](./DEPLOY.md) — 安装依赖、部署 MCP、Cursor 配置与验收  
- [README.md](../README.md) — 使用说明、密码/密钥、配置字段  
