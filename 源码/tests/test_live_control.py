#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实时 SITL 控制纯逻辑测试：暂停/继续、启动边界、幂等与认证参数。"""
from __future__ import annotations

import http.client
import importlib.util
import json
import math
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

SOURCE_DIR = Path(__file__).resolve().parents[1]
PACKAGE_DIR = SOURCE_DIR / "ros2_ws" / "src" / "mango_bridge" / "mango_bridge"

package = sys.modules.get("mango_bridge")
if package is None:
    package = types.ModuleType("mango_bridge")
    sys.modules["mango_bridge"] = package
package.__path__ = [str(PACKAGE_DIR)]


def load(name):
    full = f"mango_bridge.{name}"
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


mission = load("mission_logic")
control = load("control_logic")


def make_controller(timeout=20.0):
    points = [mission.Waypoint(10, 0, -5, hold_s=1, timeout_s=timeout),
              mission.Waypoint(10, 10, -5, hold_s=1, timeout_s=timeout)]
    config = mission.MissionConfig(
        stream_before_offboard_s=1, offboard_to_arm_delay_s=0.5,
        startup_timeout_s=10, takeoff_timeout_s=30, waypoint_timeout_s=timeout,
        arrival_radius_m=1.2, arrival_z_tolerance_m=1.0,
        require_offboard_confirmation_for_arm=True,
    )
    return mission.MissionController(points, config)


def airborne(c):
    t = 100.0
    c.tick(t, (0, 0, 0), armed=False, nav_state=1)
    t += 1.0
    c.tick(t, (0, 0, -0.1), armed=False, nav_state=1)
    t += 0.5
    c.tick(t, (0, 0, -0.1), armed=False, nav_state=14)
    t += 0.1
    c.tick(t, (0, 0, -0.1), armed=True, nav_state=14)
    t += 2.0
    c.tick(t, (0, 0, -5), armed=True, nav_state=14)
    t += 0.1
    c.tick(t, (0, 0, -5), armed=True, nav_state=14)
    return t


class ApprovedOrchardMissionTests(unittest.TestCase):
    def setUp(self):
        mission_path = (SOURCE_DIR / "scene" / "showcase" / "sculta_orchard_trial"
                        / "orchard_mission.json")
        self.request = json.loads(mission_path.read_text(encoding="utf-8"))["start_request"]
        self.home = (-15.0, 15.0, -0.07)

    def validated(self, request):
        return control.validate_start_request(request, self.home)

    def test_exact_approved_mission_passes(self):
        control.ensure_approved_start(self.validated(self.request), self.validated(self.request))

    def test_injected_waypoint_and_config_changes_rejected(self):
        mutations = []
        injected = json.loads(json.dumps(self.request))
        injected["waypoints"][0]["x"] = 999
        mutations.append(injected)
        fence = json.loads(json.dumps(self.request))
        fence["geofence_radius_m"] = 80
        mutations.append(fence)
        altitude = json.loads(json.dumps(self.request))
        altitude["max_altitude_m"] = 30
        mutations.append(altitude)
        timeout = json.loads(json.dumps(self.request))
        timeout["waypoint_timeout_s"] = 180
        mutations.append(timeout)
        for request in mutations:
            with self.subTest(request=request), self.assertRaises(control.ControlValidationError):
                control.ensure_approved_start(self.validated(request), self.validated(self.request))


