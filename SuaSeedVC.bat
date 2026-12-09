@echo off
rem Cai / sua Seed-VC tron goi roi chay thu doi giong that. Chay lai bao nhieu lan cung duoc.
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Chua cai app. Chay DouyinDub.bat truoc.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" sua_seedvc.py
echo.
pause
