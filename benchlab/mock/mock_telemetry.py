"""Mock real-time telemetry generator simulating realistic thermal/power curves."""

from __future__ import annotations

import math
import random
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List


@dataclass
class TelemetrySample:
    """Canonical sensor frame matching BenchLab Pro v2.1 schema."""

    timestamp_ms: int
    elapsed_sec: float
    profile: str
    cpu_temp_c: float
    cpu_power_w: float
    cpu_eff_clock_mhz: float
    cpu_usage_pct: float
    gpu_temp_c: float
    gpu_hotspot_c: float
    gpu_power_w: float
    gpu_clock_mhz: float
    gpu_usage_pct: float
    ssd_temp_c: float
    ram_used_gb: float
    battery_pct: int
    discharge_rate_w: float
    throttle_cpu_thermal: int
    throttle_cpu_pl: int
    throttle_cpu_edp: int
    throttle_gpu_thermal: int
    throttle_gpu_power: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MockTelemetryEngine:
    """Simulates realistic laptop telemetry across idle, CPU, GPU, and sustained profiles."""

    VALID_PROFILES = ("idle", "cpu_load", "gpu_load", "sustained_loop", "battery_drain")

    def __init__(self, history_limit: int = 300) -> None:
        self._start_mono = time.monotonic()
        self._profile_start_mono = self._start_mono
        self._profile = "idle"
        self._history_limit = history_limit
        self._history: List[Dict[str, Any]] = []
        self._cpu_temp = 44.0
        self._gpu_temp = 41.0
        self._ssd_temp = 39.0
        self._battery_mwh = 88650.0
        self._battery_full_mwh = 88650.0

    @property
    def profile(self) -> str:
        return self._profile

    def set_profile(self, profile: str) -> str:
        if profile not in self.VALID_PROFILES:
            raise ValueError(f"Unsupported profile '{profile}'. Expected one of {self.VALID_PROFILES}")
        self._profile = profile
        self._profile_start_mono = time.monotonic()
        return self._profile

    def get_history(self) -> List[Dict[str, Any]]:
        return list(self._history)

    def next_sample(self) -> TelemetrySample:
        """Advance simulation by one tick (~500ms-1000ms) and return canonical TelemetrySample."""
        now_mono = time.monotonic()
        elapsed = round(now_mono - self._start_mono, 2)
        phase_t = now_mono - self._profile_start_mono
        jitter = random.uniform(-1.0, 1.0)

        throttle_cpu_thermal = 0
        throttle_cpu_pl = 0
        throttle_cpu_edp = 0
        throttle_gpu_thermal = 0
        throttle_gpu_power = 0
        discharge_rate_w = 0.0

        if self._profile == "idle":
            target_cpu_w = 9.5 + jitter * 1.2
            target_cpu_temp = 44.5 + jitter * 0.6
            cpu_clock = 1450.0 + jitter * 180.0
            cpu_usage = max(1.0, 2.5 + jitter * 1.1)
            target_gpu_w = 6.0 + jitter * 0.5
            target_gpu_temp = 41.0 + jitter * 0.4
            gpu_clock = 210.0
            gpu_usage = max(0.0, 1.2 + jitter * 0.6)
            ram_used = 9.4 + jitter * 0.05

        elif self._profile == "cpu_load":
            # Simulate Intel PL2 (95W) for first 12s, then settle to PL1 (68W)
            in_pl2 = phase_t < 12.0
            target_cpu_w = (94.0 if in_pl2 else 68.0) + jitter * 1.8
            target_cpu_temp = (95.5 if in_pl2 else 88.0) + jitter * 1.0
            cpu_clock = (4320.0 if in_pl2 else 3780.0) + jitter * 45.0
            cpu_usage = 99.5 + random.uniform(-0.8, 0.5)
            target_gpu_w = 7.5 + jitter * 0.4
            target_gpu_temp = 49.0 + jitter * 0.5
            gpu_clock = 300.0
            gpu_usage = 2.0 + abs(jitter)
            ram_used = 12.8 + jitter * 0.1
            throttle_cpu_thermal = 1 if self._cpu_temp >= 94.0 else 0
            throttle_cpu_pl = 1 if not in_pl2 else 0
            throttle_cpu_edp = 1 if in_pl2 and phase_t < 4.0 else 0

        elif self._profile == "gpu_load":
            target_cpu_w = 31.0 + jitter * 2.0
            target_cpu_temp = 79.0 + jitter * 1.2
            cpu_clock = 3850.0 + jitter * 90.0
            cpu_usage = 38.0 + jitter * 5.0
            target_gpu_w = 108.0 + jitter * 2.5
            target_gpu_temp = 77.5 + jitter * 0.9
            gpu_clock = 2385.0 + jitter * 30.0
            gpu_usage = 98.8 + random.uniform(-1.0, 1.0)
            ram_used = 16.2 + jitter * 0.2
            throttle_gpu_power = 1 if target_gpu_w >= 106.5 else 0

        elif self._profile == "sustained_loop":
            # Periodic Cinebench loop wave: heat soak + cooldown valleys
            wave = math.sin(phase_t / 6.0)
            target_cpu_w = 72.0 + wave * 12.0 + jitter * 1.5
            target_cpu_temp = 89.0 + wave * 5.5 + jitter * 0.8
            cpu_clock = 3850.0 + wave * 240.0 + jitter * 35.0
            cpu_usage = 98.0 + jitter * 1.2
            target_gpu_w = 8.0 + jitter * 0.5
            target_gpu_temp = 52.0 + wave * 2.0
            gpu_clock = 300.0
            gpu_usage = 2.5
            ram_used = 13.4 + jitter * 0.15
            throttle_cpu_thermal = 1 if self._cpu_temp >= 93.0 else 0
            throttle_cpu_pl = 1 if wave < 0.2 else 0

        else:  # battery_drain (HWiNFO OFF simulation: only platform battery discharge)
            target_cpu_w = 0.0
            target_cpu_temp = 47.0 + jitter * 0.5
            cpu_clock = 0.0
            cpu_usage = 11.0 + jitter * 3.0
            target_gpu_w = 0.0
            target_gpu_temp = 0.0  # dGPU D3cold asleep!
            gpu_clock = 0.0
            gpu_usage = 0.0
            ram_used = 10.6 + jitter * 0.1
            discharge_rate_w = round(8.6 + math.sin(phase_t / 10.0) * 1.8 + jitter * 0.3, 2)
            # Accelerated mock drain so user can see movement in UI
            self._battery_mwh = max(4400.0, self._battery_mwh - (discharge_rate_w * 3.0))

        # First-order thermal inertia (realistic smooth ramp up/down)
        self._cpu_temp += (target_cpu_temp - self._cpu_temp) * 0.22
        if self._profile == "battery_drain":
            self._gpu_temp = 0.0
            gpu_hotspot = 0.0
        else:
            self._gpu_temp += (target_gpu_temp - self._gpu_temp) * 0.18
            gpu_hotspot = round(self._gpu_temp + (11.5 if self._profile == "gpu_load" else 5.2), 1)

        target_ssd = 46.0 if self._profile in ("cpu_load", "gpu_load", "sustained_loop") else 39.5
        self._ssd_temp += (target_ssd - self._ssd_temp) * 0.08
        battery_pct = int(round((self._battery_mwh / self._battery_full_mwh) * 100.0))

        sample = TelemetrySample(
            timestamp_ms=int(time.time() * 1000),
            elapsed_sec=elapsed,
            profile=self._profile,
            cpu_temp_c=round(self._cpu_temp, 1),
            cpu_power_w=round(max(0.0, target_cpu_w), 2),
            cpu_eff_clock_mhz=round(max(0.0, cpu_clock), 1),
            cpu_usage_pct=round(min(100.0, max(0.0, cpu_usage)), 1),
            gpu_temp_c=round(self._gpu_temp, 1),
            gpu_hotspot_c=gpu_hotspot,
            gpu_power_w=round(max(0.0, target_gpu_w), 2),
            gpu_clock_mhz=round(max(0.0, gpu_clock), 1),
            gpu_usage_pct=round(min(100.0, max(0.0, gpu_usage)), 1),
            ssd_temp_c=round(self._ssd_temp, 1),
            ram_used_gb=round(ram_used, 2),
            battery_pct=max(0, min(100, battery_pct)),
            discharge_rate_w=discharge_rate_w,
            throttle_cpu_thermal=throttle_cpu_thermal,
            throttle_cpu_pl=throttle_cpu_pl,
            throttle_cpu_edp=throttle_cpu_edp,
            throttle_gpu_thermal=throttle_gpu_thermal,
            throttle_gpu_power=throttle_gpu_power,
        )

        self._history.append(sample.to_dict())
        if len(self._history) > self._history_limit:
            self._history.pop(0)
        return sample
