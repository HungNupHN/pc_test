"""Mock hardware probe and pre-flight checker for macOS development (--mock mode)."""

from __future__ import annotations

import datetime as dt
import platform
import re
from typing import Any, Dict, List


def sanitize_slug(value: str) -> str:
    """Convert arbitrary hardware name into a safe folder slug."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return re.sub(r"_+", "_", cleaned).strip("_") or "Unknown_Machine"


class MockHardwareProbe:
    """Generates realistic Windows 11 laptop hardware metadata matching v2.1 schema."""

    def __init__(self, machine_alias: str = "") -> None:
        self._machine_alias = machine_alias.strip()

    @property
    def machine_alias(self) -> str:
        return self._machine_alias

    def set_machine_alias(self, alias: str) -> None:
        self._machine_alias = alias.strip()

    def get_machine_info(self) -> Dict[str, Any]:
        """Static machine-level profile saved to runs/<Machine_Slug>/machine_info.json."""
        default_slug = "ASUS_ROG_G16__Ultra9-185H__RTX4070-8G__32GB"
        slug = sanitize_slug(self._machine_alias) if self._machine_alias else default_slug
        return {
            "schema_version": "2.1.0",
            "mode": "MOCK_SIMULATION",
            "host_dev_os": f"{platform.system()} {platform.release()}",
            "machine_slug": slug,
            "machine_alias": self._machine_alias or "ASUS ROG Zephyrus G16 (Mock)",
            "system": {
                "manufacturer": "ASUSTeK COMPUTER INC.",
                "model": "ROG Zephyrus G16 GU605MI",
                "chassis_type": "Notebook",
            },
            "hardware": {
                "cpu": {
                    "name": "Intel Core Ultra 9 185H",
                    "architecture": "Meteor Lake",
                    "physical_cores": 16,
                    "logical_threads": 22,
                    "base_tdp_w": 45,
                },
                "gpus": [
                    {
                        "index": 0,
                        "name": "NVIDIA GeForce RTX 4070 Laptop GPU",
                        "vram_mb": 8192,
                        "max_tgp_w": 115,
                        "resizable_bar": True,
                    },
                    {
                        "index": 1,
                        "name": "Intel Arc Graphics (iGPU)",
                        "vram_mb": 0,
                    },
                ],
                "memory": {
                    "total_gb": 32,
                    "type": "LPDDR5X",
                    "speed_mts": 7467,
                    "channels": "Dual/Quad-Channel",
                },
                "storage_target": {
                    "drive_letter": "C:",
                    "model": "Samsung PM9A1a 1TB NVMe",
                    "nvme_protocol": "PCIe 4.0 x4",
                    "capacity_gb": 953.8,
                },
                "display": {
                    "resolution_physical": "2560x1600",
                    "refresh_rate_hz": 240,
                    "windows_dpi_scale_pct": 150,
                },
                "battery": {
                    "design_capacity_mwh": 90000,
                    "full_charge_capacity_mwh": 88650,
                    "wear_pct": 1.5,
                },
            },
        }

    def get_run_metadata(self, run_tag: str = "AC_BestPerf") -> Dict[str, Any]:
        """Per-run snapshot saved to runs/<Machine_Slug>/run_XXX_.../metadata.json."""
        now_local = dt.datetime.now().astimezone()
        machine = self.get_machine_info()
        return {
            "schema_version": "2.1.0",
            "mode": "MOCK_SIMULATION",
            "machine_slug": machine["machine_slug"],
            "run_tag": sanitize_slug(run_tag),
            "timestamp_utc": now_local.astimezone(dt.timezone.utc).isoformat(),
            "timestamp_local": now_local.isoformat(),
            "os_environment": {
                "os_name": "Windows 11 Pro (Simulated)",
                "os_build": "26100.2314",
                "bios_version": "GU605MI.322",
                "gpu_driver_version": "566.14",
                "power_source": "AC_PLUGGED",
                "battery_percent_start": 100,
                "windows_power_plan": "Balanced",
                "windows_power_overlay_mode": "Best Performance",
                "vbs_enabled": True,
                "hvci_memory_integrity": True,
                "gpu_hags_enabled": True,
                "display_brightness_pct": 60,
                "calibrated_nits": None,
            },
            "storage_free_gb_at_start": 412.5,
            "telemetry_backend": "MockTelemetryEngine (500ms)",
        }

    def get_preflight_checks(self, current_cpu_temp: float = 44.5) -> List[Dict[str, Any]]:
        """Dashboard pre-flight checklist items with status levels: pass | warn | fail."""
        return [
            {
                "id": "sleep_screen",
                "label": "Tắt Màn Hình & Ngủ (Battery / Plug-in)",
                "value": "Screen: Pin 3 phút · Sạc 5 phút | Sleep: Pin Never (Không tắt) · Sạc Never (Không tắt)",
                "status": "warn",
                "detail": "Màn hình hoặc Sleep vẫn đang có hẹn giờ — bấm 'Turn Off Sleep & Screen Off' ở dưới.",
            },
            {
                "id": "ac_power",
                "label": "Nguồn điện (AC Charger)",
                "value": "AC Plugged (100%)",
                "status": "pass",
                "detail": "Sẵn sàng chạy benchmark hiệu năng (rút sạc khi chạy Test Pin).",
            },
            {
                "id": "idle_temp",
                "label": "Nhiệt độ nghỉ (CPU Idle)",
                "value": f"{current_cpu_temp:.1f} °C",
                "status": "pass" if current_cpu_temp < 55.0 else "warn",
                "detail": "Ngưỡng lý tưởng < 55 °C trước khi bắt đầu vòng đo.",
            },
            {
                "id": "vbs_hvci",
                "label": "VBS / Memory Integrity (HVCI)",
                "value": "Enabled",
                "status": "warn",
                "detail": "VBS đang bật (mặc định Win11) — đã ghi vào metadata.json để đối chiếu công bằng.",
            },
            {
                "id": "disk_space",
                "label": "Dung lượng trống ổ C:\\BenchLab",
                "value": "412.5 GB free",
                "status": "pass",
                "detail": "Đủ dung lượng cho FIO test và ghi log CSV cục bộ.",
            },
            {
                "id": "tools_check",
                "label": "Công cụ đo đạc (Telemetry & CLI)",
                "value": "Mock Mode (15/15 simulated)",
                "status": "pass",
                "detail": "Xem chi tiết từng phần mềm ở tab con 'Kiểm tra Phần mềm' bên cạnh.",
            },
        ]

    def get_software_checks(self) -> List[Dict[str, Any]]:
        """Detailed readiness list across 3 groups matching WindowsHardwareProbe."""
        return [
            # Cột 1: Phần mềm cơ bản (Core, Synthetic & Launchers)
            {"id": "hwinfo64", "group": "core", "name": "HWiNFO64 Portable (Free)", "tier": "Core Telemetry", "method": "Auto-CSV", "status": "pass", "version": "8.52", "path": r"C:\Program Files\HWiNFO64\HWiNFO64.exe", "can_auto_install": True},
            {"id": "lhm", "group": "core", "name": "LibreHardwareMonitor", "tier": "Fallback Telemetry", "method": "HTTP / WMI", "status": "pass", "version": "0.9.6", "path": r"tools\lhm\LibreHardwareMonitor.exe", "can_auto_install": True},
            {"id": "batterymon", "group": "core", "name": "BatteryMon (PassMark)", "tier": "Battery / Telemetry", "method": "App / Log", "status": "pass", "version": "2.1.1011", "path": r"C:\Program Files (x86)\BatteryMon\BatteryMon.exe", "can_auto_install": True},
            {"id": "presentmon", "group": "core", "name": "Intel PresentMon v2", "tier": "Gaming Telemetry", "method": "CLI ETW", "status": "pass", "version": "2.2.0", "path": r"tools\presentmon\PresentMon.exe", "can_auto_install": True},
            {"id": "cinebench_r23", "group": "core", "name": "Cinebench R23", "tier": "Synthetic CPU", "method": "CLI + GUI Visual", "status": "pass", "version": "23.2.0", "path": r"tools\cinebench_r23\Cinebench.exe", "can_auto_install": True},
            {"id": "cinebench_2024", "group": "core", "name": "Cinebench 2024", "tier": "Synthetic CPU/GPU", "method": "CLI + GUI Visual", "status": "pass", "version": "2024.1.0", "path": r"tools\cinebench_2024\Cinebench.exe", "can_auto_install": True},
            {"id": "cinebench_2026", "group": "core", "name": "Cinebench 2026 (Store)", "tier": "Synthetic CPU/GPU", "method": "MS Store AppX", "status": "pass", "version": "2026.1.3.0", "path": r"C:\Program Files\WindowsApps\MAXONComputerGmbH.Cinebench", "can_auto_install": True},
            {"id": "geekbench6", "group": "core", "name": "Geekbench 6 Free", "tier": "Synthetic CPU/GPU", "method": "Hybrid GUI", "status": "pass", "version": "6.4.0", "path": r"C:\Program Files (x86)\Geekbench 6\Geekbench 6.exe", "can_auto_install": True},
            {"id": "sevenzip", "group": "core", "name": "7-Zip CLI (7z.exe)", "tier": "Synthetic CPU", "method": "CLI (7z b)", "status": "pass", "version": "26.06", "path": r"C:\Program Files\7-Zip\7z.exe", "can_auto_install": True},
            {"id": "fio", "group": "core", "name": "FIO (Flexible I/O)", "tier": "Synthetic Storage", "method": "CLI JSON", "status": "pass", "version": "3.43", "path": r"C:\Program Files\fio\fio.exe", "can_auto_install": True},
            {"id": "crystaldiskmark", "group": "core", "name": "CrystalDiskMark 8", "tier": "Storage (GUI)", "method": "Hybrid GUI", "status": "pass", "version": "9.0.3", "path": r"C:\Program Files\CrystalDiskMark9\DiskMark64.exe", "can_auto_install": True},
            {"id": "3dmark_demo", "group": "core", "name": "3DMark (Steam Demo / Full)", "tier": "GPU Synthetic", "method": "Hybrid GUI + OCR", "status": "pass", "version": "—", "path": r"D:\SteamLibrary\steamapps\common\3DMark Demo", "can_auto_install": True},
            {"id": "furmark2", "group": "core", "name": "FurMark 2", "tier": "GPU Synthetic", "method": "CLI + GUI Visual", "status": "pass", "version": "2.10.2", "path": r"C:\Program Files\Geeks3D\FurMark2_x64\FurMark_GUI.exe", "can_auto_install": True},
            {"id": "gravitymark", "group": "core", "name": "GravityMark", "tier": "GPU Synthetic", "method": "CLI", "status": "pass", "version": "1.8.9.0", "path": r"C:\Program Files\GravityMark\bin\GravityMark.exe", "can_auto_install": True},
            {"id": "pugetbench_creators", "group": "core", "name": "PugetBench for Creators", "tier": "Direct Bench", "method": "CLI / App", "status": "pass", "version": "1.5.0", "path": r"C:\Program Files\PugetBench for Creators\PugetBench for Creators.exe", "can_auto_install": True},
            {"id": "ffmpeg", "group": "core", "name": "FFmpeg 4K Media", "tier": "Direct Bench", "method": "CLI", "status": "pass", "version": "9.1", "path": r"tools\ffmpeg\ffmpeg.exe", "can_auto_install": True},
            {"id": "llama_bench", "group": "core", "name": "llama-bench (llama.cpp)", "tier": "Direct Bench (AI)", "method": "CLI JSON", "status": "pass", "version": "b12823", "path": r"tools\llama_cpp\llama-bench.exe", "can_auto_install": True},
            {"id": "steam", "group": "core", "name": "Steam", "tier": "Game Launcher", "method": "Desktop App", "status": "pass", "version": "2.10.91", "path": r"C:\Program Files (x86)\Steam\steam.exe", "can_auto_install": True},
            {"id": "revoltg", "group": "core", "name": "RevoltG (Steam Launcher)", "tier": "Game Launcher", "method": "Desktop App", "status": "pass", "version": "—", "path": r"tools\revoltg\RevoltG.exe", "can_auto_install": True},

            # Cột 2: Phần mềm mục tiêu (Target Work Apps)
            {"id": "adobe_photoshop", "group": "target", "name": "Adobe Photoshop", "tier": "Target Work App", "method": "JSX / PugetBench", "status": "pass", "version": "26.2", "path": r"C:\Program Files\Adobe\Adobe Photoshop 2025\Photoshop.exe", "can_auto_install": False, "manual_url": "https://www.adobe.com/products/photoshop.html"},
            {"id": "adobe_premiere", "group": "target", "name": "Adobe Premiere Pro", "tier": "Target Work App", "method": "CEP / PugetBench", "status": "warn", "version": "", "path": "", "can_auto_install": False, "manual_url": "https://www.adobe.com/products/premiere.html"},
            {"id": "adobe_after_effects", "group": "target", "name": "Adobe After Effects", "tier": "Target Work App", "method": "JSX / PugetBench", "status": "warn", "version": "", "path": "", "can_auto_install": False, "manual_url": "https://www.adobe.com/products/aftereffects.html"},
            {"id": "adobe_lightroom", "group": "target", "name": "Adobe Lightroom Classic", "tier": "Target Work App", "method": "Lua SDK", "status": "warn", "version": "", "path": "", "can_auto_install": False, "manual_url": "https://www.adobe.com/products/photoshop-lightroom-classic.html"},
            {"id": "davinci_resolve", "group": "target", "name": "DaVinci Resolve", "tier": "Target Work App", "method": "Python API", "status": "pass", "version": "19.1", "path": r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe", "can_auto_install": False, "manual_url": "https://www.blackmagicdesign.com/products/davinciresolve"},
            {"id": "blender", "group": "target", "name": "Blender", "tier": "Target Work App", "method": "CLI", "status": "pass", "version": "4.3.0", "path": r"C:\Program Files\Blender Foundation\Blender 4.3\blender.exe", "can_auto_install": True},

            # Cột 3: Game (Benchmark Games)
            {"id": "game_cyberpunk_2077", "group": "game", "name": "Cyberpunk 2077", "tier": "Benchmark Game", "method": "PresentMon v2", "status": "pass", "version": "2.2", "path": r"D:\SteamLibrary\steamapps\common\Cyberpunk 2077\bin\x64\Cyberpunk2077.exe", "can_auto_install": False, "manual_url": "https://store.steampowered.com/app/1091500/Cyberpunk_2077/"},
            {"id": "game_wukong", "group": "game", "name": "Black Myth: Wukong", "tier": "Benchmark Game", "method": "PresentMon v2", "status": "warn", "version": "", "path": "", "can_auto_install": False, "manual_url": "https://store.steampowered.com/app/2358720/Black_Myth_Wukong/"},
            {"id": "game_sotr", "group": "game", "name": "Shadow of the Tomb Raider", "tier": "Benchmark Game", "method": "PresentMon v2", "status": "warn", "version": "", "path": "", "can_auto_install": False, "manual_url": "https://store.steampowered.com/app/750920/Shadow_of_the_Tomb_Raider_Definitive_Edition/"},
            {"id": "game_cs2", "group": "game", "name": "Counter-Strike 2", "tier": "Benchmark Game", "method": "PresentMon v2", "status": "pass", "version": "—", "path": r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe", "can_auto_install": False, "manual_url": "https://store.steampowered.com/app/730/CounterStrike_2/"},
        ]
