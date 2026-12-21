@echo off
setlocal
cd /d "D:\SignAI_Collector"
"D:\SignAI_Collector\.venv\Scripts\python.exe" "D:\SignAI_Collector\tools\collection_plan_summary.py" --root "D:\SignAI_Collector" --dataset-dir "D:\SignAI_Collector\dataset" --write-report %*
set "APP_EXIT=%ERRORLEVEL%"
pause
exit /b %APP_EXIT%
