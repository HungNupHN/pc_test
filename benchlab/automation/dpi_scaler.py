"""DPI scaling & Win32 window helpers for Hybrid GUI Automation."""

from __future__ import annotations

import ctypes
import sys
from typing import Iterable, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"

SW_MAXIMIZE = 3
SW_RESTORE = 9
WM_CLOSE = 0x0010


def get_window_dpi_scale(hwnd: int) -> float:
    """Return DPI scale factor relative to 96 DPI for the target window."""
    if not IS_WINDOWS or not hwnd:
        return 1.0
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
        if dpi and dpi > 0:
            return float(dpi) / 96.0
    except Exception:
        pass
    return 1.0


def get_window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Return (left, top, right, bottom) in physical pixels."""
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        rect = (ctypes.c_long * 4)()
        if ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), rect):
            return (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    except Exception:
        pass
    return None


def bring_window_to_front(hwnd: int) -> bool:
    """Restore if minimized and reliably force target window to foreground (bypassing foreground lock)."""
    if not IS_WINDOWS or not hwnd:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    attached_fg = False
    attached_tgt = False
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = 0
    tgt_tid = 0
    try:
        if user32.IsIconic(ctypes.c_void_p(hwnd)):
            user32.ShowWindow(ctypes.c_void_p(hwnd), SW_RESTORE)
        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd and int(fg_hwnd) != int(hwnd):
            fg_tid = user32.GetWindowThreadProcessId(ctypes.c_void_p(fg_hwnd), None)
            tgt_tid = user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), None)
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))

        # Briefly raise to HWND_TOPMOST then drop back so it sits above browser/terminal windows
        HWND_TOPMOST = -1
        HWND_NOTOPMOST = -2
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
        user32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_TOPMOST, 0, 0, 0, 0, flags)
        user32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        user32.BringWindowToTop(ctypes.c_void_p(hwnd))
        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        return True
    except Exception:
        return False
    finally:
        if attached_tgt and tgt_tid:
            try:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            except Exception:
                pass
        if attached_fg and fg_tid:
            try:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass


def close_window_wm_close(hwnd: int) -> bool:
    """Send WM_CLOSE to cleanly close a GUI window."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0))
    except Exception:
        return False


def maximize_window(hwnd: int) -> bool:
    """Maximize a window cleanly and bring it to foreground (with UIA Maximize button fallback)."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(ctypes.c_void_p(hwnd), SW_MAXIMIZE)
        bring_window_to_front(hwnd)
        if not user32.IsZoomed(ctypes.c_void_p(hwnd)):
            from benchlab.automation.layers.layer1_uia import click_control, find_control_by_names

            btn = find_control_by_names(hwnd, ["Maximize"], exact=False, max_depth=8)
            if btn is not None:
                click_control(btn)
        return True
    except Exception:
        return False


def find_window_by_title_or_process(
    title_substrings: Iterable[str],
    process_names: Optional[Iterable[str]] = None,
) -> Optional[int]:
    """Find top-level visible window HWND matching title substring (and optionally process name)."""
    if not IS_WINDOWS:
        return None

    title_kws = [t.lower() for t in title_substrings if t]
    proc_kws = {p.lower() for p in (process_names or []) if p}
    pids: Optional[set[int]] = None
    if proc_kws:
        try:
            import psutil

            pids = {
                p.info["pid"]
                for p in psutil.process_iter(["pid", "name"])
                if p.info.get("name") and p.info["name"].lower() in proc_kws
            }
            if not pids:
                return None
        except Exception:
            pids = None

    user32 = ctypes.windll.user32
    found_hwnd: list[int] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if pids is not None:
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in pids:
                return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.lower()
        if any(kw in title for kw in title_kws):
            found_hwnd.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return found_hwnd[0] if found_hwnd else None
