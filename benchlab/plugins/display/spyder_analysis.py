"""Display & Color Calibration Plugin wrapping SpyderUtility -> Spyder X2 MQA Display Analysis."""

from __future__ import annotations

import asyncio
import time
from typing import List

from benchlab.core.display_color import run_spyder_display_analysis
from benchlab.plugins.base_plugin import BenchmarkContext, IBenchmarkPlugin, SubtestResult


class SpyderDisplayAnalysisPlugin(IBenchmarkPlugin):
    """Runs Datacolor Spyder X2 Display Analysis (Gamut, Brightness & Contrast, Color Accuracy 48)."""

    plugin_id = "display_spyder_analysis"
    display_name = "Đo màu màn hình Spyder X2 (Display Analysis)"

    async def run(self, ctx: BenchmarkContext) -> List[SubtestResult]:
        await ctx.wait_if_paused_cb()
        if ctx.is_aborted_cb():
            raise asyncio.CancelledError()

        ctx.set_mock_profile_cb("idle")
        t_start = ctx.time_sync.now_epoch_ms()
        t0 = time.monotonic()

        res = await run_spyder_display_analysis(
            mock_mode=ctx.mock_mode,
            log_cb=ctx.log_cb,
            wait_if_paused_cb=ctx.wait_if_paused_cb,
            is_aborted_cb=ctx.is_aborted_cb,
            run_dir=ctx.run_dir,
            screenshot_cb=ctx.screenshot_cb,
        )

        t_end = ctx.time_sync.now_epoch_ms()
        dur = round(time.monotonic() - t0, 2)
        shots = res.get("screenshots") or []
        shot = shots[-1] if shots else await ctx.screenshot_cb(self.plugin_id)
        ok = bool(res.get("ok"))

        return [
            SubtestResult(
                test_id=self.plugin_id,
                name=self.display_name,
                category="Display & Color Lab",
                unit="tests",
                higher_is_better=True,
                scores=[3.0 if ok else 0.0],
                durations_sec=[dur],
                active_windows=[(t_start, t_end)],
                proof_screenshot=shot,
                status="PASS" if ok else "FAIL",
                primary_temp_sensor="cpu_temp_c",
            )
        ]
