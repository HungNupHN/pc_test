"""Cinebench R23 Plugin (Sequential: All Multi-Core -> Smart Cooldown -> All Single-Core)."""

from __future__ import annotations

import asyncio
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

from benchlab.plugins.base_plugin import BenchmarkContext, IBenchmarkPlugin, SubtestResult

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = PROJECT_ROOT / "tools"
CB_SCORE_RE = re.compile(r"CB\s+([\d.]+)")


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

        # Visual GUI Mode: do NOT auto-run CLI (which closes immediately); open Cinebench GUI & ask user to run manually
        if ctx.visual_gui_mode and ctx.manual_confirm_cb is not None:
            if not ctx.mock_mode and IS_WINDOWS and exe_path is not None:
                try:
                    subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
                except Exception as exc:
                    await ctx.log_cb("WARN", f"[Cinebench R23] Không mở được GUI: {exc}")
            await ctx.log_cb("INFO", f"[Cinebench R23] Chế độ GUI thủ công ({label}) — Đang chờ bạn thao tác bên máy tính...")
            manual_score = await ctx.manual_confirm_cb(
                f"Cinebench R23 — {label} (Visual GUI Mode)",
                f"Hãy tự chạy bài test {label} bên máy tính. Sau khi hoàn tất, nhập điểm (tùy chọn) và bấm Xác nhận!",
            )
            val = float(manual_score) if manual_score is not None else 0.0
            dur = round(time.monotonic() - phase_start, 2)
            t_end_ms = ctx.time_sync.now_epoch_ms()
            await ctx.log_cb("INFO", f"[Cinebench R23] {label} (Thủ công): {val} pts ({dur}s)")
            return [val], [dur], [(ctx.time_sync.now_epoch_ms() - int(dur * 1000), t_end_ms)], None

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
                        if ctx.visual_gui_mode and CB_SCORE_RE.search(line):
                            # Capture right when CB score is printed BEFORE Cinebench closes; overwrites so last loop wins
                            await asyncio.sleep(0.25)
                            proof_path = await ctx.screenshot_cb(proof_name)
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
