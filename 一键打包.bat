@echo off
setlocal EnableExtensions
title LocalDigest One-Click Package
chcp 65001 >nul 2>&1
cd /d "%~dp0"

rem ============================================================
rem  LocalDigest one-click packager
rem  All prompts are printed by tools/package.py (UTF-8 aware).
rem ============================================================

set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] No usable Python found. Put a .venv here or add Python to PATH.
    pause
    exit /b 1
)

"%PY%" tools\package.py %*
set "RC=%errorlevel%"

echo.
if not "%RC%"=="0" (
    echo [FAILED] Packaging exited with code %RC%. See messages above.
) else (
    echo [DONE] Packaging finished successfully.
)
echo.
pause
exit /b %RC%
