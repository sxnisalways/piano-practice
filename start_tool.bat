@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist "local_tool\.venv\Scripts\python.exe" (
    echo [แจ้งเตือน] ยังไม่พบสภาพแวดล้อม .venv กรุณารัน setup.bat ก่อนครับ
    pause
    exit /b 1
)

echo กำลังเปิดระบบแกะคลิปเปียโนที่ http://127.0.0.1:8765 ...
echo (ปิดหน้าต่างนี้เมื่อต้องการหยุดโปรแกรม)
start "" "http://127.0.0.1:8765"
local_tool\.venv\Scripts\python.exe local_tool\server.py
pause
