#!/usr/bin/env python3
"""Cursor MCP 入口（薄启动器）。勿在此写业务逻辑。"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from hub.mcp_app import main  # noqa: E402

if __name__ == "__main__":
    main()
