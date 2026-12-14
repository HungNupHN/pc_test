"""Display & Color Calibration Lab: Datacolor Spyder USB probe, installer, launcher & Display Analysis automation."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, Iterable, List, Optional, Tuple

from benchlab.core.paths import get_app_root

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = get_app_root()
TOOLS_DIR = PROJECT_ROOT / "tools"
SPYDER_DOWNLOAD_URL = "https://goto.datacolor.com/downloads/win/sxu200"
DEFAULT_SPYDER_LICENSE = "AD01-5097-ABC6-198A"

_BRIGHTNESS_RE = re.compile(r"set\s+brightness\s+to\s+(\d+)\s*%", re.IGNORECASE)


def _infer_spyder_model(friendly_name: str, instance_id: str) -> str:
    low_id = instance_id.lower()
    low_name = friendly_name.lower()
    if "pid_0b" in low_id or "spyderx2" in low_name or "spyder x2" in low_name:
        return "Datacolor SpyderX2"
    if "pid_0a" in low_id or "spyderx" in low_name or "spyder x" in low_name:
        return "Datacolor SpyderX"
    if "pid_05" in low_id or "spyder5" in low_name:
        return "Datacolor Spyder5"
    if "pid_04" in low_id or "spyder4" in low_name:
        return "Datacolor Spyder4"
    return friendly_name or "Datacolor Spyder"


def find_spyder_executable() -> Optional[Path]:
    """Locate installed Datacolor Spyder main application executable on Windows (excluding SpyderUtility)."""
    if not IS_WINDOWS:
        return None

    explicit_candidates = [
        Path(r"C:\Program Files (x86)\Datacolor\Spyder X2\Spyder X2.exe"),
        Path(r"C:\Program Files\Datacolor\Spyder X2\Spyder X2.exe"),
        Path(r"C:\Program Files (x86)\Datacolor\SpyderX2\SpyderX2.exe"),
        Path(r"C:\Program Files\Datacolor\SpyderX2\SpyderX2.exe"),
        Path(r"C:\Program Files (x86)\Datacolor\SpyderX\SpyderX.exe"),
        Path(r"C:\Program Files\Datacolor\SpyderX\SpyderX.exe"),
    ]
    for cand in explicit_candidates:
        if cand.exists():
            return cand

    skip_kws = ("setup", "unins", "install", "update", "utility", "engage", "mqa")
    roots = [
        Path(r"C:\Program Files (x86)\Datacolor"),
        Path(r"C:\Program Files\Datacolor"),
        TOOLS_DIR / "spyder",
    ]
    for root in roots:
        if not root.exists():
            continue
        for exe in sorted(root.rglob("Spyder*.exe"), key=lambda p: len(p.parts)):
            low = exe.name.lower()
            if any(k in low for k in skip_kws):
                continue
            return exe

    # Fallback: check Windows Uninstall Registry
    try:
        import winreg

        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, sub in reg_paths:
            try:
                with winreg.OpenKey(hive, sub) as key:
                    count = winreg.QueryInfoKey(key)[0]
                    for i in range(count):
                        try:
                            sname = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, sname) as item:
                                dname, _ = winreg.QueryValueEx(item, "DisplayName")
                                if "spyder" in str(dname).lower() or "datacolor" in str(dname).lower():
                                    try:
                                        loc, _ = winreg.QueryValueEx(item, "InstallLocation")
                                        if loc and Path(loc).exists():
                                            for exe in Path(loc).rglob("Spyder*.exe"):
                                                low = exe.name.lower()
                                                if not any(k in low for k in skip_kws):
                                                    return exe
                                    except OSError:
                                        pass
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return None


def find_spyder_utility_executable() -> Optional[Path]:
    """Locate SpyderUtility.exe (background sensor/tray daemon required before launching MQA)."""
    if not IS_WINDOWS:
        return None
    candidates = [
        Path(r"C:\Program Files (x86)\Datacolor\Spyder X2\Utility\SpyderUtility.exe"),
        Path(r"C:\Program Files\Datacolor\Spyder X2\Utility\SpyderUtility.exe"),
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def find_spyder_mqa_executable() -> Optional[Path]:
    """Locate Spyder X2 MQA.exe (Display Analysis module)."""
    if not IS_WINDOWS:
        return None
    candidates = [
        Path(r"C:\Program Files (x86)\Datacolor\Spyder X2\MQA\Spyder X2 MQA.exe"),
        Path(r"C:\Program Files\Datacolor\Spyder X2\MQA\Spyder X2 MQA.exe"),
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _is_process_running(exe_name_lower: str) -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import psutil

        return any((p.info.get("name") or "").lower() == exe_name_lower for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def _close_mqa_processes(include_utility: bool = True) -> None:
    """Terminate Spyder X2 MQA.exe (and optionally SpyderUtility.exe) when analysis finishes or aborts."""
    if not IS_WINDOWS:
        return
    try:
        import psutil

        targets = []
        for p in psutil.process_iter(["name"]):
            nm = (p.info.get("name") or "").lower()
            is_mqa = "mqa" in nm and "spyder" in nm
            is_util = include_utility and "spyder" in nm and "utility" in nm
            if is_mqa or is_util:
                targets.append(p)
                try:
                    p.terminate()
                except Exception:
                    pass
        if targets:
            _gone, alive = psutil.wait_procs(targets, timeout=2.0)
            for p in alive:
                try:
                    p.kill()
                except Exception:
                    pass
    except Exception:
        pass


def _get_spyder_license_path() -> Path:
    """Return path to Datacolor local license file created upon Spyder X2 activation."""
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "Datacolor" / "Common" / "Licenses"


def _is_spyder_activated() -> bool:
    """Return True if Datacolor Spyder X2 has an active local license file."""
    if not IS_WINDOWS:
        return True
    try:
        base = _get_spyder_license_path()
        for candidate in (base, base / "Licenses"):
            if candidate.is_file() and candidate.stat().st_size > 0:
                return True
        return False
    except Exception:
        return False


def _close_spyder_main_processes() -> None:
    """Terminate main Spyder X2 onboarding window(s) while keeping SpyderUtility untouched."""
    if not IS_WINDOWS:
        return
    try:
        import psutil

        targets = []
        for p in psutil.process_iter(["name"]):
            nm = (p.info.get("name") or "").lower()
            if "spyder" in nm and "utility" not in nm and "mqa" not in nm:
                targets.append(p)
                try:
                    p.terminate()
                except Exception:
                    pass
        if targets:
            _gone, alive = psutil.wait_procs(targets, timeout=2.0)
            for p in alive:
                try:
                    p.kill()
                except Exception:
                    pass
    except Exception:
        pass


def scan_spyder_devices(mock_mode: bool = False) -> Dict[str, Any]:
    """Scan connected USB Datacolor Spyder devices and installed Spyder software."""
    if mock_mode or not IS_WINDOWS:
        return {
            "connected": True,
            "devices": [
                {
                    "model": "Datacolor SpyderX2",
                    "friendly_name": "Datacolor SpyderX2 (Mock)",
                    "status": "OK",
                    "instance_id": r"USB\VID_085C&PID_0B00\0001",
                }
            ],
            "software_installed": True,
            "software_path": r"C:\Program Files (x86)\Datacolor\Spyder X2\Spyder X2.exe",
            "download_url": SPYDER_DOWNLOAD_URL,
        }

    devices: List[Dict[str, str]] = []
    ps = (
        "Get-PnpDevice -PresentOnly | "
        "Where-Object { $_.InstanceId -match '085C' -or $_.FriendlyName -match 'Spyder|Datacolor' } | "
        "Select-Object Status, Class, FriendlyName, InstanceId | ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=10,
        )
        raw = (res.stdout or "").strip()
        if raw:
            parsed = json.loads(raw)
            rows = parsed if isinstance(parsed, list) else [parsed]
            for row in rows:
                fname = str(row.get("FriendlyName") or "Datacolor Spyder").strip()
                iid = str(row.get("InstanceId") or "").strip()
                devices.append(
                    {
                        "model": _infer_spyder_model(fname, iid),
                        "friendly_name": fname,
                        "status": str(row.get("Status") or "OK"),
                        "instance_id": iid,
                    }
                )
    except Exception:
        pass

    exe = find_spyder_executable()
    return {
        "connected": len(devices) > 0,
        "devices": devices,
        "software_installed": exe is not None,
        "software_path": str(exe) if exe else "",
        "download_url": SPYDER_DOWNLOAD_URL,
    }


def set_display_brightness(pct: int) -> bool:
    """Set internal laptop display brightness (0-100) via WMI WmiSetBrightness."""
    if not IS_WINDOWS:
        return False
    val = max(0, min(100, int(pct)))
    ps = (
        f"$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction SilentlyContinue | Select-Object -First 1; "
        f"if ($m) {{ $m | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={val}}} | Out-Null; exit 0 }} else {{ exit 1 }}"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


async def install_spyder_software(
    mock_mode: bool,
    log_cb: Callable[[str, str], Coroutine[Any, Any, None]],
) -> Dict[str, Any]:
    """Download SpyderX2 installer from Datacolor and install it silently."""
    if mock_mode or not IS_WINDOWS:
        await log_cb("INFO", f"[Spyder] (Mock) Đang tải từ {SPYDER_DOWNLOAD_URL}...")
        await asyncio.sleep(0.5)
        await log_cb("SUCCESS", "[Spyder] (Mock) Đã cài đặt xong Datacolor SpyderX2.")
        return {"ok": True, "message": "Mock installed SpyderX2", "state": scan_spyder_devices(mock_mode=True)}

    dest_dir = TOOLS_DIR / "spyder"
    dest_dir.mkdir(parents=True, exist_ok=True)

    cached_exes = [p for p in dest_dir.glob("*.exe") if p.stat().st_size > 10 * 1024 * 1024]
    try:
        if cached_exes:
            installer_path = sorted(cached_exes, key=lambda p: p.stat().st_mtime, reverse=True)[0]
            size_mb = installer_path.stat().st_size / (1024 * 1024)
            await log_cb("INFO", f"[Spyder] Dùng bộ cài đã tải sẵn: {installer_path.name} ({size_mb:.1f} MB). Đang cài đặt silent...")
        else:
            await log_cb("INFO", f"[Spyder] Đang kết nối tới {SPYDER_DOWNLOAD_URL} để tải bộ cài...")

            def _download() -> Path:
                req = urllib.request.Request(SPYDER_DOWNLOAD_URL, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=180) as resp:
                    final_url = resp.geturl()
                    fname = Path(final_url.split("?")[0]).name or "SpyderX2_setup.exe"
                    if not fname.lower().endswith(".exe"):
                        fname = "SpyderX2_setup.exe"
                    out_path = dest_dir / fname
                    with out_path.open("wb") as f:
                        while True:
                            chunk = resp.read(1024 * 256)
                            if not chunk:
                                break
                            f.write(chunk)
                    return out_path

            installer_path = await asyncio.to_thread(_download)
            size_mb = installer_path.stat().st_size / (1024 * 1024)
            await log_cb("INFO", f"[Spyder] Đã tải xong {installer_path.name} ({size_mb:.1f} MB). Đang chạy cài đặt silent...")

        installed_ok = False
        silent_cmdlines = [
            f'"{installer_path}" /s /v"/qn /norestart"',
            f'"{installer_path}" /quiet /norestart',
        ]
        for cmdline in silent_cmdlines:
            proc = await asyncio.create_subprocess_shell(
                cmdline,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                rc = await asyncio.wait_for(proc.wait(), timeout=240)
            except asyncio.TimeoutError:
                proc.kill()
                rc = -1
            if rc == 0 and find_spyder_executable() is not None:
                installed_ok = True
                break

        if installed_ok:
            exe = find_spyder_executable()
            await log_cb("SUCCESS", f"[Spyder] Đã cài đặt thành công: {exe}")
            return {"ok": True, "message": f"Installed {exe}", "state": scan_spyder_devices(False)}

        await log_cb("WARN", "[Spyder] Bộ cài không hỗ trợ silent hoàn toàn — đang mở giao diện cài đặt trên Windows...")
        os.startfile(str(installer_path))
        return {
            "ok": True,
            "opened_external": True,
            "message": f"Đã mở bộ cài {installer_path.name}. Hãy hoàn tất cài đặt trên màn hình.",
            "state": scan_spyder_devices(False),
        }
    except Exception as exc:
        await log_cb("ERROR", f"[Spyder] Tải/cài đặt thất bại: {exc}")
        return {"ok": False, "message": str(exc), "state": scan_spyder_devices(False)}


async def launch_spyder_software(
    mock_mode: bool,
    log_cb: Callable[[str, str], Coroutine[Any, Any, None]],
) -> Dict[str, Any]:
    """Launch SpyderUtility.exe (if not running) and open Spyder X2 MQA.exe (Display Analysis)."""
    if mock_mode or not IS_WINDOWS:
        await log_cb("INFO", "[Spyder] (Mock) Đang mở SpyderUtility + Spyder X2 MQA...")
        await asyncio.sleep(0.3)
        await log_cb("SUCCESS", "[Spyder] (Mock) Spyder X2 MQA đã sẵn sàng!")
        return {"ok": True, "message": "Mock launched Spyder"}

    mqa_exe = find_spyder_mqa_executable()
    util_exe = find_spyder_utility_executable()
    target_exe = mqa_exe or find_spyder_executable()
    if target_exe is None:
        await log_cb("ERROR", "[Spyder] Chưa tìm thấy phần mềm Spyder được cài đặt trên máy. Hãy bấm 'Tải & Cài + Tự mở' trước.")
        return {"ok": False, "message": "Chưa cài đặt phần mềm Spyder"}

    from benchlab.automation.dpi_scaler import bring_window_to_front, find_window_by_title_or_process

    if util_exe is not None and not await asyncio.to_thread(_is_process_running, util_exe.name.lower()):
        await log_cb("INFO", f"[Spyder] Đang khởi chạy {util_exe.name}...")
        subprocess.Popen([str(util_exe)], cwd=str(util_exe.parent))
        await asyncio.sleep(2.0)

    hwnd = await asyncio.to_thread(find_window_by_title_or_process, ["Display Analysis", "Spyder"], [target_exe.name])
    if hwnd:
        await asyncio.to_thread(bring_window_to_front, hwnd)
        await log_cb("INFO", f"[Spyder] {target_exe.name} đã mở sẵn, đã đưa lên foreground.")
        return {"ok": True, "message": f"Focused {target_exe.name}", "path": str(target_exe)}

    await log_cb("INFO", f"[Spyder] Đang khởi chạy {target_exe}...")
    subprocess.Popen([str(target_exe)], cwd=str(target_exe.parent))
    for _ in range(25):
        hwnd = await asyncio.to_thread(find_window_by_title_or_process, ["Display Analysis", "Spyder"], [target_exe.name])
        if hwnd:
            await asyncio.to_thread(bring_window_to_front, hwnd)
            await log_cb("SUCCESS", f"[Spyder] Đã mở phần mềm {target_exe.name} thành công!")
            return {"ok": True, "message": f"Launched {target_exe.name}", "path": str(target_exe)}
        await asyncio.sleep(0.5)

    await log_cb("WARN", f"[Spyder] Đã gửi lệnh mở {target_exe.name}, đang chờ cửa sổ khởi tạo.")
    return {"ok": True, "message": f"Started {target_exe.name}", "path": str(target_exe)}


# --- SpyderUtility + Spyder X2 MQA (Display Analysis) Hybrid Automation ---


def _list_spyder_windows() -> List[Tuple[int, str, str, int]]:
    """Return [(hwnd, title, proc_name, area), ...] for visible Spyder windows (excluding SpyderUtility)."""
    if not IS_WINDOWS:
        return []
    import psutil

    pid_map: Dict[int, str] = {}
    for p in psutil.process_iter(["pid", "name"]):
        nm = (p.info.get("name") or "").lower()
        if "spyder" in nm and "utility" not in nm and "engage" not in nm:
            pid_map[p.info["pid"]] = p.info.get("name") or ""

    user32 = ctypes.windll.user32
    wins: List[Tuple[int, str, str, int]] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        n = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
        pname = pid_map.get(pid.value, "")
        if pname or any(k in title.lower() for k in ("spyder x2", "datacolor spyder", "display analysis")):
            rect = (ctypes.c_long * 4)()
            area = 0
            if user32.GetWindowRect(hwnd, rect):
                area = max(0, (rect[2] - rect[0]) * (rect[3] - rect[1]))
            if area > 1000:
                wins.append((int(hwnd), title, pname, area))
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    # Smaller dialogs (popups/modals) first so modal prompts take priority over background window
    wins.sort(key=lambda item: item[3])
    return wins


def _send_key(vk: int) -> None:
    if not IS_WINDOWS:
        return
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.03)
    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


def _send_text_unicode(text: str) -> None:
    """Type Unicode characters using Win32 SendInput (KEYEVENTF_UNICODE) so Qt/Win32 inputs fire change events."""
    if not IS_WINDOWS or not text:
        return
    from ctypes import wintypes

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_ubyte * 28)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]

    user32 = ctypes.windll.user32
    for ch in text:
        code = ord(ch)
        down = INPUT(type=INPUT_KEYBOARD)
        down.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
        up = INPUT(type=INPUT_KEYBOARD)
        up.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
        arr = (INPUT * 2)(down, up)
        user32.SendInput(2, arr, ctypes.sizeof(INPUT))
        time.sleep(0.025)


def _enter_activation_code(hwnd: int, license_code: str) -> bool:
    """Focus the Spyder activation EditControl, clear existing text, and enter `license_code`."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import click_control, get_window_control
    from benchlab.automation.layers.layer2_vision import click_screen_xy

    bring_window_to_front(hwnd)
    time.sleep(0.15)
    root = get_window_control(hwnd)
    edit_ctrl = None
    if root is not None:
        def _walk_edit(c, d: int):
            nonlocal edit_ctrl
            if d > 14 or edit_ctrl is not None:
                return
            try:
                if getattr(c, "ControlTypeName", "") == "EditControl":
                    r = c.BoundingRectangle
                    if r and r.width() > 30 and r.height() > 10:
                        edit_ctrl = c
                        return
                for ch in c.GetChildren():
                    _walk_edit(ch, d + 1)
            except Exception:
                return

        _walk_edit(root, 0)

    if edit_ctrl is not None:
        click_control(edit_ctrl)
    else:
        rect = get_window_rect(hwnd)
        if rect is None:
            return False
        cx = int((rect[0] + rect[2]) * 0.48)
        cy = int(rect[1] + (rect[3] - rect[1]) * 0.29)
        click_screen_xy(cx, cy)

    time.sleep(0.15)
    # Select all (Ctrl+A) and clear via Backspace before typing so Next button enables properly
    ctypes.windll.user32.keybd_event(0x11, 0, 0, 0)
    _send_key(0x41)
    ctypes.windll.user32.keybd_event(0x11, 0, 2, 0)
    time.sleep(0.05)
    _send_key(0x08)
    time.sleep(0.08)
    _send_text_unicode(license_code)
    time.sleep(0.25)
    return True


