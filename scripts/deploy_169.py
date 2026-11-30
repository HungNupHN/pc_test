#!/usr/bin/env python3
"""One-command Python helper to stop, restart, or redeploy BenchLab Pro to Windows (.169)."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOST = "192.168.0.169"
DEFAULT_USER = "hoangnv"
DEFAULT_PORT = 58000


def _http_call(url: str, method: str = "GET", timeout: float = 3.0):
    req = urllib.request.Request(url, method=method, data=(b"{}" if method == "POST" else None))
    if method == "POST":
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _run_ssh_expect(user: str, host: str, password: str, remote_cmd: str) -> int:
    tcl = (
        "set timeout 45\n"
        f"spawn ssh -o StrictHostKeyChecking=no {user}@{host} {json.dumps(remote_cmd)}\n"
        'expect {\n'
        '  "password:" { send -- "$env(BENCHLAB_SSH_PASS)\\r"; exp_continue }\n'
        "  eof\n"
        "}\n"
        "catch wait result\n"
        "exit [lindex $result 3]\n"
    )
    env = dict(os.environ, BENCHLAB_SSH_PASS=password)
    return subprocess.call(["expect", "-c", tcl], env=env)


def _run_scp_expect(user: str, host: str, password: str, local_file: Path, remote_path: str) -> int:
    tcl = (
        "set timeout 45\n"
        f"spawn scp -o StrictHostKeyChecking=no {local_file} {user}@{host}:{remote_path}\n"
        'expect {\n'
        '  "password:" { send -- "$env(BENCHLAB_SSH_PASS)\\r"; exp_continue }\n'
        "  eof\n"
        "}\n"
        "catch wait result\n"
        "exit [lindex $result 3]\n"
    )
    env = dict(os.environ, BENCHLAB_SSH_PASS=password)
    return subprocess.call(["expect", "-c", tcl], env=env)


def _get_password() -> str:
    pw = os.environ.get("BENCHLAB_SSH_PASS", "").strip()
    if not pw:
        pw = getpass.getpass("SSH password for Windows host: ")
    return pw


def stop_remote(user: str, host: str, port: int, password: Optional[str] = None) -> None:
    url = f"http://{host}:{port}/api/system/shutdown"
    try:
        _http_call(url, method="POST", timeout=2.5)
        print(f"[OK] Đã gửi lệnh tắt qua HTTP tới {host}:{port}")
        time.sleep(1.0)
        return
    except Exception:
        print("[INFO] Không gọi được HTTP shutdown (server có thể đang tắt), thử taskkill qua SSH...")
    pw = password or _get_password()
    cmd = f'for /f "tokens=5" %a in (\'netstat -aon ^| findstr :{port} ^| findstr LISTENING\') do taskkill /F /PID %a 2>nul & exit /b 0'
    _run_ssh_expect(user, host, pw, cmd)


def restart_remote(user: str, host: str, port: int, password: Optional[str] = None) -> None:
    url = f"http://{host}:{port}/api/system/restart"
    try:
        _http_call(url, method="POST", timeout=2.5)
        print(f"[OK] Đã gửi lệnh Restart qua HTTP tới {host}:{port}")
    except Exception:
        pw = password or _get_password()
        _run_ssh_expect(user, host, pw, "schtasks /Run /TN BenchLabPro")
    _wait_health(host, port)


def redeploy_remote(user: str, host: str, port: int) -> None:
    pw = _get_password()
    archive = Path("/tmp/benchlab_sync.tar.gz")
    print("[1/4] Đang đóng gói mã nguồn...")
    subprocess.check_call(
        [
            "tar", "--exclude=.venv", "--exclude=runs", "--exclude=__pycache__",
            "--exclude=.git", "-czf", str(archive), ".",
        ],
        cwd=str(PROJECT_ROOT),
        env=dict(os.environ, COPYFILE_DISABLE="1"),
    )

    print(f"[2/4] Đang tải code lên {user}@{host}:C:/BenchLab/...")
    if _run_scp_expect(user, host, pw, archive, "C:/BenchLab/benchlab_sync.tar.gz") != 0:
        sys.exit(1)

    print("[3/4] Giải nén, tắt tiến trình cũ và khởi động lại BenchLabPro (Session 1)...")
    stop_remote(user, host, port, password=pw)
    rc = _run_ssh_expect(
        user, host, pw,
        "tar --unlink-first -xzf C:/BenchLab/benchlab_sync.tar.gz -C C:/BenchLab && del C:\\BenchLab\\benchlab_sync.tar.gz && schtasks /Run /TN BenchLabPro",
    )
    if rc != 0:
        sys.exit(rc)

    print("[4/4] Kiểm tra trạng thái sống...")
    _wait_health(host, port)


def _wait_health(host: str, port: int, retries: int = 8) -> None:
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
    parser = argparse.ArgumentParser(description="Stop, Restart, or Redeploy BenchLab Pro to Windows .169")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--stop", action="store_true", help="Chỉ tắt server trên máy Windows")
    parser.add_argument("--restart", action="store_true", help="Chỉ restart server trên máy Windows")
    parser.add_argument("--status", action="store_true", help="Kiểm tra /api/health")
    args = parser.parse_args()

    if args.status:
        _wait_health(args.host, args.port, retries=1)
    elif args.stop:
        stop_remote(args.user, args.host, args.port)
    elif args.restart:
        restart_remote(args.user, args.host, args.port)
    else:
        redeploy_remote(args.user, args.host, args.port)


if __name__ == "__main__":
    main()
