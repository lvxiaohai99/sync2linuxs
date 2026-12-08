"""MCP / CLI 调用审计日志（方便排查与优化）。"""

from __future__ import annotations

import json
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .paths import LOG_DIR

MCP_LOG_DIR = LOG_DIR / "mcp"
_SENSITIVE_KEYS = {"password", "passwd", "secret", "token"}


def _today_log() -> Path:
    MCP_LOG_DIR.mkdir(parents=True, exist_ok=True)
    day = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d")
    return MCP_LOG_DIR / f"calls-{day}.log"


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                out[k] = "***"
            else:
                out[k] = _redact(v)
        return out
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    if isinstance(obj, str) and len(obj) > 2000:
        return obj[:2000] + f"...[+{len(obj) - 2000} chars]"
    return obj


def _preview_result(text: str, limit: int = 800) -> str:
    t = text if isinstance(text, str) else str(text)
    if len(t) <= limit:
        return t
    return t[:limit] + f"...[+{len(t) - limit} chars]"


def write_event(event: dict[str, Any]) -> Path:
    path = _today_log()
    event = dict(event)
    event.setdefault("ts", datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"))
    line = json.dumps(_redact(event), ensure_ascii=False)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    return path


def call_logged(tool: str, args: dict[str, Any], fn: Callable[[], str]) -> str:
    """执行工具并写一行 JSON 日志。"""
    t0 = time.perf_counter()
    try:
        result = fn()
        ok = True
        error = None
        try:
            parsed = json.loads(result)
            if isinstance(parsed, dict) and "ok" in parsed:
                ok = bool(parsed.get("ok"))
                if not ok:
                    error = str(parsed.get("error") or parsed.get("stderr") or "")[:500]
        except Exception:
            pass
        write_event(
            {
                "tool": tool,
                "args": args,
                "ok": ok,
                "ms": int((time.perf_counter() - t0) * 1000),
                "error": error,
                "result_preview": _preview_result(result),
            }
        )
        return result
    except Exception as e:
        write_event(
            {
                "tool": tool,
                "args": args,
                "ok": False,
                "ms": int((time.perf_counter() - t0) * 1000),
                "error": str(e),
                "trace": traceback.format_exc()[-1500:],
            }
        )
        raise
