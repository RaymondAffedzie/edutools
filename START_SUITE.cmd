@echo off
setlocal EnableExtensions
cd /d "%~dp0"

REM Start both suite modules locally:
REM   Module A (EduTools)  → http://127.0.0.1:5000  (+ /suite)
REM   Module B (GCIHS)     → http://127.0.0.1:5001
REM
REM Optional: set MODULE_B_DIR to the GCIHS_Results_Automation_Staff folder.

if not defined PORT set PORT=5000
if not defined MODULE_B_URL set MODULE_B_URL=http://127.0.0.1:5001

echo === Staff Suite launcher ===
echo Module A (EduTools):  http://127.0.0.1:%PORT%/suite
echo Module B URL:         %MODULE_B_URL%
echo Shared PEACE registry: %%LOCALAPPDATA%%\GCIHS_Staff\my_peace_sheets.json
echo.

if not defined MODULE_B_DIR (
  if exist "%~dp0..\GCIHS_Results_Automation_Staff\app.py" (
    set "MODULE_B_DIR=%~dp0..\GCIHS_Results_Automation_Staff"
  )
)

if defined MODULE_B_DIR if exist "%MODULE_B_DIR%\app.py" (
  echo Starting Module B from: %MODULE_B_DIR% ^(PORT=5001^)
  start "GCIHS Module B" cmd /c "cd /d \"%MODULE_B_DIR%\" && set PORT=5001 && set MODULE_A_URL=http://127.0.0.1:%PORT% && call START_APPLICATION.cmd"
) else (
  echo Module B folder not found. Set MODULE_B_DIR, or start it with PORT=5001 START_APPLICATION.cmd
)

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

echo Starting Module A (EduTools)…
"%PY%" app.py
pause