def _read_spyder_texts(hwnd: int, bring_front: bool = True) -> List[str]:
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import extract_all_texts
    from benchlab.automation.layers.layer2_vision import capture_region_bgr
    from benchlab.automation.layers.layer3_extractor import ocr_detect_boxes

    if bring_front:
        bring_window_to_front(hwnd)
        time.sleep(0.12)
    texts = extract_all_texts(hwnd, max_depth=16)
    rect = get_window_rect(hwnd)
    scr = capture_region_bgr(rect)
    if scr is not None:
        for _cx, _cy, txt, _conf in ocr_detect_boxes(scr):
            if txt not in texts:
                texts.append(txt)
    return texts


def _click_spyder_target(hwnd: int, labels: Iterable[str], exact: bool = False) -> bool:
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import click_control, find_control_by_names
    from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy
    from benchlab.automation.layers.layer3_extractor import ocr_find_text_center

    bring_window_to_front(hwnd)
    time.sleep(0.12)
    ctrl = find_control_by_names(hwnd, labels, exact=exact, max_depth=16, enabled_only=True)
    if ctrl is not None and click_control(ctrl):
        return True
    rect = get_window_rect(hwnd)
    scr = capture_region_bgr(rect)
    if scr is not None:
        hit = ocr_find_text_center(scr, labels)
        if hit is not None:
            ox = rect[0] if rect else 0
            oy = rect[1] if rect else 0
            click_screen_xy(ox + hit[0], oy + hit[1])
            return True
    return False


