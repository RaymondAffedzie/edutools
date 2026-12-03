@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not defined PORT set PORT=5000

echo === EduTools Staff Suite (unified) ===
echo Suite:            http://127.0.0.1:%PORT%/suite
echo Stage A PEACE:    http://127.0.0.1:%PORT%/score-sheet
echo Stage B ISMS:     http://127.0.0.1:%PORT%/results/
echo Shared PEACE registry: %%LOCALAPPDATA%%\GCIHS_Staff\my_peace_sheets.json
echo.

start "" "http://127.0.0.1:%PORT%/suite"

if exist "venv\Scripts\python.exe" (
  set "PY=venv\Scripts\python.exe"
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Python not found. Install Python 3.10+ or create venv.
    pause
    exit /b 1
  )
  set "PY=python"
)

"%PY%" app.py
pause
