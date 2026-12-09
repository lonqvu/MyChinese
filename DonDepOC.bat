@echo off
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0don_dep_o_C.ps1"
if errorlevel 1 (
  echo.
  echo Co loi. Xem log: %~dp0cache\don_dep_o_C.log
)
pause
