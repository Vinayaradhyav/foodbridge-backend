@echo off
title FoodBridge - Automated Database Backup Tool
echo ======================================================
echo   FoodBridge Enterprise Automated Database Backup
echo ======================================================
echo.

cd /d "%~dp0"

if exist "venv\Scripts\python.exe" (
    echo [INFO] Running backup via Python Virtual Environment...
    venv\Scripts\python.exe backup_cli.py --create automated_cli
) else (
    echo [INFO] Running backup via Global Python...
    python backup_cli.py --create automated_cli
)

echo.
echo ======================================================
echo Backup operation finished. Press any key to exit.
echo ======================================================
pause >nul
