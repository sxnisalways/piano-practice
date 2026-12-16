@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "GIT_EXE=git"
where git >nul 2>nul
if errorlevel 1 (
    if exist "C:\Program Files\Git\cmd\git.exe" (
        set "GIT_EXE=C:\Program Files\Git\cmd\git.exe"
    ) else (
        echo [ข้อผิดพลาด] ไม่พบ Git ในเครื่อง กรุณาติดตั้ง Git ก่อน
        pause
        exit /b 1
    )
)

"%GIT_EXE%" rev-parse --is-inside-work-tree >nul 2>nul
if errorlevel 1 (
    echo ==================================================
    echo   ยังไม่ได้ตั้งค่า Git Repository สำหรับโปรเจกต์นี้
    echo ==================================================
    echo กรุณาทำตามขั้นตอนนี้ครั้งเดียว:
    echo   1. สร้าง Repository เปล่าบน GitHub
    echo   2. เปิด PowerShell ในโฟลเดอร์นี้แล้วรัน:
    echo      git init
    echo      git branch -M main
    echo      git add .
    echo      git commit -m "Initial piano practice project"
    echo      git remote add origin https://github.com/USERNAME/REPO.git
    echo      git push -u origin main
    echo   3. เปิด GitHub Settings -^> Pages -^> เลือก Branch: main /docs
    echo ==================================================
    pause
    exit /b 1
)

"%GIT_EXE%" remote get-url origin >nul 2>nul
if errorlevel 1 (
    echo [แจ้งเตือน] ยังไม่ได้ผูก remote origin กรุณารัน:
    echo   git remote add origin https://github.com/USERNAME/REPO.git
    pause
    exit /b 1
)

echo [1/3] กำลังเตรียมไฟล์ในโฟลเดอร์ docs/ ...
"%GIT_EXE%" add docs

"%GIT_EXE%" diff --cached --quiet
if not errorlevel 1 (
    echo ไม่มีไฟล์เพลงใหม่หรือการแก้ไขใน docs/ ที่ต้องส่งขึ้น GitHub
    pause
    exit /b 0
)

for /f "tokens=1-3 delims=/ " %%a in ("%date%") do set "DSTR=%%c-%%a-%%b"
set "TSTR=%time:~0,5%"
set "TSTR=%TSTR: =0%"

echo [2/3] กำลังบันทึกการเปลี่ยนแปลง (Commit)...
"%GIT_EXE%" commit -m "Update piano songs %DSTR% %TSTR%"
if errorlevel 1 (
    echo [ข้อผิดพลาด] Commit ไม่สำเร็จ (อาจต้องตั้งค่า git user.name และ user.email)
    pause
    exit /b 1
)

echo [3/3] กำลังส่งขึ้น GitHub Pages (Push)...
"%GIT_EXE%" push
if errorlevel 1 (
    echo [ข้อผิดพลาด] Push ไม่สำเร็จ กรุณาตรวจสอบอินเทอร์เน็ตหรือสิทธิ์ GitHub
    pause
    exit /b 1
)

echo.
echo ==================================================
echo   ส่งเพลงขึ้น GitHub Pages เรียบร้อยแล้ว!
echo   รอประมาณ 1 นาที แล้วรีเฟรชหน้าเว็บหรือแอปบน iPad ได้เลย
echo ==================================================
pause
