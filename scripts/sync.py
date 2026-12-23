#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨平台双向同步核心（Windows / macOS / Linux）。

用法:
  python sync.py              # 日常双向同步
  python sync.py --force      # 允许大批量删除（绕过 max-delete）
  python sync.py --resync     # 强制 --resync
  python sync.py --dry-run    # 只探测连通性并打印将执行的命令
  python sync.py --path git_code/bsp_repo/rootfs-emmc --conflict a-wins
                              # 只同步指定子目录；冲突时以 A 为准
  python sync.py --path ops --path x509 --conflict a-wins
                              # 依次同步多个子目录（也可用 --path ops,x509）
  python sync.py --path git_code --mirror a-to-b
                              # 强制单向：整个目录以 A 为准覆盖到 B（B 多出来的会被删）
  python sync.py --path git_code --mirror a-to-b --force --no-exclude
                              # 同上，且忽略 .syncignore，完整镜像
  python sync.py --path git_code --transfer copy-a-to-b --delete-extra --force
                              # 复制 A→B，并删除 B 上源端没有的多余文件

配置全部来自项目根目录 config.json（可参考 config.example.json）。
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


def _is_frozen() -> bool:
    """是否运行在 PyInstaller 打包出来的 exe 里。"""
    return bool(getattr(sys, "frozen", False))


def _resolve_project_root() -> Path:
    """
    项目根目录（放 config.json / logs / bin / .syncignore 的地方）。
    - 源码运行：脚本在 scripts/，根目录是上一级
    - exe 运行：根目录就是 exe 所在目录（不能用 __file__，它指向临时解压目录）
    """
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _resolve_example_config() -> Path:
    """config.example.json：优先用根目录旁边的；exe 里另外内置了一份兜底。"""
    beside = PROJECT_ROOT / "config.example.json"
    if beside.exists() or not _is_frozen():
        return beside
    bundled = Path(getattr(sys, "_MEIPASS", "")) / "config.example.json"
    return bundled if bundled.exists() else beside


