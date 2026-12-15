#!/usr/bin/env bash
# 独立启动 PX4 SITL + Gazebo Harmonic，保存日志；不执行 Offboard/Arm。
# 用法：bash run_sitl_headless.sh [运行目录]
set -eo pipefail

PX4_DIR="${PX4_DIR:-/home/mango/PX4-Autopilot}"
RUN_ROOT="${1:-/mnt/d/ExperimentTRAE/芒飞有序/源码/results/sitl_runs}"
STAMP="$(date +%Y%m%d_%H%M%S)"
RUN_DIR="$RUN_ROOT/$STAMP"
mkdir -p "$RUN_DIR"
export HEADLESS=1
export PX4_GZ_MODEL="${PX4_GZ_MODEL:-x500}"
export PX4_GZ_WORLD="${PX4_GZ_WORLD:-default}"
export GZ_PARTITION="mango_sitl_$$"
export PYTHONPATH="/mnt/d/WSL/venvs/px4/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}"
export PATH="/mnt/d/WSL/venvs/px4/bin:$PATH"

echo "RUN_DIR=$RUN_DIR"
echo "GZ_PARTITION=$GZ_PARTITION"
echo "$GZ_PARTITION" > "$RUN_DIR/gz_partition.txt"
echo "PX4_DIR=$PX4_DIR WORLD=$PX4_GZ_WORLD MODEL=$PX4_GZ_MODEL" | tee "$RUN_DIR/command.txt"

cd "$PX4_DIR"
# setsid 便于结束整个 make/cmake/gz/PX4 进程组，避免 pkill 误伤其他项目。
setsid make px4_sitl gz_x500 > "$RUN_DIR/sitl.log" 2>&1 &
PID=$!
echo "$PID" > "$RUN_DIR/launcher.pid"
cleanup() {
    kill -TERM -- "-$PID" 2>/dev/null || true
    sleep 3
    kill -KILL -- "-$PID" 2>/dev/null || true
}
trap cleanup EXIT

for i in $(seq 1 90); do
    if ! kill -0 "$PID" 2>/dev/null; then
        echo "SITL_EXITED_EARLY"
        tail -n 80 "$RUN_DIR/sitl.log" || true
        exit 1
    fi
    if timeout 5 gz topic -e -t /clock -n 1 > "$RUN_DIR/clock.txt" 2>&1; then
        echo "GZ_CLOCK_OK"
        break
    fi
    sleep 2
done

if [ ! -s "$RUN_DIR/clock.txt" ]; then
    echo "SITL_NO_CLOCK"
    tail -n 100 "$RUN_DIR/sitl.log" || true
    exit 1
fi

# 等待 PX4 uXRCE-DDS 与 vehicle_odometry；此时尚未启动 Agent，仅记录 PX4 侧状态。
sleep 10
if grep -Eiq 'ERROR|FATAL|Segmentation fault' "$RUN_DIR/sitl.log"; then
    echo "SITL_LOG_ERRORS_FOUND (需人工区分非致命告警)"
    grep -Ei 'ERROR|FATAL|Segmentation fault' "$RUN_DIR/sitl.log" | tail -n 20 || true
fi
echo "SITL_STARTUP_OBSERVATION_DONE"
echo "保持运行 60s 供只读话题检查；脚本结束时只清理本进程组。"
sleep "${HOLD_S:-60}"
exit 0
