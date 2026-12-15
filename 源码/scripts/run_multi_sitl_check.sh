#!/usr/bin/env bash
# 双机/三机 SITL 隔离检查。默认只启动、只读验证，不解锁、不起飞。
# 必须在新的 WSL 会话中运行；只清理本脚本启动的 Agent/GZ/PX4 进程组。
set -eo pipefail

COUNT="${1:-2}"
START_INDEX="${START_INDEX:-0}"
PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
SOURCE_ROOT="/mnt/d/ExperimentTRAE/芒飞有序/源码"
RUN_ROOT="$SOURCE_ROOT/results/multi_sitl"
STAMP="$(date +%Y%m%d_%H%M%S)"
RUN_DIR="$RUN_ROOT/check_${COUNT}_${STAMP}"
mkdir -p "$RUN_DIR"
echo "$RUN_DIR" > /tmp/mango_multi_run_dir
export GZ_PARTITION="mango_multi_$$"
export GZ_SIM_RESOURCE_PATH="$PX4_ROOT/Tools/simulation/gz/models:$PX4_ROOT/Tools/simulation/gz/worlds${GZ_SIM_RESOURCE_PATH:+:$GZ_SIM_RESOURCE_PATH}"
export HEADLESS=1
export PX4_GZ_STANDALONE=1
unset PYTHONPATH

PIDS=()
cleanup() {
  for pid in "${PIDS[@]}"; do
    kill -TERM -- "-$pid" 2>/dev/null || true
  done
  sleep 4
  for pid in "${PIDS[@]}"; do
    kill -KILL -- "-$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT

cd /home/mango/Micro-XRCE-DDS-Agent/build
setsid ./MicroXRCEAgent udp4 -p 8888 > "$RUN_DIR/agent.log" 2>&1 < /dev/null &
AGENT_PID=$!; PIDS+=("$AGENT_PID")
sleep 2

cd "$PX4_ROOT/build/px4_sitl_default/rootfs"
setsid gz sim --verbose=1 -r -s "$PX4_ROOT/Tools/simulation/gz/worlds/default.sdf" \
  > "$RUN_DIR/gz.log" 2>&1 < /dev/null &
GZ_PID=$!; PIDS+=("$GZ_PID")
sleep 4

for ((offset=0; offset<COUNT; offset++)); do
  i=$((START_INDEX+offset))
  work="$PX4_ROOT/build/px4_sitl_default/rootfs/$i"
  mkdir -p "$work"
  if [ ! -e "$work/etc" ]; then ln -s ../etc "$work/etc"; fi
  (
    cd "$work"
    export PX4_SIM_MODEL=gz_x500
    export PX4_SYS_AUTOSTART=4001
    export PX4_GZ_WORLD=default
    export PX4_GZ_MODEL_POSE="$((offset*4)),0,0,0,0,0"
    export PX4_UXRCE_DDS_NS="px4_$i"
    export PX4_GZ_STANDALONE=1
    export GZ_PARTITION
    export GZ_SIM_RESOURCE_PATH
    export HEADLESS=1
    setsid "$PX4_ROOT/build/px4_sitl_default/bin/px4" -d -i "$i" \
      > "$RUN_DIR/px4_${i}.log" 2>&1 < /dev/null &
    echo $! > "$RUN_DIR/px4_${i}.pid"
  )
  pid="$(cat "$RUN_DIR/px4_${i}.pid")"
  PIDS+=("$pid")
  echo "INSTANCE=$i PID=$pid NS=px4_$i SYSID=$((i+1)) POSE=$((offset*4)),0,0"
done

READY=0
for ((i=0; i<60; i++)); do
  if timeout 6 gz topic -e -t /clock -n 1 > "$RUN_DIR/gz_clock.txt" 2>&1; then
    READY=1; break
  fi
  sleep 1
done
[ "$READY" -eq 1 ] || { echo NO_GZ_CLOCK; exit 2; }
sleep 15

set +u
source /opt/ros/jazzy/setup.bash
source "$ROS_WS/install/setup.bash"
set -u
export ROS_DOMAIN_ID=0
BRIDGE_OK=1
if [ "${VERIFY_BRIDGE:-1}" = "1" ]; then
  setsid ros2 run ros_gz_bridge parameter_bridge --ros-args \
    -p config_file:="$ROS_WS/install/mango_bridge/share/mango_bridge/config/ros_gz_bridge.yaml" \
    > "$RUN_DIR/clock_bridge.log" 2>&1 < /dev/null &
  CLOCK_PID=$!; PIDS+=("$CLOCK_PID")
  for ((offset=0; offset<COUNT; offset++)); do
    i=$((START_INDEX+offset))
    setsid ros2 run mango_bridge px4_offboard_node --ros-args \
      -r "__ns:=/px4_$i" \
      --params-file "$ROS_WS/install/mango_bridge/share/mango_bridge/config/bridge.yaml" \
      -p waypoints_file:="$ROS_WS/install/mango_bridge/share/mango_bridge/waypoints/example_square_ned.json" \
      -p target_system:="$((i+1))" -p auto_start:=false -p use_sim_time:=true \
      > "$RUN_DIR/bridge_${i}.log" 2>&1 < /dev/null &
    pid=$!; PIDS+=("$pid"); echo "$pid" > "$RUN_DIR/bridge_${i}.pid"
  done
  sleep 7
fi

BRIDGE_OK="$BRIDGE_OK" GZ_PARTITION="$GZ_PARTITION" python3 - "$RUN_DIR" "$START_INDEX" "$COUNT" <<'PY'
import json, math, os, sys, time
from pathlib import Path
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from px4_msgs.msg import VehicleOdometry, VehicleStatus, VehicleGlobalPosition
from geometry_msgs.msg import PoseStamped

run = Path(sys.argv[1]); start = int(sys.argv[2]); count = int(sys.argv[3])
qos = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=10,
                 reliability=ReliabilityPolicy.BEST_EFFORT,
                 durability=DurabilityPolicy.VOLATILE)
