"""Layer 2: DXGI/MSS screen capture, OpenCV multi-scale edge template matching & Win32 SendInput click."""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

IS_WINDOWS = sys.platform == "win32"

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800
INPUT_MOUSE = 0


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_ulonglong),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


def click_screen_xy(x: int, y: int) -> None:
    """Move cursor to physical (x, y) and perform a Win32 SendInput left click with WM_MOUSEMOVE & press settle."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    user32 = ctypes.windll.user32
    ix, iy = int(x), int(y)
    user32.SetCursorPos(ix - 8, iy)
    time.sleep(0.02)
    user32.SetCursorPos(ix, iy)
    # Trigger genuine WM_MOUSEMOVE so custom Xojo/Win32 canvas hover handlers update hit-test state
    mv = _INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=0, dy=0, dwFlags=MOUSEEVENTF_MOVE)))
    user32.SendInput(1, (_INPUT * 1)(mv), ctypes.sizeof(_INPUT))
    time.sleep(0.09)
    down = _INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=_MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTDOWN)))
    up = _INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=_MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTUP)))
    user32.SendInput(1, (_INPUT * 1)(down), ctypes.sizeof(_INPUT))
    time.sleep(0.07)
    user32.SendInput(1, (_INPUT * 1)(up), ctypes.sizeof(_INPUT))


def scroll_screen_xy(x: int, y: int, wheel_notches: int = -15) -> None:
    """Move cursor to physical (x, y) and send Win32 vertical mouse wheel ticks (negative = scroll down)."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    step = 120 if wheel_notches >= 0 else -120
    data = ctypes.c_ulong(step & 0xFFFFFFFF).value
    for _ in range(abs(int(wheel_notches))):
        inp = _INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=_MOUSEINPUT(mouseData=data, dwFlags=MOUSEEVENTF_WHEEL)))
        user32.SendInput(1, (_INPUT * 1)(inp), ctypes.sizeof(_INPUT))
        time.sleep(0.025)


def capture_region_bgr(bbox: Optional[Tuple[int, int, int, int]] = None):
    """Capture screen or (left, top, right, bottom) region as BGR numpy array via dxcam -> mss -> ImageGrab."""
    if not IS_WINDOWS:
        return None
    try:
        import numpy as np  # type: ignore
    except Exception:
        return None

    # 1. Try dxcam (DXGI Desktop Duplication)
    try:
        import dxcam  # type: ignore

        cam = dxcam.create(output_color="BGR")
        frame = cam.grab(region=bbox) if bbox else cam.grab()
        if frame is not None:
            return frame
    except Exception:
        pass

    # 2. Fallback mss
    try:
        import mss  # type: ignore

        with mss.mss() as sct:
            if bbox:
                mon = {
                    "left": bbox[0],
                    "top": bbox[1],
                    "width": max(1, bbox[2] - bbox[0]),
                    "height": max(1, bbox[3] - bbox[1]),
                }
            else:
                mon = sct.monitors[1]
            shot = sct.grab(mon)
            arr = np.asarray(shot)
            return arr[:, :, :3].copy()
    except Exception:
        pass

    # 3. Fallback PIL ImageGrab
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=bbox)
        rgb = np.asarray(img)
        return rgb[:, :, ::-1].copy()
    except Exception:
        return None


def match_template_multiscale(
    screen_bgr,
    template_path: Path,
    dpi_scale: float = 1.0,
    threshold: float = 0.72,
) -> Optional[Tuple[int, int, float]]:
    """Find template in screen_bgr using Grayscale + Canny Edge TM_CCOEFF_NORMED across DPI scales."""
    if screen_bgr is None or not template_path.exists():
        return None
    try:
        import cv2  # type: ignore
    except Exception:
        return None

    tmpl = cv2.imread(str(template_path), cv2.IMREAD_GRAYSCALE)
    if tmpl is None:
        return None

    scr_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
    scr_edges = cv2.Canny(scr_gray, 50, 150)

    best: Optional[Tuple[int, int, float]] = None
    for mult in (0.95, 1.0, 1.05):
        scale = dpi_scale * mult
        tw = max(4, int(tmpl.shape[1] * scale))
        th = max(4, int(tmpl.shape[0] * scale))
        if tw >= scr_edges.shape[1] or th >= scr_edges.shape[0]:
            continue
        resized = cv2.resize(tmpl, (tw, th), interpolation=cv2.INTER_AREA)
        tmpl_edges = cv2.Canny(resized, 50, 150)
        res = cv2.matchTemplate(scr_edges, tmpl_edges, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val >= threshold and (best is None or max_val > best[2]):
            cx = int(max_loc[0] + tw / 2)
            cy = int(max_loc[1] + th / 2)
            best = (cx, cy, float(max_val))
    return best
