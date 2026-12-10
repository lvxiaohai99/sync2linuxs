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


# 脚本在 scripts/，项目根目录上一级
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.json"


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


def make_logger(log_file: Path):
    log_file.parent.mkdir(parents=True, exist_ok=True)

    def log(msg: str, level: str = "INFO") -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level:<5}] {msg}"
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(line)

    return log


def diagnose_failure(log_file: Path, code: int, max_delete: int, project_root: Path, log) -> None:
    """根据 rclone ERROR/NOTICE 行给出人话提示。"""
    err_lines: List[str] = []
    if log_file.exists():
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        err_lines = [ln for ln in lines[-120:] if " ERROR:" in ln or " NOTICE:" in ln]
    err_text = "\n".join(err_lines)

    if "too many deletes" in err_text or "max-delete threshold reached" in err_text:
        os_name = detect_os()
        if "max-delete threshold reached" in err_text:
            # rclone sync：--max-delete 是文件个数
            tip = (
                f'./sync.ps1 -Path <目录> -Mirror a-to-b -ForceLargeDelete'
                if os_name == "windows"
                else './sync.sh --path <目录> --mirror a-to-b --force'
            )
            log("单向覆盖中止：删除个数达到上限（sync 的 --max-delete 是「个数」不是百分比）。", "WARN")
            print("")
            print("=" * 60)
            print("  单向覆盖删除保护触发")
            print("=" * 60)
            print("请确认要用源端覆盖目标端后执行：")
            print(f"  {tip}")
            print("=" * 60)
        else:
            if os_name == "windows":
                force_cmd = (
                    f'powershell -ExecutionPolicy Bypass -File '
                    f'"{project_root / "scripts" / "windows" / "sync-force.ps1"}"'
                )
            elif os_name == "macos":
                force_cmd = f'"{project_root / "scripts" / "macos" / "sync-force.sh"}"'
            else:
                force_cmd = f'"{project_root / "scripts" / "linux" / "sync-force.sh"}"'
            log(f"同步已安全中止：触发 --max-delete {max_delete}% 删除保护。两端都未按这次计划改动。", "WARN")
            print("")
            print("=" * 60)
            print("  删除保护已触发（too many deletes）")
            print("=" * 60)
            print("若确认就是要大删、另一端也要跟上，请手动执行：")
            print(f"  {force_cmd}")
            print("=" * 60)
            log(f"手动强制同步命令: {force_cmd}", "WARN")
    elif "prior lock file found" in err_text:
        log("同步失败：存在 bisync 锁文件。若无其他同步在跑，重新执行会尝试清除僵死锁。", "ERROR")
    elif "is a file not a directory" in err_text or "partial file rename" in err_text:
        log(f"同步致命失败（退出码 {code}）：路径类型冲突或 *.partial 重命名失败。", "ERROR")
    elif any(x in err_text for x in ("connection lost", "i/o timeout", "couldn't connect SSH", "Dial failed", "wsarecv")):
        log(f"同步失败（退出码 {code}）：SSH/SFTP 断线或超时。下周期重试；可检查多 IP 与网络。", "ERROR")
    elif code in (2, 7):
        log(f"同步中止：rclone 退出码 {code}，未做破坏性操作，下周期重试", "WARN")
    else:
        log(f"同步失败：rclone 退出码 {code}，详见日志", "ERROR")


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
            "",
        ]
        blocks.append("\n".join(lines))

    conf_path.write_text("\n".join(blocks), encoding="utf-8")
    log(f"已更新 rclone 配置: {conf_path}")
    return conf_path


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
) -> Tuple[int, str, str]:
    """
    在远端执行一条命令。优先密钥 + 系统 ssh；密码登录则尝试 paramiko。
    stdin_data 非空时写入远端标准输入（大批量路径请走 stdin，避免 Windows 命令行过长）。
    返回 (exit_code, stdout, stderr)。
    """
    user = (server.get("user") or "").strip()
    port = int(server.get("port") or 22)
    key = (server.get("key_file") or "").strip()
    password = (server.get("password") or "").strip()
    label = server.get("label") or server.get("remote") or "?"
    key_path = expand_path(key) if key else None
    # Windows 默认 GBK 读管道会炸；统一按 UTF-8，坏字节替换掉
    run_kw = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "check": False,
    }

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
            f"{user}@{host}",
            remote_cmd,
        ]
        proc = subprocess.run(
            cmd,
            input=stdin_data if stdin_data is not None else None,
            **run_kw,
        )
        return int(proc.returncode), proc.stdout or "", proc.stderr or ""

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
            stdin, stdout, stderr = client.exec_command(remote_cmd, timeout=600)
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
    """列出远端 remote_root 下「用户可执行」的相对路径（不含 .git/objects）。"""
    root = remote_root.strip("/")
    # 命令很短；大量路径走 stdout，不再塞进 argv
    script = (
        f'cd "$HOME/{root}" 2>/dev/null || exit 0; '
        f"find . -type f -perm -u=x ! -path '*/.git/objects/*' -print 2>/dev/null "
        f"| sed 's|^\\./||' | sed '/^$/d'"
    )
    code, out, err = ssh_exec(
        server, host, _remote_bash(script), connect_timeout, log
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
    在远端对给定相对路径 chmod u+x，并再给常见脚本后缀补一次可执行位。
    路径列表经 SSH stdin 传入，避免 Windows「文件名或扩展名太长」(WinError 206)。
    """
    root = remote_root.strip("/")
    payload = "\n".join(sorted(p for p in rel_paths if p and "\n" not in p and "\x00" not in p))
    # 远端：先读 stdin 路径列表，再对 *.sh 等兜底。命令行本身很短。
    # 注意：路径列表走 stdin；这里命令行保持短。find 用进程替换，避免管道子 shell 弄丢计数。
    remote_cmd = _remote_bash(
        f"""
set +e
cd "$HOME/{root}" || exit 1
n=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  [ -f "$f" ] || continue
  chmod u+x -- "$f" 2>/dev/null && n=$((n+1))
done
while IFS= read -r f; do
  [ -n "$f" ] || continue
  chmod u+x -- "$f" 2>/dev/null && n=$((n+1))
done < <(find . -type f \\( -name '*.sh' -o -name '*.bash' -o -name '*.zsh' -o -name '*.ksh' -o -name '*.command' \\) ! -path '*/.git/objects/*' ! -perm -u=x -print 2>/dev/null | sed 's|^\\./||')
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
    )
    if code != 0:
        raise RuntimeError(f"chmod 失败 (exit {code}): {err.strip() or out.strip()}")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    try:
        return int(lines[-1]) if lines else 0
    except ValueError:
        return 0


