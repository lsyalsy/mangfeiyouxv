#!/usr/bin/env bash
# 仅暂停/恢复本次 start_sitl_stack.sh 写入 agent.pid 的自有 Agent 进程组。
# 用法：agent_process_fault.sh stop|resume RUN_ID
set -euo pipefail
ACTION="${1:?stop|resume}"
RUN_ID="${2:?run_id}"
case "$RUN_ID" in
  *[!A-Za-z0-9_-]*) echo "invalid run_id"; exit 2 ;;
esac
RUN_DIR="/mnt/d/ExperimentTRAE/芒飞有序/源码/results/live_control/$RUN_ID"
PID="$(cat "$RUN_DIR/agent.pid")"
case "$PID" in
  ''|*[!0-9]*) echo "invalid agent pid"; exit 2 ;;
esac
if [ ! -r "/proc/$PID/cmdline" ] || ! tr '\0' ' ' < "/proc/$PID/cmdline" | grep -q 'MicroXRCEAgent'; then
  echo "refuse: pid $PID is not the expected MicroXRCEAgent"
  exit 3
fi
kill -0 -- "-$PID"
case "$ACTION" in
  stop) kill -STOP -- "-$PID"; echo "AGENT_GROUP_STOPPED=$PID" ;;
  resume) kill -CONT -- "-$PID"; echo "AGENT_GROUP_CONTINUED=$PID" ;;
  *) echo "invalid action"; exit 2 ;;
esac
