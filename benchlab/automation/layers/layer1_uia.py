"""Layer 1: Windows UI Automation (UIA) element lookup, click, and text extraction."""

from __future__ import annotations

import sys
from typing import Any, Iterable, List, Optional

IS_WINDOWS = sys.platform == "win32"


def _get_uia():
    if not IS_WINDOWS:
        return None
    try:
        import uiautomation as auto  # type: ignore

        return auto
    except Exception:
        return None


def get_window_control(hwnd: int) -> Optional[Any]:
    auto = _get_uia()
    if auto is None or not hwnd:
        return None
    try:
        return auto.ControlFromHandle(hwnd)
    except Exception:
        return None


def find_control_by_names(
    hwnd: int,
    names: Iterable[str],
    exact: bool = False,
    max_depth: int = 20,
    enabled_only: bool = False,
) -> Optional[Any]:
    """Walk UIA subtree of `hwnd` and return first control matching any name/AutomationId."""
    root = get_window_control(hwnd)
    if root is None:
        return None

    targets = [n.strip().lower() for n in names if n.strip()]
    if not targets:
        return None

    def _walk(ctrl: Any, depth: int) -> Optional[Any]:
        if depth > max_depth:
            return None
        try:
            cname = (getattr(ctrl, "Name", "") or "").strip().lower()
            aid = (getattr(ctrl, "AutomationId", "") or "").strip().lower()
            is_enabled = bool(getattr(ctrl, "IsEnabled", True))
            for t in targets:
                matched = (cname == t or aid == t) if exact else ((cname and t in cname) or (aid and t in aid))
                if matched:
                    if enabled_only and not is_enabled:
                        break
                    return ctrl
            for child in ctrl.GetChildren():
                hit = _walk(child, depth + 1)
                if hit is not None:
                    return hit
        except Exception:
            return None
        return None

    return _walk(root, 0)


def click_control(ctrl: Any) -> bool:
    """Click a UIA control using real mouse click first (reliable for WebView2/Tauri), then InvokePattern."""
    if ctrl is None:
        return False
    try:
        rect = ctrl.BoundingRectangle
        if rect and rect.width() > 0 and rect.height() > 0:
            from benchlab.automation.layers.layer2_vision import click_screen_xy

            click_screen_xy(int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2))
            return True
    except Exception:
        pass
    try:
        ctrl.Click(simulateMove=False)
        return True
    except Exception:
        pass
    try:
        if hasattr(ctrl, "GetInvokePattern"):
            inv = ctrl.GetInvokePattern()
            if inv is not None:
                inv.Invoke()
                return True
    except Exception:
        pass
    return False


def extract_all_texts(hwnd: int, max_depth: int = 20) -> List[str]:
    """Collect all visible non-empty text strings from a window's UIA tree."""
    root = get_window_control(hwnd)
    if root is None:
        return []

    texts: List[str] = []
    seen: set[str] = set()

    def _walk(ctrl: Any, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            val = (getattr(ctrl, "Name", "") or "").strip()
            if val and val not in seen:
                seen.add(val)
                texts.append(val)
            if hasattr(ctrl, "GetValuePattern"):
                try:
                    vp = ctrl.GetValuePattern()
                    if vp is not None:
                        vtext = (vp.Value or "").strip()
                        if vtext and vtext not in seen:
                            seen.add(vtext)
                            texts.append(vtext)
                except Exception:
                    pass
            for child in ctrl.GetChildren():
                _walk(child, depth + 1)
        except Exception:
            return

    _walk(root, 0)
    return texts
