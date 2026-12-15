#!/usr/bin/env bash
# 单级 SITL 性能采集：独立 GZ_PARTITION/进程组，只清理本脚本启动的实例。
# 驱动不发送 Arm/飞行指令且不启动任务节点；未直接读取 arming 状态，
# 因此只能称“无 Arm 请求的静态采集”，不能声称已核实 disarmed。
# 不代表飞行/相机/风场/事件负载。
set -uo pipefail

TIER="${1:?用法：run_sitl_bench_tier.sh S0|S1|S2 [duration] [warmup]}"
DURATION="${2:-60}"
WARMUP="${3:-10}"
SOURCE_ROOT="/mnt/d/ExperimentTRAE/芒飞有序/源码"
PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
RESULTS="${RESULTS:-$SOURCE_ROOT/results/sitl_benchmark}"
case "$TIER" in
  S0) WORLD="$SOURCE_ROOT/results/orchard_dem_candidate_4000/sitl_s0_terrain.sdf"; TREES=0; SPAWN="232,268,1246.0" ;;
  S1) WORLD="$SOURCE_ROOT/results/orchard_dem_candidate_1000/sitl_s1.sdf"; TREES=1000; SPAWN="232,268,1246.0" ;;
  S2) WORLD="$SOURCE_ROOT/results/orchard_dem_candidate_4000/sitl_s2.sdf"; TREES=4000; SPAWN="232,268,1246.0" ;;
  *) echo "未知 tier $TIER（仅 S0/S1/S2）"; exit 2 ;;
esac
[ -f "$WORLD" ] || { echo "世界不存在：$WORLD"; exit 2; }
mkdir -p "$RESULTS"
STAMP="$(date +%Y%m%d_%H%M%S)"
PREFIX="$RESULTS/${TIER}_${STAMP}"
RUN_DIR="${PREFIX}_files"
mkdir -p "$RUN_DIR"
PARTITION="mango_bench_${TIER}_$$"
export GZ_PARTITION="$PARTITION"
export GZ_SIM_RESOURCE_PATH="$(dirname "$WORLD"):${GZ_SIM_RESOURCE_PATH:-}"
export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-0}"
export HEADLESS=1
export PX4_SIM_MODEL=gz_x500
# 直接启动绝对路径世界；PX4 以 standalone 方式连接，避免 rcS 到内置
# PX4_GZ_WORLDS 目录查找自定义 SDF。
export PX4_GZ_WORLD="$(basename "$WORLD" .sdf)"
export PX4_GZ_MODEL_POSE="$SPAWN"
export PX4_GZ_STANDALONE=1
unset PYTHONPATH

# 版本/场景证据先落盘；任何一级失败都不修改世界或阈值。
sha256sum "$WORLD" > "$RUN_DIR/world.sha256"
sha256sum "$(dirname "$WORLD")/heightmap.png" >> "$RUN_DIR/world.sha256"
{
  echo "tier=$TIER trees=$TREES duration=$DURATION warmup=$WARMUP"
  echo "world=$WORLD"
  echo "world_name=$PX4_GZ_WORLD spawn=$SPAWN"
  echo "gz_partition=$PARTITION"
  echo "libgl_always_software=$LIBGL_ALWAYS_SOFTWARE"
  echo "started_at=$(date -Is)"
  gz sim --versions 2>&1 | head -n 2
  dpkg-query -W -f='gz-sim=%{Version}\n' gz-sim 2>/dev/null || true
  git -C "$PX4_ROOT" describe --tags --always 2>/dev/null || true
  git -C "$PX4_ROOT" rev-parse HEAD 2>/dev/null || true
  uname -a
} > "$RUN_DIR/environment.txt"

# 每个 tier 使用独立 rootfs，避免 parameters/dataman/log 相互覆盖；首次从
# PX4 默认 rootfs 复制小型配置，不复制 build 二进制。
WORK="$RUN_DIR/rootfs"
mkdir -p "$WORK"
cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
for item in etc parameters.bson parameters_backup.bson dataman; do
  if [ -e "$item" ]; then cp -a "$item" "$WORK/"; fi
done
cd "$WORK"
export PX4_SIM_MODEL PX4_GZ_WORLD PX4_GZ_MODEL_POSE PX4_GZ_STANDALONE HEADLESS GZ_PARTITION GZ_SIM_RESOURCE_PATH LIBGL_ALWAYS_SOFTWARE
setsid gz sim --verbose=1 -r -s "$WORLD" > "$RUN_DIR/gz_console.log" 2>&1 < /dev/null &
GZ_PID=$!
echo "$GZ_PID" > "$RUN_DIR/gz.pid"
sleep 3
setsid "$PX4_ROOT/build/px4_sitl_default/bin/px4" -d > "$RUN_DIR/px4_console.log" 2>&1 < /dev/null &
PX4_PID=$!
echo "$PX4_PID" > "$RUN_DIR/px4.pid"