def _hide_child_console_windows() -> None:
    """
    无控制台的 exe（双击打开的图形界面）每次调用 rclone / ssh 都会闪出黑窗口。
    给所有子进程默认加 CREATE_NO_WINDOW，只在 Windows 的 exe 里生效。
    """
    if not (sys.platform == "win32" and _is_frozen()):
        return
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    original_init = subprocess.Popen.__init__

    def patched_init(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | no_window
        original_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = patched_init  # type: ignore[assignment]


PROJECT_ROOT = _resolve_project_root()
CONFIG_PATH = PROJECT_ROOT / "config.json"
EXAMPLE_CONFIG_PATH = _resolve_example_config()
_hide_child_console_windows()


def expand_path(p: str) -> Path:
    """展开 ~ 与环境变量，返回绝对路径。"""
    return Path(os.path.expandvars(os.path.expanduser(p))).resolve()


def load_config() -> Dict[str, Any]:
    path = CONFIG_PATH if CONFIG_PATH.exists() else EXAMPLE_CONFIG_PATH
    if not path.exists():
        print(f"[ERROR] 找不到配置文件: {CONFIG_PATH} 或 {EXAMPLE_CONFIG_PATH}", file=sys.stderr)
        print("请复制 config.example.json 为 config.json 并按本机修改。", file=sys.stderr)
        sys.exit(2)
    with path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    if path == EXAMPLE_CONFIG_PATH:
        print(f"[WARN] 未找到 config.json，临时使用 {path.name}；建议复制后改成本机配置。")
    return cfg


def save_config(cfg: Dict[str, Any], path: Optional[Path] = None) -> Path:
    """把配置写回 config.json（GUI / 脚本共用）。"""
    dest = path or CONFIG_PATH
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    dest.write_text(text, encoding="utf-8")
    return dest


def detect_os() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


# 与官方发布页对应的默认版本；可在 config.json → rclone.version 覆盖
DEFAULT_RCLONE_VERSION = "v1.75.1"


def _rclone_download_spec() -> tuple:
    """返回 (归档内相对路径片段, 下载文件名, 本机落盘文件名)。"""
    import platform

    os_name = detect_os()
    machine = platform.machine().lower()
    # amd64 / arm64
    if machine in ("x86_64", "amd64"):
        arch = "amd64"
    elif machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif machine in ("i386", "i686", "x86"):
        arch = "386"
    else:
        arch = "amd64"

    if os_name == "windows":
        folder = f"rclone-{{ver}}-windows-{arch}"
        archive = f"{folder}.zip"
        inner = f"{folder}/rclone.exe"
        dest_name = "rclone.exe"
    elif os_name == "macos":
        folder = f"rclone-{{ver}}-osx-{arch}"
        archive = f"{folder}.zip"
        inner = f"{folder}/rclone"
        dest_name = "rclone"
    else:
        folder = f"rclone-{{ver}}-linux-{arch}"
        archive = f"{folder}.zip"
        inner = f"{folder}/rclone"
        dest_name = "rclone"
    return archive, inner, dest_name


def download_rclone(bin_dir: Path, version: str) -> Path:
    """按当前操作系统下载官方 rclone 到 bin/（不进 Git，本机按需下载）。"""
    import shutil
    import tempfile
    import urllib.request
    import zipfile

    ver = version if str(version).startswith("v") else f"v{version}"
    archive_tpl, inner_tpl, dest_name = _rclone_download_spec()
    archive_name = archive_tpl.replace("{ver}", ver)
    inner = inner_tpl.replace("{ver}", ver)
    url = f"https://downloads.rclone.org/{ver}/{archive_name}"

    bin_dir.mkdir(parents=True, exist_ok=True)
    dest = bin_dir / dest_name
    print(f"[INFO] 未找到 rclone，正在按本机系统 ({detect_os()}) 下载:")
    print(f"       {url}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        zip_path = tmp_path / archive_name
        try:
            urllib.request.urlretrieve(url, zip_path)
        except Exception as exc:
            raise RuntimeError(f"下载 rclone 失败: {exc}\n请检查网络，或手动安装（见 bin/README.md）") from exc

        with zipfile.ZipFile(zip_path, "r") as zf:
            names = [m.replace("\\", "/") for m in zf.namelist()]
            members = [m for m in names if m.endswith("/rclone.exe") or m.endswith("/rclone") or m in ("rclone.exe", "rclone")]
            if not members:
                raise RuntimeError(f"压缩包中未找到 rclone 可执行文件: {archive_name}")
            member = inner if inner in names else members[0]
            # ZipFile 需要原始名字
            raw_names = {n.replace("\\", "/"): n for n in zf.namelist()}
            raw = raw_names.get(member, member)
            zf.extract(raw, tmp_path)
            extracted = tmp_path / raw
            shutil.copy2(extracted, dest)

    if detect_os() != "windows":
        dest.chmod(dest.stat().st_mode | 0o111)

    proc = subprocess.run([str(dest), "version"], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"下载的 rclone 无法运行: {proc.stderr or proc.stdout}")
    print(f"[INFO] rclone 已安装到: {dest}")
    first = (proc.stdout or "").splitlines()
    if first:
        print(f"[INFO] {first[0]}")
    return dest


def find_rclone(cfg: Dict[str, Any], auto_download: bool = True) -> Path:
    """按操作系统与配置查找 rclone；找不到时可自动下载到 bin/。"""
    custom = (cfg.get("rclone") or {}).get("bin") or ""
    if custom:
        p = expand_path(custom)
        if p.exists():
            return p
        print(f"[WARN] config.json 指定的 rclone.bin 不存在: {p}")

    bin_dir = PROJECT_ROOT / "bin"
    candidates = []
    if detect_os() == "windows":
        candidates += [bin_dir / "rclone.exe", bin_dir / "rclone"]
    else:
        candidates += [bin_dir / "rclone", bin_dir / "rclone.exe"]

    for c in candidates:
        if c.exists():
            return c

    # exe 里内置的 rclone（打包时 --add-binary 放进去的，运行时解压在临时目录）
    if _is_frozen():
        bundled_dir = Path(getattr(sys, "_MEIPASS", "")) / "bin"
        for name in ("rclone.exe", "rclone"):
            b = bundled_dir / name
            if b.exists():
                return b

    from shutil import which

    w = which("rclone")
    if w:
        return Path(w)

    if auto_download:
        ver = (cfg.get("rclone") or {}).get("version") or DEFAULT_RCLONE_VERSION
        try:
            return download_rclone(bin_dir, ver)
        except Exception as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            sys.exit(2)

    print("[ERROR] 找不到 rclone。请放到 bin/、写入 PATH，或安装后重试。", file=sys.stderr)
    sys.exit(2)


def bisync_state_dir() -> Path:
    """rclone bisync 状态目录（随 OS 变化）。"""
    env = os.environ
    if detect_os() == "windows":
        base = Path(env.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "rclone" / "bisync"
    # macOS / Linux：与 rclone 默认 cache 一致
    xdg = env.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "rclone" / "bisync"
    if detect_os() == "macos":
        return Path.home() / "Library" / "Caches" / "rclone" / "bisync"
    return Path.home() / ".cache" / "rclone" / "bisync"


def tcp_open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def pick_reachable_host(
    label: str, hosts: List[str], port: int, timeout: float, log
) -> Optional[str]:
    for ip in hosts:
        if tcp_open(ip, port, timeout):
            log(f"服务器{label} 可达: {ip}")
            return ip
        log(f"服务器{label} 地址 {ip} 不可达，尝试下一个...", "WARN")
    return None


def conflict_args(mode: str) -> List[str]:
    """日常 bisync 冲突策略（--conflict-resolve）。"""
    mapping = {
        "keep-both": ["--conflict-resolve", "none", "--conflict-loser", "num", "--conflict-suffix", ".conflict"],
        "newer": ["--conflict-resolve", "newer"],
        "a-wins": ["--conflict-resolve", "path1"],
        "b-wins": ["--conflict-resolve", "path2"],
    }
    if mode not in mapping:
        raise ValueError(f"未知 conflict_mode: {mode}（可选: {', '.join(mapping)}）")
    return mapping[mode]


def resync_mode_args(mode: str) -> List[str]:
    """--resync 时的偏好端。注意：rclone 的 --resync 默认等价于 --resync-mode path1（始终偏 A），
    与 --conflict-resolve 无关；若不显式传入，配置成 b-wins 也会在 -Path/--resync 时被 A 覆盖。"""
    mapping = {
        "keep-both": "path1",
        "newer": "newer",
        "a-wins": "path1",
        "b-wins": "path2",
    }
    if mode not in mapping:
        raise ValueError(f"未知 conflict_mode: {mode}（可选: {', '.join(mapping)}）")
    return ["--resync-mode", mapping[mode]]


def load_excludes(syncignore: Path, log) -> List[str]:
    if not syncignore.exists():
        log(f"未找到排除规则文件: {syncignore}", "WARN")
        return []
    args: List[str] = []
    count = 0
    for raw in syncignore.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # 去掉行内注释
        if " #" in line:
            line = line.split(" #", 1)[0].rstrip()
        if not line:
            continue
        args += ["--exclude", line]
        count += 1
    log(f"读取排除规则: {syncignore}")
    log(f"已加载 {count} 条排除规则")
    return args


class FileLock:
    """跨平台简易互斥锁（同机只跑一个同步实例）。"""

    def __init__(self, path: Path):
        self.path = path
        self.fp = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fp = open(self.path, "a+b")
        try:
            if detect_os() == "windows":
                import msvcrt

                self.fp.seek(0)
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fp.seek(0)
            self.fp.truncate()
            self.fp.write(str(os.getpid()).encode("ascii"))
            self.fp.flush()
            return True
        except OSError:
            self.fp.close()
            self.fp = None
            return False

    def release(self) -> None:
        if not self.fp:
            return
        try:
            if detect_os() == "windows":
                import msvcrt

                self.fp.seek(0)
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fp.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.fp.close()
        self.fp = None


def clear_stale_rclone_locks(state_dir: Path, log) -> None:
    if not state_dir.exists():
        return
    for lock_path in state_dir.glob("*.lck"):
        try:
            info = json.loads(lock_path.read_text(encoding="utf-8"))
            pid = int(info.get("PID") or info.get("pid") or 0)
            alive = False
            if pid > 0:
                try:
                    os.kill(pid, 0)
                    alive = True
                except OSError:
                    alive = False
                # Windows: os.kill(pid,0) 可能对已退出进程行为不同，再用 tasklist 粗查
                if detect_os() == "windows" and not alive:
                    pass
            if alive:
                log(f"检测到其他 bisync 仍在运行 (PID {pid})，本次跳过", "WARN")
                sys.exit(0)
            lock_path.unlink(missing_ok=True)
            log(f"已清除僵死锁文件（原 PID {pid} 已退出）: {lock_path}", "WARN")
        except Exception:
            try:
                lock_path.unlink(missing_ok=True)
                log(f"已清除无法解析的锁文件: {lock_path}", "WARN")
            except OSError:
                pass


def make_logger(log_file: Path, callback=None):
    log_file.parent.mkdir(parents=True, exist_ok=True)

    def log(msg: str, level: str = "INFO") -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level:<5}] {msg}"
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(line)
        if callback:
            try:
                callback(line, level)
            except Exception:
                pass

    return log


# GUI / CLI 可读的最近一次失败指引（diagnose_failure 写入）
LAST_FAILURE_HINT: Optional[Dict[str, Any]] = None


def get_last_failure_hint() -> Optional[Dict[str, Any]]:
    return LAST_FAILURE_HINT


def _set_failure_hint(title: str, reason: str, actions: List[str], kind: str = "") -> Dict[str, Any]:
    global LAST_FAILURE_HINT
    msg_lines = [reason, "", "请按下面操作："]
    for i, a in enumerate(actions, 1):
        msg_lines.append(f"  {i}. {a}")
    hint = {
        "kind": kind,
        "title": title,
        "reason": reason,
        "actions": actions,
        "message": "\n".join(msg_lines),
    }
    LAST_FAILURE_HINT = hint
    return hint


def diagnose_failure(
    log_file: Path,
    code: int,
    max_delete: int,
    project_root: Path,
    log,
    path: Optional[str] = None,
    mirror: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """根据 rclone ERROR/NOTICE 给出人话原因 + 可执行操作；返回 hint 供 GUI 弹窗。"""
    global LAST_FAILURE_HINT
    LAST_FAILURE_HINT = None

    err_lines: List[str] = []
    if log_file.exists():
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        # rclone 日志是 "ERROR :" / "NOTICE :"（冒号前有空格）；旧版也可能无空格
        err_lines = [
            ln
            for ln in lines[-200:]
            if " ERROR:" in ln or " ERROR :" in ln or " NOTICE:" in ln or " NOTICE :" in ln
        ]
    err_text = "\n".join(err_lines)
    os_name = detect_os()
    sub = (path or "").strip().strip("/")
    path_disp = sub or "(整仓)"
    mirror_mode = ""
    try:
        mirror_mode = normalize_mirror(mirror) if mirror else ""
    except ValueError:
        mirror_mode = (mirror or "").strip().lower()

    def _mirror_cmds() -> Tuple[str, str]:
        """返回 (powershell/gui 说明用命令, unix 命令)。"""
        m = mirror_mode or "a-to-b"
        if os_name == "windows":
            if sub:
                cli = (
                    f'.\\scripts\\windows\\sync.ps1 -Path {sub} -Mirror {m} -ForceLargeDelete'
                )
                py = f'python scripts\\sync.py --path {sub} --mirror {m} --force'
            else:
                cli = f'.\\scripts\\windows\\sync.ps1 -Mirror {m} -ForceLargeDelete'
                py = f'python scripts\\sync.py --mirror {m} --force'
        else:
            sh = "macos" if os_name == "macos" else "linux"
            if sub:
                cli = f'./scripts/{sh}/sync.sh --path {sub} --mirror {m} --force'
                py = f'python scripts/sync.py --path {sub} --mirror {m} --force'
            else:
                cli = f'./scripts/{sh}/sync.sh --mirror {m} --force'
                py = f'python scripts/sync.py --mirror {m} --force'
        return cli, py

    def _emit(hint: Dict[str, Any]) -> Dict[str, Any]:
        log(hint["reason"], "WARN")
        print("")
        print("=" * 60)
        print(f"  {hint['title']}")
        print("=" * 60)
        print(hint["reason"])
        print("")
        print("请按下面操作：")
        for i, a in enumerate(hint["actions"], 1):
            print(f"  {i}. {a}")
        print("=" * 60)
        for a in hint["actions"]:
            log(f"操作建议: {a}", "WARN")
        return hint

    if "too many deletes" in err_text or "max-delete threshold reached" in err_text:
        if "max-delete threshold reached" in err_text or mirror_mode:
            # rclone sync 单向：--max-delete 是文件个数
            cli, py = _mirror_cmds()
            gui_tip = (
                f'GUI：范围确认 path={path_disp}，选「镜像 {mirror_mode or "a-to-b"}」，'
                f'勾选「Force 大批量删除」，再点执行'
            )
            hint = _set_failure_hint(
                "单向覆盖删除保护触发",
                f"镜像 {path_disp} 时，目标端需要删除的文件超过上限"
                f"（当前最多删 {max(int(max_delete), 25)} 个），已安全中止。",
                [
                    gui_tip,
                    f"命令行：{cli}",
                    f"或：{py}",
                ],
                kind="max_delete_mirror",
            )
            return _emit(hint)

        if os_name == "windows":
            force_cmd = (
                f'powershell -ExecutionPolicy Bypass -File '
                f'"{project_root / "scripts" / "windows" / "sync-force.ps1"}"'
            )
            if sub:
                force_cmd += f' -Path {sub}'
        elif os_name == "macos":
            force_cmd = f'"{project_root / "scripts" / "macos" / "sync-force.sh"}"'
            if sub:
                force_cmd += f" --path {sub}"
        else:
            force_cmd = f'"{project_root / "scripts" / "linux" / "sync-force.sh"}"'
            if sub:
                force_cmd += f" --path {sub}"
        hint = _set_failure_hint(
            "双向同步删除保护触发",
            f"范围 {path_disp} 触发 --max-delete {max_delete}% 保护，两端未按本次计划大删。",
            [
                "若确认另一端也要跟上大批量删除：",
                f"执行：{force_cmd}",
                "或 GUI 勾选 Force 后重试（双向同步）",
            ],
            kind="max_delete_bisync",
        )
        return _emit(hint)

    if "prior lock file found" in err_text:
        hint = _set_failure_hint(
            "同步锁冲突",
            "检测到 rclone bisync 锁文件，可能另有同步在跑，或上次异常退出留下僵死锁。",
            [
                "确认没有其他 sync/GUI 正在同步",
                "再点一次「执行」或重新运行同步（脚本会尝试清僵死锁）",
                f"仍不行可删锁目录后重试（见日志 state 目录）",
            ],
            kind="lock",
        )
        return _emit(hint)

    if "is a file not a directory" in err_text or "partial file rename" in err_text:
        hint = _set_failure_hint(
            "路径类型冲突",
            f"退出码 {code}：一端是文件、另一端是目录，或 *.partial 重命名失败（范围 {path_disp}）。",
            [
                "到两边服务器检查该路径是文件还是目录，先手工对齐类型",
                "清理残留的 *.partial 文件后再同步",
                "必要时对该路径做一次镜像覆盖（确认后勾 Force）",
            ],
            kind="path_conflict",
        )
        return _emit(hint)

    if any(
        x in err_text
        for x in ("connection lost", "i/o timeout", "couldn't connect SSH", "Dial failed", "wsarecv")
    ):
        hint = _set_failure_hint(
            "网络/SSH 中断",
            f"退出码 {code}：SSH/SFTP 断线或超时（范围 {path_disp}）。",
            [
                "GUI 点「连接/刷新」确认 A/B 可达",
                "检查 config.json 里 hosts 多 IP、VPN/内网是否通",
                "网络稳定后对同一 path 再执行一次即可",
            ],
            kind="network",
        )
        return _emit(hint)

    if code in (2, 7):
        hint = _set_failure_hint(
            f"rclone 退出码 {code}",
            f"同步中止（范围 {path_disp}），通常未完成破坏性删除。详见 logs/。",
            [
                "查看下方日志或 logs/bisync-*.log 中的 ERROR 行",
                "若是删除保护，勾选 Force 后重试镜像",
                "若是网络问题，连通后再重试",
            ],
            kind="rclone_abort",
        )
        return _emit(hint)

    hint = _set_failure_hint(
        f"同步失败（退出码 {code}）",
        f"范围 {path_disp} 同步失败，未能自动归类原因。",
        [
            "打开 logs/bisync-*.log 查看末尾 ERROR",
            "把 ERROR 关键信息对照网络/权限/磁盘空间排查后重试",
        ],
        kind="unknown",
    )
    return _emit(hint)


def build_remote_path(remote: str, host: str, sync_dir: str) -> str:
    # rclone 连接串：覆盖 conf 里的 host（认证信息写在 rclone.conf）
    return f"{remote},host={host}:{sync_dir}"


def normalize_subpath(subpath: Optional[str]) -> str:
    """把用户输入的子目录规范成相对路径（去掉首尾 /、反斜杠转正斜杠）。"""
    if not subpath:
        return ""
    p = str(subpath).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.strip("/")
    if not p or p in (".", "..") or ".." in p.split("/"):
        raise ValueError(f"非法 --path: {subpath!r}（请写 sync 下的相对目录，例如 git_code/bsp_repo）")
    return p


def parse_path_list(raw: Optional[List[str]]) -> List[Optional[str]]:
    """展开 --path（可重复、可逗号/分号分隔）；未指定时返回 [None] 表示整仓一次。"""
    if not raw:
        return [None]
    parts: List[str] = []
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        for piece in text.replace(";", ",").split(","):
            p = piece.strip().replace("\\", "/").strip("/")
            if p:
                parts.append(p)
    seen: set[str] = set()
    out: List[Optional[str]] = []
    for p in parts:
        key = p.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out if out else [None]


def join_sync_path(sync_dir: str, subpath: str = "") -> str:
    """拼远端同步根：sync 或 sync/子目录。"""
    base = (sync_dir or "sync").strip().strip("/")
    sub = normalize_subpath(subpath)
    return f"{base}/{sub}" if sub else base


def rclone_config_path() -> Path:
    if detect_os() == "windows":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "rclone" / "rclone.conf"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "rclone" / "rclone.conf"
    return Path.home() / ".config" / "rclone" / "rclone.conf"


def obscure_password(rclone: Path, plain: str) -> str:
    """把明文密码转成 rclone.conf 可用的 pass= 密文。"""
    proc = subprocess.run(
        [str(rclone), "obscure", plain],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"rclone obscure 失败: {proc.stderr or proc.stdout}")
    return (proc.stdout or "").strip()


def resolve_server_auth(server: Dict[str, Any], rclone: Path) -> Dict[str, str]:
    """
    解析认证方式，返回写入 rclone.conf 的字段。
    规则：有 key_file 且文件存在 → 用密钥；否则用 password。
    （兼容旧字段 pass_obscured：已加密的 rclone 密码，一般不必填）
    """
    label = server.get("label") or server.get("remote") or "?"
    key = (server.get("key_file") or "").strip()
    password = (server.get("password") or "").strip()
    pass_obs = (server.get("pass_obscured") or "").strip()  # 可选高级项

    if key:
        kp = expand_path(key)
        if kp.exists():
            return {"key_file": kp.as_posix()}
        # 写了路径但文件不在：若同时有密码则回退密码，否则报错
        if password or pass_obs:
            pass  # fall through to password
        else:
            raise FileNotFoundError(
                f"服务器{label} 的 key_file 不存在: {kp}\n"
                f"请放好密钥，或把 key_file 改成 \"\" 并填写 password。"
            )

    if password:
        return {"pass": obscure_password(rclone, password)}
    if pass_obs:
        return {"pass": pass_obs}

    raise ValueError(
        f"服务器{label} 未配置认证：请设置 key_file（优先）或 password。"
    )


def write_rclone_config(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    rclone: Path,
    log,
) -> Path:
    """根据 config.json 生成/覆盖 rclone SFTP remote（支持密钥或密码）。"""
    conf_path = rclone_config_path()
    conf_path.parent.mkdir(parents=True, exist_ok=True)

    servers = cfg["servers"]
    blocks = []
    for key, host in (("A", host_a), ("B", host_b)):
        srv = servers[key]
        auth = resolve_server_auth(srv, rclone)
        lines = [
            f"[{srv['remote']}]",
            "type = sftp",
            f"host = {host}",
            f"user = {srv['user']}",
            f"port = {int(srv.get('port') or 22)}",
        ]
        if "key_file" in auth:
            lines.append(f"key_file = {auth['key_file']}")
            log(f"服务器{srv.get('label') or key} 认证方式: SSH 私钥")
        else:
            lines.append(f"pass = {auth['pass']}")
            log(f"服务器{srv.get('label') or key} 认证方式: 密码（已写入 rclone 密文）", "WARN")
        lines += [
            "shell_type = unix",
            "md5sum_command = md5sum",
            "sha1sum_command = sha1sum",
            # 默认 SFTP 会「跟随」符号链接并当成普通文件拷贝，从而搞坏链接。
            # skip_links=true：列表时跳过 symlink，交给同步后的 SSH 对齐去维护真实链接。
            "skip_links = true",
            "set_modtime = true",
            "",
        ]
        blocks.append("\n".join(lines))

    conf_path.write_text("\n".join(blocks), encoding="utf-8")
    log(f"已更新 rclone 配置: {conf_path}")
    return conf_path


def cfg_flag_on(cfg: Dict[str, Any], key: str, default: bool = True) -> bool:
    """读取 config 里的开关；缺省按 default。"""
    if key not in cfg:
        return default
    val = cfg.get(key)
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() not in ("0", "false", "no", "off", "")


def _find_ssh_exe() -> Optional[str]:
    """本机 OpenSSH 客户端路径（Windows 通常自带）。"""
    from shutil import which

    return which("ssh")


def ssh_exec(
    server: Dict[str, Any],
    host: str,
    remote_cmd: str,
    connect_timeout: float,
    log,
    stdin_data: Optional[str] = None,
    command_timeout: Optional[float] = None,
) -> Tuple[int, str, str]:
    """
    在远端执行一条命令。优先密钥 + 系统 ssh；密码登录则尝试 paramiko。
    stdin_data 非空时写入远端标准输入（大批量路径请走 stdin，避免 Windows 命令行过长）。
    command_timeout：整条命令最长秒数（含收发）；超时抛 TimeoutError，避免收尾永久卡住。
    返回 (exit_code, stdout, stderr)。
    """
    user = (server.get("user") or "").strip()
    port = int(server.get("port") or 22)
    key = (server.get("key_file") or "").strip()
    password = (server.get("password") or "").strip()
    label = server.get("label") or server.get("remote") or "?"
    key_path = expand_path(key) if key else None
    # 读操作默认 3 分钟；不设则沿用旧行为（仅连接超时）
    run_timeout = float(command_timeout) if command_timeout and command_timeout > 0 else None
    # 1) 有可用私钥 → OpenSSH（跨平台、无额外依赖）
    if key_path and key_path.exists():
        ssh_bin = _find_ssh_exe()
        if not ssh_bin:
            raise RuntimeError("未找到 ssh 客户端，无法同步可执行权限")
        cmd = [
            ssh_bin,
            "-i",
            str(key_path),
            "-p",
            str(port),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"ConnectTimeout={max(1, int(connect_timeout))}",
            # 防止 TCP 假死时收尾永远卡在「对齐符号链接」
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
            f"{user}@{host}",
            remote_cmd,
        ]
        # 有 stdin 时必须用二进制写入：Windows 在 text 模式下会把 \n 变成 \r\n，
        # 导致远端 ln -s 目标带 \r，git 会显示大量「符号链接被修改」。
        try:
            if stdin_data is not None:
                proc = subprocess.run(
                    cmd,
                    input=stdin_data.encode("utf-8"),
                    capture_output=True,
                    check=False,
                    timeout=run_timeout,
                )
                out = (proc.stdout or b"").decode("utf-8", errors="replace")
                err = (proc.stderr or b"").decode("utf-8", errors="replace")
                return int(proc.returncode), out, err
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=run_timeout,
            )
            return int(proc.returncode), proc.stdout or "", proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(
                f"服务器{label} SSH 命令超时（>{int(run_timeout or 0)}s）: {host}"
            ) from exc

    # 2) 密码 → paramiko（与 dev_hub 同思路；未安装则明确提示）
    if password:
        try:
            import paramiko  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                f"服务器{label} 使用密码登录，同步可执行权限需要 paramiko。"
                f"请执行: pip install paramiko"
            ) from exc

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=host,
                port=port,
                username=user,
                password=password,
                timeout=connect_timeout,
                allow_agent=False,
                look_for_keys=False,
            )
            chan_timeout = int(run_timeout or 600)
            stdin, stdout, stderr = client.exec_command(remote_cmd, timeout=chan_timeout)
            if stdin_data is not None:
                stdin.write(stdin_data)
                stdin.channel.shutdown_write()
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
            code = int(stdout.channel.recv_exit_status())
            return code, out, err
        finally:
            client.close()

    raise RuntimeError(
        f"服务器{label} 无法 SSH（需要有效 key_file，或 password + paramiko）"
    )


