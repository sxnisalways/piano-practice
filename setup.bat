@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ==================================================
echo   Piano Practice Local Tool Setup (Python + FFmpeg + Git)
echo ==================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [1/4] Installing Python 3.11 via winget...
    winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [1/4] Python found.
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [2/4] Installing FFmpeg via winget...
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [2/4] FFmpeg found.
)

where git >nul 2>nul
if errorlevel 1 (
    echo [3/5] Installing Git via winget...
    winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [3/5] Git found.
)

where deno >nul 2>nul
if errorlevel 1 (
    echo [4/5] Installing Deno JS runtime via winget...
    winget install -e --id DenoLand.Deno --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [4/5] Deno found.
)

set "PY_EXE="
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not defined PY_EXE (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        set "PY_EXE=%%P"
        goto :found_py
    )
)
:found_py
if not defined PY_EXE (
    echo [ERROR] Python 3.11 not found. Please close and reopen terminal after installation.
    pause
    exit /b 1
)

echo.
echo [4/4] Creating .venv and installing CPU-only dependencies...
if not exist "local_tool\.venv\Scripts\python.exe" (
    "%PY_EXE%" -m venv local_tool\.venv
)

local_tool\.venv\Scripts\python.exe -m pip install --upgrade pip setuptools wheel
local_tool\.venv\Scripts\pip.exe install "torch==2.5.1+cpu" "torchaudio==2.5.1+cpu" --index-url https://download.pytorch.org/whl/cpu
local_tool\.venv\Scripts\pip.exe install -r local_tool\requirements.txt
local_tool\.venv\Scripts\pip.exe install demucs --no-deps
local_tool\.venv\Scripts\pip.exe install basic-pitch --no-deps
local_tool\.venv\Scripts\pip.exe install transkun --no-deps

echo.
echo Generating sample songs and icons...
local_tool\.venv\Scripts\python.exe local_tool\generate_samples.py

echo.
echo Setup complete! Double-click start_tool.bat to launch.
pause
