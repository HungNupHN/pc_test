# Master Architectural Plan v2.1: BenchLab Pro (Windows Hardware, Battery & Productivity Benchmarking Suite)

Bản thiết kế kiến trúc tổng thể cấp phòng Lab (tiêu chuẩn **Notebookcheck, RTINGS, Puget Systems**) — **Phiên bản v2.1 (Đã rà soát kỹ thuật thực chiến trên Windows 10/11)** cho hệ thống kiểm thử tự động hiệu năng, thời lượng pin và tản nhiệt Laptop/PC.

---

## 1. Tech Stack, Kiến Trúc Siêu Nhẹ & Quy Trình Mac–Windows

### 1.1. Lựa chọn Công nghệ (Phương án A — Zero-Observer-Effect)

| Thành phần | Lựa chọn (v2.1) | Lý do kiến trúc & Ưu thế cấp phòng Lab |
| :--- | :--- | :--- |
| **Ngôn ngữ lõi** | **Python 3.12 (64-bit, Windows x64)** | Thống nhất Orchestrator, CV/OCR, `pywin32`, Data Science và **DaVinci Resolve Scripting API** (`fusionscript.dll` hỗ trợ Python 3.10–3.12). |
| **Desktop UI & Remote Control** | **Local Web UI (HTML/CSS/JS thuần + `uPlot`) bọc trong `pywebview` (Edge WebView2) + `pystray` (System Tray)** | - **Siêu nhẹ (~30–40 MB build):** Tận dụng Edge WebView2 có sẵn trên Windows 10/11, không gánh ~90MB Qt6 DLL.<br>- **Zero-Observer-Effect:** Khi benchmark chạy, ẩn/đóng cửa sổ WebView2 về Tray $\rightarrow$ Core Python chỉ tốn **~20–25 MB RAM, 0 MB VRAM, `< 0.1%` CPU**.<br>- **Dùng chung 100% code chart** giữa Web UI và `report.html`.<br>- **Điều khiển từ xa qua LAN:** Mở `http://<Win-IP>:58000` trên trình duyệt Mac để theo dõi Live mà màn hình Windows không cần mở bất kỳ cửa sổ UI nào. |
| **Web/WS Server** | **FastAPI + Uvicorn** | Đẩy Telemetry 1Hz, tiến độ test và Console Log thời gian thực qua WebSocket (`< 5ms`). |
| **Tầng Windows & Game** | **`pywin32` + `ctypes` tối giản + `uiautomation` + `dxcam` (DXGI) + `opencv-python` + `rapidocr_onnxruntime`** | - **`pywin32` (`win32job`, `win32com`, Task Scheduler COM):** Quản lý Win32 Job Objects, Excel COM và khởi chạy tiến trình quyền User thường (`medium_user`) ổn định trên mọi bản build Windows 11.<br>- **`ctypes` tối giản (chỉ 4 API cốt lõi, ít rủi ro):** `SetProcessDpiAwarenessContext` (DPI v2), `SendInput` (Hardware Scan Codes cho Game/GUI), `RegisterHotKey` (Emergency Stop), `SetThreadExecutionState` (PowerLock).<br>- **`dxcam` (DXGI Desktop Duplication):** Chụp màn hình app & game DX12/Vulkan trong 1–3ms không bị màn hình đen.<br>- **`rapidocr_onnxruntime` (~15MB ONNX):** Chạy PaddleOCR PP-OCRv4 offline, không cần cài `paddlepaddle` (600MB). |
| **Tối ưu RAM lúc chạy** | **Lazy Import & Zero-Pandas Live Tailing** | Không nạp `pandas`, `matplotlib`, `cv2`, `rapidocr` trong lúc test chạy. Live Monitor đọc đúng 1 dòng cuối CSV bằng `file.seek()` (`< 0.1ms`). |
| **Đóng gói** | **PyInstaller (`--onedir`) + Portable ZIP** | Tách rời `tools/` và `puget_custom_suite/assets/` để cập nhật không cần build lại `.exe`. |

---

### 1.2. Kiến trúc Tổng thể & Quy trình Đồng bộ Mac Dev $\leftrightarrow$ Windows Local (`C:\BenchLab`)

