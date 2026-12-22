@echo off
setlocal
if exist ".venv\Scripts\python.exe" goto check
set "MIMOVIRA_PY=-3.11"
py -3.11 -I -c "import tkinter, ensurepip" >nul 2>&1
if not errorlevel 1 goto create
set "MIMOVIRA_PY=-3.12"
py -3.12 -I -c "import tkinter, ensurepip" >nul 2>&1
if errorlevel 1 goto missing

:create
echo Preparing a private environment...
py %MIMOVIRA_PY% -I -m venv .venv
if errorlevel 1 goto missing

:check
".venv\Scripts\python.exe" -I -B bootstrap.py
if not errorlevel 1 exit /b 0
echo Setup failed. Check the error above and extract the complete release into a fresh writable folder.
exit /b 1

:missing
echo Install Python 3.11 or 3.12 with pip, Tcl/Tk and the Python Launcher.
exit /b 1
