@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
if not exist "desktop-bridge\desktop.pyw" goto incomplete
if not exist ".venv\.cabinet-setup-v1" goto system
if not exist ".venv\.cabinet-ready" goto unfinished
if not exist ".venv\Scripts\pythonw.exe" goto unfinished
start "" ".venv\Scripts\pythonw.exe" -E -s -B "desktop-bridge\desktop.pyw"
exit /b %errorlevel%
:unfinished
echo Local setup is incomplete. Run Setup.cmd again before pairing.
exit /b 1
:system
py -3.12 -I -B -c "import tkinter" >nul 2>&1
if errorlevel 1 goto fallback
where pyw.exe >nul 2>&1
if errorlevel 1 goto fallback
start "" pyw.exe -3.12 -B "desktop-bridge\desktop.pyw"
exit /b
:fallback
python.exe -I -B -c "import tkinter,sys;sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if errorlevel 1 goto runtime
where pythonw.exe >nul 2>&1
if errorlevel 1 goto runtime
start "" pythonw.exe -B "desktop-bridge\desktop.pyw"
exit /b
:runtime
echo Please use the Windows portable ZIP or install Python 3.12 with Tk and pythonw.
echo For QR codes install desktop-bridge\requirements.txt. See README.zh-CN.md.
pause
exit /b 1
:incomplete
echo Extract the entire ZIP to a new folder first.
pause
exit /b 1
