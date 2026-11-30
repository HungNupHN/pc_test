"""Base Plugin interfaces (Pre-test Hook, Run, Post-test Hook) for BenchLab Pro."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple


@dataclass
class SubtestResult:
    """Result returned by a plugin for one subtest (e.g. Cinebench R23 Multi-Core)."""

    test_id: str
    name: str
    category: str
    unit: str
    higher_is_better: bool = True
    scores: List[float] = field(default_factory=list)
    durations_sec: List[float] = field(default_factory=list)
    active_windows: List[Tuple[int, int]] = field(default_factory=list)  # (start_epoch_ms, end_epoch_ms)
    proof_screenshot: Optional[str] = None
    status: str = "PASS"
    primary_temp_sensor: str = "cpu_temp_c"


@dataclass
class BenchmarkContext:
    """Execution context injected by BenchmarkOrchestrator into every plugin."""

    run_dir: Path
    test_id: str
    loops: int
    max_minutes: float
    cooldown_temp_c: float
    visual_gui_mode: bool
    mock_mode: bool
    time_sync: Any
    process_launcher: Any
    log_cb: Callable[[str, str], Awaitable[None]]
    cooldown_cb: Callable[[str], Awaitable[None]]
    screenshot_cb: Callable[[str], Awaitable[Optional[str]]]
    set_mock_profile_cb: Callable[[str], None]
    wait_if_paused_cb: Callable[[], Awaitable[None]]
    is_aborted_cb: Callable[[], bool]
    telemetry_samples_ref: List[Dict[str, Any]]
    start_log_cb: Optional[Callable[[str], Awaitable[bool]]] = None
    stop_log_cb: Optional[Callable[[], Awaitable[None]]] = None
    manual_confirm_cb: Optional[Callable[[str, str], Awaitable[Optional[float]]]] = None
    extra: Dict[str, Any] = field(default_factory=dict)


class IBenchmarkPlugin(ABC):
    """Contract implemented by all Synthetic, Productivity, Battery, and Gaming plugins."""

    plugin_id: str = ""
    display_name: str = ""

    async def pre_test_hook(self, ctx: BenchmarkContext) -> None:
        """Optional hook before workload starts (e.g., switch Windows Power Mode / Energy Saver)."""
        return None

    @abstractmethod
    async def run(self, ctx: BenchmarkContext) -> List[SubtestResult]:
        """Execute the full benchmark workflow sequentially and return SubtestResult list."""

    async def post_test_hook(self, ctx: BenchmarkContext, results: List[SubtestResult]) -> None:
        """Optional cleanup/capture hook after workload completes."""
        return None
