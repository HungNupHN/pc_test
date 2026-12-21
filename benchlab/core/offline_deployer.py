"""Offline Game & Silent App Deployer (ported from HungNupHN/game_copy into BenchLab Pro).

Supports:
  1. Steam Games: scans steamapps/*.acf + common/<installdir>, copies manifests & game folders.
  2. Riot Games: scans League of Legends / VALORANT, copies & patches product_settings.yaml.
  3. Delta Force (Garena): scans & copies Delta Force folder.
  4. Silent App Installer: scans .exe/.msi and executes sequential silent installs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from benchlab.core.paths import get_app_root

IS_WINDOWS = sys.platform == "win32"
COPY_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB chunks for fast I/O & responsive cancel
PROJECT_ROOT = get_app_root()
CONFIG_FILE = PROJECT_ROOT / "config" / "offline_deployer.json"

DEFAULT_OFFLINE_CONFIG: Dict[str, str] = {
    "steam_source": "D:/test/Steam",
    "steam_dest": "C:/Program Files (x86)/Steam",
    "riot_source": "D:/test/Riot Games",
    "riot_dest": "C:/Riot Games",
    "delta_source": "D:/test/Delta Force",
    "delta_dest": "C:/Delta Force",
    "copy_source": "",
    "copy_dest": "",
    "app_source": "",
}


def list_remote_directory(path_str: str = "", mock_mode: bool = False) -> Dict[str, Any]:
    """List Windows drives (when path empty) or subdirectories & preview files for Remote Folder Browser."""
    raw = (path_str or "").strip()
    if mock_mode or not IS_WINDOWS:
        if not raw:
            return {
                "path": "",
                "parent": None,
                "is_drives": True,
                "entries": [
                    {"name": "C:\\", "path": "C:/", "kind": "drive", "detail": "210 GB trống / 476 GB"},
                    {"name": "D:\\", "path": "D:/", "kind": "drive", "detail": "540 GB trống / 931 GB"},
                ],
            }
        norm = raw.replace("\\", "/").rstrip("/")
        if norm.upper() == "D:":
            return {
                "path": "D:/",
                "parent": "",
                "is_drives": False,
                "entries": [
                    {"name": "test", "path": "D:/test", "kind": "dir", "detail": "Thư mục"},
                    {"name": "Installers", "path": "D:/Installers", "kind": "dir", "detail": "Thư mục"},
                ],
            }
        if norm.lower() == "d:/test":
            return {
                "path": "D:/test",
                "parent": "D:/",
                "is_drives": False,
                "entries": [
                    {"name": "Steam", "path": "D:/test/Steam", "kind": "dir", "detail": "Thư mục"},
                    {"name": "Riot Games", "path": "D:/test/Riot Games", "kind": "dir", "detail": "Thư mục"},
                    {"name": "Delta Force", "path": "D:/test/Delta Force", "kind": "dir", "detail": "Thư mục"},
                ],
            }
        return {
            "path": norm,
            "parent": str(Path(norm).parent).replace("\\", "/") if "/" in norm else "",
            "is_drives": False,
            "entries": [
                {"name": "setup_example.exe", "path": f"{norm}/setup_example.exe", "kind": "file", "detail": "24.5 MB"},
            ],
        }

    if not raw:
        entries: List[Dict[str, str]] = []
        try:
            import psutil

            seen: set[str] = set()
            for part in psutil.disk_partitions(all=False):
                dev = part.device
                if dev in seen or not os.path.exists(dev):
                    continue
                seen.add(dev)
                detail = part.fstype or "Drive"
                try:
                    usage = shutil.disk_usage(dev)
                    detail = f"{format_bytes(usage.free)} trống / {format_bytes(usage.total)}"
                except OSError:
                    pass
                entries.append({
                    "name": dev,
                    "path": dev.replace("\\", "/"),
                    "kind": "drive",
                    "detail": detail,
                })
        except Exception:
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                drv = f"{letter}:\\"
                if os.path.exists(drv):
                    entries.append({"name": drv, "path": f"{letter}:/", "kind": "drive", "detail": "Drive"})
        return {"path": "", "parent": None, "is_drives": True, "entries": entries}

    target = Path(raw)
    if not target.exists() or not target.is_dir():
        return {"path": raw, "parent": "", "is_drives": False, "entries": [], "error": f"Không truy cập được: {raw}"}

    # Determine parent (if at drive root like D:\ -> parent is "" to return to drives list)
    parent_path = str(target.parent)
    if target.resolve() == target.parent.resolve():
        parent_str = ""
    else:
        parent_str = parent_path.replace("\\", "/")

    dirs: List[Dict[str, str]] = []
    files: List[Dict[str, str]] = []
    try:
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if item.is_dir():
                dirs.append({
                    "name": item.name,
                    "path": str(item).replace("\\", "/"),
                    "kind": "dir",
                    "detail": "Thư mục",
                })
            elif len(files) < 60 and item.suffix.lower() in (".exe", ".msi", ".acf", ".zip", ".7z", ".rar"):
                try:
                    sz = format_bytes(item.stat().st_size)
                except OSError:
                    sz = ""
                files.append({
                    "name": item.name,
                    "path": str(item).replace("\\", "/"),
                    "kind": "file",
                    "detail": sz,
                })
    except PermissionError:
        return {"path": str(target).replace("\\", "/"), "parent": parent_str, "is_drives": False, "entries": [], "error": "Không có quyền đọc thư mục này."}

    return {
        "path": str(target).replace("\\", "/"),
        "parent": parent_str,
        "is_drives": False,
        "entries": dirs + files,
    }


def to_forward_slashes(path: Any) -> str:
    return str(path).replace("\\", "/")


def format_bytes(num_bytes: int) -> str:
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.0f} {unit}" if unit in ("B", "KB") else f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{val:.2f} GB"


def format_speed(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return "0.0 MB/s"
    mb_s = bytes_per_sec / (1024.0 * 1024.0)
    if mb_s >= 0.1:
        return f"{mb_s:.1f} MB/s"
    return f"{bytes_per_sec / 1024.0:.1f} KB/s"


def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 86400 * 7:
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def get_dir_size(path: Path, cancel_event: Optional[threading.Event] = None) -> int:
    total = 0
    try:
        if not path.exists():
            return 0
        if path.is_file():
            return path.stat().st_size
        for root, _dirs, files in os.walk(path):
            if cancel_event and cancel_event.is_set():
                break
            for fname in files:
                fp = os.path.join(root, fname)
                try:
                    if not os.path.islink(fp):
                        total += os.path.getsize(fp)
                except OSError:
                    continue
    except Exception:
        pass
    return total


class SpeedTracker:
    def __init__(self, window_seconds: float = 1.5) -> None:
        self.window_seconds = window_seconds
        self.samples: List[Tuple[float, int]] = []
        self._lock = threading.Lock()

    def add_sample(self, total_bytes: int) -> None:
        now = time.time()
        with self._lock:
            self.samples.append((now, total_bytes))
            cutoff = now - self.window_seconds
            while len(self.samples) > 2 and self.samples[0][0] < cutoff:
                self.samples.pop(0)

    def get_speed(self) -> float:
        with self._lock:
            if len(self.samples) < 2:
                return 0.0
            dt = self.samples[-1][0] - self.samples[0][0]
            if dt <= 0:
                return 0.0
            return max(0.0, (self.samples[-1][1] - self.samples[0][1]) / dt)


def load_offline_config() -> Dict[str, str]:
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {**DEFAULT_OFFLINE_CONFIG, **{k: str(v) for k, v in data.items() if k in DEFAULT_OFFLINE_CONFIG}}
    except Exception:
        pass
    return dict(DEFAULT_OFFLINE_CONFIG)


def save_offline_config(updates: Dict[str, Any]) -> Dict[str, str]:
    cur = load_offline_config()
    for k, v in updates.items():
        if k in DEFAULT_OFFLINE_CONFIG and v is not None:
            cur[k] = str(v).strip()
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CONFIG_FILE)
    except Exception:
        pass
    return cur


def _copy_file_chunked(
    src: Path,
    dst: Path,
    progress_cb: Optional[Callable[[int, int, str, float], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    overall_copied: int = 0,
    overall_total: int = 0,
    speed_tracker: Optional[SpeedTracker] = None,
) -> Tuple[bool, int]:
    if cancel_event and cancel_event.is_set():
        return False, 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    copied_here = 0
    try:
        with src.open("rb") as fsrc, dst.open("wb") as fdst:
            while True:
                if cancel_event and cancel_event.is_set():
                    fdst.close()
                    fsrc.close()
                    try:
                        dst.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return False, copied_here
                buf = fsrc.read(COPY_CHUNK_SIZE)
                if not buf:
                    break
                fdst.write(buf)
                copied_here += len(buf)
                speed = 0.0
                if speed_tracker:
                    speed_tracker.add_sample(overall_copied + copied_here)
                    speed = speed_tracker.get_speed()
                if progress_cb:
                    progress_cb(overall_copied + copied_here, overall_total, src.name, speed)
        try:
            shutil.copystat(src, dst)
        except Exception:
            pass
        return True, copied_here
    except Exception:
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        return False, copied_here


def _copy_tree_with_progress(
    src_dir: Path,
    dst_dir: Path,
    progress_cb: Optional[Callable[[int, int, str, float], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    initial_copied: int = 0,
    overall_total: int = 0,
) -> Tuple[bool, int]:
    if cancel_event and cancel_event.is_set():
        return False, 0
    if not src_dir.exists():
        if log_cb:
            log_cb(f"Thư mục nguồn không tồn tại: {src_dir}")
        return False, 0

    files_to_copy: List[Tuple[Path, Path]] = []
    tree_size = 0
    for root, _dirs, files in os.walk(src_dir):
        if cancel_event and cancel_event.is_set():
            return False, 0
        rel = Path(root).relative_to(src_dir)
        target = dst_dir / rel
        target.mkdir(parents=True, exist_ok=True)
        for fname in files:
            sf = Path(root) / fname
            files_to_copy.append((sf, target / fname))
            try:
                tree_size += sf.stat().st_size
            except OSError:
                pass

    total = overall_total if overall_total > 0 else tree_size
    cur = initial_copied
    tracker = SpeedTracker()
    for sf, df in files_to_copy:
        if cancel_event and cancel_event.is_set():
            return False, cur - initial_copied
        ok, b = _copy_file_chunked(
            sf, df,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            overall_copied=cur,
            overall_total=total,
            speed_tracker=tracker,
        )
        cur += b
        if not ok:
            return False, cur - initial_copied
    return True, cur - initial_copied


def _reg_read_value(root_key: Any, subkey: str, value_name: str) -> Optional[str]:
    if not IS_WINDOWS:
        return None
    try:
        import winreg

        with winreg.OpenKey(root_key, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return str(val) if val else None
    except Exception:
        return None


def check_installed_clients(
    steam_dest: Optional[str] = None,
    riot_dest: Optional[str] = None,
    delta_dest: Optional[str] = None,
    mock_mode: bool = False,
) -> Dict[str, Dict[str, Any]]:
    if mock_mode or not IS_WINDOWS:
        return {
            "steam": {"installed": True, "path": steam_dest or "C:/Program Files (x86)/Steam"},
            "riot": {"installed": True, "path": riot_dest or "C:/Riot Games"},
            "delta_garena": {"installed": False, "path": ""},
        }

    import winreg

    results: Dict[str, Dict[str, Any]] = {
        "steam": {"installed": False, "path": ""},
        "riot": {"installed": False, "path": ""},
        "delta_garena": {"installed": False, "path": ""},
    }

    steam_cands = [
        Path(steam_dest) / "steam.exe" if steam_dest else None,
        Path("C:/Program Files (x86)/Steam/steam.exe"),
        Path("C:/Program Files/Steam/steam.exe"),
    ]
    reg_steam = (
        _reg_read_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamExe")
        or _reg_read_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath")
        or _reg_read_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")
        or _reg_read_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")
    )
    if reg_steam:
        p = Path(reg_steam)
        steam_cands.insert(0, p / "steam.exe" if p.is_dir() else p)
    for cand in steam_cands:
        if cand and cand.exists():
            results["steam"] = {"installed": True, "path": str(cand.parent)}
            break

    riot_cands = [
        Path(riot_dest) / "Riot Client" / "RiotClientServices.exe" if riot_dest else None,
        Path("C:/Riot Games/Riot Client/RiotClientServices.exe"),
        Path("D:/Riot Games/Riot Client/RiotClientServices.exe"),
        Path("C:/ProgramData/Riot Games/RiotClientInstalls.json"),
    ]
    reg_riot = (
        _reg_read_value(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Riot Game valorant.live", "InstallLocation")
        or _reg_read_value(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Riot Game league_of_legends.live", "InstallLocation")
    )
    if reg_riot:
        riot_cands.append(Path(reg_riot))
    for cand in riot_cands:
        if cand and cand.exists():
            results["riot"] = {"installed": True, "path": str(cand)}
            break

    garena_cands = [
        Path("C:/Program Files (x86)/Garena/Garena/Garena.exe"),
        Path("C:/Program Files/Garena/Garena/Garena.exe"),
        Path("C:/Garena/Garena.exe"),
        Path("C:/ProgramData/Garena"),
        Path(delta_dest) / "delta_force_launcher.exe" if delta_dest else None,
        Path(delta_dest) / "Launcher" / "DeltaForceLauncher.exe" if delta_dest else None,
        Path(delta_dest) if delta_dest else None,
    ]
    reg_garena = (
        _reg_read_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Garena\Garena", "InstallPath")
        or _reg_read_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Garena\Garena", "InstallPath")
        or _reg_read_value(winreg.HKEY_CURRENT_USER, r"Software\Garena\Garena", "InstallPath")
    )
    if reg_garena:
        garena_cands.insert(0, Path(reg_garena))
    for cand in garena_cands:
        if cand and cand.exists():
            if cand.is_dir() and not any(cand.iterdir()):
                continue
            results["delta_garena"] = {"installed": True, "path": str(cand)}
            break

    return results


# ---------------------------------------------------------------------------
# Scanners & Patchers
# ---------------------------------------------------------------------------

def parse_steam_acf(acf_path: Path) -> Optional[Dict[str, Any]]:
    try:
        content = acf_path.read_text(encoding="utf-8", errors="ignore")
        name_m = re.search(r'"name"\s+"([^"]+)"', content)
        dir_m = re.search(r'"installdir"\s+"([^"]+)"', content)
        size_m = re.search(r'"SizeOnDisk"\s+"([^"]+)"', content)
        appid_m = re.search(r'"appid"\s+"([^"]+)"', content)
        if not name_m or not dir_m:
            return None
        size_bytes = int(size_m.group(1).strip()) if size_m and size_m.group(1).strip().isdigit() else 0
        return {
            "id": appid_m.group(1).strip() if appid_m else acf_path.stem.replace("appmanifest_", ""),
            "name": name_m.group(1).strip(),
            "installdir": dir_m.group(1).strip(),
            "size_bytes": size_bytes,
            "size_label": format_bytes(size_bytes),
            "type": "Steam",
            "detail": f"AppID {appid_m.group(1).strip() if appid_m else '?'} · {dir_m.group(1).strip()}",
            "acf_path": str(acf_path),
        }
    except Exception:
        return None


def scan_steam(source_dir: str, mock_mode: bool = False) -> List[Dict[str, Any]]:
    if mock_mode or not IS_WINDOWS:
        return [
            {"id": "730", "name": "Counter-Strike 2", "installdir": "Counter-Strike Global Offensive", "size_bytes": 42 * 1024**3, "size_label": "42.00 GB", "type": "Steam", "detail": "AppID 730 · Mock"},
            {"id": "1091500", "name": "Cyberpunk 2077", "installdir": "Cyberpunk 2077", "size_bytes": 78 * 1024**3, "size_label": "78.00 GB", "type": "Steam", "detail": "AppID 1091500 · Mock"},
        ]
    src = Path(source_dir)
    if not src.exists():
        return []
    steamapps = src if src.name.lower() == "steamapps" else (src / "steamapps" if (src / "steamapps").is_dir() else src)
    common = steamapps / "common"
    out: List[Dict[str, Any]] = []
    for acf in steamapps.glob("*.acf"):
        info = parse_steam_acf(acf)
        if not info:
            continue
        cpath = common / info["installdir"]
        if not cpath.exists() and common.exists():
            matched = next((p for p in common.iterdir() if p.name.lower() == info["installdir"].lower()), None)
            if not matched:
                continue
            cpath = matched
        elif not cpath.exists():
            continue
        if info["size_bytes"] == 0:
            sz = get_dir_size(cpath)
            info["size_bytes"] = sz
            info["size_label"] = format_bytes(sz)
        info["common_path"] = str(cpath)
        out.append(info)
    out.sort(key=lambda x: x["name"].lower())
    return out


def scan_riot(source_dir: str, mock_mode: bool = False) -> List[Dict[str, Any]]:
    if mock_mode or not IS_WINDOWS:
        return [
            {"id": "league_of_legends", "name": "League of Legends", "target_subfolder": "League of Legends", "size_bytes": 24 * 1024**3, "size_label": "24.00 GB", "type": "Riot", "detail": "Auto-patch YAML"},
            {"id": "valorant", "name": "VALORANT", "target_subfolder": "VALORANT", "size_bytes": 31 * 1024**3, "size_label": "31.00 GB", "type": "Riot", "detail": "Auto-patch YAML (/live)"},
        ]
    src = Path(source_dir)
    if not src.exists():
        return []
    candidates = [src] + ([p for p in src.iterdir() if p.is_dir()] if src.is_dir() else [])
    found_lol = found_val = False
    out: List[Dict[str, Any]] = []
    for folder in candidates:
        low = folder.name.lower()
        if not found_lol and ("league of legends" in low or low == "lol"):
            sz = get_dir_size(folder)
            out.append({
                "id": "league_of_legends", "name": "League of Legends", "target_subfolder": "League of Legends",
                "path": str(folder), "size_bytes": sz, "size_label": format_bytes(sz), "type": "Riot",
                "detail": str(folder),
            })
            found_lol = True
        elif not found_val and "valorant" in low:
            sz = get_dir_size(folder)
            out.append({
                "id": "valorant", "name": "VALORANT", "target_subfolder": "VALORANT",
                "path": str(folder), "size_bytes": sz, "size_label": format_bytes(sz), "type": "Riot",
                "detail": str(folder),
            })
            found_val = True
    return out


def patch_riot_yaml_config(game_id: str, dest_root: Path, log_cb: Optional[Callable[[str], None]] = None) -> bool:
    gid = game_id.lower()
    meta_dir = Path(r"C:\ProgramData\Riot Games\Metadata") / f"{gid}.live"
    yaml_file = meta_dir / f"{gid}.live.product_settings.yaml"
    dest_fwd = to_forward_slashes(dest_root).rstrip("/")
    if gid == "valorant":
        install_root = f"{dest_fwd}/"
        full_path = f"{dest_fwd}/VALORANT/live"
    else:
        install_root = f"{dest_fwd}/League of Legends/"
        full_path = f"{dest_fwd}/League of Legends/League of Legends"
    try:
        meta_dir.mkdir(parents=True, exist_ok=True)
        if yaml_file.exists():
            content = yaml_file.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"^product_install_full_path:\s*.*$", content, flags=re.MULTILINE):
                content = re.sub(r"^product_install_full_path:\s*.*$", f'product_install_full_path: "{full_path}"', content, flags=re.MULTILINE)
            else:
                content += f'\nproduct_install_full_path: "{full_path}"'
            if re.search(r"^product_install_root:\s*.*$", content, flags=re.MULTILINE):
                content = re.sub(r"^product_install_root:\s*.*$", f'product_install_root: "{install_root}"', content, flags=re.MULTILINE)
            else:
                content += f'\nproduct_install_root: "{install_root}"'
            yaml_file.write_text(content, encoding="utf-8")
            if log_cb:
                log_cb(f"[Riot] Đã cập nhật metadata YAML: {yaml_file}")
        else:
            if gid == "valorant":
                yaml_txt = (
                    f'auto_patching_enabled_by_player: false\n'
                    f'dependencies:\n    vanguard: true\n'
                    f'locale_data:\n    available_locales:\n    - "en_US"\n    - "vi_VN"\n    default_locale: "en_US"\n'
                    f'patching_policy: "manual"\npatchline_patching_ask_policy: "ask"\n'
                    f'product_install_full_path: "{full_path}"\n'
                    f'product_install_root: "{install_root}"\n'
                    f'settings:\n    create_shortcut: true\n    create_uninstall_key: true\n    locale: "en_US"\n'
                    f'shortcut_name: "VALORANT.lnk"\nshould_repair: false\n'
                )
            else:
                yaml_txt = (
                    f'auto_patching_enabled_by_player: false\n'
                    f'dependencies:\n    vanguard: true\n'
                    f'locale_data:\n    available_locales:\n    - "en_US"\n    - "vi_VN"\n    default_locale: "en_US"\n'
                    f'patching_policy: "manual"\npatchline_patching_ask_policy: "ask"\n'
                    f'product_dependency: "teamfighttactics.live"\n'
                    f'product_install_full_path: "{full_path}"\n'
                    f'product_install_root: "{install_root}"\n'
                    f'settings:\n    create_uninstall_key: true\n    locale: "en_US"\n'
                    f'should_repair: false\n'
                )
            yaml_file.write_text(yaml_txt, encoding="utf-8")
            if log_cb:
                log_cb(f"[Riot] Đã tạo mới metadata YAML: {yaml_file}")
        return True
    except Exception as exc:
        if log_cb:
            log_cb(f"[Riot] Cảnh báo không ghi được YAML: {exc}")
        return False


def scan_delta(source_dir: str, mock_mode: bool = False) -> List[Dict[str, Any]]:
    if mock_mode or not IS_WINDOWS:
        return [
            {"id": "delta_force", "name": "Delta Force", "size_bytes": 62 * 1024**3, "size_label": "62.00 GB", "type": "Delta Force", "detail": "Mock folder", "copy_into_dest_directly": True},
        ]
    src = Path(source_dir)
    if not src.exists() or not src.is_dir():
        return []
    entries = list(src.iterdir())
    if not entries:
        return []
    delta_subs = [p for p in entries if p.is_dir() and "delta" in p.name.lower()]
    out: List[Dict[str, Any]] = []
    if delta_subs:
        for folder in delta_subs:
            sz = get_dir_size(folder)
            out.append({
                "id": folder.name.lower().replace(" ", "_"),
                "name": folder.name,
                "path": str(folder),
                "size_bytes": sz,
                "size_label": format_bytes(sz),
                "type": "Delta Force",
                "detail": str(folder),
                "copy_into_dest_directly": False,
            })
    else:
        sz = get_dir_size(src)
        out.append({
            "id": "delta_force",
            "name": "Delta Force",
            "path": str(src),
            "size_bytes": sz,
            "size_label": format_bytes(sz),
            "type": "Delta Force",
            "detail": str(src),
            "copy_into_dest_directly": True,
        })
    return out


def scan_silent_apps(source_dir: str, mock_mode: bool = False) -> List[Dict[str, Any]]:
    if mock_mode or not IS_WINDOWS:
        return [
            {"id": "chrome_setup.exe", "name": "chrome_setup.exe", "size_bytes": 95 * 1024**2, "size_label": "95.00 MB", "type": "EXE", "detail": '"chrome_setup.exe" /S'},
            {"id": "7zip_x64.msi", "name": "7zip_x64.msi", "size_bytes": 2 * 1024**2, "size_label": "2.00 MB", "type": "MSI", "detail": 'msiexec.exe /i "7zip_x64.msi" /qn /norestart'},
        ]
    src = Path(source_dir)
    if not src.exists():
        return []
    out: List[Dict[str, Any]] = []
    for item in src.iterdir():
        if item.is_file() and item.suffix.lower() in (".exe", ".msi"):
            sz = item.stat().st_size
            is_msi = item.suffix.lower() == ".msi"
            preview = f'msiexec.exe /i "{item.name}" /qn /norestart' if is_msi else f'"{item.name}" /S'
            out.append({
                "id": item.name,
                "name": item.name,
                "path": str(item),
                "size_bytes": sz,
                "size_label": format_bytes(sz),
                "type": "MSI" if is_msi else "EXE",
                "detail": preview,
            })
    out.sort(key=lambda x: x["name"].lower())
    return out


def scan_copy_folder(source_dir: str, mock_mode: bool = False) -> List[Dict[str, Any]]:
    if mock_mode or not IS_WINDOWS:
        name = Path(source_dir).name if source_dir else "SampleFolder"
        return [
            {"id": "__folder__", "name": name or "SampleFolder", "path": source_dir or "D:/SampleFolder", "size_bytes": 1200 * 1024**2, "size_label": "1.17 GB", "type": "Folder", "detail": "Copy toàn bộ thư mục"},
        ]
    src = Path(source_dir)
    if not src.exists():
        return []
    if src.is_file():
        sz = src.stat().st_size
        return [{"id": src.name, "name": src.name, "path": str(src), "size_bytes": sz, "size_label": format_bytes(sz), "type": "File", "detail": str(src)}]
    out: List[Dict[str, Any]] = []
    for item in sorted(src.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        sz = get_dir_size(item) if item.is_dir() else item.stat().st_size
        out.append({
            "id": item.name,
            "name": item.name,
            "path": str(item),
            "size_bytes": sz,
            "size_label": format_bytes(sz),
            "type": "Folder" if item.is_dir() else "File",
            "detail": str(item),
        })
    return out


def scan_module(module: str, source_dir: str, mock_mode: bool = False) -> List[Dict[str, Any]]:
    if module == "steam":
        return scan_steam(source_dir, mock_mode=mock_mode)
    if module == "riot":
        return scan_riot(source_dir, mock_mode=mock_mode)
    if module == "delta":
        return scan_delta(source_dir, mock_mode=mock_mode)
    if module == "apps":
        return scan_silent_apps(source_dir, mock_mode=mock_mode)
    if module == "copy":
        return scan_copy_folder(source_dir, mock_mode=mock_mode)
    raise ValueError(f"Unknown offline module: {module}")


# ---------------------------------------------------------------------------
# Background Deploy Job Manager
# ---------------------------------------------------------------------------

class OfflineDeployManager:
    def __init__(self, mock_mode: bool = False) -> None:
        self.mock_mode = mock_mode
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._logs: Deque[Dict[str, str]] = deque(maxlen=150)
        self._last_scans: Dict[str, List[Dict[str, Any]]] = {
            "steam": [],
            "riot": [],
            "delta": [],
            "copy": [],
            "apps": [],
        }
        self._state: Dict[str, Any] = {
            "status": "idle",
            "module": "",
            "current_item": "",
            "copied_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "speed_text": "0.0 MB/s",
            "eta_text": "--:--",
            "message": "Sẵn sàng.",
        }

    def _log(self, level: str, message: str) -> None:
        entry = {"time": time.strftime("%H:%M:%S"), "level": level, "message": message}
        with self._lock:
            self._logs.append(entry)

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {**self._state, "logs": list(self._logs)}

    def set_last_scan(self, module: str, items: List[Dict[str, Any]]) -> None:
        with self._lock:
            self._last_scans[module] = list(items)

    def get_last_scans(self) -> Dict[str, List[Dict[str, Any]]]:
        with self._lock:
            return {k: list(v) for k, v in self._last_scans.items()}

    def is_running(self) -> bool:
        with self._lock:
            return self._state["status"] == "running"

    def cancel(self) -> bool:
        if not self.is_running():
            return False
        self._cancel_event.set()
        self._log("WARN", "[Offline] Đã gửi lệnh dừng/hủy — đang ngắt tiến trình hiện tại...")
        self._update(message="Đang hủy...")
        return True

    def start(self, module: str, source_dir: str, dest_dir: str, selected_ids: List[str]) -> Dict[str, Any]:
        if self.is_running():
            return {"ok": False, "message": "Đang có một tiến trình Offline Deploy chạy. Hãy dừng trước khi chạy mới."}
        if not selected_ids:
            return {"ok": False, "message": "Chưa chọn mục nào để deploy/cài đặt."}

        # Persist paths
        cfg_updates: Dict[str, str] = {}
        if module == "steam":
            cfg_updates = {"steam_source": source_dir, "steam_dest": dest_dir}
        elif module == "riot":
            cfg_updates = {"riot_source": source_dir, "riot_dest": dest_dir}
        elif module == "delta":
            cfg_updates = {"delta_source": source_dir, "delta_dest": dest_dir}
        elif module == "copy":
            cfg_updates = {"copy_source": source_dir, "copy_dest": dest_dir}
        elif module == "apps":
            cfg_updates = {"app_source": source_dir}
        else:
            return {"ok": False, "message": f"Module không hợp lệ: {module}"}
        save_offline_config(cfg_updates)

        self._cancel_event.clear()
        with self._lock:
            self._logs.clear()
            self._state = {
                "status": "running",
                "module": module,
                "current_item": "",
                "copied_bytes": 0,
                "total_bytes": 0,
                "percent": 0.0,
                "speed_text": "0.0 MB/s",
                "eta_text": "--:--",
                "message": f"Đang quét & chuẩn bị {len(selected_ids)} mục ({module})...",
            }

        self._thread = threading.Thread(
            target=self._run_worker,
            args=(module, source_dir, dest_dir, list(selected_ids)),
            daemon=True,
        )
        self._thread.start()
        return {"ok": True, "message": f"Đã bắt đầu deploy {len(selected_ids)} mục ({module})."}

    def _on_progress(self, copied: int, total: int, cur_name: str, speed_bps: float) -> None:
        pct = round((copied / total) * 100.0, 1) if total > 0 else 0.0
        eta = format_eta((total - copied) / speed_bps) if speed_bps > 0 and total > copied else "--:--"
        self._update(
            current_item=cur_name,
            copied_bytes=copied,
            total_bytes=total,
            percent=min(100.0, pct),
            speed_text=format_speed(speed_bps),
            eta_text=eta,
            message=f"Đang copy {cur_name} ({format_bytes(copied)} / {format_bytes(total)})",
        )

    def _run_worker(self, module: str, source_dir: str, dest_dir: str, selected_ids: List[str]) -> None:
        try:
            all_items = scan_module(module, source_dir, mock_mode=self.mock_mode)
            sel_set = set(selected_ids)
            items = [it for it in all_items if it["id"] in sel_set or it["name"] in sel_set]
            if not items:
                self._log("ERROR", f"Không tìm thấy mục nào khớp lựa chọn trong {source_dir}")
                self._update(status="error", message="Không tìm thấy mục khớp lựa chọn.")
                return

            if self.mock_mode or not IS_WINDOWS:
                total = len(items)
                for idx, it in enumerate(items, 1):
                    if self._cancel_event.is_set():
                        self._log("WARN", "[Mock] Đã hủy theo yêu cầu người dùng.")
                        self._update(status="cancelled", message="Đã hủy.")
                        return
                    self._log("INFO", f"[Mock][{module}] Đang xử lý {it['name']}...")
                    self._update(
                        current_item=it["name"],
                        percent=round((idx / total) * 100.0, 1),
                        speed_text="320.0 MB/s" if module != "apps" else "--",
                        eta_text="00:02",
                        message=f"[Mock] ({idx}/{total}) {it['name']}",
                    )
                    time.sleep(0.5)
                    self._log("SUCCESS", f"[Mock] Hoàn tất {it['name']}!")
                self._update(status="completed", percent=100.0, eta_text="00:00", message=f"[Mock] Hoàn tất {total}/{total} mục.")
                return

            if module == "apps":
                ok_count = 0
                for idx, it in enumerate(items, 1):
                    if self._cancel_event.is_set():
                        self._update(status="cancelled", message="Đã hủy giữa chừng.")
                        return
                    installer_path = Path(it["path"])
                    cmd = (
                        ["msiexec.exe", "/i", str(installer_path), "/qn", "/norestart"]
                        if installer_path.suffix.lower() == ".msi"
                        else [str(installer_path), "/S"]
                    )
                    self._update(
                        current_item=it["name"],
                        percent=round(((idx - 1) / len(items)) * 100.0, 1),
                        speed_text="--",
                        eta_text="--:--",
                        message=f"Đang cài ({idx}/{len(items)}): {it['name']}",
                    )
                    self._log("INFO", f"[Installer] Chạy: {' '.join(cmd)}")
                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    while proc.poll() is None:
                        if self._cancel_event.is_set():
                            proc.terminate()
                            try:
                                proc.wait(timeout=3)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                            self._log("WARN", f"[Installer] Đã dừng {it['name']}.")
                            self._update(status="cancelled", message=f"Đã hủy khi đang cài {it['name']}.")
                            return
                        time.sleep(0.3)
                    if proc.returncode in (0, 3010):
                        ok_count += 1
                        self._log("SUCCESS", f"[Installer] ✓ {it['name']} (exit={proc.returncode})")
                    else:
                        self._log("ERROR", f"[Installer] ✗ {it['name']} lỗi exit={proc.returncode}")
                self._update(status="completed", percent=100.0, message=f"Hoàn tất cài đặt: {ok_count}/{len(items)} thành công.")
                return

            # Copy-based modules: steam / riot / delta
            dest_root = Path(dest_dir)
            total_bytes = sum(int(it.get("size_bytes") or 0) for it in items)
            copied_so_far = 0
            self._update(total_bytes=total_bytes, copied_bytes=0)

            for it in items:
                if self._cancel_event.is_set():
                    self._update(status="cancelled", message="Đã hủy.")
                    return

                if module == "steam":
                    acf_src = Path(it["acf_path"])
                    dest_steamapps = dest_root / "steamapps"
                    dest_common = dest_steamapps / "common" / it["installdir"]
                    dest_steamapps.mkdir(parents=True, exist_ok=True)
                    dest_common.mkdir(parents=True, exist_ok=True)
                    self._log("INFO", f"[Steam] Deploying {it['name']} ({it['size_label']}) -> {dest_common}")
                    ok_acf, b_acf = _copy_file_chunked(acf_src, dest_steamapps / acf_src.name, cancel_event=self._cancel_event)
                    if not ok_acf:
                        self._log("WARN", f"[Steam] Đã hủy copy manifest {acf_src.name}")
                        self._update(status="cancelled", message="Đã hủy.")
                        return
                    copied_so_far += b_acf
                    ok, b_dir = _copy_tree_with_progress(
                        Path(it["common_path"]), dest_common,
                        progress_cb=self._on_progress,
                        cancel_event=self._cancel_event,
                        log_cb=lambda m: self._log("INFO", m),
                        initial_copied=copied_so_far,
                        overall_total=total_bytes,
                    )
                    copied_so_far += b_dir
                    if not ok:
                        self._update(status="cancelled", message=f"Đã hủy khi copy {it['name']}.")
                        return
                    self._log("SUCCESS", f"[Steam] Đã deploy xong {it['name']}!")

                elif module == "riot":
                    target_folder = dest_root / it["target_subfolder"]
                    self._log("INFO", f"[Riot] Đang copy {it['name']} ({it['size_label']}) -> {target_folder}")
                    ok, b_dir = _copy_tree_with_progress(
                        Path(it["path"]), target_folder,
                        progress_cb=self._on_progress,
                        cancel_event=self._cancel_event,
                        log_cb=lambda m: self._log("INFO", m),
                        initial_copied=copied_so_far,
                        overall_total=total_bytes,
                    )
                    copied_so_far += b_dir
                    if not ok:
                        self._update(status="cancelled", message=f"Đã hủy khi copy {it['name']}.")
                        return
                    patch_riot_yaml_config(it["id"], dest_root, log_cb=lambda m: self._log("INFO", m))
                    self._log("SUCCESS", f"[Riot] Đã deploy xong {it['name']}!")

                elif module == "delta":
                    src_folder = Path(it["path"])
                    target_folder = dest_root if it.get("copy_into_dest_directly", True) else dest_root / src_folder.name
                    self._log("INFO", f"[Delta Force] Đang copy {it['name']} ({it['size_label']}) -> {target_folder}")
                    ok, b_dir = _copy_tree_with_progress(
                        src_folder, target_folder,
                        progress_cb=self._on_progress,
                        cancel_event=self._cancel_event,
                        log_cb=lambda m: self._log("INFO", m),
                        initial_copied=copied_so_far,
                        overall_total=total_bytes,
                    )
                    copied_so_far += b_dir
                    if not ok:
                        self._update(status="cancelled", message=f"Đã hủy khi copy {it['name']}.")
                        return
                    self._log("SUCCESS", f"[Delta Force] Đã deploy xong {it['name']}!")

                elif module == "copy":
                    src_item = Path(it["path"])
                    if src_item.is_dir():
                        target_folder = dest_root / src_item.name
                        self._log("INFO", f"[Copy] Đang copy thư mục {it['name']} ({it['size_label']}) -> {target_folder}")
                        ok, b_dir = _copy_tree_with_progress(
                            src_item, target_folder,
                            progress_cb=self._on_progress,
                            cancel_event=self._cancel_event,
                            log_cb=lambda m: self._log("INFO", m),
                            initial_copied=copied_so_far,
                            overall_total=total_bytes,
                        )
                        copied_so_far += b_dir
                    else:
                        dest_file = dest_root / src_item.name
                        self._log("INFO", f"[Copy] Đang copy file {it['name']} ({it['size_label']}) -> {dest_file}")
                        ok, b_file = _copy_file_chunked(
                            src_item, dest_file,
                            progress_cb=self._on_progress,
                            cancel_event=self._cancel_event,
                            overall_copied=copied_so_far,
                            overall_total=total_bytes,
                            speed_tracker=SpeedTracker(),
                        )
                        copied_so_far += b_file
                    if not ok:
                        self._update(status="cancelled", message=f"Đã hủy khi copy {it['name']}.")
                        return
                    self._log("SUCCESS", f"[Copy] Đã copy xong {it['name']}!")

            self._update(
                status="completed",
                percent=100.0,
                eta_text="00:00",
                copied_bytes=copied_so_far,
                message=f"Hoàn tất deploy {len(items)} mục ({module})!",
            )
        except Exception as exc:
            err = str(exc).strip() or type(exc).__name__
            self._log("ERROR", f"[Offline] Lỗi: {err}")
            self._update(status="error", message=f"Lỗi: {err}")
