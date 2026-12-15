#!/usr/bin/env bash
# ROS 2 Jazzy + Gazebo Harmonic + GDAL 安装（Ubuntu 24.04 / WSL2）
#
# 用法：
#   bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/install_ros2_jazzy.sh
#
# 说明：
# - 需要普通用户（脚本内部用 sudo），不要用 root 直接运行；
# - 版本矩阵锁定：Ubuntu 24.04 + ROS 2 Jazzy + Gazebo Harmonic（gz-sim 8）；
# - 国内网络若访问 packages.ros.org 或 GitHub 慢，请先配置代理再运行。

set -euo pipefail

if [[ "$(id -u)" -eq 0 ]]; then
    echo "不要用 root 运行本脚本，请用普通用户（脚本内部使用 sudo）。"
    exit 1
fi

. /etc/os-release
if [[ "${VERSION_ID:-}" != "24.04" ]]; then
    echo "当前系统为 ${PRETTY_NAME:-unknown}，本脚本仅支持 Ubuntu 24.04。"
    exit 1
fi

echo "== 1/5 安装基础依赖 =="
sudo apt update
sudo apt install -y locales curl gnupg lsb-release software-properties-common

echo "== 2/5 设置 UTF-8 locale =="
sudo locale-gen en_US.UTF-8
sudo update-locale LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8
export LANG=en_US.UTF-8

echo "== 3/5 添加 ROS 2 apt 源 =="
sudo add-apt-repository -y universe
sudo install -m 0755 -d /usr/share/keyrings
curl -sSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
    | sudo tee /usr/share/keyrings/ros-archive-keyring.gpg >/dev/null
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu ${UBUNTU_CODENAME:-noble} main" \
    | sudo tee /etc/apt/sources.list.d/ros2.list >/dev/null

echo "== 4/5 安装 ROS 2 Jazzy / ros_gz / 工具链 =="
sudo apt update
sudo apt install -y \
    ros-jazzy-desktop \
    ros-dev-tools \
    ros-jazzy-ros-gz \
    python3-colcon-common-extensions \
    python3-rosdep \
    python3-gdal gdal-bin \
    python3-numpy python3-scipy python3-pil python3-yaml \
    python3-psutil python3-matplotlib \
    sqlite3

if [[ ! -f /etc/ros/rosdep/sources.list.d/20-default.list ]]; then
    sudo rosdep init
fi
rosdep update

echo "== 5/5 写入环境变量并自检 =="
if ! grep -q "source /opt/ros/jazzy/setup.bash" "$HOME/.bashrc"; then
    echo "source /opt/ros/jazzy/setup.bash" >>"$HOME/.bashrc"
fi

# shellcheck disable=SC1091
source /opt/ros/jazzy/setup.bash
ros2 pkg prefix rclpy >/dev/null
echo "ROS 2 Jazzy：$(ros2 pkg prefix rclpy)"
gz sim --versions | head -2

cat <<'EOF'

安装完成。
下一步：
  1. 重新打开终端，或执行：source /opt/ros/jazzy/setup.bash
  2. 安装 PX4 SITL：bash 源码/scripts/setup_px4_gz.sh
  3. 验收：bash 源码/scripts/verify_stage1.sh
EOF
