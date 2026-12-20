@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "probe="
if not "%~2"=="" goto usage
if "%~1"=="" goto check
if /i not "%~1"=="--check-only" goto usage
set "probe=--check-only"
:check
if not exist "scripts\setup-desktop.py" goto incomplete
py -3.12 -I -B -c "import sys, tkinter, venv; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1
if errorlevel 1 goto fallback
py -3.12 -I -B "scripts\setup-desktop.py" %probe%
exit /b %errorlevel%
:fallback
python.exe -I -B -c "import sys, tkinter, venv; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1
if errorlevel 1 goto runtime
python.exe -I -B "scripts\setup-desktop.py" %probe%
exit /b %errorlevel%
:runtime
echo Windows Python 3.12 with Tk and venv is required. See README.zh-CN.md or README.md.
exit /b 2
:incomplete
echo Extract the full ZIP into a new folder first.
exit /b 2
:usage
echo Usage: Setup.cmd [--check-only]
exit /b 2
