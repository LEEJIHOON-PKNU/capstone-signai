@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "tools\validate_model_artifacts.py" --model-dir "D:\Ver1\model" %*
) else (
  "D:\SignAI_Collector\.venv\Scripts\python.exe" "D:\SignAI_Collector\tools\validate_model_artifacts.py" --model-dir "D:\Ver1\model" %*
)
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
