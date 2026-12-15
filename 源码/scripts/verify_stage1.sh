#!/usr/bin/env bash
# 阶段一验收检查（Ubuntu 24.04 / WSL2 内运行）
#
# 用法：
#   bash 源码/scripts/verify_stage1.sh
#
# 覆盖：系统版本、ROS 2 Jazzy、Gazebo Harmonic、PX4 SITL 构建、事件库 v1、
#       地形 world、Python 依赖、注入器包。缺地形/未编译注入器记为 WARN。

set -uo pipefail
# ROS setup 引用可选的未定义变量；本脚本自己的检查仍保留 nounset。

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PASS=0
FAIL=0
WARN=0

ok()   { echo "[PASS] $1"; PASS=$((PASS + 1)); }
bad()  { echo "[FAIL] $1"; FAIL=$((FAIL + 1)); }
warn() { echo "[WARN] $1"; WARN=$((WARN + 1)); }

echo "== 阶段一验收：$ROOT =="

# 1. 系统版本
. /etc/os-release
if [[ "${VERSION_ID:-}" == "24.04" ]]; then
    ok "Ubuntu ${VERSION_ID}"
else
    bad "需要 Ubuntu 24.04，当前 ${PRETTY_NAME:-unknown}"
fi

# 2. ROS 2 Jazzy
if [[ -f /opt/ros/jazzy/setup.bash ]]; then
    set +u
    # shellcheck disable=SC1091
    source /opt/ros/jazzy/setup.bash
    # 可选的 ext4 ROS 工作区；不存在时由下面的包检查记 WARN/FAIL。
    if [[ -f "${ROS_WS:-$HOME/mango_ros_ws}/install/setup.bash" ]]; then
        # shellcheck disable=SC1091
        source "${ROS_WS:-$HOME/mango_ros_ws}/install/setup.bash"
    fi
    set -u
    if ros2 pkg prefix rclpy >/dev/null 2>&1; then
        ok "ROS 2 Jazzy（rclpy 可用）"
    else
        bad "ROS 2 Jazzy 已安装但 rclpy 不可用"
    fi
else
    bad "未找到 /opt/ros/jazzy/setup.bash"
fi

# 3. Gazebo Harmonic
if command -v gz >/dev/null 2>&1; then
    version="$(gz sim --versions 2>/dev/null | head -1)"
    ok "Gazebo 可用：${version:-gz sim}"
else
    bad "未找到 gz 命令（需要 Gazebo Harmonic）"
fi

# 4. PX4 SITL
PX4_BIN="${PX4_DIR:-$HOME/PX4-Autopilot}/build/px4_sitl_default/bin/px4"
if [[ -x "$PX4_BIN" ]]; then
    px4_version="$(git -C "${PX4_DIR:-$HOME/PX4-Autopilot}" describe --tags --always 2>/dev/null || echo unknown)"
    ok "PX4 SITL 已编译：$PX4_BIN（$px4_version）"
else
    bad "未找到 PX4 SITL 可执行文件（先编译 v1.15.2）"
fi

AGENT_BIN="${UXRCE_AGENT_BIN:-$HOME/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent}"
if [[ -x "$AGENT_BIN" ]]; then
    ok "Micro-XRCE-DDS Agent 已编译：$AGENT_BIN"
else
    warn "未找到 MicroXRCEAgent：$AGENT_BIN（ROS 与 PX4 话题链路需要）"
fi

# 5. 事件库 v1
MANIFEST="$ROOT/源码/events/out/manifest_v1.json"
if [[ -f "$MANIFEST" ]]; then
    if python3 "$ROOT/源码/events/validate_events.py" "$MANIFEST" >/dev/null 2>&1; then
        ok "事件库 v1 校验通过（$MANIFEST）"
    else
        bad "事件库 v1 校验失败：运行 validate_events.py 查看详情"
    fi
else
    bad "缺少事件库 manifest：$MANIFEST"
fi

# 6. 地形 world：优先检查已生成的候选 DEM，其次旧 dem/out。
WORLD="$ROOT/源码/results/dem_candidate_26p5_101p7/mango_terrain.sdf"
[[ -f "$WORLD" ]] || WORLD="$(find "$ROOT/源码/dem/out" -name "*.sdf" -print -quit 2>/dev/null || true)"
if [[ -n "$WORLD" ]]; then
    WORLD_META="$ROOT/源码/results/dem_candidate_26p5_101p7/mango_terrain_meta.json"
    if python3 "$ROOT/源码/dem/check_scene.py" "$WORLD" >/dev/null 2>&1; then
        ok "地形 world 结构校验通过：$(basename "$WORLD")（候选 DEM 不等于真实样地）"
    else
        bad "地形 world 校验失败：$WORLD"
    fi
    if [[ -f "$WORLD_META" ]] && grep -q 'SITE_UNCONFIRMED' "$WORLD_META"; then
        ok "候选 DEM 保留 SITE_UNCONFIRMED/bounds_known=false 边界"
    fi
else
    warn "还没有地形 world（下载 DEM 后运行 build_terrain.py）"
fi

# 7. Python 依赖
missing="$(python3 - <<'PY'
import importlib.util
mods = ("numpy", "PIL", "scipy", "yaml", "psutil", "matplotlib")
print(",".join(m for m in mods if importlib.util.find_spec(m) is None))
PY
)"
if [[ -z "$missing" ]]; then
    ok "Python 依赖齐全（numpy/Pillow/scipy/yaml/psutil/matplotlib）"
else
    bad "缺少 Python 模块：$missing（python3 -m pip install -r 源码/requirements-offline.txt -r 源码/bench/requirements.txt）"
fi

if python3 -c "from osgeo import gdal" >/dev/null 2>&1; then
    ok "GDAL 可用"
else
    bad "GDAL 不可用（sudo apt install gdal-bin python3-gdal）"
fi

# 8. 中期前离线软件回归（场景/点云/感知/ROS 纯逻辑；不需要 ROS 运行时）
if python3 "$ROOT/源码/scripts/verify_offline.py" --skip-smoke >/dev/null 2>&1; then
    ok "离线软件回归通过（python3 源码/scripts/verify_offline.py 可查看详情）"
else
    bad "离线软件回归失败：运行 python3 源码/scripts/verify_offline.py 查看详情"
fi

# 9. ROS 包与实测证据
for pkg in px4_msgs mango_injector mango_bridge; do
    if command -v ros2 >/dev/null 2>&1 && ros2 pkg prefix "$pkg" >/dev/null 2>&1; then
        ok "$pkg 已在 ROS_WS 构建并 source"
    elif [[ -f "$ROOT/源码/ros2_ws/src/$pkg/package.xml" ]]; then
        warn "$pkg 尚未在当前 ROS_WS 构建/source（实际构建应在 ext4）"
    else
        bad "缺少 $pkg 包"
    fi
done

FLIGHT="$ROOT/源码/results/sitl_runs/flight_square_20261211_042211/flight_summary.json"
if [[ -s "$FLIGHT" ]] && grep -q 'PASS_SITL' "$FLIGHT"; then
    ok "单机 SITL 完整任务证据存在（仍需独立复核 ULog）"
else
    warn "尚未找到完整单机 SITL 飞行摘要"
fi

echo
echo "结果：PASS=$PASS  FAIL=$FAIL  WARN=$WARN"
if [[ "$FAIL" -gt 0 ]]; then
    echo "阶段一尚未达到验收条件。"
    exit 1
fi
echo "阶段一验收通过（WARN 项不阻塞，但需在联调前补齐）。"