def _ensure_checkbox_checked(hwnd: int, label: str) -> bool:
    """Ensure a checkbox matching `label` (vertical list OR horizontal row like NTSC) is checked."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import click_control, get_window_control
    from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy
    from benchlab.automation.layers.layer3_extractor import _get_ocr_engine

    bring_window_to_front(hwnd)
    low_label = label.strip().lower()
    root = get_window_control(hwnd)
    if root is not None:
        checkboxes: List[Tuple[Any, int, int]] = []
        named_match: Optional[Any] = None
        target_pos: Optional[Tuple[int, int]] = None

        def _walk(c, d: int):
            nonlocal named_match, target_pos
            if d > 14:
                return
            try:
                ct = getattr(c, "ControlTypeName", "")
                nm = (getattr(c, "Name", "") or "").strip()
                r = c.BoundingRectangle
                if ct == "CheckBoxControl" and r and r.width() > 0:
                    checkboxes.append((c, int(r.left), int((r.top + r.bottom) / 2)))
                    if nm and low_label in nm.lower() and named_match is None:
                        named_match = c
                if nm and low_label in nm.lower() and ct in ("TextControl", "CheckBoxControl"):
                    if r and r.height() > 0 and target_pos is None:
                        target_pos = (int(r.left), int((r.top + r.bottom) / 2))
                for ch in c.GetChildren():
                    _walk(ch, d + 1)
            except Exception:
                return

        _walk(root, 0)
        best_cb = named_match
        if best_cb is None and target_pos is not None and checkboxes:
            tx, ty = target_pos
            same_row = [(cb, cx, cy) for cb, cx, cy in checkboxes if abs(cy - ty) <= 22]
            if same_row:
                # Prefer checkbox at/left of text label on the same row
                best_cb = min(same_row, key=lambda item: abs(item[2] - ty) * 5 + (max(0, tx - item[1]) if item[1] <= tx + 25 else 500 + item[1] - tx))[0]

        if best_cb is not None:
            try:
                tp = best_cb.GetTogglePattern()
                if tp is not None and tp.ToggleState == 1:
                    return True
            except Exception:
                pass
            if click_control(best_cb):
                return True

    rect = get_window_rect(hwnd)
    scr = capture_region_bgr(rect)
    if scr is not None:
        ox = rect[0] if rect else 0
        oy = rect[1] if rect else 0
        try:
            res, _ = _get_ocr_engine()(scr)
            for item in (res or []):
                if len(item) < 3:
                    continue
                box, txt = item[0], str(item[1]).strip()
                low = txt.lower()
                idx = low.find(low_label)
                if idx != -1:
                    xs = [pt[0] for pt in box]
                    ys = [pt[1] for pt in box]
                    x1, x2 = min(xs), max(xs)
                    cy = int(sum(ys) / len(ys))
                    frac = (idx + len(low_label) / 2.0) / max(1, len(low))
                    cx = int(x1 + (x2 - x1) * frac)
                    click_screen_xy(ox + cx, oy + cy)
                    return True
        except Exception:
            pass
    return False


def _get_combo_selected_text(combo: Any, hwnd: int) -> str:
    """Read ONLY the currently selected text of a ComboBox (never child dropdown list items)."""
    from benchlab.automation.layers.layer2_vision import capture_region_bgr
    from benchlab.automation.layers.layer3_extractor import ocr_detect_boxes

    try:
        vp = combo.GetValuePattern()
        if vp is not None and (vp.Value or "").strip():
            return str(vp.Value).strip()
    except Exception:
        pass
    try:
        sp = combo.GetSelectionPattern()
        if sp is not None:
            sel = sp.GetSelection()
            if sel:
                nm = (getattr(sel[0], "Name", "") or "").strip()
                if nm:
                    return nm
    except Exception:
        pass
    try:
        r = combo.BoundingRectangle
        if r and r.width() > 20 and r.height() > 10:
            scr = capture_region_bgr((int(r.left), int(r.top), int(r.right), int(r.bottom)))
            if scr is not None:
                boxes = ocr_detect_boxes(scr)
                if boxes:
                    return " ".join(b[2] for b in boxes).strip()
    except Exception:
        pass
    return (getattr(combo, "Name", "") or "").strip()


def _select_spydercheckr_48(hwnd: int) -> bool:
    """In Color Accuracy popup, switch SpyderCheckr-12.txt dropdown to SpyderCheckr-48.txt then click OK."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import click_control, get_window_control
    from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy
    from benchlab.automation.layers.layer3_extractor import ocr_detect_boxes, ocr_find_text_center

    bring_window_to_front(hwnd)
    time.sleep(0.2)
    rect = get_window_rect(hwnd)
    root = get_window_control(hwnd)
    combo = None
    if root is not None:

        def _find_combo(c, d: int):
            nonlocal combo
            if d > 12 or combo is not None:
                return
            if getattr(c, "ControlTypeName", "") == "ComboBoxControl":
                combo = c
                return
            for ch in c.GetChildren():
                _find_combo(ch, d + 1)

        _find_combo(root, 0)

    # Determine the closed dropdown box coordinates (so we NEVER confuse open menu items with selected text!)
    box_rect: Optional[Tuple[int, int, int, int]] = None
    box_center: Optional[Tuple[int, int]] = None
    if combo is not None:
        try:
            cr = combo.BoundingRectangle
            if cr and cr.width() > 20 and cr.height() > 10:
                box_rect = (int(cr.left), int(cr.top), int(cr.right), int(cr.bottom))
                box_center = (int((cr.left + cr.right) / 2), int((cr.top + cr.bottom) / 2))
        except Exception:
            pass

    if box_center is None and rect is not None:
        scr0 = capture_region_bgr(rect)
        if scr0 is not None:
            hit = ocr_find_text_center(scr0, ["SpyderCheckr-12.txt", "SpyderCheckr-12", "SpyderCheckr-24", "SpyderCheckr-48", "SpyderCheckr"])
            if hit is not None:
                cx_abs, cy_abs = rect[0] + hit[0], rect[1] + hit[1]
                box_center = (cx_abs, cy_abs)
                box_rect = (max(rect[0], cx_abs - 120), max(rect[1], cy_abs - 18), min(rect[2], cx_abs + 140), min(rect[3], cy_abs + 18))

    def _is_48_in_closed_box() -> bool:
        if combo is not None:
            try:
                vp = combo.GetValuePattern()
                if vp is not None and (vp.Value or "").strip():
                    return "48" in str(vp.Value)
            except Exception:
                pass
            try:
                sp = combo.GetSelectionPattern()
                if sp is not None:
                    sel = sp.GetSelection()
                    if sel:
                        nm = (getattr(sel[0], "Name", "") or "").strip()
                        if nm:
                            return "48" in nm
            except Exception:
                pass
        if box_rect is not None:
            scr_b = capture_region_bgr(box_rect)
            if scr_b is not None:
                txt = " ".join(b[2] for b in ocr_detect_boxes(scr_b))
                if "48" in txt:
                    return True
                if "12" in txt or "24" in txt:
                    return False
        return False

    if not _is_48_in_closed_box():
        # 1. Open dropdown and try clicking SpyderCheckr-48.txt directly (UIA ListItem OR expanded screen OCR below box)
        if combo is not None:
            try:
                ep = combo.GetExpandCollapsePattern()
                if ep is not None:
                    ep.Expand()
                else:
                    click_control(combo)
            except Exception:
                click_control(combo)
        elif box_center is not None:
            click_screen_xy(box_center[0], box_center[1])
        time.sleep(0.5)

        clicked_48 = False
        try:
            import uiautomation as auto  # type: ignore

            target_item = None

            def _find_48_item(c, d: int):
                nonlocal target_item
                if d > 5 or target_item is not None:
                    return
                ct = getattr(c, "ControlTypeName", "")
                nm = (getattr(c, "Name", "") or "").lower()
                if ct in ("ListItemControl", "MenuItemControl") and ("spydercheckr-48" in nm or "48.txt" in nm):
                    target_item = c
                    return
                for ch in c.GetChildren():
                    _find_48_item(ch, d + 1)

            if combo is not None:
                _find_48_item(combo, 0)
            if target_item is None:
                desk = auto.GetRootControl()
                for ch in desk.GetChildren():
                    cls = (getattr(ch, "ClassName", "") or "").lower()
                    if "combolbox" in cls or "#32768" in cls or "spyder" in (getattr(ch, "Name", "") or "").lower():
                        _find_48_item(ch, 0)
                        if target_item is not None:
                            break
            if target_item is not None:
                try:
                    sp_item = target_item.GetSelectionItemPattern()
                    if sp_item is not None:
                        sp_item.Select()
                except Exception:
                    pass
                if click_control(target_item):
                    clicked_48 = True
                    time.sleep(0.35)
        except Exception:
            pass

        # Visual OCR search in the open dropdown area BELOW the closed combo box
        if not clicked_48 and box_center is not None and rect is not None:
            drop_rect = (
                max(0, rect[0] - 20),
                box_center[1] + 10,
                rect[2] + 80,
                box_center[1] + 320,
            )
            scr_drop = capture_region_bgr(drop_rect)
            if scr_drop is not None:
                for cx, cy, txt, _ in ocr_detect_boxes(scr_drop):
                    low = txt.strip().lower()
                    if "48" in low and ("spyder" in low or "checkr" in low or ".txt" in low or low == "48"):
                        click_screen_xy(drop_rect[0] + cx, drop_rect[1] + cy)
                        clicked_48 = True
                        time.sleep(0.4)
                        break

    # 2. Keyboard fallback if closed box STILL doesn't show 48
    if not _is_48_in_closed_box() and box_center is not None:
        # Click slightly away? No, focus combo and send VK_END (last alphabetical item: 48.txt)
        click_screen_xy(box_center[0], box_center[1])
        time.sleep(0.25)
        _send_key(0x23)  # VK_END
        time.sleep(0.25)
        if not _is_48_in_closed_box():
            _send_key(0x0D)  # Commit highlighted item if dropdown was open
            time.sleep(0.25)

    if not _is_48_in_closed_box() and box_center is not None:
        click_screen_xy(box_center[0], box_center[1])
        time.sleep(0.25)
        for _ in range(4):
            _send_key(0x28)  # VK_DOWN
            time.sleep(0.20)
            if _is_48_in_closed_box():
                break
        if not _is_48_in_closed_box():
            _send_key(0x0D)
            time.sleep(0.25)

    time.sleep(0.25)
    return _click_spyder_target(hwnd, ["OK"], exact=True)


