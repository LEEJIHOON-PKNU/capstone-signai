@echo off
setlocal
set "COLLECTOR_ROOT=D:\SignAI_Collector"
set "PROJECT_ROOT=D:\Ver1"
set "PY=%PROJECT_ROOT%\.train-venv\Scripts\python.exe"
set "MODEL_DIR=%PROJECT_ROOT%\model"

if not exist "%MODEL_DIR%\lstm_sign_model.keras" (
  echo Model file not found:
  echo   %MODEL_DIR%\lstm_sign_model.keras
  echo Run Train_Both_Hands_Model.bat after collecting enough CSV sessions.
  goto fail
)
if not exist "%MODEL_DIR%\scaler.json" goto missing_artifact
if not exist "%MODEL_DIR%\label_map.json" goto missing_artifact
if not exist "%MODEL_DIR%\model_meta.json" goto missing_artifact
if exist "%COLLECTOR_ROOT%\.venv\Scripts\python.exe" (
  "%COLLECTOR_ROOT%\.venv\Scripts\python.exe" "%COLLECTOR_ROOT%\tools\validate_model_artifacts.py" --model-dir "%MODEL_DIR%"
  if errorlevel 1 goto fail
)

if not exist "%PY%" (
  call "%COLLECTOR_ROOT%\Setup_Training_Env.bat" --no-pause
  if errorlevel 1 goto fail
)

set "DATASET_DIR=%COLLECTOR_ROOT%\dataset"
set "MODEL_PATH=%MODEL_DIR%\lstm_sign_model.keras"
set "SCALER_PATH=%MODEL_DIR%\scaler.json"
set "LABEL_PATH=%MODEL_DIR%\label_map.json"
set "META_PATH=%MODEL_DIR%\model_meta.json"
set "PROTOTYPE_PATH=%MODEL_DIR%\class_prototypes.npy"
set "INFERENCE_MODE=softmax"
if not defined MOTION_THRESHOLD set "MOTION_THRESHOLD=0.0"
if not defined CONFIDENCE_THRESHOLD set "CONFIDENCE_THRESHOLD=0.60"
if not defined CONSISTENCY_FRAMES set "CONSISTENCY_FRAMES=2"
set "HOST=127.0.0.1"
set "PORT=9221"

cd /d "%PROJECT_ROOT%\python"
echo Starting SignAI model server:
echo   http://127.0.0.1:9221
echo Thresholds: motion=%MOTION_THRESHOLD% confidence=%CONFIDENCE_THRESHOLD% consistency=%CONSISTENCY_FRAMES%
echo.
"%PY%" "server.py"
pause
exit /b 0

:fail
pause
exit /b 1

:missing_artifact
echo Model artifacts are incomplete:
echo   %MODEL_DIR%
echo Expected lstm_sign_model.keras, scaler.json, label_map.json, model_meta.json.
echo Run Train_Both_Hands_Model.bat again after collecting enough CSV sessions.
goto fail
