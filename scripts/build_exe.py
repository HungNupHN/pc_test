#!/usr/bin/env python3
"""Build standalone Windows executable dist/BenchLabPro_v0.1.0.exe using PyInstaller."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    from benchlab import __version__

    exe_name = f"BenchLabPro_v{__version__}"
    sep = ";" if sys.platform == "win32" else ":"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--uac-admin",
        "--name",
        exe_name,
        "--add-data",
        f"{PROJECT_ROOT / 'benchlab' / 'ui' / 'web_ui'}{sep}benchlab/ui/web_ui",
        "--add-data",
        f"{PROJECT_ROOT / 'benchlab' / 'config'}{sep}benchlab/config",
        "--collect-data",
        "rapidocr_onnxruntime",
        "--collect-data",
        "webview",
        "--collect-all",
        "clr_loader",
        "--collect-all",
        "pythonnet",
        "--collect-all",
        "onnxruntime",
        "--collect-submodules",
        "benchlab",
        "--collect-submodules",
        "uvicorn",
        "--collect-submodules",
        "websockets",
        "--hidden-import",
        "wmi",
        "--hidden-import",
        "win32com.client",
        "--hidden-import",
        "pythoncom",
        "--hidden-import",
        "pywintypes",
        "--hidden-import",
        "comtypes",
        "--hidden-import",
        "uiautomation",
        "--hidden-import",
        "pystray",
        "--hidden-import",
        "mss",
        "--hidden-import",
        "cv2",
        "--hidden-import",
        "shapely",
        "--hidden-import",
        "pyclipper",
        str(PROJECT_ROOT / "main.py"),
    ]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd, cwd=str(PROJECT_ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
