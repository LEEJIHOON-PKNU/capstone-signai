@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "tools\diagnose_right_glove.py" %*
) else (
  "D:\SignAI_Collector\.venv\Scripts\python.exe" "D:\SignAI_Collector\tools\diagnose_right_glove.py" %*
)
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