def reconcile_executable_bits(
    cfg: Dict[str, Any],
    host_a: str,
    host_b: str,
    remote_root: str,
    connect_timeout: float,
    log,
) -> None:
    """
    rclone SFTP 不会保留 Unix 可执行位。同步成功后：
    1) 收集 A/B 上已有 +x 的文件，取并集，两边都 chmod u+x（谁有就传给谁）
    2) 再对 *.sh 等脚本后缀做兜底 +x
    """
    servers = cfg["servers"]
    server_a = servers["A"]
    server_b = servers["B"]
    log(f"对齐可执行权限（范围: {remote_root}）…")

    try:
        exec_a = list_remote_executables(server_a, host_a, remote_root, connect_timeout, log)
        exec_b = list_remote_executables(server_b, host_b, remote_root, connect_timeout, log)
    except Exception as exc:
        log(f"读取可执行位失败，已跳过权限对齐: {exc}", "WARN")
        return

    union = exec_a | exec_b
    only_a = exec_a - exec_b
    only_b = exec_b - exec_a
    log(
        f"可执行文件：A={len(exec_a)} B={len(exec_b)} 并集={len(union)}"
        f"（仅 A 有 {len(only_a)}，仅 B 有 {len(only_b)}；另会对 *.sh 等做兜底）"
    )

    try:
        n_a = apply_remote_executables(
            server_a, host_a, remote_root, union, connect_timeout, log
        )
        n_b = apply_remote_executables(
            server_b, host_b, remote_root, union, connect_timeout, log
        )
        log(f"可执行权限已对齐 ✔（A 处理约 {n_a} 次，B 处理约 {n_b} 次）")
    except Exception as exc:
        log(f"写入可执行位失败（文件内容已同步，仅权限可能仍缺 +x）: {exc}", "WARN")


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


def run_sync(
    force: bool = False,
    resync: bool = False,
    dry_run: bool = False,
    path: Optional[str] = None,
    conflict: Optional[str] = None,
    mirror: Optional[str] = None,
    no_exclude: bool = False,
) -> int:
    cfg = load_config()
    os_name = detect_os()
    paths = cfg.get("paths") or {}
    log_dir = PROJECT_ROOT / (paths.get("log_dir") or "logs")
    log_file = log_dir / f"bisync-{datetime.now():%Y%m%d}.log"
    log = make_logger(log_file)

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
            "--links",
        ]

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

        proc = subprocess.run(cmd)
        code = int(proc.returncode)
        if code == 0:
            log("同步完成 ✔")
            if mirror_mode:
                log("单向覆盖完成。若之后还要对该路径做日常双向同步，请加 --resync 重建基准。", "WARN")
            # SFTP 拷贝会丢掉 +x；成功后用 SSH 把两边可执行位对齐
            preserve_exec = cfg.get("preserve_exec", True)
            if preserve_exec is False or str(preserve_exec).strip().lower() in (
                "0",
                "false",
                "no",
                "off",
            ):
                log("已关闭 preserve_exec，跳过可执行权限对齐")
            else:
                reconcile_executable_bits(
                    cfg, host_a, host_b, remote_root, connect_timeout, log
                )
        else:
            diagnose_failure(log_file, code, max_delete, PROJECT_ROOT, log)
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
    parser.add_argument("--show-config", action="store_true", help="打印解析后的配置并退出")
    parser.add_argument("--deploy", action="store_true", help="一键部署（检查/写配置/首次同步/装 cron）")
    parser.add_argument("--skip-cron", action="store_true", help="配合 --deploy：不写 crontab")
    parser.add_argument(
        "--write-rclone-config",
        action="store_true",
        help="只根据 config.json 写入 rclone.conf（用当前可达 IP）后退出",
    )
    args = parser.parse_args(argv)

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
    for idx, one_path in enumerate(path_list):
        if len(path_list) > 1 and one_path:
            # 多目录时在各自 run_sync 日志里也会写范围；这里给终端一个总览提示
            print(f"[INFO] ({idx + 1}/{len(path_list)}) 同步子目录: {one_path}")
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
