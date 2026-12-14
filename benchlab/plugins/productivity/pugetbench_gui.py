"""PugetBench for Creators Hybrid GUI Automation Plugin (UIA + Vision + RapidOCR)."""

from __future__ import annotations

import asyncio
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from benchlab.automation.dpi_scaler import (
    bring_window_to_front,
    close_window_wm_close,
    find_window_by_title_or_process,
    get_window_dpi_scale,
    get_window_rect,
    maximize_window,
)
from benchlab.automation.layers.layer1_uia import click_control, extract_all_texts, find_control_by_names
from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy, match_template_multiscale
from benchlab.automation.layers.layer3_extractor import (
    extract_pugetbench_scores,
    ocr_find_text_center,
    ocr_image_texts,
)
from benchlab.core.paths import get_app_root, get_bundle_root
from benchlab.plugins.base_plugin import BenchmarkContext, IBenchmarkPlugin, SubtestResult

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = get_app_root()
TOOLS_DIR = PROJECT_ROOT / "tools"
TEMPLATES_DIR = get_bundle_root() / "benchlab" / "automation" / "templates_96dpi"

PUGET_WINDOW_TITLES = ["Puget Bench for Creators", "PugetBench for Creators", "Puget Bench", "PugetBench"]
PUGET_PROC_NAMES = ["PugetBench for Creators.exe", "PugetBench.exe"]
RUN_BUTTON_NAMES = ["Start Test", "Run Benchmark"]
DOWNLOAD_BUTTON_NAMES = ["Download Assets", "Download Asset", "Download Benchmark", "Download"]
PUGET_LOG_FILE = Path(os.path.expandvars(r"%LOCALAPPDATA%\com.puget.benchmark\logs\_puget.log"))
PUGET_ASSETS_DIR = Path(os.path.expandvars(r"%LOCALAPPDATA%\com.puget.benchmark\assets"))
_LOG_SCORE_RE = re.compile(r'\[score\]\s+"(?:standard|overall|extended)":\s*([0-9]+(?:\.[0-9]+)?)', re.IGNORECASE)
_BROWSER_PROCS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "arc.exe")


def _snapshot_browser_windows() -> Dict[int, str]:
    """Return {hwnd: title} of all visible browser windows."""
    if not IS_WINDOWS:
        return {}
    import ctypes
    import psutil

    pids: set[int] = set()
    for p in psutil.process_iter(["pid", "name"]):
        if (p.info.get("name") or "").lower() in _BROWSER_PROCS:
            pids.add(p.info["pid"])
    if not pids:
        return {}

    user32 = ctypes.windll.user32
    res: Dict[int, str] = {}
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            res[int(hwnd)] = buf.value
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return res

PUGET_APP_SPECS: Dict[str, Dict[str, Any]] = {
    "photoshop": {
        "test_id": "puget_photoshop",
        "display_name": "PugetBench: Adobe Photoshop",
        "app_tab_names": ["Photoshop", "Adobe Photoshop"],
        "sidebar_index": 0,
        "version_label": "Photoshop Version",
        "asset_prefixes": ["photoshop"],
        "process_names": ["Photoshop.exe"],
        "template_name": "puget_photoshop.png",
        "mock_base": 14850.0,
    },
    "after_effects": {
        "test_id": "puget_after_effects",
        "display_name": "PugetBench: Adobe After Effects",
        "app_tab_names": ["After Effects", "Adobe After Effects"],
        "sidebar_index": 1,
        "version_label": "After Effects Version",
        "asset_prefixes": ["after-effects", "aftereffects", "after_effects"],
        "process_names": ["AfterFX.exe"],
        "template_name": "puget_after_effects.png",
        "mock_base": 10680.0,
    },
    "premiere": {
        "test_id": "puget_premiere",
        "display_name": "PugetBench: Adobe Premiere Pro",
        "app_tab_names": ["Premiere Pro", "Premiere", "Adobe Premiere Pro"],
        "sidebar_index": 2,
        "version_label": "Premiere Pro Version",
        "asset_prefixes": ["premiere", "premiere-pro", "premierepro"],
        "process_names": ["Adobe Premiere Pro.exe"],
        "template_name": "puget_premiere.png",
        "mock_base": 11240.0,
    },
    "lightroom": {
        "test_id": "puget_lightroom",
        "display_name": "PugetBench: Adobe Lightroom Classic",
        "app_tab_names": ["Lightroom Classic", "Lightroom", "Adobe Lightroom Classic"],
        "sidebar_index": 3,
        "version_label": "Lightroom Classic Version",
        "asset_prefixes": ["lightroom"],
        "process_names": ["Lightroom.exe"],
        "template_name": "puget_lightroom.png",
        "mock_base": 13420.0,
    },
    "davinci_resolve": {
        "test_id": "puget_davinci_resolve",
        "display_name": "PugetBench: DaVinci Resolve",
        "app_tab_names": ["DaVinci Resolve", "Resolve"],
        "sidebar_index": 4,
        "version_label": "DaVinci Resolve Version",
        "asset_prefixes": ["resolve", "davinci"],
        "process_names": ["Resolve.exe"],
        "template_name": "puget_davinci_resolve.png",
        "mock_base": 9850.0,
    },
}


