"""Windows Desktop Shell: Native pywebview Window (Main Thread) + pystray (Pause/Stop/Restart/Exit)."""

from __future__ import annotations

import ctypes
import sys
import threading
import webbrowser
from typing import Callable, Optional


def _create_tray_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (64, 64), color=(15, 17, 23))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((6, 6, 58, 58), radius=12, fill=(59, 130, 246))
    draw.text((17, 21), "BL", fill=(255, 255, 255))
    return img


def _set_console_visible(visible: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 5 if visible else 0)
    except Exception:
        pass


def run_desktop_shell(
    url: str,
    headless: bool = False,
    on_quit: Optional[Callable[[], None]] = None,
    on_pause_toggle: Optional[Callable[[], None]] = None,
    on_stop: Optional[Callable[[], None]] = None,
    on_restart: Optional[Callable[[], None]] = None,
) -> None:
    """Run pystray in background + pywebview Edge WebView2 on the MAIN thread (never falls back to Chrome)."""
    gui_state = {"window": None, "tray": None}

    def _start_tray() -> None:
        try:
            import pystray

            def _on_pause(_icon, _item):
                if on_pause_toggle:
                    on_pause_toggle()

            def _on_stop(_icon, _item):
                if on_stop:
                    on_stop()

            def _on_restart(_icon, _item):
                if on_restart:
                    on_restart()

            def _on_log_only(_icon, _item):
                if gui_state["window"] is not None:
                    try:
                        gui_state["window"].hide()
                    except Exception:
                        pass
                _set_console_visible(True)

            def _on_use_gui(_icon, _item):
                if gui_state["window"] is not None:
                    try:
                        gui_state["window"].show()
                        return
                    except Exception:
                        pass
                if on_restart:
                    on_restart()

            def _on_exit(icon, _item):
                icon.stop()
                if gui_state["window"] is not None:
                    try:
                        gui_state["window"].destroy()
                    except Exception:
                        pass
                if on_quit:
                    on_quit()

            menu = pystray.Menu(
                pystray.MenuItem("Pause / Continue", _on_pause),
                pystray.MenuItem("Emergency Stop", _on_stop),
                pystray.MenuItem("Restart App", _on_restart),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("1. Log Only (Hiện CMD)", _on_log_only),
                pystray.MenuItem("2. Use GUI (Desktop App)", _on_use_gui, default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Thoát BenchLab Pro", _on_exit),
            )
            tray = pystray.Icon("BenchLabPro", _create_tray_image(), "BenchLab Pro", menu)
            gui_state["tray"] = tray
            tray.run()
        except Exception as exc:
            print(f"[Tray] Không khởi tạo được System Tray: {exc}", flush=True)

    if headless:
        # Log-only mode: run tray on main thread
        _start_tray()
        return

    # GUI mode: pystray runs in background thread, pywebview MUST run on MAIN thread
    threading.Thread(target=_start_tray, daemon=True).start()
    try:
        import webview

        win = webview.create_window(
            "BenchLab Pro — Hardware & Battery Benchmark Suite",
            url,
            width=1360,
            height=860,
            min_size=(1024, 680),
            background_color="#0f1117",
        )
        gui_state["window"] = win
        webview.start(gui="edgechromium")
    except Exception as exc:
        print(f"[GUI ERROR] Không mở được cửa sổ Edge WebView2 ({exc}). Chuyển sang Log Only.", flush=True)
        while True:
            threading.Event().wait(1.0)
    finally:
        if gui_state["tray"] is not None:
            try:
                gui_state["tray"].stop()
            except Exception:
                pass
