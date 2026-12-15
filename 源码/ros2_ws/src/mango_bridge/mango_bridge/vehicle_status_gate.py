#!/usr/bin/env python3
"""仅用于故障演练的 VehicleStatus 单话题开关。

订阅原始 status，按 gate_file 内容决定是否转发到控制节点的测试话题。
不影响 odom、landed、setpoint 或 VehicleCommand；默认飞行栈不会启动本节点。
"""
from __future__ import annotations

from pathlib import Path

import rclpy
from px4_msgs.msg import VehicleStatus
from rclpy.node import Node

from .px4_offboard_node import px4_command_qos, px4_sensor_qos


class VehicleStatusGate(Node):
    def __init__(self) -> None:
        super().__init__("vehicle_status_gate")
        self.declare_parameter("source_topic", "fmu/out/vehicle_status")
        self.declare_parameter("gated_topic", "mango/test/vehicle_status_gated")
        self.declare_parameter("gate_file", "")
        gate_file = str(self.get_parameter("gate_file").value)
        if not gate_file:
            raise RuntimeError("gate_file 不能为空")
        self.gate_path = Path(gate_file)
        source = str(self.get_parameter("source_topic").value)
        gated = str(self.get_parameter("gated_topic").value)
        self.publisher = self.create_publisher(VehicleStatus, gated, px4_command_qos())
        self.subscription = self.create_subscription(
            VehicleStatus, source, self._on_status, px4_sensor_qos(depth=5))
        self.forwarded = 0
        self.dropped = 0
        self.get_logger().warning(
            f"TEST_ONLY status gate {source} -> {gated}; file={self.gate_path}")

    def _open(self) -> bool:
        try:
            return self.gate_path.read_text(encoding="utf-8").strip().upper() == "OPEN"
        except OSError:
            # 文件缺失/不可读时 fail-closed，不悄悄恢复 status 流。
            return False

    def _on_status(self, msg: VehicleStatus) -> None:
        if self._open():
            self.publisher.publish(msg)
            self.forwarded += 1
        else:
            self.dropped += 1


def main(args=None) -> int:
    rclpy.init(args=args)
    node = None
    try:
        node = VehicleStatusGate()
        rclpy.spin(node)
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
