"""Pure Win32 Battery API reader (Zero dGPU wakeup — safe when HWiNFO64/LHM are OFF)."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from typing import Optional

import psutil

IS_WINDOWS = sys.platform == "win32"
SYSTEM_BATTERY_STATE = 5


@dataclass
class BatterySnapshot:
    ac_online: bool
    battery_pct: int
    remaining_mwh: int
    max_capacity_mwh: int
    discharge_rate_w: float
    voltage_mv: int


def read_battery_snapshot() -> Optional[BatterySnapshot]:
    """Read battery state via CallNtPowerInformation without touching PCIe/dGPU/SMBus."""
    bat = psutil.sensors_battery()
    if not bat:
        return None

    if not IS_WINDOWS:
        return BatterySnapshot(
            ac_online=bool(bat.power_plugged),
            battery_pct=int(bat.percent),
            remaining_mwh=0,
            max_capacity_mwh=0,
            discharge_rate_w=0.0,
            voltage_mv=0,
        )

    class SYSTEM_BATTERY_STATE_STRUCT(ctypes.Structure):
        _fields_ = [
            ("AcOnLine", ctypes.c_ubyte),
            ("BatteryPresent", ctypes.c_ubyte),
            ("Charging", ctypes.c_ubyte),
            ("Discharging", ctypes.c_ubyte),
            ("Spare1", ctypes.c_ubyte * 3),
            ("Tag", ctypes.c_ubyte),
            ("MaxCapacity", ctypes.c_ulong),
            ("RemainingCapacity", ctypes.c_ulong),
            ("Rate", ctypes.c_long),  # signed mW (negative when discharging)
            ("EstimatedTime", ctypes.c_ulong),
            ("DefaultAlert1", ctypes.c_ulong),
            ("DefaultAlert2", ctypes.c_ulong),
        ]

    state = SYSTEM_BATTERY_STATE_STRUCT()
    try:
        powrprof = ctypes.windll.powrprof
        status = powrprof.CallNtPowerInformation(
            SYSTEM_BATTERY_STATE, None, 0, ctypes.byref(state), ctypes.sizeof(state)
        )
        if status == 0 and state.BatteryPresent:
            rate_mw = abs(int(state.Rate)) if state.Discharging else 0
            return BatterySnapshot(
                ac_online=bool(state.AcOnLine),
                battery_pct=int(bat.percent),
                remaining_mwh=int(state.RemainingCapacity),
                max_capacity_mwh=int(state.MaxCapacity),
                discharge_rate_w=round(rate_mw / 1000.0, 2),
                voltage_mv=0,
            )
    except Exception:
        pass

    return BatterySnapshot(
        ac_online=bool(bat.power_plugged),
        battery_pct=int(bat.percent),
        remaining_mwh=0,
        max_capacity_mwh=0,
        discharge_rate_w=0.0,
        voltage_mv=0,
    )
