#!/usr/bin/env bash
# 已运行 PX4 SITL、uXRCE-DDS Agent 和 /clock ROS 桥后，执行一次性 10 m 正方形。
# 仅用于空场景 SITL；不是真实果园航线，也不是 HITL/真机流程。
set -eo pipefail

PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
ALTITUDE_M="${ALTITUDE_M:-5}"
SIDE_M="${SIDE_M:-10}"
RUN_ROOT="${RUN_ROOT:-/mnt/d/ExperimentTRAE/芒飞有序/源码/results/sitl_runs}"
STAMP="$(date +%Y%m%d_%H%M%S)"
RUN_DIR="$RUN_ROOT/flight_square_$STAMP"
mkdir -p "$RUN_DIR"
echo "$RUN_DIR" > /tmp/mango_flight_dir

# shellcheck disable=SC1091
source /opt/ros/jazzy/setup.bash
# shellcheck disable=SC1091
source "$ROS_WS/install/setup.bash"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"

# 上一轮 RTL/disarm 后可能保留 Offboard 用户意图。仅在 PX4 明确 Disarmed
# 时切回 Hold 并刷新预检；已解锁时绝不改变模式，后续 ROS 检查会直接中止。
(
  cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
  if ../bin/px4-commander status 2>/dev/null | grep -q '^INFO  \[commander\] Disarmed'; then
    ../bin/px4-commander mode auto:loiter || true
    ../bin/px4-commander check || true
    sleep 2
  fi
) > "$RUN_DIR/preflight_commander.log" 2>&1

export RUN_DIR ALTITUDE_M SIDE_M
python3 - <<'PY'
import json
import math
import os
import statistics
import time
from pathlib import Path

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from px4_msgs.msg import VehicleOdometry, VehicleStatus

run = Path(os.environ["RUN_DIR"])
altitude = float(os.environ["ALTITUDE_M"])
side = float(os.environ["SIDE_M"])
qos = QoSProfile(
    history=HistoryPolicy.KEEP_LAST, depth=20,
    reliability=ReliabilityPolicy.BEST_EFFORT,
    durability=DurabilityPolicy.VOLATILE,
)
rclpy.init()
node = Node("mango_flight_preflight")
samples = []
status = {}

def on_odom(msg):
    if msg.pose_frame != VehicleOdometry.POSE_FRAME_NED:
        return
    p = tuple(float(v) for v in msg.position[:3])
    if len(p) == 3 and all(math.isfinite(v) for v in p):
        samples.append((time.monotonic(), p, int(msg.reset_counter)))

def on_status(msg):
    status.update(
        armed=int(msg.arming_state) == VehicleStatus.ARMING_STATE_ARMED,
        nav_state=int(msg.nav_state),
        failsafe=bool(msg.failsafe),
        preflight=bool(msg.pre_flight_checks_pass),
    )

node.create_subscription(VehicleOdometry, "/fmu/out/vehicle_odometry", on_odom, qos)
node.create_subscription(VehicleStatus, "/fmu/out/vehicle_status", on_status, qos)
end = time.monotonic() + 5.0
while time.monotonic() < end:
    rclpy.spin_once(node, timeout_sec=0.1)
node.destroy_node()
rclpy.shutdown()

if len(samples) < 20:
    raise SystemExit(f"PREFLIGHT_ABORT: insufficient odometry samples: {len(samples)}")
if not status or status.get("armed") is None or status.get("armed"):
    raise SystemExit(f"PREFLIGHT_ABORT: vehicle must be disarmed, status={status}")
if not status.get("preflight") or status.get("failsafe"):
    raise SystemExit(f"PREFLIGHT_ABORT: preflight/failsafe status={status}")
recent = samples
reset_values = {row[2] for row in recent}
if len(reset_values) != 1:
    raise SystemExit(f"PREFLIGHT_ABORT: odometry reset changed during sampling: {reset_values}")
first = recent[0][1]
last = recent[-1][1]
if recent[-1][0] - recent[0][0] < 3.0:
    raise SystemExit("PREFLIGHT_ABORT: less than 3 s of stable samples")
if any(abs(a - b) > 1.0 for a, b in zip(first, last)):
    raise SystemExit(f"PREFLIGHT_ABORT: position moved >1 m while disarmed: {first} -> {last}")

