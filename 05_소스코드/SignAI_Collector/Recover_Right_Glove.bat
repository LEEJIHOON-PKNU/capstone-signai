@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "tools\recover_right_glove.ps1" -WaitForBootloader
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
