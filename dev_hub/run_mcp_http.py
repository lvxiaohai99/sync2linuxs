#!/usr/bin/env python3
"""本机 HTTP MCP（给 Remote-SSH 到 B 的 Cursor 用）。

Cursor 官方限制：Remote-SSH 时 stdio MCP 会在远端启动，碰不到本机网卡上的 C。
做法：在本机 A 起 HTTP MCP，再 SSH 反向隧道挂到 B，远端 Cursor 用 url 连回来。

默认: http://127.0.0.1:8765/mcp
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from hub.mcp_app import mcp  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="dev-hub MCP over streamable-http")
    parser.add_argument("--host", default=os.environ.get("DEV_HUB_HTTP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("DEV_HUB_HTTP_PORT", "8765")))
    args = parser.parse_args()
    print(
        f"dev-hub MCP HTTP on http://{args.host}:{args.port}/mcp "
        f"(Remote-SSH: reverse-tunnel this port to B)",
        file=sys.stderr,
    )
    mcp.run(transport="streamable-http", host=args.host, port=args.port, streamable_http_path="/mcp")


if __name__ == "__main__":
    main()