# 使用最近 20 帧中位数，避免单帧噪声把 home 偏移。
tail = [row[1] for row in recent[-20:]]
home = tuple(statistics.median(p[i] for p in tail) for i in range(3))
target_z = home[2] - altitude
x, y, z = home
data = {
    "frame": "ned",
    "version": 1,
    "data_origin": "SITL_CURRENT_HOME_NOT_ORCHARD",
    "home_ned": {"x": x, "y": y, "z": z, "reset_counter": next(iter(reset_values))},
    "relative_altitude_m": altitude,
    "square_side_m": side,
    "vehicle_status_at_preflight": status,
    "comment": "Generated for this SITL home only. NED absolute z; not an orchard route.",
    "waypoints": [
        {"name": "home_above", "x": x, "y": y, "z": target_z, "yaw": 0.0,
         "hold_s": 2.0, "timeout_s": 45.0},
        {"name": "north_side", "x": x + side, "y": y, "z": target_z,
         "yaw": 1.5707963267948966, "hold_s": 2.0, "timeout_s": 45.0},
        {"name": "north_east_corner", "x": x + side, "y": y + side, "z": target_z,
         "yaw": 3.141592653589793, "hold_s": 2.0, "timeout_s": 45.0},
        {"name": "east_side", "x": x, "y": y + side, "z": target_z,
         "yaw": -1.5707963267948966, "hold_s": 2.0, "timeout_s": 45.0},
    ],
}
(run / "waypoints.json").write_text(
    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
(run / "preflight.json").write_text(
    json.dumps({"home_ned": data["home_ned"], "status": status,
                "sample_count": len(samples)}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(f"PREFLIGHT_OK home=({x:.3f},{y:.3f},{z:.3f}) target_z={target_z:.3f} status={status}")
PY

PX4_ROOT="$PX4_ROOT" RUN_DIR="$RUN_DIR" PX4_ROOT="$PX4_ROOT" bash -c '
set -eo pipefail
cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
../bin/px4-logger off >/dev/null 2>&1 || true
../bin/px4-logger stop >/dev/null 2>&1 || true
sleep 1
../bin/px4-logger start > "$RUN_DIR/logger_start.txt" 2>&1 || true
../bin/px4-logger on > "$RUN_DIR/logger_on.txt" 2>&1 || true
../bin/px4-logger status > "$RUN_DIR/logger_before.txt" 2>&1 || true
../bin/px4-param show > "$RUN_DIR/px4_params.txt" 2>&1 || true
'
head -n 10 "$RUN_DIR/logger_before.txt" || true

TOPICS=(
  /fmu/out/vehicle_odometry
  /fmu/out/vehicle_status
  /fmu/out/vehicle_land_detected
  /fmu/out/vehicle_local_position
  /fmu/in/trajectory_setpoint
  /fmu/in/vehicle_command
  /inspection/uav_pose
)
PIDS=()
for topic in "${TOPICS[@]}"; do
  name="$(echo "$topic" | tr '/' '_' | sed 's/^_//')"
  timeout 320 ros2 topic echo "$topic" > "$RUN_DIR/${name}.txt" 2>&1 &
  PIDS+=("$!")
done

set +e
ros2 run mango_bridge px4_offboard_node --ros-args \
  --params-file "$ROS_WS/install/mango_bridge/share/mango_bridge/config/bridge.yaml" \
  -p waypoints_file:="$RUN_DIR/waypoints.json" \
  -p auto_start:=true \
  -p use_sim_time:=true \
  -p require_offboard_confirmation_for_arm:=true \
  > "$RUN_DIR/offboard_node.log" 2>&1 &
NODE_PID=$!
PIDS+=("$NODE_PID")
set -e

cleanup() {
  for pid in "${PIDS[@]}"; do
    kill -INT "$pid" 2>/dev/null || true
  done
  sleep 2
  for pid in "${PIDS[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT

RESULT="TIMEOUT"
for ((i=0; i<300; i++)); do
  if grep -q '任务状态 RTL -> COMPLETE' "$RUN_DIR/offboard_node.log" 2>/dev/null; then
    RESULT="COMPLETE"
    break
  fi
  if grep -q '任务状态 .* -> FAILED' "$RUN_DIR/offboard_node.log" 2>/dev/null; then
    RESULT="FAILED"
    break
  fi
  if ! kill -0 "$NODE_PID" 2>/dev/null; then
    RESULT="NODE_EXITED"
    break
  fi
  sleep 1
done

if [[ "$RESULT" != "COMPLETE" ]]; then
  echo "FLIGHT_DRIVER_RESULT=$RESULT; requesting PX4 AUTO_RTL"
  (
    cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
    ../bin/px4-commander mode auto:rtl
  ) > "$RUN_DIR/rtl_fallback.txt" 2>&1 || true
fi

# 给 RTL/落地/自动 disarm 留出时间；COMPLETE 本身已经要求 landed+disarmed。
if [[ "$RESULT" != "COMPLETE" ]]; then
  for ((i=0; i<120; i++)); do
    if grep -q '任务状态 RTL -> COMPLETE' "$RUN_DIR/offboard_node.log" 2>/dev/null; then
      RESULT="COMPLETE_AFTER_FALLBACK"
      break
    fi
    sleep 1
  done
fi

(
  cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
  ../bin/px4-commander status > "$RUN_DIR/commander_after.txt" 2>&1 || true
  ../bin/px4-listener vehicle_land_detected -n 1 > "$RUN_DIR/land_detected_after.txt" 2>&1 || true
  ../bin/px4-logger status > "$RUN_DIR/logger_after.txt" 2>&1 || true
  ../bin/px4-logger stop > "$RUN_DIR/logger_stop.txt" 2>&1 || true
)

echo "FLIGHT_DRIVER_RESULT=$RESULT"
echo "RUN_DIR=$RUN_DIR"
grep -E '任务状态|已记录本地|已确认解锁|到达航点|全部航点|RTL|landed' "$RUN_DIR/offboard_node.log" | tail -n 60 || true
if [[ "$RESULT" != "COMPLETE" && "$RESULT" != "COMPLETE_AFTER_FALLBACK" ]]; then
  tail -n 80 "$RUN_DIR/offboard_node.log" || true
  exit 1
fi
exit 0
