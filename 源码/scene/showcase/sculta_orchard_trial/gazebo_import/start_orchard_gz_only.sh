#!/usr/bin/env bash
# 仅启动果园 Gazebo，用于模型/地形/静止检查；不启动 PX4、不解锁。
set -euo pipefail
SOURCE_ROOT="/mnt/d/ExperimentTRAE/芒飞有序/源码"
IMPORT_DIR="$SOURCE_ROOT/scene/showcase/sculta_orchard_trial/gazebo_import"
RUN_DIR="${RUN_DIR:-$SOURCE_ROOT/results/orchard_live/gz_only_$(date +%Y%m%d_%H%M%S)}"
mkdir -p "$RUN_DIR"
export GZ_PARTITION="${GZ_PARTITION:-mango_orchard_gzonly}"
export GZ_SIM_RESOURCE_PATH="$IMPORT_DIR:$IMPORT_DIR/orchard_static:$IMPORT_DIR/orchard_live:/home/mango/PX4-Autopilot/Tools/simulation/gz/models:${GZ_SIM_RESOURCE_PATH:-}"
export PX4_GZ_MODELS=/home/mango/PX4-Autopilot/Tools/simulation/gz/models
export PX4_GZ_WORLDS=/home/mango/PX4-Autopilot/Tools/simulation/gz/worlds
export DISPLAY="${DISPLAY:-:0}"
echo "$RUN_DIR" > /tmp/mango_orchard_gz_only_run_dir
bash "$IMPORT_DIR/prepare_m300_visual.sh" >/dev/null
echo "$GZ_PARTITION" > "$RUN_DIR/gz_partition.txt"
cd "$IMPORT_DIR"
if [ "${HEADLESS:-0}" = "1" ]; then
  exec gz sim --verbose=1 -r -s "$IMPORT_DIR/orchard_live.sdf" > "$RUN_DIR/gz.log" 2>&1
else
  exec gz sim --verbose=1 -r "$IMPORT_DIR/orchard_live.sdf" > "$RUN_DIR/gz.log" 2>&1
fi
