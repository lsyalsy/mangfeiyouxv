#!/usr/bin/env bash
# 多机 PX4 SITL + uXRCE-DDS Agent + mango_bridge tmux 会话模板。
#
# 状态：双机/三机只读隔离已于 2026-12-11 实测；多机起飞、坐标配准、
# 编队/协同与集群安全仍未验证。只需要自动隔离检查时优先使用：
#   bash 源码/scripts/run_multi_sitl_check.sh 3 0
#
# 用法（在 Ubuntu 内，路径按实际修改）：
#   PX4_DIR=$HOME/PX4-Autopilot \
#   ROS_WS=$HOME/mango_ros_ws \
#   WAYPOINTS_FILE=$PWD/waypoints/example_square_ned.json \
#   bash start_multi_sitl.sh
#
# 可选：
#   VEHICLE_COUNT=3 START_INDEX=0 SESSION_NAME=mango_multi
#   ENABLE_MISSION=false HEADLESS=1 ROS_DOMAIN_ID=0
#   PX4_SIM_MODEL=gz_x500 PX4_SYS_AUTOSTART=4001
#
# 安全默认：ENABLE_MISSION=false，只启动监听/位姿桥接，不请求 Offboard/Arm。
# 首次先 VEHICLE_COUNT=1、ENABLE_MISSION=false，确认话题、QoS、坐标和端口；
# 再单机 ENABLE_MISSION=true 空载验证；最后才增加多机。示例模型间距只适合
# 平坦测试场景，不适合直接用于带高程/果树的地块。
#
# 端口/命名空间（PX4 v1.15 posix 启动脚本）：
#   instance i: px4 -i i；MAV_SYS_ID=i+1；UXRCE_DDS_KEY=i+1。
#   MAVLink offboard: PX4 local UDP 14580+i, remote 14540+i。
#   GCS: PX4 local UDP 18570+i（QGC 连接方式还取决于网络/广播）。
#   uXRCE-DDS: 所有客户端可连接同一个 Agent UDP 8888；无需为每架飞机
#   另开 Agent，除非显式设置 PX4_UXRCE_DDS_PORT。
#   PX4_UXRCE_DDS_NS=px4_i 与 ROS_NAMESPACE=/px4_i 必须一致。0 号实例在
#   PX4 中默认无命名空间，因此这里对每个实例都显式设置 PX4_UXRCE_DDS_NS。
#   launch 同时传绝对 namespace:=/px4_i；绝对命名空间不会再叠加外层命名空间，
#   因而不会形成 /px4_i/px4_i。ROS_NAMESPACE 保留相同值，便于其他 ROS 工具。
#
# 工作目录：不要随意加 -w 覆盖 PX4 的默认实例隔离。v1.15 默认使用
#   build/px4_sitl_default/rootfs/<i>，避免 parameters.bson/日志互相覆盖；
#   若自定义 -w，必须为每架飞机提供独立目录并先验证启动资源链接。

set -euo pipefail

if [[ "${1:-}" == "--checklist" ]]; then
    cat <<'EOF'
后续飞行联调清单（已完成项保留证据，未完成项不得声称通过）：
[x] Ubuntu 24.04 + ROS 2 Jazzy + Gazebo Harmonic + PX4/px4_msgs v1.15.2（本机）。
[x] colcon build；单机 time/pose 注入、odom→ENU 与 /clock 已实测。
[x] MicroXRCEAgent 与 /px4_i/fmu/out/vehicle_odometry；三机只读隔离已实测。
[x] VehicleOdometry.pose_frame=1(NED)、位置持续更新、sysid 与命名空间对应（隔离检查）。
[x] 已知向量 NED→ENU 回归；/clock 与 use_sim_time 已用于单机飞行。
[ ] 确认事件库 x/y/z 与 UTM/ENU/起飞点及新 DEM 的配准；未配准前禁止位置触发。
[x] 单机 auto_start=false 监听；完整任务前仍需在新场景重新做预检。
[x] 单机空载 SITL 四航点、悬停、主动 RTL、落地/disarm；不代表果园航线。
[x] 空中控制器重启直接 RTL 已测；定位丢失等其他失效分支仍按任务范围补验。
[x] 多机 -i、MAV_SYS_ID、UXRCE_DDS_KEY、命名空间和 MAVLink 端口隔离已核对。
[ ] 多机起飞、同时任务、相互间距与冲突消解；本脚本不提供避障/协同。
[ ] HITL/真机前重新评估遥控器、数据链、空域、桨叶安全、RTL 高度与降落区域。
[ ] 每一步保存命令、PX4/ROS 日志、bag 和失败项；实际结果才能扩展对应 PASS 范围。
EOF
    exit 0
fi

VEHICLE_COUNT="${VEHICLE_COUNT:-3}"
START_INDEX="${START_INDEX:-0}"
SESSION_NAME="${SESSION_NAME:-mango_multi}"
PX4_DIR="${PX4_DIR:-$HOME/PX4-Autopilot}"
PX4_BIN="${PX4_BIN:-$PX4_DIR/build/px4_sitl_default/bin/px4}"
ROS_WS="${ROS_WS:-$HOME/mango_ros_ws}"
ROS_SETUP="${ROS_SETUP:-/opt/ros/jazzy/setup.bash}"
AGENT_PORT="${AGENT_PORT:-8888}"
ENABLE_MISSION="${ENABLE_MISSION:-false}"
HEADLESS="${HEADLESS:-1}"
ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
PX4_SIM_MODEL="${PX4_SIM_MODEL:-gz_x500}"
PX4_SYS_AUTOSTART="${PX4_SYS_AUTOSTART:-4001}"
WAYPOINTS_FILE="${WAYPOINTS_FILE:-$ROS_WS/src/mango_bridge/waypoints/example_square_ned.json}"
PARAMS_FILE="${PARAMS_FILE:-$ROS_WS/src/mango_bridge/config/bridge.yaml}"

