@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%" || (
  echo Failed to enter the SignAI folder.
  pause
  exit /b 1
)
set "SIGNAI_USB_ROOT=%SCRIPT_DIR%"

set "PYTHON_EXE="
set "PYTHON_ARGS="
set "VENV_PY=.venv\Scripts\python.exe"

call :try_py py

if not defined PYTHON_EXE (
  if exist "%LocalAppData%\Programs\Python\Launcher\py.exe" (
    call :try_py "%LocalAppData%\Programs\Python\Launcher\py.exe"
  )
)

if not defined PYTHON_EXE (
  call :try_python python
)

if not defined PYTHON_EXE (
  call :try_python python3
)

for %%V in (314 313 312 311) do (
  if not defined PYTHON_EXE (
    if exist "%LocalAppData%\Programs\Python\Python%%V\python.exe" (
      call :try_python "%LocalAppData%\Programs\Python\Python%%V\python.exe"
    )
  )
)

if not defined PYTHON_EXE (
  echo Python 3.11 or newer was not found.
  echo Install Python from https://www.python.org/downloads/windows/
  echo During installation, enable "Add python.exe to PATH".
  echo Then run Start_SignAI_Windows.bat again.
  pause
  exit /b 1
)

if exist "%VENV_PY%" (
  "%VENV_PY%" --version >nul 2>nul
  if errorlevel 1 (
    echo Existing Python virtual environment is not valid on this PC.
    echo Repairing Python virtual environment...
    "%PYTHON_EXE%" %PYTHON_ARGS% -m venv .venv
    if errorlevel 1 (
      echo Failed to repair the Python virtual environment.
      pause
      exit /b 1
    )
  )
)

if not exist "%VENV_PY%" (
  echo Creating Python virtual environment...
  "%PYTHON_EXE%" %PYTHON_ARGS% -m venv .venv
  if errorlevel 1 (
    echo Failed to create the Python virtual environment.
    pause
    exit /b 1
  )
)

echo Installing required packages...
"%VENV_PY%" -m pip install -r requirements_collector.txt
if errorlevel 1 (
  echo Failed to install required packages. Check your internet connection.
  pause
  exit /b 1
)

echo Starting SignAI Dataset Wizard...
"%VENV_PY%" "python\team_dataset_wizard.py" --no-auto-shutdown %*
set "APP_EXIT=%ERRORLEVEL%"
if not "%APP_EXIT%"=="0" (
  echo SignAI exited with error code %APP_EXIT%.
)
pause
exit /b %APP_EXIT%

:try_py
"%~1" -3 --version >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_EXE=%~1"
  set "PYTHON_ARGS=-3"
)
exit /b 0

:try_python
"%~1" --version >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_EXE=%~1"
  set "PYTHON_ARGS="
)
exit /b 0
