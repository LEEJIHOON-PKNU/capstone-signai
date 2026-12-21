@echo off
setlocal
set "NO_PAUSE="
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

set "PROJECT_ROOT=D:\Ver1"
set "TRAIN_VENV=%PROJECT_ROOT%\.train-venv"
set "REQ_FILE=%PROJECT_ROOT%\python\requirements_training.txt"
if not exist "%REQ_FILE%" set "REQ_FILE=%PROJECT_ROOT%\python\requirements.txt"

if not exist "%REQ_FILE%" (
  echo Missing requirements file:
  echo   %REQ_FILE%
  goto fail
)

if not exist "%TRAIN_VENV%\Scripts\python.exe" (
  echo Creating training Python environment...
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3.12 -m venv "%TRAIN_VENV%"
  ) else (
    python -m venv "%TRAIN_VENV%"
  )
  if errorlevel 1 goto fail
)

echo Installing / verifying training packages...
"%TRAIN_VENV%\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto fail
"%TRAIN_VENV%\Scripts\python.exe" -m pip install -r "%REQ_FILE%"
if errorlevel 1 goto fail

"%TRAIN_VENV%\Scripts\python.exe" -c "import tensorflow, sklearn, pandas, numpy, flask; print('Training environment ready')"
if errorlevel 1 goto fail

echo.
echo Training environment is ready:
echo   %TRAIN_VENV%
if not defined NO_PAUSE pause
exit /b 0

:fail
echo.
echo Failed to prepare the training environment.
if not defined NO_PAUSE pause
exit /b 1
