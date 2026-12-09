#!/usr/bin/env python3
"""Cross-platform (Windows / macOS / Linux) SSH deploy helper for BenchLab Pro.

Examples:
  python scripts/deploy.py --host 192.168.0.169 --user hoangnv
  python scripts/deploy.py --host 192.168.0.145 --user hoangnv --status
  python scripts/deploy.py --host 192.168.0.169 --stop
  python scripts/deploy.py --host 192.168.0.169 --restart
  python scripts/deploy.py --host 192.168.0.169 --bootstrap
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOST = "192.168.1.43"
DEFAULT_USER = "hoangnv"
DEFAULT_PORT = 58000
DEFAULT_DEST = "C:/BenchLab"

EXCLUDE_DIRS = {".venv", "venv", "runs", "__pycache__", ".git", ".pytest_cache", "tools"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}
EXCLUDE_FILES = {".DS_Store"}


def _http_call(url: str, method: str = "GET", timeout: float = 3.0):
    req = urllib.request.Request(url, method=method, data=(b"{}" if method == "POST" else None))
    if method == "POST":
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _create_archive(archive_path: Path) -> int:
    """Create a clean tar.gz archive of the project using stdlib tarfile (cross-platform)."""
    count = 0

    def _filter(tarinfo: tarfile.TarInfo) -> Optional[tarfile.TarInfo]:
        nonlocal count
        rel = Path(tarinfo.name)
        parts = set(rel.parts)
        if parts & EXCLUDE_DIRS:
            return None
        if rel.name in EXCLUDE_FILES or rel.suffix in EXCLUDE_SUFFIXES:
            return None
        count += 1
        return tarinfo

    with tarfile.open(archive_path, "w:gz") as tar:
        for item in PROJECT_ROOT.iterdir():
            if item.name in EXCLUDE_DIRS or item.name in EXCLUDE_FILES:
                continue
            tar.add(item, arcname=item.name, filter=_filter)
    return count


class SSHTransport:
    """Cross-platform SSH/SCP transport supporting SSH keys, paramiko, or native ssh/scp."""

    def __init__(
        self,
        host: str,
        user: str,
        port: int = 22,
        identity: Optional[str] = None,
        password: Optional[str] = None,
    ) -> None:
        self.host = host
        self.user = user
        self.port = port
        self.identity = identity
        self.password = password or os.environ.get("BENCHLAB_SSH_PASS", "").strip() or None
        self._paramiko = self._try_import_paramiko()

    @staticmethod
    def _try_import_paramiko():
        if not os.environ.get("BENCHLAB_SSH_PASS") and sys.platform != "win32":
            return None
        try:
            import paramiko  # type: ignore

            return paramiko
        except ImportError:
            return None

    def _base_ssh_opts(self) -> list[str]:
        opts = ["-o", "StrictHostKeyChecking=accept-new"]
        if self.identity:
            opts += ["-i", self.identity]
        return opts

    def run(self, remote_cmd: str) -> int:
        if self.password and self._paramiko is not None:
            return self._run_paramiko(remote_cmd)

        if self.password and sys.platform != "win32" and shutil.which("expect"):
            return self._run_ssh_expect(remote_cmd)

        cmd = ["ssh", "-p", str(self.port), *self._base_ssh_opts(), f"{self.user}@{self.host}", remote_cmd]
        if self.password:
            return self._run_with_askpass(cmd)
        return subprocess.call(cmd)

    def upload(self, local_file: Path, remote_path: str) -> int:
        if self.password and self._paramiko is not None:
            return self._upload_paramiko(local_file, remote_path)

        if self.password and sys.platform != "win32" and shutil.which("expect"):
            return self._upload_scp_expect(local_file, remote_path)

        cmd = [
            "scp",
            "-P",
            str(self.port),
            *self._base_ssh_opts(),
            str(local_file),
            f"{self.user}@{self.host}:{remote_path}",
        ]
        if self.password:
            return self._run_with_askpass(cmd)
        return subprocess.call(cmd)

    def _run_with_askpass(self, cmd: list[str]) -> int:
        """Use OpenSSH SSH_ASKPASS_REQUIRE=force (works on Windows/macOS/Linux without paramiko)."""
        with tempfile.TemporaryDirectory(prefix="benchlab_askpass_") as tmpdir:
            if sys.platform == "win32":
                askpass = Path(tmpdir) / "askpass.cmd"
                askpass.write_text(
                    f'@echo off\r\n"{sys.executable}" -c "import os; print(os.environ[\'BENCHLAB_ASKPASS_SECRET\'])"\r\n',
                    encoding="utf-8",
                )
            else:
                askpass = Path(tmpdir) / "askpass.sh"
                askpass.write_text(
                    f'#!/bin/sh\nexec "{sys.executable}" -c "import os; print(os.environ[\'BENCHLAB_ASKPASS_SECRET\'])"\n',
                    encoding="utf-8",
                )
                askpass.chmod(0o700)

            env = dict(
                os.environ,
                SSH_ASKPASS=str(askpass),
                SSH_ASKPASS_REQUIRE="force",
                DISPLAY="benchlab:0",
                BENCHLAB_ASKPASS_SECRET=self.password or "",
            )
            return subprocess.call(cmd, env=env, stdin=subprocess.DEVNULL)

    def _run_paramiko(self, remote_cmd: str) -> int:
        client = self._paramiko.SSHClient()
        client.set_missing_host_key_policy(self._paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self.host,
                port=self.port,
                username=self.user,
                password=self.password,
                key_filename=self.identity,
                timeout=15,
            )
            _, stdout, stderr = client.exec_command(remote_cmd)
            out = stdout.read().decode("utf-8", errors="replace").strip()
            err = stderr.read().decode("utf-8", errors="replace").strip()
            if out:
                print(out)
            if err:
                print(err, file=sys.stderr)
            return stdout.channel.recv_exit_status()
        finally:
            client.close()

    def _upload_paramiko(self, local_file: Path, remote_path: str) -> int:
        client = self._paramiko.SSHClient()
        client.set_missing_host_key_policy(self._paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self.host,
                port=self.port,
                username=self.user,
                password=self.password,
                key_filename=self.identity,
                timeout=15,
            )
            sftp = client.open_sftp()
            sftp.put(str(local_file), remote_path)
            sftp.close()
            return 0
        finally:
            client.close()

    def _run_ssh_expect(self, remote_cmd: str) -> int:
        tcl = (
            "set timeout 60\n"
            f"spawn ssh -p {self.port} -o StrictHostKeyChecking=no {self.user}@{self.host} {json.dumps(remote_cmd)}\n"
            "expect {\n"
            '  "password:" { send -- "$env(BENCHLAB_SSH_PASS)\\r"; exp_continue }\n'
            "  eof\n"
            "}\n"
            "catch wait result\n"
            "exit [lindex $result 3]\n"
        )
        env = dict(os.environ, BENCHLAB_SSH_PASS=self.password or "")
        return subprocess.call(["expect", "-c", tcl], env=env)

    def _upload_scp_expect(self, local_file: Path, remote_path: str) -> int:
        tcl = (
            "set timeout 60\n"
            f"spawn scp -P {self.port} -o StrictHostKeyChecking=no {local_file} {self.user}@{self.host}:{remote_path}\n"
            "expect {\n"
            '  "password:" { send -- "$env(BENCHLAB_SSH_PASS)\\r"; exp_continue }\n'
            "  eof\n"
            "}\n"
            "catch wait result\n"
            "exit [lindex $result 3]\n"
        )
        env = dict(os.environ, BENCHLAB_SSH_PASS=self.password or "")
        return subprocess.call(["expect", "-c", tcl], env=env)


def stop_remote(ssh: SSHTransport, host: str, api_port: int) -> None:
    url = f"http://{host}:{api_port}/api/system/shutdown"
    try:
        _http_call(url, method="POST", timeout=2.5)
        print(f"[OK] Đã gửi lệnh tắt qua HTTP tới {host}:{api_port}")
        time.sleep(1.0)
        return
    except Exception:
        print("[INFO] Server không phản hồi HTTP shutdown, thử taskkill qua SSH...")
    cmd = (
        f'for /f "tokens=5" %a in (\'netstat -aon ^| findstr :{api_port} ^| findstr LISTENING\') '
        "do taskkill /F /PID %a 2>nul & exit /b 0"
    )
    ssh.run(cmd)


def restart_remote(ssh: SSHTransport, host: str, api_port: int, task_name: str) -> None:
    url = f"http://{host}:{api_port}/api/system/restart"
    try:
        _http_call(url, method="POST", timeout=2.5)
        print(f"[OK] Đã gửi lệnh Restart qua HTTP tới {host}:{api_port}")
    except Exception:
        ssh.run(f'schtasks /Run /TN "{task_name}"')
    _wait_health(host, api_port)


def bootstrap_remote(ssh: SSHTransport, dest: str, task_name: str, user: str) -> None:
    win_dest = dest.replace("/", "\\")
    print(f"[BOOTSTRAP] Đang chuẩn bị thư mục {win_dest} và Scheduled Task '{task_name}' trên Windows...")
    cmd = (
        f'if not exist "{win_dest}" mkdir "{win_dest}" && '
        f'powershell -NoProfile -Command "'
        f"$py = (Get-Command python -ErrorAction SilentlyContinue).Source; "
        f"if (-not $py) {{ Write-Warning 'Chua tim thay python trong PATH' }} else {{ Write-Host 'Python:' $py }}"
        f'"'
    )
    rc = ssh.run(cmd)
    if rc != 0:
        sys.exit(rc)

    task_cmd = (
        f'schtasks /Create /TN "{task_name}" '
        f'/TR "cmd.exe /c cd /d {win_dest} && if exist .venv\\Scripts\\python.exe (.venv\\Scripts\\python.exe main.py --remote) else (python main.py --remote)" '
        f'/SC ONCE /ST 00:00 /RL HIGHEST /IT /F'
    )
    print(f"[BOOTSTRAP] Đăng ký Scheduled Task '{task_name}' (quyền Admin cao nhất, Session 1)...")
    rc = ssh.run(task_cmd)
    if rc != 0:
        print("[WARN] Không tạo được Scheduled Task (có thể user SSH chưa có quyền Admin). Bạn có thể tạo thủ công hoặc chạy run_admin.bat.")


def redeploy_remote(
    ssh: SSHTransport,
    host: str,
    api_port: int,
    dest: str,
    task_name: str,
    start_after: bool = True,
) -> None:
    win_dest = dest.replace("/", "\\")
    posix_dest = dest.replace("\\", "/")

    with tempfile.TemporaryDirectory(prefix="benchlab_deploy_") as tmpdir:
        archive = Path(tmpdir) / "benchlab_sync.tar.gz"
        print("[1/4] Đang đóng gói mã nguồn (cross-platform tarfile)...")
        file_count = _create_archive(archive)
        size_mb = archive.stat().st_size / (1024 * 1024)
        print(f"      Đã nén {file_count} mục ({size_mb:.2f} MB) -> {archive}")

        print(f"[2/4] Đảm bảo thư mục đích {win_dest} tồn tại và tải gói lên {host}...")
        ssh.run(f'if not exist "{win_dest}" mkdir "{win_dest}"')
        remote_archive = f"{posix_dest}/benchlab_sync.tar.gz"
        if ssh.upload(archive, remote_archive) != 0:
            print("[ERROR] Tải file qua SCP/SFTP thất bại.")
            sys.exit(1)

    print("[3/4] Tắt tiến trình cũ và giải nén mã nguồn mới...")
    stop_remote(ssh, host, api_port)
    extract_cmd = (
        f'tar --unlink-first -xzf "{posix_dest}/benchlab_sync.tar.gz" -C "{posix_dest}" '
        f'&& del "{win_dest}\\benchlab_sync.tar.gz"'
    )
    if start_after:
        extract_cmd += f' && schtasks /Run /TN "{task_name}"'

    rc = ssh.run(extract_cmd)
    if rc != 0:
        sys.exit(rc)

    if start_after:
        print("[4/4] Kiểm tra trạng thái sống...")
        _wait_health(host, api_port)
    else:
        print("[4/4] Hoàn tất đồng bộ mã nguồn (--no-start).")


def _wait_health(host: str, port: int, retries: int = 10) -> None:
    url = f"http://{host}:{port}/api/health"
    for _ in range(retries):
        try:
            data = _http_call(url, method="GET", timeout=2.0)
            print(f"[READY] {url} -> {data}")
            return
        except Exception:
            time.sleep(1.0)
    print(f"[WARN] Chưa thấy phản hồi từ {url} sau {retries}s.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deploy / Restart / Stop BenchLab Pro trên Windows qua SSH (chạy trên Windows, macOS, Linux)."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"IP/Hostname máy Windows (mặc định: {DEFAULT_HOST})")
    parser.add_argument("--user", default=DEFAULT_USER, help=f"SSH username (mặc định: {DEFAULT_USER})")
    parser.add_argument("--ssh-port", type=int, default=22, help="Cổng SSH (mặc định: 22)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Cổng Web API BenchLab (mặc định: {DEFAULT_PORT})")
    parser.add_argument("--dest", default=DEFAULT_DEST, help=f"Thư mục cài trên Windows (mặc định: {DEFAULT_DEST})")
    parser.add_argument("--task", default="BenchLabPro", help="Tên Scheduled Task trên Windows (mặc định: BenchLabPro)")
    parser.add_argument("-i", "--identity", default=None, help="Đường dẫn file SSH private key (ví dụ ~/.ssh/id_ed25519)")
    parser.add_argument("-p", "--password", default=None, help="Mật khẩu SSH (hoặc dùng --ask-pass / biến BENCHLAB_SSH_PASS)")
    parser.add_argument("--ask-pass", action="store_true", help="Hỏi mật khẩu SSH ẩn trên terminal")
    parser.add_argument("--bootstrap", action="store_true", help="Tạo thư mục đích & Scheduled Task BenchLabPro lần đầu")
    parser.add_argument("--no-start", action="store_true", help="Chỉ đồng bộ code, không tự khởi chạy server")
    parser.add_argument("--stop", action="store_true", help="Chỉ tắt server trên máy Windows")
    parser.add_argument("--restart", action="store_true", help="Chỉ restart server trên máy Windows")
    parser.add_argument("--status", action="store_true", help="Kiểm tra /api/health")
    args = parser.parse_args()

    password = args.password
    if password is None and args.ask_pass:
        password = getpass.getpass(f"SSH password for {args.user}@{args.host}: ")
    ssh = SSHTransport(
        host=args.host,
        user=args.user,
        port=args.ssh_port,
        identity=args.identity,
        password=password,
    )

    if args.status:
        _wait_health(args.host, args.port, retries=1)
    elif args.stop:
        stop_remote(ssh, args.host, args.port)
    elif args.restart:
        restart_remote(ssh, args.host, args.port, args.task)
    elif args.bootstrap:
        bootstrap_remote(ssh, args.dest, args.task, args.user)
        redeploy_remote(ssh, args.host, args.port, args.dest, args.task, start_after=not args.no_start)
    else:
        redeploy_remote(ssh, args.host, args.port, args.dest, args.task, start_after=not args.no_start)


if __name__ == "__main__":
    main()
