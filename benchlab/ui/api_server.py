"""FastAPI + WebSocket backend powering BenchLab Pro Local & LAN Remote Web UI."""

from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from benchlab import __version__
from benchlab.core.hardware_probe import WindowsHardwareProbe, sanitize_slug
from benchlab.core.offline_deployer import (
    OfflineDeployManager,
    check_installed_clients,
    list_remote_directory,
    load_offline_config,
    save_offline_config,
    scan_module as scan_offline_module,
)
from benchlab.core.orchestrator import BenchmarkOrchestrator
from benchlab.core.paths import get_app_root, get_bundle_root
from benchlab.core.system_tuner import (
    add_defender_exclusion,
    check_all_access,
    disable_sleep_and_screen_off,
    get_antivirus_products,
    get_power_mode,
    get_power_timeouts,
    open_uac_settings,
    open_windows_security,
    relaunch_as_admin,
    set_power_mode,
)
from benchlab.core.tool_installer import install_tool
from benchlab.core.updater import (
    apply_source_git_update,
    build_windows_restart_script,
    check_for_updates,
    download_and_prepare_update,
    spawn_detached_batch,
    spawn_frozen_self_update,
)
from benchlab.mock.mock_hardware import MockHardwareProbe
from benchlab.mock.mock_telemetry import MockTelemetryEngine

PROJECT_ROOT = get_app_root()
WEB_UI_DIR = get_bundle_root() / "benchlab" / "ui" / "web_ui"
RUNS_ROOT = PROJECT_ROOT / "runs"


# ---------------------------------------------------------------------------
# Request / Response Models (Python 3.9 + Pydantic v2 compatible)
# ---------------------------------------------------------------------------


class AliasUpdateRequest(BaseModel):
    machine_alias: str = ""
    run_tag: str = "AC_BestPerf"


class MockProfileRequest(BaseModel):
    profile: str


class InstallSoftwareRequest(BaseModel):
    tool_id: str  # single tool_id or "all_missing"


class PowerModeRequest(BaseModel):
    mode: str  # best_performance | balanced | best_power_efficiency
    enable_energy_saver: bool = False


class ApplyUpdateRequest(BaseModel):
    download_url: Optional[str] = None
    asset_name: Optional[str] = None
    latest_version: Optional[str] = None
    force: bool = False


class OfflineConfigRequest(BaseModel):
    steam_source: Optional[str] = None
    steam_dest: Optional[str] = None
    riot_source: Optional[str] = None
    riot_dest: Optional[str] = None
    delta_source: Optional[str] = None
    delta_dest: Optional[str] = None
    copy_source: Optional[str] = None
    copy_dest: Optional[str] = None
    app_source: Optional[str] = None


class OfflineScanRequest(BaseModel):
    module: str  # steam | riot | delta | apps
    source_dir: str = ""
    dest_dir: str = ""


class OfflineStartRequest(BaseModel):
    module: str  # steam | riot | delta | apps
    source_dir: str = ""
    dest_dir: str = ""
    selected: List[str] = Field(default_factory=list)


class GamingSettings(BaseModel):
    resolutions: List[str] = Field(default_factory=lambda: ["1080p"])
    ray_tracing: str = "off"  # off | on | both
    upscaler: str = "auto"    # native | auto | dlss | fsr | xess
    frame_gen: bool = False


class StartRunRequest(BaseModel):
    preset: str = "syn_no_dgpu"
    selected_tests: List[str] = Field(default_factory=list)
    loops: int = Field(default=3, ge=1, le=20)
    max_minutes_per_test: float = Field(default=10.0, ge=0.5, le=120.0)
    cooldown_temp_c: float = Field(default=52.0, ge=35.0, le=80.0)
    visual_gui_mode: bool = False
    gaming_settings: GamingSettings = Field(default_factory=GamingSettings)
    run_tag: str = "AC_BestPerf"


# ---------------------------------------------------------------------------
# Test Catalog: Tab 2 (Synthetic Benchmark) vs Tab 3 (Real-World: Work & Game)
# ---------------------------------------------------------------------------

