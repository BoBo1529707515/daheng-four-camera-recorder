@echo off
cd /d "%~dp0"
gh auth status
if errorlevel 1 (
echo First run: gh auth login
pause
exit /b 1
)
if not exist .git git init -b main
git add .
git diff --cached --quiet
if errorlevel 1 git commit -m "Package portable Daheng four-camera recorder"
gh repo create daheng-four-camera-recorder --public --source . --remote origin --push
pause
