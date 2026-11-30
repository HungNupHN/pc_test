"""LibreHardwareMonitor Live Telemetry Adapter (HTTP data.json + WMI fallback)."""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

from benchlab.telemetry.base import ITelemetryAdapter, TelemetryFrame

IS_WINDOWS = sys.platform == "win32"


def _parse_float(val_str: Any) -> float:
    if isinstance(val_str, (int, float)):
        return float(val_str)
    s = str(val_str or "").strip()
    for token in s.replace(",", ".").split():
        try:
            return float(token)
        except ValueError:
            continue
    return 0.0


class LHMAdapter(ITelemetryAdapter):
    """Manages LibreHardwareMonitor.exe background process and reads live sensor JSON/WMI."""

    def __init__(self, lhm_exe_path: Path, port: int = 8085) -> None:
        self.lhm_exe_path = lhm_exe_path
        self.port = port
        self._proc: Optional[subprocess.Popen] = None
        self._mutex_handle = None
        self._active = False
        self._start_mono = time.monotonic()

    def _ensure_config(self) -> None:
        """Enable minimized tray startup and local HTTP JSON server (127.0.0.1:8085)."""
        cfg_path = self.lhm_exe_path.with_name("LibreHardwareMonitor.config")
        desired = {
            "startMinMenuItem": "true",
            "startMinimizedMenuItem": "true",
            "minToTrayMenuItem": "true",
            "minimizeToTrayMenuItem": "true",
            "minCloseMenuItem": "true",
            "minimizeOnCloseMenuItem": "true",
            "runWebServerMenuItem": "true",
            "listenerPort": str(self.port),
        }
        try:
            if cfg_path.exists():
                tree = ET.parse(cfg_path)
                root = tree.getroot()
            else:
                root = ET.Element("configuration")
                tree = ET.ElementTree(root)

            app_settings = root.find("appSettings")
            if app_settings is None:
                app_settings = ET.SubElement(root, "appSettings")

            existing = {el.attrib.get("key"): el for el in app_settings.findall("add") if "key" in el.attrib}
            for k, v in desired.items():
                if k in existing:
                    existing[k].set("value", v)
                else:
                    ET.SubElement(app_settings, "add", {"key": k, "value": v})

            tree.write(cfg_path, encoding="utf-8", xml_declaration=True)
        except Exception:
            pass

    def _minimize_lhm_window(self) -> None:
        """Minimize or hide LibreHardwareMonitor window so it stays in tray only."""
        if not IS_WINDOWS:
            return
        try:
            import win32con
            import win32gui

            def _cb(hwnd: int, _lp: int) -> bool:
                title = win32gui.GetWindowText(hwnd) or ""
                if "Libre Hardware Monitor" in title and win32gui.IsWindowVisible(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                return True

            for _ in range(10):
                win32gui.EnumWindows(_cb, 0)
                time.sleep(0.3)
        except Exception:
            pass

    def _is_lhm_running(self) -> bool:
        try:
            import psutil

            for p in psutil.process_iter(["name"]):
                if (p.info.get("name") or "").lower() == "librehardwaremonitor.exe":
                    return True
        except Exception:
            pass
        return False

    def start_session(self, csv_path: Optional[Path] = None, poll_ms: int = 500) -> bool:
        if not IS_WINDOWS or not self.lhm_exe_path.exists():
            return False
        if (self._active and self._proc is not None and self._proc.poll() is None) or self._is_lhm_running():
            self._active = True
            import threading

            threading.Thread(target=self._minimize_lhm_window, daemon=True).start()
            return True

        self._ensure_config()
        try:
            self._mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\BenchLab_Telemetry_Mutex")
        except Exception:
            self._mutex_handle = None

        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7  # SW_SHOWMINNOACTIVE
            self._proc = subprocess.Popen(
                [str(self.lhm_exe_path)],
                cwd=str(self.lhm_exe_path.parent),
                startupinfo=si,
            )
            self._start_mono = time.monotonic()
            self._active = True
            import threading

            threading.Thread(target=self._minimize_lhm_window, daemon=True).start()
            return True
        except OSError as exc:
            if getattr(exc, "winerror", None) == 740:
                rc = ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", str(self.lhm_exe_path), "", str(self.lhm_exe_path.parent), 7
                )
                if rc > 32:
                    self._proc = None
                    self._start_mono = time.monotonic()
                    self._active = True
                    import threading

                    threading.Thread(target=self._minimize_lhm_window, daemon=True).start()
                    return True
            return False
        except Exception:
            return False

    def _walk_lhm_nodes(self, node: Dict[str, Any], path_parts: List[str], out: List[Dict[str, Any]]) -> None:
        text = str(node.get("Text", ""))
        cur_path = path_parts + ([text] if text else [])
        val = node.get("Value")
        if val is not None and str(val).strip() not in ("", "Value"):
            out.append({
                "name": text,
                "path": " / ".join(cur_path).lower(),
                "sensor_type": str(node.get("Type", "")).lower(),
                "value": _parse_float(val),
            })
        for child in node.get("Children") or []:
            if isinstance(child, dict):
                self._walk_lhm_nodes(child, cur_path, out)

    def _read_http_sensors(self) -> Optional[List[Dict[str, Any]]]:
        url = f"http://127.0.0.1:{self.port}/data.json"
        try:
            with urllib.request.urlopen(url, timeout=0.6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            sensors: List[Dict[str, Any]] = []
            if isinstance(data, dict):
                self._walk_lhm_nodes(data, [], sensors)
            return sensors or None
        except Exception:
            return None

    def _read_wmi_sensors(self) -> Optional[List[Dict[str, Any]]]:
        if not IS_WINDOWS:
            return None
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            try:
                wmi = win32com.client.GetObject("winmgmts:\\\\.\\root\\LibreHardwareMonitor")
                items = wmi.ExecQuery("SELECT Name, SensorType, Value, Parent FROM Sensor")
                sensors = []
                for it in items:
                    sensors.append({
                        "name": str(it.Name),
                        "path": f"{it.Parent} / {it.Name}".lower(),
                        "sensor_type": str(it.SensorType).lower(),
                        "value": float(it.Value or 0.0),
                    })
                return sensors or None
            finally:
                pythoncom.CoUninitialize()
        except Exception:
            return None

    def read_latest_frame(self) -> Optional[TelemetryFrame]:
        if not IS_WINDOWS or not self._active:
            return None

        sensors = self._read_http_sensors() or self._read_wmi_sensors()
        if not sensors:
            return None

        cpu_temp = 0.0
        cpu_power = 0.0
        cpu_clock = 0.0
        cpu_usage = 0.0
        gpu_temp = 0.0
        gpu_hotspot = 0.0
        gpu_power = 0.0
        gpu_clock = 0.0
        gpu_usage = 0.0
        ssd_temp = 0.0
        ram_used = 0.0

        cpu_clocks: List[float] = []

        for s in sensors:
            p = s["path"]
            n = s["name"].lower()
            v = s["value"]
            st = s["sensor_type"]

            is_cpu = ("amd ryzen" in p or "intel core" in p or "/amdcpu/" in p or "/intelcpu/" in p)
            is_gpu = ("nvidia" in p or "radeon" in p or "/gpu-" in p)
            is_board_or_net = (
                "nuvoton" in p or "embedded controller" in p or "ethernet" in p
                or "wi-fi" in p or "tailscale" in p or "local area" in p or "motherboard" in p
            )

            if is_cpu:
                if st == "temperature" and (0 < v < 130):
                    if "tctl/tdie" in n or "package" in n or cpu_temp == 0.0:
                        cpu_temp = v
                elif st == "power" and (0 <= v < 500):
                    if n == "package" or "package" in n or "ppt" in n:
                        cpu_power = v
                elif st == "clock" and ("core #" in n or "cores (average)" in n) and "effective" not in n and "bus" not in n and (200 < v < 7000):
                    cpu_clocks.append(v)
                elif st == "load" and n == "cpu total" and (0 <= v <= 100):
                    cpu_usage = v

            elif is_gpu:
                if st == "temperature" and (0 < v < 120):
                    if "gpu core" in n:
                        gpu_temp = v
                    elif "hot spot" in n:
                        gpu_hotspot = v
                elif st == "power" and (0 <= v < 600):
                    if "gpu package" in n or "gpu power" in n or gpu_power == 0.0:
                        gpu_power = v
                elif st == "clock" and "gpu core" in n and (100 < v < 4000):
                    gpu_clock = v
                elif st == "load" and "gpu core" in n and (0 <= v <= 100):
                    gpu_usage = v

            elif not is_board_or_net and st == "temperature" and ("composite temperature" in n or "temperature" in n) and (10 < v < 110):
                if ssd_temp == 0.0:
                    ssd_temp = v

            if st == "data" and n == "memory used" and (0 < v < 512):
                ram_used = v

        if cpu_clocks:
            cpu_clock = round(sum(cpu_clocks) / len(cpu_clocks), 1)

        return TelemetryFrame(
            timestamp_ms=int(time.time() * 1000),
            elapsed_sec=round(time.monotonic() - self._start_mono, 2),
            profile="lhm_live",
            cpu_temp_c=round(cpu_temp, 1),
            cpu_power_w=round(cpu_power, 2),
            cpu_eff_clock_mhz=round(cpu_clock, 1),
            cpu_usage_pct=round(cpu_usage, 1),
            gpu_temp_c=round(gpu_temp, 1),
            gpu_hotspot_c=round(gpu_hotspot, 1),
            gpu_power_w=round(gpu_power, 2),
            gpu_clock_mhz=round(gpu_clock, 1),
            gpu_usage_pct=round(gpu_usage, 1),
            ssd_temp_c=round(ssd_temp, 1),
            ram_used_gb=round(ram_used, 2),
        )

    def stop_session(self) -> None:
        self._active = False
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    self._proc.wait(timeout=2.0)
            except Exception:
                pass
            try:
                if self._proc.poll() is None:
                    self._proc.kill()
            except Exception:
                pass
            self._proc = None
        if IS_WINDOWS:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/IM", "LibreHardwareMonitor.exe"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
            except Exception:
                pass
        if IS_WINDOWS and self._mutex_handle:
            try:
                ctypes.windll.kernel32.ReleaseMutex(self._mutex_handle)
                ctypes.windll.kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None
