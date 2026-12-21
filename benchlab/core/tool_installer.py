"""Automated software/benchmark tool installer: winget + direct portable downloads into tools/."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, Optional
from urllib.parse import urljoin

from benchlab.core.paths import get_app_root

IS_WINDOWS = sys.platform == "win32"
PROJECT_ROOT = get_app_root()
TOOLS_DIR = PROJECT_ROOT / "tools"

# winget exit code 0x8A15002B (2316632107 unsigned / -1978335189 signed) = already installed, no newer upgrade
WINGET_ALREADY_OK = {0, 2316632107, -1978335189}

INSTALL_RECIPES: Dict[str, Dict[str, Any]] = {
    "hwinfo64": {"type": "winget", "winget_id": "REALiX.HWiNFO", "label": "HWiNFO64"},
    "sevenzip": {"type": "winget", "winget_id": "7zip.7zip", "label": "7-Zip CLI"},
    "crystaldiskmark": {"type": "winget", "winget_id": "CrystalDewWorld.CrystalDiskMark", "label": "CrystalDiskMark 8"},
    "geekbench6": {"type": "winget", "winget_id": "PrimateLabs.Geekbench.6", "label": "Geekbench 6"},
    "furmark2": {"type": "winget", "winget_id": "Geeks3D.FurMark.2", "label": "FurMark 2"},
    "blender": {"type": "winget", "winget_id": "BlenderFoundation.Blender", "label": "Blender"},
    "ffmpeg": {"type": "winget", "winget_id": "Gyan.FFmpeg", "label": "FFmpeg"},
    "lhm": {
        "type": "ps_github_zip",
        "repo": "LibreHardwareMonitor/LibreHardwareMonitor",
        "asset_pattern": r"^LibreHardwareMonitor\.zip$",
        "dest_dir": "lhm",
        "label": "LibreHardwareMonitor",
    },
    "fio": {
        "type": "ps_github_msi_or_zip",
        "repo": "axboe/fio",
        "asset_pattern": "fio-.*-x64\\.msi",
        "dest_dir": "fio",
        "label": "FIO (Flexible I/O)",
    },
    "llama_bench": {
        "type": "ps_github_zip",
        "repo": "ggml-org/llama.cpp",
        "asset_pattern": "llama-.*-bin-win-vulkan-x64\\.zip",
        "dest_dir": "llama_cpp",
        "label": "llama-bench (Vulkan x64)",
    },
    "presentmon": {
        "type": "ps_github_exe",
        "repo": "GameTechDev/PresentMon",
        "asset_pattern": "PresentMon-.*-x64\\.exe",
        "dest_rel": "presentmon/PresentMon.exe",
        "label": "Intel PresentMon v2",
    },
    "cinebench_r23": {
        "type": "ps_direct_zip",
        "url": "https://installer.maxon.net/cinebench/CinebenchR23.zip",
        "dest_dir": "cinebench_r23",
        "label": "Cinebench R23 Portable",
    },
    "3dmark_demo": {
        "type": "steam",
        "steam_uri": "steam://install/231350",
        "label": "3DMark Demo (Steam)",
    },
    "cinebench_2024": {
        "type": "open_url_remote",
        "url": "https://www.techspot.com/downloads/6709-cinebench.html",
        "label": "Cinebench 2024 (mở TechSpot trên máy chạy)",
    },
    "cinebench_2026": {
        "type": "winget_msstore",
        "winget_id": "9PGZKJC81Q7J",
        "label": "Cinebench 2026 (Microsoft Store)",
    },
    "steam": {"type": "winget", "winget_id": "Valve.Steam", "label": "Steam"},
    "revoltg": {
        "type": "direct_exe_installer",
        "url": "https://dl.revolt.vn/RevoltG.Installer.exe",
        "dest_dir": "revoltg",
        "exe_name": "RevoltG.Installer.exe",
        "label": "RevoltG (Steam Game Launcher)",
    },
    "pugetbench_creators": {
        "type": "ps_scrape_exe",
        "page_url": "https://www.pugetsystems.com/pugetbench/creators/",
        "pattern": r"https?://[^\"'<> ]+PugetBench[^\"'<> ]*\.exe",
        "dest_dir": "pugetbench",
        "exe_name": "PugetBench_Creators_Latest_setup.exe",
        "label": "PugetBench for Creators (Latest)",
    },
    "batterymon": {
        "type": "winget_with_url_fallback",
        "winget_id": "PassMark.BatteryMon",
        "fallback_url": "https://www.passmark.com/products/batmon/",
        "label": "BatteryMon (PassMark)",
    },
    "gravitymark": {
        "type": "ps_scrape_msi",
        "page_url": "https://gravitymark.tellusim.com/",
        "pattern": r"(?:https?://[^\"'<> ]+)?GravityMark_([0-9]+(?:\.[0-9]+)*)\.msi",
        "dest_dir": "gravitymark",
        "label": "GravityMark GPU Benchmark",
    },
    "davinci_resolve": {
        "type": "manual_url",
        "url": "https://www.blackmagicdesign.com/products/davinciresolve",
        "label": "DaVinci Resolve",
    },
    "adobe_photoshop": {
        "type": "manual_url",
        "url": "https://www.adobe.com/products/photoshop.html",
        "label": "Adobe Photoshop",
    },
    "adobe_premiere": {
        "type": "manual_url",
        "url": "https://www.adobe.com/products/premiere.html",
        "label": "Adobe Premiere Pro",
    },
    "adobe_after_effects": {
        "type": "manual_url",
        "url": "https://www.adobe.com/products/aftereffects.html",
        "label": "Adobe After Effects",
    },
    "adobe_lightroom": {
        "type": "manual_url",
        "url": "https://www.adobe.com/products/photoshop-lightroom-classic.html",
        "label": "Adobe Lightroom Classic",
    },
    "game_cyberpunk_2077": {
        "type": "manual_url",
        "url": "https://store.steampowered.com/app/1091500/Cyberpunk_2077/",
        "label": "Cyberpunk 2077",
    },
    "game_wukong": {
        "type": "manual_url",
        "url": "https://store.steampowered.com/app/2358720/Black_Myth_Wukong/",
        "label": "Black Myth: Wukong",
    },
    "game_sotr": {
        "type": "manual_url",
        "url": "https://store.steampowered.com/app/750920/Shadow_of_the_Tomb_Raider_Definitive_Edition/",
        "label": "Shadow of the Tomb Raider",
    },
    "game_cs2": {
        "type": "manual_url",
        "url": "https://store.steampowered.com/app/730/CounterStrike_2/",
        "label": "Counter-Strike 2",
    },
}


def can_auto_install(tool_id: str) -> bool:
    recipe = INSTALL_RECIPES.get(tool_id)
    return bool(recipe and recipe["type"] != "manual_url")


async def _try_extract_cinebench2024_from_downloads(
    log_cb: Callable[[str, str], Coroutine[Any, Any, None]],
) -> bool:
    """Scan Downloads for *cinebench*2024*.(zip|rar|7z) and extract to tools/cinebench_2024/."""
    dl_dir = Path.home() / "Downloads"
    if not dl_dir.exists():
        return False

    candidates = [
        p for p in dl_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in (".zip", ".rar", ".7z")
        and "cinebench" in p.name.lower()
        and "2024" in p.name.lower()
    ]
    if not candidates:
        return False

    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    archive = candidates[0]
    dest = TOOLS_DIR / "cinebench_2024"
    dest.mkdir(parents=True, exist_ok=True)
    await log_cb("INFO", f"Tìm thấy {archive.name} trong Downloads! Đang giải nén vào {dest}...")

    try:
        if archive.suffix.lower() == ".zip":
            def _unzip() -> None:
                with zipfile.ZipFile(archive, "r") as zf:
                    zf.extractall(dest)
            await asyncio.to_thread(_unzip)
        else:
            seven_z = shutil.which("7z.exe") or (
                r"C:\Program Files\7-Zip\7z.exe" if Path(r"C:\Program Files\7-Zip\7z.exe").exists() else None
            )
            if not seven_z:
                await log_cb("ERROR", "Cần 7-Zip để giải nén file .rar/.7z.")
                return False
            proc = await asyncio.create_subprocess_exec(
                seven_z, "x", str(archive), f"-o{dest}", "-y",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            await proc.wait()
            if proc.returncode != 0:
                await log_cb("ERROR", f"7-Zip giải nén lỗi (code={proc.returncode}).")
                return False

        found_exe = any(dest.rglob("Cinebench.exe"))
        if found_exe:
            await log_cb("SUCCESS", f"Đã giải nén Cinebench 2024 thành công vào {dest}!")
            return True
        await log_cb("WARN", f"Đã giải nén {archive.name} nhưng chưa thấy Cinebench.exe bên trong.")
        return False
    except Exception as exc:
        await log_cb("ERROR", f"Lỗi giải nén {archive.name}: {exc}")
        return False


async def _run_powershell(
    ps_script: str,
    log_cb: Optional[Callable[[str, str], Coroutine[Any, Any, None]]] = None,
    prefix: str = "",
) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    lines: list[str] = []
    assert proc.stdout is not None
    while True:
        raw = await proc.stdout.readline()
        if not raw:
            break
        text = raw.decode("utf-8", errors="replace").strip()
        if text:
            lines.append(text)
            if log_cb is not None:
                msg = f"[{prefix}] {text}" if prefix else text
                await log_cb("INFO", msg)
    rc = await proc.wait()
    return rc or 0, "\n".join(lines).strip()


def _is_noisy_winget_line(text: str) -> bool:
    """Filter out winget progress bars and spinner-only frames from UI logs."""
    if not text:
        return True
    if "█" in text or "▒" in text:
        return True
    stripped = text.replace("-", "").replace("\\", "").replace("|", "").replace("/", "").strip()
    return not stripped


async def install_tool(
    tool_id: str,
    mock_mode: bool,
    log_cb: Callable[[str, str], Coroutine[Any, Any, None]],
) -> Dict[str, Any]:
    """Install/download a benchmark tool cleanly into C:\\BenchLab\\tools\\ or via winget."""
    recipe = INSTALL_RECIPES.get(tool_id)
    if not recipe:
        return {"ok": False, "tool_id": tool_id, "message": f"Không có công thức cài đặt cho '{tool_id}'."}

    label = recipe["label"]
    rtype = recipe["type"]

    if mock_mode or not IS_WINDOWS:
        await log_cb("INFO", f"[Mock Install] Đang giả lập cài đặt {label} ({rtype})...")
        await asyncio.sleep(0.6)
        await log_cb("SUCCESS", f"[Mock Install] Đã cài xong {label}.")
        return {"ok": True, "tool_id": tool_id, "message": f"Đã cài {label} (Mock)."}

    if rtype == "open_url_remote":
        if tool_id == "cinebench_2024":
            extracted = await _try_extract_cinebench2024_from_downloads(log_cb)
            if extracted:
                return {"ok": True, "tool_id": tool_id, "message": "Đã tự động giải nén Cinebench 2024 từ Downloads!"}
        url = recipe["url"]
        await log_cb("INFO", f"Chưa thấy file cài trong Downloads. Đang mở trang tải {label}: {url}")
        import os
        os.startfile(url)
        return {"ok": True, "tool_id": tool_id, "opened_external": True, "message": f"Đã mở {url} trên máy chạy."}

    if rtype == "direct_exe_installer":
        dest_dir = TOOLS_DIR / recipe["dest_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        exe_tmp = dest_dir / recipe.get("exe_name", "installer.exe")
        await log_cb("INFO", f"Đang tải {label} từ {recipe['url']}...")
        try:
            def _dl() -> None:
                req = urllib.request.Request(recipe["url"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=180) as resp, exe_tmp.open("wb") as out_f:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        out_f.write(chunk)
            await asyncio.to_thread(_dl)
            await log_cb("INFO", f"Đã tải xong {exe_tmp}. Đang chạy bộ cài đặt...")
            proc = await asyncio.create_subprocess_exec(
                str(exe_tmp), "/S",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            await proc.wait()
            if proc.returncode == 0:
                await log_cb("SUCCESS", f"Đã cài đặt xong {label}!")
                return {"ok": True, "tool_id": tool_id, "message": f"Installed {label}"}
            await log_cb("WARN", f"Bộ cài trả về mã {proc.returncode}, thử mở giao diện cài đặt...")
            import os
            os.startfile(str(exe_tmp))
            return {"ok": True, "tool_id": tool_id, "opened_external": True, "message": "Đã mở bộ cài RevoltG."}
        except Exception as exc:
            err_msg = str(exc).strip() or type(exc).__name__
            await log_cb("ERROR", f"Tải/cài {label} thất bại: {err_msg}")
            return {"ok": False, "tool_id": tool_id, "message": err_msg}

    if rtype == "manual_url":
        url = recipe["url"]
        await log_cb("WARN", f"{label} -> Mở/tải từ: {url}")
        return {"ok": False, "tool_id": tool_id, "manual_url": url, "message": f"Tải thủ công tại {url}"}

    if rtype == "steam":
        uri = recipe["steam_uri"]
        await log_cb("INFO", f"Đang mở Steam để cài {label} ({uri})...")
        subprocess.Popen(["cmd", "/c", "start", "", uri], shell=False)
        return {"ok": True, "tool_id": tool_id, "message": "Đã gửi lệnh cài đặt sang Steam."}

    if rtype == "winget":
        winget_id = recipe["winget_id"]
        await log_cb("INFO", f"Đang chạy winget (Always Latest): {winget_id}...")
        cmd = [
            "winget", "install", "--id", winget_id, "-e",
            "--source", "winget",
            "--silent", "--accept-package-agreements", "--accept-source-agreements",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if text and not _is_noisy_winget_line(text):
                await log_cb("INFO", f"[{tool_id}] {text}")
        rc = await proc.wait()
        if rc in WINGET_ALREADY_OK:
            await log_cb("SUCCESS", f"{label} đã được cài đặt sẵn sàng (bản mới nhất)!")
            return {"ok": True, "tool_id": tool_id, "message": f"{label} đã sẵn sàng."}
        await log_cb("ERROR", f"winget trả về mã lỗi {rc} khi cài {label}.")
        return {"ok": False, "tool_id": tool_id, "message": f"winget lỗi {rc}"}

    if rtype == "winget_with_url_fallback":
        winget_id = recipe["winget_id"]
        await log_cb("INFO", f"Đang cài/cập nhật {label} bản mới nhất qua winget ({winget_id})...")
        cmd = [
            "winget", "install", "-e", "--id", winget_id,
            "--source", "winget",
            "--silent", "--accept-package-agreements", "--accept-source-agreements",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if text and not _is_noisy_winget_line(text):
                await log_cb("INFO", f"[{tool_id}] {text}")
        rc = await proc.wait()
        if rc in WINGET_ALREADY_OK:
            await log_cb("SUCCESS", f"{label} đã được cài đặt sẵn sàng!")
            return {"ok": True, "tool_id": tool_id, "message": f"{label} đã sẵn sàng."}
        fb_url = recipe["fallback_url"]
        await log_cb("WARN", f"winget trả về mã {rc}, mở trang tải chính thức {fb_url}...")
        import os
        os.startfile(fb_url)
        return {"ok": True, "tool_id": tool_id, "opened_external": True, "message": f"Đã mở {fb_url}"}

    if rtype == "winget_msstore":
        winget_id = recipe["winget_id"]
        await log_cb("INFO", f"Đang cài {label} từ Microsoft Store (winget id={winget_id})...")
        cmd = [
            "winget", "install", "--id", winget_id, "--source", "msstore",
            "--silent", "--accept-package-agreements", "--accept-source-agreements",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                await log_cb("INFO", f"[{tool_id}] {text}")
        rc = await proc.wait()
        if rc in WINGET_ALREADY_OK:
            await log_cb("SUCCESS", f"{label} đã cài đặt thành công từ Microsoft Store!")
            return {"ok": True, "tool_id": tool_id, "message": f"{label} đã sẵn sàng."}
        await log_cb("WARN", f"winget msstore trả về mã {rc}, mở trang Microsoft Store trực tiếp...")
        subprocess.Popen(["cmd", "/c", "start", "", f"ms-windows-store://pdp/?ProductId={winget_id}"], shell=False)
        return {"ok": False, "tool_id": tool_id, "message": f"Đã mở Microsoft Store ({winget_id})."}

    if rtype == "ps_github_exe":
        dest = TOOLS_DIR / recipe["dest_rel"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        ps = (
            f"$rel = Invoke-RestMethod 'https://api.github.com/repos/{recipe['repo']}/releases/latest'; "
            f"$asset = $rel.assets | Where-Object {{ $_.name -match '{recipe['asset_pattern']}' }} | Select-Object -First 1; "
            f"if (-not $asset) {{ throw 'Khong tim thay file release' }}; "
            f"Write-Output ('Downloading ' + $asset.name + '...'); "
            f"Invoke-WebRequest -Uri $asset.browser_download_url -OutFile '{dest}'; "
            f"Write-Output ('Downloaded: ' + $asset.name)"
        )
        await log_cb("INFO", f"Đang tải {label} (Latest) vào {dest}...")
        rc, msg = await _run_powershell(ps, log_cb=log_cb, prefix=tool_id)
        if rc == 0 and dest.exists():
            await log_cb("SUCCESS", f"Đã tải xong {label}: {msg}")
            return {"ok": True, "tool_id": tool_id, "message": msg}
        await log_cb("ERROR", f"Tải {label} thất bại: {msg}")
        return {"ok": False, "tool_id": tool_id, "message": msg}

    if rtype == "ps_github_zip":
        dest_dir = TOOLS_DIR / recipe["dest_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        zip_tmp = dest_dir / "_pkg.zip"
        ps = (
            f"$rel = Invoke-RestMethod 'https://api.github.com/repos/{recipe['repo']}/releases/latest'; "
            f"$asset = $rel.assets | Where-Object {{ $_.name -match '{recipe['asset_pattern']}' }} | Select-Object -First 1; "
            f"if (-not $asset) {{ throw 'Khong tim thay file ZIP release' }}; "
            f"Write-Output ('Downloading ' + $asset.name + '...'); "
            f"Invoke-WebRequest -Uri $asset.browser_download_url -OutFile '{zip_tmp}'; "
            f"Write-Output 'Extracting archive...'; "
            f"Expand-Archive -Path '{zip_tmp}' -DestinationPath '{dest_dir}' -Force; "
            f"Remove-Item '{zip_tmp}' -Force; "
            f"Write-Output ('Installed: ' + $asset.name)"
        )
        await log_cb("INFO", f"Đang tải & giải nén {label} (Latest) vào {dest_dir}...")
        rc, msg = await _run_powershell(ps, log_cb=log_cb, prefix=tool_id)
        if rc == 0:
            await log_cb("SUCCESS", f"Đã cài xong {label} vào {dest_dir}")
            return {"ok": True, "tool_id": tool_id, "message": msg}
        await log_cb("ERROR", f"Cài {label} thất bại: {msg}")
        return {"ok": False, "tool_id": tool_id, "message": msg}

    if rtype == "ps_github_msi_or_zip":
        dest_dir = TOOLS_DIR / recipe["dest_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        msi_tmp = dest_dir / "_pkg.msi"
        ps = (
            f"$rel = Invoke-RestMethod 'https://api.github.com/repos/{recipe['repo']}/releases/latest'; "
            f"$asset = $rel.assets | Where-Object {{ $_.name -match '{recipe['asset_pattern']}' }} | Select-Object -First 1; "
            f"if (-not $asset) {{ throw 'Khong tim thay file MSI release' }}; "
            f"Write-Output ('Downloading ' + $asset.name + '...'); "
            f"Invoke-WebRequest -Uri $asset.browser_download_url -OutFile '{msi_tmp}'; "
            f"Write-Output 'Running silent MSI installer...'; "
            f"Start-Process msiexec.exe -ArgumentList '/i', '{msi_tmp}', '/qn', '/norestart' -Wait; "
            f"Remove-Item '{msi_tmp}' -Force; "
            f"Write-Output ('Installed MSI: ' + $asset.name)"
        )
        await log_cb("INFO", f"Đang tải & cài đặt silent {label} (Latest)...")
        rc, msg = await _run_powershell(ps, log_cb=log_cb, prefix=tool_id)
        if rc == 0:
            await log_cb("SUCCESS", f"Đã cài xong {label}!")
            return {"ok": True, "tool_id": tool_id, "message": msg}
        await log_cb("ERROR", f"Cài {label} thất bại: {msg}")
        return {"ok": False, "tool_id": tool_id, "message": msg}

    if rtype == "ps_direct_zip":
        dest_dir = TOOLS_DIR / recipe["dest_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        zip_tmp = dest_dir / "_pkg.zip"
        ps = (
            f"Write-Output 'Downloading {recipe['url']}...'; "
            f"Invoke-WebRequest -Uri '{recipe['url']}' -OutFile '{zip_tmp}'; "
            f"Write-Output 'Extracting archive...'; "
            f"Expand-Archive -Path '{zip_tmp}' -DestinationPath '{dest_dir}' -Force; "
            f"Remove-Item '{zip_tmp}' -Force; "
            f"Write-Output 'Extracted to {dest_dir}'"
        )
        await log_cb("INFO", f"Đang tải & giải nén {label} vào {dest_dir} (có thể mất 1-2 phút)...")
        rc, msg = await _run_powershell(ps, log_cb=log_cb, prefix=tool_id)
        if rc == 0:
            await log_cb("SUCCESS", f"Đã cài xong {label} vào {dest_dir}")
            return {"ok": True, "tool_id": tool_id, "message": msg}
        await log_cb("ERROR", f"Tải {label} thất bại: {msg}")
        return {"ok": False, "tool_id": tool_id, "message": msg}

    if rtype == "ps_scrape_exe":
        dest_dir = TOOLS_DIR / recipe["dest_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        exe_tmp = dest_dir / recipe.get("exe_name", "installer_latest.exe")
        await log_cb("INFO", f"Đang tìm link tải bản mới nhất của {label} từ {recipe['page_url']}...")
        try:
            def _find_latest_exe_url() -> Optional[str]:
                req = urllib.request.Request(recipe["page_url"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    html = resp.read().decode("utf-8", errors="replace")
                matches = re.findall(recipe["pattern"], html)
                return matches[0] if matches else None

            dl_url = await asyncio.to_thread(_find_latest_exe_url)
            if not dl_url:
                import os
                await log_cb("WARN", f"Không tìm thấy link .exe trực tiếp, mở trang tải chính thức {recipe['page_url']}...")
                os.startfile(recipe["page_url"])
                return {"ok": True, "tool_id": tool_id, "opened_external": True, "message": f"Đã mở {recipe['page_url']}"}

            await log_cb("INFO", f"Đang tải {label} từ {dl_url}...")
            def _dl_exe() -> None:
                req = urllib.request.Request(dl_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=180) as resp, exe_tmp.open("wb") as out_f:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        out_f.write(chunk)

            await asyncio.to_thread(_dl_exe)
            await log_cb("INFO", f"Đã tải xong {exe_tmp}. Đang chạy bộ cài đặt silent...")
            proc = await asyncio.create_subprocess_exec(
                str(exe_tmp), "/S",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            await proc.wait()
            if proc.returncode == 0:
                await log_cb("SUCCESS", f"Đã cài đặt thành công {label}!")
                return {"ok": True, "tool_id": tool_id, "message": f"Installed {dl_url}"}
            import os
            await log_cb("WARN", f"Bộ cài trả về mã {proc.returncode}, mở giao diện cài đặt...")
            os.startfile(str(exe_tmp))
            return {"ok": True, "tool_id": tool_id, "opened_external": True, "message": f"Đã mở bộ cài {label}."}
        except Exception as exc:
            err_msg = str(exc).strip() or type(exc).__name__
            await log_cb("ERROR", f"Tải/cài {label} thất bại: {err_msg}")
            return {"ok": False, "tool_id": tool_id, "message": err_msg}

    if rtype == "ps_scrape_msi":
        dest_dir = TOOLS_DIR / recipe["dest_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        msi_tmp = dest_dir / "_pkg.msi"

        await log_cb("INFO", f"Đang tìm link tải bản mới nhất của {label} từ {recipe['page_url']}...")
        try:
            def _fetch_and_download() -> str:
                req = urllib.request.Request(recipe["page_url"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    html = resp.read().decode("utf-8", errors="replace")
                matches = []
                for m in re.finditer(recipe["pattern"], html):
                    full_url = urljoin(recipe["page_url"], m.group(0))
                    ver_str = m.group(1)
                    ver_tuple = tuple(int(x) for x in ver_str.split("."))
                    matches.append((ver_tuple, ver_str, full_url))
                if not matches:
                    raise RuntimeError("Không tìm thấy link .msi trên trang chủ Tellusim.")

                matches.sort(key=lambda x: x[0], reverse=True)
                chosen = matches[0]

                dl_url = chosen[2]
                dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(dl_req, timeout=180) as dl_resp, msi_tmp.open("wb") as out_f:
                    while True:
                        chunk = dl_resp.read(1024 * 256)
                        if not chunk:
                            break
                        out_f.write(chunk)
                return dl_url

            dl_url = await asyncio.to_thread(_fetch_and_download)
            await log_cb("INFO", f"Đã tải xong {dl_url}. Đang cài đặt silent (msiexec)...")
            proc = await asyncio.create_subprocess_exec(
                "msiexec.exe", "/i", str(msi_tmp), "/qn", "/norestart",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            await proc.wait()
            msi_tmp.unlink(missing_ok=True)
            if proc.returncode == 0:
                await log_cb("SUCCESS", f"Đã cài đặt thành công {label}!")
                return {"ok": True, "tool_id": tool_id, "message": f"Installed {dl_url}"}
            await log_cb("ERROR", f"msiexec trả về mã lỗi {proc.returncode}")
            return {"ok": False, "tool_id": tool_id, "message": f"msiexec exit {proc.returncode}"}
        except Exception as exc:
            msi_tmp.unlink(missing_ok=True)
            await log_cb("ERROR", f"Cài {label} thất bại: {exc}")
            return {"ok": False, "tool_id": tool_id, "message": str(exc)}

    return {"ok": False, "tool_id": tool_id, "message": "Unsupported recipe"}
