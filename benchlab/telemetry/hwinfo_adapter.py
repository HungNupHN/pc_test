"""HWiNFO64 Portable Auto-CSV Telemetry Adapter (Primary)."""

from __future__ import annotations

import configparser
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from benchlab.telemetry.base import ITelemetryAdapter, TelemetryFrame
from benchlab.telemetry.csv_normalizer import SensorMapper, parse_csv_tail_row

IS_WINDOWS = sys.platform == "win32"


class HWiNFOAdapter(ITelemetryAdapter):
    """Configures HWiNFO64.INI, runs Sensors-only Auto-CSV, and tails live samples without pandas."""

    def __init__(self, hwinfo_exe: Path) -> None:
        self.hwinfo_exe = hwinfo_exe
        self.ini_path = hwinfo_exe.with_name("HWiNFO64.INI")
        self._proc: Optional[subprocess.Popen] = None
        self._csv_path: Optional[Path] = None
        self._start_mono = 0.0
        self._mapper = SensorMapper()

    def configure_ini(self, poll_ms: int = 500) -> None:
        """Enforce non-interactive Sensors-only mode and dot decimal separator (avoids Vietnamese locale bug)."""
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.optionxform = str  # preserve case
        if self.ini_path.exists():
            cfg.read(self.ini_path, encoding="cp1252")

        if not cfg.has_section("Settings"):
            cfg.add_section("Settings")

        overrides = {
            "SensorsSM": "1",
            "SensorsOnly": "1",
            "OpenSystemSummary": "0",
            "MinimalizeMainWnd": "1",
            "MinimalizeSensors": "1",
            "MinimalizeSensorsClose": "1",
            "ShowWelcomeAndProgress": "0",
            "ValidateWindowPositions": "0",
            "AutoUpdate": "0",
            "PollPeriod": str(poll_ms),
            "DecimalSeparator": ".",
            "LogFormat": "0",
        }
        for k, v in overrides.items():
            cfg.set("Settings", k, v)

        try:
            with self.ini_path.open("w", encoding="cp1252") as f:
                cfg.write(f, space_around_delimiters=False)
        except (PermissionError, OSError):
            pass

        if IS_WINDOWS:
            try:
                import winreg

                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\HWiNFO64") as key:
                    for name, val in (
                        ("SensorsSM", 1),
                        ("SensorsOnly", 1),
                        ("SensorOnly", 1),
                        ("SummaryOnly", 0),
                        ("ShowWelcome", 0),
                        ("AutoUpdate", 0),
                        ("MinimizeMainWindow", 1),
                        ("MinimizeSensors", 1),
                        ("PollPeriod", int(poll_ms)),
                    ):
                        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, val)
                    try:
                        winreg.DeleteValue(key, "DecimalSeparator")
                    except FileNotFoundError:
                        pass
                # Exact HWiNFO64 v8.52 Registry keys: Ctrl+Alt+Shift+F9 (HOTKEYF=0x07 << 16 | VK_F9=0x78)
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\HWiNFO64\Sensors") as skey:
                    winreg.SetValueEx(skey, "AutoLoggingHotKey", 0, winreg.REG_DWORD, 0x00070078)
                    winreg.SetValueEx(skey, "LoggingWriteDirect", 0, winreg.REG_DWORD, 1)
            except Exception:
                pass

    def _send_f24_hotkey(self) -> None:
        """Trigger Ctrl+Alt+Shift+F9 via Win32 SendInput to toggle HWiNFO64 Logging."""
        if not IS_WINDOWS:
            return
        try:
            import ctypes

            class KEYBDINPUT(ctypes.Structure):
                _fields_ = (
                    ("wVk", ctypes.c_ushort),
                    ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_ulonglong),
                )

            class _INPUT_UNION(ctypes.Union):
                _fields_ = (("ki", KEYBDINPUT), ("padding", ctypes.c_ubyte * 32))

            class INPUT(ctypes.Structure):
                _fields_ = (("type", ctypes.c_ulong), ("union", _INPUT_UNION))

            KEYEVENTF_KEYUP = 0x0002
            keys = ((0x11, 0x1D), (0x12, 0x38), (0x10, 0x2A), (0x78, 0x43))  # Ctrl, Alt, Shift, F9

            def _send(vk: int, sc: int, flags: int) -> None:
                inp = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=sc, dwFlags=flags)))
                ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

            for vk, sc in keys:
                _send(vk, sc, 0)
                time.sleep(0.02)
            time.sleep(0.08)
            for vk, sc in reversed(keys):
                _send(vk, sc, KEYEVENTF_KEYUP)
                time.sleep(0.02)
        except Exception:
            pass

    def _click_splash_start(self) -> bool:
        """Click the 'Start' button on HWiNFO64's initial splash/welcome dialog if shown."""
        if not IS_WINDOWS:
            return False
        try:
            import win32con
            import win32gui

            clicked = False

            def _win_cb(hwnd: int, _lp: int) -> bool:
                nonlocal clicked
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = win32gui.GetWindowText(hwnd) or ""
                if "HWiNFO" in title and "Sensor Status" not in title:
                    def _btn_cb(chwnd: int, _clp: int) -> bool:
                        nonlocal clicked
                        txt = (win32gui.GetWindowText(chwnd) or "").replace("&", "").strip().lower()
                        if txt == "start":
                            win32gui.PostMessage(chwnd, win32con.BM_CLICK, 0, 0)
                            clicked = True
                            return False
                        return True

                    win32gui.EnumChildWindows(hwnd, _btn_cb, 0)
                    if clicked:
                        return False
                return True

            win32gui.EnumWindows(_win_cb, 0)
            return clicked
        except Exception:
            return False

    def _find_sensor_window(self) -> Optional[int]:
        if not IS_WINDOWS:
            return None
        try:
            import win32gui

            found: list[int] = []

            def _cb(hwnd: int, _lp: int) -> bool:
                if win32gui.IsWindowVisible(hwnd) or True:
                    title = win32gui.GetWindowText(hwnd) or ""
                    if "HWiNFO" in title and "Sensor Status" in title:
                        found.append(hwnd)
                        return False
                return True

            win32gui.EnumWindows(_cb, 0)
            return found[0] if found else None
        except Exception:
            return None

    def _ps_uia_click(self, win_substr: str, btn_substr: str) -> bool:
        """Use built-in Windows .NET UIAutomationClient via PowerShell to click owner-drawn/toolbar buttons."""
        if not IS_WINDOWS:
            return False
        ps = (
            "Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes; "
            "$root = [System.Windows.Automation.AutomationElement]::RootElement; "
            "$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, "
            "[System.Windows.Automation.Condition]::TrueCondition); "
            "foreach ($w in $wins) { "
            f"  if ($w.Current.Name -like '*{win_substr}*') {{ "
            "    $btns = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, "
            "      [System.Windows.Automation.Condition]::TrueCondition); "
            "    foreach ($b in $btns) { "
            f"      if ($b.Current.Name -like '*{btn_substr}*') {{ "
            "        $p = $null; "
            "        if ($b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { "
            "          $p.Invoke(); exit 0 "
            "        } "
            "      } "
            "    } "
            "  } "
            "} exit 1"
        )
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
            )
            return r.returncode == 0
        except Exception:
            return False

    def _click_logging_button(self, sensor_hwnd: int, target_text: str) -> bool:
        try:
            import win32con
            import win32gui

            clicked = False

            def _child_cb(chwnd: int, _lp: int) -> bool:
                nonlocal clicked
                txt = (win32gui.GetWindowText(chwnd) or "").strip()
                if target_text.lower() in txt.lower():
                    win32gui.PostMessage(chwnd, win32con.BM_CLICK, 0, 0)
                    clicked = True
                    return False
                return True

            win32gui.EnumChildWindows(sensor_hwnd, _child_cb, 0)
            if clicked:
                return True
        except Exception:
            pass
        return self._ps_uia_click("Sensor Status", target_text)

    def _fill_save_as_dialog(self, csv_path: Path, timeout_sec: float = 4.0) -> bool:
        try:
            import win32con
            import win32gui

            deadline = time.monotonic() + timeout_sec
            while time.monotonic() < deadline:
                dlg_hwnd = None

                def _find_dlg(hwnd: int, _lp: int) -> bool:
                    nonlocal dlg_hwnd
                    if not win32gui.IsWindowVisible(hwnd):
                        return True
                    cls = win32gui.GetClassName(hwnd) or ""
                    title = (win32gui.GetWindowText(hwnd) or "").lower()
                    if cls == "#32770" and ("log" in title or "save" in title or "lưu" in title or "tên" in title):
                        dlg_hwnd = hwnd
                        return False
                    return True

                win32gui.EnumWindows(_find_dlg, 0)
                if dlg_hwnd:
                    edit_hwnd = None

                    def _find_edit(chwnd: int, _lp: int) -> bool:
                        nonlocal edit_hwnd
                        if (win32gui.GetClassName(chwnd) or "").lower() == "edit":
                            edit_hwnd = chwnd
                            return False
                        return True

                    win32gui.EnumChildWindows(dlg_hwnd, _find_edit, 0)
                    if edit_hwnd:
                        win32gui.SendMessage(edit_hwnd, win32con.WM_SETTEXT, 0, str(csv_path))
                        time.sleep(0.15)
                        # Click Save (IDOK = 1) or send Return
                        ok_btn = win32gui.GetDlgItem(dlg_hwnd, win32con.IDOK)
                        if ok_btn:
                            win32gui.PostMessage(ok_btn, win32con.BM_CLICK, 0, 0)
                        else:
                            win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                        return True
                time.sleep(0.2)
        except Exception:
            pass
        return False

    def launch_background(self, poll_ms: int = 500) -> bool:
        """Start HWiNFO64 in background Sensors-only mode, pass Start splash, and minimize."""
        if not IS_WINDOWS or not self.hwinfo_exe.exists():
            return False
        if self._find_sensor_window() is not None:
            return True

        self.configure_ini(poll_ms=poll_ms)
        # IMPORTANT: Never pass CLI flags (-l) to HWiNFO64 Free (triggers "Pro only" popup)
        cmd = [str(self.hwinfo_exe)]
        try:
            self._proc = subprocess.Popen(cmd, cwd=str(self.hwinfo_exe.parent))
        except OSError as exc:
            if getattr(exc, "winerror", None) == 740:
                import ctypes

                rc = ctypes.windll.shell32.ShellExecuteW(
                    None,
                    "runas",
                    str(self.hwinfo_exe),
                    "",
                    str(self.hwinfo_exe.parent),
                    1,
                )
                if rc <= 32:
                    raise RuntimeError(f"ShellExecuteW(runas) HWiNFO64 thất bại (code={rc})") from exc
                self._proc = None
            else:
                raise
        self._start_mono = time.monotonic()

        sensor_hwnd = None
        deadline = time.monotonic() + 18.0
        splash_clicked = False
        while time.monotonic() < deadline:
            sensor_hwnd = self._find_sensor_window()
            if sensor_hwnd:
                break
            if not splash_clicked:
                splash_clicked = self._click_splash_start()
            time.sleep(0.35)

        if sensor_hwnd:
            # Give HWiNFO64 time to finish scanning all sensors & register hotkey hook
            time.sleep(3.5)
            try:
                import win32con
                import win32gui

                win32gui.ShowWindow(sensor_hwnd, win32con.SW_MINIMIZE)
            except Exception:
                pass
            return True
        return False

    def start_logging(self, csv_path: Path, poll_ms: int = 500) -> bool:
        """Trigger F11 hotkey on running HWiNFO64 (even in tray) to record 1 CSV for the benchmark."""
        if not IS_WINDOWS or not self.hwinfo_exe.exists():
            return False

        self._csv_path = csv_path
        self._session_start_epoch = time.time()
        csv_path.parent.mkdir(parents=True, exist_ok=True)

        sensor_hwnd = self._find_sensor_window()
        if sensor_hwnd:
            try:
                import win32con
                import win32gui

                win32gui.ShowWindow(sensor_hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(sensor_hwnd)
            except Exception:
                pass
            time.sleep(0.25)

        # Send F11 globally (works even when HWiNFO64 Sensor Status is minimized to tray)
        self._send_f24_hotkey()
        self._fill_save_as_dialog(csv_path, timeout_sec=4.0)

        if sensor_hwnd:
            try:
                import win32con
                import win32gui

                win32gui.ShowWindow(sensor_hwnd, win32con.SW_MINIMIZE)
            except Exception:
                pass

        time.sleep(0.6)
        if csv_path.exists() or self._find_newest_hwinfo_csv() is not None:
            return True
        if sensor_hwnd and self._click_logging_button(sensor_hwnd, "Logging Start"):
            self._fill_save_as_dialog(csv_path, timeout_sec=3.0)
            time.sleep(0.6)
            return csv_path.exists() or self._find_newest_hwinfo_csv() is not None

        return csv_path.exists() or self._read_shm_sensors() is not None

    def stop_logging(self) -> None:
        """Stop active CSV logging via F11 hotkey without closing HWiNFO64, then move CSV to run folder."""
        if not IS_WINDOWS:
            return
        sensor_hwnd = self._find_sensor_window()
        if sensor_hwnd:
            try:
                import win32con
                import win32gui

                win32gui.ShowWindow(sensor_hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(sensor_hwnd)
            except Exception:
                pass
            time.sleep(0.2)
        self._send_f24_hotkey()
        time.sleep(0.5)
        if sensor_hwnd:
            try:
                import win32con
                import win32gui

                win32gui.ShowWindow(sensor_hwnd, win32con.SW_MINIMIZE)
            except Exception:
                pass
        try:
            self._collect_latest_hwinfo_csv()
        except Exception:
            pass
        self._csv_path = None

    def start_session(self, csv_path: Path, poll_ms: int = 500) -> bool:
        if not self.launch_background(poll_ms=poll_ms):
            return False
        return self.start_logging(csv_path, poll_ms=poll_ms)

        # Fallback: UIA or Shared Memory
        if self._try_uia_start_logging():
            self._fill_save_as_dialog(csv_path, timeout_sec=3.0)
            return True
        return csv_path.exists() or self._read_shm_sensors() is not None

    def _try_uia_start_logging(self) -> bool:
        try:
            import uiautomation as auto

            win = auto.WindowControl(searchDepth=2, RegexName="HWiNFO.*Sensor Status.*")
            if not win.Exists(2, 0.2):
                return False
            btn = win.ButtonControl(RegexName=".*Logging Start.*")
            if btn.Exists(1, 0.2):
                btn.Click()
                return True
        except Exception:
            pass
        return False

    def _read_shm_sensors(self) -> Optional[dict]:
        """Read live sensors from HWiNFO64 Shared Memory (Global\\HWiNFO_SENS_SM2) if available."""
        if not IS_WINDOWS:
            return None
        import mmap
        import struct

        for shm_name in ("Global\\HWiNFO_SENS_SM2", "Local\\HWiNFO_SENS_SM2"):
            try:
                mm = mmap.mmap(-1, 4096, tagname=shm_name, access=mmap.ACCESS_READ)
            except Exception:
                continue
            try:
                hdr = mm[:44]
                sig, _ver, _rev, _poll_time, s_off, s_sz, s_cnt, r_off, r_sz, r_cnt = struct.unpack("<4sIIqIIIIII", hdr)
                if sig != b"HWiS" or r_cnt == 0 or r_sz < 268:
                    continue
                total_sz = max(s_off + s_sz * s_cnt, r_off + r_sz * r_cnt)
                mm.close()
                mm = mmap.mmap(-1, total_sz, tagname=shm_name, access=mmap.ACCESS_READ)

                headers = []
                values = []
                for i in range(r_cnt):
                    base = r_off + i * r_sz
                    rec = mm[base : base + r_sz]
                    if len(rec) < 268:
                        continue
                    label = rec[8:136].split(b"\x00", 1)[0].decode("cp1252", errors="replace").strip()
                    unit = rec[264:280].split(b"\x00", 1)[0].decode("cp1252", errors="replace").strip() if len(rec) >= 280 else ""
                    val = struct.unpack("<d", rec[r_sz - 32 : r_sz - 24])[0] if r_sz >= 300 else struct.unpack("<d", rec[280:288])[0] if len(rec) >= 288 else 0.0
                    col = f"{label} [{unit}]" if unit else label
                    headers.append(col)
                    values.append(str(val))

                matched, _ = self._mapper.match_headers(headers)
                if not matched:
                    return None
                from benchlab.telemetry.csv_normalizer import parse_sensor_value

                return {
                    key: parse_sensor_value(values[idx], key, hname)
                    for key, (idx, hname) in matched.items()
                    if idx < len(values)
                }
            except Exception:
                pass
            finally:
                try:
                    mm.close()
                except Exception:
                    pass
        return None

    def read_latest_frame(self) -> Optional[TelemetryFrame]:
        mapped = None
        live_csv = self._csv_path if (self._csv_path and self._csv_path.exists()) else self._find_newest_hwinfo_csv()
        if live_csv and live_csv.exists():
            mapped = parse_csv_tail_row(live_csv, self._mapper)
        if not mapped:
            mapped = self._read_shm_sensors()
        if not mapped:
            return None
        return TelemetryFrame(
            timestamp_ms=int(time.time() * 1000),
            elapsed_sec=round(time.monotonic() - self._start_mono, 2),
            profile="hwinfo_live",
            cpu_temp_c=mapped.get("cpu_temp_c", 0.0),
            cpu_power_w=mapped.get("cpu_power_w", 0.0),
            cpu_eff_clock_mhz=mapped.get("cpu_eff_clock_mhz", 0.0),
            cpu_usage_pct=mapped.get("cpu_usage_pct", 0.0),
            gpu_temp_c=mapped.get("gpu_temp_c", 0.0),
            gpu_hotspot_c=mapped.get("gpu_hotspot_c", 0.0),
            gpu_power_w=mapped.get("gpu_power_w", 0.0),
            gpu_clock_mhz=mapped.get("gpu_clock_mhz", 0.0),
            gpu_usage_pct=mapped.get("gpu_usage_pct", 0.0),
            ssd_temp_c=mapped.get("ssd_temp_c", 0.0),
            ram_used_gb=mapped.get("ram_used_gb", 0.0),
            throttle_cpu_thermal=int(mapped.get("throttle_cpu_thermal", 0)),
            throttle_cpu_pl=int(mapped.get("throttle_cpu_pl", 0)),
            throttle_cpu_edp=int(mapped.get("throttle_cpu_edp", 0)),
            throttle_gpu_thermal=int(mapped.get("throttle_gpu_thermal", 0)),
            throttle_gpu_power=int(mapped.get("throttle_gpu_power", 0)),
        )

    def _find_newest_hwinfo_csv(self) -> Optional[Path]:
        since = getattr(self, "_session_start_epoch", 0.0) - 2.0
        search_dirs = [
            self.hwinfo_exe.parent,
            Path.home() / "Documents",
            Path.home() / "Desktop",
            Path.cwd(),
        ]
        newest: Optional[Path] = None
        newest_mtime = 0.0
        for d in search_dirs:
            if not d.exists():
                continue
            for f in d.glob("*.csv"):
                try:
                    mt = f.stat().st_mtime
                    if mt >= since and mt > newest_mtime and f.stat().st_size > 64:
                        newest = f
                        newest_mtime = mt
                except OSError:
                    pass
        return newest

    def _collect_latest_hwinfo_csv(self) -> None:
        """If HWiNFO64 wrote to its default folder, move & rename the newest CSV to self._csv_path."""
        if not self._csv_path:
            return
        if self._csv_path.exists() and self._csv_path.stat().st_size > 64:
            return
        newest = self._find_newest_hwinfo_csv()
        if newest is not None and newest.resolve() != self._csv_path.resolve():
            import shutil

            self._csv_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(newest), str(self._csv_path))

    def stop_session(self) -> None:
        if IS_WINDOWS:
            self._send_f24_hotkey()
            sensor_hwnd = self._find_sensor_window()
            if sensor_hwnd:
                self._click_logging_button(sensor_hwnd, "Logging Stop")
            time.sleep(0.4)
        if self._proc:
            if IS_WINDOWS and self._proc.poll() is None:
                try:
                    import win32con
                    import win32gui
                    import win32process

                    target_pid = self._proc.pid

                    def _close_cb(hwnd: int, _lparam: int) -> bool:
                        _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        if pid == target_pid:
                            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                        return True

                    win32gui.EnumWindows(_close_cb, 0)
                    self._proc.wait(timeout=4.0)
                except Exception:
                    pass
            if self._proc.poll() is None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=2.0)
                except Exception:
                    pass
            if self._proc.poll() is None:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if IS_WINDOWS and self._csv_path is not None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/IM", "HWiNFO64.exe"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
            except Exception:
                pass
            try:
                self._collect_latest_hwinfo_csv()
            except Exception:
                pass
