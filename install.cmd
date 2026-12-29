@echo off
setlocal DisableDelayedExpansion
if exist "%~dp0memory\plus\.venv\Scripts\pythonw.exe" (
  start "" "%~dp0memory\plus\.venv\Scripts\pythonw.exe" -I -X utf8 "%~dp0install.py" "%~1"
  exit /b
)
py -3.12 -I -c "import tkinter" >nul 2>&1
if not errorlevel 1 (
  start "" pyw.exe -3.12 -I -X utf8 "%~dp0install.py" "%~1"
  exit /b
)
python -I -c "import sys, tkinter; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if not errorlevel 1 (
  start "" pythonw.exe -I -X utf8 "%~dp0install.py" "%~1"
  exit /b
)
echo Windows Python 3.12 with Tcl/Tk is required. See README.md.
pause
exit /b 1