```mermaid
flowchart TB
    subgraph UI_Access["Giao diện Điều khiển (Zero-Observer-Effect)"]
        LOCAL_UI["Windows Desktop App (pywebview WebView2 + System Tray)"]
        REMOTE_UI["Mac Browser Remote Control (LAN http://Win-IP:58000)"]
    end

    subgraph Watchdog_Layer["OS Watchdog Thread (Win32 Message Pump)"]
        HK["Global Hotkey (Ctrl+Shift+F12 / Pause)"]
        IG["Input Guard & BlockInput Release"]
    end

    subgraph Core_Layer["Silent Python Core chạy 100% tại C:\BenchLab"]
        API["FastAPI + WebSocket Event Bridge"]
        ORCH["Benchmark Orchestrator (Lifecycle FSM)"]
        SYS["process_launcher.py (pywin32 JobObject + TaskScheduler medium_user)"]
        W32["win32_minimal.py (ctypes: DPIv2, SendInput, Hotkey, PowerLock)"]
        JRN["Write-Ahead Journal (run_journal.json + local fsync)"]
        STAT["Lazy Stats & Sync Engine (pandas / Trapezoidal Wh)"]
    end

    subgraph Subsystems["Execution & Telemetry Subsystems"]
        TEL["Telemetry Adapter (HWiNFO64 Fuzzy-Regex / LHM / Mock)"]
        GUI_ENG["Hybrid GUI & Game Engine (UIA -> DXGI/OpenCV -> BrowserDOM/OCR)"]
        CLI_RUN["CLI Synthetic Runner (Cinebench / FIO / 7-Zip / Blender)"]
        PUGET["Custom PugetBench Runner (Phase 4A: Resolve/FFmpeg/AI -> 4B: Adobe)"]
        BAT["Battery Life Engine (TẮT HWiNFO64 - Chỉ Win32 Battery API 30s)"]
        PMON["Gaming Interface (Intel PresentMon v2 C++ CLI)"]
    end

    LOCAL_UI & REMOTE_UI <-->|"HTTP / WebSocket"| API
    API <--> ORCH
    HK -->|"HARD ABORT (<10ms)"| SYS & ORCH & IG
    ORCH --> SYS & W32 & JRN & STAT
    ORCH --> TEL & GUI_ENG & CLI_RUN & PUGET & BAT & PMON
```

