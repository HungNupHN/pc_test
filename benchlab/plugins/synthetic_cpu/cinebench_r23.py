"""Cinebench R23 Plugin (Sequential: All Multi-Core -> Smart Cooldown -> All Single-Core)."""

from __future__ import annotations

import asyncio
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

from benchlab.automation.dpi_scaler import (
    bring_window_to_front,
    close_window_wm_close,
    find_window_by_title_or_process,
    get_window_rect,
)
from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy
from benchlab.automation.layers.layer3_extractor import _get_ocr_engine, ocr_detect_boxes
from benchlab.core.paths import get_app_root
from benchlab.plugins.base_plugin import BenchmarkContext, IBenchmarkPlugin, SubtestResult

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = get_app_root()
TOOLS_DIR = PROJECT_ROOT / "tools"
CB_SCORE_RE = re.compile(r"CB\s+([\d.]+)")
PTS_NUM_RE = re.compile(r"([0-9][0-9,\s]{2,10})\s*(?:pts)?", re.IGNORECASE)
CB_RANKING_CPUX_RE = re.compile(r"^CBCPUX=([\d.]+)", re.MULTILINE)
CB_RANKING_CPU1_RE = re.compile(r"^CBCPU1=([\d.]+)", re.MULTILINE)


def _send_escape_key() -> None:
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        VK_ESCAPE = 0x1B
        ctypes.windll.user32.keybd_event(VK_ESCAPE, 0, 0, 0)
        time.sleep(0.03)
        ctypes.windll.user32.keybd_event(VK_ESCAPE, 0, 2, 0)
    except Exception:
        pass