# 收尾扫描权限/链接的 SSH 超时。大仓库以前 180 秒不够，超时后会跳过对齐却仍报完成。
_ATTR_SCAN_TIMEOUT = 600

# 收尾 find 跳过这些目录：与 .syncignore 一致，且常含大量无关 symlink，扫它们易卡住/拖慢
_FIND_PRUNE_DIRS = (
    ".git",  # 对象库极大；链接对齐不需要扫整个 .git
    "_thirdparty_measure",
    "build",
    "Build",
    "BUILD",
    "install",
    "Install",
    "INSTALL",
    ".cache",
    "cmake-build-x64",
    "cmake-build-x64-debug",
    "cmake-build-x64-release",
    "cmake-build-rk3576-debug",
    "cmake-build-rk3576-release",
    "node_modules",
    "iot_vst",
    "rk3576-cross-toolchain",
    "toolchains",
)


def _find_prune_clause() -> str:
    """生成 find 剪枝：遇到这些目录名则整棵跳过（不往下扫）。"""
    # 用 -name 匹配任意层级同名目录，比一长串 -path 更稳
    names = " -o ".join(f"-name '{n}'" for n in _FIND_PRUNE_DIRS)
    return f"\\( {names} \\) -prune"


def _remote_bash(script: str) -> str:
    """包成 bash -lc，避免远端默认 shell 差异。命令须保持较短。"""
    return f"bash -lc {shlex.quote(script)}"


def list_remote_executables(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    connect_timeout: float,
    log,
) -> Set[str]:
    """列出远端 remote_root 下「用户可执行」的相对路径（跳过 build/install 等排除目录）。"""
    root = remote_root.strip("/")
    prune = _find_prune_clause()
    # 命令很短；大量路径走 stdout，不再塞进 argv
    script = (
        f'cd "$HOME/{root}" 2>/dev/null || exit 0; '
        f"find . {prune} -o -type f -perm -u=x -print 2>/dev/null "
        f"| sed 's|^\\./||' | sed '/^$/d'"
    )
    code, out, err = ssh_exec(
        server,
        host,
        _remote_bash(script),
        connect_timeout,
        log,
        command_timeout=_ATTR_SCAN_TIMEOUT,
    )
    if code != 0:
        raise RuntimeError(f"列出可执行文件失败 (exit {code}): {err.strip() or out.strip()}")
    return {line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()}


def apply_remote_executables(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    rel_paths: Set[str],
    connect_timeout: float,
    log,
) -> int:
    """
    在远端对给定相对路径 chmod u+x。
    只处理「源端/并集里已经是 +x」的路径，不再对所有 *.sh 兜底加 +x
    （否则会把仓库里记成 100644 的脚本改成 100755，git status 一片红）。
    路径列表经 SSH stdin 传入，避免 Windows「文件名或扩展名太长」(WinError 206)。
    """
    root = remote_root.strip("/")
    payload = "\n".join(sorted(p for p in rel_paths if p and "\n" not in p and "\x00" not in p))
    remote_cmd = _remote_bash(
        f"""
set +e
cd "$HOME/{root}" || exit 1
n=0
while IFS= read -r f; do
  f=${{f%$'\\r'}}
  [ -n "$f" ] || continue
  [ -f "$f" ] || continue
  chmod u+x -- "$f" 2>/dev/null && n=$((n+1))
done
echo "$n"
""".strip()
    )
    code, out, err = ssh_exec(
        server,
        host,
        remote_cmd,
        connect_timeout,
        log,
        stdin_data=payload + ("\n" if payload else ""),
        command_timeout=_ATTR_SCAN_TIMEOUT,
    )
    if code != 0:
        raise RuntimeError(f"chmod 失败 (exit {code}): {err.strip() or out.strip()}")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    try:
        return int(lines[-1]) if lines else 0
    except ValueError:
        return 0


def parse_mode_record(line: str) -> Optional[Tuple[str, str]]:
    """解析「相对路径<TAB>八进制权限」；格式不对就丢弃。"""
    raw = (line or "").strip("\r\n")
    if not raw or "\t" not in raw:
        return None
    rel, mode = raw.split("\t", 1)
    rel = rel.strip().replace("\\", "/")
    mode = mode.strip()
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    if not mode or any(ch not in "01234567" for ch in mode) or len(mode) not in (3, 4):
        return None
    return rel, mode


def list_remote_file_modes(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    connect_timeout: float,
    log,
) -> Dict[str, str]:
    """列出远端普通文件的权限位：相对路径 → 八进制 mode（不跟随符号链接）。"""
    root = remote_root.strip("/")
    prune = _find_prune_clause()
    script = (
        f'cd "$HOME/{root}" 2>/dev/null || exit 0; '
        f"find -P . {prune} -o -type f -printf '%P\\t%m\\n' 2>/dev/null"
    )
    code, out, err = ssh_exec(
        server,
        host,
        _remote_bash(script),
        connect_timeout,
        log,
        command_timeout=_ATTR_SCAN_TIMEOUT,
    )
    if code != 0:
        raise RuntimeError(f"列出文件权限失败 (exit {code}): {err.strip() or out.strip()}")
    result: Dict[str, str] = {}
    for line in out.splitlines():
        parsed = parse_mode_record(line)
        if parsed:
            result[parsed[0]] = parsed[1]
    return result


def apply_remote_file_modes(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    modes: Dict[str, str],
    connect_timeout: float,
    log,
) -> int:
    """
    在远端按快照恢复普通文件权限。
    stdin 每行：八进制权限<TAB>相对路径（已按权限排序）。目标上不存在的路径跳过。

    性能：必须「同一权限的文件攒一批、一次 chmod」。
    以前每个文件单独调一次 chmod，在 ARM 服务器上约 7 毫秒一个，27 万个文件要半小时以上；
    批量后只要十几秒。返回值是「权限真正被改动的文件数」（chmod -c 只报告有变化的）。
    """
    root = remote_root.strip("/")
    records: List[Tuple[str, str]] = []
    for path, mode in modes.items():
        parsed = parse_mode_record(f"{path}\t{mode}")
        if not parsed:
            continue
        records.append((parsed[1], parsed[0]))  # (mode, path)
    records.sort()  # 同权限挨在一起，远端才能成批 chmod
    payload = "\n".join(f"{m}\t{p}" for m, p in records)
    remote_cmd = _remote_bash(
        f"""
set +e
cd "$HOME/{root}" || exit 1
n=0
cur=""
batch=()
flush() {{
  if [ "${{#batch[@]}}" -gt 0 ]; then
    c=$(chmod -c "$cur" -- "${{batch[@]}}" 2>/dev/null | wc -l)
    n=$((n + c))
  fi
  batch=()
}}
while IFS=$'\\t' read -r mode path; do
  path=${{path%$'\\r'}}
  mode=${{mode%$'\\r'}}
  [ -n "$path" ] || continue
  [ -n "$mode" ] || continue
  if [ "$mode" != "$cur" ]; then flush; cur="$mode"; fi
  batch+=("$path")
  if [ "${{#batch[@]}}" -ge 300 ]; then flush; fi
done
flush
echo "$n"
""".strip()
    )
    code, out, err = ssh_exec(
        server,
        host,
        remote_cmd,
        connect_timeout,
        log,
        stdin_data=payload + ("\n" if payload else ""),
        command_timeout=_ATTR_SCAN_TIMEOUT,
    )
    if code != 0:
        raise RuntimeError(f"恢复文件权限失败 (exit {code}): {err.strip() or out.strip()}")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    try:
        return int(lines[-1]) if lines else 0
    except ValueError:
        return 0


def snapshot_source_attrs(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    remote_root: str,
    direction: str,
    connect_timeout: float,
    log,
    want_modes: bool,
    want_links: bool,
) -> Dict[str, Any]:
    """
    复制/移动开始前记录源端属性。
    移动会删源，收尾时再扫源端会得到空结果，权限和符号链接就补不回去。
    """
    servers = cfg["servers"]
    if direction == "a-to-b":
        server, host, label = servers["A"], host_a, "A"
    else:
        server, host, label = servers["B"], host_b, "B"
    snap: Dict[str, Any] = {"label": label, "modes": None, "links": None}
    if want_modes:
        log(f"传输前记录 {label} 文件权限…")
        snap["modes"] = list_remote_file_modes(
            server, host, remote_root, connect_timeout, log
        )
        log(f"已记录 {label} 文件权限 {len(snap['modes'])} 个")
    if want_links:
        log(f"传输前记录 {label} 符号链接…")
        snap["links"] = list_remote_symlinks(
            server, host, remote_root, connect_timeout, log
        )
        log(f"已记录 {label} 符号链接 {len(snap['links'])} 个")
    return snap


def _has_exec_bit(mode: str) -> bool:
    """八进制权限里 属主/属组/其他 任一有 x 位。"""
    try:
        return bool(int(mode, 8) & 0o111)
    except ValueError:
        return False


