"""SSH/SCP：支持密钥或用户名密码（密码走 paramiko，密钥也可走 paramiko）。"""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path
from typing import Any

import paramiko


class SSHError(RuntimeError):
    def __init__(self, message: str, *, stdout: str = "", stderr: str = "", code: int | None = None):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr
        self.code = code


def remote_spec(host: dict[str, Any]) -> str:
    user = host.get("user") or ""
    addr = host["host"]
    return f"{user}@{addr}" if user else addr


def _connect(host: dict[str, Any], connect_timeout: int) -> paramiko.SSHClient:
    addr = host.get("host")
    if not addr:
        raise SSHError("host 配置缺少 host 地址")
    user = host.get("user") or ""
    if not user:
        raise SSHError(f"{addr} 未配置 user")
    port = int(host.get("port") or 22)
    password = host.get("password")
    if password is not None:
        password = str(password)
    identity = (host.get("identity") or "").strip()

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    kwargs: dict[str, Any] = {
        "hostname": addr,
        "port": port,
        "username": user,
        "timeout": connect_timeout,
        "allow_agent": True,
        "look_for_keys": not bool(identity or password),
    }
    if password:
        kwargs["password"] = password
        kwargs["look_for_keys"] = False
        kwargs["allow_agent"] = False
    if identity:
        kwargs["key_filename"] = identity
        kwargs["look_for_keys"] = False

    try:
        client.connect(**kwargs)
    except paramiko.AuthenticationException as e:
        how = "密码" if password else ("密钥 " + identity if identity else "默认密钥/ssh-agent")
        raise SSHError(
            f"SSH 认证失败 @ {user}@{addr}:{port}（当前方式: {how}）。"
            f"请检查 config.json 的 password / identity，或按 README 配置免密密钥。"
        ) from e
    except (socket.timeout, TimeoutError) as e:
        raise SSHError(f"SSH 连接超时 @ {user}@{addr}:{port}") from e
    except Exception as e:
        raise SSHError(f"SSH 连接失败 @ {user}@{addr}:{port}: {e}") from e
    return client


def run_ssh(
    host: dict[str, Any],
    remote_command: str,
    *,
    connect_timeout: int = 12,
    command_timeout: int = 120,
) -> dict[str, Any]:
    client = _connect(host, connect_timeout)
    try:
        _stdin, stdout, stderr = client.exec_command(remote_command, timeout=command_timeout)
        # channel timeout for read
        chan = stdout.channel
        chan.settimeout(command_timeout)
        out_b = stdout.read()
        err_b = stderr.read()
        code = chan.recv_exit_status()
        out = out_b.decode("utf-8", errors="replace")
        err = err_b.decode("utf-8", errors="replace")
    except Exception as e:
        client.close()
        raise SSHError(
            f"SSH 执行失败 @ {remote_spec(host)}: {remote_command}: {e}",
            code=None,
        ) from e
    finally:
        try:
            client.close()
        except Exception:
            pass

    result = {
        "ok": code == 0,
        "code": code,
        "stdout": out,
        "stderr": err,
        "host": remote_spec(host),
        "command": remote_command,
    }
    if code != 0:
        raise SSHError(
            f"SSH 命令失败 (exit {code}) @ {remote_spec(host)}: {remote_command}",
            stdout=out,
            stderr=err,
            code=code,
        )
    return result


def probe_ssh(host: dict[str, Any], *, connect_timeout: int = 12) -> dict[str, Any]:
    try:
        r = run_ssh(
            host,
            "echo DEV_HUB_OK; hostname; whoami",
            connect_timeout=connect_timeout,
            command_timeout=connect_timeout + 5,
        )
        return {
            "ok": True,
            "host": remote_spec(host),
            "detail": (r["stdout"] or "").strip(),
            "auth": "password" if host.get("password") else ("key" if host.get("identity") else "agent/default"),
        }
    except SSHError as e:
        return {
            "ok": False,
            "host": remote_spec(host),
            "error": str(e),
            "stderr": e.stderr,
            "stdout": e.stdout,
        }


def scp_get(
    host: dict[str, Any],
    remote_path: str,
    local_path: Path,
    *,
    connect_timeout: int = 12,
    command_timeout: int = 300,
) -> None:
    local_path.parent.mkdir(parents=True, exist_ok=True)
    client = _connect(host, connect_timeout)
    try:
        sftp = client.open_sftp()
        try:
            sftp.get(remote_path, str(local_path))
        finally:
            sftp.close()
    except Exception as e:
        raise SSHError(f"SFTP 下载失败: {remote_spec(host)}:{remote_path} -> {local_path}: {e}") from e
    finally:
        client.close()


def scp_put(
    host: dict[str, Any],
    local_path: Path,
    remote_path: str,
    *,
    connect_timeout: int = 12,
    command_timeout: int = 300,
) -> None:
    if not local_path.is_file():
        raise SSHError(f"本地文件不存在: {local_path}")
    client = _connect(host, connect_timeout)
    try:
        sftp = client.open_sftp()
        try:
            # 确保远端目录存在（简单处理：忽略失败）
            remote_dir = str(Path(remote_path).parent).replace("\\", "/")
            if remote_dir and remote_dir not in (".", "/"):
                try:
                    sftp.stat(remote_dir)
                except OSError:
                    # 逐级创建
                    parts = remote_dir.strip("/").split("/")
                    cur = ""
                    for p in parts:
                        cur += "/" + p
                        try:
                            sftp.stat(cur)
                        except OSError:
                            try:
                                sftp.mkdir(cur)
                            except OSError:
                                pass
            sftp.put(str(local_path), remote_path)
        finally:
            sftp.close()
    except Exception as e:
        raise SSHError(f"SFTP 上传失败: {local_path} -> {remote_spec(host)}:{remote_path}: {e}") from e
    finally:
        client.close()


def transfer_b_to_c(
    host_b: dict[str, Any],
    path_b: str,
    host_c: dict[str, Any],
    path_c: str,
    *,
    connect_timeout: int = 12,
    command_timeout: int = 300,
) -> dict[str, Any]:
    """A 中转：B → 本机临时文件 → C（不依赖 B↔C 互通）。"""
    with tempfile.TemporaryDirectory(prefix="dev_hub_") as td:
        local = Path(td) / "artifact.bin"
        scp_get(host_b, path_b, local, connect_timeout=connect_timeout, command_timeout=command_timeout)
        size = local.stat().st_size
        scp_put(host_c, local, path_c, connect_timeout=connect_timeout, command_timeout=command_timeout)
    return {
        "ok": True,
        "from": f"{remote_spec(host_b)}:{path_b}",
        "to": f"{remote_spec(host_c)}:{path_c}",
        "bytes": size,
    }