def _handle_save_as_dialog(hwnd: int) -> bool:
    """Click the exact Save button on the Windows Save As dialog opened after MQA tests complete."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import click_control, get_window_control
    from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy
    from benchlab.automation.layers.layer3_extractor import ocr_detect_boxes

    bring_window_to_front(hwnd)
    time.sleep(0.25)
    root = get_window_control(hwnd)
    if root is not None:
        save_btn = None

        def _find_save(c, d: int):
            nonlocal save_btn
            if d > 10 or save_btn is not None:
                return
            if getattr(c, "ControlTypeName", "") == "ButtonControl" and (getattr(c, "Name", "") or "").strip().lower() == "save":
                save_btn = c
                return
            for ch in c.GetChildren():
                _find_save(ch, d + 1)

        _find_save(root, 0)
        if save_btn is not None and click_control(save_btn):
            return True

    rect = get_window_rect(hwnd)
    scr = capture_region_bgr(rect)
    if scr is not None and rect is not None:
        h = max(1, rect[3] - rect[1])
        for cx, cy, txt, _ in ocr_detect_boxes(scr):
            if txt.strip().lower() == "save" and cy >= h * 0.60:
                click_screen_xy(rect[0] + cx, rect[1] + cy)
                return True

    _send_key(0x0D)  # VK_RETURN defaults to Save button in Win32 Save As dialog
    return True


def _select_mqa_tab(hwnd: int, tab_name: str) -> bool:
    """Switch tab in the MQA Results window via UIA TabItemControl or top-bar OCR with merged-text offset."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import click_control, get_window_control
    from benchlab.automation.layers.layer2_vision import capture_region_bgr, click_screen_xy
    from benchlab.automation.layers.layer3_extractor import _get_ocr_engine

    bring_window_to_front(hwnd)
    time.sleep(0.2)
    low_target = tab_name.strip().lower()
    root = get_window_control(hwnd)
    if root is not None:
        hit_tab = None

        def _find_tab(c, d: int):
            nonlocal hit_tab
            if d > 10 or hit_tab is not None:
                return
            ct = getattr(c, "ControlTypeName", "")
            nm = (getattr(c, "Name", "") or "").strip().lower()
            if ct in ("TabItemControl", "ButtonControl") and low_target in nm:
                hit_tab = c
                return
            for ch in c.GetChildren():
                _find_tab(ch, d + 1)

        _find_tab(root, 0)
        if hit_tab is not None:
            try:
                sp = hit_tab.GetSelectionItemPattern()
                if sp is not None:
                    sp.Select()
                    time.sleep(0.15)
            except Exception:
                pass
            if click_control(hit_tab):
                return True

    rect = get_window_rect(hwnd)
    scr = capture_region_bgr(rect)
    if scr is not None and rect is not None:
        ox, oy = rect[0], rect[1]
        h = max(1, rect[3] - rect[1])
        try:
            res, _ = _get_ocr_engine()(scr)
            candidates = [low_target]
            first_word = low_target.split()[0] if low_target.split() else low_target
            if first_word not in candidates:
                candidates.append(first_word)
            for cand in candidates:
                compact_tgt = cand.replace(" ", "")
                for item in (res or []):
                    if len(item) < 3:
                        continue
                    box, txt = item[0], str(item[1]).strip()
                    ys = [pt[1] for pt in box]
                    cy = int(sum(ys) / len(ys))
                    if cy > h * 0.22:
                        continue
                    low = txt.lower()
                    idx = low.find(cand)
                    if idx != -1:
                        xs = [pt[0] for pt in box]
                        x1, x2 = min(xs), max(xs)
                        frac = (idx + len(cand) / 2.0) / max(1, len(low))
                        cx = int(x1 + (x2 - x1) * frac)
                        click_screen_xy(ox + cx, oy + cy)
                        return True
                    compact_low = low.replace(" ", "")
                    cidx = compact_low.find(compact_tgt)
                    if cidx != -1:
                        xs = [pt[0] for pt in box]
                        x1, x2 = min(xs), max(xs)
                        frac = (cidx + len(compact_tgt) / 2.0) / max(1, len(compact_low))
                        cx = int(x1 + (x2 - x1) * frac)
                        click_screen_xy(ox + cx, oy + cy)
                        return True
        except Exception:
            pass
    return False


