#!/usr/bin/env bash
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR" || exit 2
python3 - <<'PY'
import xml.etree.ElementTree as ET
ET.parse('orchard_preview.sdf')
ET.parse('orchard_static/model.sdf')
print('SDF_XML_OK')
PY
export GZ_SIM_RESOURCE_PATH="$DIR${GZ_SIM_RESOURCE_PATH:+:$GZ_SIM_RESOURCE_PATH}"
export GZ_PARTITION="mango_orchard_check_$$"
export LIBGL_ALWAYS_SOFTWARE=1
LOG="$DIR/gazebo_load.log"
echo "RESOURCE_PATH=$GZ_SIM_RESOURCE_PATH"
timeout 75s gz sim -s -r --headless-rendering --verbose 2 orchard_preview.sdf >"$LOG" 2>&1 &
PID=$!
READY=0
for i in $(seq 1 55); do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "GAZEBO_EXITED_EARLY"
    break
  fi
  if timeout 6 gz topic -e -t /clock -n 1 >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 1
done
if [[ "$READY" == "1" ]]; then
  echo "CLOCK_TOPIC_OK"
  timeout 8 gz topic -l | grep -E 'clock|stats|world' | head -20 || true
  echo "GAZEBO_MODEL_LIST"
  timeout 10 gz model --list 2>&1 | head -30 || true
else
  echo "NO_CLOCK_WITHIN_TIMEOUT"
fi
kill -TERM "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
sleep 1
echo "GAZEBO_LOG_TAIL"
tail -n 80 "$LOG"
if grep -Eiq '\[Err\]|Failed to load|Unable to find|Could not open|Segmentation fault|stack trace' "$LOG"; then
  echo "GAZEBO_ERRORS_FOUND"
  exit 1
fi
if [[ "$READY" != "1" ]]; then
  exit 1
fi
echo "GAZEBO_STATIC_LOAD_PASS"
