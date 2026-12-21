@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "tools\signai_checkup.py" --deep %*
) else (
  "D:\SignAI_Collector\.venv\Scripts\python.exe" "D:\SignAI_Collector\tools\signai_checkup.py" --deep %*
)
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
