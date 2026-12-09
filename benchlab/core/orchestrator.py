"""Benchmark Orchestrator: Sequential Suite Lifecycle, Smart Cooldown, Hooks & Journal."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from benchlab.core.process_launcher import ProcessLauncher
from benchlab.core.state_journal import StateJournal
from benchlab.core.stats_engine import StatsEngine
from benchlab.core.time_sync import TimeSyncManager
from benchlab.core.win32_minimal import set_power_awake_lock
from benchlab.plugins.base_plugin import BenchmarkContext
from benchlab.plugins.registry import resolve_plugin

IS_WINDOWS = sys.platform == "win32"


class BenchmarkOrchestrator:
    """Executes selected benchmark plugins strictly sequentially with Smart Cooldown & Telemetry."""

    def __init__(
        self,
        mock_mode: bool,
        hardware_probe: Any,
        telemetry_engine: Any,
        catalog_map: Dict[str, Dict[str, Any]],
        log_cb: Callable[[str, str], Awaitable[None]],
        state_cb: Callable[[Dict[str, Any]], Awaitable[None]],
        hwinfo_adapter: Optional[Any] = None,
        lhm_adapter: Optional[Any] = None,
        manual_confirm_cb: Optional[Callable[[str, str], Awaitable[Optional[float]]]] = None,
    ) -> None:
        self.mock_mode = mock_mode
        self.hardware = hardware_probe
        self.telemetry = telemetry_engine
        self.catalog_map = catalog_map
        self.log_cb = log_cb
        self.state_cb = state_cb
        self._shared_hwinfo_adapter = hwinfo_adapter
        self._lhm_adapter = lhm_adapter
        self._manual_confirm_cb = manual_confirm_cb
        self.stats_engine = StatsEngine()
        self.process_launcher = ProcessLauncher()

        self.paused = False
        self.aborted = False
        self.captured_samples: List[Dict[str, Any]] = []

    def toggle_pause(self) -> bool:
        self.paused = not self.paused
        return self.paused

    def request_abort(self) -> None:
        self.aborted = True
        self.paused = False
        self.process_launcher.kill_all()

    async def wait_if_paused(self) -> None:
        while self.paused and not self.aborted:
            await asyncio.sleep(0.25)

    async def smart_cooldown(self, label: str, target_temp_c: float, max_wait_sec: float = 90.0) -> None:
        """Wait until CPU temperature drops <= target_temp_c or max_wait_sec expires."""
        self.telemetry.set_profile("idle")
        wait_limit = 6.0 if self.mock_mode else max_wait_sec
        await self.log_cb("INFO", f"[Smart Cooldown] Chờ hạ nhiệt <= {target_temp_c:.0f}°C ({label})...")
        t0 = time.monotonic()
        while (time.monotonic() - t0) < wait_limit:
            await self.wait_if_paused()
            if self.aborted:
                raise asyncio.CancelledError()
            cur_t = self.captured_samples[-1]["cpu_temp_c"] if self.captured_samples else 45.0
            if cur_t <= target_temp_c:
                await self.log_cb("INFO", f"[Smart Cooldown] Đã đạt {cur_t:.1f}°C <= {target_temp_c:.0f}°C. Sẵn sàng!")
                return
            await asyncio.sleep(0.5)
        await self.log_cb("WARN", f"[Smart Cooldown] Hết thời gian chờ ({wait_limit:.0f}s), tiếp tục chạy.")

    async def capture_screenshot(self, run_dir: Path, name: str) -> Optional[str]:
        out_path = run_dir / "raw_logs" / f"{name}.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if self.mock_mode or not IS_WINDOWS:
            return None
        try:
            from PIL import ImageGrab

            img = await asyncio.to_thread(ImageGrab.grab)
            await asyncio.to_thread(img.save, str(out_path))
            await self.log_cb("INFO", f"Đã lưu ảnh bằng chứng: raw_logs/{name}.png")
            return str(out_path)
        except Exception as exc:
            await self.log_cb("WARN", f"Không chụp được ảnh {name}.png: {exc}")
            return None

    async def run_suite(
        self,
        run_dir: Path,
        machine_dir: Path,
        test_ids: List[str],
        loops: int,
        max_minutes: float,
        cooldown_temp_c: float,
        visual_gui_mode: bool,
        run_tag: str,
        gaming_settings: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        self.paused = False
        self.aborted = False
        self.captured_samples = []

        for sub in ("telemetry", "charts", "raw_logs"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)

        machine_info = self.hardware.get_machine_info()
        (machine_dir / "machine_info.json").write_text(
            json.dumps(machine_info, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        metadata = self.hardware.get_run_metadata(run_tag=run_tag)
        metadata["selected_tests"] = test_ids
        metadata["loops_max"] = loops
        metadata["max_minutes_per_test"] = max_minutes
        metadata["cooldown_temp_c"] = cooldown_temp_c
        metadata["visual_gui_mode"] = visual_gui_mode
        if gaming_settings:
            metadata["gaming_settings"] = gaming_settings
        (run_dir / "metadata.json").write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        journal = StateJournal(run_dir, test_ids)
        time_sync = TimeSyncManager()
        all_results: List[Dict[str, Any]] = []
        set_power_awake_lock(True)

        # Use pre-warmed HWiNFO64 background session: only toggle / logging for non-battery tests,
        # and temporarily close HWiNFO64 during battery-only tests.
        hwinfo_adapter = self._shared_hwinfo_adapter
        owns_hwinfo = False
        battery_only = all(t == "battery_everyday_20m" for t in test_ids)
        stopped_for_battery = False
        logging_started = False

        if not self.mock_mode and IS_WINDOWS:
            if battery_only:
                if hwinfo_adapter is not None:
                    await asyncio.to_thread(hwinfo_adapter.stop_session)
                    stopped_for_battery = True
                if self._lhm_adapter is not None:
                    await asyncio.to_thread(self._lhm_adapter.stop_session)
            else:
                if hwinfo_adapter is None:
                    hwinfo_exe = self._find_hwinfo_exe()
                    if hwinfo_exe:
                        from benchlab.telemetry.hwinfo_adapter import HWiNFOAdapter

                        hwinfo_adapter = HWiNFOAdapter(hwinfo_exe)
                        owns_hwinfo = True

        sampler_running = True

        async def _sample_collector() -> None:
            while sampler_running:
                frame = hwinfo_adapter.read_latest_frame() if hwinfo_adapter else None
                if frame is not None:
                    self.captured_samples.append(frame.to_dict())
                else:
                    hist = self.telemetry.get_history()
                    if hist:
                        self.captured_samples.append(dict(hist[-1]))
                await asyncio.sleep(0.5)

        collector_task = asyncio.create_task(_sample_collector())

        try:
            total_tests = max(1, len(test_ids))
            for idx, test_id in enumerate(test_ids):
                if self.aborted:
                    raise asyncio.CancelledError()

                entry = self.catalog_map.get(test_id, {"name": test_id, "category": "Custom", "profile": "cpu_load"})
                plugin = resolve_plugin(test_id, entry)
                journal.mark_current(test_id)

                await self.state_cb({
                    "status": "PAUSED" if self.paused else "RUNNING",
                    "paused": self.paused,
                    "current_test": plugin.display_name,
                    "current_loop": 1,
                    "total_loops": loops,
                    "progress_pct": int((idx / total_tests) * 100),
                    "active_run_dir": str(run_dir),
                    "last_results": all_results,
                })

                async def _start_hwinfo_log(filename: str) -> bool:
                    nonlocal logging_started
                    if self.mock_mode or not IS_WINDOWS or hwinfo_adapter is None:
                        return False
                    try:
                        ok = await asyncio.to_thread(
                            hwinfo_adapter.start_logging,
                            run_dir / "telemetry" / filename,
                            500,
                        )
                        logging_started = True
                        await self.log_cb("INFO", f"HWiNFO64 Log [{filename}]: {'STARTED' if ok else 'SHM/FALLBACK'}")
                        return ok
                    except Exception as exc:
                        await self.log_cb("WARN", f"HWiNFO64 không bật được log [{filename}]: {exc}")
                        return False

                async def _stop_hwinfo_log() -> None:
                    nonlocal logging_started
                    if self.mock_mode or not IS_WINDOWS or hwinfo_adapter is None or not logging_started:
                        return
                    try:
                        await asyncio.to_thread(hwinfo_adapter.stop_logging)
                    except Exception as exc:
                        await self.log_cb("WARN", f"HWiNFO64 lỗi khi dừng log: {exc}")
                    finally:
                        logging_started = False

                ctx = BenchmarkContext(
                    run_dir=run_dir,
                    test_id=test_id,
                    loops=loops,
                    max_minutes=max_minutes,
                    cooldown_temp_c=cooldown_temp_c,
                    visual_gui_mode=visual_gui_mode,
                    mock_mode=self.mock_mode,
                    time_sync=time_sync,
                    process_launcher=self.process_launcher,
                    log_cb=self.log_cb,
                    cooldown_cb=lambda lbl: self.smart_cooldown(lbl, cooldown_temp_c),
                    screenshot_cb=lambda nm: self.capture_screenshot(run_dir, nm),
                    set_mock_profile_cb=self.telemetry.set_profile,
                    wait_if_paused_cb=self.wait_if_paused,
                    is_aborted_cb=lambda: self.aborted,
                    telemetry_samples_ref=self.captured_samples,
                    start_log_cb=_start_hwinfo_log,
                    stop_log_cb=_stop_hwinfo_log,
                    manual_confirm_cb=self._manual_confirm_cb,
                    extra={"remaining_tests": test_ids[idx + 1 :]},
                )

                self_managed_log = bool(getattr(plugin, "manages_hwinfo_logging", False))
                try:
                    await plugin.pre_test_hook(ctx)
                    if not self_managed_log and not battery_only:
                        await _start_hwinfo_log(f"hwinfo_{test_id}.csv")
                    sub_results = await plugin.run(ctx)
                    if not self_managed_log and not battery_only:
                        await _stop_hwinfo_log()
                    await plugin.post_test_hook(ctx, sub_results)

                    for sub in sub_results:
                        summary_row = self.stats_engine.process_and_save(run_dir, sub, self.captured_samples)
                        all_results.append(summary_row)

                    journal.mark_completed(test_id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    journal.mark_failed(test_id, str(exc))
                    await self.log_cb("ERROR", f"[{plugin.display_name}] Lỗi thực thi: {exc}")

                # Smart Cooldown between distinct benchmark softwares
                if idx < total_tests - 1:
                    await self.smart_cooldown(f"Sau {plugin.display_name}", cooldown_temp_c)

            journal.finish("COMPLETED")
            metadata["mock_summary"] = all_results
            (run_dir / "metadata.json").write_text(
                json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            return all_results

        except asyncio.CancelledError:
            journal.finish("ABORTED")
            raise
        finally:
            sampler_running = False
            collector_task.cancel()
            set_power_awake_lock(False)
            self.telemetry.set_profile("idle")
            if hwinfo_adapter and logging_started:
                try:
                    await asyncio.to_thread(hwinfo_adapter.stop_logging)
                except Exception:
                    pass
            if hwinfo_adapter and owns_hwinfo:
                try:
                    await asyncio.to_thread(hwinfo_adapter.stop_session)
                except Exception:
                    pass
            if stopped_for_battery:
                if self._lhm_adapter is not None:
                    await asyncio.to_thread(self._lhm_adapter.start_session)
                if hwinfo_adapter is not None:
                    await asyncio.to_thread(hwinfo_adapter.launch_background, 500)

    def _find_hwinfo_exe(self) -> Optional[Path]:
        for s in self.hardware.get_software_checks():
            if s["id"] == "hwinfo64" and s["status"] == "pass" and s["path"]:
                p = Path(s["path"])
                if p.exists():
                    return p
        return None
