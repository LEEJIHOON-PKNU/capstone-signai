@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "tools\quick_glove_recovery.ps1" -TimeoutSeconds 180 %*
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
