#!/usr/bin/env bash
# PX4 SITL + Gazebo Harmonic 安装（Ubuntu 24.04）
#
# 用法：
#   bash 源码/scripts/setup_px4_gz.sh
#   PX4_DIR=$HOME/px4 PX4_TAG=v1.15.2 bash 源码/scripts/setup_px4_gz.sh
#
# 说明：
# - 锁定 PX4 v1.15.x（与 Gazebo Harmonic 配套），调参期不要升级；
# - ubuntu.sh 会安装 PX4 依赖（含 Gazebo Harmonic），耗时较长；
# - 首次编译后运行 make px4_sitl gz_x500 启动仿真（会阻塞，Ctrl+C 退出）。

set -euo pipefail

PX4_DIR="${PX4_DIR:-$HOME/PX4-Autopilot}"
PX4_TAG="${PX4_TAG:-v1.15.2}"
PX4_REPO="${PX4_REPO:-https://github.com/PX4/PX4-Autopilot.git}"

if [[ ! -d "$PX4_DIR/.git" ]]; then
    echo "== 克隆 PX4 $PX4_TAG 到 $PX4_DIR =="
    git clone "$PX4_REPO" --recursive -b "$PX4_TAG" "$PX4_DIR"
else
    echo "== 更新已有仓库到 $PX4_TAG =="
    git -C "$PX4_DIR" fetch --tags
    git -C "$PX4_DIR" checkout "$PX4_TAG"
    git -C "$PX4_DIR" submodule update --init --recursive
fi

echo "== 安装 PX4 依赖（含 Gazebo Harmonic）=="
bash "$PX4_DIR/Tools/setup/ubuntu.sh"

echo "== 启用 ROS 落地确认话题（v1.15.2 默认表缺少该项）=="
# 只在已有 vehicle_local_position 后插入 vehicle_land_detected；幂等且不改版本。
python3 - "$PX4_DIR/src/modules/uxrce_dds_client/dds_topics.yaml" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
land = """  - topic: /fmu/out/vehicle_land_detected
    type: px4_msgs::msg::VehicleLandDetected
"""
if "/fmu/out/vehicle_land_detected" not in text:
    anchor = """  - topic: /fmu/out/vehicle_odometry
    type: px4_msgs::msg::VehicleOdometry
"""
    if anchor not in text:
        raise SystemExit("未找到 vehicle_odometry 锚点，拒绝自动修改 dds_topics.yaml")
    text = text.replace(anchor, land + "\n" + anchor, 1)
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"已加入 vehicle_land_detected：{path}")
else:
    print(f"vehicle_land_detected 已存在：{path}")
PY

echo "== 编译 SITL =="
make -C "$PX4_DIR" px4_sitl

cat <<EOF

安装完成：$PX4_DIR

启动仿真（前台，Ctrl+C 退出）：
  cd "$PX4_DIR"
  make px4_sitl gz_x500

无界面基线（省 GPU）：
  HEADLESS=1 make px4_sitl gz_x500

自定义果园 world：推荐使用 scripts/run_sitl_bench_tier.sh 的 standalone 方式；
  若用 PX4_GZ_WORLD，需把 world 放到 PX4 的 worlds 目录，不能只给任意绝对 basename。
  本脚本已启用 /fmu/out/vehicle_land_detected；更新或重克隆 PX4 后需保留该修补。
EOF
