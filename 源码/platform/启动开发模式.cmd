@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHON_EXE=D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

start "Mango Platform API" "%PYTHON_EXE%" server.py --no-browser --port 8787
timeout /t 2 /nobreak >nul
call npm.cmd run dev
pause
