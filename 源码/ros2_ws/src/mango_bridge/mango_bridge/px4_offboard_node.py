#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PX4 位置 Offboard 航点节点（ROS 2 Jazzy / px4_msgs，Python）。

验证状态：单机 PX4 v1.15.2 SITL + ROS 2 Jazzy 已完成四航点、主动 RTL 与
空中控制器重启保护；多机、HITL、真机、果园/真实地块航线仍未验证。

安全用法：
1. 先启动 PX4、uXRCE-DDS Agent 和匹配 PX4 分支的 px4_msgs；
2. 默认 ``auto_start=false``，节点只监听，不请求 Offboard、不解锁；
3. 确认本地 NED 位姿有效、home/地理围栏/航点和遥控器接管方式无误后，
   再显式设置 ``auto_start=true``；
4. 任何定位失效、航点超时、Offboard 丢失或围栏越界都会请求 PX4 RTL。
   RTL 不是万能保护，仍需配置 PX4 自身 failsafe 和人工接管。

话题默认使用相对名称（不含前导 ``/``），由节点 namespace 或 ROS_NAMESPACE
拼接，例如 ``__ns:=/px4_1`` -> ``/px4_1/fmu/out/vehicle_odometry``。
``target_system`` 必须与 PX4 ``MAV_SYS_ID`` 一致；多机脚本按 i+1 设置。
"""

from __future__ import annotations

import math
import time
from typing import Optional

# rclpy 与 ROS 消息只允许在运行时导入；纯逻辑测试不导入本模块。
import rclpy
from rclpy.clock import Clock
from rclpy.clock_type import ClockType
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from geometry_msgs.msg import PoseStamped
from px4_msgs.msg import (
    OffboardControlMode,
    TrajectorySetpoint,
    VehicleCommand,
    VehicleLandDetected,
    VehicleOdometry,
    VehicleStatus,
)

from .coords import ned_to_enu, ned_frd_quat_to_enu_flu
from .mission_logic import (
    VEHICLE_CMD_COMPONENT_ARM_DISARM,
    VEHICLE_CMD_DO_SET_MODE,
    VEHICLE_CMD_NAV_RETURN_TO_LAUNCH,
    MissionConfig,
    MissionController,
    MissionState,
    load_waypoints,
)


def px4_sensor_qos(depth: int = 5) -> QoSProfile:
    """订阅 PX4 发布话题：best-effort + volatile（sensor data）。"""
    return QoSProfile(
        history=HistoryPolicy.KEEP_LAST,
        depth=depth,
        reliability=ReliabilityPolicy.BEST_EFFORT,
        durability=DurabilityPolicy.VOLATILE,
    )


def px4_command_qos(depth: int = 10) -> QoSProfile:
    """向 PX4 发布命令/设定点：可靠 + volatile，兼容 PX4 订阅端。"""
    return QoSProfile(
        history=HistoryPolicy.KEEP_LAST,
        depth=depth,
        reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.VOLATILE,
    )


def _stamp_ms(node: Node) -> int:
    return int(node.get_clock().now().nanoseconds // 1000)


class Px4OffboardNode(Node):
    def __init__(self) -> None:
        super().__init__("px4_offboard")

        # 命名空间与话题：相对名称由 ROS namespace 解析。
        self.declare_parameter("odom_topic", "fmu/out/vehicle_odometry")
        self.declare_parameter("status_topic", "fmu/out/vehicle_status")
        self.declare_parameter("offboard_mode_topic", "fmu/in/offboard_control_mode")
        self.declare_parameter("setpoint_topic", "fmu/in/trajectory_setpoint")
        self.declare_parameter("command_topic", "fmu/in/vehicle_command")
        self.declare_parameter("pose_topic", "inspection/uav_pose")
        self.declare_parameter("waypoints_file", "")
        self.declare_parameter("auto_start", False)
        self.declare_parameter("publish_pose", True)
        self.declare_parameter("target_system", 1)
        self.declare_parameter("target_component", 1)
        self.declare_parameter("source_system", 1)
        self.declare_parameter("source_component", 1)
        self.declare_parameter("setpoint_rate_hz", 10.0)
        self.declare_parameter("pose_frame_id", "map")

        mission_names = (
            "arrival_radius_m", "arrival_z_tolerance_m", "default_hold_s",
            "waypoint_timeout_s", "takeoff_altitude_m", "takeoff_timeout_s",
            "command_retry_s", "startup_timeout_s", "stream_before_offboard_s",
            "offboard_to_arm_delay_s", "require_offboard_confirmation_for_arm",
            "offboard_loss_grace_s", "odom_timeout_s", "geofence_radius_m",
            "max_altitude_m", "rtl_after_mission",
        )
        for name in mission_names:
            default = getattr(MissionConfig(), name)
            self.declare_parameter(name, default)

        self.odom_topic = self._str_param("odom_topic")
        self.status_topic = self._str_param("status_topic")
        self.offboard_mode_topic = self._str_param("offboard_mode_topic")
        self.setpoint_topic = self._str_param("setpoint_topic")
        self.command_topic = self._str_param("command_topic")
        self.pose_topic = self._str_param("pose_topic")
        self.target_system = int(self.get_parameter("target_system").value)
        self.target_component = int(self.get_parameter("target_component").value)
        self.source_system = int(self.get_parameter("source_system").value)
        self.source_component = int(self.get_parameter("source_component").value)
        self.auto_start = self._bool_param("auto_start")
        self.publish_pose = self._bool_param("publish_pose")
        self.pose_frame_id = self._str_param("pose_frame_id")

        rate = float(self.get_parameter("setpoint_rate_hz").value)
        if not math.isfinite(rate) or rate < 2.0:
            raise RuntimeError("setpoint_rate_hz 必须 >= 2 Hz；建议 10 Hz（PX4 要求持续 >2 Hz）")

        values = {name: self.get_parameter(name).value for name in mission_names}
        self.config = MissionConfig.from_mapping(values)
        waypoints_file = self._str_param("waypoints_file")
        if not waypoints_file:
            raise RuntimeError(
                "waypoints_file 不能为空；请传入本地 NED 航点 JSON。"
                "仅监听也需要合法文件，便于在起飞前发现配置错误"
            )
        self.waypoints = load_waypoints(
            waypoints_file, default_hold_s=self.config.default_hold_s
        )
        self.controller = MissionController(self.waypoints, self.config)

        self._last_odom_monotonic: Optional[float] = None
        self._last_position = None
        self._armed: Optional[bool] = None
        self._nav_state: Optional[int] = None
        self._failsafe = False
        self._landed: Optional[bool] = None
        self._last_logged_state: Optional[MissionState] = None
        self._last_log_message = ""
        self._rtl_warning_logged = False

        sensor_qos = px4_sensor_qos()
        command_qos = px4_command_qos()
        self.create_subscription(
            VehicleOdometry, self.odom_topic, self._on_odometry, sensor_qos
        )
        self.create_subscription(
            VehicleStatus, self.status_topic, self._on_status, sensor_qos
        )
        self.declare_parameter(
            "land_detected_topic", "fmu/out/vehicle_land_detected"
        )
        land_detected_topic = self._str_param("land_detected_topic")
        self.create_subscription(
            VehicleLandDetected, land_detected_topic,
            self._on_land_detected, sensor_qos
        )
        self.offboard_mode_pub = self.create_publisher(
            OffboardControlMode, self.offboard_mode_topic, command_qos
        )
        self.setpoint_pub = self.create_publisher(
            TrajectorySetpoint, self.setpoint_topic, command_qos
        )
        self.command_pub = self.create_publisher(
            VehicleCommand, self.command_topic, command_qos
        )
        self.pose_pub = (
            self.create_publisher(PoseStamped, self.pose_topic, 10)
            if self.publish_pose else None
        )

        period = 1.0 / rate
        # Jazzy 没有 create_wall_timer；显式 STEADY_TIME 时钟等价实现，
        # 不随 /clock 暂停/回退，保证定位超时检测与 RTL 重试仍运行。
        self.wall_clock = Clock(clock_type=ClockType.STEADY_TIME)
        self.timer = self.create_timer(
            period, self._tick, clock=self.wall_clock
        )
        self.get_logger().info(
            "单机 SITL 已验证；多机/HITL/真机/果园航线未验证，"
            "首次在新场景使用仍须先空载监听并准备人工接管。"
        )
        self.get_logger().info(
            f"namespace={self.get_namespace()} target_system={self.target_system} "
            f"航点={len(self.waypoints)} auto_start={self.auto_start}；"
            f"odom={self.odom_topic} setpoint={self.setpoint_topic}"
        )
        if not self.auto_start:
            self.get_logger().warning(
                "auto_start=false：当前只监听和发布 ENU 位姿，不请求 Offboard、不解锁。"
                "确认 SITL 后显式传 auto_start:=true。"
            )

    def _str_param(self, name: str) -> str:
        parameter = self.get_parameter(name)
        value = (
            parameter.value if isinstance(parameter.value, str)
            else parameter.get_parameter_value().string_value
        )
        if not value:
            raise RuntimeError(f"参数 {name} 不能为空")
        return value

    def _bool_param(self, name: str) -> bool:
        value = self.get_parameter(name).value
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in ("true", "1"):
                return True
            if normalized in ("false", "0"):
                return False
        raise RuntimeError(f"参数 {name} 必须是 bool，实际 {value!r}")

    @staticmethod
    def _now_monotonic() -> float:
        # 安全超时必须不受 /clock 暂停、回退或仿真倍速影响；使用本机单调时钟。
        # 不用 PX4 timestamp，避免跨启动时间基准和时间同步偏差。
        return time.monotonic()

    def _on_odometry(self, msg: VehicleOdometry) -> None:
        position = tuple(float(v) for v in msg.position[:3])
        if len(position) != 3 or not all(math.isfinite(v) for v in position):
            self._last_position = None
            self._last_odom_monotonic = self._now_monotonic()
            self.get_logger().error("VehicleOdometry.position 含 NaN/Inf，按无效定位处理")
            return
        # pose_frame=UNKNOWN 不能假定为 NED。v1.15: POSE_FRAME_NED=1。
        if int(msg.pose_frame) != VehicleOdometry.POSE_FRAME_NED:
            self._last_position = None
            self._last_odom_monotonic = self._now_monotonic()
            self.get_logger().error(
                f"拒绝非 NED 里程计 pose_frame={msg.pose_frame}；"
                "请检查 PX4 版本/消息定义，不能静默按 NED 解析"
            )
            return
        self._last_position = position
        self._last_odom_monotonic = self._now_monotonic()
        try:
            q = tuple(float(v) for v in msg.q[:4])
            if len(q) == 4 and all(math.isfinite(v) for v in q):
                self._last_attitude_q_wxyz = q
        except (TypeError, ValueError):
            pass
        self._odom_seq = int(getattr(self, "_odom_seq", 0)) + 1
        self._publish_ros_pose(msg, position)

    def _publish_ros_pose(self, msg: VehicleOdometry, position) -> None:
        if self.pose_pub is None:
            return
        pose = PoseStamped()
        # 优先使用 PX4 采样时间对应的 ROS 收到时刻；msg.timestamp 是 PX4
        # 启动微秒，不能直接当作 ROS epoch。这里使用 ROS 当前时钟。
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.header.frame_id = self.pose_frame_id
        x, y, z = ned_to_enu(*position)
        pose.pose.position.x = x
        pose.pose.position.y = y
        pose.pose.position.z = z
        try:
            qx = tuple(float(v) for v in msg.q[:4])
            # PX4 q 顺序为 w,x,y,z；首分量 NaN 表示无效姿态。
            if all(math.isfinite(v) for v in qx):
                qw, qx_, qy, qz = ned_frd_quat_to_enu_flu(qx)
                pose.pose.orientation.w = qw
                pose.pose.orientation.x = qx_
                pose.pose.orientation.y = qy
                pose.pose.orientation.z = qz
            else:
                pose.pose.orientation.w = 1.0
        except (ValueError, TypeError):
            pose.pose.orientation.w = 1.0
            self.get_logger().warning("里程计姿态四元数无效，PoseStamped 暂用单位四元数",
                                      throttle_duration_sec=5.0)
        self.pose_pub.publish(pose)

    def _on_status(self, msg: VehicleStatus) -> None:
        self._armed = int(msg.arming_state) == VehicleStatus.ARMING_STATE_ARMED
        self._nav_state = int(msg.nav_state)
        self._failsafe = bool(msg.failsafe)

    def _on_land_detected(self, msg: VehicleLandDetected) -> None:
        self._landed = bool(msg.landed)

    def _odom_fresh(self, now: float) -> bool:
        if self._last_odom_monotonic is None or self._last_position is None:
            return False
        return now - self._last_odom_monotonic <= self.config.odom_timeout_s

    def _tick(self) -> None:
        now = self._now_monotonic()
        odom_valid = self._odom_fresh(now)

        if not self.auto_start:
            return

        try:
            step = self.controller.tick(
                now,
                self._last_position,
                odom_valid=odom_valid,
                armed=self._armed,
                nav_state=self._nav_state,
                failsafe=self._failsafe,
                landed=self._landed,
            )
        except Exception as exc:
            # 编程/数值错误不能继续发布旧航点；请求一次 RTL 后停在 FAILED。
            self.get_logger().error(f"状态机异常，停止位置设定点并请求 RTL：{exc}")
            self._publish_rtl()
            self.auto_start = False
            return

        if step.changed or step.state != self._last_logged_state:
            self.get_logger().info(
                f"任务状态 {step.previous_state.value} -> {step.state.value}"
                + (f" [{step.event}]" if step.event else "")
            )
            self._last_logged_state = step.state
        if step.message and step.message != self._last_log_message:
            # Jazzy 以调用位置识别日志上下文；同一调用点不能在 info/error
            # 之间切换 severity，否则会抛 ValueError。严重消息单独走 error。
            if step.state in (MissionState.RTL, MissionState.FAILED):
                self.get_logger().error(step.message)
            else:
                self.get_logger().info(step.message)
            self._last_log_message = step.message

        if step.wants_position_stream and step.setpoint is not None:
            self._publish_offboard_mode()
            self._publish_setpoint(step.setpoint)

        if step.action == "request_offboard":
            self._request_offboard()
        elif step.action == "arm":
            self._arm()
        elif step.action == "rtl":
            self._publish_rtl()

    def _publish_offboard_mode(self) -> None:
        msg = OffboardControlMode()
        msg.timestamp = _stamp_ms(self)
        msg.position = True
        msg.velocity = False
        msg.acceleration = False
        msg.attitude = False
        msg.body_rate = False
        # 以下字段在不同 v1.15.x px4_msgs 中可能存在差异；若构建报无属性，
        # 需按匹配分支消息定义修正，不能删除 position=true 安全前提。
        for name in ("thrust_and_torque", "direct_actuator"):
            if hasattr(msg, name):
                setattr(msg, name, False)
        self.offboard_mode_pub.publish(msg)

    def _publish_setpoint(self, target) -> None:
        msg = TrajectorySetpoint()
        msg.timestamp = _stamp_ms(self)
        msg.position = [float(target.x), float(target.y), float(target.z)]
        # NaN 表示不控制这些维度；不能填 0，否则会强制速度/加速度为零。
        msg.velocity = [math.nan, math.nan, math.nan]
        msg.acceleration = [math.nan, math.nan, math.nan]
        if hasattr(msg, "jerk"):
            msg.jerk = [math.nan, math.nan, math.nan]
        msg.yaw = float(target.yaw)
        msg.yawspeed = math.nan
        self.setpoint_pub.publish(msg)

    def _vehicle_command(self, command: int, *, param1: float = 0.0,
                         param2: float = 0.0) -> None:
        msg = VehicleCommand()
        msg.timestamp = _stamp_ms(self)
        msg.command = int(command)
        msg.param1 = float(param1)
        msg.param2 = float(param2)
        msg.target_system = self.target_system
        msg.target_component = self.target_component
        msg.source_system = self.source_system
        msg.source_component = self.source_component
        msg.from_external = True
        self.command_pub.publish(msg)

    def _request_offboard(self) -> None:
        # MAV_CMD_DO_SET_MODE: param1=1 (PX4 custom), param2=6 (OFFBOARD)。
        self._vehicle_command(
            VEHICLE_CMD_DO_SET_MODE,
            param1=1.0,
            param2=float(6),
        )
        self.get_logger().warning("已请求 OFFBOARD；模式是否接受仍需看 VehicleStatus/CommandAck")

    def _arm(self) -> None:
        self._vehicle_command(
            VEHICLE_CMD_COMPONENT_ARM_DISARM,
            param1=1.0,
        )
        self.get_logger().warning(
            "已请求 ARM。若 SITL 中无法先进入 Offboard，"
            "检查 require_offboard_confirmation_for_arm 与 PX4 预检"
        )

    def _publish_rtl(self) -> None:
        self._vehicle_command(VEHICLE_CMD_NAV_RETURN_TO_LAUNCH)
        if not self._rtl_warning_logged:
            self.get_logger().error(
                "已请求 PX4 RTL，停止航点位置流；请监视 VehicleStatus，"
                "必要时立即用遥控器/QGC 接管。HITL/真机尚未验证。"
            )
            self._rtl_warning_logged = True


def main(args=None) -> int:
    rclpy.init(args=args)
    node: Optional[Px4OffboardNode] = None
    try:
        node = Px4OffboardNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        if node is not None:
            node.get_logger().error(f"节点运行失败：{exc}")
        else:
            print(f"[px4_offboard] 启动失败：{exc}")
        return 1
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
