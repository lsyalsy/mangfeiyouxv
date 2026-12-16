#!/usr/bin/env bash
# 只停止指定 B1 run 的 setsid 进程组；PID 必须仍带有本 run 环境标记，杜绝全局 pkill。
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
RUN_ROOT="$SOURCE_ROOT/results/orchard_live/fleet_runs"
SESSION_FILE="$SOURCE_ROOT/platform/runtime/orchard_fleet_session.json"
RUN_DIR=""
RUN_ID="${RUN_ID:-}"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --run-dir) RUN_DIR="$2"; shift 2;;
    --run-id) RUN_ID="$2"; shift 2;;
    -h|--help) echo "用法：stop_orchard_fleet.sh [--run-dir DIR|--run-id ID]"; exit 0;;
    *) echo "未知参数：$1" >&2; exit 2;;
  esac
done
if [ -z "$RUN_DIR" ] && [ -n "$RUN_ID" ]; then RUN_DIR="$RUN_ROOT/$RUN_ID"; fi
if [ -z "$RUN_DIR" ]; then
  RUN_ID="$(cat "$SOURCE_ROOT/results/orchard_live/latest_fleet_run_id" 2>/dev/null || true)"
  [ -n "$RUN_ID" ] && RUN_DIR="$RUN_ROOT/$RUN_ID"
fi
if [ -z "$RUN_DIR" ] || [ ! -d "$RUN_DIR" ]; then
  echo "没有可停止的 fleet run（RUN_DIR=$RUN_DIR）"
  exit 0
fi
RUN_DIR="$(cd "$RUN_DIR" && pwd -P)"
case "$RUN_DIR" in
  "$SOURCE_ROOT/results/orchard_live/"*) ;;
  *) echo "拒绝停止 results/orchard_live 之外的目录：$RUN_DIR" >&2; exit 2;;
esac
RUN_ID="$(basename "$RUN_DIR")"
: > "$RUN_DIR/stop_requested"

pid_belongs_to_run() {
  local pid="$1"
  [ -n "$pid" ] && [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  [ -r "/proc/$pid/environ" ] || return 1
  tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -Fxq "MANGO_ORCHARD_RUN_DIR=$RUN_DIR"
}

stop_pid() {
  local name="$1" pid="$2"
  if ! pid_belongs_to_run "$pid"; then
    echo "skip $name pid=$pid：已退出、PID 复用或不属于本 run"
    return 0
  fi
  local pgid
  pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ')"
  if [ "$pgid" != "$pid" ]; then
    echo "skip $name pid=$pid：不是本 run 记录的独立进程组组长 (pgid=$pgid)"
    return 0
  fi
  echo "stop $name pgid=$pid"
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
}

PIDS_FILE="$RUN_DIR/pids.tsv"
if [ -f "$PIDS_FILE" ]; then
  while IFS=$'\t' read -r name pid; do stop_pid "$name" "$pid"; done < "$PIDS_FILE"
fi
# 兼容启动中途尚未写 pids.tsv 的情况：只扫描带精确 run 标记且进程组组长匹配者。
for proc in /proc/[0-9]*; do
  pid="${proc##*/}"
  pid_belongs_to_run "$pid" || continue
  pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ')"
  [ "$pgid" = "$pid" ] && stop_pid "discovered_$pid" "$pid"
done

sleep 4
if [ -f "$PIDS_FILE" ]; then
  while IFS=$'\t' read -r name pid; do
    if pid_belongs_to_run "$pid"; then
      pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ')"
      if [ "$pgid" = "$pid" ]; then
        echo "kill $name pgid=$pid"
        kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
      fi
    fi
  done < "$PIDS_FILE"
fi
sleep 1

# 清理后核验：只报告本 run 标记的残留；其他 gz/PX4 一律不碰。
python3 - "$RUN_DIR" <<'PY'
import json, os, sys, time
from pathlib import Path
run=Path(sys.argv[1]); marker=f"MANGO_ORCHARD_RUN_DIR={run}".encode()
remaining=[]
for entry in Path('/proc').iterdir():
    if not entry.name.isdigit(): continue
    try:
        env=(entry/'environ').read_bytes()
        if marker in env.split(b'\0'):
            stat=(entry/'stat').read_text()
            remaining.append({'pid':int(entry.name),'stat':stat.split()[2],
                              'args':(entry/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')[:300]})
    except (OSError,PermissionError): pass
report={'run_id':run.name,'stopped_at':time.time(),'remaining_run_processes':remaining,
        'scope':'only processes carrying exact MANGO_ORCHARD_RUN_DIR marker; foreign processes untouched'}
(run/'stop_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print('STOP_REPORT',json.dumps({'remaining':len(remaining)},ensure_ascii=False))
if remaining:
    print(json.dumps(remaining,ensure_ascii=False),file=sys.stderr)
PY

if [ -f "$SESSION_FILE" ]; then
  session_run="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("run_id",""))' "$SESSION_FILE" 2>/dev/null || true)"
  if [ "$session_run" = "$RUN_ID" ]; then rm -f "$SESSION_FILE"; fi
fi
echo "ORCHARD_FLEET_STOPPED run_id=$RUN_ID"
