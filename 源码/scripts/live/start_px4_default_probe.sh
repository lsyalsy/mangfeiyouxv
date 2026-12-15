#!/usr/bin/env bash
# 官方 default 世界的短探针，用于对照 EKF/桥接；不自动解锁。
set -euo pipefail
RUN_ID="${1:-default_probe_01}"
RUN_DIR="/mnt/d/ExperimentTRAE/芒飞有序/源码/results/orchard_live/$RUN_ID"
mkdir -p "$RUN_DIR"
export GZ_PARTITION="mango_${RUN_ID}"
export GZ_SIM_RESOURCE_PATH="/home/mango/PX4-Autopilot/Tools/simulation/gz/models:${GZ_SIM_RESOURCE_PATH:-}"
export PX4_GZ_MODELS=/home/mango/PX4-Autopilot/Tools/simulation/gz/models
export PX4_GZ_WORLDS=/home/mango/PX4-Autopilot/Tools/simulation/gz/worlds
export PX4_GZ_STANDALONE=1
export PX4_GZ_WORLD=default
export PX4_GZ_MODEL_NAME=x500_probe
export PX4_SIM_MODEL=gz_x500
export PX4_SYS_AUTOSTART=4001
setsid gz sim --verbose=1 -r -s /home/mango/PX4-Autopilot/Tools/simulation/gz/worlds/default.sdf > "$RUN_DIR/gz.log" 2>&1 < /dev/null & GZ=$!
echo "$GZ" > "$RUN_DIR/gz.pid"
sleep 5
setsid gz model --spawn-file=/home/mango/PX4-Autopilot/Tools/simulation/gz/models/x500/model.sdf --model-name=x500_probe -x 0 -y 0 -z 0.2 > "$RUN_DIR/spawn.log" 2>&1 < /dev/null & SPAWN=$!
sleep 3
/home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent udp4 -p 8888 > "$RUN_DIR/agent.log" 2>&1 & AGENT=$!
sleep 2
mkdir -p "$RUN_DIR/rootfs/etc"
ln -sfn /home/mango/PX4-Autopilot/ROMFS/px4fmu_common/init.d-posix "$RUN_DIR/rootfs/etc/init.d-posix"
ln -sfn /home/mango/PX4-Autopilot/ROMFS/px4fmu_common/init.d "$RUN_DIR/rootfs/etc/init.d"
export PX4_ROOTFSDIR="$RUN_DIR/rootfs"
cd /home/mango/PX4-Autopilot
setsid /home/mango/PX4-Autopilot/build/px4_sitl_default/bin/px4 /home/mango/PX4-Autopilot/build/px4_sitl_default/etc -s etc/init.d-posix/rcS > "$RUN_DIR/px4.log" 2>&1 < /dev/null & PX4=$!
echo "$PX4" > "$RUN_DIR/px4.pid"
echo "$AGENT" > "$RUN_DIR/agent.pid"
echo "DEFAULT_PROBE_STARTED gz=$GZ px4=$PX4 agent=$AGENT partition=$GZ_PARTITION"
echo "$GZ_PARTITION" > "$RUN_DIR/partition.txt"
