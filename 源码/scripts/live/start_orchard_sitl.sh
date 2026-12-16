#!/usr/bin/env bash
# 合成果园单机 PX4 SITL 展示栈。默认启动 Gazebo GUI，但绝不自动解锁。
# 由 Windows 的“启动果园实时仿真.cmd”或 wsl bash 调用。
set -euo pipefail
unset PYTHONPATH
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
TRIAL_DIR="$SOURCE_ROOT/scene/showcase/sculta_orchard_trial"
IMPORT_DIR="$TRIAL_DIR/gazebo_import"
PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
AGENT_BIN="${AGENT_BIN:-/home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent}"
RUN_ID="${RUN_ID:-$(date +%Y%m%d_%H%M%S)}"
RUN_DIR="$SOURCE_ROOT/results/orchard_live/$RUN_ID"
RUNTIME_DIR="$SOURCE_ROOT/platform/runtime"
TOKEN_WIN="$RUNTIME_DIR/control_token"
SESSION_FILE="$RUNTIME_DIR/live_flight_session.json"
ORCHARD_SESSION="$RUNTIME_DIR/orchard_live_session.json"
PARTITION="mango_orchard_${RUN_ID//[^A-Za-z0-9_]/_}"
mkdir -p "$RUN_DIR" "$RUNTIME_DIR"
if [ -f "$ORCHARD_SESSION" ]; then
  echo "已有 orchard_live_session.json；请先运行 stop_orchard_sitl.sh，避免重复世界。" >&2
  exit 2
fi
if [ ! -s "$TOKEN_WIN" ]; then echo "缺少控制 Token：$TOKEN_WIN" >&2; exit 2; fi
for port in 8790 8888; do
  if ss -ltn 2>/dev/null | grep -q ":$port "; then echo "TCP 端口 $port 已被占用，拒绝启动" >&2; exit 2; fi
done
if ss -lun 2>/dev/null | grep -q ':8888 '; then
  echo "UDP 端口 8888 已被占用，拒绝启动（Micro XRCE-DDS Agent）" >&2
  exit 2
fi
if pgrep -f '^gz sim .*orchard_live\.sdf' >/dev/null 2>&1; then
  echo "已有 orchard_live Gazebo 进程；请先停止探针/旧栈。" >&2; exit 2
fi

# 仅准备 M300 视觉 GLB 并校验 SHA；不修改动力学/任务资产。
bash "$IMPORT_DIR/prepare_m300_visual.sh" >/dev/null

# 场景细节生成只依赖 CSV/OBJ/本地材质，幂等；随后重建世界中的碰撞分块与 8 机。
python3 "$TRIAL_DIR/prepare_orchard_details.py" >/dev/null
python3 "$TRIAL_DIR/export_live_orchard.py" --world-only --layout v3 >/dev/null

echo "$RUN_ID" > "$SOURCE_ROOT/results/orchard_live/latest_run_id"
echo "$RUN_DIR" > /tmp/mango_orchard_live_run_dir
rm -f "$SESSION_FILE" "$RUN_DIR/stop_requested"
cat > "$ORCHARD_SESSION" <<JSON
{"schema":"mango-orchard-runtime-v1","run_id":"$RUN_ID","world_name":"mango_orchard_live","gz_partition":"$PARTITION","started_epoch":$(date +%s),"started_at":"$(date -Is)","run_dir":"$RUN_DIR","synthetic":true,"georeferenced":false}
JSON

PIDS=""
cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  echo "cleanup: stopping only this run's process groups"
  for pid in ${PIDS:-}; do kill -TERM -- "-$pid" 2>/dev/null || true; done
  sleep 3
  for pid in ${PIDS:-}; do kill -KILL -- "-$pid" 2>/dev/null || true; done
  rm -f "$ORCHARD_SESSION"
  echo "finished_at=$(date -Is) exit=$rc" >> "$RUN_DIR/stack.log"
  exit "$rc"
}
trap cleanup EXIT INT TERM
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
  echo "world=mango_orchard_live"; echo "partition=$PARTITION"; echo "headless=${HEADLESS:-0}"
  echo "trees=4921"; echo "dynamic_model=x500_live"; echo "site=SITE_03"
} > "$RUN_DIR/environment.txt"

