@echo off
cd /d "%~dp0"

if not exist "local_tool\.venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found. Please run setup.bat first.
    pause
    exit /b 1
)

echo Starting Piano Practice Local Transcriber at http://127.0.0.1:8765 ...
echo (Keep this window open while using the tool. Close it to stop the server.)
echo.

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

start "" /B cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:8765"
"local_tool\.venv\Scripts\python.exe" "local_tool\server.py"

if errorlevel 1 (
    echo.
    echo [ERROR] Server exited with an error.
    pause
)