BRIDGE_PID=""
cleanup() {
  # 不在 cleanup 中调用交互式 commander：无 TTY/服务器异常时它可能一直等待。
  if [ -n "$BRIDGE_PID" ]; then
    kill -TERM -- "-$BRIDGE_PID" 2>/dev/null || true
    kill -KILL -- "-$BRIDGE_PID" 2>/dev/null || true
  fi
  if kill -0 "$PX4_PID" 2>/dev/null; then
    kill -TERM -- "-$PX4_PID" 2>/dev/null || true
    sleep 3
    kill -KILL -- "-$PX4_PID" 2>/dev/null || true
  fi
  if kill -0 "$GZ_PID" 2>/dev/null; then
    kill -TERM -- "-$GZ_PID" 2>/dev/null || true
    sleep 2
    kill -KILL -- "-$GZ_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

READY=0
for ((i=0; i<90; i++)); do
  if ! kill -0 "$PX4_PID" 2>/dev/null; then echo "PX4_EXITED_EARLY"; break; fi
  if timeout 6 gz topic -e -t /clock -n 1 > "$RUN_DIR/gz_clock.txt" 2>&1; then READY=1; echo GZ_CLOCK_OK; break; fi
  sleep 1
done
if [ "$READY" -ne 1 ]; then
  echo "TIER_${TIER}_START_FAIL_NO_CLOCK"
  tail -n 40 "$RUN_DIR/px4_console.log" || true
  tail -n 40 "$RUN_DIR/gz_console.log" || true
  exit 2
fi

# ROS /clock 桥只属于本 tier；使用同一 ROS_DOMAIN_ID，但 GZ_PARTITION 已隔离。
# ROS Jazzy setup 引用可能未定义的 AMENT_TRACE_SETUP_FILES，临时关闭 nounset。
set +u
# shellcheck disable=SC1091
source /opt/ros/jazzy/setup.bash
# shellcheck disable=SC1091
source "$ROS_WS/install/setup.bash"
set -u
export ROS_DOMAIN_ID=0
setsid ros2 run ros_gz_bridge parameter_bridge --ros-args \
  -p config_file:="$ROS_WS/install/mango_bridge/share/mango_bridge/config/ros_gz_bridge.yaml" \
  > "$RUN_DIR/clock_bridge.log" 2>&1 < /dev/null &
BRIDGE_PID=$!
sleep 3
# 只做有限等待的状态探测；commander 卡住不能阻塞性能采集。
(cd "$WORK" && timeout 8 "$PX4_ROOT/build/px4_sitl_default/bin/px4-commander" status > "$RUN_DIR/preflight.log" 2>&1 || true)

BENCH_STARTED="$(date -Is)"
PYTHONUNBUFFERED=1 python3 -u "$SOURCE_ROOT/bench/bench_recorder.py" \
  --tier "$TIER" --duration "$DURATION" --warmup "$WARMUP" \
  --interval 1 --target-rtf 0.9 --min-samples 5 \
  --out "$PREFIX" > "$RUN_DIR/recorder_console.log" 2>&1
RECORD_RC=$?
cat "$RUN_DIR/recorder_console.log"
cp "$PREFIX"_summary.json "$RUN_DIR" 2>/dev/null || true
cp "$PREFIX".csv "$RUN_DIR" 2>/dev/null || true
if [ -s "$PREFIX"_summary.json ]; then
  python3 "$SOURCE_ROOT/scripts/finalize_bench_summary.py" \
    --summary "$PREFIX"_summary.json --run-dir "$RUN_DIR" \
    --world "$WORLD" --trees "$TREES" --spawn "$SPAWN" || true
fi

# 保存退出状态与明显错误线索；不把 warning 自动等同于无效。
{
  echo "record_rc=$RECORD_RC"
  echo "started_at=$BENCH_STARTED"
  echo "finished_at=$(date -Is)"
} > "$RUN_DIR/result.txt"
grep -Ei '\[Err\]|Segmentation fault|stack trace|Failed to load|Unable to find|Could not open' \
  "$RUN_DIR/px4_console.log" > "$RUN_DIR/error_lines.txt" 2>/dev/null || true
echo "TIER=$TIER RECORD_RC=$RECORD_RC PREFIX=$PREFIX"
exit "$RECORD_RC"
