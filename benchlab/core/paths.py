"""Centralized runtime & bundle path helpers (source run vs PyInstaller frozen EXE)."""

from __future__ import annotations

import sys
from pathlib import Path


def get_app_root() -> Path:
    """Return writable workspace root (folder containing BenchLabPro.exe when frozen, or repo root)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_bundle_root() -> Path:
    """Return read-only bundled resource root (_MEIPASS when frozen, or repo root)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[2]
