@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto failed
)
if not exist ".venv\Scripts\pip.exe" (
    .venv\Scripts\python.exe -m ensurepip || goto failed
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
.venv\Scripts\python.exe scripts\setup_runtime.py || goto failed
echo Setup complete. Launch Sua with start.cmd.
exit /b 0
:failed
echo Setup failed. Check the error above.
pause
exit /b 1
