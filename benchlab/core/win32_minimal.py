"""Minimal, low-risk Win32 ctypes wrappers (DPI v2, SendInput ScanCode, Hotkey, PowerLock)."""

from __future__ import annotations

import ctypes
import sys
import threading
from typing import Callable, Optional

IS_WINDOWS = sys.platform == "win32"

# Win32 Constants
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_F12 = 0x7B
VK_PAUSE = 0x13
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

INPUT_KEYBOARD = 1
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_KEYUP = 0x0002


def enable_per_monitor_dpi_v2() -> bool:
    """Force process into physical pixel coordinate space on Windows 10/11."""
    if not IS_WINDOWS:
        return False
    try:
        user32 = ctypes.windll.user32
        return bool(user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
    except Exception:
        return False


def disable_console_quick_edit() -> bool:
    """Disable Windows Console QuickEdit Mode so clicking the CMD window never freezes Python."""
    if not IS_WINDOWS:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        if not handle or handle == -1:
            return False
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        new_mode = (mode.value & ~0x0040) | 0x0080  # clear ENABLE_QUICK_EDIT_MODE, keep ENABLE_EXTENDED_FLAGS
        return bool(kernel32.SetConsoleMode(handle, new_mode))
    except Exception:
        return False


def get_window_dpi(hwnd: int) -> int:
    """Return DPI of target window (96 = 100%, 144 = 150%, 192 = 200%)."""
    if not IS_WINDOWS or not hwnd:
        return 96
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
        return int(dpi) if dpi else 96
    except Exception:
        return 96


def set_power_awake_lock(enabled: bool) -> bool:
    """Prevent display sleep and system standby during benchmarks/battery tests."""
    if not IS_WINDOWS:
        return False
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) if enabled else ES_CONTINUOUS
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        return False


def release_input_guard() -> None:
    """Ensure BlockInput is released if an automation run aborts."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.user32.BlockInput(False)
    except Exception:
        pass


def send_scancode_key(scan_code: int, key_up: bool = False) -> bool:
    """Send a hardware scan code keystroke via Win32 SendInput (works in DX12/RawInput games)."""
    if not IS_WINDOWS:
        return False

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_ubyte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]

    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if key_up else 0)
    extra = ctypes.c_ulong(0)
    inp = INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=scan_code, dwFlags=flags, time=0, dwExtraInfo=ctypes.pointer(extra))),
    )
    sent = ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    return sent == 1


class GlobalHotkeyWatchdog:
    """Dedicated Win32 message-pump thread listening for Ctrl+Shift+F12 and Pause/Break."""

    def __init__(self, on_emergency_stop: Callable[[], None]) -> None:
        self._callback = on_emergency_stop
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._running = False

    def start(self) -> None:
        if not IS_WINDOWS or self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._pump_loop, name="BenchLab-HotkeyWatchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if IS_WINDOWS and self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass

    def _pump_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        # Register Ctrl+Shift+F12 (id=1) and Pause/Break (id=2)
        user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_F12)
        user32.RegisterHotKey(None, 2, MOD_NOREPEAT, VK_PAUSE)

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_ulong),
                ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]

        msg = MSG()
        try:
            while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    release_input_guard()
                    try:
                        self._callback()
                    except Exception:
                        pass
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnregisterHotKey(None, 1)
            user32.UnregisterHotKey(None, 2)
