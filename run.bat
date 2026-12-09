@echo off
rem Usage: run.bat video.mp4 [--burn-subs] [--tts vc|eleven|edge] ...  (output: jobs\<video name>\output.mp4)
if "%~1"=="" (echo Usage: run.bat video.mp4 --burn-subs & exit /b 1)
"%~dp0.venv\Scripts\python.exe" "%~dp0douyin_dub.py" %* --out "%~dp0jobs\%~n1"
