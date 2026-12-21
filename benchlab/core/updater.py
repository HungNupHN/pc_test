"""Self-update manager: check GitHub Releases, download new EXE, swap & restart cleanly."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from benchlab import __version__
from benchlab.core.paths import get_app_root

GITHUB_REPO = "HungNupHN/pc_test"
GITHUB_LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DEFAULT_MIN_EXE_BYTES = 5 * 1024 * 1024  # BenchLabPro onefile EXE is ~150-220 MB


def parse_semver(version_str: str) -> Tuple[int, ...]:
    """Parse version string like 'v0.1.2' or '0.1.2-beta' into integer tuple (0, 1, 2)."""
    cleaned = (version_str or "").strip().lstrip("vV")
    core = cleaned.split("-", 1)[0].split("+", 1)[0]
    parts: List[int] = []
    for seg in core.split("."):
        m = re.match(r"(\d+)", seg.strip())
        parts.append(int(m.group(1)) if m else 0)
    return tuple(parts) if parts else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` semver is strictly greater than `current`."""
    a = list(parse_semver(latest))
    b = list(parse_semver(current))
    width = max(len(a), len(b))
    a.extend([0] * (width - len(a)))
    b.extend([0] * (width - len(b)))
    return tuple(a) > tuple(b)


def _sanitize_asset_filename(name: str) -> str:
    safe = Path(name or "BenchLabPro_update.exe").name
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", safe)
    if not safe.lower().endswith(".exe"):
        safe += ".exe"
    return safe


