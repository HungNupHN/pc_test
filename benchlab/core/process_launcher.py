"""Process Launcher using pywin32 Job Objects & Task Scheduler (for medium_user apps)."""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path
from typing import List, Optional, Sequence

IS_WINDOWS = sys.platform == "win32"


class ProcessLauncher:
    """Manages child process trees via Win32 Job Objects and non-elevated launches."""

    def __init__(self) -> None:
        self._job_handle = None
        self._active_procs: List[subprocess.Popen] = []
        if IS_WINDOWS:
            self._init_job_object()

    def _init_job_object(self) -> None:
        try:
            import win32job

            job = win32job.CreateJobObject(None, f"BenchLab_Job_{uuid.uuid4().hex[:8]}")
            info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
            self._job_handle = job
        except Exception:
            self._job_handle = None

    def launch_managed(
        self,
        cmd: Sequence[str],
        cwd: Optional[Path] = None,
        integrity: str = "inherit",
    ) -> Optional[subprocess.Popen]:
        """Launch a process. Use integrity='medium_user' via Explorer Shell / Task Scheduler."""
        if IS_WINDOWS and integrity == "medium_user":
            if self._launch_via_explorer_shell(cmd, cwd):
                return None
            if self._launch_medium_user_task(cmd, cwd):
                return None

        proc = subprocess.Popen(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._active_procs.append(proc)
        if IS_WINDOWS and self._job_handle is not None:
            try:
                import win32api
                import win32con
                import win32job

                handle = win32api.OpenProcess(win32con.PROCESS_ALL_ACCESS, False, proc.pid)
                win32job.AssignProcessToJobObject(self._job_handle, handle)
                win32api.CloseHandle(handle)
            except Exception:
                pass
        return proc

    def _launch_via_explorer_shell(self, cmd: Sequence[str], cwd: Optional[Path]) -> bool:
        """Ask explorer.exe (Desktop Shell) to launch the app as medium_user, identical to manual double-click."""
        coinit = False
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            coinit = True
            SWC_DESKTOP = 8
            SWFO_NEEDDISPATCH = 1
            shell_windows = win32com.client.Dispatch("{9BA05972-F6A8-11CF-A442-00A0C90A8F39}")
            hwnd_ref = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            disp = shell_windows.FindWindowSW(0, 0, SWC_DESKTOP, hwnd_ref, SWFO_NEEDDISPATCH)
            if disp is None:
                return False
            args = subprocess.list2cmdline(list(cmd[1:])) if len(cmd) > 1 else ""
            work_dir = str(cwd) if cwd else ""
            disp.Document.Application.ShellExecute(str(cmd[0]), args, work_dir, "open", 1)
            return True
        except Exception:
            return False
        finally:
            if coinit:
                try:
                    import pythoncom

                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def _launch_medium_user_task(self, cmd: Sequence[str], cwd: Optional[Path]) -> bool:
        """Use Windows Task Scheduler COM (InteractiveToken) to run as standard user from Admin."""
        try:
            import win32com.client

            scheduler = win32com.client.Dispatch("Schedule.Service")
            scheduler.Connect()
            root_folder = scheduler.GetFolder("\\")
            task_def = scheduler.NewTask(0)
            task_def.RegistrationInfo.Description = "BenchLab medium_user launcher"
            task_def.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
            task_def.Principal.RunLevel = 0   # TASK_RUNLEVEL_LUA (standard user)
            task_def.Settings.Enabled = True
            task_def.Settings.Priority = 5    # NORMAL_PRIORITY_CLASS (avoid default 7 = BelowNormal + Low I/O)
            task_def.Settings.DeleteExpiredTaskAfter = "PT1M"

            action = task_def.Actions.Create(0)  # TASK_ACTION_EXEC
            action.Path = str(cmd[0])
            if len(cmd) > 1:
                action.Arguments = subprocess.list2cmdline(list(cmd[1:]))
            if cwd:
                action.WorkingDirectory = str(cwd)

            task_name = f"BenchLab_Run_{uuid.uuid4().hex[:8]}"
            registered = root_folder.RegisterTaskDefinition(
                task_name, task_def, 6, None, None, 3  # TASK_CREATE_OR_UPDATE
            )
            registered.Run(None)
            root_folder.DeleteTask(task_name, 0)
            return True
        except Exception:
            return False

    def kill_all(self) -> None:
        """Terminate all managed processes immediately (used by Emergency Stop)."""
        if IS_WINDOWS and self._job_handle is not None:
            try:
                import win32job

                win32job.TerminateJobObject(self._job_handle, 1)
            except Exception:
                pass
        for proc in self._active_procs:
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._active_procs.clear()
