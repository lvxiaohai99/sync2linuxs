"""支持: python -m hub mcp | python -m hub <cli子命令...>"""

from __future__ import annotations

import sys


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(
            "用法:\n"
            "  python -m hub mcp\n"
            "  python -m hub list|status|deploy|logs|run ...\n"
            "推荐入口: 仓库内 run_mcp.py / run_cli.py",
            file=sys.stderr,
        )
        return 0
    if argv[0] == "mcp":
        from .mcp_app import main as mcp_main

        mcp_main()
        return 0
    from .cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