def _scroll_mqa_to_bottom(hwnd: int) -> None:
    """Scroll the Color Accuracy results view all the way to the bottom so the Average row is visible."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer1_uia import get_window_control
    from benchlab.automation.layers.layer2_vision import capture_region_bgr, scroll_screen_xy
    from benchlab.automation.layers.layer3_extractor import ocr_detect_boxes

    bring_window_to_front(hwnd)
    time.sleep(0.2)
    root = get_window_control(hwnd)
    if root is not None:
        def _scroll_all(c, d: int):
            if d > 12:
                return
            try:
                sp = c.GetScrollPattern()
                if sp is not None and sp.VerticallyScrollable:
                    sp.SetScrollPercent(-1.0, 100.0)
            except Exception:
                pass
            try:
                for ch in c.GetChildren():
                    _scroll_all(ch, d + 1)
            except Exception:
                pass

        _scroll_all(root, 0)

    rect = get_window_rect(hwnd)
    if rect is not None:
        left, top, right, bottom = rect
        cx = left + int((right - left) * 0.50)
        cy = top + int((bottom - top) * 0.55)
        scroll_screen_xy(cx, cy, wheel_notches=-30)
        time.sleep(0.35)
        for _ in range(6):
            _send_key(0x22)  # VK_NEXT (Page Down)
            time.sleep(0.08)
        _send_key(0x23)  # VK_END
        time.sleep(0.35)

        scr = capture_region_bgr(rect)
        if scr is not None:
            h = max(1, rect[3] - rect[1])
            has_avg = any("average" in txt.lower() and y >= h * 0.45 for _x, y, txt, _c in ocr_detect_boxes(scr))
            if not has_avg:
                scroll_screen_xy(cx, cy, wheel_notches=-30)
                time.sleep(0.35)


def _maximize_window(hwnd: int) -> None:
    from benchlab.automation.dpi_scaler import bring_window_to_front
    from benchlab.automation.layers.layer1_uia import click_control, find_control_by_names

    if not IS_WINDOWS or not hwnd:
        return
    user32 = ctypes.windll.user32
    SW_MAXIMIZE = 3
    user32.ShowWindow(ctypes.c_void_p(hwnd), SW_MAXIMIZE)
    bring_window_to_front(hwnd)
    time.sleep(0.4)
    if not user32.IsZoomed(ctypes.c_void_p(hwnd)):
        btn = find_control_by_names(hwnd, ["Maximize"], exact=False, max_depth=8)
        if btn is not None:
            click_control(btn)
            time.sleep(0.4)


async def _capture_mqa_results_screenshots(
    res_hwnd: int,
    run_dir: Optional[Path],
    screenshot_cb: Optional[Callable[[str], Coroutine[Any, Any, Optional[str]]]],
    _log: Callable[[str, str], Coroutine[Any, Any, None]],
) -> List[str]:
    """Maximize MQA Results, tick NTSC + capture Gamut, capture Brightness & Contrast, scroll Color Accuracy + capture."""
    from benchlab.automation.dpi_scaler import bring_window_to_front, get_window_rect
    from benchlab.automation.layers.layer2_vision import capture_region_bgr

    saved: List[str] = []

    async def _save_shot(name: str) -> None:
        await asyncio.to_thread(bring_window_to_front, res_hwnd)
        await asyncio.sleep(0.25)
        if run_dir is not None:
            rect = await asyncio.to_thread(get_window_rect, res_hwnd)
            scr = await asyncio.to_thread(capture_region_bgr, rect)
            if scr is not None:
                import cv2  # type: ignore

                out_path = run_dir / "raw_logs" / f"{name}.png"
                out_path.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(cv2.imwrite, str(out_path), scr)
                saved.append(str(out_path))
                await _log("INFO", f"[Spyder Auto] Đã lưu ảnh kết quả: raw_logs/{name}.png")
                return
        if screenshot_cb is not None:
            shot = await screenshot_cb(name)
            if shot:
                saved.append(shot)

    await _log("INFO", "[Spyder Auto] Đang phóng to cửa sổ kết quả Spyder X2 MQA...")
    await asyncio.to_thread(_maximize_window, res_hwnd)
    await asyncio.sleep(0.5)

    # 1. Tab Gamut -> tick NTSC -> chụp ảnh
    await _log("INFO", "[Spyder Auto] Tab Gamut -> tích chọn NTSC -> chụp màn hình...")
    await asyncio.to_thread(_select_mqa_tab, res_hwnd, "Gamut")
    await asyncio.sleep(0.4)
    await asyncio.to_thread(_ensure_checkbox_checked, res_hwnd, "NTSC")
    await asyncio.sleep(0.6)
    await _save_shot("spyder_gamut_ntsc")

    # 2. Tab Brightness and Contrast -> chụp ảnh
    await _log("INFO", "[Spyder Auto] Chuyển sang tab Brightness and Contrast -> chụp màn hình...")
    await asyncio.to_thread(_select_mqa_tab, res_hwnd, "Brightness and Contrast")
    await asyncio.sleep(0.7)
    await _save_shot("spyder_brightness_contrast")

    # 3. Tab Color Accuracy -> cuộn xuống đáy hiện Average -> chụp ảnh
    await _log("INFO", "[Spyder Auto] Chuyển sang tab Color Accuracy -> cuộn xuống dưới cùng (Average) -> chụp màn hình...")
    await asyncio.to_thread(_select_mqa_tab, res_hwnd, "Color Accuracy")
    await asyncio.sleep(0.7)
    await asyncio.to_thread(_scroll_mqa_to_bottom, res_hwnd)
    await asyncio.sleep(0.4)
    await _save_shot("spyder_color_accuracy")

    # Đóng cửa sổ Results gọn gàng sau khi chụp xong
    await asyncio.to_thread(_click_spyder_target, res_hwnd, ["Close"], True)
    await asyncio.sleep(0.4)
    return saved


async def _ensure_spyder_activated(
    log: Callable[[str, str], Coroutine[Any, Any, None]],
    check_controls: Callable[[], Coroutine[Any, Any, None]],
    license_code: str,
) -> bool:
    """If Spyder X2 is not activated yet, visibly launch Spyder X2.exe to activate license & dismiss prompts."""
    if _is_spyder_activated():
        await log("INFO", "[Spyder Auto] Đã phát hiện bản quyền Spyder X2 hợp lệ — bỏ qua bước nhập key.")
        return True

    spyder_exe = find_spyder_executable()
    if spyder_exe is None:
        await log("WARN", "[Spyder Auto] Chưa có license và không tìm thấy Spyder X2.exe để tự kích hoạt.")
        return False

    await log(
        "INFO",
        f"[Spyder Auto] Chưa kích hoạt Spyder X2 — đang mở {spyder_exe.name} để điền license code & hoàn tất onboard...",
    )
    await asyncio.to_thread(_close_spyder_main_processes)
    await asyncio.sleep(0.4)
    subprocess.Popen([str(spyder_exe)], cwd=str(spyder_exe.parent))

    from benchlab.automation.dpi_scaler import bring_window_to_front

    t_start = time.monotonic()
    entered_code = False
    last_step_ts = 0.0
    while (time.monotonic() - t_start) < 90.0:
        await check_controls()
        wins = await asyncio.to_thread(_list_spyder_windows)
        main_wins = [w for w in wins if "mqa" not in w[2].lower()]
        if not main_wins:
            await asyncio.sleep(0.6)
            continue

        hwnd, title, _pname, _area = main_wins[0]
        await asyncio.to_thread(bring_window_to_front, hwnd)
        texts = await asyncio.to_thread(_read_spyder_texts, hwnd, True)
        joined = " | ".join(texts).lower()
        now = time.monotonic()

        if "already running in another window" in joined or "do not launch a second copy" in joined:
            await asyncio.to_thread(_click_spyder_target, hwnd, ["OK"], True)
            await asyncio.sleep(0.6)
            continue

        if "automatically check for software updates" in joined:
            await log("INFO", "[Spyder Auto] Hỏi tự động check update Spyder -> bấm No...")
            await asyncio.to_thread(_click_spyder_target, hwnd, ["No"], True)
            last_step_ts = now
            await asyncio.sleep(0.8)
            continue

        if "share calibration data" in joined or "error messages" in joined or "share" in joined and "anonymous" in joined:
            await log("INFO", "[Spyder Auto] Hỏi chia sẻ dữ liệu calibration -> bấm No...")
            await asyncio.to_thread(_click_spyder_target, hwnd, ["No"], True)
            last_step_ts = now
            await asyncio.sleep(0.8)
            continue

        if "activation successful" in joined or "thank you for activating" in joined:
            await log("SUCCESS", "[Spyder Auto] Kích hoạt Spyder X2 thành công -> bấm Finish...")
            await asyncio.to_thread(_click_spyder_target, hwnd, ["Finish"], True)
            last_step_ts = now
            await asyncio.sleep(1.0)
            continue

        if ("serial number" in joined or "license code" in joined) and "forgot my license code" in joined:
            if not entered_code or (now - last_step_ts) > 2.5:
                await log("INFO", f"[Spyder Auto] Đang điền key {license_code} -> bấm Next...")
                await asyncio.to_thread(_enter_activation_code, hwnd, license_code)
                entered_code = True
                last_step_ts = now
                await asyncio.sleep(0.35)
                await asyncio.to_thread(_click_spyder_target, hwnd, ["Next"], True)
            await asyncio.sleep(0.8)
            continue

        if "plugged into your usb port" in joined or (
            "datacolor spyder x2 activation" in title.lower()
            and "next" in joined
            and "serial number" not in joined
            and "activation successful" not in joined
        ):
            await log("INFO", "[Spyder Auto] Màn hình chào Activation -> bấm Next...")
            await asyncio.to_thread(_click_spyder_target, hwnd, ["Next"], True)
            last_step_ts = now
            await asyncio.sleep(0.8)
            continue

        is_main_screen = any(
            k in joined
            for k in (
                "before you get started",
                "which would you like to do",
                "please select workflow",
                "calibrate my display",
                "continue",
            )
        )
        if _is_spyder_activated() and (is_main_screen or (last_step_ts > 0 and (now - last_step_ts) > 3.5)):
            await log("SUCCESS", "[Spyder Auto] Spyder X2 đã active xong -> đóng wizard chính để bật MQA...")
            break

        await asyncio.sleep(0.8)

    await asyncio.to_thread(_close_spyder_main_processes)
    await asyncio.sleep(0.6)
    return _is_spyder_activated()


async def run_spyder_display_analysis(
    mock_mode: bool,
    log_cb: Callable[[str, str], Coroutine[Any, Any, None]],
    license_code: str = DEFAULT_SPYDER_LICENSE,
    wait_if_paused_cb: Optional[Callable[[], Coroutine[Any, Any, None]]] = None,
    is_aborted_cb: Optional[Callable[[], bool]] = None,
    run_dir: Optional[Path] = None,
    screenshot_cb: Optional[Callable[[str], Coroutine[Any, Any, Optional[str]]]] = None,
) -> Dict[str, Any]:
    """Ensure Spyder X2 is activated, then launch SpyderUtility.exe -> Spyder X2 MQA.exe visibly -> capture 3 tabs."""
    effective_license = (license_code or DEFAULT_SPYDER_LICENSE).strip() or DEFAULT_SPYDER_LICENSE
    spyder_log_path = PROJECT_ROOT / "runs" / "spyder_auto.log"

    async def _log(level: str, message: str) -> None:
        try:
            spyder_log_path.parent.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            with spyder_log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{ts}] [{level}] {message}\n")
        except Exception:
            pass
        await log_cb(level, message)

    async def _check_controls() -> None:
        if wait_if_paused_cb is not None:
            await wait_if_paused_cb()
        if is_aborted_cb is not None and is_aborted_cb():
            raise asyncio.CancelledError()

    if mock_mode or not IS_WINDOWS:
        await _log("INFO", "[Spyder Auto] (Mock) Kiểm tra Activation -> Mở SpyderUtility.exe -> Spyder X2 MQA.exe...")
        for _ in range(4):
            await _check_controls()
            await asyncio.sleep(0.25)
        await _log("SUCCESS", "[Spyder Auto] (Mock) Đã hoàn tất Display Analysis, lưu báo cáo & chụp 3 tab (NTSC, Brightness, Color Accuracy Average)!")
        return {"ok": True, "message": "Mock Display Analysis completed", "screenshots": []}

    mqa_exe = find_spyder_mqa_executable()
    util_exe = find_spyder_utility_executable()
    if mqa_exe is None:
        await _log("ERROR", "[Spyder Auto] Không tìm thấy Spyder X2 MQA.exe. Hãy bấm 'Tải & Cài + Tự mở' trước.")
        return {"ok": False, "message": "Không tìm thấy Spyder X2 MQA.exe"}

    try:
        from benchlab.automation.dpi_scaler import bring_window_to_front

        # 0. Kiểm tra & tự kích hoạt Spyder X2 nếu chưa có license key (tránh MQA báo đòi key)
        await _ensure_spyder_activated(_log, _check_controls, effective_license)

        await _log("INFO", "[Spyder Auto] Bắt đầu luồng SpyderUtility.exe -> Spyder X2 MQA.exe...")

        # 1. Đảm bảo SpyderUtility.exe đang chạy nền để nhận cảm biến & profile chính xác
        if util_exe is not None:
            util_running = await asyncio.to_thread(_is_process_running, util_exe.name.lower())
            if util_running:
                await _log("INFO", f"[Spyder Auto] {util_exe.name} đang chạy sẵn.")
            else:
                await _log("INFO", f"[Spyder Auto] Đang mở {util_exe.name}...")
                subprocess.Popen([str(util_exe)], cwd=str(util_exe.parent))
                for _ in range(6):
                    await _check_controls()
                    await asyncio.sleep(0.4)
        else:
            await _log("WARN", "[Spyder Auto] Không tìm thấy SpyderUtility.exe, thử mở trực tiếp Spyder X2 MQA.exe...")

        # 2. Tìm hoặc khởi chạy Spyder X2 MQA.exe và ép hiển thị lên foreground
        wins = await asyncio.to_thread(_list_spyder_windows)
        mqa_win = next((w for w in wins if "mqa" in w[2].lower() or "display analysis" in w[1].lower()), None)
        mqa_hwnd: Optional[int] = mqa_win[0] if mqa_win else None

        if mqa_hwnd is None:
            await _log("INFO", f"[Spyder Auto] Đang mở {mqa_exe.name}...")
            subprocess.Popen([str(mqa_exe)], cwd=str(mqa_exe.parent))
            for _ in range(35):
                await _check_controls()
                wins = await asyncio.to_thread(_list_spyder_windows)
                # Nếu MQA bật popup Activation / License giữa chừng, xử lý luôn
                for wh, wtitle, wpname, _wa in wins:
                    if "activation" in wtitle.lower() or "spyder" in wpname.lower():
                        await asyncio.to_thread(bring_window_to_front, wh)
                        wtxt = " | ".join(await asyncio.to_thread(_read_spyder_texts, wh, True)).lower()
                        if ("serial number" in wtxt or "license code" in wtxt) and "forgot my license code" in wtxt:
                            await _log("INFO", f"[Spyder Auto] MQA yêu cầu license -> nhập {effective_license}...")
                            await asyncio.to_thread(_enter_activation_code, wh, effective_license)
                            await asyncio.to_thread(_click_spyder_target, wh, ["Next"], True)
                            await asyncio.sleep(0.8)
                        elif "plugged into your usb port" in wtxt:
                            await asyncio.to_thread(_click_spyder_target, wh, ["Next"], True)
                            await asyncio.sleep(0.6)
                        elif "activation successful" in wtxt or "thank you for activating" in wtxt:
                            await asyncio.to_thread(_click_spyder_target, wh, ["Finish"], True)
                            await asyncio.sleep(0.8)
                        elif "automatically check for software updates" in wtxt or "share calibration data" in wtxt:
                            await asyncio.to_thread(_click_spyder_target, wh, ["No"], True)
                            await asyncio.sleep(0.6)
                        elif "do not launch a second copy" in wtxt:
                            await asyncio.to_thread(_click_spyder_target, wh, ["OK"], True)
                            await asyncio.sleep(0.5)
                mqa_win = next((w for w in wins if "mqa" in w[2].lower() or "display analysis" in w[1].lower()), None)
                if mqa_win is not None:
                    mqa_hwnd = mqa_win[0]
                    break
                await asyncio.sleep(0.8)

        if mqa_hwnd is None:
            await _log("ERROR", "[Spyder Auto] Hết thời gian chờ cửa sổ Spyder X2 MQA.exe bật lên.")
            return {"ok": False, "message": "Không mở được Spyder X2 MQA.exe"}

        await asyncio.to_thread(bring_window_to_front, mqa_hwnd)
        await _log("SUCCESS", f"[Spyder Auto] Đã mở & đưa {mqa_exe.name} lên màn hình chính (HWND={mqa_hwnd}).")

        # 3. Trong Display Analysis -> Tick Gamut, Brightness and Contrast, Color Accuracy -> Begin Tests
        await asyncio.sleep(1.0)
        await _check_controls()
        await _log("INFO", "[Spyder Auto] Đang chọn Gamut, Brightness and Contrast, Color Accuracy -> Begin Tests...")
        for item in ("Gamut", "Brightness and Contrast", "Color Accuracy"):
            await _check_controls()
            await asyncio.to_thread(_ensure_checkbox_checked, mqa_hwnd, item)
            await asyncio.sleep(0.25)
        await asyncio.to_thread(_click_spyder_target, mqa_hwnd, ["Begin Tests", "Begin Test"])

        # 4. Vòng lặp xử lý các màn đo & hộp thoại Save As -> chuyển sang màn Results
        await _log("INFO", "[Spyder Auto] Bắt đầu chạy chuỗi đo màn hình (Gamut -> Brightness -> Color Accuracy 48)...")
        tests_started = False
        results_hwnd: Optional[int] = None
        t_run = time.monotonic()
        while (time.monotonic() - t_run) < 1800.0:
            await _check_controls()
            wins = await asyncio.to_thread(_list_spyder_windows)
            if not wins:
                break

            # Quét tất cả cửa sổ Spyder hiện có: ưu tiên cửa sổ nhỏ/modal (wins[0]) lên front
            win_snapshots: List[Tuple[int, str, str]] = []
            for idx_w, (wh, wtitle, _wpn, _wa) in enumerate(wins):
                wtexts = await asyncio.to_thread(_read_spyder_texts, wh, idx_w == 0)
                win_snapshots.append((wh, wtitle, " | ".join(wtexts).lower()))

            # 4a. Hộp thoại Save As xuất hiện sau khi đo xong
            save_win = next(
                (
                    (wh, wtitle)
                    for wh, wtitle, wj in win_snapshots
                    if wtitle.strip().lower() in ("save as", "save")
                    or ("file name" in wj and "save as type" in wj)
                ),
                None,
            )
            if save_win is not None:
                await _log("INFO", "[Spyder Auto] Phát hiện hộp thoại Save As — đang bấm Save...")
                await asyncio.to_thread(_handle_save_as_dialog, save_win[0])
                tests_started = True
                await asyncio.sleep(1.5)
                continue

            # 4b. Hộp thoại xác nhận ghi đè (nếu có)
            confirm_save = next(
                (wh for wh, _wt, wj in win_snapshots if "already exists" in wj and "replace it" in wj),
                None,
            )
            if confirm_save is not None:
                await asyncio.to_thread(_click_spyder_target, confirm_save, ["Yes"], True)
                await asyncio.sleep(1.0)
                continue

            # 4c. Cửa sổ kết quả MQA (chỉ nhận diện sau khi đã chạy test, KHÔNG nhầm checkbox 'Tone Response' ở màn chọn bài!)
            res_win = (
                next(
                    (
                        wh
                        for wh, _wt, wj in win_snapshots
                        if "select the tests that you wish to perform" not in wj
                        and "begin tests" not in wj
                        and "start test" not in wj
                        and (
                            "monitor rating" in wj
                            or "color gamut of display" in wj
                            or ("print" in wj and "close" in wj and ("reference" in wj or "ntsc" in wj or "srgb" in wj))
                        )
                    ),
                    None,
                )
                if tests_started
                else None
            )
            if res_win is not None:
                results_hwnd = res_win
                await _log("SUCCESS", f"[Spyder Auto] Đã vào màn hình kết quả MQA (HWND={results_hwnd})!")
                break

            hwnd, _title, joined = win_snapshots[0]

            m_bright = _BRIGHTNESS_RE.search(joined)
            if m_bright:
                pct = int(m_bright.group(1))
                ok_br = await asyncio.to_thread(set_display_brightness, pct)
                await _log("INFO", f"[Spyder Auto] Chỉnh độ sáng -> {pct}% ({'WMI OK' if ok_br else 'Không hỗ trợ WMI, bấm tiếp'}) -> bấm Measure...")
                await asyncio.sleep(0.4)
                if not await asyncio.to_thread(_click_spyder_target, hwnd, ["Measure", "OK"], True):
                    await asyncio.to_thread(_send_key, 0x0D)
                tests_started = True
                await asyncio.sleep(1.2)
                continue

            if "select file with measurements" in joined or "spydercheckr-12" in joined:
                await _log("INFO", "[Spyder Auto] Màn hình Color Accuracy — đổi SpyderCheckr-12 -> SpyderCheckr-48 rồi bấm OK...")
                await asyncio.to_thread(_select_spydercheckr_48, hwnd)
                tests_started = True
                await asyncio.sleep(1.5)
                continue

            if "place the sensor on the target" in joined:
                await _log("INFO", "[Spyder Auto] Đặt sensor lên vòng tròn mục tiêu -> bấm OK/Enter...")
                if not await asyncio.to_thread(_click_spyder_target, hwnd, ["OK"], True):
                    await asyncio.to_thread(_send_key, 0x0D)
                tests_started = True
                await asyncio.sleep(1.5)
                continue

            if "start test" in joined:
                await _log("INFO", "[Spyder Auto] Bấm Start Test...")
                await asyncio.to_thread(_click_spyder_target, hwnd, ["Start Test"], True)
                tests_started = True
                await asyncio.sleep(1.2)
                continue

            await asyncio.sleep(1.5)

        saved_shots: List[str] = []
        if results_hwnd is not None:
            saved_shots = await _capture_mqa_results_screenshots(results_hwnd, run_dir, screenshot_cb, _log)
            await _log("SUCCESS", f"[Spyder Auto] Đã hoàn tất đo màu, bấm Save và chụp {len(saved_shots)} ảnh kết quả!")
        else:
            await _log("WARN", "[Spyder Auto] Kết thúc vòng đo nhưng chưa thấy cửa sổ kết quả MQA.")

        await _log("INFO", "[Spyder Auto] Đang đóng Spyder X2 MQA và SpyderUtility...")
        await asyncio.to_thread(_close_mqa_processes, True)

        return {
            "ok": True,
            "message": "Hoàn tất Display Analysis (Gamut + Brightness + Color Accuracy 48)",
            "screenshots": saved_shots,
        }
    except asyncio.CancelledError:
        await _log("WARN", "[Spyder Auto] Đã dừng bài đo màu theo lệnh STOP chung.")
        await asyncio.to_thread(_close_mqa_processes, True)
        raise
    finally:
        await asyncio.to_thread(set_display_brightness, 100)