export GZ_PARTITION="$PARTITION"
export GZ_SIM_RESOURCE_PATH="$IMPORT_DIR:$IMPORT_DIR/orchard_static:$IMPORT_DIR/orchard_live:$PX4_ROOT/Tools/simulation/gz/models:${GZ_SIM_RESOURCE_PATH:-}"
export PX4_GZ_MODELS="$PX4_ROOT/Tools/simulation/gz/models"
export PX4_GZ_WORLDS="$PX4_ROOT/Tools/simulation/gz/worlds"
export DISPLAY="${DISPLAY:-:0}"
export ROS_DOMAIN_ID=0
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp

if [ "${HEADLESS:-0}" = "1" ]; then
  start_group gz gz sim --verbose=1 -r -s "$IMPORT_DIR/orchard_live.sdf"
else
  start_group gz gz sim --verbose=1 -r "$IMPORT_DIR/orchard_live.sdf"
fi

echo "waiting for Gazebo clock and create service"
ready=0
for i in $(seq 1 60); do
  if timeout 3 gz topic -e -t /world/mango_orchard_live/clock -n 1 >/dev/null 2>&1; then ready=1; break; fi
  if ! kill -0 "$(cat "$RUN_DIR/gz.pid")" 2>/dev/null; then echo "GZ_EXITED"; tail -n 80 "$RUN_DIR/gz.log"; exit 3; fi
  sleep 1
done
[ "$ready" = 1 ] || { echo "GZ_CLOCK_TIMEOUT"; exit 3; }
timeout 8 gz service -l 2>/dev/null | grep -q '^/world/mango_orchard_live/create$' \
  || { echo "GZ_CREATE_SERVICE_MISSING"; exit 3; }
echo "GZ_READY"

start_group agent "$AGENT_BIN" udp4 -p 8888
sleep 2

# 独立 PX4 rootfs，避免复用空场景的 home/参数；etc 使用只读链接。
PX4_ROOTFS="$RUN_DIR/px4_rootfs"
mkdir -p "$PX4_ROOTFS/etc"
ln -s "$PX4_ROOT/ROMFS/px4fmu_common/init.d-posix" "$PX4_ROOTFS/etc/init.d-posix"
ln -s "$PX4_ROOT/ROMFS/px4fmu_common/init.d" "$PX4_ROOTFS/etc/init.d"
export PX4_ROOTFSDIR="$PX4_ROOTFS"
export PX4_GZ_STANDALONE=1
export PX4_GZ_WORLD=mango_orchard_live
export PX4_GZ_MODEL_NAME=x500_live
export PX4_SIM_MODEL=gz_x500
export PX4_SYS_AUTOSTART=4001
export PX4_SIMULATOR=gz
cd "$PX4_ROOT"
start_group px4 "$PX4_ROOT/build/px4_sitl_default/bin/px4" \
  "$PX4_ROOT/build/px4_sitl_default/etc" -s etc/init.d-posix/rcS

set +u
source /opt/ros/jazzy/setup.bash
source "$ROS_WS/install/setup.bash"
set -u

# 等待 DDS 消息，而不是固定 sleep 后就宣称 ready。
odom_ok=0
for i in $(seq 1 60); do
  if timeout 4 ros2 topic echo --once /fmu/out/vehicle_odometry > "$RUN_DIR/odom_ready.yaml" 2>/dev/null; then
    odom_ok=1; break
  fi
  if ! kill -0 "$(cat "$RUN_DIR/px4.pid")" 2>/dev/null; then echo "PX4_EXITED"; tail -n 80 "$RUN_DIR/px4.log"; exit 4; fi
  sleep 1
done
[ "$odom_ok" = 1 ] || { echo "PX4_ODOM_TIMEOUT"; tail -n 60 "$RUN_DIR/px4.log"; exit 4; }
echo "PX4_ODOM_READY"

# /clock 桥用于 ROS use_sim_time；控制安全超时本身使用 monotonic。
start_group clock_bridge ros2 run ros_gz_bridge parameter_bridge --ros-args \
  -p config_file:="$ROS_WS/install/mango_bridge/share/mango_bridge/config/ros_gz_bridge.yaml"
sleep 1

