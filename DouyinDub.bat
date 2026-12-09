@echo off
rem Douyin Dub - file DUY NHAT can mo. Bam dup: hien menu (de yen 10 giay = mo ung dung).
rem Keo tha 1 file video vao file nay = dich luon video do.
rem Goi tu dong lenh:  DouyinDub.bat start | install | seedvc | check | clean | dub video.mp4 --burn-subs ...
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
rem Python, thu vien, bo nho dem deu nam trong thu muc app\cache (khong dung o C)
set "UV_CACHE_DIR=%~dp0cache\uv"
set "UV_PYTHON_INSTALL_DIR=%~dp0cache\python"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_LINK_MODE=hardlink"
set "UV_NO_PROGRESS="
set "UV_PYTHON_INSTALL_BIN=0"
set "UV_PYTHON_INSTALL_REGISTRY=0"
set "UV_PYTHON_BIN_DIR=%~dp0cache\python\bin"
set "UV_TOOL_DIR=%~dp0cache\uv-tools"
set "UV_TOOL_BIN_DIR=%~dp0cache\uv-tools\bin"
set "UV_NO_CONFIG=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONHOME="
set "PYTHONPATH="
set "VIRTUAL_ENV="
rem File tam cung o thu muc app (TEMP mac dinh cua Windows nam o o C)
if not exist "%~dp0cache\tmp" mkdir "%~dp0cache\tmp"
set "TEMP=%~dp0cache\tmp"
set "TMP=%~dp0cache\tmp"

call :find_uv
if not defined UV (
  echo Lan dau: tai cong cu uv + ffmpeg vao thu muc app\tools ...
  powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0setup\bootstrap.ps1"
  if errorlevel 1 goto failed
  call :find_uv
)
if not defined UV goto failed

rem Co tham so: chay thang, khong hien menu
if "%~1"=="" goto menu
if exist "%~1" (
  call :manager dub %*
  pause
  exit /b
)
call :manager %*
exit /b

:menu
cls
echo ==================================================
echo                 DOUYIN DUB
echo ==================================================
echo   1. Mo ung dung (giao dien web)        [mac dinh]
echo   2. Dich 1 video bang dong lenh
echo   3. Cai / sua thu vien
echo   4. Cai / sua Seed-VC (giong giong nguoi goc)
echo   5. Bat / tat VieNeu (clone giong tieng Viet)
echo   6. Cap nhat trinh tai video (yt-dlp)
echo   7. Kiem tra may
echo   8. Tai san model
echo   9. Don dep (file tam, bo nho dem cai dat)
echo   C. Don o C (chuyen ffmpeg/uv/Ollama sang thu muc app)
echo   0. Thoat
echo ==================================================
choice /c 1234567890C /n /t 10 /d 1 /m "Chon (10 giay khong chon = 1): "
set "OPT=%errorlevel%"
if "%OPT%"=="1" goto opt_start
if "%OPT%"=="2" goto opt_dub
if "%OPT%"=="3" goto opt_install
if "%OPT%"=="4" call :manager seedvc & goto done
if "%OPT%"=="5" goto opt_vieneu
if "%OPT%"=="6" call :manager ytdlp & goto done
if "%OPT%"=="7" call :manager check & goto done
if "%OPT%"=="8" call :manager models & goto done
if "%OPT%"=="9" call :manager clean & goto done
if "%OPT%"=="10" exit /b 0
if "%OPT%"=="11" goto opt_clean_c
goto menu

:opt_start
call :manager start
if errorlevel 1 goto failed
exit /b 0

:opt_dub
echo.
echo Keo tha file video vao day (hoac dan link Douyin) roi Enter:
set "SRC="
set /p "SRC=> "
if not defined SRC goto menu
echo Them tuy chon? (vd: --burn-subs --tts vc). Enter = --burn-subs
set "OPTS="
set /p "OPTS=> "
if not defined OPTS set "OPTS=--burn-subs"
call :manager dub %SRC% %OPTS%
goto done

:opt_install
echo.
echo   1. Card / driver moi (CUDA 12.8, gom ca RTX 50xx)   [mac dinh]
echo   2. Driver NVIDIA cu (CUDA 12.6)
choice /c 12 /n /t 10 /d 1 /m "Chon: "
if errorlevel 2 (call :manager install --cuda cu126) else (call :manager install --cuda cu128)
goto done

:opt_vieneu
choice /c BT /n /m "B = Bat VieNeu, T = Tat VieNeu: "
if errorlevel 2 (call :manager vieneu off) else (call :manager vieneu on)
goto done

:opt_clean_c
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0setup\clean_c.ps1"
goto done

:done
echo.
pause
goto menu

:failed
echo.
echo Co loi. Chup man hinh cua so nay gui lai, kem file log: %~dp0cache\install.log
pause
exit /b 1

rem ---------------------------------------------------------------- ham
:find_uv
set "UV="
if exist "%~dp0tools\uv\uv.exe" set "UV=%~dp0tools\uv\uv.exe"
if exist "%~dp0tools\uv\bin\uv.exe" set "UV=%~dp0tools\uv\bin\uv.exe"
exit /b 0

:manager
"%UV%" run --no-project --python 3.11 --quiet "%~dp0setup\manager.py" %*
exit /b %errorlevel%
