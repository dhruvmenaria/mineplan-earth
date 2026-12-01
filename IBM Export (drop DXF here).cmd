@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag a DXF or DWG file onto this icon.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Run "Setup or Repair.cmd" first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" cli.py ibm-export "%~1" "%~dpn1_IBM_KMZ" --overwrite
if errorlevel 3 (
  echo.
  echo RED: upload MAT karein. QA_REPORT.md aur DWG_CORRECTIONS.md padhein.
) else if errorlevel 1 (
  echo.
  echo Conversion failed. Read the message above and RUN_FAILED.md / GEOREFERENCE_HELP.md in the output folder.
) else (
  echo.
  echo Done. Output: "%~dpn1_IBM_KMZ"
)
start "" "%~dpn1_IBM_KMZ"
pause
