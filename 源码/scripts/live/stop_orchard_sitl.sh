#!/usr/bin/env bash
# 只停止当前 orchard_live run_id 的进程组；不使用全局 pkill。
set -u
SOURCE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUNTIME_DIR="$SOURCE_ROOT/platform/runtime"
RUN_ID="${RUN_ID:-$(cat "$SOURCE_ROOT/results/orchard_live/latest_run_id" 2>/dev/null || true)}"
if [ -z "${RUN_ID:-}" ]; then echo "没有 latest_run_id"; exit 0; fi
RUN_DIR="$SOURCE_ROOT/results/orchard_live/$RUN_ID"
if [ ! -d "$RUN_DIR" ]; then echo "运行目录不存在：$RUN_DIR"; exit 0; fi
: > "$RUN_DIR/stop_requested"
for name in control clock_bridge px4 agent gz; do
  file="$RUN_DIR/$name.pid"
  [ -f "$file" ] || continue
  pid="$(cat "$file" 2>/dev/null || true)"
  case "$pid" in ''|*[!0-9]*) continue;; esac
  echo "stop $name pgid=$pid"
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
done
sleep 3
for name in control clock_bridge px4 agent gz; do
  file="$RUN_DIR/$name.pid"
  [ -f "$file" ] || continue
  pid="$(cat "$file" 2>/dev/null || true)"
  case "$pid" in ''|*[!0-9]*) continue;; esac
  if kill -0 "$pid" 2>/dev/null; then kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true; fi
done
rm -f "$RUNTIME_DIR/orchard_live_session.json" "$RUNTIME_DIR/orchard_live_ready.json"
echo "ORCHARD_SITL_STOPPED run_id=$RUN_ID"