rclpy.init(); node = Node('mango_multi_isolation_check')
data = {}
for i in range(start, start+count):
    ns = f'/px4_{i}'
    data[i] = {'positions': [], 'status': [], 'global': [], 'pose': [], 'ns': ns}
    def make_cb(instance, kind):
        def cb(msg):
            if kind == 'pose':
                p = msg.pose.position
                if all(math.isfinite(float(v)) for v in (p.x, p.y, p.z)):
                    data[instance]['pose'].append((float(p.x), float(p.y), float(p.z)))
            elif kind == 'global':
                if math.isfinite(float(msg.lat)) and math.isfinite(float(msg.lon)):
                    data[instance]['global'].append((float(msg.lat), float(msg.lon)))
                    if len(data[instance]['global']) > 10:
                        data[instance]['global'].pop(0)
            elif kind == 'odom':
                p = tuple(float(v) for v in msg.position[:3])
                if all(math.isfinite(v) for v in p):
                    data[instance]['positions'].append(p)
                    if len(data[instance]['positions']) > 30:
                        data[instance]['positions'].pop(0)
            else:
                data[instance]['status'] = [{
                    'arming_state': int(msg.arming_state),
                    'nav_state': int(msg.nav_state),
                    'system_id': int(msg.system_id),
                    'component_id': int(msg.component_id),
                    'failsafe': bool(msg.failsafe),
                    'preflight': bool(msg.pre_flight_checks_pass),
                }]
        return cb
    odom_topic = f'{ns}/fmu/out/vehicle_odometry'
    status_topic = f'{ns}/fmu/out/vehicle_status'
    global_topic = f'{ns}/fmu/out/vehicle_global_position'
    node.create_subscription(VehicleOdometry, odom_topic, make_cb(i, 'odom'), qos)
    node.create_subscription(VehicleStatus, status_topic, make_cb(i, 'status'), qos)
    node.create_subscription(VehicleGlobalPosition, global_topic, make_cb(i, 'global'), qos)
    if os.environ.get('BRIDGE_OK', '1') == '1':
        node.create_subscription(PoseStamped, f'{ns}/inspection/uav_pose',
                                 make_cb(i, 'pose'), 10)

end = time.monotonic() + 12
while time.monotonic() < end:
    rclpy.spin_once(node, timeout_sec=0.1)

bridge_ok = os.environ.get('BRIDGE_OK', '1') == '1'
report = {'evidence': 'REAL_MULTI_PX4_SITL_TOPIC_ISOLATION; NO_ARM_NO_FLIGHT',
          'gz_partition': os.environ.get('GZ_PARTITION'),
          'start_index': start, 'requested_instances': count,
          'readonly_bridge_pass': bridge_ok,
          'instances': {}, 'overall': 'PASS'}
for i, item in data.items():
    positions = item['positions']; status = item['status']
    unique_positions = []
    for p in positions:
        if not any(sum((a-b)**2 for a,b in zip(p,q)) < 1e-8 for q in unique_positions):
            unique_positions.append(p)
    result = {
        'namespace': item['ns'] or '/',
        'odom_samples': len(positions),
        'status': status[-1] if status else None,
        'position_first': positions[0] if positions else None,
        'position_last': positions[-1] if positions else None,
        'unique_position_count': len(unique_positions),
        'global_position_last': item['global'][-1] if item['global'] else None,
        'bridge_pose_samples': len(item['pose']),
        'bridge_pose_last': item['pose'][-1] if item['pose'] else None,
        'expected_sysid': i+1,
    }
    ok = (len(positions) >= 10 and status and
          status[-1]['system_id'] == i+1 and
          status[-1]['arming_state'] == 1)
    if bridge_ok:
        ok = ok and len(item['pose']) >= 5
    result['pass'] = ok
    if not ok: report['overall'] = 'FAIL'
    report['instances'][str(i)] = result
    print(f"INSTANCE {i}: samples={len(positions)} status={status[-1] if status else None} last={positions[-1] if positions else None} pass={ok}")

# 各机 local NED 原点独立，不能直接跨机相减。使用 global position 的
# 经纬度差近似验证 Gazebo 中约 4 m 的物理出生点间隔。
if count >= 2:
    ids = list(data)
    g0 = data[ids[0]]['global'][-1] if data[ids[0]]['global'] else None
    g1 = data[ids[1]]['global'][-1] if data[ids[1]]['global'] else None
    separation = None
    if g0 and g1:
        mean_lat = math.radians((g0[0] + g1[0]) / 2.0)
        dy = (g1[0] - g0[0]) * 111320.0
        dx = (g1[1] - g0[1]) * 111320.0 * math.cos(mean_lat)
        separation = math.hypot(dx, dy)
    report['pair_global_separation_m'] = separation
    report['pair_global_distinct'] = separation is not None and separation > 1.0
    if not report['pair_global_distinct']: report['overall'] = 'FAIL'
if not bridge_ok:
    report['overall'] = 'FAIL'

(run/'isolation_summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
node.destroy_node(); rclpy.shutdown()
print('MULTI_ISOLATION_' + report['overall'])
if report['overall'] != 'PASS': raise SystemExit(1)
PY

{
  ss -lunp 2>/dev/null | grep -E ':(1458[0-9]|1857[0-9]|8888)\b' || true
} > "$RUN_DIR/udp_ports.txt"
echo "RUN_DIR=$RUN_DIR"