def _find_pugetbench_exe() -> Optional[Path]:
    candidates = [
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\PugetBench for Creators\PugetBench for Creators.exe")),
        Path(r"C:\Program Files\PugetBench for Creators\PugetBench for Creators.exe"),
        TOOLS_DIR / "pugetbench" / "PugetBench for Creators.exe",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _is_any_process_running(names: List[str]) -> bool:
    try:
        import psutil

        targets = {n.lower() for n in names}
        for proc in psutil.process_iter(["name"]):
            pname = (proc.info.get("name") or "").lower()
            if pname in targets:
                return True
    except Exception:
        pass
    return False


def _ensure_adobe_cep_debug_mode() -> None:
    """Enable PlayerDebugMode=1 in HKCU\\SOFTWARE\\Adobe\\CSXS.* so Premiere/AE CEP plugins run without block."""
    if not IS_WINDOWS:
        return
    try:
        import winreg

        for ver in ("CSXS.10", "CSXS.11", "CSXS.12", "CSXS.13"):
            key_path = rf"SOFTWARE\Adobe\{ver}"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
                winreg.SetValueEx(k, "PlayerDebugMode", 0, winreg.REG_SZ, "1")
    except Exception:
        pass


def _has_asset_folder(asset_prefixes: List[str]) -> Optional[str]:
    """Check %LOCALAPPDATA%\\com.puget.benchmark\\assets for a non-empty folder matching the app."""
    if not PUGET_ASSETS_DIR.exists():
        return None
    for child in PUGET_ASSETS_DIR.iterdir():
        if child.is_dir():
            low = child.name.lower()
            if any(pref in low for pref in asset_prefixes):
                if any(child.iterdir()):
                    return child.name
    return None


def _select_puget_sidebar_app(hwnd: int, spec: Dict[str, Any]) -> Optional[str]:
    """Select the target app in PugetBench's left sidebar and verify its Version label."""
    from benchlab.automation.layers.layer1_uia import get_window_control

    ver_label = spec.get("version_label", "").lower()
    if ver_label:
        cur_texts = extract_all_texts(hwnd)
        if any(ver_label in t.lower() for t in cur_texts):
            return "UIA(already-selected)"

    root = get_window_control(hwnd)
    if root is not None:
        win_rect = get_window_rect(hwnd)
        max_top = (win_rect[3] - 120) if win_rect else 650
        max_left = (win_rect[0] + 160) if win_rect else 180
        sidebar_btns = []

        def _collect(c, d: int) -> None:
            if d > 16:
                return
            try:
                ct = getattr(c, "ControlTypeName", "")
                nm = (getattr(c, "Name", "") or "").strip()
                r = c.BoundingRectangle
                if (
                    ct == "ButtonControl"
                    and not nm
                    and 40 <= r.width() <= 100
                    and 25 <= r.height() <= 65
                    and r.left < max_left
                    and r.top < max_top
                ):
                    sidebar_btns.append(c)
                for ch in c.GetChildren():
                    _collect(ch, d + 1)
            except Exception:
                return

        _collect(root, 0)
        sidebar_btns.sort(key=lambda c: c.BoundingRectangle.top)

        if sidebar_btns:
            idx = int(spec.get("sidebar_index", 0))
            order = [idx] + [i for i in range(len(sidebar_btns)) if i != idx]
            for i in order:
                if 0 <= i < len(sidebar_btns):
                    if click_control(sidebar_btns[i]):
                        time.sleep(1.0)
                        texts = extract_all_texts(hwnd)
                        if not ver_label or any(ver_label in t.lower() for t in texts):
                            return f"UIA(sidebar[{i}])"

    # Fallback: Vision template
    return _click_uia_or_vision(hwnd, [], spec["template_name"])


def _click_uia_or_vision(hwnd: int, uia_names: List[str], template_file: str) -> Optional[str]:
    """Try Layer 1 (UIA) -> Layer 2 (Vision Template) -> Layer 3 (RapidOCR Text-Center). Returns layer name or None."""
    # Layer 1: UIA
    if uia_names:
        ctrl = find_control_by_names(hwnd, uia_names)
        if ctrl is not None and click_control(ctrl):
            return "UIA"

    bring_window_to_front(hwnd)
    rect = get_window_rect(hwnd)
    screen = capture_region_bgr(rect)
    if screen is None:
        return None
    ox = rect[0] if rect else 0
    oy = rect[1] if rect else 0

    # Layer 2: Vision Template
    tmpl = TEMPLATES_DIR / template_file
    if tmpl.exists():
        dpi_scale = get_window_dpi_scale(hwnd)
        hit = match_template_multiscale(screen, tmpl, dpi_scale=dpi_scale)
        if hit is not None:
            click_screen_xy(ox + hit[0], oy + hit[1])
            return "Vision"

    # Layer 3: RapidOCR Text-Center Click
    if uia_names:
        ocr_hit = ocr_find_text_center(screen, uia_names)
        if ocr_hit is not None:
            click_screen_xy(ox + ocr_hit[0], oy + ocr_hit[1])
            return f"RapidOCR('{ocr_hit[2]}')"

    return None


class PugetBenchAppPlugin(IBenchmarkPlugin):
    """Runs one target app inside PugetBench for Creators via the 7-step Hybrid GUI state machine."""

    app_key: str = "photoshop"

    def __init__(self, app_key: Optional[str] = None) -> None:
        if app_key:
            self.app_key = app_key
        spec = PUGET_APP_SPECS[self.app_key]
        self.plugin_id = spec["test_id"]
        self.display_name = spec["display_name"]

    async def pre_test_hook(self, ctx: BenchmarkContext) -> None:
        """Enable Adobe CEP PlayerDebugMode and clean stale AutoRecover files."""
        if ctx.mock_mode or not IS_WINDOWS:
            return None
        if self.app_key in ("photoshop", "premiere", "after_effects"):
            _ensure_adobe_cep_debug_mode()
            await ctx.log_cb("INFO", f"[{self.display_name}] Đã bật Allow CEP (PlayerDebugMode=1) trong Registry CSXS.")
        if self.app_key == "photoshop":
            adobe_root = Path(os.path.expandvars(r"%APPDATA%\Adobe"))
            if adobe_root.exists():
                for rec_dir in adobe_root.glob("Adobe Photoshop */AutoRecover"):
                    for stale in rec_dir.glob("*PugetBench*"):
                        try:
                            stale.unlink(missing_ok=True)
                            await ctx.log_cb("INFO", f"[{self.display_name}] Đã dọn file AutoRecover cũ: {stale.name}")
                        except Exception:
                            pass
        return None

    async def _ensure_puget_window(self, ctx: BenchmarkContext) -> Optional[int]:
        hwnd = await asyncio.to_thread(find_window_by_title_or_process, PUGET_WINDOW_TITLES, PUGET_PROC_NAMES)
        if hwnd:
            await ctx.log_cb("INFO", f"[{self.display_name}] Tái sử dụng cửa sổ PugetBench đang mở (HWND={hwnd}) -> phóng to toàn màn hình.")
            await asyncio.to_thread(maximize_window, hwnd)
            await asyncio.sleep(0.5)
            return hwnd

        exe = _find_pugetbench_exe()
        if exe is None:
            await ctx.log_cb("ERROR", f"[{self.display_name}] Không tìm thấy PugetBench for Creators.exe.")
            return None

        await ctx.log_cb("INFO", f"[{self.display_name}] Đang mở PugetBench ở quyền medium_user: {exe}")
        ctx.process_launcher.launch_managed(
            [str(exe)],
            cwd=exe.parent,
            integrity="medium_user",
        )

        for _ in range(30):
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()
            hwnd = await asyncio.to_thread(find_window_by_title_or_process, PUGET_WINDOW_TITLES, PUGET_PROC_NAMES)
            if hwnd:
                await asyncio.to_thread(maximize_window, hwnd)
                await asyncio.sleep(2.5)
                # Chờ giao diện Tauri render xong nút Start Test / Download
                for _ in range(15):
                    if await asyncio.to_thread(find_control_by_names, hwnd, RUN_BUTTON_NAMES) is not None:
                        break
                    if await asyncio.to_thread(find_control_by_names, hwnd, DOWNLOAD_BUTTON_NAMES) is not None:
                        break
                    await asyncio.sleep(1.0)
                await asyncio.to_thread(maximize_window, hwnd)
                await asyncio.sleep(0.4)
                return hwnd
            await asyncio.sleep(1.0)
        return None

    async def _wait_action_button_settled(self, ctx: BenchmarkContext, hwnd: int, timeout_sec: float = 15.0) -> str:
        """Wait while 'Start Test' is grayed out (IsEnabled=False) until either 'Download Assets' or enabled 'Start Test' settles."""
        t0 = time.monotonic()
        while (time.monotonic() - t0) < timeout_sec:
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()
            dl_ctrl = await asyncio.to_thread(find_control_by_names, hwnd, DOWNLOAD_BUTTON_NAMES, False, 20, True)
            if dl_ctrl is not None:
                return "download"
            run_enabled = await asyncio.to_thread(find_control_by_names, hwnd, RUN_BUTTON_NAMES, False, 20, True)
            if run_enabled is not None:
                # Chờ thêm 0.8s kiểm tra lại lần 2 tránh trường hợp vừa bật lên rồi đổi sang Download Assets
                await asyncio.sleep(0.8)
                dl_recheck = await asyncio.to_thread(find_control_by_names, hwnd, DOWNLOAD_BUTTON_NAMES, False, 20, True)
                if dl_recheck is not None:
                    return "download"
                return "ready"
            await asyncio.sleep(0.8)
        return "unknown"

    async def _ensure_assets_downloaded(self, ctx: BenchmarkContext, hwnd: int, spec: Dict[str, Any]) -> bool:
        """Wait for grayed-out Start Test to settle, check folder + UI 'Download Assets', download & wait until enabled 'Start Test'."""
        asset_dir = _has_asset_folder(spec.get("asset_prefixes", []))
        dl_names = DOWNLOAD_BUTTON_NAMES
        btn_state = await self._wait_action_button_settled(ctx, hwnd, timeout_sec=15.0)

        await ctx.log_cb(
            "INFO",
            f"[{self.display_name}] Kiểm tra Asset — Folder: {asset_dir or 'Chưa có'} | UI: {btn_state}",
        )

        if btn_state == "ready" and asset_dir:
            await ctx.log_cb("INFO", f"[{self.display_name}] Asset đã sẵn sàng ({asset_dir}), bỏ qua bước Download Assets.")
            return True

        if btn_state == "ready" and not asset_dir:
            # Kiểm tra thêm 1 lần nữa nếu folder chưa thấy
            await asyncio.sleep(1.0)
            if await asyncio.to_thread(find_control_by_names, hwnd, dl_names, False, 20, True) is None:
                await ctx.log_cb("INFO", f"[{self.display_name}] Nút Start Test đã sáng (IsEnabled=True), sẵn sàng chạy.")
                return True

        layer = await asyncio.to_thread(_click_uia_or_vision, hwnd, dl_names, "puget_download_asset.png")
        if not layer:
            await ctx.log_cb("INFO", f"[{self.display_name}] Không thấy nút Download Assets — nút Start Test đã sẵn sàng.")
            return True

        # Nếu nút Download Assets vẫn còn bật (IsEnabled=True) sau 1.5s, thử bấm lại 1 lần nữa
        await asyncio.sleep(1.5)
        still_enabled = await asyncio.to_thread(find_control_by_names, hwnd, dl_names, False, 20, True)
        if still_enabled is not None:
            await asyncio.to_thread(bring_window_to_front, hwnd)
            await asyncio.sleep(0.3)
            await asyncio.to_thread(click_control, still_enabled)

        await ctx.log_cb("INFO", f"[{self.display_name}] Đã bấm Download Assets ({layer}) — đang chờ tải xong (không giới hạn thời gian theo tốc độ mạng)...")
        last_log_ts = time.monotonic()
        while True:
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()
            run_ctrl = await asyncio.to_thread(find_control_by_names, hwnd, RUN_BUTTON_NAMES, False, 20, True)
            still_dl = await asyncio.to_thread(find_control_by_names, hwnd, dl_names)
            if run_ctrl is not None and still_dl is None:
                await ctx.log_cb("SUCCESS", f"[{self.display_name}] Đã tải xong Asset, nút Start Test đã sẵn sàng!")
                return True
            rect = await asyncio.to_thread(get_window_rect, hwnd)
            screen = await asyncio.to_thread(capture_region_bgr, rect)
            if screen is not None:
                has_run = await asyncio.to_thread(ocr_find_text_center, screen, RUN_BUTTON_NAMES)
                has_dl = await asyncio.to_thread(ocr_find_text_center, screen, dl_names)
                if has_run and not has_dl:
                    await ctx.log_cb("SUCCESS", f"[{self.display_name}] Đã tải xong Asset (OCR), nút Start Test đã sẵn sàng!")
                    return True
            if (time.monotonic() - last_log_ts) >= 20.0:
                last_log_ts = time.monotonic()
                if PUGET_ASSETS_DIR.exists():
                    total_mb = sum(f.stat().st_size for f in PUGET_ASSETS_DIR.rglob("*") if f.is_file()) / (1024 * 1024)
                    await ctx.log_cb("INFO", f"[{self.display_name}] Đang tải Asset... (Tổng dung lượng thư mục assets: {total_mb:.1f} MB)")
            await asyncio.sleep(2.0)

    async def _tail_puget_log(
        self, ctx: BenchmarkContext, log_offset: int
    ) -> tuple[int, bool, bool, bool, Optional[float]]:
        """Read newly appended lines from _puget.log.
        Returns (new_offset, run_ended, dispatch_done, had_error, log_score).
        """
        if not PUGET_LOG_FILE.exists():
            return log_offset, False, False, False, None
        run_ended = False
        dispatch_done = False
        had_error = False
        log_score: Optional[float] = None
        try:
            size = PUGET_LOG_FILE.stat().st_size
            if size < log_offset:
                log_offset = 0
            if size == log_offset:
                return log_offset, False, False, False, None
            with PUGET_LOG_FILE.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(log_offset)
                chunk = f.read()
                new_offset = f.tell()
            for raw in chunk.splitlines():
                line = raw.strip()
                if not line:
                    continue
                low = line.lower()
                if "[error]" in low:
                    had_error = True
                    await ctx.log_cb("WARN", f"[PugetLog] {line}")
                elif any(k in low for k in ("loop [", "test [", "opening app:", "[score]", "run [", "dispatch end")):
                    await ctx.log_cb("INFO", f"[PugetLog] {line}")
                m = _LOG_SCORE_RE.search(line)
                if m:
                    try:
                        val = float(m.group(1))
                        if val > 0:
                            log_score = round(val, 1)
                    except ValueError:
                        pass
                if "run [" in low and "] end" in low:
                    run_ended = True
                if "dispatch end" in low:
                    dispatch_done = True
            return new_offset, run_ended, dispatch_done, had_error, log_score
        except Exception:
            return log_offset, False, False, False, None

    async def _wait_target_app_execution(
        self, ctx: BenchmarkContext, proc_names: List[str], log_offset: int
    ) -> tuple[bool, Optional[float], Optional[int]]:
        """Wait for target app, _puget.log Dispatch end, and browser result tab/window."""
        await ctx.log_cb(
            "INFO",
            f"[{self.display_name}] Đang chờ tiến trình {proc_names} & theo dõi _puget.log (KHÔNG tương tác PugetBench)...",
        )
        initial_browsers = await asyncio.to_thread(_snapshot_browser_windows)
        appeared = False
        parsed_log_score: Optional[float] = None
        dispatch_done = False
        t_launch = time.monotonic()
        while (time.monotonic() - t_launch) < 120.0:
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()
            log_offset, run_ended, d_done, _, lscore = await self._tail_puget_log(ctx, log_offset)
            if lscore is not None:
                parsed_log_score = lscore
            if d_done:
                dispatch_done = True
            if _is_any_process_running(proc_names):
                appeared = True
                break
            if dispatch_done or run_ended:
                break
            await asyncio.sleep(1.0)

        if not appeared and not dispatch_done:
            await ctx.log_cb("WARN", f"[{self.display_name}] Không thấy tiến trình {proc_names} bật lên sau 120s.")
            return False, parsed_log_score, None

        if appeared:
            await ctx.log_cb("INFO", f"[{self.display_name}] Ứng dụng mục tiêu đang chạy benchmark — giữ nguyên màn hình sạch...")
            while True:
                await ctx.wait_if_paused_cb()
                if ctx.is_aborted_cb():
                    raise asyncio.CancelledError()
                log_offset, run_ended, d_done, _, lscore = await self._tail_puget_log(ctx, log_offset)
                if lscore is not None:
                    parsed_log_score = lscore
                if d_done:
                    dispatch_done = True
                if dispatch_done and not _is_any_process_running(proc_names):
                    break
                if not _is_any_process_running(proc_names):
                    break
                await asyncio.sleep(1.5)

        # App đã tắt: chờ PugetBench tính điểm + upload xong (Dispatch end) tối đa 45s
        if not dispatch_done:
            await ctx.log_cb("INFO", f"[{self.display_name}] Ứng dụng đã tắt — đang chờ PugetBench tính điểm & upload (Dispatch end)...")
            t_score = time.monotonic()
            while (time.monotonic() - t_score) < 45.0:
                await ctx.wait_if_paused_cb()
                if ctx.is_aborted_cb():
                    raise asyncio.CancelledError()
                log_offset, _, d_done, had_error, lscore = await self._tail_puget_log(ctx, log_offset)
                if lscore is not None:
                    parsed_log_score = lscore
                if d_done:
                    dispatch_done = True
                    break
                if had_error and (time.monotonic() - t_score) > 6.0:
                    break
                await asyncio.sleep(0.5)

        # Chờ tab/cửa sổ trình duyệt kết quả mới mở lên & load xong (tối đa 15s)
        result_browser_hwnd: Optional[int] = None
        if dispatch_done:
            await ctx.log_cb("INFO", f"[{self.display_name}] Đã thấy Dispatch end — đang chờ trình duyệt mở trang kết quả...")
            t_web = time.monotonic()
            while (time.monotonic() - t_web) < 15.0:
                await ctx.wait_if_paused_cb()
                if ctx.is_aborted_cb():
                    raise asyncio.CancelledError()
                cur_browsers = await asyncio.to_thread(_snapshot_browser_windows)
                for b_hwnd, b_title in cur_browsers.items():
                    if b_hwnd not in initial_browsers or initial_browsers.get(b_hwnd) != b_title:
                        if "puget" in b_title.lower() or "benchmark" in b_title.lower() or b_hwnd not in initial_browsers:
                            result_browser_hwnd = b_hwnd
                            break
                if result_browser_hwnd is not None:
                    await asyncio.sleep(3.0)  # Đợi trang web render xong biểu đồ/điểm
                    break
                await asyncio.sleep(0.5)

        return True, parsed_log_score, result_browser_hwnd

    async def _smart_close_puget(self, ctx: BenchmarkContext, hwnd: int) -> None:
        remaining = ctx.extra.get("remaining_tests", [])
        has_more_puget = any(t.startswith("puget_") or t == "adobe_puget_suite" for t in remaining)
        if has_more_puget:
            await ctx.log_cb("INFO", f"[{self.display_name}] Còn bài test PugetBench tiếp theo — giữ nguyên cửa sổ PugetBench.")
            return

        await ctx.log_cb("INFO", f"[{self.display_name}] Không còn bài PugetBench nào — đóng sạch PugetBench (WM_CLOSE).")
        close_window_wm_close(hwnd)
        await asyncio.sleep(2.5)
        if _is_any_process_running(PUGET_PROC_NAMES):
            try:
                import psutil

                targets = {n.lower() for n in PUGET_PROC_NAMES}
                for proc in psutil.process_iter(["name"]):
                    if (proc.info.get("name") or "").lower() in targets:
                        proc.terminate()
            except Exception:
                pass

    async def run(self, ctx: BenchmarkContext) -> List[SubtestResult]:
        spec = PUGET_APP_SPECS[self.app_key]
        scores: List[float] = []
        durations: List[float] = []
        windows: List[tuple[int, int]] = []
        proof_path: Optional[str] = None
        status = "PASS"
        phase_start = time.monotonic()

        for loop_idx in range(1, ctx.loops + 1):
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()

            if ctx.mock_mode or not IS_WINDOWS:
                await ctx.log_cb("INFO", f"[{self.display_name}] (Mock) Bước 1-4: Mở PugetBench -> Chọn {self.app_key} -> Run...")
                ctx.set_mock_profile_cb("gpu_load")
                t_start_ms = ctx.time_sync.now_epoch_ms()
                t0 = time.monotonic()
                for _ in range(4):
                    await ctx.wait_if_paused_cb()
                    if ctx.is_aborted_cb():
                        raise asyncio.CancelledError()
                    await asyncio.sleep(0.5)
                t_end_ms = ctx.time_sync.now_epoch_ms()
                val = round(spec["mock_base"] + random.uniform(-180.0, 180.0), 1)
                dur = round(time.monotonic() - t0, 2)
                scores.append(val)
                durations.append(dur)
                windows.append((t_start_ms, t_end_ms))
                await ctx.log_cb("INFO", f"[{self.display_name}] Vòng {loop_idx} (Mock): Overall Score = {val} pts ({dur}s)")
            else:
                # Bước 1: Khởi chạy / tái sử dụng PugetBench
                hwnd = await self._ensure_puget_window(ctx)
                if not hwnd:
                    status = "FAIL"
                    break

                # Bước 2: Chọn icon/tab app mục tiêu trên sidebar trái
                await ctx.log_cb("INFO", f"[{self.display_name}] Chọn app {spec['app_tab_names'][0]} trên sidebar PugetBench...")
                tab_layer = await asyncio.to_thread(_select_puget_sidebar_app, hwnd, spec)
                if tab_layer:
                    await ctx.log_cb("INFO", f"[{self.display_name}] Đã chọn {spec['app_tab_names'][0]} qua {tab_layer}.")
                else:
                    await ctx.log_cb("WARN", f"[{self.display_name}] Không xác nhận được tab {spec['app_tab_names'][0]}, kiểm tra tiếp giao diện hiện tại.")
                await asyncio.sleep(1.0)

                # Bước 3: Kiểm tra & tải Asset nếu thiếu
                if not await self._ensure_assets_downloaded(ctx, hwnd, spec):
                    status = "FAIL"
                    break

                # Bước 4: Ghi nhận vị trí _puget.log, đánh dấu active_run_start & bấm Start Test / Run
                log_offset = PUGET_LOG_FILE.stat().st_size if PUGET_LOG_FILE.exists() else 0
                t_start_ms = ctx.time_sync.now_epoch_ms()
                t0 = time.monotonic()
                await ctx.log_cb("INFO", f"[{self.display_name}] Bắt đầu Benchmark (active_run_start) — Vòng {loop_idx}/{ctx.loops}...")
                run_layer = await asyncio.to_thread(_click_uia_or_vision, hwnd, RUN_BUTTON_NAMES, "puget_run_benchmark.png")
                if not run_layer:
                    await ctx.log_cb("ERROR", f"[{self.display_name}] Không tìm thấy nút Start Test / Run Benchmark.")
                    status = "FAIL"
                    break
                await ctx.log_cb("INFO", f"[{self.display_name}] Đã bấm Start Test qua {run_layer}.")

                # Bước 5: Chờ tiến trình app mục tiêu chạy, Dispatch end & mở tab web kết quả
                ok_exec, log_score, browser_hwnd = await self._wait_target_app_execution(ctx, spec["process_names"], log_offset)
                t_end_ms = ctx.time_sync.now_epoch_ms()
                dur = round(time.monotonic() - t0, 2)
                durations.append(dur)
                windows.append((t_start_ms, t_end_ms))
                if not ok_exec:
                    status = "WARN"

                # Bước 6: Chỉ chụp proof khi GUI Visual được bật; luôn trích xuất điểm từ _puget.log / UIA
                if ctx.visual_gui_mode:
                    target_hwnd = browser_hwnd or hwnd
                    await asyncio.to_thread(maximize_window, target_hwnd)
                    await asyncio.sleep(0.8)
                    proof_name = f"proof_pugetbench_{self.app_key}"
                    proof_path = await ctx.screenshot_cb(proof_name)
                else:
                    proof_path = None

                score_val = log_score
                if score_val is None:
                    uia_texts = await asyncio.to_thread(extract_all_texts, hwnd)
                    parsed = extract_pugetbench_scores(uia_texts)
                    if parsed["overall_score"] is None and proof_path:
                        ocr_texts = await asyncio.to_thread(ocr_image_texts, Path(proof_path))
                        parsed = extract_pugetbench_scores(ocr_texts)
                    score_val = parsed["overall_score"]
                if score_val is None:
                    await ctx.log_cb("WARN", f"[{self.display_name}] Không đọc được Overall Score tự động.")
                    score_val = 0.0
                    if status == "PASS":
                        status = "WARN"
                else:
                    await ctx.log_cb("SUCCESS", f"[{self.display_name}] Overall Score = {score_val} pts ({dur}s)")
                scores.append(float(score_val))

                # Bước 7: Đóng PugetBench thông minh sau vòng cuối
                if loop_idx == ctx.loops or ((time.monotonic() - phase_start) / 60.0) >= ctx.max_minutes:
                    await self._smart_close_puget(ctx, hwnd)

            if ((time.monotonic() - phase_start) / 60.0) >= ctx.max_minutes and loop_idx < ctx.loops:
                break

        return [
            SubtestResult(
                test_id=self.plugin_id,
                name=self.display_name,
                category="Creator & AI",
                unit="pts",
                higher_is_better=True,
                scores=scores,
                durations_sec=durations,
                active_windows=windows,
                proof_screenshot=proof_path,
                status=status,
                primary_temp_sensor="gpu_temp_c",
            )
        ]


class PugetPhotoshopPlugin(PugetBenchAppPlugin):
    app_key = "photoshop"


class PugetPremierePlugin(PugetBenchAppPlugin):
    app_key = "premiere"


class PugetAfterEffectsPlugin(PugetBenchAppPlugin):
    app_key = "after_effects"


class PugetLightroomPlugin(PugetBenchAppPlugin):
    app_key = "lightroom"


class PugetDaVinciResolvePlugin(PugetBenchAppPlugin):
    app_key = "davinci_resolve"
