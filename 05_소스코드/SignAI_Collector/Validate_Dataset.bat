@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "tools\validate_dataset.py" --root "D:\SignAI_Collector" --dataset-dir "D:\SignAI_Collector\dataset" --write-report %*
) else (
  "D:\SignAI_Collector\.venv\Scripts\python.exe" "D:\SignAI_Collector\tools\validate_dataset.py" --root "D:\SignAI_Collector" --dataset-dir "D:\SignAI_Collector\dataset" --write-report %*
)
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
