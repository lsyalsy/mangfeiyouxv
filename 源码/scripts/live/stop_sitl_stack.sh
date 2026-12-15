#!/usr/bin/env bash
# 按本次运行的 *.pid 精确停止 start_sitl_stack.sh 创建的进程组。
# 仅当组 leader 的 /proc/PID/cmdline 匹配预期进程名时才发信号。
set -euo pipefail
RUN_ID="${1:?run_id required}"
case "$RUN_ID" in *[!A-Za-z0-9_-]*) echo "invalid run_id"; exit 2 ;; esac
RUN_DIR="/mnt/d/ExperimentTRAE/芒飞有序/源码/results/live_control/$RUN_ID"
[ -d "$RUN_DIR" ] || { echo "run dir missing"; exit 2; }

for name in control status_gate clock_bridge px4 agent; do
  pid_file="$RUN_DIR/$name.pid"
  [ -r "$pid_file" ] || continue
  pid="$(cat "$pid_file")"
  case "$pid" in ''|*[!0-9]*) continue ;; esac
  [ -r "/proc/$pid/cmdline" ] || continue
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline")"
  case "$name:$cmd" in
    control:*flight_control_node*|status_gate:*vehicle_status_gate*|clock_bridge:*parameter_bridge*|px4:*bin/px4*|agent:*MicroXRCEAgent*) ;;
    *) echo "refuse unexpected $name pid=$pid"; continue ;;
  esac
  echo "TERM $name pgid=$pid"
  kill -TERM -- "-$pid" 2>/dev/null || true
done
sleep 3
for name in control status_gate clock_bridge px4 agent; do
  pid_file="$RUN_DIR/$name.pid"
  [ -r "$pid_file" ] || continue
  pid="$(cat "$pid_file")"
  case "$pid" in ''|*[!0-9]*) continue ;; esac
  # TERM 后 PID/PGID 可能被复用；KILL 前必须重新校验 leader 身份。
  [ -r "/proc/$pid/cmdline" ] || continue
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline")"
  case "$name:$cmd" in
    control:*flight_control_node*|status_gate:*vehicle_status_gate*|clock_bridge:*parameter_bridge*|px4:*bin/px4*|agent:*MicroXRCEAgent*) ;;
    *) echo "refuse KILL unexpected $name pid=$pid"; continue ;;
  esac
  if kill -0 -- "-$pid" 2>/dev/null; then
    echo "KILL $name pgid=$pid"
    kill -KILL -- "-$pid" 2>/dev/null || true
  fi
done
echo "STOP_REQUESTED $RUN_ID"
