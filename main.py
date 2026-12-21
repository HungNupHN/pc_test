"""BenchLab Pro Entrypoint: Local Desktop (pywebview), Dual Mode (--remote), Headless & --mock."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import socket
import sys
import threading
import time
import webbrowser

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import psutil
import uvicorn

from benchlab import __version__
from benchlab.core.system_tuner import is_admin, set_power_mode
from benchlab.core.win32_minimal import (
    GlobalHotkeyWatchdog,
    disable_console_quick_edit,
    enable_per_monitor_dpi_v2,
)
from benchlab.ui.api_server import create_app


def _get_lan_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="BenchLab Pro - Windows Hardware, Battery & Productivity Benchmarking Suite"
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Chạy chế độ giả lập phần cứng & cảm biến (tự động bật trên macOS/Linux).",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Mở cổng LAN 0.0.0.0 để điều khiển từ trình duyệt máy Mac/LAN (mặc định bật trên Windows).",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Chỉ bind 127.0.0.1 (tắt truy cập LAN).",
    )
    parser.add_argument(
        "--headless",
        "--log-only",
        dest="headless",
        action="store_true",
        help="Chế độ Log Only: không mở cửa sổ GUI trên Windows (chỉ chạy Web UI + CMD Log + Tray).",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Mở ngay cửa sổ Desktop GUI siêu nhẹ (Edge WebView2) khi khởi động.",
    )
    parser.add_argument("--pin", default=None, help="Mã PIN bảo vệ API khi bật --remote.")
    parser.add_argument("--host", default=None, help="Địa chỉ bind tùy chỉnh (mặc định 127.0.0.1).")
    parser.add_argument("--port", type=int, default=80, help="Cổng HTTP/WebSocket (mặc định 80, tự fallback 58000 nếu bận).")
    parser.add_argument(
        "--open-browser",
        action="store_true",
        help="Mở trình duyệt ngoài hệ thống (mặc định tắt để xem trực tiếp trong VS Code).",
    )
    parser.add_argument(
        "--no-elevate",
        action="store_true",
        help="Không tự nâng quyền Admin khi khởi động.",
    )
    return parser.parse_args()


def _prompt_windows_launch_mode() -> bool:
    """Interactive CMD prompt on Windows: [1] Log Only (Web Control) vs [2] Use Native Desktop GUI."""
    if not sys.stdin or not sys.stdin.isatty():
        return True  # Non-interactive (e.g. Task Scheduler) -> default Log Only
    print("\nChọn chế độ hiển thị trên máy Windows:")
    print("  [1] Log Only (Chỉ hiện CMD Log + điều khiển qua Web LAN — nhẹ nhất, 0 MB VRAM)")
    print("  [2] Use GUI  (Mở cửa sổ Desktop App Python/WebView2 — không mở Google Chrome)")
    try:
        choice = input("Nhập lựa chọn [1/2] (Enter = 1): ").strip()
    except EOFError:
        return True
    return choice != "2"


def _ensure_admin_on_windows() -> None:
    """Request Administrator elevation once at startup via standard UAC prompt."""
    if sys.platform != "win32" or is_admin():
        return
    args_str = " ".join(f'"{a}"' if " " in a else a for a in sys.argv[1:])
    if getattr(sys, "frozen", False):
        params = f"{args_str} --no-elevate".strip()
    else:
        params = f'"{sys.argv[0]}" {args_str} --no-elevate'.strip()
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
    if rc > 32:
        sys.exit(0)


def _can_bind_port(host: str, port: int) -> bool:
    """Return True if `host:port` is free to bind right now."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((host, port))
            return True
    except OSError:
        return False


def _format_url(host: str, port: int) -> str:
    return f"http://{host}" if port == 80 else f"http://{host}:{port}"


def _wait_for_port_free(host: str, port: int, timeout_sec: float = 6.0) -> None:
    """Wait briefly for a previous instance (e.g. during Restart/UAC elevate) to release the port."""
    deadline = time.monotonic() + timeout_sec
    check_host = "127.0.0.1" if host == "0.0.0.0" else host
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex((check_host, port)) != 0:
                return
        time.sleep(0.25)


def _ensure_firewall_rule(port: int) -> None:
    """Ensure Windows Defender Firewall allows inbound LAN HTTP/WebSocket traffic on `port`."""
    if sys.platform != "win32" or not is_admin():
        return
    import subprocess as _sp

    rule_name = f"BenchLabPro_TCP_{port}"
    try:
        chk = _sp.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if rule_name not in (chk.stdout or ""):
            _sp.run(
                [
                    "netsh",
                    "advfirewall",
                    "firewall",
                    "add",
                    "rule",
                    f"name={rule_name}",
                    "dir=in",
                    "action=allow",
                    "protocol=TCP",
                    f"localport={port}",
                    "profile=any",
                ],
                capture_output=True,
                check=False,
            )
    except Exception:
        pass


