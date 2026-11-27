@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
echo Run install.cmd first.
pause
exit /b 1
)
".venv\Scripts\python.exe" 4cam_gui_sdkrec.py
if errorlevel 1 pause
