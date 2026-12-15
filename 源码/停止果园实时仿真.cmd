@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "SOURCE_DIR=%~dp0"
if "%SOURCE_DIR:~-1%"=="\" set "SOURCE_DIR=%SOURCE_DIR:~0,-1%"

where wsl.exe >nul 2>nul
if errorlevel 1 (
  echo [ERROR] WSL was not found.
  pause
  exit /b 1
)

set "WSL_SOURCE="
for /f "usebackq delims=" %%P in (`wsl.exe -d Ubuntu-24.04 -u mango -- wslpath -a "%SOURCE_DIR%"`) do set "WSL_SOURCE=%%P"
if not defined WSL_SOURCE (
  echo [ERROR] Could not convert the project path for WSL.
  pause
  exit /b 2
)

echo Stopping only the Gazebo / PX4 / Agent / ROS processes of this orchard run.
echo MySQL and the web platform will keep running.
wsl.exe -d Ubuntu-24.04 -u mango -- bash "%WSL_SOURCE%/scripts/live/stop_orchard_sitl.sh"
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
