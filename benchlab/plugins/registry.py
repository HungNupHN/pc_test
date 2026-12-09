"""Plugin Registry resolving test_id -> IBenchmarkPlugin (with clean stub fallback for Phase 3/4)."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Dict, List, Type

from benchlab.plugins.base_plugin import BenchmarkContext, IBenchmarkPlugin, SubtestResult
from benchlab.plugins.battery.battery_mon import BatteryMonPlugin
from benchlab.plugins.display.spyder_analysis import SpyderDisplayAnalysisPlugin
from benchlab.plugins.productivity.pugetbench_gui import (
    PugetAfterEffectsPlugin,
    PugetDaVinciResolvePlugin,
    PugetLightroomPlugin,
    PugetPhotoshopPlugin,
    PugetPremierePlugin,
)
from benchlab.plugins.synthetic_cpu.cinebench_r23 import CinebenchR23Plugin


class GenericStubPlugin(IBenchmarkPlugin):
    """Fallback simulated plugin for tests not yet implemented in Phase 2.1."""

    def __init__(self, test_id: str, name: str, category: str, profile: str) -> None:
        self.plugin_id = test_id
        self.display_name = name
        self._category = category
        self._profile = profile

    async def run(self, ctx: BenchmarkContext) -> List[SubtestResult]:
        scores: List[float] = []
        durations: List[float] = []
        windows: List[tuple[int, int]] = []
        phase_start = time.monotonic()

        for loop_idx in range(1, ctx.loops + 1):
            await ctx.wait_if_paused_cb()
            if ctx.is_aborted_cb():
                raise asyncio.CancelledError()
            await ctx.log_cb("INFO", f"[{self.display_name}] Đang chạy (Simulated) — Vòng {loop_idx}/{ctx.loops}...")
            ctx.set_mock_profile_cb(self._profile)
            t_start = ctx.time_sync.now_epoch_ms()
            t0 = time.monotonic()
            for _ in range(4):
                await ctx.wait_if_paused_cb()
                if ctx.is_aborted_cb():
                    raise asyncio.CancelledError()
                await asyncio.sleep(0.5)
            t_end = ctx.time_sync.now_epoch_ms()
            base = 564.0 if self._profile == "battery_drain" else (12450.0 if self._profile == "gpu_load" else 1042.0)
            scores.append(round(base + random.uniform(-15, 15), 1))
            durations.append(round(time.monotonic() - t0, 2))
            windows.append((t_start, t_end))
            if ((time.monotonic() - phase_start) / 60.0) >= ctx.max_minutes and loop_idx < ctx.loops:
                break

        unit = "min" if self._profile == "battery_drain" else "pts"
        temp_sensor = "ssd_temp_c" if ("fio" in self.plugin_id or "disk" in self.plugin_id) else (
            "gpu_temp_c" if self._profile == "gpu_load" else "cpu_temp_c"
        )
        return [
            SubtestResult(
                test_id=self.plugin_id,
                name=self.display_name,
                category=self._category,
                unit=unit,
                higher_is_better=True,
                scores=scores,
                durations_sec=durations,
                active_windows=windows,
                status="PASS",
                primary_temp_sensor=temp_sensor,
            )
        ]


PLUGIN_CLASSES: Dict[str, Type[IBenchmarkPlugin]] = {
    "cbr23_single_multi": CinebenchR23Plugin,
    "battery_mon": BatteryMonPlugin,
    "display_spyder_analysis": SpyderDisplayAnalysisPlugin,
    "puget_photoshop": PugetPhotoshopPlugin,
    "puget_premiere": PugetPremierePlugin,
    "puget_after_effects": PugetAfterEffectsPlugin,
    "puget_lightroom": PugetLightroomPlugin,
    "puget_davinci_resolve": PugetDaVinciResolvePlugin,
}


def resolve_plugin(test_id: str, catalog_entry: Dict[str, str]) -> IBenchmarkPlugin:
    cls = PLUGIN_CLASSES.get(test_id)
    if cls is not None:
        return cls()
    return GenericStubPlugin(
        test_id=test_id,
        name=catalog_entry.get("name", test_id),
        category=catalog_entry.get("category", "Custom"),
        profile=catalog_entry.get("profile", "cpu_load"),
    )
