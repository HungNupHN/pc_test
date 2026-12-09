"""Windows Power Mode Overlay (Best Performance <-> Energy Saver) & Security UI helper."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import uuid
from typing import Any, Dict, List

IS_WINDOWS = sys.platform == "win32"

# Official Microsoft Windows 10/11 Power Mode Overlay GUIDs
POWER_MODES: Dict[str, str] = {
    "best_power_efficiency": "961cc777-2547-4f9d-8174-7d86181b8a7a",
    "balanced": "00000000-0000-0000-0000-000000000000",
    "best_performance": "ded574b5-45a0-4f42-8737-46345c09c238",
}
POWER_LABELS: Dict[str, str] = {
    "best_power_efficiency": "Energy Saver (Best Power Efficiency)",
    "balanced": "Balanced",
    "best_performance": "Best Performance",
}


def _guid_buffer(guid_str: str):
    return ctypes.create_string_buffer(uuid.UUID(guid_str).bytes_le, 16)


def get_power_mode() -> str:
    """Return 'best_performance', 'balanced', or 'best_power_efficiency'."""
    if not IS_WINDOWS:
        return "best_performance"
    try:
        out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, check=False).stdout.lower()
        if "a1841308-3541-4fab-bc81-f71556f20b4a" in out:
            return "best_power_efficiency"
        if "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c" in out or "e9a42b02-d5df-448d-aa00-03f14749eb61" in out:
            return "best_performance"
    except Exception:
        pass
    try:
        powrprof = ctypes.windll.powrprof
        buf = ctypes.create_string_buffer(16)
        rc = powrprof.PowerGetEffectiveOverlayScheme(buf)
        if rc == 0:
            g_str = str(uuid.UUID(bytes_le=buf.raw)).lower()
            for key, val in POWER_MODES.items():
                if val.lower() == g_str:
                    return key
    except Exception:
        pass
    return "balanced"


def set_power_mode(mode: str, enable_energy_saver: bool = False) -> Dict[str, Any]:
    """Switch between Best Performance and Energy Saver (Best Power Efficiency) on Windows 10/11."""
    if mode not in POWER_MODES:
        return {"ok": False, "message": f"Chế độ không hợp lệ: {mode}"}
    if not IS_WINDOWS:
        return {"ok": True, "mode": mode, "label": POWER_LABELS[mode], "mock": True}

    try:
        # Windows 10/11 Power Mode Overlay requires Balanced base scheme to be active
        subprocess.run(["powercfg", "/setactive", "SCHEME_BALANCED"], capture_output=True, check=False)

        powrprof = ctypes.windll.powrprof
        target_buf = _guid_buffer(POWER_MODES[mode])
        rc = int(powrprof.PowerSetActiveOverlayScheme(target_buf))

        if enable_energy_saver or mode == "best_power_efficiency":
            # Engage Energy Saver on laptops (DC 100%) and Win11 24H2 AC
            subprocess.run(
                ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", "100"],
                capture_output=True,
                check=False,
            )
            subprocess.run(
                ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", "100"],
                capture_output=True,
                check=False,
            )
            subprocess.run(["powercfg", "/setactive", "SCHEME_CURRENT"], capture_output=True, check=False)
        else:
            # Restore standard Energy Saver thresholds (DC 20%, AC 0% off)
            subprocess.run(
                ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", "20"],
                capture_output=True,
                check=False,
            )
            subprocess.run(
                ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", "0"],
                capture_output=True,
                check=False,
            )
            subprocess.run(["powercfg", "/setactive", "SCHEME_CURRENT"], capture_output=True, check=False)

        verified = get_power_mode()
        return {
            "ok": rc == 0,
            "requested_mode": mode,
            "active_mode": verified,
            "label": POWER_LABELS.get(verified, verified),
            "code": rc,
        }
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


def _format_timeout_label(seconds: Optional[int]) -> str:
    if seconds is None:
        return "Không rõ"
    if seconds <= 0:
        return "Never (Không tắt)"
    if seconds < 60:
        return f"{seconds} giây"
    mins, rem = divmod(seconds, 60)
    if rem == 0:
        return f"{mins} phút"
    return f"{mins}m {rem}s"


def _query_powercfg_ac_dc(subgroup: str, setting: str) -> tuple[Optional[int], Optional[int]]:
    """Parse Current AC/DC Power Setting Index (seconds) from `powercfg /query SCHEME_CURRENT`."""
    import re

    out = subprocess.run(
        ["powercfg", "/query", "SCHEME_CURRENT", subgroup, setting],
        capture_output=True,
        text=True,
        check=False,
    ).stdout or ""
    ac_m = re.search(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
    dc_m = re.search(r"Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
    ac_sec = int(ac_m.group(1), 16) if ac_m else None
    dc_sec = int(dc_m.group(1), 16) if dc_m else None
    return ac_sec, dc_sec


def get_power_timeouts() -> Dict[str, Any]:
    """Return Windows Screen Off (VIDEOIDLE) and Sleep (STANDBYIDLE) timeouts for Battery (DC) & Plugged in (AC)."""
    if not IS_WINDOWS:
        return {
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
    try:
        sc_ac, sc_dc = _query_powercfg_ac_dc("SUB_VIDEO", "VIDEOIDLE")
        sl_ac, sl_dc = _query_powercfg_ac_dc("SUB_SLEEP", "STANDBYIDLE")
        vals = [sc_ac, sc_dc, sl_ac, sl_dc]
        all_never = all(v == 0 for v in vals)
        return {
            "screen_ac_sec": sc_ac,
            "screen_dc_sec": sc_dc,
            "sleep_ac_sec": sl_ac,
            "sleep_dc_sec": sl_dc,
            "screen_ac_label": _format_timeout_label(sc_ac),
            "screen_dc_label": _format_timeout_label(sc_dc),
            "sleep_ac_label": _format_timeout_label(sl_ac),
            "sleep_dc_label": _format_timeout_label(sl_dc),
            "all_never": all_never,
        }
    except Exception:
        return {
            "screen_ac_sec": None,
            "screen_dc_sec": None,
            "sleep_ac_sec": None,
            "sleep_dc_sec": None,
            "screen_ac_label": "Không rõ",
            "screen_dc_label": "Không rõ",
            "sleep_ac_label": "Không rõ",
            "sleep_dc_label": "Không rõ",
            "all_never": False,
        }


def disable_sleep_and_screen_off() -> Dict[str, Any]:
    """Set Screen Off and Sleep timeouts to 0 (Never) for both Battery (DC) and Plugged in (AC)."""
    if not IS_WINDOWS:
        return {
            "ok": True,
            "timeouts": {
                "screen_ac_sec": 0,
                "screen_dc_sec": 0,
                "sleep_ac_sec": 0,
                "sleep_dc_sec": 0,
                "screen_ac_label": "Never (Không tắt)",
                "screen_dc_label": "Never (Không tắt)",
                "sleep_ac_label": "Never (Không tắt)",
                "sleep_dc_label": "Never (Không tắt)",
                "all_never": True,
            },
            "message": "[Mock] Đã tắt tự tắt màn hình & Sleep cho cả Battery và Plug-in.",
        }
    try:
        cmds = [
            ["powercfg", "/change", "monitor-timeout-ac", "0"],
            ["powercfg", "/change", "monitor-timeout-dc", "0"],
            ["powercfg", "/change", "standby-timeout-ac", "0"],
            ["powercfg", "/change", "standby-timeout-dc", "0"],
            ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_VIDEO", "VIDEOIDLE", "0"],
            ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_VIDEO", "VIDEOIDLE", "0"],
            ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE", "0"],
            ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE", "0"],
            ["powercfg", "/setactive", "SCHEME_CURRENT"],
        ]
        for cmd in cmds:
            subprocess.run(cmd, capture_output=True, check=False)

        after = get_power_timeouts()
        ok = bool(after.get("all_never"))
        msg = (
            "Đã tắt tự tắt màn hình & Sleep (Never) cho cả Pin (Battery) và Cắm sạc (Plug-in)."
            if ok
            else "Đã gửi lệnh tắt Screen Off & Sleep nhưng một số mục chưa chuyển về 0 (cần quyền Admin)."
        )
        return {"ok": ok, "timeouts": after, "message": msg}
    except Exception as exc:
        return {"ok": False, "timeouts": get_power_timeouts(), "message": str(exc)}


def get_antivirus_products() -> List[Dict[str, Any]]:
    """Query Windows SecurityCenter2 for installed Antivirus (Defender, McAfee, Kaspersky, etc.)."""
    if not IS_WINDOWS:
        return [{"name": "Windows Defender (Mock)", "enabled": True, "is_defender": True}]
    try:
        import wmi

        sc = wmi.WMI(namespace="root\\SecurityCenter2")
        items = []
        for av in sc.AntiVirusProduct():
            name = str(getattr(av, "displayName", "Unknown AV"))
            state = int(getattr(av, "productState", 0) or 0)
            enabled = ((state >> 12) & 0xF) == 1
            items.append(
                {
                    "name": name,
                    "enabled": enabled,
                    "is_defender": "defender" in name.lower(),
                    "product_state_hex": hex(state),
                }
            )
        return items or [{"name": "Windows Defender", "enabled": True, "is_defender": True}]
    except Exception:
        return [{"name": "Unknown Antivirus", "enabled": True, "is_defender": False}]


def add_defender_exclusion(folder) -> Dict[str, Any]:
    """Kept for API compatibility; recommend using open_windows_security() directly."""
    return {"ok": False, "message": "Vui lòng bấm 'Mở App Security' để tắt quét trực tiếp."}


def open_windows_security() -> Dict[str, Any]:
    """Open Windows Security -> Virus & threat protection natively via ShellExecuteW (os.startfile)."""
    if not IS_WINDOWS:
        return {"ok": True, "message": "[Mock] Opened Windows Security UI"}
    try:
        os.startfile("windowsdefender://threatsettings")
        return {"ok": True, "message": "Đã mở Windows Security (Virus & threat protection)."}
    except Exception:
        try:
            os.startfile("windowsdefender:")
            return {"ok": True, "message": "Đã mở Windows Security."}
        except Exception as exc:
            return {"ok": False, "message": f"Không mở được Windows Security: {exc}"}


def is_admin() -> bool:
    """Check if current process has Administrator privileges."""
    if not IS_WINDOWS:
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_uac_status() -> Dict[str, Any]:
    """Read official Windows UAC settings from Policies\\System."""
    if not IS_WINDOWS:
        return {"enabled": True, "level": "Default (Mock)", "consent_admin": 5}
    try:
        import winreg

        key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as k:
            enable_lua, _ = winreg.QueryValueEx(k, "EnableLUA")
            consent, _ = winreg.QueryValueEx(k, "ConsentPromptBehaviorAdmin")
        levels = {
            0: "Never Notify (Tắt nhắc)",
            2: "Always Notify (Cao nhất)",
            5: "Default (Mặc định Win11)",
        }
        return {
            "enabled": bool(enable_lua),
            "consent_admin": int(consent),
            "level": levels.get(int(consent), f"Custom ({consent})"),
        }
    except Exception:
        return {"enabled": True, "level": "Unknown", "consent_admin": -1}


def check_all_access(project_root) -> Dict[str, Any]:
    """Verify Admin elevation, local disk write access, Power API, and WMI access."""
    admin_ok = is_admin()
    uac = get_uac_status()

    # Check write permission to runs/
    write_ok = False
    try:
        probe_file = project_root / "runs" / ".access_probe"
        probe_file.parent.mkdir(parents=True, exist_ok=True)
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        write_ok = True
    except Exception:
        write_ok = False

    # Check WMI access
    wmi_ok = True
    if IS_WINDOWS:
        try:
            import wmi

            _ = list(wmi.WMI().Win32_OperatingSystem())
        except Exception:
            wmi_ok = False

    power_ok = bool(get_power_mode())
    all_ok = admin_ok and write_ok and wmi_ok and power_ok

    return {
        "all_ok": all_ok,
        "is_admin": admin_ok,
        "write_runs_ok": write_ok,
        "wmi_ok": wmi_ok,
        "power_api_ok": power_ok,
        "uac": uac,
    }


def open_uac_settings() -> Dict[str, Any]:
    """Open official Windows User Account Control Settings UI."""
    if not IS_WINDOWS:
        return {"ok": True, "message": "[Mock] Opened UserAccountControlSettings.exe"}
    try:
        subprocess.Popen(["UserAccountControlSettings.exe"])
        return {"ok": True, "message": "Đã mở User Account Control Settings trên Windows."}
    except Exception as exc:
        return {"ok": False, "message": f"Không mở được UAC Settings: {exc}"}


def relaunch_as_admin(project_root) -> Dict[str, Any]:
    """Trigger standard Windows UAC 'runas' prompt to relaunch BenchLab Pro with Admin privileges."""
    if not IS_WINDOWS:
        return {"ok": True, "message": "[Mock] Relaunched with Admin privileges"}
    if is_admin():
        return {"ok": True, "already_admin": True, "message": "BenchLab Pro đang chạy sẵn với quyền Administrator."}
    try:
        if getattr(sys, "frozen", False):
            params = "--remote --headless"
        else:
            params = f'"{project_root / "main.py"}" --remote --headless'
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, str(project_root), 1
        )
        if rc <= 32:
            return {"ok": False, "message": f"Người dùng hủy hoặc ShellExecuteW lỗi ({rc})."}
        return {"ok": True, "relaunching": True, "message": "Đã gửi yêu cầu nâng quyền Admin (kiểm tra bảng UAC trên màn hình Windows)."}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}
