"""加载与解析配置（config/local.json）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .paths import DEFAULT_CONFIG_CANDIDATES


def expand_path(path: str) -> str:
    return os.path.expandvars(os.path.expanduser(path))


def resolve_config_path(explicit: str | None = None) -> Path:
    if explicit:
        p = Path(expand_path(explicit))
        if not p.is_file():
            raise FileNotFoundError(f"配置文件不存在: {p}")
        return p
    env = os.environ.get("DEV_HUB_CONFIG")
    if env:
        p = Path(expand_path(env))
        if not p.is_file():
            raise FileNotFoundError(f"DEV_HUB_CONFIG 指向的文件不存在: {p}")
        return p
    for candidate in DEFAULT_CONFIG_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "未找到配置。请复制 config/example.json 为 config/local.json，或设置 DEV_HUB_CONFIG"
    )


def load_config(path: str | None = None) -> dict[str, Any]:
    cfg_path = resolve_config_path(path)
    with cfg_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("配置根节点必须是 JSON 对象")
    data.setdefault("hosts", {})
    data.setdefault("targets", {})
    data.setdefault(
        "defaults",
        {
            "connect_timeout_sec": 12,
            "command_timeout_sec": 120,
            "log_max_chars": 40000,
            "allow_arbitrary_run": False,
        },
    )
    data["_config_path"] = str(cfg_path)
    return data


def get_host(cfg: dict[str, Any], host_ref: str) -> dict[str, Any]:
    hosts = cfg.get("hosts") or {}
    if host_ref not in hosts:
        raise KeyError(f"hosts 中不存在: {host_ref}（已知: {', '.join(hosts) or '无'}）")
    h = dict(hosts[host_ref])
    h["ref"] = host_ref
    h.setdefault("port", 22)
    ident = (h.get("identity") or "").strip()
    h["identity"] = expand_path(ident) if ident else ""
    return h


def get_target(cfg: dict[str, Any], name: str) -> dict[str, Any]:
    targets = cfg.get("targets") or {}
    if name not in targets:
        raise KeyError(f"targets 中不存在: {name}（已知: {', '.join(targets) or '无'}）")
    t = dict(targets[name])
    t["name"] = name
    t.setdefault("build_host", "B")
    t.setdefault("deploy", [])
    t.setdefault("logs", [])
    t.setdefault("allow_commands", [])
    t.setdefault("status_commands", ["uname -a", "uptime"])
    return t