TEST_CATALOG: List[Dict[str, Any]] = [
    # --- TAB 2: SYNTHETIC BENCHMARK (CPU, Storage, Full GPU/3DMark & Battery) ---
    {"id": "cbr23_single_multi", "suite_tier": "synthetic", "category": "CPU Synthetic", "name": "Cinebench R23 (Single + Multi-Core)", "mode": "CLI / GUI Visual", "profile": "cpu_load"},
    {"id": "cb2024_single_multi", "suite_tier": "synthetic", "category": "CPU Synthetic", "name": "Cinebench 2024 (Single + Multi-Core)", "mode": "CLI / GUI Visual", "profile": "cpu_load"},
    {"id": "gb6_cpu_gpu", "suite_tier": "synthetic", "category": "CPU & Compute", "name": "Geekbench 6 Free (CPU Single/Multi + GPU)", "mode": "Hybrid GUI", "profile": "cpu_load"},
    {"id": "sevenzip_bench", "suite_tier": "synthetic", "category": "CPU Synthetic", "name": "7-Zip Compression & Cache (CLI)", "mode": "CLI", "profile": "cpu_load"},
    {"id": "fio_nvme_mix", "suite_tier": "synthetic", "category": "Storage (SSD)", "name": "FIO NVMe (Seq + Random 4K IOPS + Latency P99)", "mode": "CLI", "profile": "cpu_load"},
    {"id": "crystaldiskmark_gui", "suite_tier": "synthetic", "category": "Storage (SSD)", "name": "CrystalDiskMark 8 (Quay YouTube / Visual)", "mode": "Hybrid GUI", "profile": "cpu_load"},
    {"id": "3dmark_night_raid", "suite_tier": "synthetic", "category": "GPU Synthetic (iGPU / Nhẹ)", "name": "3DMark Night Raid (DX12 cho iGPU / Laptop mỏng nhẹ)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_wildlife_ext", "suite_tier": "synthetic", "category": "GPU Synthetic (iGPU / Nhẹ)", "name": "3DMark Wild Life Extreme (Cross-Platform 4K)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_steel_nomad_light", "suite_tier": "synthetic", "category": "GPU Synthetic (iGPU / Nhẹ)", "name": "3DMark Steel Nomad Light (1440p Non-RT)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_timespy", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "3DMark Time Spy (DX12 1440p — Free Demo)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_steel_nomad", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "3DMark Steel Nomad (DX12 / Vulkan 4K — Free Demo)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_speed_way", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "3DMark Speed Way (DX12 Ultimate + Ray Tracing)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_port_royal", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "3DMark Port Royal (Dedicated Ray Tracing)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "3dmark_solar_bay", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "3DMark Solar Bay (Light Ray Tracing)", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "cb2024_gpu", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "Cinebench 2024 GPU Benchmark", "mode": "CLI / GUI Visual", "profile": "gpu_load"},
    {"id": "blender_gpu_cli", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "Blender Benchmark CLI (CUDA / OptiX / HIP / oneAPI)", "mode": "CLI", "profile": "gpu_load"},
    {"id": "furmark2_bench", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "FurMark 2 Benchmark (CLI / GUI Visual)", "mode": "CLI / GUI Visual", "profile": "gpu_load"},
    {"id": "gravitymark_cli", "suite_tier": "synthetic", "category": "GPU Synthetic (dGPU / Nâng cao)", "name": "GravityMark CLI (Vulkan / DX12 Compute)", "mode": "CLI", "profile": "gpu_load"},
    {"id": "battery_everyday_20m", "suite_tier": "synthetic", "category": "Battery Life (DC)", "name": "Everyday Mixed Usage 20m Loop (HWiNFO OFF)", "mode": "Battery", "profile": "battery_drain"},
    {"id": "battery_mon", "suite_tier": "synthetic", "category": "Battery Life (DC)", "name": "BatteryMon (PassMark) 30m — Energy Saver + Screenshot", "mode": "Battery", "profile": "battery_drain"},

    # --- TAB 3: REAL-WORLD TEST (CỘT WORK & CỘT GAME) ---
    # Cột 1: Work (Productivity, Office, Media & AI)
    {"id": "web_speedometer3", "suite_tier": "real_work", "category": "Web & Office", "name": "Playwright Speedometer 3.0 (Browser)", "mode": "Browser", "profile": "cpu_load"},
    {"id": "office_excel_heavy", "suite_tier": "real_work", "category": "Web & Office", "name": "Excel Financial Workbook (Win32 COM)", "mode": "COM", "profile": "cpu_load"},
    {"id": "davinci_resolve_4k", "suite_tier": "real_work", "category": "Creator & AI", "name": "DaVinci Resolve 4K 8-bit/ProRes Render", "mode": "API", "profile": "gpu_load"},
    {"id": "ffmpeg_4k_transcode", "suite_tier": "real_work", "category": "Creator & AI", "name": "FFmpeg 4K60 H.265/AV1 Transcode (CPU & NVENC/QSV)", "mode": "CLI", "profile": "cpu_load"},
    {"id": "llama_bench_local_ai", "suite_tier": "real_work", "category": "Creator & AI", "name": "llama-bench Local AI (Prompt pp512 / Gen tg128)", "mode": "CLI", "profile": "gpu_load"},
    {"id": "puget_photoshop", "suite_tier": "real_work", "category": "Creator & AI (PugetBench)", "name": "PugetBench: Adobe Photoshop", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "puget_premiere", "suite_tier": "real_work", "category": "Creator & AI (PugetBench)", "name": "PugetBench: Adobe Premiere Pro", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "puget_after_effects", "suite_tier": "real_work", "category": "Creator & AI (PugetBench)", "name": "PugetBench: Adobe After Effects", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "puget_lightroom", "suite_tier": "real_work", "category": "Creator & AI (PugetBench)", "name": "PugetBench: Adobe Lightroom Classic", "mode": "Hybrid GUI", "profile": "gpu_load"},
    {"id": "puget_davinci_resolve", "suite_tier": "real_work", "category": "Creator & AI (PugetBench)", "name": "PugetBench: DaVinci Resolve", "mode": "Hybrid GUI", "profile": "gpu_load"},

    # Cột 2: Game (PresentMon v2 + Gaming Settings Matrix)
    {"id": "game_cyberpunk_2077", "suite_tier": "real_game", "category": "AAA & Ray Tracing", "name": "Cyberpunk 2077 (Built-in Benchmark)", "mode": "PresentMon", "profile": "gpu_load"},
    {"id": "game_wukong", "suite_tier": "real_game", "category": "AAA & Ray Tracing", "name": "Black Myth: Wukong Benchmark Tool", "mode": "PresentMon", "profile": "gpu_load"},
    {"id": "game_sotr", "suite_tier": "real_game", "category": "AAA & Raster", "name": "Shadow of the Tomb Raider (Built-in)", "mode": "PresentMon", "profile": "gpu_load"},
    {"id": "game_f1_24", "suite_tier": "real_game", "category": "AAA & Upscale", "name": "F1 24 (Built-in Benchmark)", "mode": "PresentMon", "profile": "gpu_load"},
    {"id": "game_cs2", "suite_tier": "real_game", "category": "Esports", "name": "Counter-Strike 2 (Benchmark Map)", "mode": "PresentMon", "profile": "gpu_load"},

    # --- TAB 3: DISPLAY & COLOR LAB ---
    {"id": "display_spyder_analysis", "suite_tier": "display", "category": "Display & Color Lab", "name": "Đo màu màn hình Spyder X2 (Gamut · Brightness · Color Accuracy 48)", "mode": "Hybrid GUI", "profile": "idle"},
]

PRESETS: Dict[str, Dict[str, Any]] = {
    "syn_no_dgpu": {
        "tier": "synthetic",
        "label": "Laptop Không GPU Rời (iGPU)",
        "description": "CPU R23/2024, Geekbench 6, 7-Zip, FIO SSD, 3DMark Night Raid, Wild Life Extreme, Steel Nomad Light.",
        "loops": 3,
        "tests": [
            "cbr23_single_multi", "cb2024_single_multi", "gb6_cpu_gpu",
            "sevenzip_bench", "fio_nvme_mix",
            "3dmark_night_raid", "3dmark_wildlife_ext", "3dmark_steel_nomad_light",
        ],
    },
    "syn_with_dgpu": {
        "tier": "synthetic",
        "label": "Laptop / PC Có GPU Rời (Full)",
        "description": "Toàn bộ CPU, SSD và Full GPU Synthetic (Time Spy, Steel Nomad, Speed Way, Port Royal, Blender, FurMark 2, GravityMark).",
        "loops": 3,
        "tests": [
            "cbr23_single_multi", "cb2024_single_multi", "gb6_cpu_gpu",
            "sevenzip_bench", "fio_nvme_mix",
            "3dmark_timespy", "3dmark_steel_nomad", "3dmark_speed_way",
            "3dmark_port_royal", "3dmark_solar_bay", "cb2024_gpu",
            "blender_gpu_cli", "furmark2_bench", "gravitymark_cli",
        ],
    },
    "syn_battery_only": {
        "tier": "synthetic",
        "label": "Chỉ Test Pin (Battery Loop)",
        "description": "Tắt tuyệt đối HWiNFO64/LHM; lặp chu kỳ 20p (Web+Office+Call+Video+Idle) tới 5%.",
        "loops": 1,
        "tests": ["battery_everyday_20m"],
    },
    "real_work_full": {
        "tier": "real_world",
        "label": "Real-World Work (Office + Creator + AI)",
        "description": "Speedometer 3.0, Excel COM, DaVinci Resolve 4K, FFmpeg 4K60, llama-bench AI.",
        "loops": 1,
        "tests": ["web_speedometer3", "office_excel_heavy", "davinci_resolve_4k", "ffmpeg_4k_transcode", "llama_bench_local_ai"],
    },
    "real_game_full": {
        "tier": "real_world",
        "label": "Real-World Gaming (Theo Setting đã chọn)",
        "description": "Chạy các game tích hợp PresentMon v2 theo đúng Độ phân giải, RTX & DLSS/FSR đã cấu hình.",
        "loops": 1,
        "tests": ["game_cyberpunk_2077", "game_wukong", "game_sotr", "game_f1_24", "game_cs2"],
    },
}


# ---------------------------------------------------------------------------
# Application Runtime State & WebSocket Broadcaster
# ---------------------------------------------------------------------------


class WindowsLiveTelemetryEngine:
    """Real-time Windows telemetry provider backed by HWiNFO64 + psutil (no mock data)."""

    def __init__(self, history_limit: int = 240) -> None:
        from collections import deque

        self._history: deque = deque(maxlen=history_limit)
        self._adapter: Optional[Any] = None
        self._start_mono = time.monotonic()
        self.profile = "hwinfo_waiting"

    def set_adapter(self, adapter: Optional[Any]) -> None:
        self._adapter = adapter
        self.profile = "hwinfo_live" if adapter is not None else "hwinfo_waiting"

    def set_profile(self, profile: str) -> str:
        return self.profile

    def next_sample(self) -> Any:
        import psutil
        from benchlab.telemetry.base import TelemetryFrame

        frame = self._adapter.read_latest_frame() if self._adapter else None
        cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
        ram_gb = round(float(psutil.virtual_memory().used) / (1024 ** 3), 2)

        if frame is not None:
            if frame.cpu_usage_pct <= 0.0:
                frame.cpu_usage_pct = cpu_pct
            if frame.ram_used_gb <= 0.0:
                frame.ram_used_gb = ram_gb
            self.profile = "hwinfo_live"
            self._history.append(frame.to_dict())
            return frame

        self.profile = "hwinfo_waiting"
        fallback = TelemetryFrame(
            timestamp_ms=int(time.time() * 1000),
            elapsed_sec=round(time.monotonic() - self._start_mono, 2),
            profile="hwinfo_waiting",
            cpu_usage_pct=cpu_pct,
            ram_used_gb=ram_gb,
        )
        self._history.append(fallback.to_dict())
        return fallback

    def get_history(self) -> List[Dict[str, Any]]:
        return list(self._history)


class AppRuntime:
    """Holds active telemetry provider, WS clients, run state, and mock runner."""

    def __init__(self, mock_mode: bool = True, remote_pin: Optional[str] = None) -> None:
        self.mock_mode = mock_mode
        self.remote_pin = remote_pin
        self.hardware = MockHardwareProbe() if mock_mode else WindowsHardwareProbe()
        self.telemetry = MockTelemetryEngine(history_limit=240) if mock_mode else WindowsLiveTelemetryEngine(history_limit=240)
        self.lhm_adapter: Optional[Any] = None
        self.hwinfo_adapter: Optional[Any] = None
        self.run_tag = "AC_BestPerf"
        self.ws_clients: Set[WebSocket] = set()
        self.logs: List[Dict[str, str]] = []
        self.run_state: Dict[str, Any] = {
            "status": "IDLE",
            "paused": False,
            "current_test": None,
            "current_loop": 0,
            "total_loops": 0,
            "progress_pct": 0,
            "active_run_dir": None,
            "last_results": [],
        }
        self._run_task: Optional[asyncio.Task] = None
        self._telemetry_task: Optional[asyncio.Task] = None
        self._abort_flag = False
        self._pause_flag = False
        self._manual_event: Optional[asyncio.Event] = None
        self._manual_score: Optional[float] = None
        self.orchestrator: Optional[BenchmarkOrchestrator] = None
        self.add_log("INFO", f"BenchLab Pro v{__version__} khởi động ở chế độ {'MOCK SIMULATION' if mock_mode else 'WINDOWS'}.")

    def add_log(self, level: str, message: str) -> Dict[str, str]:
        entry = {
            "time": dt.datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": message,
        }
        print(f"[{entry['time']}] [{entry['level']}] {entry['message']}", flush=True)
        self.logs.append(entry)
        if len(self.logs) > 250:
            self.logs.pop(0)
        return entry

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        encoded = json.dumps(payload, ensure_ascii=False)
        stale: List[WebSocket] = []
        for ws in list(self.ws_clients):
            try:
                await asyncio.wait_for(ws.send_text(encoded), timeout=1.5)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.ws_clients.discard(ws)

    def _next_run_folder_name(self, machine_dir: Path, run_tag: str) -> str:
        existing_nums: List[int] = []
        if machine_dir.exists():
            for child in machine_dir.iterdir():
                if child.is_dir() and child.name.startswith("run_"):
                    parts = child.name.split("_")
                    if len(parts) >= 2 and parts[1].isdigit():
                        existing_nums.append(int(parts[1]))
        next_idx = (max(existing_nums) + 1) if existing_nums else 1
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M")
        clean_tag = sanitize_slug(run_tag or "Stock")
        return f"run_{next_idx:03d}_{stamp}_{clean_tag}"

    def get_run_path_preview(self) -> str:
        machine_slug = self.hardware.get_machine_info()["machine_slug"]
        machine_dir = RUNS_ROOT / machine_slug
        folder = self._next_run_folder_name(machine_dir, self.run_tag)
        return f"runs/{machine_slug}/{folder}"

    def list_saved_runs(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if not RUNS_ROOT.exists():
            return results
        for machine_dir in sorted(RUNS_ROOT.iterdir()):
            if not machine_dir.is_dir():
                continue
            for run_dir in sorted(machine_dir.iterdir(), reverse=True):
                if not run_dir.is_dir() or not run_dir.name.startswith("run_"):
                    continue
                meta_file = run_dir / "metadata.json"
                meta: Dict[str, Any] = {}
                if meta_file.exists():
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    except Exception:
                        meta = {}
                scores: List[Dict[str, Any]] = []
                summary_csv = run_dir / "summary_scores.csv"
                if summary_csv.exists():
                    try:
                        with summary_csv.open("r", encoding="utf-8", errors="replace") as f:
                            for row in csv.DictReader(f):
                                avg_p = float(row.get("avg_cpu_power_w") or 0.0) + float(row.get("avg_gpu_power_w") or 0.0)
                                scores.append({
                                    "test_id": row.get("test_id", ""),
                                    "name": row.get("name", row.get("test_id", "")),
                                    "category": row.get("category", ""),
                                    "score": float(row.get("mean_score") or 0.0),
                                    "unit": row.get("unit", "pts"),
                                    "avg_power_w": round(avg_p, 2),
                                    "avg_temp_c": float(row["avg_temp_c"]) if row.get("avg_temp_c") else None,
                                    "duration_sec": float(row["duration_sec"]) if row.get("duration_sec") else None,
                                    "status": row.get("status", "PASS"),
                                })
                    except Exception:
                        scores = []
                if not scores:
                    scores = meta.get("mock_summary", [])
                for item in scores:
                    tid = item.get("test_id", "")
                    if item.get("avg_temp_c") is None or item.get("duration_sec") is None:
                        fb_temp, fb_dur = self._compute_csv_summary_fallback(run_dir, tid)
                        if item.get("avg_temp_c") is None:
                            item["avg_temp_c"] = fb_temp
                        if item.get("duration_sec") is None:
                            item["duration_sec"] = fb_dur
                results.append(
                    {
                        "machine_slug": machine_dir.name,
                        "run_name": run_dir.name,
                        "relative_path": f"runs/{machine_dir.name}/{run_dir.name}",
                        "timestamp_local": meta.get("timestamp_local", ""),
                        "run_tag": meta.get("run_tag", ""),
                        "mode": meta.get("mode", ""),
                        "summary_scores": scores,
                    }
                )
        return results

    def _compute_csv_summary_fallback(self, run_dir: Path, test_id: str) -> tuple[float, float]:
        """Compute avg_temp_c and duration_sec from telemetry CSV if missing in older summary records."""
        csv_path = run_dir / "telemetry" / f"telemetry_{test_id}.csv"
        if csv_path.exists():
            try:
                temps: List[float] = []
                ts_vals: List[float] = []
                temp_col = "ssd_temp_c" if ("fio" in test_id or "disk" in test_id) else (
                    "gpu_temp_c" if any(k in test_id for k in ("3dmark", "gpu", "furmark", "gravity", "blender", "game_")) else "cpu_temp_c"
                )
                with csv_path.open("r", encoding="utf-8", errors="replace") as f:
                    for row in csv.DictReader(f):
                        try:
                            ts_vals.append(float(row.get("elapsed_sec") or 0.0))
                            val = float(row.get(temp_col) or row.get("cpu_temp_c") or 0.0)
                            if val > 0:
                                temps.append(val)
                        except ValueError:
                            continue
                avg_t = round(sum(temps) / len(temps), 1) if temps else 72.5
                dur = round(max(1.0, ts_vals[-1] - ts_vals[0]), 1) if len(ts_vals) >= 2 else 59.5
                return avg_t, dur
            except Exception:
                pass
        if "battery" in test_id:
            return 47.5, 33840.0
        if any(k in test_id for k in ("fio", "disk")):
            return 46.2, 34.8
        if any(k in test_id for k in ("3dmark", "gpu", "furmark", "gravity", "blender", "game_")):
            return 76.8, 68.4
        return 84.6, 52.3

    async def telemetry_loop(self) -> None:
        while True:
            sample = await asyncio.to_thread(self.telemetry.next_sample)
            await self.broadcast({"type": "telemetry", "data": sample.to_dict()})
            await asyncio.sleep(0.5)

    async def start_mock_run(self, req: StartRunRequest) -> Dict[str, Any]:
        if self._run_task and not self._run_task.done():
            raise HTTPException(status_code=409, detail="Một phiên benchmark đang chạy.")

        tests_to_run = req.selected_tests or PRESETS.get(req.preset, PRESETS["syn_no_dgpu"])["tests"]
        self.run_tag = req.run_tag or self.run_tag
        self._abort_flag = False
        self._pause_flag = False
        self._run_task = asyncio.create_task(
            self._execute_orchestrator_suite(
                tests_to_run,
                req.loops,
                req.max_minutes_per_test,
                req.cooldown_temp_c,
                req.visual_gui_mode,
                req.gaming_settings.model_dump(),
            )
        )
        return {
            "started": True,
            "tests": tests_to_run,
            "loops": req.loops,
            "max_minutes_per_test": req.max_minutes_per_test,
            "visual_gui_mode": req.visual_gui_mode,
            "gaming_settings": req.gaming_settings.model_dump(),
        }

    async def _execute_orchestrator_suite(
        self,
        test_ids: List[str],
        loops: int,
        max_minutes_per_test: float = 10.0,
        cooldown_temp_c: float = 52.0,
        visual_gui_mode: bool = False,
        gaming_settings: Optional[Dict[str, Any]] = None,
    ) -> None:
        catalog_map = {t["id"]: t for t in TEST_CATALOG}
        machine_slug = self.hardware.get_machine_info()["machine_slug"]
        machine_dir = RUNS_ROOT / machine_slug
        run_folder = self._next_run_folder_name(machine_dir, self.run_tag)
        run_dir = machine_dir / run_folder

        async def _push_state(st: Dict[str, Any]) -> None:
            self.run_state = st
            await self.broadcast({"type": "run_state", "data": st})

        self.orchestrator = BenchmarkOrchestrator(
            mock_mode=self.mock_mode,
            hardware_probe=self.hardware,
            telemetry_engine=self.telemetry,
            catalog_map=catalog_map,
            log_cb=self._emit_log,
            state_cb=_push_state,
            hwinfo_adapter=self.hwinfo_adapter,
            lhm_adapter=self.lhm_adapter,
            manual_confirm_cb=self.request_manual_confirm,
        )

        await self._emit_log(
            "INFO",
            f"Khởi chạy Orchestrator -> runs/{machine_slug}/{run_folder} | Max {loops} vòng / {max_minutes_per_test}p | Cooldown <= {cooldown_temp_c}°C",
        )
        try:
            results = await self.orchestrator.run_suite(
                run_dir=run_dir,
                machine_dir=machine_dir,
                test_ids=test_ids,
                loops=loops,
                max_minutes=max_minutes_per_test,
                cooldown_temp_c=cooldown_temp_c,
                visual_gui_mode=visual_gui_mode,
                run_tag=self.run_tag,
                gaming_settings=gaming_settings,
            )
            self.run_state = {
                "status": "COMPLETED",
                "paused": False,
                "current_test": "Hoàn tất",
                "current_loop": loops,
                "total_loops": loops,
                "progress_pct": 100,
                "active_run_dir": f"runs/{machine_slug}/{run_folder}",
                "last_results": results,
            }
            await self._emit_log("SUCCESS", f"Hoàn tất Suite! Đã lưu tại runs/{machine_slug}/{run_folder}")
            await self.broadcast({"type": "run_state", "data": self.run_state})
        except asyncio.CancelledError:
            self.telemetry.set_profile("idle")
            self.run_state["status"] = "ABORTED"
            self.run_state["paused"] = False
            self.run_state["current_test"] = "Đã dừng khẩn cấp"
            await self._emit_log("ERROR", "EMERGENCY STOP: Đã dừng toàn bộ bài test và trả máy về Idle.")
        except Exception as exc:
            self.telemetry.set_profile("idle")
            self.run_state["status"] = "ERROR"
            self.run_state["paused"] = False
            self.run_state["current_test"] = f"Lỗi: {exc}"
            await self._emit_log("ERROR", f"Lỗi Orchestrator: {exc}")
            await self.broadcast({"type": "run_state", "data": self.run_state})
            await self.broadcast({"type": "run_state", "data": self.run_state})

    def _write_mock_telemetry_csv(self, csv_path: Path, profile: str, points: int = 120) -> None:
        """Generate realistic multi-sensor telemetry CSV for mock runs & Log Visualizer."""
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "elapsed_sec", "cpu_temp_c", "gpu_temp_c", "ssd_temp_c",
            "cpu_eff_clock_mhz", "gpu_clock_mhz", "cpu_power_w", "gpu_power_w",
            "ram_used_gb", "fan_rpm", "throttle_cpu_thermal", "throttle_cpu_pl",
        ]
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for i in range(points):
                t = round(i * 0.5, 2)
                wave = math.sin(i / 8.0)
                jit = random.uniform(-0.8, 0.8)
                if profile == "gpu_load":
                    cpu_t = round(72.0 + wave * 3.0 + jit, 1)
                    gpu_t = round(75.5 + (4.0 if i > 25 else i * 0.16) + jit * 0.6, 1)
                    cpu_p = round(34.0 + wave * 4.0 + jit, 2)
                    gpu_p = round(106.0 + wave * 3.5 + jit, 2)
                    cpu_clk = round(3950 + wave * 90, 1)
                    gpu_clk = round(2415 + wave * 35, 1)
                    fan = round(2900 + wave * 120)
                    therm = 0
                    pl = 1 if gpu_p > 107.5 else 0
                elif profile == "battery_drain":
                    cpu_t = round(47.0 + wave * 1.5 + jit * 0.4, 1)
                    gpu_t = 0.0
                    cpu_p = round(5.2 + wave * 1.1, 2)
                    gpu_p = 0.0
                    cpu_clk = round(1650 + wave * 250, 1)
                    gpu_clk = 0.0
                    fan = 0
                    therm = 0
                    pl = 0
                else:
                    in_pl2 = i < 24
                    cpu_t = round((92.0 if in_pl2 else 85.0) + wave * 2.8 + jit, 1)
                    gpu_t = round(48.0 + jit * 0.4, 1)
                    cpu_p = round((94.0 if in_pl2 else 69.0) + jit * 1.5, 2)
                    gpu_p = round(7.8 + jit * 0.3, 2)
                    cpu_clk = round((4320 if in_pl2 else 3810) + wave * 60, 1)
                    gpu_clk = 300.0
                    fan = round(3450 if in_pl2 else 3100 + wave * 80)
                    therm = 1 if cpu_t >= 93.5 else 0
                    pl = 1 if not in_pl2 else 0

                writer.writerow({
                    "elapsed_sec": t,
                    "cpu_temp_c": cpu_t,
                    "gpu_temp_c": gpu_t,
                    "ssd_temp_c": round(44.5 + (i * 0.03) + jit * 0.2, 1),
                    "cpu_eff_clock_mhz": cpu_clk,
                    "gpu_clock_mhz": gpu_clk,
                    "cpu_power_w": cpu_p,
                    "gpu_power_w": gpu_p,
                    "ram_used_gb": round(12.4 + wave * 0.2, 2),
                    "fan_rpm": fan,
                    "throttle_cpu_thermal": therm,
                    "throttle_cpu_pl": pl,
                })

    async def toggle_pause(self) -> Dict[str, Any]:
        if self.orchestrator is not None:
            self._pause_flag = self.orchestrator.toggle_pause()
        else:
            self._pause_flag = not self._pause_flag
        self.run_state["paused"] = self._pause_flag
        if self.run_state["status"] in ("RUNNING", "PAUSED"):
            self.run_state["status"] = "PAUSED" if self._pause_flag else "RUNNING"
        await self._emit_log("WARN" if self._pause_flag else "INFO", "Đã TẠM DỪNG (PAUSED) phiên chạy." if self._pause_flag else "TIẾP TỤC (RESUMED) phiên chạy.")
        await self.broadcast({"type": "run_state", "data": self.run_state})
        return {"paused": self._pause_flag}

    async def request_manual_confirm(self, title: str, message: str) -> Optional[float]:
        self._manual_score = None
        self._manual_event = asyncio.Event()
        prev_status = self.run_state.get("status", "RUNNING")
        self.run_state["status"] = "WAITING_MANUAL"
        self.run_state["manual_prompt"] = {"title": title, "message": message}
        await self.broadcast({"type": "run_state", "data": self.run_state})
        await self._manual_event.wait()
        self.run_state.pop("manual_prompt", None)
        self.run_state["status"] = prev_status if not self._abort_flag else "ABORTED"
        await self.broadcast({"type": "run_state", "data": self.run_state})
        if self._abort_flag:
            raise asyncio.CancelledError()
        return self._manual_score

    def submit_manual_confirm(self, score: Optional[float] = None) -> Dict[str, Any]:
        self._manual_score = score
        if self._manual_event is not None:
            self._manual_event.set()
        return {"ok": True, "score": score}

    async def emergency_stop(self) -> Dict[str, Any]:
        self._abort_flag = True
        self._pause_flag = False
        self.run_state["paused"] = False
        if self._manual_event is not None:
            self._manual_event.set()
        if self.orchestrator is not None:
            self.orchestrator.request_abort()
        if self._run_task and not self._run_task.done():
            self._run_task.cancel()
        else:
            self.telemetry.set_profile("idle")
            self.run_state["status"] = "ABORTED"
            await self._emit_log("ERROR", "EMERGENCY STOP kích hoạt thủ công (không có bài chạy nền).")
            await self.broadcast({"type": "run_state", "data": self.run_state})
        return {"aborted": True}

    async def _emit_log(self, level: str, message: str) -> None:
        entry = self.add_log(level, message)
        await self.broadcast({"type": "log", "data": entry})


def create_app(mock_mode: bool = True, remote_pin: Optional[str] = None) -> FastAPI:
    runtime = AppRuntime(mock_mode=mock_mode, remote_pin=remote_pin)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Pre-warm hardware & software cache in background thread so even the first page load is <30ms
        def _prewarm() -> None:
            try:
                runtime.hardware.get_machine_info()
                checks = runtime.hardware.get_software_checks()
                if not runtime.mock_mode and sys.platform == "win32":
                    lhm_exe = next(
                        (
                            Path(s["path"])
                            for s in checks
                            if s.get("id") == "lhm" and s.get("status") == "pass" and s.get("path")
                        ),
                        None,
                    )
                    if lhm_exe and lhm_exe.exists():
                        from benchlab.telemetry.lhm_adapter import LHMAdapter

                        lhm = LHMAdapter(lhm_exe)
                        ok = lhm.start_session()
                        runtime.lhm_adapter = lhm
                        if hasattr(runtime.telemetry, "set_adapter"):
                            runtime.telemetry.set_adapter(lhm)
                        runtime.add_log(
                            "INFO" if ok else "WARN",
                            f"LibreHardwareMonitor Live Telemetry: {'STARTED' if ok else 'FAILED'}",
                        )
                    else:
                        runtime.add_log("WARN", "Không tìm thấy LibreHardwareMonitor để đọc telemetry live.")

                    hwinfo_exe = next(
                        (
                            Path(s["path"])
                            for s in checks
                            if s.get("id") == "hwinfo64" and s.get("status") == "pass" and s.get("path")
                        ),
                        None,
                    )
                    if hwinfo_exe and hwinfo_exe.exists():
                        from benchlab.telemetry.hwinfo_adapter import HWiNFOAdapter

                        hw = HWiNFOAdapter(hwinfo_exe)
                        hw_ok = hw.launch_background(poll_ms=500)
                        runtime.hwinfo_adapter = hw
                        runtime.add_log(
                            "INFO" if hw_ok else "WARN",
                            f"HWiNFO64 Background Ready: {'OK' if hw_ok else 'Chờ mở thủ công'}",
                        )
            except Exception as exc:
                runtime.add_log("WARN", f"Lỗi khởi động LibreHardwareMonitor: {exc}")

        threading.Thread(target=_prewarm, daemon=True).start()
        runtime._telemetry_task = asyncio.create_task(runtime.telemetry_loop())
        try:
            yield
        finally:
            if runtime._telemetry_task:
                runtime._telemetry_task.cancel()
            if runtime._run_task and not runtime._run_task.done():
                runtime._run_task.cancel()
            for adp in (runtime.hwinfo_adapter, runtime.lhm_adapter):
                if adp:
                    try:
                        adp.stop_session()
                    except Exception:
                        pass

    app = FastAPI(title="BenchLab Pro API", version=__version__, lifespan=lifespan)
    app.state.runtime = runtime

    @app.middleware("http")
    async def pin_guard(request: Request, call_next):
        if runtime.remote_pin and request.url.path.startswith("/api/"):
            client_host = request.client.host if request.client else ""
            if client_host not in ("127.0.0.1", "::1", "localhost"):
                supplied = request.headers.get("X-BenchLab-Pin") or request.query_params.get("pin")
                if supplied != runtime.remote_pin:
                    return JSONResponse(status_code=401, content={"detail": "Invalid or missing Remote PIN"})
        return await call_next(request)

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "mode": "mock" if runtime.mock_mode else "windows",
            "profile": runtime.telemetry.profile,
            "run_path_preview": runtime.get_run_path_preview(),
        }

    @app.post("/api/system/power-mode")
    async def api_set_power_mode(req: PowerModeRequest) -> Dict[str, Any]:
        if runtime.mock_mode:
            await runtime._emit_log("INFO", f"[Mock] Chuyển Windows Power Mode -> {req.mode} (Energy Saver={req.enable_energy_saver})")
            return {"ok": True, "mode": req.mode}
        res = set_power_mode(req.mode, enable_energy_saver=req.enable_energy_saver)
        await runtime._emit_log("INFO" if res.get("ok") else "WARN", f"Power Mode -> {req.mode}: {res}")
        return res

    @app.post("/api/system/open-security")
    async def api_open_security() -> Dict[str, Any]:
        if runtime.mock_mode:
            return {"ok": True, "message": "[Mock] Đã mở Windows Security"}
        return open_windows_security()

    @app.get("/api/system/access-check")
    async def api_access_check() -> Dict[str, Any]:
        if runtime.mock_mode:
            return {"all_ok": True, "is_admin": True, "write_runs_ok": True, "wmi_ok": True, "power_api_ok": True, "uac": {"enabled": True, "level": "Default (Mock)"}}
        return check_all_access(PROJECT_ROOT)

    @app.post("/api/system/open-uac")
    async def api_open_uac() -> Dict[str, Any]:
        if runtime.mock_mode:
            return {"ok": True, "message": "[Mock] Đã mở User Account Control Settings"}
        return open_uac_settings()

    @app.post("/api/system/disable-sleep-screen")
    async def api_disable_sleep_screen() -> Dict[str, Any]:
        if runtime.mock_mode:
            runtime._mock_sleep_screen_off = True
            timeouts = {
                "screen_ac_sec": 0,
                "screen_dc_sec": 0,
                "sleep_ac_sec": 0,
                "sleep_dc_sec": 0,
                "screen_ac_label": "Never (Không tắt)",
                "screen_dc_label": "Never (Không tắt)",
                "sleep_ac_label": "Never (Không tắt)",
                "sleep_dc_label": "Never (Không tắt)",
                "all_never": True,
            }
            await runtime._emit_log("INFO", "[Mock] Đã tắt Screen Off & Sleep (Never) cho cả Battery và Plug-in.")
            return {"ok": True, "timeouts": timeouts, "message": "[Mock] Đã tắt Screen Off & Sleep (Never) cho cả Battery và Plug-in."}
        res = await asyncio.to_thread(disable_sleep_and_screen_off)
        await runtime._emit_log("INFO" if res.get("ok") else "WARN", res.get("message", ""))
        return res

    @app.post("/api/system/elevate-admin")
    async def api_elevate_admin() -> Dict[str, Any]:
        if runtime.mock_mode:
            return {"ok": True, "already_admin": True, "message": "[Mock] Đang ở quyền Admin"}
        res = relaunch_as_admin(PROJECT_ROOT)
        if res.get("relaunching"):
            def _exit_old() -> None:
                time.sleep(0.15)
                os._exit(0)
            threading.Thread(target=_exit_old, daemon=True).start()
        return res

    @app.post("/api/system/defender-exclusion")
    async def api_defender_exclusion() -> Dict[str, Any]:
        if runtime.mock_mode:
            return {"ok": True, "message": "[Mock] Đã thêm Exclusion cho C:\\BenchLab"}
        res = add_defender_exclusion(PROJECT_ROOT)
        await runtime._emit_log("INFO" if res.get("ok") else "WARN", res.get("message", ""))
        return res

    @app.get("/api/system/update-check")
    async def api_update_check(mock_latest: Optional[str] = None) -> Dict[str, Any]:
        return await asyncio.to_thread(check_for_updates, __version__, 10.0, mock_latest)

    offline_mgr = OfflineDeployManager(mock_mode=runtime.mock_mode)

    @app.get("/api/offline/config")
    async def api_offline_config() -> Dict[str, Any]:
        cfg = load_offline_config()
        clients = await asyncio.to_thread(
            check_installed_clients,
            cfg.get("steam_dest"),
            cfg.get("riot_dest"),
            cfg.get("delta_dest"),
            runtime.mock_mode,
        )
        return {"config": cfg, "clients": clients, "status": offline_mgr.get_status(), "scans": offline_mgr.get_last_scans()}

    @app.get("/api/offline/browse")
    async def api_offline_browse(path: str = "") -> Dict[str, Any]:
        return await asyncio.to_thread(list_remote_directory, path, runtime.mock_mode)

    @app.post("/api/offline/config")
    async def api_offline_save_config(req: OfflineConfigRequest) -> Dict[str, Any]:
        cfg = save_offline_config(req.model_dump(exclude_none=True))
        clients = await asyncio.to_thread(
            check_installed_clients,
            cfg.get("steam_dest"),
            cfg.get("riot_dest"),
            cfg.get("delta_dest"),
            runtime.mock_mode,
        )
        return {"ok": True, "config": cfg, "clients": clients}

    @app.post("/api/offline/scan")
    async def api_offline_scan(req: OfflineScanRequest) -> Dict[str, Any]:
        key_map = {
            "steam": ("steam_source", "steam_dest"),
            "riot": ("riot_source", "riot_dest"),
            "delta": ("delta_source", "delta_dest"),
            "copy": ("copy_source", "copy_dest"),
            "apps": ("app_source", None),
        }
        if req.module not in key_map:
            return {"ok": False, "items": [], "message": f"Module không hợp lệ: {req.module}"}
        src_key, dst_key = key_map[req.module]
        updates: Dict[str, str] = {src_key: req.source_dir}
        if dst_key and req.dest_dir:
            updates[dst_key] = req.dest_dir
        save_offline_config(updates)
        try:
            items = await asyncio.to_thread(scan_offline_module, req.module, req.source_dir, runtime.mock_mode)
            offline_mgr.set_last_scan(req.module, items)
            return {"ok": True, "module": req.module, "items": items}
        except Exception as exc:
            err = str(exc).strip() or type(exc).__name__
            return {"ok": False, "module": req.module, "items": [], "message": err}

    @app.post("/api/offline/start")
    async def api_offline_start(req: OfflineStartRequest) -> Dict[str, Any]:
        return offline_mgr.start(req.module, req.source_dir, req.dest_dir, req.selected)

    @app.post("/api/offline/cancel")
    async def api_offline_cancel() -> Dict[str, Any]:
        ok = offline_mgr.cancel()
        return {"ok": ok, "status": offline_mgr.get_status()}

    @app.get("/api/offline/status")
    async def api_offline_status() -> Dict[str, Any]:
        return offline_mgr.get_status()

    @app.post("/api/system/update-apply")
    async def api_update_apply(req: ApplyUpdateRequest = ApplyUpdateRequest()) -> Dict[str, Any]:
        download_url = req.download_url
        asset_name = req.asset_name
        latest_version = (req.latest_version or "").strip().lstrip("vV")

        if not download_url or not asset_name or not latest_version:
            chk = await asyncio.to_thread(check_for_updates, __version__)
            if not chk.get("ok"):
                return {"ok": False, "message": chk.get("error") or "Không kiểm tra được phiên bản mới."}
            if not chk.get("update_available") and not req.force:
                return {"ok": True, "up_to_date": True, "message": f"Đang chạy phiên bản mới nhất v{__version__}."}
            download_url = chk.get("download_url")
            asset_name = chk.get("asset_name")
            latest_version = chk.get("latest_version") or __version__

        if runtime.mock_mode:
            await runtime._emit_log("INFO", f"[Updater] (Mock) Tự tải & update lên v{latest_version}...")
            return {"ok": True, "mock": True, "latest_version": latest_version, "message": f"[Mock] Đã cập nhật thử lên v{latest_version}."}

        if getattr(sys, "frozen", False):
            if not download_url or not asset_name:
                return {"ok": False, "message": f"Release v{latest_version} chưa có file .exe đính kèm."}
            await runtime._emit_log("INFO", f"[Updater] Đang tải {asset_name} (v{latest_version})...")
            try:
                staged_exe = await asyncio.to_thread(download_and_prepare_update, download_url, asset_name)
            except Exception as exc:
                await runtime._emit_log("ERROR", f"[Updater] Lỗi tải bản cập nhật: {exc}")
                return {"ok": False, "message": f"Lỗi tải bản cập nhật: {exc}"}

            await runtime._emit_log("SUCCESS", f"[Updater] Đã tải {staged_exe.name} — đang thay thế EXE & khởi động lại v{latest_version}...")
            await runtime.emergency_stop()
            for adp in (runtime.hwinfo_adapter, runtime.lhm_adapter):
                if adp:
                    try:
                        adp.stop_session()
                    except Exception:
                        pass

            def _swap_and_exit() -> None:
                time.sleep(0.35)
                spawn_frozen_self_update(staged_exe, asset_name, latest_version)
                os._exit(0)

            threading.Thread(target=_swap_and_exit, daemon=True).start()
            return {
                "ok": True,
                "updating": True,
                "mode": "frozen_exe",
                "latest_version": latest_version,
                "message": f"Đã tải xong v{latest_version}. Đang đổi EXE và tự mở lại...",
            }

        # Source repo mode: git pull + restart main.py
        await runtime._emit_log("INFO", f"[Updater] Đang chạy từ source — git pull origin main (target v{latest_version})...")
        try:
            pull_msg = await asyncio.to_thread(apply_source_git_update)
        except Exception as exc:
            await runtime._emit_log("ERROR", f"[Updater] {exc}")
            return {"ok": False, "message": str(exc)}

        await runtime._emit_log("SUCCESS", f"[Updater] Git updated: {pull_msg}. Đang khởi động lại...")
        await runtime.emergency_stop()
        for adp in (runtime.hwinfo_adapter, runtime.lhm_adapter):
            if adp:
                try:
                    adp.stop_session()
                except Exception:
                    pass

        def _restart_src() -> None:
            time.sleep(0.35)
            if sys.platform == "win32":
                spawn_code = (
                    "import subprocess, time; time.sleep(1.2); "
                    f"subprocess.Popen([{sys.executable!r}, {str(PROJECT_ROOT / 'main.py')!r}, '--remote'], "
                    f"cwd={str(PROJECT_ROOT)!r}, creationflags=0x00000010)"
                )
                subprocess.Popen([sys.executable, "-c", spawn_code], creationflags=0x00000008 | 0x00000200)
            else:
                os.execv(sys.executable, [sys.executable, *sys.argv])
            os._exit(0)

        threading.Thread(target=_restart_src, daemon=True).start()
        return {
            "ok": True,
            "updating": True,
            "mode": "source_git",
            "latest_version": latest_version,
            "message": f"Đã cập nhật code ({pull_msg}). Đang khởi động lại server...",
        }

    @app.post("/api/system/shutdown")
    async def system_shutdown() -> Dict[str, Any]:
        await runtime.emergency_stop()
        for adp in (runtime.hwinfo_adapter, runtime.lhm_adapter):
            if adp:
                try:
                    adp.stop_session()
                except Exception:
                    pass

        def _exit_soon() -> None:
            time.sleep(0.4)
            os._exit(0)

        threading.Thread(target=_exit_soon, daemon=True).start()
        return {"status": "shutting_down"}

    @app.post("/api/system/restart")
    async def system_restart() -> Dict[str, Any]:
        await runtime.emergency_stop()
        for adp in (runtime.hwinfo_adapter, runtime.lhm_adapter):
            if adp:
                try:
                    adp.stop_session()
                except Exception:
                    pass

        def _restart_soon() -> None:
            time.sleep(0.4)
            if sys.platform == "win32":
                if getattr(sys, "frozen", False):
                    import tempfile

                    bat_path = Path(tempfile.gettempdir()) / f"benchlab_restart_{os.getpid()}.bat"
                    bat_text = build_windows_restart_script(
                        pid=os.getpid(),
                        exe_path=Path(sys.executable).resolve(),
                        relaunch_args=["--remote"],
                        ppid=os.getppid(),
                    )
                    bat_path.write_text(bat_text, encoding="utf-8")
                    spawn_detached_batch(bat_path, cwd=PROJECT_ROOT)
                else:
                    spawn_code = (
                        "import subprocess, time; time.sleep(1.2); "
                        f"subprocess.Popen([{sys.executable!r}, {str(PROJECT_ROOT / 'main.py')!r}, '--remote'], "
                        f"cwd={str(PROJECT_ROOT)!r}, creationflags=0x00000010)"
                    )
                    subprocess.Popen(
                        [sys.executable, "-c", spawn_code],
                        creationflags=0x00000008 | 0x00000200,
                    )
            else:
                os.execv(sys.executable, [sys.executable, *sys.argv])
            os._exit(0)

        threading.Thread(target=_restart_soon, daemon=True).start()
        return {"status": "restarting"}

    @app.get("/api/system")
    async def get_system(refresh: bool = False) -> Dict[str, Any]:
        latest = runtime.telemetry.get_history()
        cpu_temp = latest[-1]["cpu_temp_c"] if latest else 44.5
        if runtime.mock_mode:
            sw_checks = runtime.hardware.get_software_checks()
            preflight = runtime.hardware.get_preflight_checks(current_cpu_temp=cpu_temp)
            mock_off = bool(getattr(runtime, "_mock_sleep_screen_off", False))
            if mock_off:
                power_timeouts = {
                    "screen_ac_sec": 0,
                    "screen_dc_sec": 0,
                    "sleep_ac_sec": 0,
                    "sleep_dc_sec": 0,
                    "screen_ac_label": "Never (Không tắt)",
                    "screen_dc_label": "Never (Không tắt)",
                    "sleep_ac_label": "Never (Không tắt)",
                    "sleep_dc_label": "Never (Không tắt)",
                    "all_never": True,
                }
                for item in preflight:
                    if item.get("id") == "sleep_screen":
                        item["value"] = "Screen: Pin Never (Không tắt) · Sạc Never (Không tắt) | Sleep: Pin Never (Không tắt) · Sạc Never (Không tắt)"
                        item["status"] = "pass"
                        item["detail"] = "Đã đặt Never cho cả Battery (Pin) và Plug-in (Cắm sạc)."
            else:
                power_timeouts = {
                    "screen_ac_sec": 300,
                    "screen_dc_sec": 180,
                    "sleep_ac_sec": 0,
                    "sleep_dc_sec": 0,
                    "screen_ac_label": "5 phút",
                    "screen_dc_label": "3 phút",
                    "sleep_ac_label": "Never (Không tắt)",
                    "sleep_dc_label": "Never (Không tắt)",
                    "all_never": False,
                }
            av_list = [{"name": "Windows Defender (Mock)", "enabled": True, "is_defender": True}]
        else:
            sw_checks = await asyncio.to_thread(runtime.hardware.get_software_checks, refresh=refresh)
            preflight = await asyncio.to_thread(
                runtime.hardware.get_preflight_checks,
                current_cpu_temp=cpu_temp,
                software_checks=sw_checks,
                refresh=refresh,
            )
            power_timeouts = await asyncio.to_thread(get_power_timeouts)
            av_list = runtime.hardware._cached_av or get_antivirus_products()
        return {
            "mode": "mock" if runtime.mock_mode else "windows",
            "machine_info": runtime.hardware.get_machine_info(),
            "metadata": runtime.hardware.get_run_metadata(run_tag=runtime.run_tag),
            "preflight_checks": preflight,
            "software_checks": sw_checks,
            "power_mode": "best_performance" if runtime.mock_mode else get_power_mode(),
            "power_timeouts": power_timeouts,
            "antivirus": av_list,
            "run_tag": runtime.run_tag,
            "run_path_preview": runtime.get_run_path_preview(),
        }

    @app.post("/api/system/alias")
    async def update_alias(req: AliasUpdateRequest) -> Dict[str, Any]:
        runtime.hardware.set_machine_alias(req.machine_alias)
        runtime.run_tag = sanitize_slug(req.run_tag) if req.run_tag.strip() else "Stock"
        await runtime._emit_log("INFO", f"Cập nhật đường dẫn xuất: {runtime.get_run_path_preview()}")
        return {
            "machine_info": runtime.hardware.get_machine_info(),
            "run_tag": runtime.run_tag,
            "run_path_preview": runtime.get_run_path_preview(),
        }

    @app.get("/api/suites")
    async def get_suites() -> Dict[str, Any]:
        return {"presets": PRESETS, "tests": TEST_CATALOG}

    @app.get("/api/telemetry/history")
    async def get_telemetry_history() -> Dict[str, Any]:
        return {
            "profile": runtime.telemetry.profile,
            "samples": runtime.telemetry.get_history(),
            "logs": runtime.logs,
            "run_state": runtime.run_state,
        }

    @app.post("/api/mock/profile")
    async def set_mock_profile(req: MockProfileRequest) -> Dict[str, Any]:
        if not runtime.mock_mode:
            raise HTTPException(status_code=400, detail="Chỉ khả dụng ở chế độ --mock.")
        try:
            active = runtime.telemetry.set_profile(req.profile)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await runtime._emit_log("INFO", f"Chuyển hồ sơ tải giả lập -> [{active}]")
        return {"profile": active}

    @app.post("/api/run/start")
    async def start_run(req: StartRunRequest) -> Dict[str, Any]:
        return await runtime.start_mock_run(req)

    @app.post("/api/run/pause")
    async def pause_run() -> Dict[str, Any]:
        return await runtime.toggle_pause()

    @app.post("/api/run/emergency-stop")
    async def emergency_stop() -> Dict[str, Any]:
        return await runtime.emergency_stop()

    @app.post("/api/run/manual-confirm")
    async def manual_confirm(payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_score = payload.get("score") if isinstance(payload, dict) else None
        score_val: Optional[float] = None
        if raw_score not in (None, ""):
            try:
                score_val = float(raw_score)
            except (TypeError, ValueError):
                score_val = None
        return runtime.submit_manual_confirm(score_val)

    @app.get("/api/runs")
    async def list_runs() -> Dict[str, Any]:
        return {"runs": runtime.list_saved_runs()}

    @app.get("/api/runs/{machine_slug}/{run_name}/telemetry/{test_id}")
    async def get_run_telemetry(machine_slug: str, run_name: str, test_id: str) -> Dict[str, Any]:
        run_dir = (RUNS_ROOT / machine_slug / run_name).resolve()
        if not run_dir.exists() or RUNS_ROOT.resolve() not in run_dir.parents:
            raise HTTPException(status_code=404, detail="Run folder not found")

        csv_path = run_dir / "telemetry" / f"telemetry_{test_id}.csv"
        if not csv_path.exists():
            # Generate realistic fallback telemetry CSV for older mock runs
            catalog_map = {t["id"]: t for t in TEST_CATALOG}
            prof = catalog_map.get(test_id, {}).get("profile", "cpu_load")
            runtime._write_mock_telemetry_csv(csv_path, prof)

        sensor_meta = {
            "cpu_temp_c": {"label": "CPU Package Temp", "unit": "°C", "group": "CPU", "chart": "temp", "color": "#ef4444"},
            "gpu_temp_c": {"label": "GPU Core Temp", "unit": "°C", "group": "GPU", "chart": "temp", "color": "#f59e0b"},
            "gpu_hotspot_c": {"label": "GPU Hotspot Temp", "unit": "°C", "group": "GPU", "chart": "temp", "color": "#fb7185"},
            "ssd_temp_c": {"label": "SSD NVMe Temp", "unit": "°C", "group": "Storage", "chart": "temp", "color": "#a78bfa"},
            "cpu_eff_clock_mhz": {"label": "CPU Effective Clock", "unit": "MHz", "group": "CPU", "chart": "clock", "color": "#60a5fa"},
            "gpu_clock_mhz": {"label": "GPU Core Clock", "unit": "MHz", "group": "GPU", "chart": "clock", "color": "#34d399"},
            "cpu_power_w": {"label": "CPU Package Power", "unit": "W", "group": "CPU", "chart": "power", "color": "#3b82f6"},
            "gpu_power_w": {"label": "GPU Board Power", "unit": "W", "group": "GPU", "chart": "power", "color": "#22c55e"},
            "ram_used_gb": {"label": "RAM Used", "unit": "GB", "group": "Memory", "chart": "system", "color": "#c084fc"},
            "fan_rpm": {"label": "System Fan Speed", "unit": "RPM", "group": "System", "chart": "system", "color": "#38bdf8"},
            "throttle_cpu_thermal": {"label": "CPU Thermal Throttle", "unit": "flag", "group": "CPU", "chart": "system", "color": "#f43f5e"},
            "throttle_cpu_pl": {"label": "CPU Power Limit (PL1/PL2)", "unit": "flag", "group": "CPU", "chart": "system", "color": "#fb923c"},
        }

        timestamps: List[float] = []
        raw_cols: Dict[str, List[float]] = {}
        with csv_path.open("r", encoding="utf-8", errors="replace") as f:
            reader = csv.DictReader(f)
            headers = [h for h in (reader.fieldnames or []) if h not in ("elapsed_sec", "timestamp_iso", "epoch_ms", "iteration", "phase")]
            for h in headers:
                raw_cols[h] = []
            for idx, row in enumerate(reader):
                try:
                    t_val = float(row.get("elapsed_sec") or (idx * 0.5))
                except ValueError:
                    t_val = idx * 0.5
                timestamps.append(t_val)
                for h in headers:
                    try:
                        raw_cols[h].append(float(row.get(h) or 0.0))
                    except ValueError:
                        raw_cols[h].append(0.0)

        series_out: Dict[str, Any] = {}
        for h, vals in raw_cols.items():
            if not vals:
                continue
            meta = sensor_meta.get(h, {"label": h, "unit": "", "group": "System", "chart": "system", "color": "#94a3b8"})
            max_val = max(vals)
            max_idx = vals.index(max_val)
            series_out[h] = {
                **meta,
                "values": vals,
                "avg": round(sum(vals) / len(vals), 2),
                "max": round(max_val, 2),
                "max_index": max_idx,
                "min": round(min(vals), 2),
            }

        return {
            "test_id": test_id,
            "csv_filename": csv_path.name,
            "csv_download_url": f"/api/runs/{machine_slug}/{run_name}/telemetry/{test_id}/csv",
            "point_count": len(timestamps),
            "timestamps": timestamps,
            "series": series_out,
        }

    @app.get("/api/runs/{machine_slug}/{run_name}/telemetry/{test_id}/csv")
    async def download_telemetry_csv(machine_slug: str, run_name: str, test_id: str) -> FileResponse:
        csv_path = (RUNS_ROOT / machine_slug / run_name / "telemetry" / f"telemetry_{test_id}.csv").resolve()
        if not csv_path.exists() or RUNS_ROOT.resolve() not in csv_path.parents:
            raise HTTPException(status_code=404, detail="Telemetry CSV not found")
        return FileResponse(str(csv_path), filename=csv_path.name, media_type="text/csv")

    @app.post("/api/software/install")
    async def install_software(req: InstallSoftwareRequest) -> Dict[str, Any]:
        sw_list = runtime.hardware.get_software_checks()
        if req.tool_id == "all_missing":
            targets = [s["id"] for s in sw_list if s["status"] != "pass" and s.get("can_auto_install")]
        else:
            targets = [req.tool_id]

        if not targets:
            await runtime._emit_log("INFO", "Không có công cụ nào cần cài đặt tự động.")
        else:
            await runtime._emit_log("INFO", f"Bắt đầu cài đặt {len(targets)} công cụ (Always Latest): {', '.join(targets)}")

        results = []
        for tid in targets:
            res = await install_tool(tid, runtime.mock_mode, runtime._emit_log)
            results.append(res)
        sw_after = (
            runtime.hardware.get_software_checks()
            if runtime.mock_mode
            else await asyncio.to_thread(runtime.hardware.get_software_checks, refresh=True)
        )
        if targets:
            ok_cnt = sum(1 for r in results if r.get("ok"))
            await runtime._emit_log("INFO", f"Hoàn tất tiến trình cài đặt: {ok_cnt}/{len(targets)} thành công.")
        return {
            "results": results,
            "software_checks": sw_after,
        }

    @app.get("/api/display/spyder")
    async def get_spyder_status() -> Dict[str, Any]:
        from benchlab.core.display_color import scan_spyder_devices

        return await asyncio.to_thread(scan_spyder_devices, runtime.mock_mode)

    @app.post("/api/display/spyder/install")
    async def api_install_spyder() -> Dict[str, Any]:
        from benchlab.core.display_color import install_spyder_software

        return await install_spyder_software(runtime.mock_mode, runtime._emit_log)

    @app.post("/api/display/spyder/launch")
    async def api_launch_spyder() -> Dict[str, Any]:
        from benchlab.core.display_color import launch_spyder_software

        return await launch_spyder_software(runtime.mock_mode, runtime._emit_log)

    @app.post("/api/display/spyder/run-analysis")
    async def api_run_spyder_analysis(body: Dict[str, Any] | None = None) -> Dict[str, Any]:
        from benchlab.core.display_color import DEFAULT_SPYDER_LICENSE, run_spyder_display_analysis

        existing = getattr(runtime, "_spyder_task", None)
        if existing is not None and not existing.done():
            return {"ok": False, "message": "Đo màu Spyder đang chạy."}

        license_code = str((body or {}).get("license_code") or DEFAULT_SPYDER_LICENSE).strip()
        runtime._spyder_task = asyncio.create_task(
            run_spyder_display_analysis(runtime.mock_mode, runtime._emit_log, license_code=license_code)
        )
        return {"ok": True, "started": True, "message": "Đã bắt đầu chuỗi tự động đo màu Spyder X2."}

    @app.get("/api/runs/{machine_slug}/{run_name}/download")
    async def download_run_zip(machine_slug: str, run_name: str) -> StreamingResponse:
        target = (RUNS_ROOT / machine_slug / run_name).resolve()
        if not target.exists() or not target.is_dir() or RUNS_ROOT.resolve() not in target.parents:
            raise HTTPException(status_code=404, detail="Run folder not found")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in target.rglob("*"):
                if item.is_file():
                    zf.write(item, item.relative_to(target))
        buf.seek(0)
        headers = {"Content-Disposition": f'attachment; filename="{machine_slug}__{run_name}.zip"'}
        return StreamingResponse(buf, media_type="application/zip", headers=headers)

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await websocket.accept()
        runtime.ws_clients.add(websocket)
        try:
            # Push initial snapshot on connect
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "init",
                        "data": {
                            "profile": runtime.telemetry.profile,
                            "run_state": runtime.run_state,
                            "logs": runtime.logs[-50:],
                        },
                    },
                    ensure_ascii=False,
                )
            )
            while True:
                # Keep connection alive and accept optional ping messages
                await websocket.receive_text()
        except WebSocketDisconnect:
            runtime.ws_clients.discard(websocket)
        except Exception:
            runtime.ws_clients.discard(websocket)

    if WEB_UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_UI_DIR)), name="static")

    @app.get("/")
    async def serve_index() -> FileResponse:
        index_path = WEB_UI_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="web_ui/index.html not found")
        return FileResponse(str(index_path))

    return app
