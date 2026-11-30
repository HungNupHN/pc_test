"""Canonical Telemetry interface & data structures."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional


@dataclass
class TelemetryFrame:
    timestamp_ms: int
    elapsed_sec: float
    profile: str = "live"
    cpu_temp_c: float = 0.0
    cpu_power_w: float = 0.0
    cpu_eff_clock_mhz: float = 0.0
    cpu_usage_pct: float = 0.0
    gpu_temp_c: float = 0.0
    gpu_hotspot_c: float = 0.0
    gpu_power_w: float = 0.0
    gpu_clock_mhz: float = 0.0
    gpu_usage_pct: float = 0.0
    ssd_temp_c: float = 0.0
    ram_used_gb: float = 0.0
    battery_pct: int = 100
    discharge_rate_w: float = 0.0
    throttle_cpu_thermal: int = 0
    throttle_cpu_pl: int = 0
    throttle_cpu_edp: int = 0
    throttle_gpu_thermal: int = 0
    throttle_gpu_power: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ITelemetryAdapter(ABC):
    """Adapter interface for HWiNFO64 (Primary), LHM (Fallback), and Mock."""

    @abstractmethod
    def start_session(self, csv_path: Path, poll_ms: int = 500) -> bool:
        """Start background sensor logging into csv_path."""

    @abstractmethod
    def read_latest_frame(self) -> Optional[TelemetryFrame]:
        """Read the latest sensor sample without locking or heavy parsing."""

    @abstractmethod
    def stop_session(self) -> None:
        """Gracefully stop sensor logging and release hardware drivers."""
