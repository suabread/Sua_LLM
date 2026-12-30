@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Please run setup.cmd first.
    pause
    exit /b 1
)
set PYTHONUTF8=1
.venv\Scripts\python.exe -m pip install -r requirements-media.txt || goto failed
.venv\Scripts\python.exe scripts\setup_media.py || goto failed
echo Media setup complete. Restart Sua to use voice and vision.
exit /b 0
:failed
echo Could not install media support. Check the message above.
pause
exit /b 1
