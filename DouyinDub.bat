@echo off
rem Douyin Dub: first run installs everything, then opens the app in your browser.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto install
".venv\Scripts\python.exe" -c "import fastapi, uvicorn" 1>nul 2>nul || goto install
goto run
:install
echo ===============================================================
echo  First run: installing everything (about 10-20 minutes)...
echo ===============================================================
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0setup_windows.ps1" -SkipModels
if errorlevel 1 (
  echo.
  echo Install failed. Take a screenshot of this window and send it.
  pause
  exit /b 1
)
:run
echo Starting Douyin Dub... (close this window to quit)
".venv\Scripts\python.exe" server.py
if errorlevel 1 pause
