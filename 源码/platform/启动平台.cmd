@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PYTHON_EXE=D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

if not exist "dist\index.html" (
  echo [首次启动] 未找到前端构建产物，正在安装依赖并构建...
  where npm.cmd >nul 2>nul
  if errorlevel 1 (
    echo [错误] 未找到 Node.js / npm。请先安装 Node.js 20 或更高版本。
    pause
    exit /b 1
  )
  call npm.cmd install --no-audit --no-fund
  if errorlevel 1 goto :build_failed
  call npm.cmd run build
  if errorlevel 1 goto :build_failed
)

if exist "mysql.env.local.cmd" (
  call "mysql.env.local.cmd"
) else if not defined MANGO_MYSQL_PASSWORD (
  echo [首次配置] 尚未设置 MySQL 环境变量。
  echo 请复制 mysql.env.local.cmd.example 为 mysql.env.local.cmd 并写入本机连接信息，
  echo 或先在系统环境变量中配置 MANGO_MYSQL_HOST/PORT/DB/USER/PASSWORD。
  echo 初始化与建账号步骤见 使用说明.md。
  pause
  exit /b 2
)

echo.
echo   芒飞有序 · MySQL 多用户数字孪生调度平台
echo   地址：http://127.0.0.1:8787
echo   仅监听本机回环地址；关闭此窗口即停止服务。
echo.
"%PYTHON_EXE%" server.py --host 127.0.0.1 --port 8787
if errorlevel 1 (
  echo.
  echo [服务已退出] 如果提示端口被占用，请关闭占用 8787 的程序后重试。
  pause
)
exit /b 0

:build_failed
echo [错误] 前端构建失败，请把上方错误信息发给维护者。
pause
exit /b 1