def plan_bisync_mode_restore(
    before_a: Dict[str, str],
    before_b: Dict[str, str],
    prefer: str = "",
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """
    双向同步后该写回哪些权限。
    - 只在一边存在的文件：两边都用存在那边同步前的权限（新文件从对面过来）。
    - 两边都有的文件：
        prefer="a" / "b"（冲突策略 a-wins / b-wins）：以赢的一边为准，两边写成一样。
          这样某一边以前被弄丢了 +x（比如 600/700），会被赢的一边的权限修好，
          而不是把错误权限原样写回去。
        prefer=""（newer / keep-both）：各自保留自己的权限；
          但只要有一边带可执行位、另一边没有，就取带可执行位的，避免 +x 丢失。
    """
    prefer = (prefer or "").strip().lower()
    a = dict(before_a or {})
    b = dict(before_b or {})
    restore_a: Dict[str, str] = {}
    restore_b: Dict[str, str] = {}

    for path in set(a) | set(b):
        ma, mb = a.get(path), b.get(path)
        if ma is None or mb is None:
            only = ma if ma is not None else mb
            restore_a[path] = restore_b[path] = only  # type: ignore[assignment]
            continue
        if prefer == "a":
            restore_a[path] = restore_b[path] = ma
        elif prefer == "b":
            restore_a[path] = restore_b[path] = mb
        else:
            if _has_exec_bit(ma) and not _has_exec_bit(mb):
                restore_a[path], restore_b[path] = ma, ma
            elif _has_exec_bit(mb) and not _has_exec_bit(ma):
                restore_a[path], restore_b[path] = mb, mb
            else:
                restore_a[path], restore_b[path] = ma, mb
    return restore_a, restore_b


def snapshot_both_modes(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    remote_root: str,
    connect_timeout: float,
    log,
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """双向同步开始前分别记录 A/B 的文件权限。"""
    servers = cfg["servers"]
    log("传输前记录 A 文件权限…")
    modes_a = list_remote_file_modes(
        servers["A"], host_a, remote_root, connect_timeout, log
    )
    log(f"已记录 A 文件权限 {len(modes_a)} 个")
    log("传输前记录 B 文件权限…")
    modes_b = list_remote_file_modes(
        servers["B"], host_b, remote_root, connect_timeout, log
    )
    log(f"已记录 B 文件权限 {len(modes_b)} 个")
    return modes_a, modes_b


def reconcile_executable_bits(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    remote_root: str,
    connect_timeout: float,
    log,
    mirror: str = "",
    prelisted_modes: Optional[Dict[str, str]] = None,
    prelisted_modes_a: Optional[Dict[str, str]] = None,
    prelisted_modes_b: Optional[Dict[str, str]] = None,
    prefer: str = "",
) -> bool:
    """
    rclone SFTP 不会保留 Unix 权限位。同步成功后：
    1) 有传输前快照时，按源端完整权限写回目标端（含 +x，以及 644/755 等）
    2) 否则收集 A/B 上已有 +x 的文件；双向取并集两边 chmod；镜像只按源端写目标端
    不再对全部 *.sh 兜底加 +x，避免把仓库里记成 100644 的脚本改脏。
    """
    servers = cfg["servers"]
    server_a = servers["A"]
    server_b = servers["B"]
    mirror_mode = (mirror or "").strip().lower()
    log(f"对齐可执行权限（范围: {remote_root}）…")

    if prelisted_modes is not None and mirror_mode in ("a-to-b", "b-to-a"):
        try:
            if mirror_mode == "a-to-b":
                n_b = apply_remote_file_modes(
                    server_b, host_b, remote_root, prelisted_modes, connect_timeout, log
                )
                log(
                    f"已按传输前快照恢复 B 的文件权限 ✔（{len(prelisted_modes)} 条记录，实际 chmod {n_b} 次；未改 A）"
                )
            else:
                n_a = apply_remote_file_modes(
                    server_a, host_a, remote_root, prelisted_modes, connect_timeout, log
                )
                log(
                    f"已按传输前快照恢复 A 的文件权限 ✔（{len(prelisted_modes)} 条记录，实际 chmod {n_a} 次；未改 B）"
                )
        except Exception as exc:
            log(f"按快照恢复文件权限失败（文件内容已同步，权限可能仍不一致）: {exc}", "ERROR")
            return False
        return True

    if (
        not mirror_mode
        and prelisted_modes_a is not None
        and prelisted_modes_b is not None
    ):
        restore_a, restore_b = plan_bisync_mode_restore(
            prelisted_modes_a, prelisted_modes_b, prefer=prefer
        )
        try:
            n_a = apply_remote_file_modes(
                server_a, host_a, remote_root, restore_a, connect_timeout, log
            )
            n_b = apply_remote_file_modes(
                server_b, host_b, remote_root, restore_b, connect_timeout, log
            )
            log(
                f"已按传输前快照恢复文件权限 ✔（A chmod {n_a} 次，B chmod {n_b} 次）"
            )
            return True
        except Exception as exc:
            log(f"按快照恢复双向权限失败（文件内容已同步，权限可能仍不一致）: {exc}", "ERROR")
            return False

    try:
        if mirror_mode == "a-to-b":
            exec_a = list_remote_executables(
                server_a, host_a, remote_root, connect_timeout, log
            )
            exec_b = set()
            wanted = exec_a
            log(f"镜像 A→B：只按 A 的 {len(wanted)} 个可执行文件对齐（不合并 B）")
        elif mirror_mode == "b-to-a":
            exec_b = list_remote_executables(
                server_b, host_b, remote_root, connect_timeout, log
            )
            exec_a = set()
            wanted = exec_b
            log(f"镜像 B→A：只按 B 的 {len(wanted)} 个可执行文件对齐（不合并 A）")
        else:
            exec_a = list_remote_executables(
                server_a, host_a, remote_root, connect_timeout, log
            )
            exec_b = list_remote_executables(
                server_b, host_b, remote_root, connect_timeout, log
            )
            wanted = exec_a | exec_b
            only_a = exec_a - exec_b
            only_b = exec_b - exec_a
            log(
                f"可执行文件：A={len(exec_a)} B={len(exec_b)} 并集={len(wanted)}"
                f"（仅 A 有 {len(only_a)}，仅 B 有 {len(only_b)}）"
            )
    except Exception as exc:
        log(f"读取可执行位失败，权限未能对齐: {exc}", "ERROR")
        return False

    try:
        if mirror_mode == "a-to-b":
            n_b = apply_remote_executables(
                server_b, host_b, remote_root, wanted, connect_timeout, log
            )
            log(f"可执行权限已对齐 ✔（仅写 B，约 {n_b} 次；未改 A）")
        elif mirror_mode == "b-to-a":
            n_a = apply_remote_executables(
                server_a, host_a, remote_root, wanted, connect_timeout, log
            )
            log(f"可执行权限已对齐 ✔（仅写 A，约 {n_a} 次；未改 B）")
        else:
            n_a = apply_remote_executables(
                server_a, host_a, remote_root, wanted, connect_timeout, log
            )
            n_b = apply_remote_executables(
                server_b, host_b, remote_root, wanted, connect_timeout, log
            )
            log(f"可执行权限已对齐 ✔（A 处理约 {n_a} 次，B 处理约 {n_b} 次）")
        return True
    except Exception as exc:
        log(f"写入可执行位失败（文件内容已同步，仅权限可能仍缺 +x）: {exc}", "ERROR")
        return False


def list_remote_symlinks(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    connect_timeout: float,
    log,
) -> Dict[str, Tuple[str, float]]:
    """
    列出远端符号链接：相对路径 → (目标, mtime秒)。
    跳过 build/install/_thirdparty_measure 等排除目录（rclone 本就不同步它们）。
    """
    root = remote_root.strip("/")
    prune = _find_prune_clause()
    script = (
        f'cd "$HOME/{root}" 2>/dev/null || exit 0; '
        f"find . {prune} -o -type l -printf '%P\\t%l\\t%T@\\n' 2>/dev/null"
    )
    code, out, err = ssh_exec(
        server,
        host,
        _remote_bash(script),
        connect_timeout,
        log,
        command_timeout=_ATTR_SCAN_TIMEOUT,
    )
    if code != 0:
        raise RuntimeError(f"列出符号链接失败 (exit {code}): {err.strip() or out.strip()}")
    result: Dict[str, Tuple[str, float]] = {}
    for line in out.splitlines():
        if not line.strip() or "\t" not in line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        rel = parts[0].strip().replace("\\", "/")
        target = parts[1]
        if not rel or target is None or "\n" in target:
            continue
        mtime = 0.0
        if len(parts) >= 3:
            try:
                mtime = float(parts[2])
            except ValueError:
                mtime = 0.0
        result[rel] = (target, mtime)
    return result


def merge_symlink_maps(
    map_a: Dict[str, Tuple[str, float]],
    map_b: Dict[str, Tuple[str, float]],
    conflict_mode: str,
) -> Dict[str, str]:
    """按冲突策略合并两边符号链接，返回 path → target。"""
    mode = (conflict_mode or "newer").strip().lower()
    out: Dict[str, str] = {}
    for path in set(map_a) | set(map_b):
        in_a = path in map_a
        in_b = path in map_b
        if in_a and not in_b:
            out[path] = map_a[path][0]
            continue
        if in_b and not in_a:
            out[path] = map_b[path][0]
            continue
        ta, ma = map_a[path]
        tb, mb = map_b[path]
        if ta == tb:
            out[path] = ta
        elif mode == "a-wins":
            out[path] = ta
        elif mode == "b-wins":
            out[path] = tb
        else:
            # newer / keep-both：目标不一致时取较新一侧
            out[path] = ta if ma >= mb else tb
    return out


def apply_remote_symlinks(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    links: Dict[str, str],
    connect_timeout: float,
    log,
) -> int:
    """
    在远端重建符号链接。stdin 每行：相对路径<TAB>目标。
    若路径上已是普通文件（旧同步跟丢链接时常见），会删掉文件再 ln -s。
    不会对真实目录做 rm -rf。
    """
    root = remote_root.strip("/")
    lines_out: List[str] = []
    for path, target in sorted(links.items()):
        if not path or "\t" in path or "\n" in path or "\r" in path:
            continue
        if target is None or "\t" in target or "\n" in target or "\r" in target:
            continue
        lines_out.append(f"{path}\t{target}")
    payload = "\n".join(lines_out)
    remote_cmd = _remote_bash(
        f"""
set +e
cd "$HOME/{root}" || exit 1
n=0
while IFS=$'\\t' read -r path target; do
  path=${{path%$'\\r'}}
  target=${{target%$'\\r'}}
  [ -n "$path" ] || continue
  [ -n "$target" ] || continue
  dir=$(dirname -- "$path")
  [ "$dir" = "." ] || mkdir -p -- "$dir" 2>/dev/null
  if [ -L "$path" ]; then
    cur=$(readlink -- "$path" 2>/dev/null || true)
    if [ "$cur" = "$target" ]; then
      continue
    fi
    rm -f -- "$path" 2>/dev/null
  elif [ -f "$path" ]; then
    # 以前被 rclone 跟成普通文件的，恢复成链接
    rm -f -- "$path" 2>/dev/null
  elif [ -e "$path" ]; then
    # 真实目录或其他特殊文件：不动
    continue
  fi
  ln -sfn -- "$target" "$path" 2>/dev/null && n=$((n+1))
done
echo "$n"
""".strip()
    )
    code, out, err = ssh_exec(
        server,
        host,
        remote_cmd,
        connect_timeout,
        log,
        stdin_data=payload + ("\n" if payload else ""),
        command_timeout=_ATTR_SCAN_TIMEOUT,
    )
    if code != 0:
        raise RuntimeError(f"重建符号链接失败 (exit {code}): {err.strip() or out.strip()}")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    try:
        return int(lines[-1]) if lines else 0
    except ValueError:
        return 0


def reconcile_symlinks(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    remote_root: str,
    connect_timeout: float,
    conflict_mode: str,
    log,
    mirror: str = "",
    prelisted_links: Optional[Dict[str, Tuple[str, float]]] = None,
) -> bool:
    """
    rclone 稳定版 SFTP 不能在两端之间保留「真实符号链接」。
    同步成功后用 SSH 收集两边链接并重建，避免被跟成普通文件。

    mirror=a-to-b / b-to-a 时只按源端链接对齐（否则会把目标端上万条旧链接合进来，收尾极慢）。
    复制/移动可传入传输前快照：移动删源后再扫源端会得到空结果。
    """
    servers = cfg["servers"]
    server_a = servers["A"]
    server_b = servers["B"]
    mirror_mode = (mirror or "").strip().lower()
    log(f"对齐符号链接（范围: {remote_root}）…")

    try:
        if prelisted_links is not None and mirror_mode in ("a-to-b", "b-to-a"):
            merged = {p: t for p, (t, _) in prelisted_links.items()}
            src_label = "A" if mirror_mode == "a-to-b" else "B"
            log(
                f"传输前快照：只按 {src_label} 的 {len(merged)} 个符号链接对齐目标端"
            )
        elif mirror_mode == "a-to-b":
            log("读取 A 符号链接…")
            map_a = list_remote_symlinks(server_a, host_a, remote_root, connect_timeout, log)
            map_b = {}
            merged = {p: t for p, (t, _) in map_a.items()}
            log(f"镜像 A→B：只按 A 的 {len(merged)} 个符号链接对齐（不合并 B）")
        elif mirror_mode == "b-to-a":
            log("读取 B 符号链接…")
            map_b = list_remote_symlinks(server_b, host_b, remote_root, connect_timeout, log)
            map_a = {}
            merged = {p: t for p, (t, _) in map_b.items()}
            log(f"镜像 B→A：只按 B 的 {len(merged)} 个符号链接对齐（不合并 A）")
        else:
            log("读取 A 符号链接…")
            map_a = list_remote_symlinks(server_a, host_a, remote_root, connect_timeout, log)
            log(f"A 符号链接 {len(map_a)} 个，继续读 B…")
            map_b = list_remote_symlinks(server_b, host_b, remote_root, connect_timeout, log)
            merged = merge_symlink_maps(map_a, map_b, conflict_mode)
            log(
                f"符号链接：A={len(map_a)} B={len(map_b)} 合并后={len(merged)}"
                f"（冲突策略 {conflict_mode}）"
            )
    except Exception as exc:
        log(f"读取符号链接失败，链接未能对齐: {exc}", "ERROR")
        return False

    if not merged:
        log("无符号链接需要对齐")
        return True

    try:
        # 镜像只写目标端，避免把目标侧多出来的链接/目录结构写回源端
        # （此前 a-to-b 合并 B 后写回 A，会在 A 上冒出 dependencies/install/ 等）
        if mirror_mode == "a-to-b":
            log(f"写入 B 符号链接（{len(merged)} 个）…")
            n_b = apply_remote_symlinks(
                server_b, host_b, remote_root, merged, connect_timeout, log
            )
            log(f"符号链接已对齐 ✔（仅写 B，新建/更新 {n_b}；未改 A）")
        elif mirror_mode == "b-to-a":
            log(f"写入 A 符号链接（{len(merged)} 个）…")
            n_a = apply_remote_symlinks(
                server_a, host_a, remote_root, merged, connect_timeout, log
            )
            log(f"符号链接已对齐 ✔（仅写 A，新建/更新 {n_a}；未改 B）")
        else:
            log(f"写入 A 符号链接（{len(merged)} 个）…")
            n_a = apply_remote_symlinks(
                server_a, host_a, remote_root, merged, connect_timeout, log
            )
            log(f"写入 B 符号链接（{len(merged)} 个）…")
            n_b = apply_remote_symlinks(
                server_b, host_b, remote_root, merged, connect_timeout, log
            )
            log(f"符号链接已对齐 ✔（A 新建/更新 {n_a}，B 新建/更新 {n_b}）")
        return True
    except Exception as exc:
        log(f"写入符号链接失败（文件内容已同步，链接可能仍不一致）: {exc}", "ERROR")
        return False


def list_remote_rel_paths(
    server: Dict[str, Any],
    host: str,
    remote_root: str,
    connect_timeout: float,
    log,
) -> Set[str]:
    """列出远端相对路径集合（不跟随符号链接）。含文件、目录、链接。"""
    root = remote_root.strip("/")
    script = (
        f'cd "$HOME/{root}" 2>/dev/null || exit 0; '
        f"find -P . -printf '%P\\n' 2>/dev/null"
    )
    code, out, err = ssh_exec(
        server,
        host,
        _remote_bash(script),
        connect_timeout,
        log,
        command_timeout=300,
    )
    if code != 0:
        raise RuntimeError(f"列出远端路径失败 (exit {code}): {err.strip() or out.strip()}")
    result: Set[str] = set()
    for line in out.splitlines():
        rel = line.strip("\r").replace("\\", "/")
        if not rel or rel == ".":
            continue
        result.add(rel)
    return result


def prune_mirror_dest_extras(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    remote_root: str,
    connect_timeout: float,
    mirror_mode: str,
    log,
) -> bool:
    """
    镜像覆盖后：删掉目标端上「源端没有」的路径。

    rclone 排除规则会留下 *.a / *.log / build 等，导致源端已删除的目录
    在目标端仍以空壳存在（如 tests/fun_test）。这里按真实目录树对齐：
    源端没有的目录整棵删除；两边都有的目录（如各自的 build/）内部文件不互相同步、也不互删。
    """
    mode = (mirror_mode or "").strip().lower()
    if mode not in ("a-to-b", "b-to-a"):
        return True
    servers = cfg["servers"]
    if mode == "a-to-b":
        src_server, src_host = servers["A"], host_a
        dst_server, dst_host = servers["B"], host_b
        src_label, dst_label = "A", "B"
    else:
        src_server, src_host = servers["B"], host_b
        dst_server, dst_host = servers["A"], host_a
        src_label, dst_label = "B", "A"

    log(f"镜像对齐目录树：删除 {dst_label} 上 {src_label} 没有的路径…")
    try:
        src_paths = list_remote_rel_paths(
            src_server, src_host, remote_root, connect_timeout, log
        )
    except Exception as exc:
        log(f"读取源端目录树失败，无法删除目标端多余目录: {exc}", "ERROR")
        return False

    payload = "\n".join(sorted(src_paths))
    root = remote_root.strip("/")
    remote_cmd = _remote_bash(
        f"""
set +e
cd "$HOME/{root}" || exit 1
declare -A KEEP
while IFS= read -r p; do
  p=${{p%$'\\r'}}
  [ -n "$p" ] || continue
  KEEP["$p"]=1
done
n=0
samples=""
while IFS= read -r p; do
  p=${{p%$'\\r'}}
  [ -n "$p" ] || continue
  if [ -n "${{KEEP[$p]+x}}" ]; then
    continue
  fi
  parent=$(dirname -- "$p")
  if [ "$parent" != "." ] && [ -z "${{KEEP[$parent]+x}}" ]; then
    continue
  fi
  rm -rf -- "$p" 2>/dev/null
  n=$((n+1))
  if [ ${{#samples}} -lt 400 ]; then
    samples="${{samples}}${{p}}"$'\n'
  fi
done < <(find -P . -mindepth 1 -printf '%P\\n' 2>/dev/null)
echo "COUNT $n"
printf '%s' "$samples"
""".strip()
    )
    try:
        code, out, err = ssh_exec(
            dst_server,
            dst_host,
            remote_cmd,
            connect_timeout,
            log,
            stdin_data=payload + ("\n" if payload else ""),
            command_timeout=600,
        )
    except Exception as exc:
        log(f"删除目标端多余路径失败: {exc}", "ERROR")
        return False
    if code != 0:
        log(
            f"删除目标端多余路径失败 (exit {code}): {err.strip() or out.strip()}",
            "ERROR",
        )
        return False
    lines = [ln.rstrip("\r") for ln in out.splitlines()]
    count = 0
    samples: List[str] = []
    for i, ln in enumerate(lines):
        if ln.startswith("COUNT "):
            try:
                count = int(ln.split(" ", 1)[1])
            except ValueError:
                count = 0
            samples = [s for s in lines[i + 1 :] if s.strip()]
            break
    log(f"目标端多余路径已删除 ✔（{dst_label} 去掉 {count} 处源端没有的目录/文件）")
    if samples:
        preview = "，".join(samples[:12])
        more = "…" if len(samples) > 12 or count > 12 else ""
        log(f"删除示例: {preview}{more}")
    return True


def normalize_mirror(mirror: Optional[str]) -> str:
    """规范化单向覆盖方向：返回 a-to-b / b-to-a / 空字符串。"""
    if not mirror:
        return ""
    raw = str(mirror).strip().lower().replace("_", "-").replace(" ", "")
    raw = raw.replace("-->", "-to-").replace("->", "-to-").replace("=>", "-to-")
    aliases = {
        "a-to-b": "a-to-b",
        "atob": "a-to-b",
        "a2b": "a-to-b",
        "ab": "a-to-b",
        "a": "a-to-b",
        "b-to-a": "b-to-a",
        "btoa": "b-to-a",
        "b2a": "b-to-a",
        "ba": "b-to-a",
        "b": "b-to-a",
    }
    if raw not in aliases:
        raise ValueError(f"未知 --mirror: {mirror!r}（可选: a-to-b / b-to-a，表示强制单向覆盖）")
    return aliases[raw]


def probe_hosts(
    cfg: Dict[str, Any], log
) -> Tuple[Optional[str], Optional[str]]:
    """探测 A/B 可达 IP，返回 (host_a, host_b)。"""
    servers = cfg["servers"]
    connect_timeout = float(cfg.get("connect_timeout_sec") or 10)
    host_a = pick_reachable_host(
        servers["A"].get("label") or "A",
        list(servers["A"].get("hosts") or []),
        int(servers["A"].get("port") or 22),
        connect_timeout,
        log,
    )
    host_b = pick_reachable_host(
        servers["B"].get("label") or "B",
        list(servers["B"].get("hosts") or []),
        int(servers["B"].get("port") or 22),
        connect_timeout,
        log,
    )
    return host_a, host_b


def list_remote_dir(
    cfg: Dict[str, Any],
    side: str,
    host: str,
    rel_path: str = "",
    rclone: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """
    列出远端 sync 下某相对路径的一层条目。
    返回 [{"name", "is_dir", "size", "modtime"}, ...]，目录在前。
    """
    side = side.upper()
    if side not in ("A", "B"):
        raise ValueError(f"side 必须是 A 或 B，收到: {side}")
    srv = cfg["servers"][side]
    sync_dir = cfg.get("sync_dir") or "sync"
    sub = normalize_subpath(rel_path) if rel_path else ""
    remote_root = join_sync_path(sync_dir, sub)
    remote_spec = build_remote_path(srv["remote"], host, remote_root)
    rclone = rclone or find_rclone(cfg, auto_download=False)

    cmd = [
        str(rclone),
        "lsf",
        remote_spec,
        "--format",
        "pst",
        "--separator",
        "|",
        "--dir-slash",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"列出服务器{side} 目录失败: {err or f'exit {proc.returncode}'}")

    entries: List[Dict[str, Any]] = []
    for raw in (proc.stdout or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split("|")
        name = (parts[0] if parts else "").strip()
        if not name or name in (".", ".."):
            continue
        is_dir = name.endswith("/")
        name = name.rstrip("/")
        size_s = parts[1].strip() if len(parts) > 1 else ""
        mtime = parts[2].strip() if len(parts) > 2 else ""
        try:
            size = int(size_s) if size_s and not is_dir else 0
        except ValueError:
            size = 0
        entries.append({"name": name, "is_dir": is_dir, "size": size, "modtime": mtime})

    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return entries


# rclone / ssh 常见英文报错 → 人话原因（按顺序匹配，先命中先用）
_CONNECT_ERROR_HINTS: List[Tuple[Tuple[str, ...], str]] = [
    (
        ("unable to authenticate", "no supported methods remain", "permission denied"),
        "登录被拒绝：用户名、密码或私钥不对。请在「配置服务器」里核对；用私钥时确认公钥已加到服务器的 ~/.ssh/authorized_keys。",
    ),
    (
        ("failed to parse private key", "ssh: no key found", "passphrase"),
        "私钥文件读不了：路径指向的不是私钥，或私钥设置了口令（rclone 不支持带口令私钥）。",
    ),
    (
        ("connection refused",),
        "服务器拒绝连接：SSH 服务没开，或端口填错了。",
    ),
    (
        ("i/o timeout", "timed out", "deadline exceeded", "no route to host", "network is unreachable"),
        "连接超时：网络不通，检查 VPN / 内网 / 防火墙，或地址是否填对。",
    ),
    (
        ("directory not found",),
        "服务器上没有同步目录：确认 sync_dir 填对，并在服务器上建好这个目录（例如 mkdir ~/sync）。",
    ),
    (
        ("host key", "knownhosts"),
        "服务器指纹校验失败：服务器可能重装过，请清理本机 known_hosts 里这个地址的旧记录。",
    ),
]


def explain_connect_error(raw: str) -> str:
    """把 rclone/ssh 的英文报错翻成中文原因；认不出就返回空字符串。"""
    text = (raw or "").lower()
    for keys, reason in _CONNECT_ERROR_HINTS:
        if any(k in text for k in keys):
            return reason
    return ""


def verify_login(
    cfg: Dict[str, Any],
    side: str,
    host: str,
    rclone: Path,
    timeout: float = 45,
) -> None:
    """
    真正登录一次服务器，列一下同步目录。
    端口通不代表能登录（密码/私钥错时只有这一步才会暴露），失败时抛出带中文原因的异常。
    """
    srv = cfg["servers"][side]
    label = srv.get("label") or side
    sync_dir = cfg.get("sync_dir") or "sync"
    remote_spec = build_remote_path(srv["remote"], host, join_sync_path(sync_dir))
    cmd = [
        str(rclone),
        "lsf",
        remote_spec,
        "--max-depth",
        "1",
        "--contimeout",
        f"{int(float(cfg.get('connect_timeout_sec') or 10))}s",
        "--low-level-retries",
        "1",
        "--retries",
        "1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"服务器{label}（{host}）登录超时（{int(timeout)} 秒没响应）。\n"
            "可能网络很慢或 SSH 卡住了，稍后点「连接 / 刷新」重试。"
        )
    if proc.returncode == 0:
        return
    # rclone 每次都会打一条 "No host key validation" 提示，与失败无关，还会误命中指纹规则
    raw = "\n".join(
        ln
        for ln in (proc.stderr or proc.stdout or "").strip().splitlines()
        if "No host key validation" not in ln
    )
    last_lines = "\n".join(raw.splitlines()[-2:]) or f"exit {proc.returncode}"
    reason = explain_connect_error(raw) or "未知原因，见下面的原始报错。"
    raise RuntimeError(f"服务器{label}（{host}）连接失败：{reason}\n\n原始报错：\n{last_lines}")


def remote_path_size(
    cfg: Dict[str, Any],
    side: str,
    host: str,
    rel_path: str = "",
    rclone: Optional[Path] = None,
    timeout: float = 120.0,
    proc_set: Optional[Set[Any]] = None,
    should_cancel=None,
) -> Dict[str, int]:
    """
    用 rclone size --json 统计远端路径体积。
    返回 {"bytes": int, "count": int}；失败抛异常。
    proc_set 若传入，会登记正在跑的 rclone 进程，方便界面关闭时立刻杀掉。
    should_cancel 返回 True 时立刻停止，避免关窗口后还继续算大小。
    """
    side = side.upper()
    if side not in ("A", "B"):
        raise ValueError(f"side 必须是 A 或 B，收到: {side}")
    srv = cfg["servers"][side]
    sync_dir = cfg.get("sync_dir") or "sync"
    sub = normalize_subpath(rel_path) if rel_path else ""
    remote_root = join_sync_path(sync_dir, sub)
    remote_spec = build_remote_path(srv["remote"], host, remote_root)
    rclone = rclone or find_rclone(cfg, auto_download=False)
    cmd = [str(rclone), "size", remote_spec, "--json", "--sftp-skip-links"]
    if callable(should_cancel) and should_cancel():
        raise RuntimeError("已取消目录大小统计")
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc_set is not None:
        proc_set.add(proc)
    if callable(should_cancel) and should_cancel():
        try:
            proc.kill()
        except Exception:
            pass
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.communicate()
            raise TimeoutError(f"rclone size 超时（>{int(timeout)}s）: {remote_spec}") from exc
    finally:
        if proc_set is not None:
            proc_set.discard(proc)
    if proc.returncode != 0:
        err = (stderr or stdout or "").strip()
        raise RuntimeError(err or f"rclone size exit {proc.returncode}")
    data = json.loads(stdout or "{}")
    return {
        "bytes": int(data.get("bytes") or 0),
        "count": int(data.get("count") or 0),
    }


def _strip_rclone_log_file_args(cmd: List[str]) -> List[str]:
    """去掉 --log-file <path>，改由本进程捕获输出。"""
    out: List[str] = []
    skip_next = False
    for arg in cmd:
        if skip_next:
            skip_next = False
            continue
        if arg == "--log-file":
            skip_next = True
            continue
        if arg.startswith("--log-file="):
            continue
        out.append(arg)
    return out


def parse_rclone_progress(line: str) -> Optional[Dict[str, Any]]:
    """
    解析 rclone 进度行。支持：
      - --stats-one-line 文本
      - --use-json-log 含 stats 的 JSON
    返回 {percent, bytes, total, speed, eta, text} 或 None。
    """
    import re

    text = (line or "").strip()
    if not text:
        return None

    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return None
        stats = obj.get("stats")
        if not isinstance(stats, dict):
            return None
        done = int(stats.get("bytes") or 0)
        total = int(stats.get("totalBytes") or 0)
        pct = int(round(100.0 * done / total)) if total > 0 else -1
        speed = ""
        eta = ""
        sp = stats.get("speed")
        if isinstance(sp, (int, float)) and sp > 0:
            speed = f"{_human_bytes(float(sp))}/s"
        et = stats.get("eta")
        if isinstance(et, (int, float)) and et >= 0:
            eta = _human_eta(float(et))
        return {
            "percent": pct,
            "bytes": done,
            "total": total,
            "speed": speed,
            "eta": eta,
            "text": obj.get("msg") or text,
        }

    # Transferred: 10 MiB / 100 MiB, 10%, 1.0 MiB/s, ETA 1m30s
    m = re.search(
        r"Transferred:\s+([^/]+)/\s*([^,]+),\s*(\d+)%(?:,\s*([^,]+))?(?:,\s*ETA\s+(\S+))?",
        text,
        re.IGNORECASE,
    )
    if not m:
        # 有时只有 Checks 阶段：Checks:  100 / 100, 100%
        m2 = re.search(r"Checks:\s+(\d+)\s*/\s*(\d+),\s*(\d+)%", text, re.IGNORECASE)
        if m2:
            return {
                "percent": int(m2.group(3)),
                "bytes": 0,
                "total": 0,
                "speed": "",
                "eta": "",
                "text": text,
                "checks": (int(m2.group(1)), int(m2.group(2))),
            }
        return None
    pct = int(m.group(3))
    speed = (m.group(4) or "").strip()
    eta = (m.group(5) or "").strip()
    # 若第 4 段其实是 "ETA xxx"（无速度时）
    if speed.upper().startswith("ETA "):
        eta = speed[4:].strip()
        speed = ""
    return {
        "percent": pct,
        "bytes": 0,
        "total": 0,
        "speed": speed,
        "eta": eta,
        "text": text,
        "transferred_label": f"{m.group(1).strip()} / {m.group(2).strip()}",
    }


def _human_bytes(n: float) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    x = float(n)
    for u in units:
        if x < 1024 or u == units[-1]:
            return f"{int(x)} {u}" if u == "B" else f"{x:.2f} {u}"
        x /= 1024
    return f"{n:.0f} B"


def _human_eta(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m{sec:02d}s"
    if m:
        return f"{m}m{sec:02d}s"
    return f"{sec}s"


def run_rclone_process(
    cmd: List[str],
    log_file: Path,
    log,
    progress_callback=None,
) -> int:
    """
    执行 rclone。若提供 progress_callback：保留 --log-file，后台轮询日志解析进度。

    说明：Windows 上把 rclone 接到 PIPE 时，Go 对非 TTY 全缓冲，stats 行可能很久
    才刷出，界面会一直停在「启动中」。写日志文件再 tail 更可靠。
    """
    if not progress_callback:
        proc = subprocess.run(cmd)
        return int(proc.returncode)

    stream_cmd = list(cmd)
    joined = " ".join(stream_cmd)
    if "--stats" not in joined:
        stream_cmd += ["--stats", "1s", "--stats-one-line"]
    elif "--stats-one-line" not in stream_cmd:
        stream_cmd += ["--stats-one-line"]
    if "--stats-log-level" not in joined:
        stream_cmd += ["--stats-log-level", "INFO"]

    log_file.parent.mkdir(parents=True, exist_ok=True)
    start_pos = log_file.stat().st_size if log_file.exists() else 0
    log("进度跟踪已开启（轮询日志；大目录比对阶段可能暂时没有百分比）")
    try:
        progress_callback(
            {"percent": -1, "phase": "start", "text": "rclone 启动，正在列举/比对…"}
        )
    except Exception:
        pass

    proc = subprocess.Popen(stream_cmd)
    pos = start_pos
    last_beat = time.time()
    saw_stats = False

    def _emit(info: Dict[str, Any]) -> None:
        nonlocal saw_stats, last_beat
        if info.get("percent", -1) >= 0 or info.get("checks") or info.get("transferred_label"):
            saw_stats = True
        last_beat = time.time()
        try:
            progress_callback(info)
        except Exception:
            pass

    def _consume_line(line: str) -> None:
        info = parse_rclone_progress(line)
        if info:
            _emit(info)
            return
        # 只转发 rclone 原生 ERROR（日期格式 YYYY/MM/DD），避免把脚本已写回的
        # 「[ERROR] …」再 log 一遍造成刷屏嵌套
        if line.startswith("20") and " [ERROR" in line[:32]:
            return
        if (" ERROR:" in line or " ERROR :" in line) and "/" in line[:12]:
            log(line, "ERROR")
            return
        if any(
            k in line
            for k in (
                "Copied",
                "Deleted",
                "Checks:",
                "Transferred:",
                "Listed",
                "checking",
                "Creating",
                "Moving",
            )
        ):
            snippet = line.strip()
            if len(snippet) > 100:
                snippet = "…" + snippet[-100:]
            _emit({"percent": -1, "phase": "activity", "text": snippet})

    try:
        while True:
            ended = proc.poll() is not None
            try:
                with log_file.open("r", encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    data = f.read()
                    pos = f.tell()
                if data:
                    for line in data.splitlines():
                        if line.strip():
                            _consume_line(line)
                elif not ended and not saw_stats and (time.time() - last_beat) >= 2.5:
                    _emit(
                        {
                            "percent": -1,
                            "phase": "waiting",
                            "text": "仍在比对目录（大仓库可能要几分钟）…",
                        }
                    )
            except OSError:
                pass

            if ended:
                try:
                    with log_file.open("r", encoding="utf-8", errors="replace") as f:
                        f.seek(pos)
                        for line in f.read().splitlines():
                            if line.strip():
                                _consume_line(line)
                except OSError:
                    pass
                return int(proc.returncode or 0)

            time.sleep(0.35)
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass
        raise



def normalize_transfer(mode: Optional[str]) -> str:
    """规范化单向复制/移动：copy-a-to-b / copy-b-to-a / move-a-to-b / move-b-to-a。"""
    if not mode:
        return ""
    raw = str(mode).strip().lower().replace("_", "-").replace(" ", "")
    aliases = {
        "copy-a-to-b": "copy-a-to-b",
        "copy-atob": "copy-a-to-b",
        "copy-a2b": "copy-a-to-b",
        "copy-ab": "copy-a-to-b",
        "copy-b-to-a": "copy-b-to-a",
        "copy-btoa": "copy-b-to-a",
        "copy-b2a": "copy-b-to-a",
        "copy-ba": "copy-b-to-a",
        "move-a-to-b": "move-a-to-b",
        "move-atob": "move-a-to-b",
        "move-a2b": "move-a-to-b",
        "move-ab": "move-a-to-b",
        "move-b-to-a": "move-b-to-a",
        "move-btoa": "move-b-to-a",
        "move-b2a": "move-b-to-a",
        "move-ba": "move-b-to-a",
    }
    if raw not in aliases:
        raise ValueError(
            f"未知 transfer: {mode!r}（可选: copy-a-to-b / copy-b-to-a / move-a-to-b / move-b-to-a）"
        )
    return aliases[raw]


def run_transfer(
    transfer: str,
    dry_run: bool = False,
    path: Optional[str] = None,
    no_exclude: bool = False,
    delete_extra: bool = False,
    force: bool = False,
    log_callback=None,
    progress_callback=None,
) -> int:
    """
    单向复制或移动。
    默认复制不删目标端多余文件；delete_extra=True 时复制会删掉目标端源端没有的文件。
    move 会删除源端已成功传走的文件。
    """
    cfg = load_config()
    paths = cfg.get("paths") or {}
    log_dir = PROJECT_ROOT / (paths.get("log_dir") or "logs")
    log_file = log_dir / f"bisync-{datetime.now():%Y%m%d}.log"
    log = make_logger(log_file, callback=log_callback)

    try:
        mode = normalize_transfer(transfer)
    except ValueError as exc:
        log(str(exc), "ERROR")
        return 2

    action, direction = mode.split("-", 1)  # copy | move , a-to-b | b-to-a
    sync_dir = cfg.get("sync_dir") or "sync"
    try:
        subpath = normalize_subpath(path)
        remote_root = join_sync_path(sync_dir, subpath)
    except ValueError as exc:
        log(str(exc), "ERROR")
        return 2

    lock = FileLock(log_dir / "bisync.lock")
    if not lock.acquire():
        log("另一个同步实例正在运行，本次跳过", "WARN")
        return 0

    try:
        scope = f"子目录 {subpath}" if subpath else "整仓"
        verb = "复制" if action == "copy" else "移动"
        arrow = "A→B" if direction == "a-to-b" else "B→A"
        log(f"========== {verb}开始 (范围: {scope}, 方向: {arrow}, OS: {detect_os()}) ==========")
        if action == "move":
            log("警告：移动会在传输成功后删除源端文件。", "WARN")
        if delete_extra and action != "copy":
            log("删除目标端多余文件只用于复制，本次移动忽略该选项", "WARN")
            delete_extra = False
        if delete_extra:
            log("已启用复制覆盖：目标端多出来的文件/目录会被删除", "WARN")

        host_a, host_b = probe_hosts(cfg, log)
        if not host_a:
            log("服务器A 所有地址都不可达，本次跳过", "WARN")
            return 0
        if not host_b:
            log("服务器B 所有地址都不可达，本次跳过", "WARN")
            return 0

        servers = cfg["servers"]
        path_a = build_remote_path(servers["A"]["remote"], host_a, remote_root)
        path_b = build_remote_path(servers["B"]["remote"], host_b, remote_root)
        src, dst = (path_a, path_b) if direction == "a-to-b" else (path_b, path_a)

        syncignore = PROJECT_ROOT / (paths.get("syncignore") or ".syncignore")
        if no_exclude:
            exclude_args: List[str] = []
            log("已启用 --no-exclude：本次忽略 .syncignore", "WARN")
        else:
            exclude_args = load_excludes(syncignore, log)

        rclone = find_rclone(cfg)
        write_rclone_config(cfg, host_a, host_b, rclone, log)
        extra = list((cfg.get("rclone") or {}).get("extra_args") or [])

        rclone_action = "sync" if delete_extra else action  # 覆盖复制用 sync，才会删目标多余文件
        cmd = [
            str(rclone),
            rclone_action,  # copy | move | sync
            src,
            dst,
            "--verbose",
            "--log-file",
            str(log_file),
            "--create-empty-src-dirs",
            "--contimeout",
            str(cfg.get("contimeout") or "15s"),
            "--timeout",
            str(cfg.get("timeout") or "5m"),
            "--retries",
            str(int(cfg.get("retries") or 2)),
            "--low-level-retries",
            str(int(cfg.get("low_level_retries") or 3)),
            "--checkers",
            str(int(cfg.get("checkers") or 4)),
            "--transfers",
            str(int(cfg.get("transfers") or 2)),
            "--sftp-skip-links",
        ]
        if delete_extra:
            if force:
                log("已启用 --force：复制覆盖不限制目标端删除数量", "WARN")
            else:
                safety_n = max(int(cfg.get("max_delete_pct") or 25), 25)
                cmd += ["--max-delete", str(safety_n)]
                log(
                    f"复制覆盖未加 --force：最多删除 {safety_n} 个多余文件；要删干净请勾选 Force",
                    "WARN",
                )
        cmd += exclude_args + extra

        log(f"{verb}：{src} → {dst}")
        log("执行: " + " ".join(cmd))
        if dry_run:
            log("dry-run：不真正调用 rclone")
            return 0

        connect_timeout = float(cfg.get("connect_timeout_sec") or 10)
        want_links = cfg_flag_on(cfg, "preserve_links", True)
        want_modes = cfg_flag_on(cfg, "preserve_exec", True)
        src_attrs: Optional[Dict[str, Any]] = None
        # 必须在 rclone 之前记下源端权限/链接。移动成功后源文件会被删掉，
        # 收尾再扫源端会得到 0 条，目标端就会丢掉 +x，git 显示“已修改”。
        if want_links or want_modes:
            try:
                src_attrs = snapshot_source_attrs(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    direction,
                    connect_timeout,
                    log,
                    want_modes=want_modes,
                    want_links=want_links,
                )
            except Exception as exc:
                if action == "move":
                    log(
                        f"移动前无法记录源端文件属性，已取消本次移动，避免删源后无法恢复权限/链接: {exc}",
                        "ERROR",
                    )
                    return 1
                log(f"复制前记录源端属性失败，收尾改回传输后扫描源端: {exc}", "WARN")
                src_attrs = None

        code = run_rclone_process(cmd, log_file, log, progress_callback=progress_callback)
        if code == 0:
            if progress_callback:
                try:
                    progress_callback(
                        {
                            "percent": 100,
                            "phase": "finalize",
                            "text": "传输结束，正在对齐符号链接/可执行权限…",
                        }
                    )
                except Exception:
                    pass
            log(f"rclone {verb}内容已传完，开始收尾（尚未全部结束）…")
            finalize_ok = True
            if delete_extra:
                if not prune_mirror_dest_extras(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    connect_timeout,
                    direction,
                    log,
                ):
                    finalize_ok = False
            # 复制/移动后按源端快照对齐链接与权限；没有快照时退回传输后扫描
            link_mode = "a-wins" if direction == "a-to-b" else "b-wins"
            pre_links = None
            pre_modes = None
            if src_attrs is not None:
                pre_links = src_attrs.get("links")
                pre_modes = src_attrs.get("modes")
            if want_links:
                if not reconcile_symlinks(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    connect_timeout,
                    link_mode,
                    log,
                    mirror=direction,
                    prelisted_links=pre_links,
                ):
                    finalize_ok = False
            if want_modes:
                if not reconcile_executable_bits(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    connect_timeout,
                    log,
                    mirror=direction,
                    prelisted_modes=pre_modes,
                ):
                    finalize_ok = False
            if not finalize_ok:
                log(f"{verb}的文件已传输，但收尾（删多余/链接/权限）失败，本次不算全部完成", "ERROR")
                return 1
            log(f"{verb}全部完成 ✔（含收尾）")
            if progress_callback:
                try:
                    progress_callback({"percent": 100, "phase": "done", "text": "全部完成"})
                except Exception:
                    pass
        else:
            diagnose_failure(
                log_file,
                code,
                int(cfg.get("max_delete_pct") or 25),
                PROJECT_ROOT,
                log,
                path=subpath or None,
                mirror=direction,  # a-to-b / b-to-a，便于生成 Force 命令
            )
        return code
    except Exception as exc:
        log(f"脚本异常: {exc}", "ERROR")
        return 1
    finally:
        lock.release()


def run_sync(
    force: bool = False,
    resync: bool = False,
    dry_run: bool = False,
    path: Optional[str] = None,
    conflict: Optional[str] = None,
    mirror: Optional[str] = None,
    no_exclude: bool = False,
    log_callback=None,
    progress_callback=None,
) -> int:
    cfg = load_config()
    os_name = detect_os()
    paths = cfg.get("paths") or {}
    log_dir = PROJECT_ROOT / (paths.get("log_dir") or "logs")
    log_file = log_dir / f"bisync-{datetime.now():%Y%m%d}.log"
    log = make_logger(log_file, callback=log_callback)

    try:
        mirror_mode = normalize_mirror(mirror)
    except ValueError as exc:
        log(str(exc), "ERROR")
        return 2

    conflict_mode = (conflict or cfg.get("conflict_mode") or "newer").strip().lower()
    sync_dir = cfg.get("sync_dir") or "sync"
    try:
        subpath = normalize_subpath(path)
        remote_root = join_sync_path(sync_dir, subpath)
    except ValueError as exc:
        log(str(exc), "ERROR")
        return 2
    max_delete = int(cfg.get("max_delete_pct") or 25)
    connect_timeout = float(cfg.get("connect_timeout_sec") or 10)

    if mirror_mode and conflict:
        log("已指定 --mirror（强制单向覆盖），忽略 --conflict", "WARN")

    lock = FileLock(log_dir / "bisync.lock")
    if not lock.acquire():
        log("另一个同步实例正在运行，本次跳过", "WARN")
        return 0

    try:
        scope = f"子目录 {subpath}" if subpath else "整仓"
        if mirror_mode == "a-to-b":
            mode_desc = "强制单向 A→B（目标 B 完全变成 A）"
        elif mirror_mode == "b-to-a":
            mode_desc = "强制单向 B→A（目标 A 完全变成 B）"
        else:
            mode_desc = f"双向 bisync，冲突策略 {conflict_mode}"
        log(f"========== 同步开始 (范围: {scope}, 模式: {mode_desc}, OS: {os_name}) ==========")
        if conflict and not mirror_mode:
            log(f"本次冲突策略由命令行覆盖: {conflict_mode}（config.json 默认仍是 {cfg.get('conflict_mode') or 'newer'}）")
        if mirror_mode:
            log(
                "警告：单向覆盖会让目标端多出来的文件被删除。"
                "未加 --force 时有个数上限；要删干净请加 -ForceLargeDelete。"
                "完成后若还要日常双向同步，建议对该路径再 --resync。",
                "WARN",
            )

        servers = cfg["servers"]
        server_a = servers["A"]
        server_b = servers["B"]

        host_a = pick_reachable_host(
            server_a.get("label") or "A",
            list(server_a.get("hosts") or []),
            int(server_a.get("port") or 22),
            connect_timeout,
            log,
        )
        if not host_a:
            log(f"服务器A 所有地址都不可达 ({', '.join(server_a.get('hosts') or [])})，本次跳过", "WARN")
            return 0

        host_b = pick_reachable_host(
            server_b.get("label") or "B",
            list(server_b.get("hosts") or []),
            int(server_b.get("port") or 22),
            connect_timeout,
            log,
        )
        if not host_b:
            log(f"服务器B 所有地址都不可达 ({', '.join(server_b.get('hosts') or [])})，本次跳过", "WARN")
            return 0

        path_a = build_remote_path(server_a["remote"], host_a, remote_root)
        path_b = build_remote_path(server_b["remote"], host_b, remote_root)

        state_dir = bisync_state_dir()
        state_dir.mkdir(parents=True, exist_ok=True)
        clear_stale_rclone_locks(state_dir, log)

        syncignore = PROJECT_ROOT / (paths.get("syncignore") or ".syncignore")
        if no_exclude:
            exclude_args: List[str] = []
            log("已启用 --no-exclude：本次忽略 .syncignore，不做过滤（完整镜像）", "WARN")
        else:
            exclude_args = load_excludes(syncignore, log)

        rclone = find_rclone(cfg)
        # 每次同步前按配置写入认证（支持无 key、仅密码）
        write_rclone_config(cfg, host_a, host_b, rclone, log)
        extra = list((cfg.get("rclone") or {}).get("extra_args") or [])

        # 注意：bisync 的 --max-delete 是「百分比」；rclone sync 的 --max-delete 是「文件个数」
        common_transfer = [
            "--verbose",
            "--log-file",
            str(log_file),
            "--create-empty-src-dirs",
            "--contimeout",
            str(cfg.get("contimeout") or "15s"),
            "--timeout",
            str(cfg.get("timeout") or "5m"),
            "--retries",
            str(int(cfg.get("retries") or 2)),
            "--low-level-retries",
            str(int(cfg.get("low_level_retries") or 3)),
            "--checkers",
            str(int(cfg.get("checkers") or 4)),
            "--transfers",
            str(int(cfg.get("transfers") or 2)),
            # 不要用 --links（会变成 .rclonelink 文本，不是 Linux 真链接）
            # 不要用 --copy-links（会把目标内容展开拷贝，更糟）
            "--sftp-skip-links",
        ]
        log(
            "已开启保留符号链接策略：rclone 跳过跟随链接；"
            "同步后再用 SSH 对齐真实 symlink 与可执行权限。"
            "若刚升级且以前跟丢过链接，建议对本范围执行一次 -Resync。",
            "WARN",
        )

        force_args: List[str] = []
        if mirror_mode:
            if force:
                # sync 默认不限制删除；强制单向时不要加 --max-delete
                log("已启用 --force：单向覆盖不限制目标端删除数量（多余文件会删光）", "WARN")
            else:
                safety_n = max(int(max_delete), 25)
                common_transfer += ["--max-delete", str(safety_n)]
                log(
                    f"单向覆盖未加 --force：最多删除 {safety_n} 个多余文件；"
                    f"要删干净请加 -ForceLargeDelete",
                    "WARN",
                )
        else:
            common_transfer += ["--max-delete", str(max_delete)]
            if force:
                force_args = ["--force"]
                log(f"已启用 --force：允许超过 --max-delete {max_delete}% 的大批量删除", "WARN")

        if mirror_mode:
            src, dst = (path_a, path_b) if mirror_mode == "a-to-b" else (path_b, path_a)
            src_label, dst_label = ("A", "B") if mirror_mode == "a-to-b" else ("B", "A")
            log(f"强制覆盖：源=服务器{src_label} ({src}) → 目标=服务器{dst_label} ({dst})")
            cmd = [str(rclone), "sync", src, dst] + common_transfer + exclude_args + extra
        else:
            try:
                c_args = conflict_args(conflict_mode)
            except ValueError as exc:
                log(str(exc), "ERROR")
                return 2

            has_ok = any(state_dir.glob("*.path1.lst"))
            has_err = any(state_dir.glob("*.path1.lst-err"))
            # 指定子目录时，整仓状态不能复用；首次对该路径同步强制 --resync
            need_resync = resync or (not has_ok) or bool(subpath)
            resync_args: List[str] = []
            if need_resync:
                if subpath and not resync:
                    log(f"指定子目录同步：对该路径执行 --resync（只影响 {remote_root}）", "WARN")
                elif has_err and not resync:
                    log("上次同步致命失败（状态文件为 .lst-err），按 rclone 要求执行 --resync 恢复；这不是真正的首次运行", "WARN")
                elif not has_ok:
                    log("未找到 bisync 成功状态（*.path1.lst），执行 --resync 建立基准", "WARN")
                else:
                    log("按参数强制执行 --resync", "WARN")
                # 必须同时带 --resync-mode：裸 --resync 固定偏 Path1(A)，会无视 b-wins
                resync_args = ["--resync"] + resync_mode_args(conflict_mode)
                log(f"resync 偏好与冲突策略一致: {conflict_mode} → {' '.join(resync_args)}")

            cmd = [
                str(rclone),
                "bisync",
                path_a,
                path_b,
            ]
            # 整仓保留 --check-access；子目录通常没有 RCLONE_TEST，跳过以免误失败
            if subpath:
                log("子目录同步：已跳过 --check-access（子路径通常无 RCLONE_TEST）")
            else:
                cmd.append("--check-access")
            cmd += [
                "--resilient",
                "--recover",
            ] + common_transfer + force_args + exclude_args + c_args + resync_args + extra

        log("执行: " + " ".join(cmd))
        if dry_run:
            log("dry-run：不真正调用 rclone")
            return 0

        want_links = cfg_flag_on(cfg, "preserve_links", True)
        want_modes = cfg_flag_on(cfg, "preserve_exec", True)
        pre_modes_a: Optional[Dict[str, str]] = None
        pre_modes_b: Optional[Dict[str, str]] = None
        pre_links: Optional[Dict[str, Tuple[str, float]]] = None
        # 双向/镜像也在传输前记下权限。rclone 写文件会丢掉原来的 mode。
        if want_modes or (want_links and mirror_mode):
            try:
                if mirror_mode:
                    snap = snapshot_source_attrs(
                        cfg,
                        host_a,
                        host_b,
                        remote_root,
                        mirror_mode,
                        connect_timeout,
                        log,
                        want_modes=want_modes,
                        want_links=want_links,
                    )
                    pre_modes_a = snap.get("modes") if mirror_mode == "a-to-b" else None
                    pre_modes_b = snap.get("modes") if mirror_mode == "b-to-a" else None
                    pre_links = snap.get("links")
                elif want_modes:
                    pre_modes_a, pre_modes_b = snapshot_both_modes(
                        cfg, host_a, host_b, remote_root, connect_timeout, log
                    )
            except Exception as exc:
                log(
                    f"同步前无法记录文件属性，已取消本次同步，避免传完后补不回权限: {exc}",
                    "ERROR",
                )
                return 1

        code = run_rclone_process(cmd, log_file, log, progress_callback=progress_callback)
        if code == 0:
            if progress_callback:
                try:
                    progress_callback(
                        {
                            "percent": 100,
                            "phase": "finalize",
                            "text": "rclone 已结束，正在对齐目录树/链接/权限（收尾）…",
                        }
                    )
                except Exception:
                    pass
            log("rclone 内容同步已结束，开始收尾（对齐目录树/链接/权限；此时尚未全部完成）…")
            finalize_ok = True
            if mirror_mode:
                log(
                    "单向覆盖的内容传输已完成。收尾结束后若还要日常双向同步，请加 --resync 重建基准。",
                    "WARN",
                )
                # 排除规则会留下目标端多出来的空壳目录；镜像要求目录树与源端一致
                if not prune_mirror_dest_extras(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    connect_timeout,
                    mirror_mode,
                    log,
                ):
                    finalize_ok = False
            # rclone SFTP 既不能可靠保留真 symlink，也不能写 mode；
            # 内容同步成功后用 SSH 把链接和权限对齐。
            if want_links:
                link_mode = conflict_mode
                if mirror_mode == "a-to-b":
                    link_mode = "a-wins"
                elif mirror_mode == "b-to-a":
                    link_mode = "b-wins"
                if not reconcile_symlinks(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    connect_timeout,
                    link_mode,
                    log,
                    mirror=mirror_mode,
                    prelisted_links=pre_links if mirror_mode else None,
                ):
                    finalize_ok = False
            else:
                log("已关闭 preserve_links，跳过符号链接对齐")

            if want_modes:
                if not reconcile_executable_bits(
                    cfg,
                    host_a,
                    host_b,
                    remote_root,
                    connect_timeout,
                    log,
                    mirror=mirror_mode,
                    prelisted_modes=(pre_modes_a if mirror_mode == "a-to-b" else pre_modes_b)
                    if mirror_mode
                    else None,
                    prelisted_modes_a=None if mirror_mode else pre_modes_a,
                    prelisted_modes_b=None if mirror_mode else pre_modes_b,
                    # b-wins / a-wins：两边都有的文件，权限也以赢的一边为准
                    prefer={"a-wins": "a", "b-wins": "b"}.get(conflict_mode, ""),
                ):
                    finalize_ok = False
            else:
                log("已关闭 preserve_exec，跳过可执行权限对齐")
            if not finalize_ok:
                log("文件内容已同步，但收尾（删多余/链接/权限）失败，本次不算全部完成", "ERROR")
                return 1
            log("同步全部完成 ✔（含收尾，进程将退出）")
            if progress_callback:
                try:
                    progress_callback(
                        {"percent": 100, "phase": "done", "text": "全部完成"}
                    )
                except Exception:
                    pass
        else:
            diagnose_failure(
                log_file,
                code,
                max_delete,
                PROJECT_ROOT,
                log,
                path=subpath or None,
                mirror=mirror_mode or None,
            )
        return code
    except Exception as exc:
        log(f"脚本异常: {exc}", "ERROR")
        return 1
    finally:
        lock.release()


CRON_MARK = "# sync2linuxs-bisync"


def server_has_auth(server: Dict[str, Any]) -> str:
    """返回 'key' / 'password' / ''（未配置）。"""
    key = (server.get("key_file") or "").strip()
    if key and expand_path(key).exists():
        return "key"
    if (server.get("password") or "").strip() or (server.get("pass_obscured") or "").strip():
        return "password"
    return ""


def install_unix_cron(sync_sh: Path, times: List[str], log) -> None:
    """按 schedule.times 写入用户 crontab（用标记行可重复部署覆盖）。"""
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    new_lines: List[str] = []
    for t in times:
        t = str(t).strip()
        if ":" not in t:
            raise ValueError(f"schedule.times 格式应为 HH:MM，收到: {t}")
        hh_s, mm_s = t.split(":", 1)
        hh, mm = int(hh_s), int(mm_s)
        new_lines.append(
            f'{mm} {hh} * * * cd "{PROJECT_ROOT}" && "{sync_sh}" '
            f'>> "{log_dir / "cron.log"}" 2>&1 {CRON_MARK}'
        )

    proc = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=False)
    existing = proc.stdout.splitlines() if proc.returncode == 0 else []
    kept = [ln for ln in existing if CRON_MARK not in ln]
    final = kept + new_lines
    body = "\n".join(final) + "\n"
    put = subprocess.run(["crontab", "-"], input=body, text=True, capture_output=True, check=False)
    if put.returncode != 0:
        raise RuntimeError(f"写入 crontab 失败: {put.stderr or put.stdout}")
    log(f"✓ cron 已设置；每天 {', '.join(str(x) for x in times)}")


def run_deploy(skip_cron: bool = False) -> int:
    """
    一键部署（macOS / Linux 主路径；Windows 也可用，但计划任务请用 deploy.ps1）。
    步骤：检查配置与认证 → rclone → 连通性 → 写配置 → 首次 resync → 装 cron。
    """
    os_name = detect_os()
    log_dir = PROJECT_ROOT / "logs"
    log = make_logger(log_dir / f"deploy-{datetime.now():%Y%m%d-%H%M%S}.log")

    print("")
    print("=" * 70)
    print(f" 双服务器目录同步 - {os_name} 一键部署（配置: config.json）")
    print("=" * 70)
    print("")

    if not CONFIG_PATH.exists():
        if EXAMPLE_CONFIG_PATH.exists():
            CONFIG_PATH.write_text(EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            log("已从 config.example.json 生成 config.json，请先按本机修改后再重新运行 deploy。", "WARN")
            return 1
        log("缺少 config.json", "ERROR")
        return 1

    cfg = load_config()
    servers = cfg["servers"]
    sync_dir = cfg.get("sync_dir") or "sync"
    connect_timeout = float(cfg.get("connect_timeout_sec") or 10)
    times = list((cfg.get("schedule") or {}).get("times") or ["09:20", "18:00"])

    try:
        log("检查 / 自动安装 rclone…")
        rclone = find_rclone(cfg)
        log(f"✓ rclone: {rclone}")

        log("[步骤 1/5] 检查连通性与认证配置")
        for side in ("A", "B"):
            srv = servers[side]
            mode = server_has_auth(srv)
            if not mode:
                log(f"服务器 {side} 未配置认证：请在 config.json 填写 key_file 或 password", "ERROR")
                return 1
            log(f"✓ 服务器 {side} 将使用 {'SSH 私钥' if mode == 'key' else '密码登录'}")

        host_a = pick_reachable_host(
            servers["A"].get("label") or "A",
            list(servers["A"].get("hosts") or []),
            int(servers["A"].get("port") or 22),
            connect_timeout,
            log,
        )
        host_b = pick_reachable_host(
            servers["B"].get("label") or "B",
            list(servers["B"].get("hosts") or []),
            int(servers["B"].get("port") or 22),
            connect_timeout,
            log,
        )
        if not host_a or not host_b:
            log("两端需至少各有一个可达 IP", "ERROR")
            return 1

        log("[步骤 2/5] 写入 rclone 配置并探测远端")
        write_rclone_config(cfg, host_a, host_b, rclone, log)
        for side, host in (("A", host_a), ("B", host_b)):
            remote = servers[side]["remote"]
            proc = subprocess.run([str(rclone), "lsd", f"{remote}:"], capture_output=True, text=True)
            if proc.returncode != 0:
                log(f"rclone 连 {side} 失败（检查用户名/密钥或密码）: {proc.stderr or proc.stdout}", "ERROR")
                return 1
            log(f"✓ rclone {side} OK")
            subprocess.run(
                [str(rclone), "mkdir", f"{remote}:{sync_dir}"],
                capture_output=True,
                text=True,
                check=False,
            )
        log("✓ 远端同步目录就绪")

        log("[步骤 3/5] 首次同步 (--resync)")
        state = bisync_state_dir()
        if state.exists():
            for child in state.iterdir():
                try:
                    if child.is_file() or child.is_symlink():
                        child.unlink(missing_ok=True)
                    elif child.is_dir():
                        import shutil

                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    pass
        code = run_sync(resync=True)
        if code != 0:
            log("首次同步失败，见 logs/", "ERROR")
            return code
        log("✓ 首次同步完成")

        log("[步骤 4/5] 安装定时任务")
        if os_name == "windows":
            log("Windows 请用 scripts/windows/deploy.ps1 注册计划任务（本命令不改 Task Scheduler）", "WARN")
            if not skip_cron:
                log("已跳过 cron；Windows 用 deploy.ps1 完成第 4 步即可", "WARN")
        elif skip_cron:
            log("已按参数跳过 cron 安装", "WARN")
        else:
            sync_sh = PROJECT_ROOT / "scripts" / os_name / "sync.sh"
            if not sync_sh.exists():
                log(f"找不到入口脚本: {sync_sh}", "ERROR")
                return 1
            try:
                sync_sh.chmod(sync_sh.stat().st_mode | 0o111)
            except OSError:
                pass
            install_unix_cron(sync_sh, times, log)

        log("[步骤 5/5] 验证")
        if os_name != "windows" and not skip_cron:
            proc = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=False)
            if CRON_MARK not in (proc.stdout or ""):
                log("cron 写入后未找到标记行", "ERROR")
                return 1
            log("✓ crontab 中已有同步任务")

        force_hint = PROJECT_ROOT / "scripts" / os_name / (
            "sync-force.ps1" if os_name == "windows" else "sync-force.sh"
        )
        sync_hint = PROJECT_ROOT / "scripts" / os_name / (
            "sync.ps1" if os_name == "windows" else "sync.sh"
        )
        print("")
        print("=" * 70)
        print(" 部署完成。以后改 IP/策略/目录：只编辑项目根目录 config.json")
        print("=" * 70)
        print(f"手动同步:  {sync_hint}")
        print(f"强制删除:  {force_hint}")
        print(f"配置文件:  {CONFIG_PATH}")
        if os_name != "windows" and not skip_cron:
            print(f"定时任务:  crontab -l   （含标记 {CRON_MARK}）")
        return 0
    except Exception as exc:
        log(f"部署失败: {exc}", "ERROR")
        return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="跨平台 rclone bisync 同步（读 config.json）")
    parser.add_argument("--force", action="store_true", help="允许大批量删除（rclone --force）")
    parser.add_argument("--resync", action="store_true", help="强制 --resync")
    parser.add_argument("--dry-run", action="store_true", help="只探测并打印命令")
    parser.add_argument(
        "--path",
        action="append",
        default=None,
        help="只同步 sync 下的子目录；可重复或逗号分隔，例如 --path ops --path x509 或 --path ops,x509",
    )
    parser.add_argument(
        "--conflict",
        choices=["keep-both", "newer", "a-wins", "b-wins"],
        default=None,
        help="双向同步时：冲突以谁为准（a-wins=A，b-wins=B）。若要整目录强制覆盖请用 --mirror",
    )
    parser.add_argument(
        "--mirror",
        default="",
        help="强制单向覆盖整目录：a-to-b（A→B，B完全变成A）或 b-to-a（B→A）。可与 --path 联用",
    )
    parser.add_argument(
        "--no-exclude",
        action="store_true",
        help="忽略 .syncignore，本次不做排除过滤（常与 --mirror 联用做完整镜像）",
    )
    parser.add_argument(
        "--transfer",
        default="",
        help="单向复制/移动：copy-a-to-b / copy-b-to-a / move-a-to-b / move-b-to-a",
    )
    parser.add_argument(
        "--delete-extra",
        action="store_true",
        help="配合 --transfer copy-*：删除目标端源端没有的多余文件（类似覆盖）",
    )
    parser.add_argument("--gui", action="store_true", help="打开图形界面（双目录浏览与操作）")
    parser.add_argument("--show-config", action="store_true", help="打印解析后的配置并退出")
    parser.add_argument("--deploy", action="store_true", help="一键部署（检查/写配置/首次同步/装 cron）")
    parser.add_argument("--skip-cron", action="store_true", help="配合 --deploy：不写 crontab")
    parser.add_argument(
        "--write-rclone-config",
        action="store_true",
        help="只根据 config.json 写入 rclone.conf（用当前可达 IP）后退出",
    )
    args = parser.parse_args(argv)

    if args.gui:
        from gui import main as gui_main

        return int(gui_main() or 0)

    if args.deploy:
        return run_deploy(skip_cron=args.skip_cron)

    if args.show_config:
        cfg = load_config()
        # 不把明文密码打到终端
        safe = json.loads(json.dumps(cfg))
        for side in ("A", "B"):
            srv = (safe.get("servers") or {}).get(side) or {}
            if srv.get("password"):
                srv["password"] = "***"
        print(json.dumps(safe, ensure_ascii=False, indent=2))
        print(f"OS={detect_os()} rclone={find_rclone(cfg)} state={bisync_state_dir()} conf={rclone_config_path()}")
        return 0

    if args.write_rclone_config:
        cfg = load_config()
        log = make_logger(PROJECT_ROOT / "logs" / f"bisync-{datetime.now():%Y%m%d}.log")
        rclone = find_rclone(cfg)
        a = cfg["servers"]["A"]
        b = cfg["servers"]["B"]
        ha = pick_reachable_host(a.get("label") or "A", list(a.get("hosts") or []), int(a.get("port") or 22), float(cfg.get("connect_timeout_sec") or 10), log)
        hb = pick_reachable_host(b.get("label") or "B", list(b.get("hosts") or []), int(b.get("port") or 22), float(cfg.get("connect_timeout_sec") or 10), log)
        if not ha or not hb:
            log("两端需至少各有一个可达 IP", "ERROR")
            return 1
        write_rclone_config(cfg, ha, hb, rclone, log)
        return 0

    path_list = parse_path_list(args.path)
    final_code = 0
    transfer_mode = (args.transfer or "").strip()
    for idx, one_path in enumerate(path_list):
        if len(path_list) > 1 and one_path:
            # 多目录时在各自 run_sync 日志里也会写范围；这里给终端一个总览提示
            print(f"[INFO] ({idx + 1}/{len(path_list)}) 同步子目录: {one_path}")
        if transfer_mode:
            if args.mirror:
                print("[WARN] 已指定 --transfer，忽略 --mirror")
            code = run_transfer(
                transfer=transfer_mode,
                dry_run=args.dry_run,
                path=one_path,
                no_exclude=args.no_exclude,
                delete_extra=args.delete_extra,
                force=args.force,
            )
        else:
            code = run_sync(
                force=args.force,
                resync=args.resync,
                dry_run=args.dry_run,
                path=one_path,
                conflict=args.conflict,
                mirror=args.mirror or None,
                no_exclude=args.no_exclude,
            )
        if code:
            final_code = code
    return final_code


if __name__ == "__main__":
    sys.exit(main())
