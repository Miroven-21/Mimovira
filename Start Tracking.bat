@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
if errorlevel 1 goto path_error

call "Prepare.bat"
if errorlevel 1 goto failure

:launch
echo Mimovira 0.1.0
echo Click Start tracking in the app window. This console closes when the app exits.
".venv\Scripts\python.exe" -E -s -B app.py %*
set "MIMOVIRA_EXIT_CODE=%errorlevel%"
if not "%MIMOVIRA_EXIT_CODE%"=="0" goto app_error
popd
exit /b 0

:failure
if not "%MIMOVIRA_NONINTERACTIVE%"=="1" pause
popd
exit /b 1

:path_error
echo Cannot access the app folder. Check that it exists.
if not "%MIMOVIRA_NONINTERACTIVE%"=="1" pause
exit /b 1
