#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立的 PX4 VehicleOdometry -> ROS PoseStamped 桥接节点。

独立节点的构建环境已就绪；主任务节点的 odometry→ENU 链路已在 Jazzy + px4_msgs 实测。

与 px4_offboard_node 使用同一套 coords 纯函数，但不加载航点、不发布
OffboardControlMode/TrajectorySetpoint/VehicleCommand，适合只给事件注入器
提供位姿的场景。默认输出相对话题 ``inspection/uav_pose``，在命名空间
``/px4_1`` 下实际为 ``/px4_1/inspection/uav_pose``；若注入器在另一命名空间，
应显式配置其 ``pose_topic`` 为对应绝对话题。

注意：输出为 ENU 局部坐标，不包含 UTM/地块原点变换。事件库 x/y 当前是
以地块左下角为原点的局部坐标，联调前必须确认轴向、起飞点偏移和高程基准，
不能直接假定两者已经重合。
"""

from __future__ import annotations

import math
from typing import Optional

import rclpy
from geometry_msgs.msg import PoseStamped
from px4_msgs.msg import VehicleOdometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

from .coords import ned_to_enu, ned_frd_quat_to_enu_flu


class OdomBridgeNode(Node):
    def __init__(self) -> None:
        super().__init__("odom_bridge")
        self.declare_parameter("odom_topic", "fmu/out/vehicle_odometry")
        self.declare_parameter("pose_topic", "inspection/uav_pose")
        self.declare_parameter("frame_id", "map")
        self.declare_parameter("strict_ned", True)

        self.odom_topic = self.get_parameter("odom_topic").value
        self.pose_topic = self.get_parameter("pose_topic").value
        self.frame_id = self.get_parameter("frame_id").value
        strict_ned = self.get_parameter("strict_ned").value
        if isinstance(strict_ned, bool):
            self.strict_ned = strict_ned
        elif isinstance(strict_ned, str) and strict_ned.strip().lower() in (
            "true", "1", "false", "0"
        ):
            self.strict_ned = strict_ned.strip().lower() in ("true", "1")
        else:
            raise RuntimeError(f"strict_ned 必须是 bool，实际 {strict_ned!r}")
        if not isinstance(self.odom_topic, str) or not self.odom_topic:
            raise RuntimeError("odom_topic 不能为空")
        if not isinstance(self.pose_topic, str) or not self.pose_topic:
            raise RuntimeError("pose_topic 不能为空")
        if not isinstance(self.frame_id, str) or not self.frame_id:
            raise RuntimeError("frame_id 不能为空")

        qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
        self.publisher = self.create_publisher(PoseStamped, self.pose_topic, 10)
        self.subscription = self.create_subscription(
            VehicleOdometry, self.odom_topic, self._on_odom, qos
        )
        self.get_logger().info(
            "NED/FRD -> ENU/FLU 已通过已知向量离线测试；"
            "主任务节点已在 SITL 验证，独立节点使用前仍需核对话题与时间戳。"
        )
        self.get_logger().info(
            f"订阅 {self.odom_topic}，发布 {self.pose_topic}，frame_id={self.frame_id}；"
            "未做 UTM/地块原点配准"
        )

    def _on_odom(self, msg: VehicleOdometry) -> None:
        if self.strict_ned and int(msg.pose_frame) != VehicleOdometry.POSE_FRAME_NED:
            self.get_logger().error(
                f"pose_frame={msg.pose_frame} 不是 NED，丢弃；禁止静默按 NED 处理",
                throttle_duration_sec=5.0,
            )
            return
        position = tuple(float(v) for v in msg.position[:3])
        if not all(math.isfinite(v) for v in position):
            self.get_logger().error(
                "odometry.position 含 NaN/Inf，丢弃该帧",
                throttle_duration_sec=5.0,
            )
            return

        pose = PoseStamped()
        # PX4 timestamp 是飞控启动后的微秒数，不是 Unix epoch；ROS 侧使用
        # 当前 ROS 时钟。若启用 use_sim_time，应确保 /clock 已正常桥接。
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.header.frame_id = self.frame_id
        pose.pose.position.x, pose.pose.position.y, pose.pose.position.z = ned_to_enu(
            *position
        )

        q = tuple(float(v) for v in msg.q[:4])
        if all(math.isfinite(v) for v in q):
            try:
                (
                    pose.pose.orientation.w,
                    pose.pose.orientation.x,
                    pose.pose.orientation.y,
                    pose.pose.orientation.z,
                ) = ned_frd_quat_to_enu_flu(q)
            except ValueError:
                pose.pose.orientation.w = 1.0
        else:
            # 无效姿态不应导致位置桥接中断；明确保留单位四元数仅作占位，
            # 需要姿态的消费者必须结合实际情况检查。
            pose.pose.orientation.w = 1.0

        self.publisher.publish(pose)


def main(args=None) -> int:
    rclpy.init(args=args)
    node: Optional[OdomBridgeNode] = None
    try:
        node = OdomBridgeNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"[odom_bridge] 启动/运行失败：{exc}")
        return 1
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
