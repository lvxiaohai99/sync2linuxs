"""部署 / 采日志 / 状态 / 远程执行 —— MCP 与 CLI 共用。"""

from __future__ import annotations

import fnmatch
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_host, get_target, load_config
from .paths import LOG_DIR
from .ssh import SSHError, probe_ssh, run_ssh, transfer_b_to_c


def _defaults(cfg: dict[str, Any]) -> dict[str, Any]:
    return cfg.get("defaults") or {}


def _clip(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    half = max_chars // 2
    return text[:half] + f"\n\n...[truncated {len(text) - max_chars} chars]...\n\n" + text[-half:]


def _err_payload(e: Exception) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": str(e)}
    if isinstance(e, SSHError):
        payload["code"] = e.code
        if e.stdout:
            payload["stdout"] = e.stdout
        if e.stderr:
            payload["stderr"] = e.stderr
    return payload


def list_hosts(config_path: str | None = None) -> dict[str, Any]:
    """列出 hosts（传输桥：模型按 host_ref 调 run_on_host / transfer）。"""
    cfg = load_config(config_path)
    items = []
    for ref, raw in (cfg.get("hosts") or {}).items():
        h = dict(raw)
        items.append(
            {
                "ref": ref,
                "address": f"{h.get('user')}@{h.get('host')}",
                "port": int(h.get("port") or 22),
                "auth": "password" if h.get("password") else ("key" if h.get("identity") else "agent/default"),
                "role": h.get("role") or "",
                "description": h.get("description") or "",
            }
        )
    d = _defaults(cfg)
    return {
        "ok": True,
        "config": cfg.get("_config_path"),
        "mode": d.get("mode") or "bridge",
        "allow_arbitrary_run": bool(d.get("allow_arbitrary_run")),
        "hosts": items,
        "hint": "B/C 不互通时：用 transfer 经本机 A 传文件；用 run_on_host 在 B 或 C 上执行命令。部署/看日志步骤由模型自行决定。",
    }


def list_targets(config_path: str | None = None) -> dict[str, Any]:
    """可选配方：若配置了 targets，可一键 deploy/fetch_logs；多机仍以 hosts 为准。"""
    cfg = load_config(config_path)
    items = []
    for name, raw in (cfg.get("targets") or {}).items():
        host_ref = raw.get("host")
        host = None
        try:
            host = get_host(cfg, host_ref) if host_ref else None
        except KeyError:
            host = None
        items.append(
            {
                "name": name,
                "description": raw.get("description") or "",
                "host_ref": host_ref,
                "address": f"{host.get('user')}@{host.get('host')}" if host else None,
                "has_artifact": bool(raw.get("artifact")),
                "has_deploy_recipe": bool(raw.get("deploy")),
                "log_names": [x.get("name") for x in (raw.get("logs") or []) if isinstance(x, dict)],
            }
        )
    return {
        "ok": True,
        "config": cfg.get("_config_path"),
        "targets": items,
        "hint": "targets 可选。动态部署请用 list_hosts + transfer + run_on_host。",
    }


def probe_host(host_ref: str, config_path: str | None = None) -> dict[str, Any]:
    try:
        cfg = load_config(config_path)
        host = get_host(cfg, host_ref)
        d = _defaults(cfg)
        connect_timeout = int(d.get("connect_timeout_sec") or 12)
        probe = probe_ssh(host, connect_timeout=connect_timeout)
        return {"ok": probe["ok"], "host_ref": host_ref, "ssh": probe}
    except Exception as e:
        return _err_payload(e) | {"host_ref": host_ref}


def status(target: str, config_path: str | None = None) -> dict[str, Any]:
    try:
        cfg = load_config(config_path)
        t = get_target(cfg, target)
        host_c = get_host(cfg, t["host"])
        d = _defaults(cfg)
        connect_timeout = int(d.get("connect_timeout_sec") or 12)
        command_timeout = int(d.get("command_timeout_sec") or 120)

        probe = probe_ssh(host_c, connect_timeout=connect_timeout)
        result: dict[str, Any] = {
            "ok": probe["ok"],
            "target": target,
            "ssh": probe,
        }
        if not probe["ok"]:
            return result

        checks = []
        for cmd in t.get("status_commands") or []:
            try:
                r = run_ssh(
                    host_c,
                    cmd,
                    connect_timeout=connect_timeout,
                    command_timeout=command_timeout,
                )
                checks.append({"command": cmd, "ok": True, "stdout": (r["stdout"] or "").strip()})
            except SSHError as e:
                checks.append(
                    {
                        "command": cmd,
                        "ok": False,
                        "error": str(e),
                        "stdout": e.stdout,
                        "stderr": e.stderr,
                    }
                )
        result["checks"] = checks
        result["ok"] = all(c["ok"] for c in checks) if checks else True
        return result
    except Exception as e:
        return _err_payload(e) | {"target": target}


def deploy(target: str, config_path: str | None = None) -> dict[str, Any]:
    try:
        cfg = load_config(config_path)
        t = get_target(cfg, target)
        d = _defaults(cfg)
        connect_timeout = int(d.get("connect_timeout_sec") or 12)
        command_timeout = int(d.get("command_timeout_sec") or 120)
        max_chars = int(d.get("log_max_chars") or 40000)

        host_c = get_host(cfg, t["host"])
        steps: list[dict[str, Any]] = []

        artifact = t.get("artifact") or {}
        if artifact.get("from_B") and artifact.get("to_C"):
            host_b = get_host(cfg, t.get("build_host") or "B")
            xfer = transfer_b_to_c(
                host_b,
                artifact["from_B"],
                host_c,
                artifact["to_C"],
                connect_timeout=connect_timeout,
                command_timeout=max(command_timeout, 300),
            )
            steps.append({"step": "transfer", **xfer})
        else:
            steps.append(
                {
                    "step": "transfer",
                    "ok": True,
                    "skipped": True,
                    "reason": "未配置 artifact.from_B / artifact.to_C，仅执行 deploy 命令",
                }
            )

        for cmd in t.get("deploy") or []:
            r = run_ssh(
                host_c,
                cmd,
                connect_timeout=connect_timeout,
                command_timeout=command_timeout,
            )
            steps.append(
                {
                    "step": "remote",
                    "ok": True,
                    "command": cmd,
                    "stdout": _clip(r["stdout"] or "", max_chars),
                    "stderr": _clip(r["stderr"] or "", max_chars),
                }
            )

        return {
            "ok": True,
            "target": target,
            "host": f"{host_c.get('user')}@{host_c.get('host')}",
            "steps": steps,
        }
    except Exception as e:
        return _err_payload(e) | {"target": target}


def fetch_logs(
    target: str,
    which: str | None = None,
    config_path: str | None = None,
    *,
    save: bool = True,
) -> dict[str, Any]:
    try:
        cfg = load_config(config_path)
        t = get_target(cfg, target)
        host_c = get_host(cfg, t["host"])
        d = _defaults(cfg)
        connect_timeout = int(d.get("connect_timeout_sec") or 12)
        command_timeout = int(d.get("command_timeout_sec") or 120)
        max_chars = int(d.get("log_max_chars") or 40000)

        specs = list(t.get("logs") or [])
        if which:
            wanted = {x.strip() for x in which.split(",") if x.strip()}
            specs = [s for s in specs if s.get("name") in wanted]
            if not specs:
                return {
                    "ok": False,
                    "target": target,
                    "error": f"未找到日志项: {which}",
                    "available": [s.get("name") for s in (t.get("logs") or [])],
                }

        stamp = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d-%H%M%S")
        out_dir = LOG_DIR / target / stamp
        if save:
            out_dir.mkdir(parents=True, exist_ok=True)

        collected = []
        for spec in specs:
            name = spec.get("name") or "log"
            if spec.get("cmd"):
                cmd = spec["cmd"]
            elif spec.get("path"):
                tail = int(spec.get("tail") or 200)
                # 简单转义路径中的单引号
                path = str(spec["path"]).replace("'", "'\"'\"'")
                cmd = f"tail -n {tail} -- '{path}'"
            else:
                collected.append({"name": name, "ok": False, "error": "logs 项需提供 cmd 或 path"})
                continue

            try:
                r = run_ssh(
                    host_c,
                    cmd,
                    connect_timeout=connect_timeout,
                    command_timeout=command_timeout,
                )
                body = r["stdout"] or ""
                entry = {
                    "name": name,
                    "ok": True,
                    "command": cmd,
                    "content": _clip(body, max_chars),
                }
                if save:
                    fp = out_dir / f"{name}.txt"
                    fp.write_text(body, encoding="utf-8", errors="replace")
                    entry["saved_as"] = str(fp)
                collected.append(entry)
            except SSHError as e:
                collected.append(
                    {
                        "name": name,
                        "ok": False,
                        "command": cmd,
                        "error": str(e),
                        "stdout": e.stdout,
                        "stderr": e.stderr,
                    }
                )

        return {
            "ok": all(x.get("ok") for x in collected) if collected else False,
            "target": target,
            "saved_dir": str(out_dir) if save else None,
            "logs": collected,
        }
    except Exception as e:
        return _err_payload(e) | {"target": target}


def _command_allowed(command: str, patterns: list[str], allow_arbitrary: bool) -> bool:
    if allow_arbitrary:
        return True
    cmd = command.strip()
    for pat in patterns:
        if fnmatch.fnmatch(cmd, pat):
            return True
        if "*" not in pat and "?" not in pat and cmd == pat:
            return True
    return False


def _allow_patterns_for_host(cfg: dict[str, Any], host: dict[str, Any], target: dict[str, Any] | None = None) -> list[str]:
    d = _defaults(cfg)
    patterns: list[str] = []
    patterns.extend(d.get("allow_commands") or [])
    patterns.extend(host.get("allow_commands") or [])
    if target:
        patterns.extend(target.get("allow_commands") or [])
    # 去重保序
    seen: set[str] = set()
    out: list[str] = []
    for p in patterns:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def run_on_host(
    host_ref: str,
    command: str,
    config_path: str | None = None,
) -> dict[str, Any]:
    """在任意已配置主机上执行命令（传输桥主路径；部署/采日志由模型拼命令）。"""
    try:
        cfg = load_config(config_path)
        host = get_host(cfg, host_ref)
        d = _defaults(cfg)
        connect_timeout = int(d.get("connect_timeout_sec") or 12)
        command_timeout = int(d.get("command_timeout_sec") or 120)
        max_chars = int(d.get("log_max_chars") or 40000)
        allow_arbitrary = bool(d.get("allow_arbitrary_run"))

        if not command or not command.strip():
            return {"ok": False, "error": "command 不能为空", "host_ref": host_ref}

        patterns = _allow_patterns_for_host(cfg, host)
        if not _command_allowed(command, patterns, allow_arbitrary):
            return {
                "ok": False,
                "host_ref": host_ref,
                "error": "命令不在白名单内。桥接模式请设 defaults.allow_arbitrary_run=true，或配置 allow_commands。",
                "command": command,
                "allow_commands": patterns,
            }

        if not allow_arbitrary and re.search(r"[;\n`]|\$\(|\$\{", command):
            return {
                "ok": False,
                "host_ref": host_ref,
                "error": "拒绝含 ; ` $() ${} 换行 的命令（allow_arbitrary_run=false 时）",
                "command": command,
            }

        r = run_ssh(
            host,
            command,
            connect_timeout=connect_timeout,
            command_timeout=command_timeout,
        )
        return {
            "ok": True,
            "host_ref": host_ref,
            "command": command,
            "stdout": _clip(r["stdout"] or "", max_chars),
            "stderr": _clip(r["stderr"] or "", max_chars),
            "code": 0,
        }
    except Exception as e:
        return _err_payload(e) | {"host_ref": host_ref, "command": command}


def transfer(
    from_host: str,
    from_path: str,
    to_host: str,
    to_path: str,
    config_path: str | None = None,
) -> dict[str, Any]:
    """经本机 A 中转：from_host → A → to_host（解决 B↔C 不通）。"""
    try:
        cfg = load_config(config_path)
        src = get_host(cfg, from_host)
        dst = get_host(cfg, to_host)
        d = _defaults(cfg)
        connect_timeout = int(d.get("connect_timeout_sec") or 12)
        command_timeout = int(d.get("command_timeout_sec") or 120)
        xfer = transfer_b_to_c(
            src,
            from_path,
            dst,
            to_path,
            connect_timeout=connect_timeout,
            command_timeout=max(command_timeout, 300),
        )
        return {"ok": True, "from_host": from_host, "to_host": to_host, **xfer}
    except Exception as e:
        return _err_payload(e) | {
            "from_host": from_host,
            "from_path": from_path,
            "to_host": to_host,
            "to_path": to_path,
        }


def run_on_c(
    target: str,
    command: str,
    config_path: str | None = None,
) -> dict[str, Any]:
    """兼容旧接口：按 target 找到 C 的 host_ref，再执行。"""
    try:
        cfg = load_config(config_path)
        t = get_target(cfg, target)
        result = run_on_host(t["host"], command, config_path)
        # 若因 host 级白名单失败，再用 target 合并白名单重试一次逻辑已在 run_on_host；
        # target 专属白名单：失败时用合并 patterns 再判一次
        if result.get("ok") is False and "白名单" in str(result.get("error") or ""):
            host = get_host(cfg, t["host"])
            d = _defaults(cfg)
            allow_arbitrary = bool(d.get("allow_arbitrary_run"))
            patterns = _allow_patterns_for_host(cfg, host, t)
            if _command_allowed(command, patterns, allow_arbitrary):
                connect_timeout = int(d.get("connect_timeout_sec") or 12)
                command_timeout = int(d.get("command_timeout_sec") or 120)
                max_chars = int(d.get("log_max_chars") or 40000)
                r = run_ssh(
                    host,
                    command,
                    connect_timeout=connect_timeout,
                    command_timeout=command_timeout,
                )
                result = {
                    "ok": True,
                    "host_ref": t["host"],
                    "command": command,
                    "stdout": _clip(r["stdout"] or "", max_chars),
                    "stderr": _clip(r["stderr"] or "", max_chars),
                    "code": 0,
                }
        result["target"] = target
        return result
    except Exception as e:
        return _err_payload(e) | {"target": target, "command": command}
