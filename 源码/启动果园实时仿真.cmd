@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "SOURCE_DIR=%~dp0"
if "%SOURCE_DIR:~-1%"=="\" set "SOURCE_DIR=%SOURCE_DIR:~0,-1%"

echo ============================================================
echo   Mango Orchard - SITE_03 PX4 SITL
echo   4921 trees with collision / 1 PX4 x500 / 7 display drones
echo   Starting this stack does NOT arm or take off automatically.
echo ============================================================
echo.

where wsl.exe >nul 2>nul
if errorlevel 1 (
  echo [ERROR] WSL was not found. Configure Ubuntu-24.04, ROS 2 Jazzy, Gazebo and PX4 first.
  pause
  exit /b 1
)

powershell.exe -NoProfile -Command "for ($i=0; $i -lt 10; $i++) { try { Invoke-RestMethod -Uri 'http://127.0.0.1:8787/api/health' -UseBasicParsing -TimeoutSec 2 ^| Out-Null; exit 0 } catch { Start-Sleep -Milliseconds 700 } }; exit 1"
if errorlevel 1 (
  echo [1/2] Starting web platform on http://127.0.0.1:8787/orchard
  if exist "%~dp0platform\mysql.env.local.cmd" call "%~dp0platform\mysql.env.local.cmd"
  if not defined MANGO_MYSQL_PASSWORD (
    echo [ERROR] MANGO_MYSQL_PASSWORD is not configured.
    echo Configure platform\mysql.env.local.cmd first, or start the platform separately.
    pause
    exit /b 2
  )
  start "Mango Orchard Web Platform" /D "%~dp0platform" "%ComSpec%" /c ""D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe" server.py --host 127.0.0.1 --port 8787"
  powershell.exe -NoProfile -Command "Start-Sleep -Seconds 4"
) else (
  echo [1/2] Reusing the web platform on port 8787.
)

set "WSL_SOURCE="
for /f "usebackq delims=" %%P in (`wsl.exe -d Ubuntu-24.04 -u mango -- wslpath -a "%SOURCE_DIR%"`) do set "WSL_SOURCE=%%P"
if not defined WSL_SOURCE (
  echo [ERROR] Could not convert the project path for WSL.
  pause
  exit /b 2
)

echo [2/2] Starting Gazebo / PX4 / ROS 2 and waiting for a stable home.
echo Wait for ORCHARD_SITL_READY, then use the web page to start the mission.
echo Keep this window open. Run the STOP Orchard command to stop the stack.
echo.
wsl.exe -d Ubuntu-24.04 -u mango -- bash "%WSL_SOURCE%/scripts/live/start_orchard_sitl.sh"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [START INCOMPLETE] exit code %RC%. Check for an existing session or port conflict.
  pause
)
exit /b %RC%
