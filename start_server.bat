@echo off
title FoodBridge - Enterprise Backend Server
echo ======================================================
echo   FoodBridge Enterprise FastAPI & AI Backend Server
echo ======================================================
echo.

cd /d "%~dp0"

set "JAVA_HOME=C:\Program Files\Android\Android Studio1\jbr"
set "OPENBLAS_NUM_THREADS=1"
set "MKL_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"

echo [1/2] Verifying Virtual Environment...
if exist "venv\Scripts\uvicorn.exe" (
    echo [2/2] Launching Fast Uvicorn Server on http://0.0.0.0:8000...
    venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir app
) else (
    echo [2/2] Launching with global Python Uvicorn...
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir app
)

pause
