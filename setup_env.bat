@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================
echo   BenchLab Pro - Windows Python Environment Setup
echo   Thu muc lam viec: %CD%
echo ============================================================
echo.

set "PYTHON_CMD="

:: 1. Neu da co .venv -> kiem tra va thu cai deps luon
if exist ".venv\Scripts\python.exe" (
    echo [INFO] Da co san .venv\Scripts\python.exe
    goto :try_pip
)

:: 2. Uu tien tim Python 3.12 truoc, sau do moi lay Python bat ky trong PATH
py -3.12 --version >nul 2>&1
if !ERRORLEVEL!==0 (
    set "PYTHON_CMD=py -3.12"
    goto :create_venv_pip
)

if exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
    set "PYTHON_CMD=%LocalAppData%\Programs\Python\Python312\python.exe"
    goto :create_venv_pip
)

if exist "%ProgramFiles%\Python312\python.exe" (
    set "PYTHON_CMD=%ProgramFiles%\Python312\python.exe"
    goto :create_venv_pip
)

where python >nul 2>&1
if !ERRORLEVEL!==0 (
    for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set "PY_VER=%%v"
    echo [INFO] Phat hien Python !PY_VER! trong PATH.
    set "PYTHON_CMD=python"
    goto :create_venv_pip
)

:: Khong co Python nao -> nhay thang sang uv (uv tu tai Python 3.12 rat nhanh)
echo [INFO] Khong tim thay Python trong he thong. Chuyen sang uv...
goto :fallback_uv

:create_venv_pip
echo [1/4] Dang tao moi truong ao .venv bang %PYTHON_CMD%...
%PYTHON_CMD% -m venv .venv
if not exist ".venv\Scripts\python.exe" (
    echo [WARN] Tao .venv bang Python he thong that bai. Chuyen sang uv...
    goto :fallback_uv
)

:try_pip
echo [2/4] Thu cai dat thu vien bang PIP...
.venv\Scripts\python.exe -m ensurepip --upgrade >nul 2>&1
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[analytics,gui-auto]"
if !ERRORLEVEL!==0 (
    echo [OK] Cai dat full extras bang PIP thanh cong!
    goto :verify
)

echo.
echo [WARN] Cai dat bang PIP that bai (co the do phien ban Python khong tuong thich).
echo [WARN] Dang tu dong chuyen sang phuong an du phong: UV + Python 3.12...
echo.

:fallback_uv
:: Them duong dan mac dinh cua uv vao PATH phien hien tai
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"

where uv >nul 2>&1
if !ERRORLEVEL! neq 0 (
    echo [UV] Chua co uv. Dang tu dong tai va cai dat uv...
    powershell -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
)

where uv >nul 2>&1
if !ERRORLEVEL! neq 0 (
    echo [WARN] Khong the cai uv. Thu cai goi loi bang PIP...
    .venv\Scripts\python.exe -m pip install -e .
    goto :verify
)

echo [UV] Dang tao lai .venv sach voi Python 3.12 (tu dong tai neu chua co)...
uv venv .venv --python 3.12 --clear
if !ERRORLEVEL! neq 0 (
    echo [WARN] Khong tao duoc venv 3.12, thu tao venv mac dinh bang uv...
    uv venv .venv --clear
)

echo [3/4] Dang cai dat full thu vien bang UV...
uv pip install --python .venv\Scripts\python.exe -e ".[analytics,gui-auto]"
if !ERRORLEVEL! neq 0 (
    echo [WARN] Cai full extras bang UV gap loi, thu cai goi loi...
    uv pip install --python .venv\Scripts\python.exe -e .
)

:verify
echo [4/4] Kiem tra cac module cot loi...
.venv\Scripts\python.exe -c "import sys, fastapi, uvicorn, pydantic, psutil, yaml; print(f'[OK] Core dependencies san sang tren Python {sys.version.split()[0]}!')"
if !ERRORLEVEL! neq 0 (
    echo [ERROR] Kiem tra thu vien that bai! Hay kiem tra ket noi mang hoac log o tren.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   HOAN TAT! Ban co the chay BenchLab Pro bang lenh:
echo     .venv\Scripts\python.exe main.py --remote
echo ============================================================
pause
exit /b 0