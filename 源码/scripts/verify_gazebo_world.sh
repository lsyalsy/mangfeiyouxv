#!/usr/bin/env bash
# 在 WSL2/Ubuntu 内无界面加载指定 Gazebo world，并检查 /clock。
# 用法：bash verify_gazebo_world.sh /path/to/world.sdf [timeout_s]
set -uo pipefail

WORLD="${1:-}"
TIMEOUT_S="${2:-45}"
if [[ -z "$WORLD" || ! -f "$WORLD" ]]; then
    echo "用法：$0 /path/to/world.sdf [timeout_s]" >&2
    exit 2
fi
WORLD="$(realpath "$WORLD")"
WORLD_DIR="$(dirname "$WORLD")"
LOG_DIR="${MANGO_GZ_LOG_DIR:-$WORLD_DIR/gz_validation}"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="$LOG_DIR/gz_load_${STAMP}.log"
PARTITION="mango_verify_$$"
export GZ_PARTITION="$PARTITION"
export GZ_SIM_RESOURCE_PATH="$WORLD_DIR${GZ_SIM_RESOURCE_PATH:+:$GZ_SIM_RESOURCE_PATH}"
export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"

echo "WORLD=$WORLD"
echo "LOG=$LOG"
echo "PARTITION=$PARTITION"

# 只清理本脚本启动的进程组，不使用 pkill -f gz，避免误杀其他项目。
setsid gz sim -s -r --headless-rendering "$WORLD" >"$LOG" 2>&1 &
GZ_PID=$!
cleanup() {
    kill -TERM -- "-$GZ_PID" 2>/dev/null || true
    sleep 2
    kill -KILL -- "-$GZ_PID" 2>/dev/null || true
}
trap cleanup EXIT

READY=0
for ((i=0; i<TIMEOUT_S; i++)); do
    if ! kill -0 "$GZ_PID" 2>/dev/null; then
        echo "GAZEBO_EXITED_EARLY"
        break
    fi
    if timeout 8 gz topic -e -t /clock -n 1 >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 1
done

if [[ "$READY" -ne 1 ]]; then
    echo "GZ_LOAD_FAIL_NO_CLOCK"
    tail -n 80 "$LOG" 2>/dev/null || true
    exit 1
fi

echo "CLOCK_TOPIC_VISIBLE"
timeout 8 gz topic -e -t /clock -n 1 >"$LOG_DIR/clock_${STAMP}.txt" 2>&1
CLOCK_RC=$?
timeout 8 gz topic -l >"$LOG_DIR/topics_${STAMP}.txt" 2>&1 || true
if [[ "$CLOCK_RC" -ne 0 ]]; then
    echo "GZ_CLOCK_NO_MESSAGE rc=$CLOCK_RC"
    tail -n 60 "$LOG" 2>/dev/null || true
    exit 1
fi
echo "CLOCK_MESSAGE_OK"

# 明显的资源/ SDF 错误判失败；警告保留供人工检查。
if grep -Eiq '\[Err\]|Error [0-9]+|Failed to load|Unable to find|Could not open|Segmentation fault|stack trace' "$LOG"; then
    echo "GZ_LOAD_ERRORS_FOUND"
    grep -Ei '\[Err\]|Error [0-9]+|Failed to load|Unable to find|Could not open|Segmentation fault|stack trace' "$LOG" | tail -30
    exit 1
fi

echo "GZ_WORLD_LOAD_PASS"
grep -E "world|Physics|heightmap|Loaded" "$LOG" | tail -n 15 || true
exit 0
