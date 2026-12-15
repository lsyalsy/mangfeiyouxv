#!/usr/bin/env bash
# 安全分支：空中重启 offboard 控制器。仅用于空场景 SITL。
set -eo pipefail
PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
WAYPOINTS_FILE="${WAYPOINTS_FILE:?需要已验证的空场景 waypoints.json}"
RUN_ROOT="${RUN_ROOT:-/mnt/d/ExperimentTRAE/芒飞有序/源码/results/sitl_runs}"
RUN_DIR="$RUN_ROOT/air_restart_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$RUN_DIR"
echo "$RUN_DIR" > /tmp/mango_air_restart_dir
cp "$WAYPOINTS_FILE" "$RUN_DIR/waypoints.json"

# shellcheck disable=SC1091
source /opt/ros/jazzy/setup.bash
# shellcheck disable=SC1091
source "$ROS_WS/install/setup.bash"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
../bin/px4-commander mode auto:loiter >/dev/null 2>&1 || true
../bin/px4-commander check > "$RUN_DIR/preflight.log" 2>&1 || true
../bin/px4-logger off >/dev/null 2>&1 || true
../bin/px4-logger stop >/dev/null 2>&1 || true
../bin/px4-logger start >/dev/null 2>&1 || true
../bin/px4-logger on >/dev/null 2>&1 || true

timeout 30 ros2 topic echo /fmu/out/vehicle_status > "$RUN_DIR/status_before.txt" --once
grep -q 'arming_state: 1' "$RUN_DIR/status_before.txt"
grep -q 'pre_flight_checks_pass: true' "$RUN_DIR/status_before.txt"

PIDS=()
for topic in /fmu/out/vehicle_status /fmu/out/vehicle_odometry /fmu/out/vehicle_land_detected /fmu/in/trajectory_setpoint /fmu/in/vehicle_command; do
  name="$(echo "$topic" | tr '/' '_' | sed 's/^_//')"
  timeout 240 ros2 topic echo "$topic" > "$RUN_DIR/${name}.txt" 2>&1 &
  PIDS+=("$!")
done

launch_node() {
  local label="$1"
  setsid ros2 run mango_bridge px4_offboard_node --ros-args \
    --params-file "$ROS_WS/install/mango_bridge/share/mango_bridge/config/bridge.yaml" \
    -p waypoints_file:="$RUN_DIR/waypoints.json" \
    -p auto_start:=true -p use_sim_time:=true \
    -p require_offboard_confirmation_for_arm:=true \
    > "$RUN_DIR/${label}.log" 2>&1 &
  NODE_PID=$!
  echo "$NODE_PID" > "$RUN_DIR/${label}.pid"
}

cleanup() {
  for pid in "${PIDS[@]}"; do kill -INT "$pid" 2>/dev/null || true; done
  sleep 1
  for pid in "${PIDS[@]}"; do kill -TERM "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT

launch_node first_controller
for ((i=0; i<40; i++)); do
  if grep -q 'REQUEST_ARM -> TAKEOFF' "$RUN_DIR/first_controller.log"; then break; fi
  if grep -q 'FAILED' "$RUN_DIR/first_controller.log"; then exit 1; fi
  sleep 0.5
done
grep -q 'REQUEST_ARM -> TAKEOFF' "$RUN_DIR/first_controller.log"
sleep 2
echo "KILL_FIRST_AT=$(date -Is)" | tee "$RUN_DIR/restart_event.txt"
kill -KILL -- "-$NODE_PID" 2>/dev/null || true
sleep 0.2
launch_node second_controller
echo "SECOND_PID=$NODE_PID" >> "$RUN_DIR/restart_event.txt"

RESULT=TIMEOUT
for ((i=0; i<150; i++)); do
  if grep -q 'armed_restart_without_home' "$RUN_DIR/second_controller.log" \
     && grep -q 'RTL -> COMPLETE' "$RUN_DIR/second_controller.log"; then
    RESULT=PASS
    break
  fi
  sleep 1
done
if [[ "$RESULT" != PASS ]]; then
  (cd "$PX4_ROOT/build/px4_sitl_default/rootfs" && ../bin/px4-commander mode auto:rtl) \
    > "$RUN_DIR/rtl_fallback.txt" 2>&1 || true
fi
sleep 2
(cd "$PX4_ROOT/build/px4_sitl_default/rootfs" && ../bin/px4-logger status > "$RUN_DIR/logger_after.txt" 2>&1 || true)
(cd "$PX4_ROOT/build/px4_sitl_default/rootfs" && ../bin/px4-logger stop >/dev/null 2>&1 || true)

# logger 已关闭，复制最近修改的 ULog；若该文件属于其他会话，摘要只作辅助。
LATEST_ULG="$(find "$PX4_ROOT/build/px4_sitl_default/rootfs/log" -name '*.ulg' -printf '%T@ %p\n' | sort -n | tail -n 1 | cut -d' ' -f2-)"
if [[ -n "$LATEST_ULG" ]]; then cp "$LATEST_ULG" "$RUN_DIR/flight.ulg"; fi
cat > "$RUN_DIR/test_result.json" <<JSON
{
  "evidence": "REAL_PX4_SITL_AIRBORNE_CONTROLLER_RESTART",
  "result": "$RESULT",
  "second_node_expected_event": "armed_restart_without_home",
  "second_node_log": "second_controller.log",
  "not_hitl": true,
  "not_real_aircraft": true
}
JSON
echo "AIR_RESTART_RESULT=$RESULT RUN_DIR=$RUN_DIR"
grep -E 'armed_restart_without_home|禁止重新起飞|RTL|COMPLETE|home' "$RUN_DIR/second_controller.log" | tail -n 30 || true
[[ "$RESULT" == PASS ]]
