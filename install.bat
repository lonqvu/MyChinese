@echo off
rem Re-install / repair. Options: install.bat -WithSeedVC   |   install.bat -Cuda cu126
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0setup_windows.ps1" %*
pause
