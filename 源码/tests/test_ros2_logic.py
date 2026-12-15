#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Task 6 离线测试：ROS 2/PX4 纯逻辑、配置与语法。

运行（cwd=源码）::

    python -m unittest tests.test_ros2_logic -v

这些测试本身不导入 rclpy/px4_msgs，也不替代目标环境的 colcon 构建、
真实话题、SITL/HITL 或真机证据；本机实测状态以 results/ 中对应摘要为准。
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import math
from pathlib import Path
import py_compile
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET

SOURCE_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = SOURCE_DIR / "ros2_ws" / "src"
BRIDGE_DIR = SRC_DIR / "mango_bridge"
INJECTOR_DIR = SRC_DIR / "mango_injector"


def _load_package_module(package_name: str, package_dir: Path, module_name: str):
    """以临时包层级加载纯逻辑模块，兼容相对/绝对包导入。"""
    if package_name not in sys.modules:
        package = types.ModuleType(package_name)
        package.__path__ = [str(package_dir)]
        sys.modules[package_name] = package
    full_name = f"{package_name}.{module_name}"
    spec = importlib.util.spec_from_file_location(
        full_name, package_dir / f"{module_name}.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {full_name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


coords = _load_package_module("mango_bridge", BRIDGE_DIR / "mango_bridge", "coords")
mission = _load_package_module(
    "mango_bridge", BRIDGE_DIR / "mango_bridge", "mission_logic"
)
trigger_logic = _load_package_module(
    "mango_injector", INJECTOR_DIR / "mango_injector", "trigger_logic"
)


def make_controller(**config_overrides):
    waypoints = [
        mission.Waypoint(10.0, 20.0, -5.0, yaw=0.2, hold_s=2.0, name="wp0"),
        mission.Waypoint(10.0, 30.0, -6.0, yaw=-0.3, hold_s=1.0, name="wp1"),
    ]
    config = mission.MissionConfig(**{
        "arrival_radius_m": 1.0,
        "arrival_z_tolerance_m": 0.8,
        "stream_before_offboard_s": 1.0,
        "offboard_to_arm_delay_s": 0.5,
        "command_retry_s": 2.0,
        "startup_timeout_s": 10.0,
        "takeoff_altitude_m": 5.0,
        "takeoff_timeout_s": 30.0,
        "waypoint_timeout_s": 8.0,
        "odom_timeout_s": 1.0,
        "offboard_loss_grace_s": 0.5,
        "geofence_radius_m": 100.0,
        "max_altitude_m": 50.0,
        **config_overrides,
    })
    return mission.MissionController(waypoints, config)


def advance_to_takeoff(controller, t0=0.0):
    """推进到已 Arm、TAKEOFF；返回当前时间。"""
    step = controller.tick(t0, (0.0, 0.0, 0.0), armed=False, nav_state=1)
    assert step.state == mission.MissionState.WARMUP
    t = t0 + 1.0
    step = controller.tick(t, (0.0, 0.0, -0.1), armed=False, nav_state=1)
    assert step.state == mission.MissionState.REQUEST_OFFBOARD, step.state
    assert step.action == "request_offboard"
    t += 0.5
    step = controller.tick(t, (0.0, 0.0, -0.1), armed=False, nav_state=14)
    assert step.state == mission.MissionState.REQUEST_ARM, step.state
    assert step.action == "arm"
    t += 0.1
    step = controller.tick(t, (0.0, 0.0, -0.1), armed=True, nav_state=14)
    assert step.state == mission.MissionState.TAKEOFF, step.state
    return t


class CoordinateTests(unittest.TestCase):
    def test_known_ned_to_enu_points(self):
        self.assertEqual(coords.ned_to_enu(1, 2, 3), (2.0, 1.0, -3.0))
        self.assertEqual(coords.ned_to_enu(-1, 0, -5), (0.0, -1.0, 5.0))
        # 变换自逆。
        self.assertEqual(coords.enu_to_ned(2, 1, -3), (1.0, 2.0, 3.0))

    def test_identity_and_cardinal_attitude(self):
        # 水平、机头朝北的 PX4 单位姿态：FRD 前轴=NED 北。
        # 转换后 ROS 机体前轴 FLU x 应指向 ENU +Y（北）。
        q_ros = coords.ned_frd_quat_to_enu_flu((1, 0, 0, 0))
        forward = coords.rotate_vector(q_ros, (1, 0, 0))
        up = coords.rotate_vector(q_ros, (0, 0, 1))
        self.assertAlmostEqual(forward[0], 0.0, places=9)
        self.assertAlmostEqual(forward[1], 1.0, places=9)
        self.assertAlmostEqual(forward[2], 0.0, places=9)
        self.assertAlmostEqual(up[0], 0.0, places=9)
        self.assertAlmostEqual(up[1], 0.0, places=9)
        self.assertAlmostEqual(up[2], 1.0, places=9)

    def test_attitude_round_trip_known_yaw(self):
        # NED 中绕向下轴 +90°：机头从北转向东。
        q_ned = (math.cos(math.pi / 4), 0.0, 0.0, math.sin(math.pi / 4))
        q_enu = coords.ned_frd_quat_to_enu_flu(q_ned)
        forward_enu = coords.rotate_vector(q_enu, (1, 0, 0))
        self.assertAlmostEqual(forward_enu[0], 1.0, places=9)  # 东
        self.assertAlmostEqual(forward_enu[1], 0.0, places=9)
        self.assertAlmostEqual(forward_enu[2], 0.0, places=9)

        q_back = coords.enu_flu_quat_to_ned_frd(q_enu)
        # q 与 -q 表示同一旋转，比较旋转后的机体轴。
        original_forward = coords.rotate_vector(q_ned, (1, 0, 0))
        back_forward = coords.rotate_vector(q_back, (1, 0, 0))
        for a, b in zip(original_forward, back_forward):
            self.assertAlmostEqual(a, b, places=9)

    def test_invalid_quaternion_rejected(self):
        with self.assertRaises(ValueError):
            coords.normalize_quaternion((0, 0, 0, 0))
        with self.assertRaises(ValueError):
            coords.normalize_quaternion((1, 2, 3))


class WaypointValidationTests(unittest.TestCase):
    def test_load_example_json(self):
        path = BRIDGE_DIR / "waypoints" / "example_square_ned.json"
        waypoints = mission.load_waypoints(path)
        self.assertEqual(len(waypoints), 4)
        self.assertEqual(waypoints[0].as_tuple(), (0.0, 0.0, -5.0))
        self.assertEqual(waypoints[1].hold_s, 2.0)
        self.assertEqual(waypoints[1].timeout_s, 45.0)

    def test_accept_top_level_list_and_default_hold(self):
        points = mission.parse_waypoints(
            [{"x": 1, "y": 2, "z": -3}, {"x": 4, "y": 5, "z": -6}],
            default_hold_s=4.5,
        )
        self.assertEqual(points[0].hold_s, 4.5)
        self.assertEqual(points[1].yaw, 0.0)

    def test_reject_missing_nonfinite_and_wrong_frame(self):
        cases = [
            {"frame": "enu", "waypoints": [{"x": 0, "y": 0, "z": 0}]},
            {"frame": "ned", "waypoints": []},
            {"frame": "ned", "waypoints": [{"x": 0, "y": 0}]},
            {"frame": "ned", "waypoints": [{"x": 0, "y": 0, "z": "bad"}]},
            {"frame": "ned", "waypoints": [{"x": math.nan, "y": 0, "z": 0}]},
            {"frame": "ned", "waypoints": [{"x": 0, "y": 0, "z": 0, "hold_s": -1}]},
            {"frame": "ned", "waypoints": [{"x": 0, "y": 0, "z": 0, "timeout_s": 0}]},
            {"frame": "ned", "waypoints": [{"x": 0, "y": 0, "z": 0, "yaw": 99}]},
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(mission.WaypointValidationError):
                    mission.parse_waypoints(data)

    def test_invalid_json_and_missing_file_have_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(mission.WaypointValidationError) as ctx:
                mission.load_waypoints(bad)
            self.assertIn("JSON", str(ctx.exception))
            with self.assertRaises(mission.WaypointValidationError):
                mission.load_waypoints(Path(tmp) / "missing.json")


class ArrivalTests(unittest.TestCase):
    def test_horizontal_boundary_and_z_separately(self):
        target = (0.0, 0.0, -5.0)
        self.assertTrue(mission.reached_position((1.0, 0.0, -5.0), target, 1.0, 0.8))
        self.assertTrue(mission.reached_position((0.6, 0.8, -5.8), target, 1.0, 0.8))
        self.assertFalse(mission.reached_position((1.01, 0.0, -5.0), target, 1.0, 0.8))
        self.assertFalse(mission.reached_position((0.0, 0.0, -5.81), target, 1.0, 0.8))
        # 三维距离很短但高度超差也不能算到达。
        self.assertFalse(mission.reached_position((0.0, 0.0, -4.0), target, 10.0, 0.5))


class MissionStateTests(unittest.TestCase):
    def test_warmup_offboard_arm_takeoff_navigate_hold_and_next(self):
        c = make_controller()
        step = c.tick(0.0, (0, 0, 0), armed=False, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.WARMUP)
        self.assertIsNotNone(step.setpoint)

        t = 1.0
        step = c.tick(t, (0, 0, -0.1), armed=False, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.REQUEST_OFFBOARD)
        self.assertEqual(step.action, "request_offboard")

        t = 1.5
        step = c.tick(t, (0, 0, -0.1), armed=False, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.REQUEST_ARM)
        self.assertEqual(step.action, "arm")

        t = 1.6
        step = c.tick(t, (0, 0, -0.1), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.TAKEOFF)

        t += 2.0
        step = c.tick(t, (0, 0, -5.0), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.NAVIGATE)

        t += 3.0
        step = c.tick(t, (10, 20, -5.0), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.HOLD)
        self.assertIn("悬停", step.message)

        # 未到 hold 结束时间仍 HOLD，且持续发当前航点设定点。
        t += 1.9
        step = c.tick(t, (10, 20, -5.0), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.HOLD)
        self.assertIsNotNone(step.setpoint)

        # hold_s=2 后切换到第二航点，而不是因超时返航。
        t += 0.11
        step = c.tick(t, (10, 20, -5.0), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.NAVIGATE)
        self.assertEqual(c.index, 1)
        self.assertEqual(step.setpoint.x, 10.0)
        self.assertEqual(step.setpoint.y, 30.0)

    def test_waypoint_timeout_requests_rtl_and_stops_position_setpoint(self):
        c = make_controller(waypoint_timeout_s=5.0)
        t = advance_to_takeoff(c)
        t += 1.0
        c.tick(t, (0, 0, -5), armed=True, nav_state=14)
        # 进入 NAVIGATE 的时间为 t，之后停在距离目标很远的位置。
        t += 5.0
        step = c.tick(t, (0, 0, -5), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.action, "rtl")
        self.assertIn("未到达", step.message)
        self.assertFalse(step.wants_position_stream)
        self.assertIsNone(step.setpoint)

    def test_takeoff_without_home_is_rejected(self):
        c = make_controller()
        with self.assertRaises(mission.MissionStateError):
            c._takeoff_setpoint()
        c.home = None
        c.state = mission.MissionState.REQUEST_ARM
        c.state_entered_s = 0.0
        c._last_command_s["arm"] = 0.0
        step = c.tick(0.1, (0.0, 0.0, -2.0), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "missing_home")
        self.assertEqual(step.action, "rtl")
        self.assertFalse(step.wants_position_stream)

    def test_takeoff_target_relative_to_nonzero_home_z(self):
        c = make_controller()
        t0 = 100.0
        step = c.tick(t0, (12.0, -8.0, -2.5), armed=False, nav_state=4)
        self.assertEqual(step.state, mission.MissionState.WARMUP)
        self.assertEqual(
            (step.setpoint.x, step.setpoint.y, step.setpoint.z),
            (12.0, -8.0, -2.5),
        )
        # 沿真实状态机推进到 TAKEOFF，避免直接改状态掩盖接线问题。
        t = t0 + 1.0
        c.tick(t, (12.0, -8.0, -2.5), armed=False, nav_state=4)
        t += 0.5
        c.tick(t, (12.0, -8.0, -2.5), armed=False, nav_state=14)
        t += 0.1
        step = c.tick(t, (12.0, -8.0, -2.5), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.TAKEOFF)
        self.assertEqual(step.setpoint.x, 12.0)
        self.assertEqual(step.setpoint.y, -8.0)
        self.assertAlmostEqual(step.setpoint.z, -7.5)

    def test_rtl_requires_landed_confirmation_before_complete(self):
        c = make_controller()
        t = advance_to_takeoff(c)
        c.request_rtl(t, "test_land_confirmation")
        step = c.tick(t + 0.1, (0, 0, -5), armed=False, nav_state=5, landed=False)
        self.assertEqual(step.state, mission.MissionState.RTL)
        step = c.tick(t + 0.2, (0, 0, -5), armed=False, nav_state=5, landed=None)
        self.assertEqual(step.state, mission.MissionState.RTL)
        step = c.tick(t + 0.3, (0, 0, -5), armed=False, nav_state=5, landed=True)
        self.assertEqual(step.state, mission.MissionState.COMPLETE)
        self.assertEqual(step.event, "rtl_landed_and_disarmed")
        self.assertFalse(step.wants_position_stream)

    def test_takeoff_timeout_requests_rtl(self):
        c = make_controller(takeoff_timeout_s=5.0)
        t = advance_to_takeoff(c)
        t += 5.0
        step = c.tick(t, (0, 0, -0.2), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "takeoff_timeout")
        self.assertEqual(step.action, "rtl")

    def test_mission_complete_rtl_and_disarm(self):
        c = make_controller()
        t = advance_to_takeoff(c)
        c.tick(t, (0, 0, -5), armed=True, nav_state=14)
        t += 0.1
        c.tick(t, (10, 20, -5), armed=True, nav_state=14)
        t += 2.1
        c.tick(t, (10, 20, -5), armed=True, nav_state=14)
        t += 0.1
        c.tick(t, (10, 30, -6), armed=True, nav_state=14)
        t += 1.1
        step = c.tick(t, (10, 30, -6), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "mission_complete")
        self.assertEqual(step.action, "rtl")

        t += 0.2
        step = c.tick(t, (10, 30, -6), armed=True, nav_state=5)
        self.assertEqual(step.state, mission.MissionState.RTL)
        t += 5.0
        step = c.tick(t, (10, 30, -6), armed=False, nav_state=5)
        # 仅 armed=False 不是落地证明：必须保持 RTL 保护，不能自动 COMPLETE。
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertIn("尚无落地确认", step.message)
        self.assertIsNone(step.setpoint)
        # 后续定位失效也不能恢复航点流或假装任务完成。
        step = c.tick(t + 1.0, None, odom_valid=False, armed=False, nav_state=5)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertIsNone(step.setpoint)

    def test_rtl_retry_without_new_odom(self):
        c = make_controller(command_retry_s=2.0)
        t = advance_to_takeoff(c)
        c.request_rtl(t, "test")
        step = c.tick(t + 0.1, None, odom_valid=False, armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.action, "")
        step = c.tick(t + 2.1, None, odom_valid=False, armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.action, "rtl")

    def test_odom_loss_before_arm_waits_and_after_arm_rtl(self):
        c = make_controller()
        step = c.tick(0, (0, 0, 0), armed=False)
        self.assertEqual(step.state, mission.MissionState.WARMUP)
        step = c.tick(0.2, None, odom_valid=False, armed=False)
        self.assertEqual(step.state, mission.MissionState.WAIT_ODOM)
        self.assertEqual(step.action, "")

        c = make_controller()
        t = advance_to_takeoff(c)
        step = c.tick(t + 0.1, None, odom_valid=False, armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "odom_invalid")

    def test_first_update_with_armed_and_no_odom_requests_rtl_immediately(self):
        c = make_controller()
        step = c.tick(0.0, None, odom_valid=False, armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.previous_state, mission.MissionState.WAIT_ODOM)
        self.assertEqual(step.event, "odom_invalid")
        self.assertEqual(step.action, "rtl")
        self.assertIsNone(step.setpoint)
        self.assertFalse(step.wants_position_stream)
        self.assertTrue(c.has_armed)

    def test_first_update_with_historical_armed_and_no_odom_requests_rtl(self):
        c = make_controller()
        c.has_armed = True
        step = c.tick(0.0, None, odom_valid=False, armed=False, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "odom_invalid")
        self.assertEqual(step.action, "rtl")

    def test_first_update_armed_with_position_does_not_rearm_or_takeoff(self):
        c = make_controller()
        step = c.tick(
            0.0, (100.0, 200.0, -25.0), armed=True, nav_state=mission.NAV_STATE_OFFBOARD)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "armed_restart_without_home")
        self.assertEqual(step.action, "rtl")
        self.assertIsNone(c.home)
        self.assertIsNone(step.setpoint)
        self.assertNotEqual(step.state, mission.MissionState.WARMUP)
        self.assertNotEqual(step.state, mission.MissionState.REQUEST_ARM)

        # 后续即使收到位置，也不能从 RTL 跳回起飞流程。
        step = c.tick(0.2, (100.0, 200.0, -25.0), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)

    def test_large_monotonic_timestamp_does_not_immediately_time_out(self):
        c = make_controller(startup_timeout_s=20.0)
        t0 = 1_000_000.0
        step = c.tick(t0, (0, 0, 0), armed=None)
        self.assertEqual(step.state, mission.MissionState.WAIT_ODOM)
        self.assertEqual(step.event, "")
        step = c.tick(t0 + 19.0, (0, 0, 0), armed=None)
        self.assertEqual(step.state, mission.MissionState.WAIT_ODOM)
        step = c.tick(t0 + 20.1, (0, 0, 0), armed=None)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "arm_state_unknown")

    def test_unknown_armed_state_cannot_set_home_and_later_arm(self):
        c = make_controller(startup_timeout_s=20.0)
        step = c.tick(0.0, (100, 200, -25), armed=None)
        self.assertEqual(step.state, mission.MissionState.WAIT_ODOM)
        self.assertIsNone(c.home)
        self.assertIsNone(step.setpoint)

        # 随后收到 armed=True 也不能把此前位置当 home；直接 RTL。
        step = c.tick(0.2, (100, 200, -25), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "armed_restart_without_home")
        self.assertEqual(step.action, "rtl")
        self.assertIsNone(c.home)

        # 一直未知到超时也请求 RTL，而不是继续等待或起飞。
        c = make_controller(startup_timeout_s=1.0)
        c.tick(0.0, (0, 0, 0), armed=None)
        step = c.tick(1.1, (0, 0, 0), armed=None)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "arm_state_unknown")
        self.assertEqual(step.action, "rtl")

    def test_first_update_unarmed_no_odom_waits_then_recovers_without_arm(self):
        c = make_controller()
        step = c.tick(0.0, None, odom_valid=False, armed=False)
        self.assertEqual(step.state, mission.MissionState.WAIT_ODOM)
        self.assertEqual(step.action, "")
        self.assertIsNone(step.setpoint)
        self.assertFalse(c.has_armed)

        # 定位恢复后只记录 home 并预热设定点，不能跳过 Offboard 流程直接 Arm。
        step = c.tick(0.2, (0, 0, 0), armed=False, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.WARMUP)
        self.assertEqual(step.event, "home_set")
        self.assertEqual(step.action, "")
        self.assertIsNotNone(step.setpoint)

        step = c.tick(1.3, (0, 0, -0.1), armed=False, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.REQUEST_OFFBOARD)
        self.assertEqual(step.action, "request_offboard")
        self.assertFalse(c.has_armed)

    def test_nan_position_is_invalid(self):
        c = make_controller()
        step = c.tick(0, (math.nan, 0, 0), armed=False)
        self.assertEqual(step.state, mission.MissionState.WAIT_ODOM)

    def test_geofence_horizontal_and_altitude(self):
        c = make_controller(geofence_radius_m=5.0, max_altitude_m=20.0)
        t = advance_to_takeoff(c)
        step = c.tick(t + 0.1, (6, 0, -5), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertIn("水平地理围栏", step.message)

        c = make_controller(geofence_radius_m=0.0, max_altitude_m=10.0)
        t = advance_to_takeoff(c)
        step = c.tick(t + 0.1, (0, 0, -11), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertIn("高度围栏", step.message)

    def test_altitude_geofence_relative_to_nonzero_home_z(self):
        c = make_controller(geofence_radius_m=0.0, max_altitude_m=10.0)
        # 直接构造非零 home.z，验证不是简单使用 -position.z。
        c.home = (0.0, 0.0, -100.0)
        c.state = mission.MissionState.NAVIGATE
        c.state_entered_s = 0.0
        c._waypoint_started_s = 0.0
        step = c.tick(0.1, (0, 0, -110), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.NAVIGATE)
        step = c.tick(0.2, (0, 0, -110.1), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertIn("10.1 m", step.message)

    def test_offboard_loss_grace_then_rtl(self):
        c = make_controller(offboard_loss_grace_s=0.5)
        t = advance_to_takeoff(c)
        step = c.tick(t + 0.1, (0, 0, -1), armed=True, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.TAKEOFF)
        step = c.tick(t + 0.61, (0, 0, -1), armed=True, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.event, "offboard_lost")

    def test_require_offboard_confirmation_startup_failure_does_not_arm(self):
        c = make_controller(require_offboard_confirmation_for_arm=True,
                            startup_timeout_s=2.0)
        c.tick(0, (0, 0, 0), armed=False, nav_state=1)
        c.tick(1.0, (0, 0, 0), armed=False, nav_state=1)
        c.tick(1.5, (0, 0, 0), armed=False, nav_state=1)
        step = c.tick(3.6, (0, 0, 0), armed=False, nav_state=1)
        self.assertEqual(step.state, mission.MissionState.FAILED)
        self.assertIn("Offboard", step.message)
        self.assertFalse(c.has_armed)

    def test_rtl_after_mission_false_keeps_hover_setpoint(self):
        c = make_controller(rtl_after_mission=False)
        t = advance_to_takeoff(c)
        c.tick(t, (0, 0, -5), armed=True, nav_state=14)
        c.tick(t + 0.1, (10, 20, -5), armed=True, nav_state=14)
        c.tick(t + 2.2, (10, 20, -5), armed=True, nav_state=14)
        c.tick(t + 2.3, (10, 30, -6), armed=True, nav_state=14)
        t_end = t + 3.4
        step = c.tick(t_end, (10, 30, -6), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.COMPLETE)
        self.assertTrue(step.wants_position_stream)
        self.assertIsNotNone(step.setpoint)
        step = c.tick(t_end + 1.0, (10, 30, -6), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.COMPLETE)
        self.assertEqual(step.setpoint.z, -6.0)

        # 完成悬停不等于解除监控：定位失效仍须 RTL，且停止位置设定点。
        step = c.tick(t_end + 1.1, None, odom_valid=False,
                      armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.action, "rtl")
        self.assertFalse(step.wants_position_stream)
        self.assertFalse(c._post_mission_hover)

    def test_time_cannot_go_backwards(self):
        c = make_controller()
        c.tick(1.0, (0, 0, 0))
        with self.assertRaises(ValueError):
            c.tick(0.9, (0, 0, 0))


class InjectorTriggerTests(unittest.TestCase):
    @staticmethod
    def event(event_id, x, y, radius=2.0):
        return {
            "event_id": event_id, "x": x, "y": y,
            "trigger_radius_m": radius, "category": "TEST",
        }

    def test_distance_boundary_and_unhit_events_remain(self):
        events = [
            self.event("inside", 1, 0, 2),
            self.event("boundary", 2, 0, 2),
            self.event("outside", 3, 0, 2),
        ]
        hit, remaining, new_ids = trigger_logic.collect_distance_triggers(events, 0, 0)
        self.assertEqual([e["event_id"] for e in hit], ["inside", "boundary"])
        self.assertEqual([e["event_id"] for e in remaining], ["outside"])
        self.assertEqual(new_ids, {"inside", "boundary"})
        # 输入不被修改。
        self.assertEqual(len(events), 3)

    def test_repeated_pose_and_duplicate_ids_do_not_republish(self):
        events = [self.event("same", 1, 0), self.event("same", 1, 0),
                  self.event("other", -1, 0)]
        hit, remaining, new_ids = trigger_logic.collect_distance_triggers(events, 0, 0)
        self.assertEqual([e["event_id"] for e in hit], ["same", "other"])
        self.assertEqual(remaining, [])
        self.assertEqual(new_ids, {"same", "other"})

        hit2, remaining2, new2 = trigger_logic.collect_distance_triggers(
            events, 0, 0, triggered_ids={"same", "other"}
        )
        self.assertEqual(hit2, [])
        self.assertEqual(remaining2, [])
        self.assertEqual(new2, set())

        # 模拟节点第一次更新 triggered_ids 后，下一次只传剩余队列。
        hit3, _, _ = trigger_logic.collect_distance_triggers(
            [self.event("same", 1, 0)], 0, 0, triggered_ids={"same"}
        )
        self.assertEqual(hit3, [])

    def test_invalid_event_values_rejected(self):
        with self.assertRaises(ValueError):
            trigger_logic.collect_distance_triggers([{"x": 0, "y": 0}], 0, 0)
        with self.assertRaises(ValueError):
            trigger_logic.collect_distance_triggers(
                [self.event("bad", 0, 0, radius=-1)], 0, 0
            )
        with self.assertRaises(ValueError):
            trigger_logic.collect_distance_triggers(
                [self.event("bad", math.nan, 0)], 0, 0
            )


class StaticConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import yaml
        cls.yaml = yaml

    def test_bridge_yaml_and_ros_gz_yaml_parse(self):
        bridge = self.yaml.safe_load((BRIDGE_DIR / "config/bridge.yaml").read_text(
            encoding="utf-8"
        ))
        self.assertIn("/**", bridge)
        params = bridge["/**"]["ros__parameters"]
        self.assertFalse(params["auto_start"])
        self.assertEqual(params["odom_topic"], "fmu/out/vehicle_odometry")
        self.assertEqual(params["target_system"], 1)
        self.assertGreaterEqual(params["setpoint_rate_hz"], 2.0)
        self.assertEqual(params["geofence_radius_m"], 150.0)
        defaults = mission.MissionConfig()
        for name in defaults.__dataclass_fields__:
            with self.subTest(parameter=name):
                self.assertIn(name, params)
                self.assertEqual(params[name], getattr(defaults, name))

        odom_params_doc = self.yaml.safe_load(
            (BRIDGE_DIR / "config/odom_bridge.yaml").read_text(encoding="utf-8")
        )
        odom_params = odom_params_doc["/**"]["ros__parameters"]
        self.assertTrue(odom_params["strict_ned"])
        self.assertEqual(odom_params["pose_topic"], "inspection/uav_pose")
        self.assertNotIn("waypoint_timeout_s", odom_params)

        gz = self.yaml.safe_load((BRIDGE_DIR / "config/ros_gz_bridge.yaml").read_text(
            encoding="utf-8"
        ))
        self.assertIsInstance(gz, list)
        self.assertTrue(gz)
        clock = next(item for item in gz if item["ros_topic_name"] == "/clock")
        self.assertEqual(clock["direction"], "GZ_TO_ROS")
        self.assertEqual(clock["ros_type_name"], "rosgraph_msgs/msg/Clock")
        for item in gz:
            for key in ("ros_topic_name", "gz_topic_name", "ros_type_name",
                        "gz_type_name", "direction"):
                self.assertIn(key, item)

    def test_package_xml_parse_and_dependencies(self):
        for package_dir, name in ((BRIDGE_DIR, "mango_bridge"),
                                  (INJECTOR_DIR, "mango_injector")):
            root = ET.parse(package_dir / "package.xml").getroot()
            self.assertEqual(root.findtext("name"), name)
            self.assertEqual(root.find("export/build_type").text, "ament_python")
            deps = {node.text for node in root.findall("exec_depend")}
            self.assertIn("rclpy", deps)
            if name == "mango_bridge":
                self.assertIn("px4_msgs", deps)
                self.assertIn("ros_gz_bridge", deps)

    def test_setup_and_launch_ast_parse(self):
        files = [
            BRIDGE_DIR / "setup.py",
            BRIDGE_DIR / "launch/bridge.launch.py",
            INJECTOR_DIR / "setup.py",
            INJECTOR_DIR / "launch/injector.launch.py",
        ]
        for path in files:
            with self.subTest(path=path.name):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                self.assertTrue(any(isinstance(node, ast.Call) for node in ast.walk(tree)))
        setup_text = (BRIDGE_DIR / "setup.py").read_text(encoding="utf-8")
        self.assertIn("px4_offboard_node", setup_text)
        self.assertIn("odom_bridge_node = mango_bridge.odom_bridge:main", setup_text)
        self.assertIn("start_multi_sitl.sh", setup_text)
        launch_text = (BRIDGE_DIR / "launch/bridge.launch.py").read_text(encoding="utf-8")
        self.assertIn('ParameterValue(enable_mission, value_type=bool)', launch_text)
        self.assertIn('default_value="false"', launch_text)

    def test_strict_boolean_interpretation_for_launch_strings(self):
        # 与节点 _bool_param 的安全语义一致：只有显式 true/1 才能允许任务。
        def parse_bool(value):
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                normalized = value.strip().lower()
                if normalized in ("true", "1"):
                    return True
                if normalized in ("false", "0"):
                    return False
            raise ValueError(value)

        self.assertFalse(parse_bool("false"))
        self.assertFalse(parse_bool("0"))
        self.assertTrue(parse_bool("true"))
        self.assertTrue(parse_bool(True))
        for value in ("", "yes", "no", None, 2):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_bool(value)

    def test_all_task_python_files_compile(self):
        paths = [
            *sorted(BRIDGE_DIR.rglob("*.py")),
            *sorted(INJECTOR_DIR.rglob("*.py")),
            SOURCE_DIR / "tests/test_ros2_logic.py",
        ]
        with tempfile.TemporaryDirectory(prefix="mango_pycompile_") as cache:
            for path in paths:
                with self.subTest(path=str(path.relative_to(SOURCE_DIR))):
                    target = Path(cache) / (path.stem + f"_{abs(hash(path))}.pyc")
                    py_compile.compile(str(path), cfile=str(target), doraise=True)

    def test_shell_script_has_safety_contract(self):
        text = (BRIDGE_DIR / "scripts/start_multi_sitl.sh").read_text(encoding="utf-8")
        self.assertIn("多机起飞", text)
        self.assertIn("未配准前禁止位置触发", text)
        self.assertIn("ENABLE_MISSION:-false", text)
        self.assertIn("PX4_UXRCE_DDS_NS", text)
        self.assertIn("ROS_NAMESPACE", text)
        self.assertIn("target_system:=$sysid", text)
        self.assertIn("14580+$i", text)
        self.assertIn("14540+$i", text)
        self.assertIn("sysid=$((i + 1))", text)
        self.assertIn("checklist", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