class PauseResumeTests(unittest.TestCase):
    def test_pause_freezes_waypoint_timeout_and_resumes(self):
        c = make_controller(timeout=5)
        t = airborne(c)
        index_before = c.index
        paused = c.pause(t)
        self.assertEqual(paused.state, mission.MissionState.PAUSED)
        self.assertEqual(paused.event, "paused")
        self.assertEqual(paused.setpoint.x, 0)
        for dt in (1, 6, 30):
            step = c.tick(t + dt, (0, 0, -5), armed=True, nav_state=14)
            self.assertEqual(step.state, mission.MissionState.PAUSED)
            self.assertEqual(c.index, index_before)
            self.assertIsNotNone(step.setpoint)
        resumed = c.resume(t + 31)
        self.assertEqual(resumed.event, "resumed")
        self.assertEqual(c.state, mission.MissionState.NAVIGATE)
        # 原计时基准平移 31 s；恢复后距真实航点开始 4.9 s 不应超时。
        step = c.tick(c._waypoint_started_s + 4.9, (0, 0, -5), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.NAVIGATE)
        step = c.tick(t + 36.2, (10, 0, -5), armed=True, nav_state=14)
        self.assertEqual(step.state, mission.MissionState.HOLD)
        self.assertEqual(c.index, 0)

    def test_pause_setpoint_is_frozen_when_position_drifts(self):
        c = make_controller(timeout=20)
        t = airborne(c)
        c.pause(t)
        first = c.tick(t + 0.2, (8.6, -0.8, -6.0), armed=True, nav_state=14)
        second = c.tick(t + 1.2, (9.4, 0.3, -5.4), armed=True, nav_state=14)
        self.assertEqual((first.setpoint.x, first.setpoint.y, first.setpoint.z),
                         (second.setpoint.x, second.setpoint.y, second.setpoint.z))
        self.assertEqual(first.setpoint.x, 0.0)
        self.assertNotEqual(second.setpoint.x, 9.4)

    def test_pause_rejects_ground_and_resume_twice(self):
        c = make_controller()
        c.tick(0, (0, 0, 0), armed=False, nav_state=1)
        with self.assertRaises(mission.MissionStateError):
            c.pause(0.1)
        t = airborne(c)
        c.pause(t)
        c.resume(t + 1)
        with self.assertRaises(mission.MissionStateError):
            c.resume(t + 2)

    def test_failsafe_during_pause_requests_rtl(self):
        c = make_controller()
        t = airborne(c)
        c.pause(t)
        step = c.tick(t + 0.2, (0, 0, -5), armed=True, nav_state=14, failsafe=True)
        self.assertEqual(step.state, mission.MissionState.RTL)
        self.assertEqual(step.action, "rtl")

    def test_rtl_from_pause_requires_landed_and_disarmed(self):
        c = make_controller()
        t = airborne(c)
        c.pause(t)
        c.request_rtl(t + 1, "operator")
        step = c.tick(t + 2, (0, 0, -5), armed=False, nav_state=5, landed=False)
        self.assertEqual(step.state, mission.MissionState.RTL)
        step = c.tick(t + 3, (0, 0, -5), armed=False, nav_state=5, landed=True)
        self.assertEqual(step.state, mission.MissionState.COMPLETE)


