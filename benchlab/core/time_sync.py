"""Dual-clock atomic timestamp synchronization (monotonic ns <-> wall epoch ms)."""

from __future__ import annotations

import time


class TimeSyncManager:
    """Provides consistent epoch_ms timestamps anchored to monotonic clock."""

    def __init__(self) -> None:
        self._wall_epoch_ms_0 = int(time.time() * 1000)
        self._perf_ns_0 = time.perf_counter_ns()

    def now_epoch_ms(self) -> int:
        delta_ms = (time.perf_counter_ns() - self._perf_ns_0) // 1_000_000
        return self._wall_epoch_ms_0 + int(delta_ms)

    def now_mono_sec(self) -> float:
        return (time.perf_counter_ns() - self._perf_ns_0) / 1_000_000_000.0
