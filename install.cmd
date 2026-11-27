@echo off
cd /d "%~dp0"
py -3.13 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Installation complete. Edit config.json, then run check.cmd.
pause
exit /b 0
:failed
echo Installation failed. Install 64-bit Python 3.13 and check the message above.
pause
exit /b 1