class StartValidationTests(unittest.TestCase):
    def valid_payload(self):
        return {
            "frame": "home_relative_ned",
            "takeoff_altitude_m": 5,
            "geofence_radius_m": 40,
            "max_altitude_m": 20,
            "waypoints": [
                {"name": "a", "x": 5, "y": 0, "relative_z": 5},
                {"name": "b", "x": 5, "y": 5, "relative_z": 5},
                {"name": "c", "x": 0, "y": 5, "relative_z": 5},
                {"name": "d", "x": 0, "y": 0, "relative_z": 5},
            ],
        }

    def test_valid_relative_points_convert_to_absolute_ned(self):
        result = control.validate_start_request(self.valid_payload(), (100, -20, -2.5))
        self.assertEqual(result["frame"], "ned")
        self.assertEqual(result["waypoints"][0].as_tuple(), (105, -20, -7.5))
        self.assertTrue(result["config"].require_offboard_confirmation_for_arm)
        self.assertTrue(result["config"].rtl_after_mission)

    def test_reject_bad_frame_height_distance_nan(self):
        cases = []
        bad_frame = self.valid_payload(); bad_frame["frame"] = "enu"; cases.append(bad_frame)
        low = self.valid_payload(); low["takeoff_altitude_m"] = 0; cases.append(low)
        high = self.valid_payload(); high["waypoints"][0]["relative_z"] = 99; cases.append(high)
        far = self.valid_payload(); far["waypoints"][0]["x"] = 500; cases.append(far)
        nan = self.valid_payload(); nan["waypoints"][0]["x"] = math.nan; cases.append(nan)
        wrong_type = self.valid_payload(); wrong_type["waypoints"][0]["relative_z"] = "5"; cases.append(wrong_type)
        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(control.ControlValidationError):
                    control.validate_start_request(payload, (0, 0, 0))

    def test_preflight_requires_all_conditions(self):
        good = control.PreflightSnapshot(False, True, False, True, True, 1)
        self.assertEqual(good.rejection_reasons(), [])
        snapshots = [
            control.PreflightSnapshot(True, True, False, True, True),
            control.PreflightSnapshot(None, True, False, True, True),
            control.PreflightSnapshot(False, False, False, True, True),
            control.PreflightSnapshot(False, True, True, True, True),
            control.PreflightSnapshot(False, True, False, False, True),
            control.PreflightSnapshot(False, True, False, True, False),
            control.PreflightSnapshot(False, True, False, True, True, status_fresh=False),
        ]
        for snapshot in snapshots:
            with self.subTest(snapshot=snapshot):
                self.assertTrue(snapshot.rejection_reasons())
        self.assertTrue(good.rejection_reasons(mission_active=True))

    def test_request_id_timestamp_and_idempotency(self):
        self.assertEqual(control.validate_request_id("req-12345678"), "req-12345678")
        with self.assertRaises(control.ControlValidationError):
            control.validate_request_id("short")
        control.validate_timestamp(1000, now=1010)
        with self.assertRaises(control.AuthenticationError):
            control.validate_timestamp(1000, now=2000)
        ledger = control.IdempotencyLedger()
        calls = []
        first, replay = ledger.execute_once("req-abc-001", "rtl", lambda: (calls.append(1) or {"ok": True}))
        second, replay2 = ledger.execute_once("req-abc-001", "rtl", lambda: calls.append(2))
        self.assertFalse(replay)
        self.assertTrue(replay2)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        with self.assertRaises(control.ControlConflict):
            ledger.execute_once("req-abc-001", "pause", lambda: None)

    def test_atomic_reserve_only_one_concurrent_winner(self):
        ledger = control.IdempotencyLedger()
        winners = []
        lock = __import__("threading").Lock()
        def worker():
            _, is_new = ledger.reserve("req-concurrent-01", "rtl")
            if is_new:
                with lock:
                    winners.append(1)
        threads = [__import__("threading").Thread(target=worker) for _ in range(12)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(len(winners), 1)
        previous, is_new = ledger.reserve("req-concurrent-01", "rtl")
        self.assertFalse(is_new)
        self.assertEqual(previous.action, "rtl")


class NodeSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 只导入控制节点模块；rclpy/px4_msgs 与 ROS 节点基类全部用测试替身，
        # 不创建 ROS 订阅、不发布任何飞行命令。
        rclpy_stub = types.ModuleType("rclpy")
        rclpy_stub.ok = lambda: False
        rclpy_stub.shutdown = lambda: None
        sys.modules.setdefault("rclpy", rclpy_stub)
        px4_msgs = types.ModuleType("px4_msgs")
        msg_module = types.ModuleType("px4_msgs.msg")
        msg_module.VehicleStatus = type("VehicleStatus", (), {})
        px4_msgs.msg = msg_module
        sys.modules.setdefault("px4_msgs", px4_msgs)
        sys.modules.setdefault("px4_msgs.msg", msg_module)
        base_name = "mango_bridge.px4_offboard_node"
        base = types.ModuleType(base_name)

        class FakeBase:
            pass

        base.Px4OffboardNode = FakeBase
        sys.modules[base_name] = base
        path = PACKAGE_DIR / "flight_control_node.py"
        spec = importlib.util.spec_from_file_location("mango_bridge.flight_control_node", path)
        cls.flight = importlib.util.module_from_spec(spec)
        sys.modules["mango_bridge.flight_control_node"] = cls.flight
        spec.loader.exec_module(cls.flight)

    def make_node(self, tmpdir):
        node = object.__new__(self.flight.FlightControlNode)
        node.run_dir = Path(tmpdir)
        node.event_path = node.run_dir / "flight_events.jsonl"
        node.status_path = node.run_dir / "status.jsonl"
        node.orchard_mission_start = None
        node._control_active = True
        node._mission_started = True
        node._mission_locked = True
        node._committed_home = None
        node._last_position = (0, 0, -5)
        node._armed = True
        node._nav_state = 14
        node._failsafe = False
        node._landed = False
        node._last_event = ""
        node._last_state = ""
        node._tick_count = 0
        node._setpoint_count = 0
        node._last_metrics_monotonic = 0.0
        node._last_metrics_tick = 0
        node._last_metrics_setpoint = 0
        node._record_tick_metrics = lambda now: None
        node._now_monotonic = lambda: node.t
        node._odom_fresh = lambda now: True
        node.events = []
        node._append_jsonl = lambda path, value: node.events.append(value)
        node._publish_offboard_mode = lambda: None
        node._publish_setpoint = lambda target: None
        node._last_status_monotonic = None
        node._landed_fresh = lambda now: True
        node._status_stale_rtl = False
        node._status_stale_recovery_audited = False
        node._last_stale_rtl_publish = -1e9
        node._localization_fault = None
        node._max_observed_position_jump_m = 0.0
        node._last_odom_audit_position = None
        node._last_odom_audit_monotonic = None
        node.status_write_interval_s = 0.25
        node._last_status_write = 0.0
        node.session_file = ""
        node.status_payload = lambda: {"server_time": time.time()}
        node._write_status = types.MethodType(self.flight.FlightControlNode._write_status, node)
        node.audits = []
        node.audit = lambda *args: node.audits.append(args)
        node.rtl_publishes = []
        node._publish_rtl = lambda: node.rtl_publishes.append(1)
        node._process_commands = lambda now: None
        node.get_logger = lambda: types.SimpleNamespace(
            error=lambda msg: None, warning=lambda msg: None, info=lambda msg: None)
        node.controller = make_controller(timeout=8)
        node.collision_guard = None
        node.collision_lock_rtl = False
        node.collision_last_evaluation = None
        node._last_collision_world = None
        node._last_collision_check_monotonic = 0.0
        node.orchard_manifest = None
        node.t = airborne(node.controller)
        node._last_landed_monotonic = node.t
        node.controller.position = (0, 0, -5)
        return node

    def test_status_snapshot_throttle_supports_four_hz(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            node.t = 100.0
            node._write_status(node.t)
            self.assertEqual(len(node.events), 1)
            node._write_status(node.t + 0.24)
            self.assertEqual(len(node.events), 1)
            node._write_status(node.t + 0.25)
            self.assertEqual(len(node.events), 2)

    def test_session_status_atomic_write_cleans_unique_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            target = Path(tmp) / "live_flight_session.json"
            node.session_file = str(target)
            node._write_status(node.t)
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertIn("server_time", payload)
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_session_status_retries_windows_permission_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            target = Path(tmp) / "live_flight_session.json"
            node.session_file = str(target)
            original_replace = Path.replace
            attempts = []

            def flaky_replace(path, destination):
                attempts.append(path)
                if len(attempts) <= 2:
                    raise PermissionError("simulated Windows reader lock")
                return original_replace(path, destination)

            with unittest.mock.patch.object(Path, "replace", flaky_replace):
                with unittest.mock.patch.object(self.flight.time, "sleep", lambda _: None):
                    node._write_status(node.t)
            self.assertEqual(len(attempts), 3)
            self.assertTrue(json.loads(target.read_text(encoding="utf-8")))
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_status_stale_latches_rtl_after_status_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            node._last_status_monotonic = node.t
            node._tick()
            self.assertEqual(node.controller.state, mission.MissionState.NAVIGATE)
            stale_time = node.t + 3.2
            node._now_monotonic = lambda: stale_time
            node._tick()
            self.assertEqual(node.controller.state, mission.MissionState.RTL)
            self.assertEqual(len(node.rtl_publishes), 1)
            # 同一断流窗口不得每个 10 Hz tick 都发 RTL。
            stale_time += 0.1
            node._tick()
            self.assertEqual(len(node.rtl_publishes), 1)

            # VehicleStatus 恢复且仍报告 OFFBOARD，也不能回到 NAVIGATE。
            recovery_time = node.t + 5.0
            node._now_monotonic = lambda: recovery_time
            node._last_status_monotonic = recovery_time
            node._armed = True
            node._nav_state = 14
            node._landed = False
            node._tick()
            self.assertEqual(node.controller.state, mission.MissionState.RTL)
            with self.assertRaises(control.ControlConflict):
                node._execute_command("resume", {}, recovery_time)
            self.assertEqual(node.controller.state, mission.MissionState.RTL)

            # 只有 landed=true 且 armed=false 才结束；随后不再处理旧任务。
            landed_time = recovery_time + 1.0
            node._now_monotonic = lambda: landed_time
            node._armed = False
            node._landed = True
            node._tick()
            self.assertEqual(node.controller.state, mission.MissionState.COMPLETE)
            self.assertFalse(node._control_active)

    def test_prearm_stale_recovery_can_abort_when_confirmed_on_ground(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            node.controller.has_armed = False
            node.controller.state = mission.MissionState.WARMUP
            node._status_stale_prearm = True
            node._status_stale_rtl = True
            node._last_status_monotonic = node.t
            node._armed = False
            node._landed = True
            node._tick()
            self.assertEqual(node.controller.state, mission.MissionState.FAILED)
            self.assertFalse(node._control_active)

    def test_pause_resume_command_records_mission_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            node._last_status_monotonic = node.t
            node._execute_command("pause", {}, node.t)
            node._execute_command("resume", {}, node.t + 2)
            self.assertEqual([row["event"] for row in node.events],
                             ["paused", "resumed"])
            self.assertEqual([row["state"] for row in node.events],
                             ["PAUSED", "NAVIGATE"])

    def test_http_authentication_conflict_and_replay_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_file = Path(tmp) / "token"
            token_file.write_text("s" * 48, encoding="utf-8")
            node = self.make_node(tmp)
            node.token = "s" * 48
            node._seen_requests = {}
            node._seen_lock = threading.RLock()
            node._idempotency_path = Path(tmp) / "receipts.json"
            node._persist_receipts = lambda: None
            node._commands = __import__("queue").Queue(maxsize=4)
            node._process_commands = lambda now: None
            node.control_port = 0
            node.start_http()
            port = node._httpd.server_address[1]

            def post(payload, token=None, origin=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                headers = {"Content-Type": "application/json",
                           "X-Control-Token": node.token if token is None else token}
                if origin:
                    headers["Origin"] = origin
                conn.request("POST", "/v1/commands", body=json.dumps(payload),
                             headers=headers)
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf-8"))
                status = response.status
                conn.close()
                return status, body

            base = {"request_id": "http-req-0001", "action": "rtl",
                    "timestamp": time.time()}
            try:
                status, _ = post(base, token="wrong")
                self.assertEqual(status, 401)
                status, _ = post(base, origin="http://evil.example")
                self.assertEqual(status, 403)
                expired = dict(base, request_id="http-req-expired", timestamp=1)
                status, _ = post(expired)
                self.assertEqual(status, 401)
                status, body = post(base)
                self.assertEqual(status, 202, body)
                status, body = post(base)
                self.assertEqual(status, 202)
                self.assertTrue(body["idempotent_replay"])
                changed = dict(base, action="pause")
                status, _ = post(changed)
                self.assertEqual(status, 409)
                decisions = [row[2] for row in node.audits]
                self.assertIn("rejected", decisions)
                self.assertIn("idempotent_replay", decisions)
                self.assertTrue(any(row[1] == "http_origin" for row in node.audits))
                serialized = json.dumps(node.audits, ensure_ascii=False)
                self.assertNotIn(node.token, serialized)
            finally:
                node._httpd.shutdown()
                node._httpd.server_close()
                node._http_thread.join(timeout=2)

    def test_collision_alert_latches_rtl_and_forbids_resume(self):
        from mango_bridge import collision_guard as cg
        tree = cg.TreeEnvelope(
            tree_id="PROBE", variant=3, x=15.0, y=-15.0, z=0.0,
            trunk_radius=0.2, trunk_top=2.5,
            canopy_lower=1.0, canopy_top=3.8, canopy_radius=1.8)
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            node.collision_guard = cg.CollisionGuard([tree])
            node.orchard_manifest = {"home_site": {"x": 0.0, "y": 0.0, "z": 0.0}}
            node._committed_home = (0.0, 0.0, 0.0)
            # NED x=north=world y, y=east=world x；z=-12 时在树冠上方，
            # z=-3 时进入包络。测试直接调用保护函数，不模拟定位跳变门限。
            node._last_position = (-15.0, 15.0, -12.0)
            node._last_collision_check_monotonic = -10.0
            triggered = node._check_collision_protection(node.t)
            self.assertFalse(triggered)
            node._last_position = (-15.0, 15.0, -3.0)
            node._last_collision_check_monotonic = -10.0
            triggered = node._check_collision_protection(node.t + 0.3)
            self.assertTrue(triggered)
            self.assertTrue(node.collision_lock_rtl)
            self.assertEqual(node.controller.state.value, "RTL")
            with self.assertRaises(control.ControlConflict):
                node._execute_command("resume", {"request_id": "resume-probe-0001"}, node.t + 0.6)

    def test_status_stale_without_controller_still_requests_rtl(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp)
            node.controller = None
            stale_time = node.t + 3.2
            node._now_monotonic = lambda: stale_time
            node._tick()
            self.assertEqual(len(node.rtl_publishes), 1)
            self.assertTrue(node._status_stale_rtl)

    def test_restart_marks_unfinished_receipt_unknown_and_never_requeues(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "command_receipts.json"
            path.write_text(json.dumps({
                "interrupted-req-0001": {"request_id": "interrupted-req-0001",
                                          "action": "rtl",
                                          "status": "ACCEPTED_FOR_EXECUTION"},
                "finished-req-0001": {"request_id": "finished-req-0001",
                                       "action": "rtl", "status": "EXECUTED",
                                       "detail": "done"},
            }), encoding="utf-8")
            node = self.make_node(tmp)
            node._idempotency_path = path
            node._seen_requests = {}
            node._seen_lock = threading.RLock()
            node._persist_receipts = lambda: path.write_text(
                json.dumps(node._seen_requests), encoding="utf-8")
            node._load_receipts()
            self.assertEqual(node._seen_requests["interrupted-req-0001"]["status"],
                             "UNKNOWN_INTERRUPTED")
            self.assertEqual(node._seen_requests["finished-req-0001"]["status"], "EXECUTED")
            node._commands = __import__("queue").Queue(maxsize=4)
            with self.assertRaises(control.ControlConflict):
                node.submit_command("rtl", {"request_id": "interrupted-req-0001"})
            self.assertTrue(node._commands.empty())
            replay = node.submit_command("rtl", {"request_id": "finished-req-0001"})
            self.assertTrue(replay["idempotent_replay"])
            self.assertTrue(node._commands.empty())

    def test_preflight_write_failure_does_not_activate_start(self):
        payload = StartValidationTests().valid_payload()
        good = control.PreflightSnapshot(False, True, False, True, True, 4,
                                         status_fresh=True)
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "not_a_directory"
            blocker.write_text("x", encoding="utf-8")
            node = self.make_node(tmp)
            node.run_dir = blocker
            node._control_active = False
            node._mission_started = False
            node._mission_locked = False
            original_controller = node.controller
            node._preflight_snapshot = lambda now: good
            node._home_stable = lambda now: (True, (0, 0, 0), "")
            with self.assertRaises(OSError):
                node._execute_command("start", payload, node.t)
            self.assertIs(node.controller, original_controller)
            self.assertFalse(node._control_active)
            self.assertFalse(node._mission_started)
            self.assertFalse(node._mission_locked)
            self.assertIsNone(node._committed_home)


class RunSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = SOURCE_DIR / "scripts" / "live" / "summarize_run.py"
        spec = importlib.util.spec_from_file_location("mango_run_summary", path)
        cls.summary = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.summary)

    def write_run(self, root, statuses, events, audit, preflight=None):
        run = Path(root)
        for name, rows in (("status.jsonl", statuses), ("flight_events.jsonl", events),
                           ("control_audit.jsonl", audit)):
            (run / name).write_text(
                "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        if preflight is not None:
            (run / "preflight.json").write_text(json.dumps(preflight), encoding="utf-8")
        return run

    def rows(self, hold_indexes=(0, 1, 2, 3), final_index=4):
        statuses = [
            {"armed": True, "nav_state": 14, "mission_state": "NAVIGATE",
             "waypoint_index": 0, "server_time": 100.0},
            {"armed": True, "nav_state": 5, "mission_state": "RTL",
             "waypoint_index": final_index, "server_time": 130.0},
            {"armed": False, "landed": True, "mission_state": "COMPLETE",
             "waypoint_index": final_index, "waypoint_count": 4,
             "nav_state": 5, "server_time": 140.0,
             "status_fresh": True, "status_age_s": 0.2,
             "telemetry_fresh": True, "landed_age_s": 0.2},
        ]
        events = [{"state": "NAVIGATE", "index": 0, "wall_time": 100.0}]
        events += [{"state": "HOLD", "index": index, "wall_time": 101.0 + index}
                   for index in hold_indexes]
        events += [{"state": "RTL", "index": final_index, "wall_time": 110.0},
                   {"state": "COMPLETE", "index": final_index, "wall_time": 120.0}]
        return statuses, events

    def test_four_waypoint_check_requires_each_hold_and_final_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows(hold_indexes=(0, 1, 2), final_index=4)
            run = self.write_run(tmp, statuses, events, [])
            result = self.summary.build_summary("test", run)
            self.assertFalse(result["checks"]["four_waypoints"])

        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows(hold_indexes=(0, 1, 2, 3), final_index=3)
            run = self.write_run(tmp, statuses, events, [])
            result = self.summary.build_summary("test", run)
            self.assertFalse(result["checks"]["four_waypoints"])

        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows()
            run = self.write_run(tmp, statuses, events, [])
            result = self.summary.build_summary("test", run)
            self.assertTrue(result["checks"]["four_waypoints"])

    def test_four_waypoint_check_rejects_unordered_holds_and_stale_final(self):
        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows()
            for row in events:
                if row.get("state") == "HOLD" and row.get("index") == 3:
                    row["wall_time"] = 90.0
            run = self.write_run(tmp, statuses, events, [])
            result = self.summary.build_summary("test", run)
            self.assertFalse(result["checks"]["four_waypoints"])
            self.assertFalse(result["observed"]["hold_order_valid"])

        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows()
            statuses[-1].update({"status_fresh": True, "status_age_s": 9.0,
                                 "landed_age_s": 0.2})
            run = self.write_run(tmp, statuses, events, [])
            result = self.summary.build_summary("test", run)
            self.assertFalse(result["observed"]["landed_and_disarmed"])
            self.assertFalse(result["checks"]["four_waypoints"])

    def test_orchard_v2_requires_all_seven_holds_and_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows(hold_indexes=tuple(range(7)), final_index=7)
            for row in statuses:
                if row.get("waypoint_count") is not None:
                    row["waypoint_count"] = 7
                row["mission_id"] = "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE"
            preflight = {
                "approved_mission_id": "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE",
                "approved_mission_sha256": "a" * 64,
                "waypoints_ned": [[0, 0, -12]] * 7,
            }
            run = self.write_run(tmp, statuses, events, [], preflight)
            result = self.summary.build_summary("v2", run)
            self.assertEqual(result["evidence_scope"], "ORCHARD_SYNTHETIC_SITL_ONLY")
            self.assertTrue(result["observed"]["all_requested_hold_indexes_complete"])
            self.assertTrue(result["checks"]["orchard_full_mission"])
            self.assertEqual(result["approved_mission_sha256"], "a" * 64)

        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows(hold_indexes=tuple(range(6)), final_index=7)
            for row in statuses:
                if row.get("waypoint_count") is not None:
                    row["waypoint_count"] = 7
            run = self.write_run(tmp, statuses, events, [], {})
            result = self.summary.build_summary("v2-missing-hold", run)
            self.assertFalse(result["checks"]["orchard_full_mission"])

    def test_legacy_missing_freshness_is_unknown_not_strict_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            statuses, events = self.rows()
            for row in statuses:
                for key in ("status_fresh", "status_age_s", "telemetry_fresh", "landed_age_s"):
                    row.pop(key, None)
            audit = [
                {"request_id": "pause-req-legacy", "action": "pause",
                 "decision": "executed", "time": 100.0},
                {"request_id": "resume-req-legacy", "action": "resume",
                 "decision": "executed", "time": 101.0},
            ]
            run = self.write_run(tmp, statuses, events, audit)
            result = self.summary.build_summary("legacy", run)
            self.assertTrue(result["observed"]["raw_landed_and_disarmed"])
            self.assertEqual(result["observed"]["final_status_fresh"], "unknown")
            self.assertEqual(result["observed"]["final_landed_fresh"], "unknown")
            self.assertFalse(result["checks"]["four_waypoints"])
            self.assertFalse(result["ac3_scope_pass"])

    def test_pause_duration_uses_audit_timestamps_and_waypoint_timeout(self):
        statuses, events = self.rows()
        audit = [
            {"request_id": "pause-req-0001", "action": "pause",
             "decision": "executed", "time": 100.0},
            {"request_id": "resume-req-0001", "action": "resume",
             "decision": "executed", "time": 113.0},
        ]
        preflight = {
            "config": {"waypoint_timeout_s": 8.0},
            "waypoints": [{"timeout_s": 8.0}] * 4,
        }
        with tempfile.TemporaryDirectory() as tmp:
            run = self.write_run(tmp, statuses, events, audit, preflight)
            result = self.summary.build_summary("test", run)
        timing = result["pause_timing"]
        self.assertEqual(timing["max_pause_duration_s"], 13.0)
        self.assertTrue(timing["long_pause_beyond_original_timeout"])
        self.assertTrue(timing["pause_beyond_half_original_timeout"])
        self.assertEqual(timing["completed_pauses"][0]["waypoint_index"], 0)


class WindowsProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = SOURCE_DIR / "platform" / "live_control.py"
        spec = importlib.util.spec_from_file_location("mango_live_proxy", path)
        cls.proxy = importlib.util.module_from_spec(spec)
        sys.modules["mango_live_proxy"] = cls.proxy
        spec.loader.exec_module(cls.proxy)

    def setUp(self):
        # 旧单机代理测试必须与工作区中可能存在的真实/残留 fleet session 隔离。
        self.registry_patcher = unittest.mock.patch.object(
            self.proxy, "fleet_registry",
            return_value={"available": False, "active_session": False,
                          "drones": [], "by_id": {}, "run_id": None})
        self.registry_patcher.start()

    def tearDown(self):
        self.registry_patcher.stop()

    def test_confirmations_and_sitl_ack_required(self):
        for action in ("start", "pause", "resume", "rtl"):
            with self.subTest(action=action):
                with self.assertRaises(self.proxy.LiveControlError) as ctx:
                    self.proxy.check_confirmation(action, {})
                self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(self.proxy.LiveControlError):
            self.proxy.check_confirmation("start", {"confirmation": "CONFIRM_SITL_TAKEOFF"})
        old_runtime = self.proxy.orchard_runtime_active
        try:
            self.proxy.orchard_runtime_active = lambda: False
            self.proxy.check_confirmation("start", {
                "confirmation": "CONFIRM_SITL_TAKEOFF", "safety_ack": "EMPTY_WORLD_SITL"})
            self.proxy.orchard_runtime_active = lambda: True
            with self.assertRaises(self.proxy.LiveControlError):
                self.proxy.check_confirmation("start", {
                    "confirmation": "CONFIRM_SITL_TAKEOFF", "safety_ack": "EMPTY_WORLD_SITL"})
            self.proxy.check_confirmation("start", {
                "confirmation": "CONFIRM_SITL_TAKEOFF",
                "safety_ack": "ORCHARD_SYNTHETIC_SITL"})
        finally:
            self.proxy.orchard_runtime_active = old_runtime

    def test_command_adds_timestamp_and_never_retries(self):
        calls = []
        def fake(method, path, payload=None, timeout=6):
            calls.append((method, path, payload))
            return {"status": "ACCEPTED_FOR_EXECUTION", "request_id": payload["request_id"]}
        self.proxy._run_wsl = fake
        result = self.proxy.send_command("rtl", {
            "request_id": "proxy-req-0001", "confirmation": "CONFIRM_RTL"})
        self.assertEqual(result["delivery"], "ACCEPTED_NO_AUTOMATIC_RETRY")
        self.assertEqual(len(calls), 1)
        payload = calls[0][2]
        self.assertEqual(payload["action"], "rtl")
        self.assertIn("timestamp", payload)
        self.assertNotIn("confirmation", payload)
        self.assertNotIn("safety_ack", payload)

    def test_timeout_carries_request_id_without_second_call(self):
        calls = []
        def fake(method, path, payload=None, timeout=6):
            calls.append(1)
            raise self.proxy.LiveControlError("timeout", 504)
        self.proxy._run_wsl = fake
        with self.assertRaises(self.proxy.LiveControlError) as ctx:
            self.proxy.send_command("pause", {
                "request_id": "timeout-req-0001", "confirmation": "CONFIRM_PAUSE"})
        self.assertEqual(ctx.exception.request_id, "timeout-req-0001")
        self.assertEqual(len(calls), 1)

    def test_disconnected_status_does_not_fabricate_flight_state(self):
        self.proxy._run_wsl = lambda *a, **k: (_ for _ in ()).throw(
            self.proxy.LiveControlError("unavailable", 503))
        self.proxy.read_session = lambda: {"armed": True, "server_time": 0,
                                           "cache_age_s": 999, "cache_stale": True}
        result = self.proxy.status()
        self.assertFalse(result["connected"])
        self.assertIn("cached_status", result)
        self.assertNotIn("armed", result)


if __name__ == "__main__":
    unittest.main()
