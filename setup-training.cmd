@echo off
setlocal
cd /d "%~dp0"
set "VENV=runtime\training\.train-venv"
set "PY=%VENV%\Scripts\python.exe"
where uv >nul 2>&1
if errorlevel 1 goto pip
if not exist "%PY%" uv venv "%VENV%" --python 3.11 || goto failed
uv pip install --python "%PY%" --index-url https://download.pytorch.org/whl/cpu "torch==2.8.0+cpu" || goto failed
uv pip install --python "%PY%" -r scripts\training\requirements.txt || goto failed
goto weights
:pip
if not exist "%PY%" python -m venv "%VENV%" || goto failed
if not exist "%VENV%\Scripts\pip.exe" "%PY%" -m ensurepip || goto failed
"%PY%" -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.8.0+cpu" || goto failed
"%PY%" -m pip install -r scripts\training\requirements.txt || goto failed
:weights
"%PY%" scripts\training\setup_base.py || goto failed
echo CPU LoRA training is ready. See scripts\training\README.md.
exit /b 0
:failed
echo Training setup failed. Check the error above.
exit /b 1
