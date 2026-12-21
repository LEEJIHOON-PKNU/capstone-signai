@echo off
setlocal
cd /d "%~dp0"

:menu
cls
echo ==========================================
echo SignAI Windows Tools
echo ==========================================
echo 1. Start dataset collection web app
echo 2. Run full SignAI checkup
echo 3. Show collection plan
echo 4. Validate collected dataset CSVs
echo 5. Diagnose both-hand glove stream
echo 6. Recover / upload right glove firmware
echo 7. Setup training environment
echo 8. Train both-hand model
echo 9. Validate model artifacts
echo A. Run trained model server
echo B. Run demo-ready checkup
echo C. Open web app in browser
echo D. Quick glove recovery
echo 0. Exit
echo.
choice /c 123456789ABCD0 /n /m "Select: "
set "CHOICE_NUM=%ERRORLEVEL%"

if "%CHOICE_NUM%"=="1" (
  call "Start_SignAI_Windows.bat"
  goto menu
)
if "%CHOICE_NUM%"=="2" (
  call "Run_SignAI_Checkup.bat"
  goto menu
)
if "%CHOICE_NUM%"=="3" (
  call "Show_Collection_Plan.bat"
  goto menu
)
if "%CHOICE_NUM%"=="4" (
  call "Validate_Dataset.bat"
  goto menu
)
if "%CHOICE_NUM%"=="5" (
  call "Diagnose_Right_Glove.bat"
  goto menu
)
if "%CHOICE_NUM%"=="6" (
  call "Recover_Right_Glove.bat"
  goto menu
)
if "%CHOICE_NUM%"=="7" (
  call "Setup_Training_Env.bat"
  goto menu
)
if "%CHOICE_NUM%"=="8" (
  call "Train_Both_Hands_Model.bat"
  goto menu
)
if "%CHOICE_NUM%"=="9" (
  call "Validate_Model_Artifacts.bat"
  goto menu
)
if "%CHOICE_NUM%"=="10" (
  call "Run_Model_Server.bat"
  goto menu
)
if "%CHOICE_NUM%"=="11" (
  call "Run_Demo_Checkup.bat"
  goto menu
)
if "%CHOICE_NUM%"=="12" (
  start "" "http://127.0.0.1:9321/"
  timeout /t 2 >nul
  goto menu
)
if "%CHOICE_NUM%"=="13" (
  call "Quick_Glove_Recovery.bat"
  goto menu
)
if "%CHOICE_NUM%"=="14" (
  exit /b 0
)

goto menu
