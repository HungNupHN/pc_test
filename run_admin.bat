@echo off
setlocal EnableExtensions
cd /d "%~dp0"

:: Tu dong yeu cau quyen Administrator neu chua co
net session >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [BenchLab Pro] Dang yeu cau quyen Administrator...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
    exit /b 0
)

cd /d "%~dp0"
title BenchLab Pro Server (Admin)

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Chua tim thay .venv\Scripts\python.exe!
    echo         Hay chay setup_env.bat truoc de cai dat moi truong Python.
    pause
    exit /b 1
)

echo ============================================================
echo   BenchLab Pro - Khoi dong Server (Administrator)
echo   Thu muc: %CD%
echo ============================================================
echo.

.venv\Scripts\python.exe main.py --remote %*
if %ERRORLEVEL% neq 0 (
    echo.
    echo [ERROR] BenchLab Pro da dung voi ma loi %ERRORLEVEL%.
    pause
)
exit /b %ERRORLEVEL%
