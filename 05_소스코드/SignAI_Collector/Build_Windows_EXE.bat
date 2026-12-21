@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"
set "SIGNAI_USB_ROOT=%SCRIPT_DIR%"

where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher(py)가 없습니다. python.org에서 Python 3.11 이상을 설치한 뒤 다시 실행하세요.
  pause
  exit /b 1
)

if not exist ".build-venv\Scripts\python.exe" (
  py -3 -m venv .build-venv
)

".build-venv\Scripts\python.exe" -m pip install --upgrade pip
".build-venv\Scripts\python.exe" -m pip install pyinstaller pyserial
if errorlevel 1 (
  echo PyInstaller 설치에 실패했습니다. 인터넷 연결을 확인하세요.
  pause
  exit /b 1
)

".build-venv\Scripts\python.exe" -m PyInstaller ^
  --clean ^
  --onefile ^
  --name SignAI_Collector ^
  --add-data "data;data" ^
  --add-data "docs\media;docs\media" ^
  "python\team_dataset_wizard.py"

if errorlevel 1 (
  echo 실행 파일 빌드에 실패했습니다.
  pause
  exit /b 1
)

copy /Y "dist\SignAI_Collector.exe" "SignAI_Collector.exe"
echo 완료: %SCRIPT_DIR%SignAI_Collector.exe
pause
