@echo off
setlocal
set "COLLECTOR_ROOT=D:\SignAI_Collector"
set "PROJECT_ROOT=D:\Ver1"
set "PY=%PROJECT_ROOT%\.train-venv\Scripts\python.exe"
set "DATASET_DIR=%COLLECTOR_ROOT%\dataset"
set "MODEL_DIR=%PROJECT_ROOT%\model"
set "REPORT_DIR=%PROJECT_ROOT%\reports"
set "VALIDATOR_PY=%COLLECTOR_ROOT%\.venv\Scripts\python.exe"

if not exist "%DATASET_DIR%" mkdir "%DATASET_DIR%"
dir /b "%DATASET_DIR%\*.csv" >nul 2>nul
if errorlevel 1 (
  echo No dataset CSV files found:
  echo   %DATASET_DIR%
  echo Collect and save CSV sessions in the web app first.
  goto fail
)

if exist "%VALIDATOR_PY%" (
  "%VALIDATOR_PY%" "%COLLECTOR_ROOT%\tools\validate_dataset.py" --write-report --require-targets
  if errorlevel 1 goto fail
)

if not exist "%PY%" (
  call "%PROJECT_ROOT%\Setup_Training_Env.bat" --no-pause
  if errorlevel 1 goto fail
)

"%PY%" -c "import tensorflow, sklearn, pandas, numpy" >nul 2>nul
if errorlevel 1 (
  call "%PROJECT_ROOT%\Setup_Training_Env.bat" --no-pause
  if errorlevel 1 goto fail
)

if not exist "%MODEL_DIR%" mkdir "%MODEL_DIR%"
if not exist "%REPORT_DIR%" mkdir "%REPORT_DIR%"

echo Training SignAI model with both-hand IMU + valid flex features.
echo Feature count: 27 ^(L/R IMU, L_F1 L_F2 L_F4 L_F5, R_F1..R_F5^)
echo Dataset: %DATASET_DIR%
echo Output:  %MODEL_DIR%
echo.

"%PY%" "%PROJECT_ROOT%\python\train.py" ^
  --data-dir "%DATASET_DIR%" ^
  --model-path "%MODEL_DIR%\lstm_sign_model.keras" ^
  --scaler-path "%MODEL_DIR%\scaler.json" ^
  --label-path "%MODEL_DIR%\label_map.json" ^
  --meta-path "%MODEL_DIR%\model_meta.json" ^
  --prototype-path "%MODEL_DIR%\class_prototypes.npy" ^
  --report-dir "%REPORT_DIR%" ^
  %*
if errorlevel 1 goto fail

if exist "%VALIDATOR_PY%" (
  "%VALIDATOR_PY%" "%COLLECTOR_ROOT%\tools\validate_model_artifacts.py" --model-dir "%MODEL_DIR%"
  if errorlevel 1 goto fail
)

echo.
echo Training finished.
echo Model files:
echo   %MODEL_DIR%
pause
exit /b 0

:fail
echo.
echo Training failed. Check that the dataset has enough saved CSV sessions.
pause
exit /b 1
