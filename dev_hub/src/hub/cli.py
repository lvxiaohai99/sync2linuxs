"""调试 CLI（日常请用 Cursor MCP）。"""

from __future__ import annotations

import argparse
import json
import sys

from . import service


def _print(data: object) -> int:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    if isinstance(data, dict) and data.get("ok") is False:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="dev_hub 调试 CLI（生产入口是 MCP）")
    parser.add_argument("--config", help="配置文件路径（默认 config/local.json）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("hosts", help="列出 hosts（传输桥）")
    sub.add_parser("list", help="列出 targets（可选配方）")

    p_probe = sub.add_parser("probe", help="探测 host")
    p_probe.add_argument("host_ref")

    p_run_host = sub.add_parser("run-host", help="在 host 上执行命令")
    p_run_host.add_argument("host_ref")
    p_run_host.add_argument("command")

    p_xfer = sub.add_parser("transfer", help="经 A 中转拷贝文件")
    p_xfer.add_argument("from_host")
    p_xfer.add_argument("from_path")
    p_xfer.add_argument("to_host")
    p_xfer.add_argument("to_path")

    p_status = sub.add_parser("status", help="按 target 探测")
    p_status.add_argument("target")

    p_deploy = sub.add_parser("deploy", help="按 target 配方部署")
    p_deploy.add_argument("target")

    p_logs = sub.add_parser("logs", help="按 target 配方采日志")
    p_logs.add_argument("target")
    p_logs.add_argument("--which", default="", help="逗号分隔日志名")
    p_logs.add_argument("--no-save", action="store_true")

    p_run = sub.add_parser("run", help="在 target 对应 C 上执行")
    p_run.add_argument("target")
    p_run.add_argument("command")

    args = parser.parse_args(argv)
    cfg = args.config

    if args.cmd == "hosts":
        return _print(service.list_hosts(cfg))
    if args.cmd == "list":
        return _print(service.list_targets(cfg))
    if args.cmd == "probe":
        return _print(service.probe_host(args.host_ref, cfg))
    if args.cmd == "run-host":
        return _print(service.run_on_host(args.host_ref, args.command, cfg))
    if args.cmd == "transfer":
        return _print(
            service.transfer(args.from_host, args.from_path, args.to_host, args.to_path, cfg)
        )
    if args.cmd == "status":
        return _print(service.status(args.target, cfg))
    if args.cmd == "deploy":
        return _print(service.deploy(args.target, cfg))
    if args.cmd == "logs":
        return _print(
            service.fetch_logs(
                args.target,
                which=args.which or None,
                config_path=cfg,
                save=not args.no_save,
            )
        )
    if args.cmd == "run":
        return _print(service.run_on_c(args.target, args.command, cfg))
    parser.error(f"未知命令: {args.cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
