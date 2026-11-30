"""Lazy-pandas Statistics & Telemetry Normalization Engine (Phase 2.1)."""

from __future__ import annotations

import csv
import math
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from benchlab.plugins.base_plugin import SubtestResult

SUMMARY_COLUMNS = [
    "test_id",
    "name",
    "category",
    "unit",
    "higher_is_better",
    "loops_valid",
    "mean_score",
    "median_score",
    "std_dev",
    "min_score",
    "max_score",
    "duration_sec",
    "avg_temp_c",
    "peak_cpu_temp_c",
    "avg_cpu_power_w",
    "avg_gpu_power_w",
    "total_energy_wh",
    "perf_per_watt",
    "cpu_thermal_throttle_pct",
    "status",
]

TELEMETRY_COLUMNS = [
    "elapsed_sec",
    "epoch_ms",
    "phase",
    "cpu_temp_c",
    "gpu_temp_c",
    "ssd_temp_c",
    "cpu_eff_clock_mhz",
    "gpu_clock_mhz",
    "cpu_power_w",
    "gpu_power_w",
    "ram_used_gb",
    "fan_rpm",
    "throttle_cpu_thermal",
    "throttle_cpu_pl",
]


class StatsEngine:
    """Processes active_run telemetry slices and exports summary_scores.csv + telemetry_<id>.csv."""

    @staticmethod
    def _slice_samples(
        all_samples: List[Dict[str, Any]],
        active_windows: List[Tuple[int, int]],
    ) -> List[Dict[str, Any]]:
        if not all_samples:
            return []
        if not active_windows:
            return list(all_samples)

        win_start = active_windows[0][0]
        win_end = active_windows[-1][1]
        sliced = []
        for s in all_samples:
            ts = int(s.get("timestamp_ms") or s.get("epoch_ms") or 0)
            if win_start <= ts <= win_end:
                in_active = any(a <= ts <= b for a, b in active_windows)
                row = dict(s)
                row["phase"] = "active_run" if in_active else "cooldown"
                sliced.append(row)
        return sliced or list(all_samples[-30:])

    @staticmethod
    def _integrate_energy_wh(rows: List[Dict[str, Any]], power_key: str) -> Tuple[float, float]:
        """Trapezoidal integration of power (W) over time -> (avg_power_w, total_energy_wh)."""
        if not rows:
            return 0.0, 0.0
        if len(rows) == 1:
            p = float(rows[0].get(power_key, 0.0))
            return round(p, 2), 0.0

        energy_j = 0.0
        total_dt = 0.0
        for i in range(len(rows) - 1):
            t0 = int(rows[i].get("timestamp_ms") or rows[i].get("epoch_ms") or 0)
            t1 = int(rows[i + 1].get("timestamp_ms") or rows[i + 1].get("epoch_ms") or 0)
            dt_sec = max(0.0, (t1 - t0) / 1000.0)
            p0 = float(rows[i].get(power_key, 0.0))
            p1 = float(rows[i + 1].get(power_key, 0.0))
            energy_j += 0.5 * (p0 + p1) * dt_sec
            total_dt += dt_sec

        if total_dt <= 0.0:
            avg_p = statistics.mean(float(r.get(power_key, 0.0)) for r in rows)
            return round(avg_p, 2), 0.0
        return round(energy_j / total_dt, 2), round(energy_j / 3600.0, 4)

    def process_and_save(
        self,
        run_dir: Path,
        subtest: SubtestResult,
        all_samples: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Lazy-load pandas if available, slice active_run, export telemetry CSV & update summary_scores.csv."""
        try:
            import pandas as pd  # noqa: F401
        except ImportError:
            pass

        sliced = self._slice_samples(all_samples, subtest.active_windows)
        tel_path = run_dir / "telemetry" / f"telemetry_{subtest.test_id}.csv"
        tel_path.parent.mkdir(parents=True, exist_ok=True)

        if sliced:
            t0_ms = int(sliced[0].get("timestamp_ms") or sliced[0].get("epoch_ms") or 0)
            with tel_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=TELEMETRY_COLUMNS)
                writer.writeheader()
                for s in sliced:
                    ts = int(s.get("timestamp_ms") or s.get("epoch_ms") or t0_ms)
                    writer.writerow({
                        "elapsed_sec": round(max(0.0, (ts - t0_ms) / 1000.0), 2),
                        "epoch_ms": ts,
                        "phase": s.get("phase", "active_run"),
                        "cpu_temp_c": s.get("cpu_temp_c", 0.0),
                        "gpu_temp_c": s.get("gpu_temp_c", 0.0),
                        "ssd_temp_c": s.get("ssd_temp_c", 0.0),
                        "cpu_eff_clock_mhz": s.get("cpu_eff_clock_mhz", 0.0),
                        "gpu_clock_mhz": s.get("gpu_clock_mhz", 0.0),
                        "cpu_power_w": s.get("cpu_power_w", 0.0),
                        "gpu_power_w": s.get("gpu_power_w", 0.0),
                        "ram_used_gb": s.get("ram_used_gb", 0.0),
                        "fan_rpm": s.get("fan_rpm", 0),
                        "throttle_cpu_thermal": s.get("throttle_cpu_thermal", 0),
                        "throttle_cpu_pl": s.get("throttle_cpu_pl", 0),
                    })

        active_rows = [r for r in sliced if r.get("phase") == "active_run"] or sliced
        scores = [float(x) for x in subtest.scores if x is not None]
        mean_s = round(statistics.mean(scores), 2) if scores else 0.0
        med_s = round(statistics.median(scores), 2) if scores else 0.0
        std_s = round(statistics.stdev(scores), 2) if len(scores) >= 2 else 0.0
        min_s = round(min(scores), 2) if scores else 0.0
        max_s = round(max(scores), 2) if scores else 0.0
        total_dur = round(sum(subtest.durations_sec), 2) if subtest.durations_sec else 0.0

        avg_cpu_p, cpu_wh = self._integrate_energy_wh(active_rows, "cpu_power_w")
        avg_gpu_p, gpu_wh = self._integrate_energy_wh(active_rows, "gpu_power_w")
        total_wh = round(cpu_wh + gpu_wh, 4)

        temp_vals = [float(r.get(subtest.primary_temp_sensor, 0.0)) for r in active_rows if float(r.get(subtest.primary_temp_sensor, 0.0)) > 0]
        avg_temp = round(statistics.mean(temp_vals), 1) if temp_vals else 0.0
        peak_cpu_t = round(max((float(r.get("cpu_temp_c", 0.0)) for r in active_rows), default=0.0), 1)
        throttle_pct = round(
            100.0 * sum(1 for r in active_rows if int(r.get("throttle_cpu_thermal", 0)) == 1) / max(1, len(active_rows)),
            1,
        )
        total_avg_p = avg_cpu_p + avg_gpu_p
        perf_per_watt = round(mean_s / total_avg_p, 3) if (total_avg_p > 0 and subtest.higher_is_better) else 0.0

        summary_row = {
            "test_id": subtest.test_id,
            "name": subtest.name,
            "category": subtest.category,
            "unit": subtest.unit,
            "higher_is_better": str(subtest.higher_is_better).lower(),
            "loops_valid": len(scores),
            "mean_score": mean_s,
            "median_score": med_s,
            "std_dev": std_s,
            "min_score": min_s,
            "max_score": max_s,
            "duration_sec": total_dur,
            "avg_temp_c": avg_temp,
            "peak_cpu_temp_c": peak_cpu_t,
            "avg_cpu_power_w": avg_cpu_p,
            "avg_gpu_power_w": avg_gpu_p,
            "total_energy_wh": total_wh,
            "perf_per_watt": perf_per_watt,
            "cpu_thermal_throttle_pct": throttle_pct,
            "status": subtest.status,
        }
        self._append_summary_csv(run_dir / "summary_scores.csv", summary_row)
        return {
            **summary_row,
            "score": mean_s,
            "avg_power_w": round(total_avg_p, 2),
        }

    @staticmethod
    def _append_summary_csv(csv_path: Path, row: Dict[str, Any]) -> None:
        exists = csv_path.exists() and csv_path.stat().st_size > 0
        with csv_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=SUMMARY_COLUMNS)
            if not exists:
                writer.writeheader()
            writer.writerow(row)
