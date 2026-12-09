"""Real Windows Hardware Probe & Software Readiness Scanner (with Mock fallback)."""

from __future__ import annotations

import datetime as dt
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil

from benchlab.core.paths import get_app_root
from benchlab.core.system_tuner import (
    POWER_LABELS,
    check_all_access,
    get_antivirus_products,
    get_power_mode,
    get_power_timeouts,
)
from benchlab.core.tool_installer import INSTALL_RECIPES, can_auto_install

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = get_app_root()
TOOLS_DIR = PROJECT_ROOT / "tools"
VIRTUAL_GPU_KEYWORDS = ("parsec", "microsoft basic", "virtual", "remote", "spacedesk", "vnc")


def sanitize_slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return re.sub(r"_+", "_", cleaned).strip("_") or "Unknown_Machine"


def _short_cpu_name(cpu_name: str) -> str:
    cleaned = re.sub(r"\(R\)|\(TM\)|Processor|CPU|@.*$", "", cpu_name, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return sanitize_slug("-".join(cleaned.split()[:4]))


class WindowsHardwareProbe:
    """Collects real Windows 10/11 hardware, OS environment, and installed benchmark tools."""

    def __init__(self, machine_alias: str = "") -> None:
        self._machine_alias = machine_alias.strip()
        self._cached_machine_info: Optional[Dict[str, Any]] = None
        self._cached_bios_ver: Optional[str] = None
        self._cached_software: Optional[List[Dict[str, Any]]] = None
        self._cached_av: Optional[List[Dict[str, Any]]] = None

    @property
    def machine_alias(self) -> str:
        return self._machine_alias

    def set_machine_alias(self, alias: str) -> None:
        self._machine_alias = alias.strip()
        self._cached_machine_info = None

    def invalidate_software_cache(self) -> None:
        self._cached_software = None

    def _wmi_query(self, wmi_class: str) -> List[Any]:
        if not IS_WINDOWS:
            return []
        try:
            import wmi

            client = wmi.WMI()
            return list(getattr(client, wmi_class)())
        except Exception:
            return []

    def get_machine_info(self) -> Dict[str, Any]:
        if self._cached_machine_info is not None:
            return self._cached_machine_info
        sys_rows = self._wmi_query("Win32_ComputerSystem")
        board_rows = self._wmi_query("Win32_BaseBoard")
        cpu_rows = self._wmi_query("Win32_Processor")
        gpu_rows = self._wmi_query("Win32_VideoController")
        ram_rows = self._wmi_query("Win32_PhysicalMemory")
        disk_rows = self._wmi_query("Win32_DiskDrive")

        manufacturer = getattr(sys_rows[0], "Manufacturer", "Unknown") if sys_rows else "Unknown"
        model = getattr(sys_rows[0], "Model", "Unknown PC") if sys_rows else platform.node()
        if any(bad in model.lower() for bad in ("o.e.m", "system product", "default string")) and board_rows:
            model = getattr(board_rows[0], "Product", model)

        cpu_name = getattr(cpu_rows[0], "Name", platform.processor() or "Unknown CPU") if cpu_rows else "Unknown CPU"
        phys_cores = psutil.cpu_count(logical=False) or 0
        log_threads = psutil.cpu_count(logical=True) or 0

        gpus = []
        for idx, g in enumerate(gpu_rows):
            g_name = getattr(g, "Name", "Unknown GPU") or "Unknown GPU"
            if any(vk in g_name.lower() for vk in VIRTUAL_GPU_KEYWORDS):
                continue
            raw_ram = int(getattr(g, "AdapterRAM", 0) or 0)
            vram_mb = round(raw_ram / (1024 * 1024)) if raw_ram > 0 else self._read_gpu_vram_64bit(g_name)
            gpus.append(
                {
                    "index": idx,
                    "name": g_name,
                    "vram_mb": vram_mb,
                    "driver_version": getattr(g, "DriverVersion", ""),
                }
            )
        if not gpus:
            gpus.append({"index": 0, "name": "Unknown GPU", "vram_mb": 0, "driver_version": ""})

        ram_total_gb = round(psutil.virtual_memory().total / (1024**3))
        ram_speed = getattr(ram_rows[0], "ConfiguredClockSpeed", 0) if ram_rows else 0
        ssd_model = getattr(disk_rows[0], "Model", "NVMe SSD") if disk_rows else "Unknown Drive"

        default_slug = sanitize_slug(f"{model}__{_short_cpu_name(cpu_name)}__{ram_total_gb}GB")
        slug = sanitize_slug(self._machine_alias) if self._machine_alias else default_slug

        info = {
            "schema_version": "2.1.0",
            "mode": "WINDOWS_NATIVE",
            "machine_slug": slug,
            "machine_alias": self._machine_alias or model,
            "system": {
                "manufacturer": manufacturer,
                "model": model,
                "chassis_type": "Notebook" if psutil.sensors_battery() else "Desktop",
            },
            "hardware": {
                "cpu": {
                    "name": cpu_name.strip(),
                    "architecture": platform.machine(),
                    "physical_cores": phys_cores,
                    "logical_threads": log_threads,
                },
                "gpus": gpus,
                "memory": {
                    "total_gb": ram_total_gb,
                    "type": "DDR/LPDDR",
                    "speed_mts": ram_speed,
                },
                "storage_target": {
                    "drive_letter": str(PROJECT_ROOT.drive or "C:"),
                    "model": ssd_model,
                    "capacity_gb": round(shutil.disk_usage(PROJECT_ROOT).total / (1024**3), 1),
                },
                "display": self._get_display_info(),
                "battery": self._get_battery_static(),
            },
        }
        self._cached_machine_info = info
        return info

    def _read_gpu_vram_64bit(self, gpu_name: str) -> int:
        """Read 64-bit HardwareInformation.qwMemorySize from Registry for >4GB GPUs."""
        if not IS_WINDOWS:
            return 0
        try:
            import winreg

            base_key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base_key) as class_key:
                for i in range(16):
                    try:
                        sub_name = winreg.EnumKey(class_key, i)
                        with winreg.OpenKey(class_key, sub_name) as sub_key:
                            desc, _ = winreg.QueryValueEx(sub_key, "DriverDesc")
                            if gpu_name.lower() in str(desc).lower() or str(desc).lower() in gpu_name.lower():
                                qw, _ = winreg.QueryValueEx(sub_key, "HardwareInformation.qwMemorySize")
                                return round(int(qw) / (1024 * 1024))
                    except OSError:
                        continue
        except Exception:
            pass
        return 0

    def _get_display_info(self) -> Dict[str, Any]:
        width, height, dpi_pct = 1920, 1080, 100
        if IS_WINDOWS:
            try:
                import ctypes

                user32 = ctypes.windll.user32
                width = user32.GetSystemMetrics(0)
                height = user32.GetSystemMetrics(1)
                dpi = user32.GetDpiForSystem()
                dpi_pct = round((dpi / 96.0) * 100)
            except Exception:
                pass
        return {
            "resolution_physical": f"{width}x{height}",
            "refresh_rate_hz": 0,
            "windows_dpi_scale_pct": dpi_pct,
        }

    def _get_battery_static(self) -> Dict[str, Any]:
        bat = psutil.sensors_battery()
        if not bat:
            return {"design_capacity_mwh": 0, "full_charge_capacity_mwh": 0, "wear_pct": 0.0}
        return {"design_capacity_mwh": 0, "full_charge_capacity_mwh": 0, "wear_pct": 0.0}

    def get_run_metadata(self, run_tag: str = "AC_BestPerf") -> Dict[str, Any]:
        now_local = dt.datetime.now().astimezone()
        machine = self.get_machine_info()
        bat = psutil.sensors_battery()
        if self._cached_bios_ver is None:
            bios_rows = self._wmi_query("Win32_BIOS")
            self._cached_bios_ver = getattr(bios_rows[0], "SMBIOSBIOSVersion", "") if bios_rows else ""
        bios_ver = self._cached_bios_ver
        free_gb = round(shutil.disk_usage(PROJECT_ROOT).free / (1024**3), 1)
        gpu_driver = machine["hardware"]["gpus"][0].get("driver_version", "")

        return {
            "schema_version": "2.1.0",
            "mode": "WINDOWS_NATIVE",
            "machine_slug": machine["machine_slug"],
            "run_tag": sanitize_slug(run_tag),
            "timestamp_utc": now_local.astimezone(dt.timezone.utc).isoformat(),
            "timestamp_local": now_local.isoformat(),
            "os_environment": {
                "os_name": f"{platform.system()} {platform.release()}",
                "os_build": platform.version(),
                "bios_version": bios_ver,
                "gpu_driver_version": gpu_driver,
                "power_source": "AC_PLUGGED" if (not bat or bat.power_plugged) else "DC_BATTERY",
                "battery_percent_start": int(bat.percent) if bat else 100,
                "windows_power_plan": "Balanced",
                "windows_power_overlay_mode": POWER_LABELS.get(get_power_mode(), "Balanced"),
                "vbs_enabled": None,
                "hvci_memory_integrity": None,
                "gpu_hags_enabled": None,
                "display_brightness_pct": None,
                "calibrated_nits": None,
            },
            "storage_free_gb_at_start": free_gb,
            "telemetry_backend": "HWiNFO64 Portable (Pending)",
        }

    def get_preflight_checks(
        self,
        current_cpu_temp: float = 0.0,
        software_checks: Optional[List[Dict[str, Any]]] = None,
        refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        bat = psutil.sensors_battery()
        plugged = True if not bat else bool(bat.power_plugged)
        cpu_idle = psutil.cpu_percent(interval=None)
        free_gb = round(shutil.disk_usage(PROJECT_ROOT).free / (1024**3), 1)
        sw = software_checks if software_checks is not None else self.get_software_checks(refresh=refresh)
        ready = sum(1 for item in sw if item["status"] == "pass")
        power_mode = get_power_mode()
        power_timeouts = get_power_timeouts()
        if self._cached_av is None or refresh:
            self._cached_av = get_antivirus_products()
        av_list = self._cached_av
        av_enabled = [a["name"] for a in av_list if a.get("enabled")]
        acc = check_all_access(PROJECT_ROOT)
        acc_parts = [
            f"Admin={'OK' if acc['is_admin'] else 'NO'}",
            f"Disk={'OK' if acc['write_runs_ok'] else 'NO'}",
            f"WMI={'OK' if acc['wmi_ok'] else 'NO'}",
            f"UAC={acc['uac']['level']}",
        ]

        return [
            {
                "id": "access_check",
                "label": "Quyền truy cập & UAC (Access Check)",
                "value": " · ".join(acc_parts),
                "status": "pass" if acc["all_ok"] else "warn",
                "detail": "Đủ toàn bộ quyền để chạy HWiNFO64/FIO/PresentMon." if acc["all_ok"] else "Chưa có quyền Admin đầy đủ — bấm 'Bật Quyền Admin (UAC)' bên dưới.",
            },
            {
                "id": "power_mode",
                "label": "Windows Power Mode",
                "value": POWER_LABELS.get(power_mode, power_mode),
                "status": "pass" if power_mode == "best_performance" else "warn",
                "detail": "Nên chuyển sang Best Performance khi đo hiệu năng, hoặc Best Power Efficiency + Energy Saver khi test pin.",
            },
            {
                "id": "sleep_screen",
                "label": "Tắt Màn Hình & Ngủ (Battery / Plug-in)",
                "value": (
                    f"Screen: Pin {power_timeouts['screen_dc_label']} · Sạc {power_timeouts['screen_ac_label']} | "
                    f"Sleep: Pin {power_timeouts['sleep_dc_label']} · Sạc {power_timeouts['sleep_ac_label']}"
                ),
                "status": "pass" if power_timeouts["all_never"] else "warn",
                "detail": (
                    "Đã đặt Never cho cả Battery (Pin) và Plug-in (Cắm sạc)."
                    if power_timeouts["all_never"]
                    else "Màn hình hoặc Sleep vẫn đang có hẹn giờ — bấm 'Turn Off Sleep & Screen Off' ở dưới."
                ),
            },
            {
                "id": "antivirus",
                "label": "Antivirus / Security",
                "value": ", ".join(av_enabled) if av_enabled else "Disabled / Excluded",
                "status": "warn" if av_enabled else "pass",
                "detail": "Bấm 'Mở App Security' để tạm tắt quét virus/file (Real-time protection) tránh chặn công cụ benchmark.",
            },
            {
                "id": "ac_power",
                "label": "Nguồn điện (AC Charger)",
                "value": f"{'AC Plugged' if plugged else 'On Battery (DC)'}" + (f" ({bat.percent}%)" if bat else ""),
                "status": "pass" if plugged else "warn",
                "detail": "Cắm sạc AC cho bài hiệu năng; rút sạc khi chạy Test Pin.",
            },
            {
                "id": "idle_cpu",
                "label": "CPU Background Load & Idle Temp",
                "value": f"Load {cpu_idle:.1f}% · Temp {current_cpu_temp:.1f} °C",
                "status": "pass" if cpu_idle < 6.0 else "warn",
                "detail": "Nên giữ CPU Idle < 5% trước khi bắt đầu benchmark.",
            },
            {
                "id": "disk_space",
                "label": "Dung lượng trống ổ nội bộ",
                "value": f"{free_gb} GB free ({PROJECT_ROOT})",
                "status": "pass" if free_gb >= 30.0 else "fail",
                "detail": "Bắt buộc chạy và ghi log 100% trên ổ nội bộ (không dùng SMB).",
            },
            {
                "id": "tools_check",
                "label": "Công cụ Benchmark & Telemetry",
                "value": f"{ready}/{len(sw)} đã phát hiện",
                "status": "pass" if ready >= 3 else "warn",
                "detail": "Xem chi tiết đường dẫn từng phần mềm ở tab 'Kiểm tra Phần mềm'.",
            },
        ]

    @staticmethod
    def _find_appx_package(keyword: str) -> tuple[str, str]:
        """Detect Microsoft Store AppX packages from AppModel Repository."""
        if not IS_WINDOWS:
            return "", ""
        try:
            import winreg

            repo = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, repo) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    pkg_name = winreg.EnumKey(k, i)
                    if keyword.lower() in pkg_name.lower():
                        with winreg.OpenKey(k, pkg_name) as sk:
                            loc = str(winreg.QueryValueEx(sk, "PackageRootFolder")[0])
                        parts = pkg_name.split("_")
                        ver = parts[1] if len(parts) > 1 else ""
                        return ver, loc
        except Exception:
            pass
        return "", ""

    @staticmethod
    def _scan_uninstall_registry() -> List[Dict[str, str]]:
        """Read installed apps from Windows Uninstall Registry (HKLM, WOW6432Node, HKCU)."""
        if not IS_WINDOWS:
            return []
        import winreg

        entries: List[Dict[str, str]] = []
        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, path in roots:
            try:
                with winreg.OpenKey(hive, path) as key:
                    count = winreg.QueryInfoKey(key)[0]
                    for i in range(count):
                        try:
                            sub_name = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, sub_name) as sk:
                                name = str(winreg.QueryValueEx(sk, "DisplayName")[0])
                                loc = ""
                                icon = ""
                                try:
                                    loc = str(winreg.QueryValueEx(sk, "InstallLocation")[0]).strip(' "')
                                except OSError:
                                    pass
                                try:
                                    icon = str(winreg.QueryValueEx(sk, "DisplayIcon")[0]).split(",")[0].strip(' "')
                                except OSError:
                                    pass
                                ver = ""
                                try:
                                    ver = str(winreg.QueryValueEx(sk, "DisplayVersion")[0]).strip()
                                except OSError:
                                    pass
                                entries.append({"name": name, "loc": loc, "icon": icon, "ver": ver})
                        except OSError:
                            continue
            except OSError:
                continue
        return entries

    @staticmethod
    def _get_steam_library_paths() -> List[Path]:
        """Discover all Steam library folders (C:, D:, E:, etc.) from SteamPath + libraryfolders.vdf."""
        if not IS_WINDOWS:
            return []
        libs: List[Path] = []
        steam_root = Path(r"C:\Program Files (x86)\Steam")
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                sp, _ = winreg.QueryValueEx(k, "SteamPath")
                if sp:
                    steam_root = Path(str(sp))
        except OSError:
            pass

        if steam_root.exists():
            libs.append(steam_root)
            vdf = steam_root / "steamapps" / "libraryfolders.vdf"
            if vdf.exists():
                try:
                    text = vdf.read_text(encoding="utf-8", errors="replace")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                        p = Path(m.group(1).replace("\\\\", "\\"))
                        if p.exists() and p not in libs:
                            libs.append(p)
                except Exception:
                    pass
        return libs

    @staticmethod
    def _get_exe_version(exe_path: str) -> str:
        """Read FileVersion from Windows PE header via win32api; return '' if unavailable."""
        if not IS_WINDOWS or not exe_path or not exe_path.lower().endswith(".exe"):
            return ""
        try:
            import win32api

            info = win32api.GetFileVersionInfo(exe_path, "\\")
            ms = info["FileVersionMS"]
            ls = info["FileVersionLS"]
            v = f"{win32api.HIWORD(ms)}.{win32api.LOWORD(ms)}.{win32api.HIWORD(ls)}"
            return "" if v == "0.0.0" else v
        except Exception:
            return ""

    @staticmethod
    def _find_first(
        candidates: List[str],
        cli_names: Optional[List[str]] = None,
        reg_entries: Optional[List[Dict[str, str]]] = None,
        reg_keywords: Optional[List[str]] = None,
        steam_subpaths: Optional[List[str]] = None,
        steam_libs: Optional[List[Path]] = None,
    ) -> tuple[Optional[str], str]:
        reg_ver = ""
        if reg_entries and reg_keywords:
            for entry in reg_entries:
                if any(kw in entry["name"].lower() for kw in reg_keywords):
                    reg_ver = entry.get("ver", "")
                    break

        # 1. Explicit candidate paths (supports * globbing for versions like Blender 4.x / 5.x)
        for raw in candidates:
            expanded = os.path.expandvars(raw.replace("{TOOLS}", str(TOOLS_DIR)))
            if "*" in expanded:
                parent = Path(expanded.split("*")[0]).parent
                if parent.exists():
                    for match in sorted(parent.glob(Path(expanded).name), reverse=True):
                        if match.is_file():
                            return str(match), reg_ver
            else:
                p = Path(expanded)
                if p.exists():
                    return str(p), reg_ver

        # 2. Recursive scan inside tools/ for matching executable names
        if TOOLS_DIR.exists() and cli_names:
            for cli in cli_names:
                for match in TOOLS_DIR.rglob(cli):
                    if match.is_file():
                        return str(match), reg_ver

        # 3. PATH lookup
        for cli in (cli_names or []):
            found = shutil.which(cli)
            if found:
                return found, reg_ver

        # 4. Windows Uninstall Registry (catches D:\, custom paths, FurMark2, Geekbench, CrystalDiskMark, Blender...)
        if reg_entries and reg_keywords:
            for entry in reg_entries:
                ename = entry["name"].lower()
                if any(kw in ename for kw in reg_keywords):
                    icon = entry["icon"]
                    ver = entry.get("ver", "")
                    if icon and icon.lower().endswith(".exe") and Path(icon).exists():
                        return icon, ver
                    loc = entry["loc"]
                    if loc and Path(loc).exists():
                        for cli in (cli_names or []):
                            candidate = Path(loc) / cli
                            if candidate.exists():
                                return str(candidate), ver
                            for match in Path(loc).rglob(cli):
                                return str(match), ver
                        return loc, ver

        # 5. Steam Libraries (3DMark Demo / Full on any drive)
        if steam_libs and steam_subpaths:
            for lib in steam_libs:
                for sub in steam_subpaths:
                    p = lib / "steamapps" / "common" / sub
                    if p.exists():
                        return str(p), reg_ver

        # 6. WinGet Packages directory
        if IS_WINDOWS:
            winget_pkgs = Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"))
            if winget_pkgs.exists():
                for cli in (cli_names or []):
                    for match in winget_pkgs.rglob(cli):
                        return str(match), reg_ver
        return None, ""

    def get_software_checks(self, refresh: bool = False) -> List[Dict[str, Any]]:
        if self._cached_software is not None and not refresh:
            return self._cached_software
        reg_entries = self._scan_uninstall_registry()
        steam_libs = self._get_steam_library_paths()

        # (tool_id, group, name, tier, method, paths, cli_names, reg_kws, steam_subs)
        specs = [
            # --- Cột 1: Phần mềm cơ bản (Core, Synthetic & Launchers) ---
            ("hwinfo64", "core", "HWiNFO64 Portable (Free)", "Core Telemetry", "Auto-CSV", [r"{TOOLS}\hwinfo64\HWiNFO64.exe", r"C:\Program Files\HWiNFO64\HWiNFO64.exe"], ["HWiNFO64.exe"], ["hwinfo"], []),
            ("lhm", "core", "LibreHardwareMonitor", "Fallback Telemetry", "HTTP / WMI", [r"{TOOLS}\lhm\LibreHardwareMonitor.exe", r"{TOOLS}\lhm\LibreHardwareMonitorLib.dll"], ["LibreHardwareMonitor.exe", "LibreHardwareMonitorLib.dll"], ["librehardware"], []),
            ("batterymon", "core", "BatteryMon (PassMark)", "Battery / Telemetry", "App / Log", [r"C:\Program Files (x86)\BatteryMon\BatteryMon.exe", r"C:\Program Files\BatteryMon\BatteryMon.exe", r"{TOOLS}\batterymon\BatteryMon.exe"], ["BatteryMon.exe"], ["batterymon"], []),
            ("presentmon", "core", "Intel PresentMon v2", "Gaming Telemetry", "CLI ETW", [r"{TOOLS}\presentmon\PresentMon.exe"], ["PresentMon.exe"], ["presentmon"], []),
            ("cinebench_r23", "core", "Cinebench R23", "Synthetic CPU", "CLI + GUI Visual", [r"{TOOLS}\cinebench_r23\Cinebench.exe", r"{TOOLS}\cinebench_r23\*\Cinebench.exe", r"C:\Program Files\CinebenchR23\Cinebench.exe"], [], ["cinebench r23"], []),
            ("cinebench_2024", "core", "Cinebench 2024", "Synthetic CPU/GPU", "CLI + GUI Visual", [r"{TOOLS}\cinebench_2024\Cinebench.exe", r"{TOOLS}\cinebench_2024\*\Cinebench.exe", r"{TOOLS}\cinebench_2024\*\*\Cinebench.exe", r"C:\Program Files\Maxon Cinebench 2024\Cinebench.exe"], [], ["cinebench 2024"], []),
            ("cinebench_2026", "core", "Cinebench 2026 (Store)", "Synthetic CPU/GPU", "MS Store AppX", [r"%LOCALAPPDATA%\Microsoft\WindowsApps\*Cinebench*.exe"], [], ["cinebench"], []),
            ("geekbench6", "core", "Geekbench 6 Free", "Synthetic CPU/GPU", "Hybrid GUI", [r"C:\Program Files\Geekbench 6\Geekbench 6.exe", r"C:\Program Files (x86)\Geekbench 6\Geekbench 6.exe", r"{TOOLS}\geekbench6\Geekbench 6.exe"], ["Geekbench 6.exe", "geekbench6.exe"], ["geekbench 6"], []),
            ("sevenzip", "core", "7-Zip CLI (7z.exe)", "Synthetic CPU", "CLI (7z b)", [r"{TOOLS}\7zip\7z.exe", r"C:\Program Files\7-Zip\7z.exe"], ["7z.exe"], ["7-zip"], []),
            ("fio", "core", "FIO (Flexible I/O)", "Synthetic Storage", "CLI JSON", [r"{TOOLS}\fio\fio.exe", r"C:\Program Files\fio\fio.exe"], ["fio.exe"], ["fio"], []),
            ("crystaldiskmark", "core", "CrystalDiskMark 8", "Storage (GUI)", "Hybrid GUI", [r"{TOOLS}\cdm8\DiskMark64.exe", r"C:\Program Files\CrystalDiskMark8\DiskMark64.exe", r"C:\Program Files\CrystalDiskMark*\DiskMark64.exe"], ["DiskMark64.exe", "DiskMark64A.exe"], ["crystaldiskmark"], []),
            ("3dmark_demo", "core", "3DMark (Steam Demo / Full)", "GPU Synthetic", "Hybrid GUI + OCR", [r"C:\Program Files (x86)\Steam\steamapps\common\3DMark\3DMark.exe"], ["3DMark.exe", "3DMarkCmd.exe"], ["3dmark"], [r"3DMark\3DMark.exe", r"3DMark\bin\x64\3DMark.exe"]),
            ("furmark2", "core", "FurMark 2", "GPU Synthetic", "CLI + GUI Visual", [r"{TOOLS}\furmark2\FurMark_GUI.exe", r"C:\Program Files\Geeks3D\FurMark2_x64\FurMark_GUI.exe", r"C:\Program Files\Geeks3D\FurMark2*\FurMark*.exe"], ["FurMark_GUI.exe", "FurMark.exe", "furmark.exe"], ["furmark"], []),
            ("gravitymark", "core", "GravityMark", "GPU Synthetic", "CLI", [r"{TOOLS}\gravitymark\GravityMark.exe", r"C:\Program Files\GravityMark\GravityMark.exe", r"C:\Program Files\GravityMark\bin\GravityMark.exe", r"C:\Program Files\Tellusim\GravityMark\GravityMark.exe", r"C:\Program Files\Tellusim\GravityMark\bin\GravityMark.exe"], ["GravityMark.exe", "GravityMark_x64.exe"], ["gravitymark"], []),
            ("pugetbench_creators", "core", "PugetBench for Creators", "Direct Bench", "CLI / App", [r"%LOCALAPPDATA%\Programs\PugetBench for Creators\PugetBench for Creators.exe", r"C:\Program Files\PugetBench for Creators\PugetBench for Creators.exe", r"{TOOLS}\pugetbench\PugetBench for Creators.exe"], ["PugetBench for Creators.exe", "pugetbench-cli.exe"], ["pugetbench"], []),
            ("ffmpeg", "core", "FFmpeg 4K Media", "Direct Bench", "CLI", [r"{TOOLS}\ffmpeg\ffmpeg.exe"], ["ffmpeg.exe"], ["ffmpeg"], []),
            ("llama_bench", "core", "llama-bench (llama.cpp)", "Direct Bench (AI)", "CLI JSON", [r"{TOOLS}\llama_cpp\llama-bench.exe"], ["llama-bench.exe"], ["llama.cpp"], []),
            ("steam", "core", "Steam", "Game Launcher", "Desktop App", [r"C:\Program Files (x86)\Steam\steam.exe", r"C:\Program Files\Steam\steam.exe"], ["steam.exe"], ["steam"], []),
            ("revoltg", "core", "RevoltG (Steam Launcher)", "Game Launcher", "Desktop App", [r"%LOCALAPPDATA%\Programs\RevoltG\RevoltG.exe", r"C:\Program Files\RevoltG\RevoltG.exe", r"{TOOLS}\revoltg\RevoltG.exe"], ["RevoltG.exe"], ["revoltg"], []),

            # --- Cột 2: Phần mềm mục tiêu (Target Work Apps) ---
            ("adobe_photoshop", "target", "Adobe Photoshop", "Target Work App", "JSX / PugetBench", [r"C:\Program Files\Adobe\Adobe Photoshop *\Photoshop.exe"], ["Photoshop.exe"], ["adobe photoshop"], []),
            ("adobe_premiere", "target", "Adobe Premiere Pro", "Target Work App", "CEP / PugetBench", [r"C:\Program Files\Adobe\Adobe Premiere Pro *\Adobe Premiere Pro.exe"], ["Adobe Premiere Pro.exe"], ["adobe premiere pro"], []),
            ("adobe_after_effects", "target", "Adobe After Effects", "Target Work App", "JSX / PugetBench", [r"C:\Program Files\Adobe\Adobe After Effects *\Support Files\AfterFX.exe"], ["AfterFX.exe"], ["adobe after effects"], []),
            ("adobe_lightroom", "target", "Adobe Lightroom Classic", "Target Work App", "Lua SDK", [r"C:\Program Files\Adobe\Adobe Lightroom Classic\Lightroom.exe"], ["Lightroom.exe"], ["adobe lightroom classic"], []),
            ("davinci_resolve", "target", "DaVinci Resolve", "Target Work App", "Python API", [r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"], ["Resolve.exe"], ["davinci resolve"], []),
            ("blender", "target", "Blender", "Target Work App", "CLI", [r"C:\Program Files\Blender Foundation\Blender *\blender.exe"], ["blender.exe"], ["blender"], []),

            # --- Cột 3: Game (Benchmark Games) ---
            ("game_cyberpunk_2077", "game", "Cyberpunk 2077", "Benchmark Game", "PresentMon v2", [r"C:\Program Files (x86)\Steam\steamapps\common\Cyberpunk 2077\bin\x64\Cyberpunk2077.exe"], [], ["cyberpunk 2077"], [r"Cyberpunk 2077\bin\x64\Cyberpunk2077.exe"]),
            ("game_wukong", "game", "Black Myth: Wukong", "Benchmark Game", "PresentMon v2", [r"C:\Program Files (x86)\Steam\steamapps\common\BlackMythWukong\b1.exe"], [], ["black myth"], [r"BlackMythWukong\b1.exe", r"Black Myth Wukong Benchmark Tool\b1.exe"]),
            ("game_sotr", "game", "Shadow of the Tomb Raider", "Benchmark Game", "PresentMon v2", [r"C:\Program Files (x86)\Steam\steamapps\common\Shadow of the Tomb Raider\SOTTR.exe"], [], ["shadow of the tomb raider"], [r"Shadow of the Tomb Raider\SOTTR.exe"]),
            ("game_cs2", "game", "Counter-Strike 2", "Benchmark Game", "PresentMon v2", [r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"], [], ["counter-strike 2"], [r"Counter-Strike Global Offensive\game\bin\win64\cs2.exe"]),
        ]
        results = []
        for tool_id, group, name, tier, method, paths, cli_names, reg_kws, steam_subs in specs:
            found, reg_ver = self._find_first(
                paths,
                cli_names=cli_names,
                reg_entries=reg_entries,
                reg_keywords=reg_kws,
                steam_subpaths=steam_subs,
                steam_libs=steam_libs,
            )
            version_str = (reg_ver or self._get_exe_version(found)) if found else ""
            if tool_id == "cinebench_2026" and not found and IS_WINDOWS:
                appx_ver, appx_loc = self._find_appx_package("cinebench")
                if appx_loc:
                    found = appx_loc
                    version_str = appx_ver
            recipe = INSTALL_RECIPES.get(tool_id, {})
            results.append(
                {
                    "id": tool_id,
                    "group": group,
                    "name": name,
                    "tier": tier,
                    "method": method,
                    "version": version_str,
                    "path": found or "",
                    "status": "pass" if found else "warn",
                    "can_auto_install": can_auto_install(tool_id),
                    "manual_url": recipe.get("url") if recipe.get("type") == "manual_url" else None,
                }
            )
        self._cached_software = results
        return results
