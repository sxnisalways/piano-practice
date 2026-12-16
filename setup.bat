@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ==================================================
echo   ติดตั้งระบบแกะคลิปเปียโน (Python 3.11 + FFmpeg + Git)
echo ==================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [1/4] กำลังติดตั้ง Python 3.11 ผ่าน winget...
    winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [1/4] พบ Python แล้ว
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [2/4] กำลังติดตั้ง FFmpeg ผ่าน winget...
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [2/4] พบ FFmpeg แล้ว
)

where git >nul 2>nul
if errorlevel 1 (
    echo [3/4] กำลังติดตั้ง Git ผ่าน winget...
    winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements --silent
) else (
    echo [3/4] พบ Git แล้ว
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
    echo [ข้อผิดพลาด] ไม่พบ Python 3.11 กรุณาปิดหน้าต่างนี้แล้วเปิดใหม่หลังติดตั้งเสร็จ
    pause
    exit /b 1
)

echo.
echo [4/4] กำลังสร้างสภาพแวดล้อม .venv และติดตั้งแพ็กเกจ (CPU-only)...
if not exist "local_tool\.venv\Scripts\python.exe" (
    "%PY_EXE%" -m venv local_tool\.venv
)

local_tool\.venv\Scripts\python.exe -m pip install --upgrade pip setuptools wheel
local_tool\.venv\Scripts\pip.exe install "torch==2.5.1+cpu" "torchaudio==2.5.1+cpu" --index-url https://download.pytorch.org/whl/cpu
local_tool\.venv\Scripts\pip.exe install -r local_tool\requirements.txt
local_tool\.venv\Scripts\pip.exe install demucs --no-deps
local_tool\.venv\Scripts\pip.exe install basic-pitch --no-deps

echo.
echo กำลังสร้างเพลงตัวอย่างและไอคอน...
local_tool\.venv\Scripts\python.exe local_tool\generate_samples.py

echo.
echo ==================================================
echo   ติดตั้งเสร็จสมบูรณ์! ดับเบิลคลิก start_tool.bat เพื่อเริ่มใช้งาน
echo ==================================================
pause
