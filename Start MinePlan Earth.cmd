@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: creating the local Python environment...
  python -m venv .venv
  if errorlevel 1 goto failure
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failure
)
rem Existing environments may predate the IBM engine dependencies.
".venv\Scripts\python.exe" -c "import shapefile, matplotlib" >nul 2>&1
if errorlevel 1 (
  echo Updating the local environment for the IBM mining-plan engine...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failure
)
".venv\Scripts\python.exe" app.py
if errorlevel 1 goto failure
exit /b 0
:failure
echo.
echo MinePlan Earth could not start. Read the error above.
pause
exit /b 1
