@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0\..\.."
set "PYTHON_EXE=D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"
start "Mango MQTT Broker 18830" "%PYTHON_EXE%" "scripts\live\start_mqtt_broker.py" --port 18830
timeout /t 3 /nobreak >nul
start "Mango MQTT Bridge" "%PYTHON_EXE%" "platform\mqtt_bridge.py" --port 18830
timeout /t 3 /nobreak >nul
"%PYTHON_EXE%" "scripts\live\mqtt_sim_node.py" --count 20 --interval 0.2
echo.
echo MQTT Broker/Bridge 已在独立窗口启动，模拟节点已发布 20 条消息。
echo 主题：mango/sites/P01/devices/MQTT-SIM-01/telemetry
echo 飞行只读状态：mango/sites/P01/flight/status
pause
