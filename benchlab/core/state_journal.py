"""Write-ahead state journal (run_journal.json) for crash/abort tracking and resume."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Dict, List


class StateJournal:
    """Atomically persists per-test execution progress inside run_dir/run_journal.json."""

    def __init__(self, run_dir: Path, selected_tests: List[str]) -> None:
        self.path = run_dir / "run_journal.json"
        self.data: Dict[str, Any] = {
            "started_at": dt.datetime.now().astimezone().isoformat(),
            "status": "RUNNING",
            "selected_tests": selected_tests,
            "completed_tests": [],
            "failed_tests": [],
            "current_test": None,
        }
        self._flush()

    def mark_current(self, test_id: str) -> None:
        self.data["current_test"] = test_id
        self._flush()

    def mark_completed(self, test_id: str) -> None:
        if test_id not in self.data["completed_tests"]:
            self.data["completed_tests"].append(test_id)
        if self.data["current_test"] == test_id:
            self.data["current_test"] = None
        self._flush()

    def mark_failed(self, test_id: str, error: str) -> None:
        self.data["failed_tests"].append({"test_id": test_id, "error": error})
        self._flush()

    def finish(self, status: str) -> None:
        self.data["status"] = status
        self.data["current_test"] = None
        self.data["finished_at"] = dt.datetime.now().astimezone().isoformat()
        self._flush()

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
