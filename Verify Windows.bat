@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
if errorlevel 1 goto path_error

call "Prepare.bat"
if errorlevel 1 goto failure

:launch
".venv\Scripts\python.exe" -E -s -B verify_windows.py
if errorlevel 1 goto verify_error
if not "%MIMOVIRA_NONINTERACTIVE%"=="1" pause
popd
exit /b 0

:verify_error
echo Windows verification failed.
goto failure

:failure
if not "%MIMOVIRA_NONINTERACTIVE%"=="1" pause
popd
exit /b 1

:path_error
echo Cannot access the app folder. Check that it exists.
if not "%MIMOVIRA_NONINTERACTIVE%"=="1" pause
exit /b 1
