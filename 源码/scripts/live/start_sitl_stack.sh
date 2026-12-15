#!/usr/bin/env bash
# 启动空场景 PX4 SITL + Agent + /clock + 实时控制网关。
# 默认只启动并等待，不发送 Arm/Offboard/起飞命令；任务由认证 HTTP API 另行启动。
set -euo pipefail
unset PYTHONPATH
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
AGENT_BIN="${AGENT_BIN:-/home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent}"
RUN_ID="${RUN_ID:-$(date +%Y%m%d_%H%M%S)}"
RUN_DIR="$SOURCE_ROOT/results/live_control/$RUN_ID"
RUNTIME_DIR="$SOURCE_ROOT/platform/runtime"
TOKEN_WIN="$RUNTIME_DIR/control_token"
mkdir -p "$RUN_DIR"
# 清理上一轮已退出网关留下的“实时”快照，避免平台误读为新架次在线。
rm -f "$RUNTIME_DIR/live_flight_session.json"
echo "$RUN_ID" > "$SOURCE_ROOT/results/live_control/latest_run_id"
echo "$RUN_DIR" > /tmp/mango_live_run_dir

if [ ! -s "$TOKEN_WIN" ]; then echo "缺少控制 Token：$TOKEN_WIN"; exit 2; fi
# WSL 可直接读取 /mnt/d 上的 Token；不复制到仓库其他位置。
TOKEN_PATH="$TOKEN_WIN"

for port in 8790; do
  if ss -ltn 2>/dev/null | grep -q ":$port "; then echo "端口 $port 已被占用，拒绝启动"; exit 2; fi
done

cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  echo "cleanup: stopping only process groups started by this script"
  for pid in ${PIDS:-}; do
    kill -TERM -- "-$pid" 2>/dev/null || true
  done
  sleep 2
  for pid in ${PIDS:-}; do
    kill -KILL -- "-$pid" 2>/dev/null || true
  done
  echo "finished_at=$(date -Is)" >> "$RUN_DIR/stack.log"
  exit "$rc"
}
trap cleanup EXIT INT TERM
PIDS=""
start_group() {
  local name="$1"; shift
  setsid "$@" > "$RUN_DIR/$name.log" 2>&1 < /dev/null &
  local pid=$!
  PIDS="$PIDS $pid"
  echo "$pid" > "$RUN_DIR/$name.pid"
  echo "started $name pgid=$pid"
}

{
  echo "run_id=$RUN_ID"; echo "started_at=$(date -Is)"; echo "source=$SOURCE_ROOT"
  git -C "$PX4_ROOT" rev-parse HEAD 2>/dev/null || true
} > "$RUN_DIR/environment.txt"

# Agent 使用独立 UDP 端口 8888；PX4 默认 SITL 会连接本机 8888。
start_group agent "$AGENT_BIN" udp4 -p 8888
sleep 1

# 使用 PX4 默认空世界，不加载果园/候选 DEM。
cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
start_group px4 "$PX4_ROOT/build/px4_sitl_default/bin/px4" -d
sleep 5

set +u
source /opt/ros/jazzy/setup.bash
source "$ROS_WS/install/setup.bash"
set -u
export ROS_DOMAIN_ID=0
start_group clock_bridge ros2 run ros_gz_bridge parameter_bridge --ros-args \
  -p config_file:="$ROS_WS/install/mango_bridge/share/mango_bridge/config/ros_gz_bridge.yaml"
sleep 2

# 控制节点仍要求一个合法 NED 文件用于基类初始化；不会 auto_start。
WAYPOINTS="$ROS_WS/install/mango_bridge/share/mango_bridge/waypoints/example_square_ned.json"
STATUS_TOPIC="fmu/out/vehicle_status"
if [ "${MANGO_STATUS_GATE:-0}" = "1" ]; then
  GATE_FILE="$RUN_DIR/status_gate.txt"
  printf 'OPEN\n' > "$GATE_FILE"
  start_group status_gate ros2 run mango_bridge vehicle_status_gate --ros-args \
    -p source_topic:="fmu/out/vehicle_status" \
    -p gated_topic:="mango/test/vehicle_status_gated" \
    -p gate_file:="$GATE_FILE"
  STATUS_TOPIC="mango/test/vehicle_status_gated"
  echo "STATUS_GATE_ENABLED file=$GATE_FILE topic=$STATUS_TOPIC"
fi

start_group control ros2 run mango_bridge flight_control_node --ros-args \
  -p waypoints_file:="$WAYPOINTS" \
  -p auto_start:=false \
  -p use_sim_time:=true \
  -p control_port:=8790 \
  -p control_token_file:="$TOKEN_PATH" \
  -p control_run_dir:="$RUN_DIR" \
  -p control_session_file:="$RUNTIME_DIR/live_flight_session.json" \
  -p status_topic:="$STATUS_TOPIC"

echo "STACK_READY run_dir=$RUN_DIR"
echo "按 Ctrl+C 停止本脚本启动的全部进程；不会执行全局 pkill。"
# 监控自己启动的关键进程；任一退出就结束并清理其余进程。
while true; do
  if ! kill -0 "$(cat "$RUN_DIR/control.pid")" 2>/dev/null; then
    echo "CONTROL_EXITED"; tail -n 80 "$RUN_DIR/control.log" || true; exit 1
  fi
  if ! kill -0 "$(cat "$RUN_DIR/px4.pid")" 2>/dev/null; then
    echo "PX4_EXITED"; tail -n 60 "$RUN_DIR/px4.log" || true; exit 1
  fi
  sleep 2
done