> [!CAUTION]
> **Quy tắc bất di bất dịch về Ổ đĩa Thực thi (Không chạy qua SMB `Z:\`):**
> Tuyệt đối **không** chạy benchmark hay ghi CSV 500ms / `fsync` 30s trực tiếp qua thư mục mạng SMB từ Mac sang Windows (dễ gây treo file locking, đứt kết nối LAN và làm sai lệch bài test ổ đĩa).
> - **Quy trình chuẩn:** Đồng bộ mã nguồn từ Mac sang ổ nội bộ **`C:\BenchLab\`** trên Windows bằng `git pull` (hoặc script đồng bộ 1 chiều `sync_from_mac.ps1`).
> - Toàn bộ thực thi, ghi `telemetry/*.csv` và `fsync` diễn ra **100% trên NVMe nội bộ `C:\BenchLab\runs\`**.
> - Trong lúc test, theo dõi trực tiếp qua **LAN Web UI (`http://<Win-IP>:58000`)**. Sau khi kết thúc phiên chạy, đồng bộ thư mục kết quả `runs/<Machine>/<run_xxx>/` về Mac (qua nút Export ZIP trên Web UI hoặc `git`/`robocopy` 1 chiều) để kiểm tra log, CSV và ảnh `proof_*.png`/`crash_*.png`.
> - Chạy `python main.py --mock` trên Mac để phát triển và kiểm thử nhanh giao diện UI, luồng Orchestrator và trình vẽ báo cáo.

---

## 2. Cấu Trúc Thư Mục Dự Án (Modular & Multi-Machine Runs)

```text
C:\BenchLab\ (đồng bộ từ /Users/hoangnv/Documents/pc_test)
├── main.py                              # Entrypoint: DPI v2, kiểm tra UAC, khởi chạy API + pywebview/Tray
├── pyproject.toml
├── build_portable.spec                  # PyInstaller --onedir kèm uac.manifest
├── scripts/
│   └── sync_from_mac.ps1                # Script đồng bộ 1 chiều code -> C:\BenchLab và kéo runs/ về Mac
│
├── benchlab/
│   ├── config/
│   │   ├── presets.yaml                 # Quick, Full Review, Thermal Stress, Productivity, Battery Everyday
│   │   ├── sensor_mapping.yaml          # Danh sách Regex ưu tiên (Fuzzy/Regex Priority Matcher) cho HWiNFO64
│   │   └── tool_paths.yaml              # Tự dò tìm hoặc trỏ đường dẫn tools/assets
│   │
│   ├── core/
│   │   ├── events.py                    # Typed Event Bus -> WebSocket & Orchestrator
│   │   ├── orchestrator.py              # FSM: Pre-flight -> Warm-up -> N-Loops -> Smart Cooldown -> Report
│   │   ├── win32_minimal.py             # Thuần ctypes (CHỈ 4 API an toàn: DPIv2, SendInput, Hotkey, PowerLock)
│   │   ├── process_launcher.py          # pywin32 Job Objects + Task Scheduler COM chạy app quyền medium_user
│   │   ├── hardware_probe.py            # Quét CPU/GPU/RAM/SSD, BIOS, AC/Pin, Power Mode, VBS/HVCI, HAGS, DPI
│   │   ├── time_sync.py                 # Dual-Clock Anchor (Monotonic ns <-> Wall Epoch ms)
│   │   ├── state_journal.py             # Write-Ahead Journal (local fsync) phục hồi sau crash/BSOD/sập pin
│   │   └── stats_engine.py              # Lazy pandas: Mean/Median/IQR Outliers, Tích phân Wh, Perf/Watt
│   │
│   ├── mock/                            # mock_hardware.py & mock_telemetry.py cho dev trên macOS
│   │
│   ├── telemetry/
│   │   ├── base.py                      # ITelemetryAdapter & Canonical TelemetryFrame
│   │   ├── hwinfo_adapter.py            # HWiNFO64.INI patcher, Auto-CSV (-l + UIA verify), 1-line Tailer, WM_CLOSE
│   │   ├── lhm_adapter.py               # Fallback LibreHardwareMonitor (khóa Mutex chống chạy song song)
│   │   ├── battery_sensors.py           # Chỉ Win32 CallNtPowerInformation / WMI (KHÔNG đánh thức dGPU!)
│   │   └── csv_normalizer.py            # Fuzzy/Regex Priority Sensor Matcher + xuất unmapped_headers.json
│   │
│   ├── automation/                      # Universal Hybrid GUI & Game Automation Engine
│   │   ├── workflow_runner.py           # Trình thông dịch workflow.json
│   │   ├── dpi_scaler.py                # Per-Monitor DPI v2 + tỷ lệ cửa sổ đích
│   │   ├── emergency_stop.py            # Luồng Win32 C-Pump lắng nghe Ctrl+Shift+F12 & Pause (<10ms)
│   │   ├── popup_guardian.py            # Tự đóng hộp thoại Update / Steam / EULA
│   │   ├── layers/
│   │   │   ├── layer1_uia.py            # Windows UI Automation Tree (AutomationId / Name / InvokePattern)
│   │   │   ├── layer2_vision.py         # dxcam (DXGI) / mss + OpenCV Multi-scale Edge Template Match
│   │   │   └── layer3_extractor.py      # Đọc DOM/Clipboard trình duyệt + Anchor RapidOCR + File XML/CSV
│   │   ├── workflows/                   # geekbench6_cpu.json, 3dmark_timespy.json, 3dmark_steelnomad.json...
│   │   └── templates_96dpi/             # Ảnh mẫu nút bấm chuẩn hóa 100% DPI
│   │
│   ├── plugins/
│   │   ├── base_plugin.py               # IBenchmarkPlugin, IBatteryPlugin, IGameBenchmarkPlugin
│   │   ├── registry.py                  # Auto-discovery & Pre-flight checker
│   │   ├── synthetic_cpu/               # cinebench_r23.py, cinebench_2024.py, geekbench6.py, sevenzip.py
│   │   ├── synthetic_storage/           # fio_bench.py, crystaldiskmark_gui.py
│   │   ├── synthetic_gpu/               # cb2024_gpu.py, blender_cli.py, furmark2.py, gravitymark.py, 3dmark.py
│   │   ├── productivity/
│   │   │   ├── davinci_resolve.py       # [Phase 4A] Resolve Free/Studio (asset 8-bit H.264/H.265 & ProRes)
│   │   │   ├── blender_scene.py         # [Phase 4A] Render scene thực tế CPU/GPU
│   │   │   ├── ffmpeg_media.py          # [Phase 4A] Transcode 4K60 CPU & NVENC/QSV/AMF
│   │   │   ├── web_speedometer.py       # [Phase 4A] Playwright Edge/Chrome sạch chạy Speedometer 3.0
│   │   │   ├── office_excel.py          # [Phase 4A] pywin32 COM tính toán sổ tính Excel lớn
│   │   │   ├── local_ai_llm.py          # [Phase 4A] llama-bench CLI đo pp512 & tg128 tokens/s
│   │   │   ├── adobe_ps_ae.py           # [Phase 4B] Photoshop & After Effects (-r .jsx)
│   │   │   ├── adobe_premiere.py        # [Phase 4B] Premiere Pro (Headless CEP Bridge + GUI Fallback)
│   │   │   └── lightroom_classic.py     # [Phase 4B] Lightroom Classic Lua SDK (.lrplugin)
│   │   ├── battery/                     # [Phase 4A] Phân hệ Kiểm thử Pin (Tắt tuyệt đối HWiNFO64/LHM)
│   │   │   ├── battery_orchestrator.py  # Kiểm tra tắt HWiNFO, calibration sáng, chờ rút sạc, fsync 30s
│   │   │   ├── everyday_usage_loop.py   # Vòng lặp 20 phút hỗn hợp (Local Web + Office + Call + Video + Idle)
│   │   │   └── video_playback_loop.py   # Vòng lặp phát video 1080p60 liên tục (mpv HW Decode)
│   │   └── gaming/                      # [Phase 5] presentmon_adapter.py + game_base_plugin.py
│   │
│   ├── reporting/                       # schema_exporter.py, chart_generator.py (PNG), html_report.py (uPlot)
│   └── ui/                              # api_server.py, desktop_shell.py (pywebview + Tray), web_ui/
│
├── tools/                               # hwinfo64, lhm, fio, 7zip, ffmpeg, llama_cpp, presentmon, mpv
├── puget_custom_suite/                  # Scripts + Assets chuẩn hóa (8-bit/ProRes cho Resolve Free, 4K, RAW, GGUF)
│
└── runs/                                # Phân cấp theo Máy/Cấu hình -> Từng lần chạy (100% ổ nội bộ)
    └── ASUS_ROG_G16__Ultra9-185H__RTX4070-8G__32GB/
        ├── machine_info.json
        ├── run_001_20261128_1530_AC_BestPerf/
        │   ├── metadata.json, run_journal.json, summary_scores.csv, report.html
        │   ├── telemetry/               # telemetry_<test>.csv
        │   ├── charts/                  # *.png
        │   └── raw_logs/                # CLI log, unmapped_headers.json, proof_*.png, crash_*.png
        └── run_002_20261128_2000_DC_BatteryEveryday/
```

---

## 3. Thiết Kế Chi Tiết 4 Phân Hệ Lõi (Đã Cập Nhật Thực Chiến v2.1)

### 3.1. Phân hệ 1: Universal Hybrid GUI & Game Automation Engine

1. **DPI Scaling chuẩn xác (`Physical Pixel Space`):** Gọi `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` qua `win32_minimal.py`. Ảnh mẫu chụp 1 lần ở `96 DPI`, lúc chạy tự co giãn theo `GetDpiForWindow(hwnd) / 96.0` và đối chiếu **Grayscale + Canny Edge `TM_CCOEFF_NORMED`** trên ROI cửa sổ đích.
2. **Thác nước 3 Lớp + DXGI cho Game:**
   - **Layer 1 (Desktop App):** `uiautomation` (`AutomationId` / `Name` / `InvokePattern`).
   - **Layer 2 (Custom UI & Game DX12/Vulkan):** **`dxcam` (DXGI Desktop Duplication, 1–3ms)** + OpenCV Edge Match + **`ctypes SendInput` Hardware Scan Codes** cho game DirectInput/RawInput.
   - **Layer 3 (Trích xuất điểm tin cậy — Xử lý đúng đặc thù bản Free):**
     - **Geekbench 6 Free (Chống chặn Cloudflare):** Tuyệt đối **không** dựa vào HTTP request thuần cào `browser.geekbench.com` (dễ dính Cloudflare JS/Bot Challenge). Thay vào đó:
       1. *Kênh chính:* Đọc trực tiếp nội dung từ **tab trình duyệt vừa tự mở** (qua UIA Text Tree / `Ctrl+A` $\rightarrow$ `Ctrl+C` phân tích Clipboard hoặc DOM trình duyệt đang mở) — hoàn toàn không tạo request mới nên miễn nhiễm Cloudflare!
       2. *Kênh dự phòng & đối chiếu chéo:* **Anchor-Relative RapidOCR** trên viewport trình duyệt + bắt buộc lưu ảnh bằng chứng `raw_logs/proof_geekbench6_<loop>.png`.
     - **3DMark Demo (Steam Free — Tách pha Demo & Đọc điểm chuẩn xác):**
       1. *Tách chính xác pha `active_run`:* Bản Demo Free ép phát đoạn **Demo giới thiệu (~2 phút)** trước khi vào Graphics Test 1, Graphics Test 2 và CPU Test. Engine đánh dấu riêng pha `demo_intro`, theo dõi khoảng ngắt chuyển cảnh giữa Demo $\rightarrow$ Graphics Test 1 (phát hiện qua màn hình đen/Loading + sụt tải GPU ngắn hoặc dấu hiệu HUD/Process) để chỉ bắt đầu mốc `active_run_start` ngay khi vào **Graphics Test 1**, đảm bảo công suất trung bình và Perf/Watt không bị pha loãng bởi đoạn phim Demo!
       2. *Đọc điểm bản Free:* Vì bản Free không tự xuất file `.3dmark-result`, Layer 3 dùng **Anchor-Relative RapidOCR** quét trực tiếp màn hình kết quả cuối (`Graphics Score`, `CPU Score`, `Overall Score`) kèm ảnh bằng chứng `proof_3dmark_<loop>.png` (và hỗ trợ thêm đường đọc `.3dmark-result` XML nếu máy có bản Advanced/Paid).
3. **Global Emergency Stop (`< 10ms`):** Luồng Win32 riêng lắng nghe `Ctrl + Shift + F12` và `Pause/Break` $\rightarrow$ gỡ `BlockInput(False)`, diệt cây tiến trình qua `pywin32` Job Object, lưu log an toàn.

---

### 3.2. Phân hệ 2: Custom PugetBench Runner (Tách lộ trình 4A $\rightarrow$ 4B)

- **Nhóm ưu tiên ổn định cao (Phase 4A):**
  - **DaVinci Resolve (Free & Studio — Chuẩn hóa Asset 8-bit / ProRes):**
    > [!IMPORTANT]
    > **Xử lý giới hạn DaVinci Resolve Free trên Windows:** Bản Free trên Windows khóa giải mã phần cứng (Hardware Decode) cho video **10-bit H.264/H.265**, khiến tải bị đẩy hết sang CPU nếu dùng footage 10-bit. Do đó, bộ project `.drp` chuẩn chung bắt buộc dùng **8-bit H.264/H.265 và Apple ProRes 422 HQ** để đo đúng sức mạnh GPU trên cả bản Free lẫn Studio (kèm tùy chọn Timeline Studio-only dùng 10-bit + Magic Mask/AI NR nếu máy có khóa Studio).
    - Hỗ trợ Dual-Mode: External Python API (`fusionscript.dll`) cho Studio, và Internal Fusion Script (`Workspace -> Scripts`) khi bản Free chặn kết nối ngoài.
  - **Blender Scene CLI, FFmpeg 4K (CPU x264/x265/SVT-AV1 & GPU NVENC/QSV/AMF), Playwright Speedometer 3.0, Excel `win32com`, `llama-bench` Local AI (`pp512` & `tg128`).**
- **Nhóm mở rộng Adobe Creative Cloud (Phase 4B):**
  - **Photoshop & After Effects:** Truyền cấu hình qua `%TEMP%\BenchLab\active_job.json` + `BENCHLAB_JOB_CONFIG` rồi chạy `-r ps_suite.jsx` / `-r ae_suite.jsx` & `aerender.exe` (đo bằng `$.hiresTimer`).
  - **Premiere Pro:** Cài extension CEP ẩn siêu nhẹ kết nối WebSocket nội bộ thực thi ExtendScript QE (đo Playback Dropped Frames & `exportAsMediaDirect`), kèm GUI Fallback.
  - **Lightroom Classic:** Lua SDK Plugin (`.lrplugin`) tự động Import $\rightarrow$ Apply Preset $\rightarrow$ Export RAW hàng loạt.

---

### 3.3. Phân hệ 3: HWiNFO64 Auto-CSV, Fuzzy/Regex Matcher & Kiểm chứng Bản Free

1. **Tự cấu hình & Kiểm chứng hành vi HWiNFO64 Portable Free ngay ở Phase 1:**
   - Tự vá `HWiNFO64.INI`: `SensorOnly=1`, `ShowWelcome=0`, `AutoUpdate=0`, `MinimizeSensors=1`, `PollPeriod=500`, `DecimalSeparator=0`, `LogFormat=0`.
   - **Cơ chế tự kiểm tra & tự phục hồi khi khởi chạy bản Free:** Sau khi chạy `HWiNFO64.exe -l"<path>\session_raw.csv"`, `HWiNFOAdapter` theo dõi file CSV trong **3 giây**. Nếu phiên bản HWiNFO Free cụ thể bỏ qua cờ `-l` hoặc bật hộp thoại nhắc nhở, `Layer 1 UIA` tự động đóng hộp thoại phụ và bấm nút `Logging Start` trên thanh công cụ cửa sổ Sensors để đảm bảo CSV luôn được ghi. Đóng sạch bằng `WM_CLOSE` khi xong Suite.
   - **Fallback LibreHardwareMonitor:** Bảo vệ bằng Mutex `Global\BenchLab_Telemetry_Mutex`, tuyệt đối không chạy song song.
2. **Bộ ánh xạ cảm biến linh hoạt (`Fuzzy / Regex Priority Sensor Matcher`):**
   - Không bao giờ ánh xạ tên cột cứng! `sensor_mapping.yaml` khai báo danh sách **Regex theo thứ tự ưu tiên giảm dần** cho từng chỉ số chuẩn hóa (ví dụ `cpu_power_w`: `^CPU Package Power \[W\]$` $\rightarrow$ `^CPU Package Power \(SMU\) \[W\]$` $\rightarrow$ `^CPU PPT \[W\]$` $\rightarrow$ `^CPU.*Package.*Power.*\[W\]$`; tương tự cho CPU Temp `CPU Package` / `Tctl/Tdie`, GPU Hotspot, Effective Clocks, và cờ Throttling `Yes`/`No`).
   - Tự động lưu danh sách các cột không khớp vào `raw_logs/unmapped_headers.json` khi gặp dòng CPU/Mainboard mới để cập nhật từ điển Regex chỉ trong 1 phút mà không cần sửa code Python.
3. **Đồng bộ Timestamp Nguyên tử & Tích phân Điện năng:**
   - Chốt cặp `(wall_epoch_ns_0, perf_counter_ns_0)` tại `T0`, chỉ tính `Avg Power`, `Energy (Wh)` (tích phân hình thang) và `Perf/Watt` trên pha `active_run`.

---

### 3.4. Phân hệ 4: Kiểm thử Pin Chuẩn Phòng Lab (Zero-dGPU-Wakeup Battery Loop)

> [!CAUTION]
> **Nguyên tắc sống còn chống đánh thức dGPU (NVIDIA Optimus / AMD Switchable):**
> Poll cảm biến HWiNFO64 / LHM mỗi 500ms sẽ đánh thức GPU rời khỏi trạng thái ngủ sâu `D3cold`, làm tốn thêm **5–15W** và phá hỏng hoàn toàn kết quả đo pin!
> $\rightarrow$ Trước khi vào bài Test Pin, `battery_orchestrator.py` **BẮT BUỘC tắt tuyệt đối HWiNFO64 và LHM** (xác nhận 0 tiến trình sensor đang chạy). Trong suốt bài test pin, chỉ đọc trực tiếp **Win32 `CallNtPowerInformation(SystemBatteryState)` / WMI `BatteryStatus` mỗi 30 giây** để lấy `% pin`, `remaining_mwh`, `discharge_rate_w` và `voltage_mv` — **0 lần truy vấn bus PCIe/GPU/SMBus**.

#### A. Chuẩn hóa Môi trường (Battery Pre-flight Calibration)
- **Độ sáng:** Nhập mốc đã đo bằng Colorimeter (`150` / `200 nits`) hoặc tự đặt cố định qua WMI (`50%` / `60%`), nhắc tắt Adaptive Brightness & đèn nền bàn phím RGB.
- **Hệ thống:** Windows Power Mode = `Balanced`, Wi-Fi bật, âm lượng cố định `20%`, khóa không cho tự tắt màn hình/Sleep trên DC bằng `SetThreadExecutionState`.
- **Auto-Trigger:** Pin `>= 98%` $\rightarrow$ chờ người dùng rút sạc (`AC -> DC`) để tự động bấm giờ `T = 0`.

#### B. Vòng lặp Sử dụng Hàng ngày 20 Phút (`Everyday Mixed Office Loop`)

| Pha (20 phút/vòng) | Thời lượng | Tác vụ tự động thực thi | Mục tiêu đo |
| :--- | :---: | :--- | :--- |
| **1. Duyệt Web & Đọc tin** | **6 phút** | **Playwright** mở 6 tab trang nội bộ (Local Web Server sẵn trong app — miễn nhiễm quảng cáo/mạng chập chờn; có tùy chọn bật web thật): cuộn mượt, dừng đọc 8–12s, chuyển tab. | CPU Burst, RAM ~3–4GB, điện năng màn hình nền trắng (OLED vs IPS). |
| **2. Văn phòng & Tài liệu** | **4 phút** | **Excel (`win32com`) + Tài liệu/PDF:** Điền dữ liệu, tính công thức nhẹ, cuộn đọc và xuất PDF nhẹ. | Khả năng vào trạng thái nghỉ sâu `C-States` giữa các thao tác. |
| **3. Họp trực tuyến giả lập** | **3 phút** | Giải mã luồng video 1080p30 nhiều khung hình + xử lý âm thanh nhẹ (giả lập Teams/Zoom/Meet). | Tải hỗn hợp CPU 10–15% + GPU Compositor liên tục. |
| **4. Xem Video 1080p60** | **5 phút** | Phát file video mẫu **1080p60 H.264/VP9** toàn màn hình bằng **`mpv` (Hardware Decode `d3d11va`)**. | Hiệu quả Media Engine & tối ưu Refresh Rate. |
| **5. Nghỉ đọc (Micro-Idle)** | **2 phút** | Màn hình bật tĩnh, không chạm chuột phím. | Đo **Idle Platform Discharge Rate (W)** thực tế (phát hiện lỗi rò điện dGPU/MUX). |

*(Kèm **Preset 2: Continuous 1080p Video Playback Loop** để đối chiếu trực tiếp với bảng xếp hạng RTINGS/Notebookcheck).*

#### C. Chống mất dữ liệu khi Sập nguồn (`Local fsync` mỗi 30 giây)
- Mỗi **30 giây**, ghi 1 dòng vào `C:\BenchLab\runs\...\telemetry\telemetry_battery_drain.csv` + `flush()` + `os.fsync()` và cập nhật nguyên tử `battery_checkpoint.json`.
- **Chính sách dừng:** Mặc định **Safe Auto-Stop ở 5%** (báo cáo cả thời lượng thực đo `100% -> 5%` lẫn quy đổi tuyến tính `100% -> 0%`), kèm tùy chọn **Full Drain tới Auto-Hibernate** (khi cắm sạc bật máy lên lại, app tự dựng lại đầy đủ kết quả & biểu đồ từ `battery_checkpoint.json`).

---

## 4. Thiết Kế Data Schema Chuẩn Hóa

- **`runs/<Machine_Slug>/machine_info.json`:** Thông số cố định của máy (Alias, Model/Mainboard, CPU, GPU list, RAM, SSD, Màn hình, `battery_design_capacity_mwh`).
- **`runs/<Machine_Slug>/run_001_YYYYMMDD_HHMM_<Tag>/metadata.json`:** Snapshot riêng lần chạy (BIOS, GPU Driver, `power_source`, `windows_power_overlay_mode`, `vbs_enabled`, `hvci`, `hags`, `display_brightness_pct`, `calibrated_nits`, `battery_full_charge_mwh`, `battery_wear_pct`, `idle_cpu_temp_c`).
- **`summary_scores.csv`:** Điểm thống kê (Mean, Median, StdDev, CV%, Min, Max, Outlier count), Avg CPU/GPU Power (W), Energy (Wh), Perf/Watt, Peak Temps, Throttling %, và dòng kết quả Test Pin (phút + Avg Discharge W).
- **`telemetry_<test>.csv`:** Chuỗi thời gian cảm biến chuẩn hóa từ HWiNFO64 (`epoch_ms`, `elapsed_sec`, `iteration`, `phase`, CPU/GPU/SSD temp-power-clock, 5 cờ Throttling).
- **`telemetry_battery_drain.csv` (Thuần Win32 Battery API — không có cột CPU/GPU sensor từ HWiNFO để tránh đánh thức dGPU):**

```csv
timestamp_iso,epoch_ms,elapsed_min,loop_index,phase_name,battery_pct,remaining_mwh,discharge_rate_w,voltage_mv,brightness_pct
2026-11-28T20:00:00+07:00,1795870800000,0.0,1,web_browsing,100,89420,9.45,16920,55
2026-11-28T20:06:00+07:00,1795871160000,6.0,1,office_docs,99,88460,7.80,16780,55
2026-11-28T20:10:00+07:00,1795871400000,10.0,1,video_call_sim,98,87810,11.15,16650,55
2026-11-28T20:13:00+07:00,1795871580000,13.0,1,video_1080p_hw,97,87240,8.60,16610,55
2026-11-28T20:18:00+07:00,1795871880000,18.0,1,micro_idle,96,86530,5.20,16580,55
```

- **`workflow.json`:** Khai báo bước `uia` (Layer 1), `vision_fallback` dùng `dxcam`/`mss` (Layer 2), `mark_telemetry_phase` (`demo_intro` / `active_run_start` / `active_run_end`), `popup_guards` và `extract_results` (`browser_clipboard_dom` / `rapidocr_anchor` + `capture_proof_screenshot: true`).

---

## 5. Quản Trị Rủi Ro Cấp Phòng Lab (Risk Management)

| Rủi ro thực tế | Giải pháp Kiến trúc trong BenchLab Pro v2.1 |
| :--- | :--- |
| **1. Quyền Admin (UAC) vs Steam / Browser / Adobe** | Nhúng `uac.manifest` (`requireAdministrator`) chỉ hỏi UAC 1 lần duy nhất lúc mở app. Dùng **`pywin32` + Windows Task Scheduler COM (`InteractiveToken`)** để mở `Steam/3DMark`, `Browser`, `Adobe` ở quyền User chuẩn (`medium_user`) ổn định trên mọi bản Windows 11, loại bỏ rủi ro tự hack token bằng `ctypes`. |
| **2. Đánh thức dGPU Optimus khi Test Pin** | **Tắt tuyệt đối HWiNFO64 và LHM** khi chạy Battery Loop; chỉ poll Win32 `CallNtPowerInformation` / WMI Battery mỗi 30 giây. |
| **3. Treo file lock / sai số I/O qua ổ mạng SMB** | Cấm chạy/ghi log qua `Z:\`. Chạy & ghi `fsync` 100% tại ổ NVMe nội bộ `C:\BenchLab\`; chỉ xem Live qua LAN Web UI và đồng bộ kết quả về Mac sau khi chạy xong. |
| **4. Đổi tên cột CSV HWiNFO64 / Hành vi bản Free** | Dùng **Fuzzy / Regex Priority Sensor Matcher** + xuất `unmapped_headers.json`; kiểm chứng cờ `-l` bản HWiNFO Free ngay Phase 1 kèm dự phòng UIA bấm Start Logging. |
| **5. Chặn Cloudflare (Geekbench 6) & Đoạn phim Demo (3DMark Free)** | Geekbench 6 đọc trực tiếp từ trình duyệt đang mở + Anchor RapidOCR (không gọi HTTP cào bị Cloudflare chặn). 3DMark Demo tách riêng pha `demo_intro` khỏi `active_run` và đọc điểm bằng Anchor RapidOCR + ảnh `proof_*.png`. |
| **6. Crash App / TDR / BSOD / Sập nguồn Pin** | Phát hiện `IsHungAppWindow` & timeout $\rightarrow$ chụp `crash_*.png` + diệt cây tiến trình qua `pywin32` Job Object $\rightarrow$ chạy tiếp bài kế. `run_journal.json` & `battery_checkpoint.json` (`fsync` cục bộ) cho phép Resume và bảo toàn kết quả Pin tới sát thời điểm tắt máy. |

---

## 6. Lộ Trình Phát Triển Cuốn Chiếu (6 Chặng Rõ Ràng)

```mermaid
flowchart LR
    P1["Phase 1: Web/WebView2 UI, Mock & HWiNFO Free Verify"] --> P2["Phase 2: CLI Benchmarks & Lifecycle"]
    P2 --> P3["Phase 3: Hybrid GUI/DXGI Engine & GB6/3DMark Free"]
    P3 --> P4A["Phase 4A: Resolve 8-bit, Media/AI/Office & Battery Loop"]
    P4A --> P4B["Phase 4B: Adobe Suite (.jsx / CEP / Lua)"]
    P4B --> P5["Phase 5: Reports, Gaming PresentMon & Portable Build"]
```

### Phase 1: Nền tảng Siêu nhẹ (Phương án A), Chế độ `--mock` & Kiểm chứng HWiNFO64 Free
- **Hạng mục:**
  - `win32_minimal.py` (`ctypes`: DPI v2, SendInput, Hotkey, PowerLock) + `process_launcher.py` (`pywin32` JobObject + Task Scheduler `medium_user`).
  - `FastAPI/WebSocket` + `pywebview` (System Tray Silent Mode) + **4 màn hình Web UI (`uPlot`)** điều khiển được tại chỗ và từ trình duyệt Mac qua LAN.
  - `HardwareProbe` + cấu trúc `runs/<Machine_Slug>/run_001_.../` + chế độ **`--mock`** trên Mac + script `sync_from_mac.ps1`.
  - `HWiNFOAdapter` (Fuzzy/Regex Priority Sensor Matcher, 1-line tailer, `WM_CLOSE`), `LHMAdapter` fallback, và `BatterySensors` (Win32 Battery API).
- **Nghiệm thu (DoD):** Chạy `--mock` mượt trên Mac; sang `C:\BenchLab` trên Windows thật **kiểm chứng trực tiếp hành vi cờ `-l` và chặn popup trên HWiNFO64 Portable Free**, vẽ Live Telemetry mượt lên trình duyệt Mac, bấm `Ctrl+Shift+F12` ngắt `< 10ms`.

### Phase 2: Lifecycle Orchestrator & Bộ Benchmark CLI Cốt lõi
- **Hạng mục:** `Orchestrator` (Warm-up, N-Loops, Smart Cooldown, `run_journal.json`) + `StatsEngine` (Lazy `pandas`, IQR Outliers, Wh & Perf/Watt) + Plugins CLI: **Cinebench R23/2024 (+ Sustained Loop 10–30 phút)**, **7-Zip**, **FIO JSON (IOPS + Latency P95/P99)**, **Blender CLI**, **FurMark 2 CLI**, **GravityMark CLI**.
- **Nghiệm thu (DoD):** Chạy trọn bộ CLI Synthetic tại `C:\BenchLab`, tự chờ nguội máy, xuất `summary_scores.csv` và `telemetry_<test>.csv` đồng bộ tuyệt đối.

### Phase 3: Universal Hybrid GUI/DXGI Engine & Geekbench 6 / 3DMark Demo Free
- **Hạng mục:** `Layer 1 (UIA)` + `Layer 2 (dxcam DXGI + mss + OpenCV Edge Multi-scale + SendInput ScanCode)` + `Layer 3 (Browser DOM/Clipboard + Anchor RapidOCR)` + `workflow.json` cho **Geekbench 6 Free (CPU/GPU)**, **3DMark Demo (Time Spy / Steel Nomad — tách pha `demo_intro` khỏi `active_run`)**, tùy chọn **CrystalDiskMark 8**.
- **Nghiệm thu (DoD):** Chạy qua các mức DPI `100%–200%`, không vướng Cloudflare ở Geekbench 6, tách đúng điểm & công suất sau đoạn Demo ở 3DMark, lưu đủ `proof_*.png`.

### Phase 4A: Productivity Ổn định Cao & Phân hệ Test Pin (Zero-dGPU-Wakeup)
- **Hạng mục:**
  - **DaVinci Resolve (Free/Studio)** với bộ project `.drp` chuẩn **8-bit H.264/H.265 & ProRes 422 HQ**.
  - **Blender Scene CLI**, **FFmpeg 4K (CPU & GPU)**, **Playwright Speedometer 3.0**, **Excel `win32com`**, **`llama-bench` Local AI**.
  - **Phân hệ Test Pin (`battery_orchestrator.py`):** Tắt tuyệt đối HWiNFO64/LHM, chạy **Everyday Mixed Usage Loop (20 phút)** & **1080p Video Loop**, tự kích hoạt khi rút sạc AC $\rightarrow$ DC, `fsync` mỗi 30 giây tại ổ C nội bộ.
- **Nghiệm thu (DoD):** Chạy mượt toàn bộ nhóm 4A và hoàn tất thử nghiệm Test Pin xác nhận dGPU ngủ sâu (công suất xả đúng thực tế) + tự phục hồi được kết quả sau khi dừng/ngắt.

### Phase 4B: Mở rộng Bộ Adobe Creative Cloud
- **Hạng mục:** **Photoshop (`.jsx`)**, **After Effects (`.jsx` & `aerender`)**, **Premiere Pro (Headless CEP Extension WebSocket Bridge + GUI Fallback)**, **Lightroom Classic (`.lrplugin` Lua)**.
- **Nghiệm thu (DoD):** Chạy tự động trọn chuỗi Adobe từ nạp assets $\rightarrow$ ghi thời gian từng tác vụ JSON $\rightarrow$ thoát sạch không kẹt hộp thoại Save.

### Phase 5: Báo cáo Cấp Xuất bản, Gaming PresentMon Interface & Đóng gói Portable
- **Hạng mục:** `ChartGenerator` (PNG 300 DPI: Sustained Loop, Perf/Watt, Battery Drain Curve % & Watt) + `report.html` Interactive (`uPlot`), `IGameBenchmarkPlugin` + **Intel PresentMon v2 CLI** kèm 1 plugin game mẫu DXGI/ScanCode, đóng gói `PyInstaller --onedir` Portable kèm `uac.manifest`.
- **Nghiệm thu (DoD):** Copy bản Portable sang máy Windows 10/11 sạch chưa cài Python, chạy trọn vòng từ Pre-flight tới xuất PNG + HTML Report.
