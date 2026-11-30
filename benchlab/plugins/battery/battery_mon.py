"""PassMark BatteryMon Plugin (Energy Saver + 30m Discharge + Proof Screenshot + Total Time)."""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

from benchlab.core.system_tuner import set_power_mode
from benchlab.plugins.base_plugin import BenchmarkContext, IBenchmarkPlugin, SubtestResult
from benchlab.telemetry.battery_sensors import read_battery_snapshot

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = PROJECT_ROOT / "tools"
TIME_HMS_RE = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")


class BatteryMonPlugin(IBenchmarkPlugin):
    """Runs PassMark BatteryMon in Energy Saver mode for 30 minutes and captures Total Time + Screenshot."""

    plugin_id = "battery_mon"
    display_name = "BatteryMon (PassMark) — 30m Energy Saver"
    manages_hwinfo_logging = True

    def _find_executable(self) -> Optional[Path]:
        candidates = [
            Path(r"C:\Program Files (x86)\BatteryMon\BatteryMon.exe"),
            Path(r"C:\Program Files\BatteryMon\BatteryMon.exe"),
            TOOLS_DIR / "batterymon" / "BatteryMon.exe",
        ]
        for p in candidates:
            if p.exists():
                return p
        return None

    def _find_bmon_hwnd(self) -> Optional[int]:
        if not IS_WINDOWS:
            return None
        try:
            import win32gui

            found: List[int] = []

            def _cb(hwnd: int, _lp: int) -> bool:
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd) or ""
                    if "batterymon" in title.lower():
                        found.append(hwnd)
                        return False
                return True

            win32gui.EnumWindows(_cb, 0)
            return found[0] if found else None
        except Exception:
            return None

    def _click_bmon_button(self, hwnd: int, label: str) -> bool:
        if not IS_WINDOWS:
            return False
        try:
            import win32con
            import win32gui

            clicked = False

            def _cb(chwnd: int, _lp: int) -> bool:
                nonlocal clicked
                txt = (win32gui.GetWindowText(chwnd) or "").replace("&", "").strip().lower()
                if txt == label.lower():
                    win32gui.PostMessage(chwnd, win32con.BM_CLICK, 0, 0)
                    clicked = True
                    return False
                return True

            win32gui.EnumChildWindows(hwnd, _cb, 0)
            if clicked:
                return True
        except Exception:
            pass
        return False

    def _read_total_time_minutes(self, hwnd: Optional[int]) -> Optional[float]:
        """Read 'Total time' (HH:MM or HH:MM:SS) from BatteryMon child controls."""
        if not IS_WINDOWS or not hwnd:
            return None
        try:
            import win32gui

            texts: List[str] = []

            def _cb(chwnd: int, _lp: int) -> bool:
                t = (win32gui.GetWindowText(chwnd) or "").strip()
                if t:
                    texts.append(t)
                return True

            win32gui.EnumChildWindows(hwnd, _cb, 0)
            for idx, txt in enumerate(texts):
                low = txt.lower()
                if "total time" in low or "estimated" in low:
                    # Check same string or next few sibling controls for HH:MM(:SS)
                    for candidate in texts[idx : idx + 4]:
                        m = TIME_HMS_RE.search(candidate)
                        if m:
                            h = int(m.group(1))
                            mn = int(m.group(2))
                            s = int(m.group(3) or 0)
                            return round(h * 60.0 + mn + s / 60.0, 1)
        except Exception:
            pass
        return None

    async def pre_test_hook(self, ctx: BenchmarkContext) -> None:
        if not ctx.mock_mode and IS_WINDOWS:
            res = await asyncio.to_thread(set_power_mode, "efficiency")
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", "100"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                )
                await asyncio.to_thread(
                    subprocess.run,
                    ["powercfg", "/setactive", "SCHEME_CURRENT"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                )
            except Exception:
                pass
            await ctx.log_cb("INFO", f"[BatteryMon] Bật Energy Saver + Best Power Efficiency ({res.get('message', 'OK')}).")
        else:
            await ctx.log_cb("INFO", "[BatteryMon] (Mock) Đã chuyển Power Mode -> Energy Saver / Best Power Efficiency.")

    async def post_test_hook(self, ctx: BenchmarkContext, results: List[SubtestResult]) -> None:
        if not ctx.mock_mode and IS_WINDOWS:
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", "20"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                )
                await asyncio.to_thread(set_power_mode, "performance")
            except Exception:
                pass

    async def run(self, ctx: BenchmarkContext) -> List[SubtestResult]:
        exe_path = None if ctx.mock_mode else self._find_executable()
        if not ctx.mock_mode and IS_WINDOWS and exe_path is None:
            raise FileNotFoundError("Không tìm thấy BatteryMon.exe (C:\\Program Files (x86)\\BatteryMon\\BatteryMon.exe).")

        wait_minutes = 30.0 if ctx.max_minutes == 10.0 else float(ctx.max_minutes)
        wait_sec = 5.0 if ctx.mock_mode else max(60.0, wait_minutes * 60.0)

        t_start_ms = ctx.time_sync.now_epoch_ms()
        t0 = time.monotonic()
        snap0 = read_battery_snapshot() if (IS_WINDOWS and not ctx.mock_mode) else None
        start_pct = float(snap0.battery_pct) if snap0 else 100.0

        proc = None
        if not ctx.mock_mode and IS_WINDOWS and exe_path is not None:
            proc = subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
            await asyncio.sleep(2.5)
            hwnd = self._find_bmon_hwnd()
            if hwnd:
                try:
                    import win32gui

                    win32gui.SetForegroundWindow(hwnd)
                except Exception:
                    pass
                started = self._click_bmon_button(hwnd, "Start")
                await ctx.log_cb("INFO", f"[BatteryMon] Đã bấm Start ({'OK' if started else 'Chờ kiểm tra'}) — Đợi {wait_minutes:.0f} phút...")
            else:
                await ctx.log_cb("WARN", "[BatteryMon] Không tìm thấy cửa sổ BatteryMon để tự bấm Start.")
        else:
            ctx.set_mock_profile_cb("battery_drain")
            await ctx.log_cb("INFO", f"[BatteryMon] (Mock) Bắt đầu đo pin {wait_minutes:.0f} phút (giả lập 5s)...")

        last_log_min = -1
        try:
            while (time.monotonic() - t0) < wait_sec:
                await ctx.wait_if_paused_cb()
                if ctx.is_aborted_cb():
                    raise asyncio.CancelledError()
                elapsed_min = int((time.monotonic() - t0) / 60.0)
                if not ctx.mock_mode and elapsed_min > 0 and elapsed_min % 5 == 0 and elapsed_min != last_log_min:
                    last_log_min = elapsed_min
                    cur_bat = read_battery_snapshot()
                    await ctx.log_cb(
                        "INFO",
                        f"[BatteryMon] Đã chạy {elapsed_min}/{wait_minutes:.0f}p | Pin còn {cur_bat.battery_pct if cur_bat else '?'}%",
                    )
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            if proc and proc.poll() is None:
                proc.terminate()
            raise

        dur = round(time.monotonic() - t0, 2)
        t_end_ms = ctx.time_sync.now_epoch_ms()

        proof_path: Optional[str] = None
        total_time_min: Optional[float] = None
        if not ctx.mock_mode and IS_WINDOWS:
            hwnd = self._find_bmon_hwnd()
            if hwnd:
                try:
                    import win32con
                    import win32gui

                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    win32gui.SetForegroundWindow(hwnd)
                    await asyncio.sleep(0.5)
                except Exception:
                    pass
                total_time_min = self._read_total_time_minutes(hwnd)
            # Capture screenshot of BatteryMon result (with Total time visible) before closing
            if not ctx.mock_mode:
                try:
                    from PIL import ImageGrab

                    out_png = ctx.run_dir / "raw_logs" / "proof_battery_mon.png"
                    out_png.parent.mkdir(parents=True, exist_ok=True)
                    img = await asyncio.to_thread(ImageGrab.grab)
                    await asyncio.to_thread(img.save, str(out_png))
                    proof_path = str(out_png)
                    await ctx.log_cb("INFO", "Đã lưu ảnh kết quả BatteryMon: raw_logs/proof_battery_mon.png")
                except Exception as exc:
                    await ctx.log_cb("WARN", f"Không chụp được ảnh BatteryMon: {exc}")
            if hwnd:
                self._click_bmon_button(hwnd, "Stop")
                await asyncio.sleep(0.3)
            if proc and proc.poll() is None:
                proc.terminate()
        else:
            total_time_min = 485.0  # ~8h05m realistic Energy Saver mock total time

        if total_time_min is None:
            end_bat = read_battery_snapshot() if (IS_WINDOWS and not ctx.mock_mode) else None
            end_pct = float(end_bat.battery_pct) if end_bat else start_pct
            drop = max(1.0, start_pct - end_pct)
            total_time_min = round((dur / 60.0) / drop * 100.0, 1)

        await ctx.log_cb("INFO", f"[BatteryMon] Hoàn tất! Total time ước tính: {total_time_min:.1f} phút ({dur}s thực đo)")

        return [
            SubtestResult(
                test_id="battery_mon",
                name="BatteryMon (PassMark) 30m",
                category="Battery Life (DC)",
                unit="min",
                higher_is_better=True,
                scores=[total_time_min],
                durations_sec=[dur],
                active_windows=[(t_start_ms, t_end_ms)],
                proof_screenshot=proof_path,
                status="PASS",
                primary_temp_sensor="cpu_temp_c",
            )
        ]
