#!/usr/bin/env bash
# 将实时控制所需源码同步到 ext4 ROS 工作区并构建；不启动飞行器。
set -euo pipefail
unset PYTHONPATH
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SRC="$SOURCE_ROOT/ros2_ws/src/mango_bridge"
DST="${ROS_WS:-/home/mango/mango_ros_ws}/src/mango_bridge"

for file in mission_logic.py control_logic.py collision_guard.py fleet_scheduler.py px4_offboard_node.py orchard_coords.py orchard_safety.py flight_control_node.py vehicle_status_gate.py; do
  cp "$SRC/mango_bridge/$file" "$DST/mango_bridge/$file"
done
cp "$SRC/setup.py" "$DST/setup.py"
cd "${ROS_WS:-/home/mango/mango_ros_ws}"
set +u
# shellcheck disable=SC1091
source /opt/ros/jazzy/setup.bash
set -u
colcon build --packages-select mango_bridge --symlink-install
set +u
source install/setup.bash
set -u
python3 -c 'import mango_bridge.orchard_safety as safety; assert callable(safety.home_stability); print("INSTALLED_ORCHARD_SAFETY_OK")'
echo COLCON_BUILD_OK
