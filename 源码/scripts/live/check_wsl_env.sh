#!/usr/bin/env bash
# 只检查环境，不启动/停止进程，不发送任何飞控指令。
unset PYTHONPATH
printf 'timestamp=%s\n' "$(date -Is)"
printf 'user=%s\n' "$(whoami)"
for path in \
  /opt/ros/jazzy/setup.bash \
  /home/mango/mango_ros_ws/install/setup.bash \
  /home/mango/PX4-Autopilot/build/px4_sitl_default/bin/px4 \
  /home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent; do
  if [ -e "$path" ]; then printf 'present=%s\n' "$path"; else printf 'missing=%s\n' "$path"; fi
done
printf 'python='; python3 --version 2>&1
printf 'python_modules='
python3 - <<'PY'
import importlib.util
for name in ('paho', 'amqtt', 'rclpy', 'px4_msgs'):
    print(f'{name}:{bool(importlib.util.find_spec(name))}', end=' ')
print()
PY
printf 'mosquitto='; command -v mosquitto || echo not-found
printf 'listening_ports\n'
ss -ltn 2>/dev/null | awk 'NR == 1 || /:(8790|18830|1883|14540|14550|14580|18570) /' || true
printf 'runtime_processes\n'
pgrep -af 'bin/px4|gz sim|MicroXRCEAgent|px4_offboard|flight_control' | head -20 || true
printf 'wsl_ip=%s\n' "$(hostname -I)"
printf 'check_done\n'
