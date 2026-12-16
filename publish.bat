@echo off
setlocal
cd /d "%~dp0"

set "GIT_EXE=git"
where git >nul 2>nul
if errorlevel 1 (
    if exist "C:\Program Files\Git\cmd\git.exe" (
        set "GIT_EXE=C:\Program Files\Git\cmd\git.exe"
    ) else (
        echo [ERROR] Git not found. Please install Git first.
        pause
        exit /b 1
    )
)

"%GIT_EXE%" rev-parse --is-inside-work-tree >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Not a Git repository. Please initialize git and add remote origin first.
    pause
    exit /b 1
)

"%GIT_EXE%" remote get-url origin >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Git remote 'origin' is not configured.
    pause
    exit /b 1
)

echo [1/3] Staging docs/ ...
"%GIT_EXE%" add docs

"%GIT_EXE%" diff --cached --quiet
if not errorlevel 1 (
    echo No new changes in docs/ to publish.
    pause
    exit /b 0
)

for /f "tokens=1-3 delims=/ " %%a in ("%date%") do set "DSTR=%%c-%%a-%%b"
set "TSTR=%time:~0,5%"
set "TSTR=%TSTR: =0%"

echo [2/3] Committing changes...
"%GIT_EXE%" commit -m "Update piano songs %DSTR% %TSTR%"
if errorlevel 1 (
    echo [ERROR] Git commit failed.
    pause
    exit /b 1
)

echo [3/3] Pushing to GitHub Pages...
"%GIT_EXE%" push
if errorlevel 1 (
    echo [ERROR] Git push failed. Check your internet connection or GitHub login.
    pause
    exit /b 1
)

echo.
echo Published successfully! Refresh your iPad browser/app in ~1 minute.
pause
