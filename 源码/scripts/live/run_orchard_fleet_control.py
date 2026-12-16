#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B1 专用只读控制节点包装器。

复用已安装的 FlightControlNode 状态/会话实现，但在 HTTP 入口拒绝所有命令，
且不激活任务。不得用于飞行；B2/B3 仍使用原 flight_control_node.py。
"""
from __future__ import annotations

import signal

import rclpy

from mango_bridge.control_logic import ControlConflict
from mango_bridge.flight_control_node import FlightControlNode


def main() -> int:
    rclpy.init()
    node = None

    def stop_handler(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)
    try:
        node = FlightControlNode()

        def reject_all_commands(*_args, **_kwargs):
            raise ControlConflict(
                "B1_READ_ONLY: ENABLE_MISSION=false；所有控制命令（含 Arm/start）均被拒绝"
            )

        # Handler 闭包调用同一 node 对象；同时封死内部命令执行入口，避免误激活。
        node.submit_command = reject_all_commands
        node._execute_command = reject_all_commands
        node._control_active = False
        node._mission_started = False
        node._mission_locked = False
        node.start_http()
        node.get_logger().warning("B1 read-only gateway: GET status only; ALL POST commands rejected")
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.shutdown()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