if ! [[ "$VEHICLE_COUNT" =~ ^[1-9][0-9]*$ ]]; then
    echo "VEHICLE_COUNT 必须是正整数" >&2
    exit 2
fi
if ! [[ "$START_INDEX" =~ ^[0-9]+$ ]]; then
    echo "START_INDEX 必须是非负整数" >&2
    exit 2
fi
if [[ "$ENABLE_MISSION" != "true" && "$ENABLE_MISSION" != "false" ]]; then
    echo "ENABLE_MISSION 只能是 true/false" >&2
    exit 2
fi
for path in "$PX4_BIN" "$ROS_SETUP" "$ROS_WS/install/setup.bash" "$WAYPOINTS_FILE" "$PARAMS_FILE"; do
    if [[ ! -e "$path" ]]; then
        echo "缺少路径：$path" >&2
        echo "先完成构建，或通过环境变量覆盖路径；本脚本不会自动安装/编译。" >&2
        exit 1
    fi
done
if ! command -v tmux >/dev/null 2>&1; then
    echo "需要 tmux：sudo apt install tmux" >&2
    exit 1
fi
AGENT_BIN="${AGENT_BIN:-$HOME/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent}"
if [[ ! -x "$AGENT_BIN" ]]; then
    AGENT_BIN="$(command -v MicroXRCEAgent || true)"
fi
if [[ -z "$AGENT_BIN" || ! -x "$AGENT_BIN" ]]; then
    echo "未找到 MicroXRCEAgent；设置 AGENT_BIN 或先构建 uXRCE-DDS Agent。" >&2
    exit 1
fi
if tmux has-session -t "$SESSION_NAME" 2>/dev/null; then
    echo "tmux 会话已存在：$SESSION_NAME；请先检查，勿重复启动。" >&2
    exit 1
fi

echo "创建 $VEHICLE_COUNT 架 SITL 会话，ENABLE_MISSION=$ENABLE_MISSION；多机飞行/协同未验证"
echo "会话：tmux attach -t $SESSION_NAME；停止：tmux kill-session -t $SESSION_NAME"

tmux new-session -d -s "$SESSION_NAME" -n agent
AGENT_CMD="exec $(printf '%q' "$AGENT_BIN") udp4 -p $AGENT_PORT"
tmux send-keys -t "$SESSION_NAME:agent" "$AGENT_CMD" C-m

for ((offset = 0; offset < VEHICLE_COUNT; offset++)); do
    i=$((START_INDEX + offset))
    ns="px4_$i"
    sysid=$((i + 1))

    # 仅平坦测试场景的间隔；自定义地形/果园必须显式修改初始位姿与安全高度。
    pose="0,$((offset * 3)),0"
    px4_cmd="cd $(printf '%q' "$PX4_DIR") && \
export PX4_SYS_AUTOSTART=$(printf '%q' "$PX4_SYS_AUTOSTART") \
PX4_SIM_MODEL=$(printf '%q' "$PX4_SIM_MODEL") \
PX4_UXRCE_DDS_NS=$(printf '%q' "$ns") \
ROS_DOMAIN_ID=$(printf '%q' "$ROS_DOMAIN_ID") \
HEADLESS=$(printf '%q' "$HEADLESS") \
PX4_GZ_MODEL_POSE=$(printf '%q' "$pose") && \
exec $(printf '%q' "$PX4_BIN") -d -i $i"
    printf -v quoted_px4 '%q' "$px4_cmd"
    tmux new-window -t "$SESSION_NAME" -n "px4-$i" "bash -lc $quoted_px4"

    # ROS_NAMESPACE 与 launch 绝对 namespace 保持一致；绝对命名空间不叠加。
    ros_cmd="source $(printf '%q' "$ROS_SETUP") && \
source $(printf '%q' "$ROS_WS/install/setup.bash") && \
export ROS_NAMESPACE=$(printf '%q' "/$ns") \
ROS_DOMAIN_ID=$(printf '%q' "$ROS_DOMAIN_ID") && \
exec ros2 launch mango_bridge bridge.launch.py \
  namespace:=$(printf '%q' "/$ns") \
  target_system:=$sysid \
  waypoints_file:=$(printf '%q' "$WAYPOINTS_FILE") \
  params_file:=$(printf '%q' "$PARAMS_FILE") \
  enable_mission:=$(printf '%q' "$ENABLE_MISSION") \
  use_sim_time:=true start_odom_bridge:=false"
    printf -v quoted_ros '%q' "$ros_cmd"
    tmux new-window -t "$SESSION_NAME" -n "ros-$i" "bash -lc $quoted_ros"

    echo "实例 i=$i namespace=/$ns MAV_SYS_ID=$sysid offboard_local=14580+$i offboard_remote=14540+$i"
done

tmux select-window -t "$SESSION_NAME:agent"
echo "会话已创建，但没有任何飞行结果被验证。先运行：bash $0 --checklist"