def main() -> None:
    is_windows = sys.platform == "win32"
    if is_windows:
        enable_per_monitor_dpi_v2()
        disable_console_quick_edit()

    args = parse_args()
    mock_mode = args.mock or (not is_windows)

    if is_windows and not mock_mode:
        if not args.no_elevate:
            _ensure_admin_on_windows()
        bat = psutil.sensors_battery()
        if bat is None or bat.power_plugged:
            set_power_mode("best_performance", enable_energy_saver=False)

    # Default to 0.0.0.0 on Windows so both Local & LAN devices can connect without extra flags
    default_host = "0.0.0.0" if ((is_windows and not args.local_only) or args.remote) else "127.0.0.1"
    host = args.host or default_host
    port = args.port
    _wait_for_port_free(host, port, timeout_sec=3.0 if port == 80 else 6.0)
    if port == 80 and not _can_bind_port(host, 80):
        print("[WARN] Cổng 80 đang bị tiến trình khác chiếm — tự chuyển sang cổng 58000.")
        port = 58000
        _wait_for_port_free(host, port)
    local_url = _format_url("127.0.0.1", port)
    if is_windows and not mock_mode and host == "0.0.0.0":
        _ensure_firewall_rule(port)

    print("=" * 68)
    print(f"  BenchLab Pro v{__version__}  |  Mode: {'MOCK SIMULATION' if mock_mode else 'WINDOWS NATIVE'}")
    if is_windows:
        print(f"  Admin    : {'YES (Administrator)' if is_admin() else 'NO (Standard User)'}")
    print(f"  Local UI : {local_url}  (Mở trực tiếp trên máy chạy)")
    if host == "0.0.0.0":
        print(f"  LAN UI   : {_format_url(_get_lan_ip(), port)}  (Mở từ máy khác trong LAN)")
    if args.pin:
        print("  Security : Remote PIN protection ENABLED")
    print("  Stop     : Ctrl+Shift+F12 / Pause (Windows) hoặc Emergency Stop trên UI")
    print("=" * 68)

    app = create_app(mock_mode=mock_mode, remote_pin=args.pin)

    if is_windows and not mock_mode:
        # Start FastAPI in background thread + Global Hotkey Watchdog + Desktop WebView2/Tray Shell
        config = uvicorn.Config(app, host=host, port=port, log_level="warning")
        server = uvicorn.Server(config)

        def _on_hotkey() -> None:
            loop = getattr(server, "lifespan", None)
            try:
                asyncio.run(app.state.runtime.emergency_stop())
            except Exception:
                pass

        watchdog = GlobalHotkeyWatchdog(on_emergency_stop=_on_hotkey)
        watchdog.start()

        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()
        time.sleep(0.6)

        from benchlab.ui.desktop_shell import run_desktop_shell

        def _quit() -> None:
            watchdog.stop()
            server.should_exit = True

        def _pause_toggle() -> None:
            try:
                asyncio.run(app.state.runtime.toggle_pause())
            except Exception:
                pass

        def _restart() -> None:
            import subprocess as _sp
            if getattr(sys, "frozen", False):
                _sp.Popen([sys.executable, "--remote"], creationflags=0x00000010)
            else:
                _sp.Popen([sys.executable, str(__file__), "--remote"], creationflags=0x00000010)
            _quit()

        use_headless = True
        if args.gui:
            use_headless = False
        elif args.headless:
            use_headless = True
        else:
            use_headless = _prompt_windows_launch_mode()

        if not use_headless:
            print("[GUI] Đang mở cửa sổ Desktop App (Edge WebView2 ~50MB RAM, không dùng Chrome)...", flush=True)
        else:
            print("[LOG ONLY] Đang chạy chế độ chỉ hiện CMD Log + điều khiển từ Web LAN.", flush=True)
        run_desktop_shell(
            url=local_url,
            headless=use_headless,
            on_quit=_quit,
            on_pause_toggle=_pause_toggle,
            on_stop=_on_hotkey,
            on_restart=_restart,
        )
        _quit()
        return

    # macOS / Linux / --mock mode: never pop up external Chrome unless --open-browser is explicitly passed
    if args.open_browser:
        def _open_browser() -> None:
            time.sleep(0.9)
            webbrowser.open(local_url)

        threading.Thread(target=_open_browser, daemon=True).start()

    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