def _select_exe_asset(assets: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Prefer BenchLabPro*.exe release asset over generic .exe files."""
    exe_assets = [
        a for a in (assets or [])
        if str(a.get("name", "")).lower().endswith(".exe") and a.get("browser_download_url")
    ]
    if not exe_assets:
        return None
    preferred = next((a for a in exe_assets if "benchlab" in str(a.get("name", "")).lower()), None)
    return preferred or exe_assets[0]


def check_for_updates(
    current_version: str = __version__,
    timeout_sec: float = 10.0,
    mock_latest: Optional[str] = None,
) -> Dict[str, Any]:
    """Query GitHub latest release API and compare against current running version."""
    cur_clean = (current_version or __version__).strip().lstrip("vV")
    is_frozen = bool(getattr(sys, "frozen", False))

    if mock_latest:
        lat_clean = mock_latest.strip().lstrip("vV")
        return {
            "ok": True,
            "current_version": cur_clean,
            "latest_version": lat_clean,
            "update_available": is_newer_version(lat_clean, cur_clean),
            "release_name": f"BenchLab Pro v{lat_clean}",
            "release_url": f"https://github.com/{GITHUB_REPO}/releases/tag/v{lat_clean}",
            "published_at": "",
            "release_notes": "Mock release check response.",
            "asset_name": f"BenchLabPro_v{lat_clean}.exe",
            "download_url": f"https://github.com/{GITHUB_REPO}/releases/download/v{lat_clean}/BenchLabPro_v{lat_clean}.exe",
            "asset_size": 0,
            "is_frozen": is_frozen,
            "error": None,
        }

    req = urllib.request.Request(
        GITHUB_LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"BenchLabPro/{cur_clean}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "current_version": cur_clean,
            "latest_version": cur_clean,
            "update_available": False,
            "is_frozen": is_frozen,
            "error": f"GitHub API HTTP {exc.code}: {exc.reason}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "current_version": cur_clean,
            "latest_version": cur_clean,
            "update_available": False,
            "is_frozen": is_frozen,
            "error": f"Không thể kết nối GitHub Releases: {exc}",
        }

    tag_name = str(payload.get("tag_name") or "").strip()
    latest_clean = tag_name.lstrip("vV") or cur_clean
    asset = _select_exe_asset(payload.get("assets") or [])
    return {
        "ok": True,
        "current_version": cur_clean,
        "latest_version": latest_clean,
        "update_available": is_newer_version(latest_clean, cur_clean),
        "release_name": str(payload.get("name") or tag_name or f"v{latest_clean}"),
        "release_url": str(payload.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest"),
        "published_at": str(payload.get("published_at") or ""),
        "release_notes": str(payload.get("body") or "").strip(),
        "asset_name": str(asset["name"]) if asset else None,
        "download_url": str(asset["browser_download_url"]) if asset else None,
        "asset_size": int(asset.get("size") or 0) if asset else 0,
        "is_frozen": is_frozen,
        "error": None,
    }


def download_and_prepare_update(
    download_url: str,
    asset_name: str,
    target_dir: Optional[Path] = None,
    min_bytes: int = DEFAULT_MIN_EXE_BYTES,
    timeout_sec: float = 180.0,
) -> Path:
    """Download the new release EXE into `target_dir` and verify PE header & minimum size."""
    dest_dir = target_dir or get_app_root()
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_asset_filename(asset_name)
    staged_path = dest_dir / f"_update_{safe_name}"
    part_path = dest_dir / f"_update_{safe_name}.part"

    req = urllib.request.Request(
        download_url,
        headers={"User-Agent": f"BenchLabPro/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        with part_path.open("wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)

    size = part_path.stat().st_size if part_path.exists() else 0
    if size < min_bytes:
        try:
            part_path.unlink()
        except OSError:
            pass
        raise RuntimeError(f"File tải về quá nhỏ ({size} bytes < {min_bytes} bytes), hủy update.")

    with part_path.open("rb") as fh:
        magic = fh.read(2)
    if magic != b"MZ":
        try:
            part_path.unlink()
        except OSError:
            pass
        raise RuntimeError("File tải về không phải Windows EXE hợp lệ (thiếu MZ header).")

    part_path.replace(staged_path)
    return staged_path


def compute_target_exe_path(current_exe: Path, asset_name: Optional[str], latest_version: str = "") -> Path:
    """Compute final EXE path on disk: update version suffix if versioned, else keep existing filename."""
    safe_asset = _sanitize_asset_filename(
        asset_name or (f"BenchLabPro_v{latest_version}.exe" if latest_version else current_exe.name)
    )
    if re.match(r"^BenchLabPro_v[\d.]+.*\.exe$", current_exe.name, re.IGNORECASE):
        return current_exe.parent / safe_asset
    return current_exe


def spawn_detached_batch(bat_path: Path, cwd: Optional[Path] = None) -> None:
    """Launch a .bat script detached from the current process & job so it survives os._exit(0) on Windows."""
    if sys.platform != "win32":
        return
    # Do NOT combine CREATE_NO_WINDOW and DETACHED_PROCESS (invalid per Win32 docs).
    # Use CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW with DEVNULL std handles so cmd.exe runs reliably.
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | getattr(
        subprocess, "CREATE_NO_WINDOW", 0x08000000
    )
    subprocess.Popen(
        ["cmd.exe", "/d", "/c", str(bat_path)],
        cwd=str(cwd or bat_path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )


def build_windows_restart_script(
    pid: int,
    exe_path: Path,
    relaunch_args: Optional[List[str]] = None,
    ppid: int = 0,
) -> str:
    """Build batch script that waits for old EXE (and PyInstaller parent bootloader) to exit, then relaunches."""
    args_str = " ".join(f'"{a}"' if " " in a else a for a in (relaunch_args or ["--remote"]))
    log_file = Path(tempfile.gettempdir()) / "benchlab_restart.log"
    lines = [
        "@echo off",
        "setlocal",
        f'echo [%DATE% %TIME%] Restart started for pid={pid} ppid={ppid} exe="{exe_path}" >> "{log_file}"',
        "set /a TRIES=0",
        ":wait_exit",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 (",
        "    set /a TRIES+=1",
        "    if %TRIES% LSS 20 (",
        "        ping -n 2 127.0.0.1 >nul",
        "        goto wait_exit",
        "    )",
        ")",
    ]
    if ppid and ppid != pid:
        lines.extend([
            "set /a PTRIES=0",
            ":wait_parent",
            f'tasklist /FI "PID eq {ppid}" 2>nul | find "{ppid}" >nul',
            "if not errorlevel 1 (",
            "    set /a PTRIES+=1",
            "    if %PTRIES% LSS 20 (",
            "        ping -n 2 127.0.0.1 >nul",
            "        goto wait_parent",
            "    )",
            ")",
        ])
    lines.extend([
        "ping -n 2 127.0.0.1 >nul",
        f'echo [%DATE% %TIME%] Launching "{exe_path}" {args_str} >> "{log_file}"',
        f'start "BenchLab Pro" "{exe_path}" {args_str}'.rstrip(),
        '(goto) 2>nul & del "%~f0"',
        "",
    ])
    return "\r\n".join(lines)


def build_windows_swap_script(
    pid: int,
    old_exe: Path,
    staged_exe: Path,
    target_exe: Path,
    relaunch_args: Optional[List[str]] = None,
    ppid: int = 0,
) -> str:
    """Build batch script that waits for `pid` (and PyInstaller parent `ppid`) to exit, swaps EXE, and relaunches."""
    args_str = " ".join(f'"{a}"' if " " in a else a for a in (relaunch_args or ["--remote"]))
    log_file = Path(tempfile.gettempdir()) / "benchlab_self_update.log"
    launch_line = f'start "BenchLab Pro" "{target_exe}" {args_str}'.rstrip()
    lines = [
        "@echo off",
        "setlocal",
        f"set OLD_EXE={old_exe}",
        f"set STAGED_EXE={staged_exe}",
        f"set NEW_EXE={target_exe}",
        f'echo [%DATE% %TIME%] Self-update started pid={pid} ppid={ppid} old="{old_exe}" new="{target_exe}" >> "{log_file}"',
        "set /a TRIES=0",
        ":wait_exit",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 (",
        "    set /a TRIES+=1",
        "    if %TRIES% GEQ 30 goto wait_parent",
        "    ping -n 2 127.0.0.1 >nul",
        "    goto wait_exit",
        ")",
        ":wait_parent",
    ]
    if ppid and ppid != pid:
        lines.extend([
            "set /a PTRIES=0",
            ":wait_parent_loop",
            f'tasklist /FI "PID eq {ppid}" 2>nul | find "{ppid}" >nul',
            "if not errorlevel 1 (",
            "    set /a PTRIES+=1",
            "    if %PTRIES% GEQ 30 goto do_swap",
            "    ping -n 2 127.0.0.1 >nul",
            "    goto wait_parent_loop",
            ")",
        ])
    lines.extend([
        ":do_swap",
        "ping -n 2 127.0.0.1 >nul",
        "set /a MV_TRIES=0",
        ":retry_move",
        'if exist "%OLD_EXE%" if /I not "%OLD_EXE%"=="%NEW_EXE%" del /f /q "%OLD_EXE%" >nul 2>nul',
        'move /y "%STAGED_EXE%" "%NEW_EXE%" >nul 2>nul',
        "if errorlevel 1 (",
        "    set /a MV_TRIES+=1",
        "    if %MV_TRIES% LSS 15 (",
        "        ping -n 2 127.0.0.1 >nul",
        "        goto retry_move",
        "    )",
        ")",
        'if exist "%NEW_EXE%" (',
        f'    echo [%DATE% %TIME%] Launching new EXE >> "{log_file}"',
        f"    {launch_line}",
        ') else if exist "%STAGED_EXE%" (',
        f'    echo [%DATE% %TIME%] Fallback launching staged EXE >> "{log_file}"',
        f'    start "BenchLab Pro" "{staged_exe}" {args_str}'.rstrip(),
        ")",
        '(goto) 2>nul & del "%~f0"',
        "",
    ])
    return "\r\n".join(lines)


def spawn_frozen_self_update(
    staged_exe: Path,
    asset_name: Optional[str] = None,
    latest_version: str = "",
    relaunch_args: Optional[List[str]] = None,
) -> Path:
    """Write temporary swap .bat and spawn it detached so current frozen EXE can exit immediately."""
    current_exe = Path(sys.executable).resolve()
    target_exe = compute_target_exe_path(current_exe, asset_name, latest_version)
    ppid = os.getppid() if getattr(sys, "frozen", False) else 0
    script_text = build_windows_swap_script(
        pid=os.getpid(),
        old_exe=current_exe,
        staged_exe=staged_exe.resolve(),
        target_exe=target_exe,
        relaunch_args=relaunch_args if relaunch_args is not None else (sys.argv[1:] or ["--remote"]),
        ppid=ppid,
    )
    bat_path = Path(tempfile.gettempdir()) / f"benchlab_self_update_{os.getpid()}.bat"
    bat_path.write_text(script_text, encoding="utf-8")
    spawn_detached_batch(bat_path, cwd=target_exe.parent)
    return target_exe


def apply_source_git_update() -> str:
    """When running from source repo (not frozen), pull latest `main` fast-forward via git."""
    app_root = get_app_root()
    proc = subprocess.run(
        ["git", "pull", "--ff-only", "origin", "main"],
        cwd=str(app_root),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"git pull thất bại: {err}")
    return (proc.stdout or "Already up to date.").strip()
