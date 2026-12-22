@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Toudi Desk

rem This Windows launcher is kept as is and has NOT been tested. See README.md.

if exist "runtime\python\python.exe" (
  set "PY=runtime\python\python.exe"
  goto run
)
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 (
  set "PY=py -3"
  goto run
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 (
  set "PY=python"
  goto run
)
echo.
echo  Python 3.8 or newer was not found.
echo  Install it from https://www.python.org/downloads/windows/
echo  and tick "Add python.exe to PATH".
echo.
pause
exit /b 1

:run
set PYTHONUTF8=1
%PY% -B app\server.py
if errorlevel 1 pause
