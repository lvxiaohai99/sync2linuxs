"""MCP Server：本机 A 上的传输桥（SSH/SFTP），供模型动态部署与采日志。"""

from __future__ import annotations

import json
import sys

from mcp.server.mcpserver import MCPServer

from . import audit, service

mcp = MCPServer(
    "dev-hub",
    instructions=(
        "你在本机 PC(A) 上通过 MCP 访问开发机 B 与测试机 C。"
        "B 与 C 网络不通：文件必须用 transfer(from_host, from_path, to_host, to_path) 经 A 中转；"
        "命令用 run_on_host(host_ref, command)。"
        "推荐流程：list_hosts → probe_host → transfer 推产物 → run_on_host 执行部署/重启 → "
        "run_on_host 查看日志（如 journalctl/dmesg/tail）。"
        "部署步骤与日志命令由你根据项目自行决定；hosts 只提供连接，不必依赖 targets 配方。"
        "targets/deploy/fetch_logs 仅为可选快捷配方，可忽略。"
    ),
)


def _dump(result: object) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


def _logged(tool: str, args: dict, fn):
    return audit.call_logged(tool, args, fn)


# ----- 传输桥（主路径）-----


@mcp.tool()
def list_hosts() -> str:
    """列出可连接的主机（B/C 等）。动态部署时先调这个。"""
    return _logged("list_hosts", {}, lambda: _dump(service.list_hosts()))


@mcp.tool()
def probe_host(host_ref: str) -> str:
    """探测某个 host 的 SSH 是否通。

    Args:
        host_ref: 配置 hosts 里的名字，如 B、C_RK3588
    """
    return _logged("probe_host", {"host_ref": host_ref}, lambda: _dump(service.probe_host(host_ref)))


@mcp.tool()
def run_on_host(host_ref: str, command: str) -> str:
    """在指定主机上执行一条 shell 命令并返回输出。用于编译、部署、查日志、诊断。

    Args:
        host_ref: 配置 hosts 里的名字，如 B、C_RK3588
        command: 要执行的命令（桥接模式下由模型自行编写）
    """
    return _logged(
        "run_on_host",
        {"host_ref": host_ref, "command": command},
        lambda: _dump(service.run_on_host(host_ref, command)),
    )


@mcp.tool()
def transfer(from_host: str, from_path: str, to_host: str, to_path: str) -> str:
    """经本机 A 中转拷贝文件：from_host:from_path → to_host:to_path（解决 B↔C 不通）。

    Args:
        from_host: 源主机 ref，如 B
        from_path: 源路径，如 ~/sync/out/app.bin
        to_host: 目标主机 ref，如 C_RK3588
        to_path: 目标路径，如 /tmp/app.bin
    """
    args = {
        "from_host": from_host,
        "from_path": from_path,
        "to_host": to_host,
        "to_path": to_path,
    }
    return _logged(
        "transfer",
        args,
        lambda: _dump(service.transfer(from_host, from_path, to_host, to_path)),
    )


# ----- 可选配方（配置了 targets 时可用）-----


@mcp.tool()
def list_targets() -> str:
    """列出可选的 target 快捷配方（可为空；多机请用 list_hosts）。"""
    return _logged("list_targets", {}, lambda: _dump(service.list_targets()))


@mcp.tool()
def status(target: str) -> str:
    """按 target 配方做连通与 status_commands 检查。

    Args:
        target: targets 名，如 rk3588
    """
    return _logged("status", {"target": target}, lambda: _dump(service.status(target)))


@mcp.tool()
def deploy(target: str) -> str:
    """按 target 里写死的 artifact/deploy 执行（可选快捷方式）。动态部署请用 transfer + run_on_host。

    Args:
        target: targets 名
    """
    return _logged("deploy", {"target": target}, lambda: _dump(service.deploy(target)))


@mcp.tool()
def fetch_logs(target: str, which: str = "") -> str:
    """按 target 里写死的 logs 采集（可选）。动态查日志请用 run_on_host。

    Args:
        target: targets 名
        which: 可选日志名，逗号分隔
    """
    return _logged(
        "fetch_logs",
        {"target": target, "which": which},
        lambda: _dump(service.fetch_logs(target, which=which or None)),
    )


@mcp.tool()
def run_on_c(target: str, command: str) -> str:
    """兼容旧接口：在 target 对应的 C 上执行命令。新代码请用 run_on_host。

    Args:
        target: targets 名
        command: 远程命令
    """
    return _logged(
        "run_on_c",
        {"target": target, "command": command},
        lambda: _dump(service.run_on_c(target, command)),
    )


def main() -> None:
    print("dev-hub MCP server starting (stdio)", file=sys.stderr)
    print(f"audit log dir: {audit.MCP_LOG_DIR}", file=sys.stderr)
    mcp.run()


if __name__ == "__main__":
    main()