class CinebenchR23Plugin(IBenchmarkPlugin):
    """Runs Cinebench R23 Multi-Core completely, cools down, then runs Single-Core completely."""

    plugin_id = "cbr23_single_multi"
    display_name = "Cinebench R23 (Single + Multi-Core)"
    manages_hwinfo_logging = True

    def _find_executable(self) -> Optional[Path]:
        candidates = [
            TOOLS_DIR / "cinebench_r23" / "Cinebench.exe",
            Path(r"C:\Program Files\CinebenchR23\Cinebench.exe"),
        ]
        for p in candidates:
            if p.exists():
                return p
        sub = TOOLS_DIR / "cinebench_r23"
        if sub.exists():
            for m in sub.rglob("Cinebench.exe"):
                return m
        return None

    @staticmethod
    def _read_latest_cb_ranking_scores() -> Tuple[Optional[float], Optional[float], Optional[Path]]:
        """Read CBCPUX (Multi) and CBCPU1 (Single) from newest file in Documents/MAXON/*/cb_ranking/*.txt."""
        maxon_dir = Path.home() / "Documents" / "MAXON"
        if not maxon_dir.exists():
            return None, None, None
        candidates = [p for p in maxon_dir.rglob("cb_ranking/*.txt") if p.is_file()]
        if not candidates:
            return None, None, None
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        latest = candidates[0]
        try:
            text = latest.read_text(encoding="utf-8", errors="replace")
            mx = CB_RANKING_CPUX_RE.search(text)
            m1 = CB_RANKING_CPU1_RE.search(text)
            multi_val = round(float(mx.group(1)), 1) if mx else None
            single_val = round(float(m1.group(1)), 1) if m1 else None
            return multi_val, single_val, latest
        except Exception:
            return None, None, latest

    @staticmethod
    def _capture_cb_ocr(hwnd: int) -> Tuple[Optional[Tuple[int, int, int, int]], List[Tuple[int, int, str, float]]]:
        rect = get_window_rect(hwnd)
        scr = capture_region_bgr(rect)
        if scr is None:
            return rect, []
        return rect, ocr_detect_boxes(scr)

    @staticmethod
    def _find_duration_dropdown_xy(hwnd: int, dur_row_y: int) -> Optional[Tuple[int, int, str]]:
        """Locate the clickable dropdown value ('Off', '30 min...') on the Minimum Test Duration row.
        Handles merged OCR boxes like 'Minimum Test Duration Off' by aiming at the right end ('Off').
        """
        rect = get_window_rect(hwnd)
        scr = capture_region_bgr(rect)
        if scr is None:
            return None
        try:
            engine = _get_ocr_engine()
            result, _ = engine(scr)
        except Exception:
            return None
        if not result:
            return None

        for item in result:
            if len(item) < 3:
                continue
            box, text = item[0], str(item[1]).strip()
            low = text.lower()
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            x1, x2 = min(xs), max(xs)
            cy = int(sum(ys) / len(ys))
            if abs(cy - dur_row_y) > 45:
                continue
            if any(k in low for k in ("off", "30 min", "stability", "throttl", "disabled")):
                if "minimum" in low or "duration" in low:
                    # Merged OCR box: click near the right end where 'Off' / '30 minutes' is located
                    click_x = int(x1 + (x2 - x1) * 0.90)
                else:
                    click_x = int((x1 + x2) / 2)
                return click_x, cy, text
        return None

    @staticmethod
    def _find_row_start_button(
        boxes: List[Tuple[int, int, str, float]], row_keywords: Tuple[str, ...]
    ) -> Optional[Tuple[int, int]]:
        """Find (cx, cy) of the 'Start' button on the same row as Multi Core / Single Core."""
        row_y: Optional[int] = None
        for _cx, cy, txt, _conf in boxes:
            low = txt.lower()
            if any(kw in low for kw in row_keywords):
                row_y = cy
                break
        if row_y is None:
            return None

        candidates = [
            (cx, cy, abs(cy - row_y))
            for cx, cy, txt, _conf in boxes
            if txt.strip().lower() == "start" and abs(cy - row_y) <= 55
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[2])
        return candidates[0][0], candidates[0][1]

    @staticmethod
    def _is_row_still_rendering(
        boxes: List[Tuple[int, int, str, float]], row_keywords: Tuple[str, ...]
    ) -> bool:
        """Return True while 'Stop' / 'Rendering' is active on the row or 'Start' has not returned."""
        row_y: Optional[int] = None
        for _cx, cy, txt, _conf in boxes:
            if any(kw in txt.lower() for kw in row_keywords):
                row_y = cy
                break
        if row_y is None:
            return True

        for _cx, cy, txt, _conf in boxes:
            if abs(cy - row_y) <= 60:
                low = txt.strip().lower()
                if low == "stop" or "rendering" in low:
                    return True
        for _cx, cy, txt, _conf in boxes:
            if abs(cy - row_y) <= 55 and txt.strip().lower() == "start":
                return False
        return True

    @staticmethod
    def _extract_row_score(
        boxes: List[Tuple[int, int, str, float]], row_keywords: Tuple[str, ...], min_val: float
    ) -> Optional[float]:
        """Extract numeric score (pts) on the target row via RapidOCR."""
        row_anchor: Optional[Tuple[int, int]] = None
        for cx, cy, txt, _conf in boxes:
            if any(kw in txt.lower() for kw in row_keywords):
                row_anchor = (cx, cy)
                break
        if row_anchor is None:
            return None
        rx, ry = row_anchor

        best: Optional[float] = None
        for cx, cy, txt, _conf in boxes:
            if abs(cy - ry) <= 55 and cx > rx:
                low = txt.lower()
                if "start" in low or "stop" in low or "core" in low:
                    continue
                for m in PTS_NUM_RE.finditer(txt):
                    raw = m.group(1).replace(",", "").replace(" ", "").strip()
                    if not raw:
                        continue
                    try:
                        val = float(raw)
                        if min_val <= val <= 500000.0:
                            if "pts" in low:
                                return val
                            if best is None or val > best:
                                best = val
                    except ValueError:
                        continue
        return best

    async def _prepare_gui_window(self, ctx: BenchmarkContext, exe_path: Path) -> tuple[Optional[int], Optional[subprocess.Popen]]:
        """Launch Cinebench R23 GUI, accept EULA if present, and ensure File -> 10 minutes is selected."""
        hwnd = await asyncio.to_thread(find_window_by_title_or_process, ["CINEBENCH", "Cinebench"], ["Cinebench.exe"])
        proc: Optional[subprocess.Popen] = None
        if not hwnd:
            await ctx.log_cb("INFO", f"[Cinebench R23] Đang mở giao diện GUI: {exe_path}")
            proc = subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
            for _ in range(25):
                await ctx.wait_if_paused_cb()
                if ctx.is_aborted_cb():
                    raise asyncio.CancelledError()
                hwnd = await asyncio.to_thread(find_window_by_title_or_process, ["CINEBENCH", "Cinebench"], ["Cinebench.exe"])
                if hwnd:
                    break
                await asyncio.sleep(1.0)

        if not hwnd:
            await ctx.log_cb("ERROR", "[Cinebench R23] Không tìm thấy cửa sổ Cinebench R23.")
            return None, proc

        await asyncio.to_thread(bring_window_to_front, hwnd)
        try:
            import win32con
            import win32gui

            await asyncio.to_thread(win32gui.ShowWindow, hwnd, win32con.SW_MAXIMIZE)
        except Exception:
            pass
        await asyncio.sleep(3.0)

        # 1. Chấp nhận điều khoản (Accept EULA) nếu có
        rect, boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
        ox = rect[0] if rect else 0
        oy = rect[1] if rect else 0
        accept_hit = next(
            ((cx, cy, txt) for cx, cy, txt, _ in boxes if txt.strip().lower() in ("accept", "i accept", "agree")),
            None,
        )
        if accept_hit:
            await ctx.log_cb("INFO", f"[Cinebench R23] Phát hiện hộp thoại điều khoản ({accept_hit[2]}), đang bấm Accept...")
            await asyncio.to_thread(click_screen_xy, ox + accept_hit[0], oy + accept_hit[1])
            await asyncio.sleep(2.0)
            rect, boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
            ox = rect[0] if rect else 0
            oy = rect[1] if rect else 0
        else:
            await ctx.log_cb("INFO", "[Cinebench R23] Không thấy hộp thoại điều khoản, bỏ qua.")

        # 2. Bấm File -> Advanced benchmark -> Minimum Test Duration -> 10 minutes
        rect, boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
        ox = rect[0] if rect else 0
        oy = rect[1] if rect else 0

        def _has_min_duration_row(bxs: List[Tuple[int, int, str, float]]) -> Optional[int]:
            for _cx, cy, txt, _ in bxs:
                if "minimum test duration" in txt.lower() or "test duration" in txt.lower():
                    return cy
            return None

        dur_row_y = _has_min_duration_row(boxes)
        if dur_row_y is None:
            file_hit = next(
                ((cx, cy) for cx, cy, txt, _ in boxes if txt.strip().lower() == "file" and cy < 140 and cx < 260),
                None,
            )
            if file_hit:
                await ctx.log_cb("INFO", "[Cinebench R23] Đang mở File -> bật Advanced benchmark...")
                await asyncio.to_thread(click_screen_xy, ox + file_hit[0], oy + file_hit[1])
                await asyncio.sleep(0.8)
                _, menu_boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
                adv_hit = next(
                    ((cx, cy) for cx, cy, txt, _ in menu_boxes if "advanced benchmark" in txt.lower() or "advanced" in txt.lower()),
                    None,
                )
                if adv_hit:
                    await asyncio.to_thread(click_screen_xy, ox + adv_hit[0], oy + adv_hit[1])
                    await asyncio.sleep(0.9)
                    _, boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
                    dur_row_y = _has_min_duration_row(boxes)
                else:
                    await asyncio.to_thread(_send_escape_key)
                    await asyncio.sleep(0.4)
            else:
                await ctx.log_cb("WARN", "[Cinebench R23] Không thấy nút File trên thanh trên cùng.")

        if dur_row_y is not None:
            # Kiểm tra giá trị hiện tại trên hàng Minimum Test Duration
            already_10m = any(
                abs(cy - dur_row_y) <= 45 and ("10 minutes" in txt.lower() or "10 min" in txt.lower())
                for _cx, cy, txt, _ in boxes
            )
            if already_10m:
                await ctx.log_cb("INFO", "[Cinebench R23] Minimum Test Duration đã ở mức 10 minutes.")
            else:
                # Tìm ô dropdown ("Off", "30 minutes...", v.v.) cùng hàng Minimum Test Duration (nhắm đúng phần 'Off' bên phải)
                dropdown_hit = await asyncio.to_thread(self._find_duration_dropdown_xy, hwnd, dur_row_y)
                if dropdown_hit:
                    await ctx.log_cb("INFO", f"[Cinebench R23] Đang đổi Minimum Test Duration từ '{dropdown_hit[2]}' -> '10 minutes'...")
                    await asyncio.to_thread(click_screen_xy, ox + dropdown_hit[0], oy + dropdown_hit[1])
                    await asyncio.sleep(0.7)
                    _, dd_boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
                    ten_hit = next(
                        ((cx, cy) for cx, cy, txt, _ in dd_boxes if "10 minutes" in txt.lower() or "10 min" in txt.lower()),
                        None,
                    )
                    if ten_hit:
                        await asyncio.to_thread(click_screen_xy, ox + ten_hit[0], oy + ten_hit[1])
                        await ctx.log_cb("SUCCESS", "[Cinebench R23] Đã chuyển Minimum Test Duration sang 10 minutes!")
                        await asyncio.sleep(0.5)
                    else:
                        await asyncio.to_thread(_send_escape_key)
                        await ctx.log_cb("WARN", "[Cinebench R23] Không thấy lựa chọn '10 minutes' trong dropdown.")
                else:
                    await ctx.log_cb("WARN", "[Cinebench R23] Không tìm thấy ô dropdown cạnh Minimum Test Duration.")
        else:
            await ctx.log_cb("WARN", "[Cinebench R23] Chưa hiện dòng Minimum Test Duration sau khi mở File.")

        return hwnd, proc

    async def _run_gui_phase(
        self,
        ctx: BenchmarkContext,
        hwnd: int,
        row_keywords: Tuple[str, ...],
        label: str,
        hwinfo_csv: str,
        proof_name: str,
        min_score_val: float,
    ) -> tuple[List[float], List[float], List[tuple[int, int]], Optional[str]]:
        """Click Start on Multi-Core or Single-Core, log HWiNFO, poll every 60s, screenshot & extract score."""
        await asyncio.to_thread(bring_window_to_front, hwnd)
        await asyncio.sleep(0.5)
        rect, boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
        ox = rect[0] if rect else 0
        oy = rect[1] if rect else 0

        start_xy = self._find_row_start_button(boxes, row_keywords)
        if start_xy is None:
            raise RuntimeError(f"Không tìm thấy nút Start cho {label} trên giao diện Cinebench R23.")

        if ctx.start_log_cb:
            await ctx.start_log_cb(hwinfo_csv)

        t_start_ms = ctx.time_sync.now_epoch_ms()
        t0 = time.monotonic()
        try:
            await ctx.log_cb("INFO", f"[Cinebench R23] Bấm Start ({label}) và bắt đầu ghi HWiNFO64...")
            await asyncio.to_thread(click_screen_xy, ox + start_xy[0], oy + start_xy[1])
            await asyncio.sleep(10.0)

            while True:
                # Kiểm tra mỗi 1 phút (chia nhỏ 1s để phản hồi Pause / Emergency Stop ngay)
                for _ in range(60):
                    await ctx.wait_if_paused_cb()
                    if ctx.is_aborted_cb():
                        raise asyncio.CancelledError()
                    await asyncio.sleep(1.0)

                _, cur_boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
                still_running = self._is_row_still_rendering(cur_boxes, row_keywords)
                elapsed_min = round((time.monotonic() - t0) / 60.0, 1)
                if still_running:
                    await ctx.log_cb("INFO", f"[Cinebench R23] {label} vẫn đang render ({elapsed_min} phút)...")
                else:
                    await ctx.log_cb("INFO", f"[Cinebench R23] {label} đã render xong ({elapsed_min} phút)!")
                    break
        finally:
            if ctx.stop_log_cb:
                await ctx.stop_log_cb()

        dur = round(time.monotonic() - t0, 2)
        t_end_ms = ctx.time_sync.now_epoch_ms()

        await asyncio.to_thread(bring_window_to_front, hwnd)
        await asyncio.sleep(0.6)
        proof_path = await ctx.screenshot_cb(proof_name)

        _, final_boxes = await asyncio.to_thread(self._capture_cb_ocr, hwnd)
        score = self._extract_row_score(final_boxes, row_keywords, min_val=min_score_val)
        if score is None:
            await ctx.log_cb("WARN", f"[Cinebench R23] Không đọc được điểm {label} tự động qua OCR.")
            score = 0.0
        else:
            await ctx.log_cb("SUCCESS", f"[Cinebench R23] {label} (GUI): {score} pts ({dur}s)")

        return [score], [dur], [(t_start_ms, t_end_ms)], proof_path

    async def _run_pass(
        self,
        ctx: BenchmarkContext,
        exe_path: Optional[Path],
        flag: str,
        label: str,
        mock_base_score: float,
        proof_name: str,
    ) -> tuple[List[float], List[float], List[tuple[int, int]], Optional[str]]:
        scores: List[float] = []
        durations: List[float] = []
        windows: List[tuple[int, int]] = []
        proof_path: Optional[str] = None
        phase_start = time.monotonic()

        for loop_idx in range(1, ctx.loops + 1):
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()

            await ctx.log_cb("INFO", f"[Cinebench R23] Đang chạy {label} — Vòng {loop_idx}/{ctx.loops}...")
            t_start_ms = ctx.time_sync.now_epoch_ms()
            t0 = time.monotonic()

            if ctx.mock_mode or not IS_WINDOWS or exe_path is None:
                ctx.set_mock_profile_cb("cpu_load")
                for _ in range(5):
                    await ctx.wait_if_paused_cb()
                    if ctx.is_aborted_cb():
                        raise asyncio.CancelledError()
                    await asyncio.sleep(0.5)
                score = round(mock_base_score + random.uniform(-45.0, 45.0), 1)
                dur = round(time.monotonic() - t0, 2)
                await ctx.log_cb("INFO", f"[Cinebench R23] {label} Vòng {loop_idx} (Mock): {score} pts ({dur}s)")
            else:
                cmd = [str(exe_path), flag, "g_CinebenchMinimumTestDuration=1", "g_AcceptEULA=true"]
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=str(exe_path.parent),
                )
                stdout_lines: List[str] = []
                assert proc.stdout is not None
                while True:
                    await ctx.wait_if_paused_cb()
                    if ctx.is_aborted_cb():
                        proc.kill()
                        raise asyncio.CancelledError()
                    try:
                        raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=1.0)
                    except asyncio.TimeoutError:
                        if proc.returncode is not None:
                            break
                        continue
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line:
                        stdout_lines.append(line)
                await proc.wait()
                dur = round(time.monotonic() - t0, 2)
                full_out = "\n".join(stdout_lines)
                matches = CB_SCORE_RE.findall(full_out)
                if not matches:
                    raise RuntimeError(f"Không parse được điểm Cinebench R23 ({label}). Output: {full_out[-200:]}")
                score = float(matches[-1])
                await ctx.log_cb("INFO", f"[Cinebench R23] {label} Vòng {loop_idx}: {score} pts ({dur}s)")

            t_end_ms = ctx.time_sync.now_epoch_ms()
            scores.append(score)
            durations.append(dur)
            windows.append((t_start_ms, t_end_ms))

            elapsed_min = (time.monotonic() - phase_start) / 60.0
            if elapsed_min >= ctx.max_minutes and loop_idx < ctx.loops:
                await ctx.log_cb("WARN", f"[Cinebench R23] {label} chạm giới hạn {ctx.max_minutes}p -> kết thúc sớm sau {loop_idx} vòng.")
                break

        return scores, durations, windows, proof_path

    async def run(self, ctx: BenchmarkContext) -> List[SubtestResult]:
        exe_path = None if ctx.mock_mode else self._find_executable()
        if not ctx.mock_mode and IS_WINDOWS and exe_path is None:
            raise FileNotFoundError("Không tìm thấy Cinebench R23 (tools/cinebench_r23/Cinebench.exe).")

        if ctx.visual_gui_mode and not ctx.mock_mode and IS_WINDOWS and exe_path is not None:
            hwnd, proc = await self._prepare_gui_window(ctx, exe_path)
            if not hwnd:
                raise RuntimeError("Không mở được giao diện Cinebench R23.")
            try:
                multi_scores, multi_durs, multi_wins, proof_multi = await self._run_gui_phase(
                    ctx,
                    hwnd,
                    ("multi core", "multicore"),
                    "Multi-Core",
                    "hwinfo_cb_r23_multi.csv",
                    "proof_cb_r23_multi",
                    min_score_val=500.0,
                )
                await ctx.cooldown_cb("Cinebench R23 (Multi-Core -> Single-Core)")
                single_scores, single_durs, single_wins, proof_single = await self._run_gui_phase(
                    ctx,
                    hwnd,
                    ("single core", "singlecore"),
                    "Single-Core",
                    "hwinfo_cb_r23_single.csv",
                    "proof_cb_r23_single",
                    min_score_val=200.0,
                )
            finally:
                await ctx.log_cb("INFO", "[Cinebench R23] Đang đóng Cinebench R23...")
                await asyncio.to_thread(close_window_wm_close, hwnd)
                await asyncio.sleep(2.5)
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                    await asyncio.sleep(0.5)

            cb_multi, cb_single, ranking_file = await asyncio.to_thread(self._read_latest_cb_ranking_scores)
            if ranking_file is not None:
                if cb_multi is not None:
                    multi_scores = [cb_multi]
                if cb_single is not None:
                    single_scores = [cb_single]
                await ctx.log_cb(
                    "SUCCESS",
                    f"[Cinebench R23] Đọc điểm chính xác từ {ranking_file.name}: Multi-Core = {multi_scores[0]} pts | Single-Core = {single_scores[0]} pts",
                )
            else:
                await ctx.log_cb("WARN", "[Cinebench R23] Không tìm thấy file kết quả trong Documents\\MAXON\\...\\cb_ranking, giữ điểm OCR.")
        else:
            # 1. ALL Multi-Core loops first (with dedicated HWiNFO64 CSV log)
            if ctx.start_log_cb:
                await ctx.start_log_cb("hwinfo_cb_r23_multi.csv")
            try:
                multi_scores, multi_durs, multi_wins, proof_multi = await self._run_pass(
                    ctx, exe_path, "g_CinebenchCpuXTest=true", "Multi-Core", mock_base_score=14280.0, proof_name="proof_cb_r23_multi"
                )
            finally:
                if ctx.stop_log_cb:
                    await ctx.stop_log_cb()

            # 2. Smart Cooldown once between Multi-Core and Single-Core
            await ctx.cooldown_cb("Cinebench R23 (Multi-Core -> Single-Core)")

            # 3. ALL Single-Core loops second (with dedicated HWiNFO64 CSV log)
            if ctx.start_log_cb:
                await ctx.start_log_cb("hwinfo_cb_r23_single.csv")
            try:
                single_scores, single_durs, single_wins, proof_single = await self._run_pass(
                    ctx, exe_path, "g_CinebenchCpu1Test=true", "Single-Core", mock_base_score=1785.0, proof_name="proof_cb_r23_single"
                )
            finally:
                if ctx.stop_log_cb:
                    await ctx.stop_log_cb()

        return [
            SubtestResult(
                test_id="cb_r23_multi",
                name="Cinebench R23 Multi-Core",
                category="CPU Synthetic",
                unit="pts",
                higher_is_better=True,
                scores=multi_scores,
                durations_sec=multi_durs,
                active_windows=multi_wins,
                proof_screenshot=proof_multi,
                status="PASS",
                primary_temp_sensor="cpu_temp_c",
            ),
            SubtestResult(
                test_id="cb_r23_single",
                name="Cinebench R23 Single-Core",
                category="CPU Synthetic",
                unit="pts",
                higher_is_better=True,
                scores=single_scores,
                durations_sec=single_durs,
                active_windows=single_wins,
                proof_screenshot=proof_single,
                status="PASS",
                primary_temp_sensor="cpu_temp_c",
            ),
        ]
