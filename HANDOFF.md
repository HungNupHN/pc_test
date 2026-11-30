# BenchLab Pro — Engineering Handoff & Architecture Status

> **Purpose:** Complete technical handoff document for the next AI agent / engineer to understand everything built so far, battle-tested Windows realities learned on real hardware, and exact remaining roadmap steps aligned with **Master Architectural Plan v2.1**.

---

## 1. Project Overview & Goals

**BenchLab Pro** is a lightweight, lab-grade automated Windows hardware, thermal, battery, and productivity benchmarking suite (Notebookcheck / RTINGS / Puget Systems methodology) built on a **Zero-Observer-Effect** stack:
- **Backend / Orchestrator:** Python 3.12 (x64) + FastAPI + Uvicorn + WebSockets (`:58000`)
- **UI:** Vanilla HTML/CSS/JS + `uPlot` (interactive Log Visualizer + Live Dashboard), runnable both natively via `pywebview` / System Tray and remotely over LAN (`http://<Win-IP>:58000`).
- **Dev Workflow:** Develop & test UI/orchestration on macOS (`python main.py --mock`), deploy & run real benchmarks strictly on Windows local NVMe (`C:\BenchLab\`). Never run benchmarks over SMB network shares.

---

## 2. Current Implementation Status (Against Master Plan v2.1)

### Phase 1 — Core Foundation, UI, Live Telemetry & Tool Readiness (**COMPLETED**)
- **Entrypoint & Dual Mode (`main.py`):**
  - Supports `--mock` (macOS/Linux simulation), `--remote` (`0.0.0.0:58000`), `--headless` / `--log-only`, `--gui` (`pywebview`), `--no-elevate`.
  - Forces UTF-8 stdout/stderr (`sys.stdout.reconfigure(encoding="utf-8", errors="replace")`) to prevent Windows `cp1252` `UnicodeEncodeError` on Vietnamese logs.
  - Per-monitor DPI v2, Win32 global emergency stop watchdog (`Ctrl+Shift+F12` / `Pause`), auto-elevation (`ShellExecuteW(..., "runas", ...)`).
- **Web UI (`benchlab/ui/web_ui/` & `benchlab/ui/api_server.py`):**
  - **Viewport-locked App Shell layout:** Fixed left sidebar (`100vh`) with scrollable 6-tab navigation + pinned bottom Control Bar (`WS status`, `Emergency Stop`, `PLAY / PAUSE / RESUME`, `Restart / Shutdown`). Independent scrollable right main content area.
  - **Tab 0 — Tool Readiness (20 tools):** Auto-detects paths & `.exe` versions across `Program Files`, `WinGet\Packages`, and `C:\BenchLab\tools\`, with 1-click auto-install via Winget / PowerShell / fallback (`benchlab/core/tool_installer.py`). Includes **PassMark BatteryMon** and **LibreHardwareMonitor** (Winget ID `LibreHardwareMonitor.LibreHardwareMonitor`).
  - **Tab 6 — Results & Runs + Log Visualizer (`uPlot`):**
    - Summary table with `Avg Temp`, `Duration (s / m s)`, clickable rows opening fullscreen **Log Visualizer**.
    - Stacked, synchronized `uPlot` charts (Temperature, Clocks, Power, etc.) with monotone cubic splines (`uPlot.paths.spline()`), no data-point dots on zoom (`points: { show: false }`), HiDPI-scaled `Avg` & `Peak` dark pill badges, synchronized wheel/pinch zoom + drag pan, per-chart vertical resize handle, and `Reset View` (resets both zoom and chart heights).
  - **Visual GUI Manual Confirm Modal (`#manualConfirmModal`):** Triggered when `run_state.status == "WAITING_MANUAL"` (`POST /api/run/manual-confirm`), allowing manual user execution on the Windows PC with optional score entry.
- **Real Windows Telemetry (`benchlab/telemetry/`):**
  - **Live Dashboard -> `LHMAdapter` (`lhm_adapter.py`):** Launches `LibreHardwareMonitor.exe` minimized (`startMinMenuItem=true`, `minToTrayMenuItem=true`, `runWebServerMenuItem=true`, port `8085`), checks `psutil` to prevent duplicate instances, reads real-time HTTP `http://127.0.0.1:8085/data.json` (with WMI `root\LibreHardwareMonitor` fallback). Strictly filters by sensor `Type` (`power`, `temperature`, `clock`, `load`, `data`) so CPU Package Power, GPU Package Power, SSD Temp, and RAM Used GB are exact.
  - **Benchmark Logging -> `HWiNFOAdapter` (`hwinfo_adapter.py`):** Pre-launched minimized in background on app startup (paused only for battery tests). Uses **NO CLI flags** (HWiNFO64 Free blocks `-l` with a "Pro only" popup). Controls logging via global hotkey **`Ctrl + Alt + Shift + F9`** (`SendInput` with 64-bit `c_ulonglong` `dwExtraInfo`), fills Save As dialog or moves/renames the newest `.csv` into `runs/.../telemetry/hwinfo_<subtest>.csv`.
  - **CSV Normalizer (`csv_normalizer.py`):** Fuzzy/Regex priority mapping via `benchlab/config/sensor_mapping.yaml`, plus defensive scaling guard against missing decimal separators.
  - **Battery Sensors (`battery_sensors.py`):** Pure Win32 `CallNtPowerInformation(SystemBatteryState)` (`read_battery_snapshot()`) with zero PCIe/dGPU wakeup.

### Phase 2 — Lifecycle Orchestrator, StatsEngine & Initial Plugins (**STEP 2.1 + BATTERYMON COMPLETED**)
- **Orchestrator (`benchlab/core/orchestrator.py`):**
  - Strictly sequential execution (finishes all loops of software A before moving to software B).
  - Lifecycle: `Pre-test Hook` -> `Per-subtest HWiNFO64 Log Start` -> `Run N loops / max_minutes` -> `HWiNFO64 Log Stop & Move CSV` -> `Post-test Hook` -> `Smart Cooldown (<= target °C or timeout)` -> `StateJournal (run_journal.json)` -> `StatsEngine`.
  - Keeps `LibreHardwareMonitor` running continuously for live Dashboard during performance benchmarks; pauses BOTH `HWiNFO64` and `LHM` during battery-only runs (`battery_everyday_20m`, `battery_mon`).
- **Time Sync & Atomic Journal (`time_sync.py`, `state_journal.py`):** Dual-clock anchor (`now_epoch_ms()`, `now_mono_sec()`) and atomic `os.fsync` + `os.replace` writes to `run_journal.json`.
- **StatsEngine (`benchlab/core/stats_engine.py`):**
  - Lazy-loads `pandas` (with pure-Python math fallback if `pandas` is absent).
  - Slices `active_run` windows, computes `mean_score`, `median_score`, `std_dev`, `min_score`, `max_score`, `duration_sec`, `avg_temp_c`, `peak_cpu_temp_c`, `avg_cpu_power_w`, `total_energy_wh` (trapezoidal integration), `perf_per_watt`, `cpu_thermal_throttle_pct`, `status`.
  - Exports `telemetry/telemetry_<test_id>.csv` and `summary_scores.csv`.
- **Implemented Real Plugins (`benchlab/plugins/`):**
  1. **`CinebenchR23Plugin` (`plugins/synthetic_cpu/cinebench_r23.py`):**
     - Runs **all Multi-Core loops** (`g_CinebenchCpuXTest=true g_CinebenchMinimumTestDuration=1 g_AcceptEULA=true`) with dedicated HWiNFO64 CSV (`hwinfo_cb_r23_multi.csv`) -> **Smart Cooldown once** -> runs **all Single-Core loops** (`g_CinebenchCpu1Test=true ...`) with dedicated HWiNFO64 CSV (`hwinfo_cb_r23_single.csv`).
     - Enforces loop count AND `max_minutes` (stops early after current pass if `elapsed >= max_minutes`).
     - In `visual_gui_mode == True`, opens `Cinebench.exe` GUI (without CLI flags) and triggers the Web UI manual confirmation modal (`WAITING_MANUAL`) so the user can run & inspect visually without CLI auto-closing.
  2. **`BatteryMonPlugin` (`plugins/battery/battery_mon.py`):**
     - `pre_test_hook`: switches Windows Power Mode to **Best Power Efficiency + Energy Saver** (`ESBATTTHRESHOLD 100`).
     - Launches `BatteryMon.exe`, clicks `Start`, waits 30 minutes (or `max_minutes` if customized; 5s in `--mock`), brings BatteryMon to foreground, captures `raw_logs/proof_battery_mon.png`, parses `Total time` (minutes) into `summary_scores.csv`, clicks `Stop` and closes `BatteryMon.exe`.
     - `post_test_hook`: restores Power Mode to `Best Performance`.
  3. **Stub Fallback (`plugins/registry.py`):** `GenericStubPlugin` handles unimplemented catalog entries for UI testing.

---

## 3. Critical Windows Lessons Learned (Do NOT Regress!)

1. **HWiNFO64 Free v8.52 CLI Restriction:**
   - Passing `-l<path>` on the command line triggers `"Command-line parameters are supported in HWiNFO64 Pro only"` popup. Always launch `HWiNFO64.exe` with **zero CLI flags**.
2. **HWiNFO64 Exact INI & Registry Keys (Verified on v8.52):**
   - `C:\Program Files\HWiNFO64\HWiNFO64.INI` uses **`Minimalize*`** spelling (not `Minimize*`):
     - `OpenSystemSummary=0`, `SensorsOnly=1`, `MinimalizeMainWnd=1`, `MinimalizeSensors=1`, `MinimalizeSensorsClose=1`, `ShowWelcomeAndProgress=0`, `ValidateWindowPositions=0`, `AutoUpdate=0`, `SensorsSM=1`.
   - **NEVER set `DecimalSeparator=0`!** Setting `0` causes HWiNFO64 to write an empty decimal separator (`42.01` becomes `4201`, `34.0343` becomes `340343`). Use `DecimalSeparator=.` in INI and delete `DecimalSeparator` DWORD from `HKCU\SOFTWARE\HWiNFO64`.
   - **Sensor Logging Toggle Hotkey Registry (`HKCU\SOFTWARE\HWiNFO64\Sensors`):**
     - `AutoLoggingHotKey = 0x00070078` (`Ctrl + Alt + Shift + F9`: `HOTKEYF_SHIFT|CTRL|ALT = 0x07 << 16 | VK_F9 = 0x78`).
     - `LoggingWriteDirect = 1`.
3. **Win32 `SendInput` on 64-bit Windows:**
   - `KEYBDINPUT.dwExtraInfo` MUST be `ctypes.c_ulonglong` (40-byte `INPUT` struct), with a small `0.02s` stagger between modifier keys.
   - `SendInput` only delivers to Desktop Session 1 when called from an interactive Session 1 process (NOT SSH Session 0).
4. **Cinebench R23 CLI:**
   - Always pass `g_CinebenchMinimumTestDuration=1` so each loop executes 1 single pass and exits immediately (instead of looping internally for 10 minutes).
5. **Windows Test Machines:**
   - **Desktop (`192.168.0.169`):** `ROG STRIX B550-I`, AMD Ryzen 7 5700X, RTX 4080 SUPER, 32GB. Deployed via `scripts/deploy_169.py` (Scheduled Task `BenchLabPro` `/RL HIGHEST`).
   - **Handheld / Laptop (`192.168.0.145`):** Lenovo Legion Go (`83E1`), AMD Ryzen Z1 Extreme, 13GB LPDDR5-7500. Has `uv` + Python 3.12 at `C:\BenchLab\.venv`, `C:\BenchLab\run_admin.bat` for UAC elevation. (Note: SSH user `hoangnv` differs from console user `admin`, so interactive GUI tests should be started via `run_admin.bat` on the device desktop).

---

## 4. Roadmap — What to Build Next

Follow the Master Architectural Plan v2.1 phases sequentially:

1. **Complete Phase 2 (Remaining CLI Synthetic Plugins):**
   - `plugins/synthetic_cpu/cinebench_2024.py` (CPU Multi/Single + GPU)
   - `plugins/synthetic_cpu/sevenzip.py` (`7z b` MIPS parser)
   - `plugins/synthetic_storage/fio_bench.py` (FIO `--output-format=json` parser: SEQ1M Q8T1, RND4K Q1T1/Q32T1, IOPS + P95/P99 latency)
   - `plugins/synthetic_gpu/blender_cli.py`, `furmark2.py`, `gravitymark.py`
2. **Phase 3 (Universal Hybrid GUI/DXGI Engine):**
   - Implement `benchlab/automation/` (`workflow_runner.py`, `dpi_scaler.py`, `popup_guardian.py`, `layers/layer1_uia.py`, `layer2_vision.py` using `dxcam`/OpenCV, `layer3_extractor.py` using Clipboard/DOM + `rapidocr_onnxruntime`).
   - Workflows for **Geekbench 6 Free** (browser clipboard/DOM + RapidOCR, Cloudflare-safe) and **3DMark Demo Free** (Time Spy / Steel Nomad with `demo_intro` -> `active_run` phase separation).
3. **Phase 4A & 4B (Productivity & Custom Battery Loop):**
   - `plugins/productivity/`: DaVinci Resolve (8-bit H.264/H.265 & ProRes 422 HQ `.drp`), FFmpeg 4K transcode, Playwright Speedometer 3.0, Excel `win32com`, `llama-bench` Local AI (`pp512` / `tg128`).
   - `plugins/battery/`: `everyday_usage_loop.py` (20-min mixed web/office/video/idle loop with 30s `fsync` checkpoints) and `video_playback_loop.py` (`mpv`).
   - Phase 4B: Adobe Photoshop / After Effects (`.jsx`), Premiere Pro (CEP bridge), Lightroom Classic (`.lrplugin`).
4. **Phase 5 (Reporting, Gaming PresentMon v2 & Portable Build):**
   - `benchlab/reporting/`: 300 DPI PNG chart generator + standalone interactive `report.html` (`uPlot`).
   - `plugins/gaming/`: Intel PresentMon v2 CLI adapter + `IGameBenchmarkPlugin`.
   - `build_portable.spec` (`PyInstaller --onedir` + `uac.manifest`).

---

## 5. Quick Start Commands

```bash
# 1. Local development & UI testing on macOS (--mock)
.venv/bin/python main.py --mock
# Open http://127.0.0.1:58000

# 2. Deploy to Windows Desktop (.169)
BENCHLAB_SSH_PASS='<pass>' .venv/bin/python scripts/deploy_169.py

# 3. Deploy to Windows Laptop/Handheld (.145)
BENCHLAB_SSH_PASS='<pass>' .venv/bin/python scripts/deploy_169.py --host 192.168.0.145
```
