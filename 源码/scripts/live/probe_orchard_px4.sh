#!/usr/bin/env bash
# 只启动 Agent + PX4 并等待检查；不启动 flight_control_node，不发送解锁。
set -euo pipefail
RUN_DIR="/mnt/d/ExperimentTRAE/芒飞有序/源码/results/orchard_live/px4_probe_01"
mkdir -p "$RUN_DIR"
export GZ_PARTITION=mango_orchard_probe_02
export GZ_SIM_RESOURCE_PATH="/mnt/d/ExperimentTRAE/芒飞有序/源码/scene/showcase/sculta_orchard_trial/gazebo_import:/mnt/d/ExperimentTRAE/芒飞有序/源码/scene/showcase/sculta_orchard_trial/gazebo_import/orchard_static:/home/mango/PX4-Autopilot/Tools/simulation/gz/models"
export PX4_GZ_STANDALONE=1
export PX4_GZ_WORLD=mango_orchard_live
export PX4_GZ_MODEL_NAME=x500_live
export PX4_SIM_MODEL=gz_x500
export PX4_SYS_AUTOSTART=4001
export PX4_SIMULATOR=gz
export ROS_DOMAIN_ID=0
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
set +u
source /opt/ros/jazzy/setup.bash
source /home/mango/mango_ros_ws/install/setup.bash
set -u

if [ ! -x /home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent ]; then
  echo 'AGENT_MISSING'; exit 2
fi
/home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent udp4 -p 8888 > "$RUN_DIR/agent.log" 2>&1 &
AGENT_PID=$!
echo "$AGENT_PID" > "$RUN_DIR/agent.pid"
cleanup() {
  kill -TERM "$PX4_PID" "$AGENT_PID" 2>/dev/null || true
}
trap cleanup EXIT
sleep 2
cd /home/mango/PX4-Autopilot
mkdir -p "$RUN_DIR/px4_rootfs"
# 使用独立工作目录；PX4 的 etc 由启动脚本链接，参数与日志留在本运行目录。
export PX4_ROOTFSDIR="$RUN_DIR/px4_rootfs"
mkdir -p "$PX4_ROOTFSDIR/etc"
if [ ! -e "$PX4_ROOTFSDIR/etc/init.d-posix" ]; then
  ln -s /home/mango/PX4-Autopilot/ROMFS/px4fmu_common/init.d-posix "$PX4_ROOTFSDIR/etc/init.d-posix"
fi
if [ ! -e "$PX4_ROOTFSDIR/etc/init.d" ]; then
  ln -s /home/mango/PX4-Autopilot/ROMFS/px4fmu_common/init.d "$PX4_ROOTFSDIR/etc/init.d"
fi
/home/mango/PX4-Autopilot/build/px4_sitl_default/bin/px4 \
  /home/mango/PX4-Autopilot/build/px4_sitl_default/etc \
  -s etc/init.d-posix/rcS > "$RUN_DIR/px4.log" 2>&1 &
PX4_PID=$!
echo "$PX4_PID" > "$RUN_DIR/px4.pid"
echo "PX4_PROBE_PIDS agent=$AGENT_PID px4=$PX4_PID"
for i in $(seq 1 45); do
  if grep -q 'Commander ready' "$RUN_DIR/px4.log" 2>/dev/null || grep -q 'commander ready' "$RUN_DIR/px4.log" 2>/dev/null; then
    echo "PX4_READY_AT=$i"; break
  fi
  if ! kill -0 "$PX4_PID" 2>/dev/null; then
    echo PX4_EXITED; tail -n 80 "$RUN_DIR/px4.log"; exit 3
  fi
  sleep 1
done
sleep 8
echo '--- ROS TOPICS ---'
timeout 12 ros2 topic list 2>&1 | grep -E 'fmu/out/(vehicle_odometry|vehicle_status|vehicle_land_detected)' || true
echo '--- ODOM ---'
timeout 10 ros2 topic echo --once /fmu/out/vehicle_odometry 2>&1 | head -n 45 || true
echo '--- STATUS ---'
timeout 10 ros2 topic echo --once /fmu/out/vehicle_status 2>&1 | grep -E 'arming_state|nav_state|failsafe|pre_flight_checks_pass' || true
echo '--- PX4 LOG TAIL ---'
tail -n 65 "$RUN_DIR/px4.log"
echo 'PROBE_READY_KEEP_RUNNING'
# 保留进程供后续控制节点连接；由 stop 脚本按 pid 文件停止。
trap - EXIT
