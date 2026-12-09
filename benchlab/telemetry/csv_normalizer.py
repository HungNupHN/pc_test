"""Fuzzy / Regex Priority Sensor Matcher & HWiNFO64 CSV Normalizer."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from benchlab.core.paths import get_bundle_root

MAPPING_PATH = get_bundle_root() / "benchlab" / "config" / "sensor_mapping.yaml"

THROTTLE_KEYS = {
    "throttle_cpu_thermal",
    "throttle_cpu_pl",
    "throttle_cpu_edp",
    "throttle_gpu_thermal",
    "throttle_gpu_power",
}


class SensorMapper:
    """Maps dynamic HWiNFO64 CSV column headers to canonical keys via ordered regex rules."""

    def __init__(self, mapping_path: Path = MAPPING_PATH) -> None:
        raw = yaml.safe_load(mapping_path.read_text(encoding="utf-8")) or {}
        self._rules: Dict[str, List[re.Pattern]] = {
            key: [re.compile(pat, re.IGNORECASE) for pat in patterns]
            for key, patterns in (raw.get("sensors") or {}).items()
        }

    def match_headers(self, headers: List[str]) -> Tuple[Dict[str, Tuple[int, str]], List[str]]:
        """Return ({canonical_key: (col_index, original_header)}, unmapped_headers)."""
        matched: Dict[str, Tuple[int, str]] = {}
        used_indices = set()

        for canonical_key, regex_list in self._rules.items():
            for pattern in regex_list:
                found = None
                for idx, h in enumerate(headers):
                    if idx in used_indices:
                        continue
                    if pattern.search(h.strip()):
                        found = (idx, h.strip())
                        break
                if found:
                    matched[canonical_key] = found
                    used_indices.add(found[0])
                    break

        unmapped = [h.strip() for idx, h in enumerate(headers) if idx not in used_indices and h.strip()]
        return matched, unmapped


def parse_sensor_value(raw_val: str, canonical_key: str, header_name: str) -> float:
    """Normalize numeric values, MB->GB memory, and Yes/No throttling flags."""
    s = (raw_val or "").strip()
    if canonical_key in THROTTLE_KEYS:
        return 1.0 if s.lower() in ("yes", "1", "true") else 0.0
    try:
        val = float(s.replace(",", "."))
    except ValueError:
        return 0.0
    if canonical_key == "ram_used_gb" and "[mb]" in header_name.lower():
        return round(val / 1024.0, 2)
    # Guard against HWiNFO64 stripping decimal separator (e.g. 42.01 -> 4201, 34.0343 -> 340343)
    if canonical_key in ("cpu_temp_c", "gpu_temp_c", "gpu_hotspot_c", "ssd_temp_c") and val > 200.0:
        val = round(val / 100.0, 2)
    elif canonical_key in ("cpu_eff_clock_mhz", "gpu_clock_mhz") and val > 15000.0:
        val = round(val / 100.0, 2)
    elif canonical_key in ("cpu_power_w", "gpu_power_w") and val > 2000.0:
        val = round(val / 10000.0, 2)
    return val


def export_unmapped_headers(headers: List[str], out_path: Path) -> None:
    """Save unmapped HWiNFO64 headers to raw_logs/unmapped_headers.json for quick tuning."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"unmapped_headers": headers}, indent=2, ensure_ascii=False), encoding="utf-8")


def parse_csv_tail_row(csv_path: Path, mapper: SensorMapper) -> Optional[Dict[str, float]]:
    """Zero-pandas ultra-lightweight reader for the header + very last data row."""
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return None
    try:
        with csv_path.open("rb") as f:
            header_bytes = f.readline()
            if not header_bytes:
                return None
            f.seek(0, 2)
            size = f.tell()
            pos = max(0, size - 8192)
            f.seek(pos)
            chunk = f.read().decode("cp1252", errors="replace")
        headers = next(csv.reader([header_bytes.decode("cp1252", errors="replace")]))
        lines = [ln for ln in chunk.splitlines() if ln.strip() and not ln.startswith("Date,Time")]
        if not lines:
            return None
        last_row = next(csv.reader([lines[-1]]))
        if len(last_row) < 3:
            return None
        col_map, _ = mapper.match_headers(headers)
        result: Dict[str, float] = {}
        for key, (idx, h_name) in col_map.items():
            if idx < len(last_row):
                result[key] = parse_sensor_value(last_row[idx], key, h_name)
        return result
    except Exception:
        return None
