@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if errorlevel 1 goto failure
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failure
rem Optional drone-survey imagery support; CAD conversion works without it.
".venv\Scripts\python.exe" -m pip install -r requirements-survey.txt
if errorlevel 1 echo Survey imagery support was not installed; CAD conversion is unaffected.
echo.
echo Setup complete. Open Start MinePlan Earth.cmd to launch.
pause
exit /b 0
:failure
echo Setup failed. Read the error above.
pause
exit /b 1
