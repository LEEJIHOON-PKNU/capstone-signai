@echo off
setlocal
echo Train_Right_Hand_Model.bat is kept for compatibility.
echo The active profile is both-hand IMU + valid flex.
call "%~dp0Train_Both_Hands_Model.bat" %*
exit /b %ERRORLEVEL%