WAYPOINTS="$RUN_DIR/initialize_ned.json"
cat > "$WAYPOINTS" <<'JSON'
{
  "frame": "ned",
  "notice": "INITIALIZATION_ONLY_AUTO_START_FALSE; replaced by authenticated orchard start",
  "waypoints": [
    {"name": "init_only", "x": 0, "y": 0, "z": 0, "hold_s": 0}
  ]
}
JSON
ORCHARD_MISSION_FILE="${ORCHARD_MISSION_FILE:-$TRIAL_DIR/orchard_mission_v3.json}"
case "$(realpath -m "$ORCHARD_MISSION_FILE")" in
  "$TRIAL_DIR"/orchard_mission.json|"$TRIAL_DIR"/orchard_mission_v2.json|"$TRIAL_DIR"/orchard_mission_v3.json) ;;
  *) echo "只允许 V1/V2/V3 已登记任务：$ORCHARD_MISSION_FILE" >&2; exit 2;;
esac
[ -s "$ORCHARD_MISSION_FILE" ] || { echo "任务文件不存在：$ORCHARD_MISSION_FILE" >&2; exit 2; }
echo "mission_file=$ORCHARD_MISSION_FILE" >> "$RUN_DIR/environment.txt"
start_group control ros2 run mango_bridge flight_control_node --ros-args \
  -p waypoints_file:="$WAYPOINTS" \
  -p auto_start:=false \
  -p use_sim_time:=true \
  -p control_port:=8790 \
  -p control_token_file:="$TOKEN_WIN" \
  -p control_run_dir:="$RUN_DIR" \
  -p control_session_file:="$SESSION_FILE" \
  -p orchard_manifest_file:="$TRIAL_DIR/live_orchard_manifest.json" \
  -p orchard_mission_file:="$ORCHARD_MISSION_FILE" \
  -p collision_trees_csv:="$TRIAL_DIR/final_trees.csv" \
  -p collision_safety_margin_m:=1.0

control_ok=0
for i in $(seq 1 45); do
  if python3 - "$TOKEN_WIN" <<'PY'
import json,sys,urllib.request,urllib.error
try:
    req=urllib.request.Request('http://127.0.0.1:8790/v1/status',headers={'X-Control-Token':open(sys.argv[1]).read().strip()})
    with urllib.request.urlopen(req,timeout=2) as r:
        d=json.load(r)
    assert d.get('connected') and d.get('odom_fresh') and d.get('status_fresh')
    assert d.get('home_stable') and d.get('preflight_pass') is True
    assert d.get('armed') is False
except (urllib.error.URLError, ConnectionError, AssertionError, TimeoutError):
    raise SystemExit(1)
print(json.dumps({k:d.get(k) for k in ('run_id','home_ned','position_ned','preflight_pass','home_stable')},ensure_ascii=False))
PY
  then control_ok=1; break; fi
  if ! kill -0 "$(cat "$RUN_DIR/control.pid")" 2>/dev/null; then echo "CONTROL_EXITED"; tail -n 80 "$RUN_DIR/control.log"; exit 5; fi
  sleep 1
done
[ "$control_ok" = 1 ] || { echo "CONTROL_PREFLIGHT_TIMEOUT"; tail -n 80 "$RUN_DIR/control.log"; exit 5; }

cat > "$RUNTIME_DIR/orchard_live_ready.json" <<JSON
{"ready":true,"run_id":"$RUN_ID","world_name":"mango_orchard_live","ready_at":"$(date -Is)","gazebo_gui":$([ "${HEADLESS:-0}" = "1" ] && echo false || echo true)}
JSON
echo "ORCHARD_SITL_READY run_id=$RUN_ID run_dir=$RUN_DIR"
echo "等待认证 API 启动任务；本脚本不会自动 Arm。"
while true; do
  if [ -f "$RUN_DIR/stop_requested" ]; then
    echo "ORCHARD_SITL_STOP_REQUESTED run_id=$RUN_ID"
    exit 0
  fi
  for name in px4 control gz; do
    pid_file="$RUN_DIR/$name.pid"
    if [ -f "$pid_file" ] && ! kill -0 "$(cat "$pid_file")" 2>/dev/null; then
      echo "${name^^}_EXITED"; tail -n 60 "$RUN_DIR/$name.log" || true; exit 6
    fi
  done
  sleep 2
done
