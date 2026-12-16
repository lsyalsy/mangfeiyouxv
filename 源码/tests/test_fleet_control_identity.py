#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B2 多机身份、幂等、状态新鲜度与安全控制离线测试。

全部使用临时目录、内存节点替身和伪造 WSL 传输；不导入/启动 ROS、不访问
SITL、不发送 Arm/起飞/RTL，也不读取或修改真实控制 Token。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

SOURCE_DIR = Path(__file__).resolve().parents[1]
PACKAGE_DIR = SOURCE_DIR / "ros2_ws" / "src" / "mango_bridge" / "mango_bridge"

# 与旧单机测试相同，用包替身加载纯逻辑；不创建任何 ROS 订阅或发布者。
package = sys.modules.get("mango_bridge")
if package is None:
    package = types.ModuleType("mango_bridge")
    sys.modules["mango_bridge"] = package
package.__path__ = [str(PACKAGE_DIR)]


def load_bridge(name: str):
    full = f"mango_bridge.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


mission = load_bridge("mission_logic")
control = load_bridge("control_logic")
load_bridge("orchard_coords")
load_bridge("orchard_safety")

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
base.Px4OffboardNode = type("FakeBase", (), {})
sys.modules[base_name] = base
flight = load_bridge("flight_control_node")


def load_proxy():
    name = "mango_b2_live_control"
    path = SOURCE_DIR / "platform" / "live_control.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


proxy = load_proxy()
DRONE_IDS = [f"uav_v2_{i:02d}" for i in range(1, 9)]
RUN_ID = "b2_offline_fixture"


def registry(active: bool = True) -> dict:
    drones = [{
        "drone_id": drone_id, "instance": index,
        "namespace": f"px4_{index}", "control_port": 8790 + index,
        "run_dir": f"/tmp/{RUN_ID}", "run_id": RUN_ID,
        "pad_id": f"UAV_{index + 1:02d}", "zone_id": f"Z{index // 2 + 1}",
    } for index, drone_id in enumerate(DRONE_IDS)]
    return {"available": True, "active_session": active, "run_id": RUN_ID,
            "run_dir": f"/tmp/{RUN_ID}", "drones": drones,
            "by_id": {row["drone_id"]: row for row in drones}}


class NodeIdentityTests(unittest.TestCase):
    def make_node(self, tmp: str, drone_id: str) -> flight.FlightControlNode:
        node = object.__new__(flight.FlightControlNode)
        node.drone_id = drone_id
        node._run_id = RUN_ID
        node.run_dir = Path(tmp)
        node.audit_path = node.run_dir / "control_audit.jsonl"
        node._seen_lock = threading.RLock()
        node._write_lock = threading.RLock()
        node._seen_requests = flight._ReceiptMap(drone_id)
        node._idempotency_path = node.run_dir / "command_receipts.json"
        node._commands = queue.Queue(maxsize=8)
        node._persist_receipts = types.MethodType(
            flight.FlightControlNode._persist_receipts, node)
        node.audit_rows = []
        node.audit = lambda request_id, action, decision, detail: node.audit_rows.append({
            "drone_id": drone_id, "run_id": RUN_ID, "request_id": request_id,
            "action": action, "decision": decision, "detail": detail,
        })
        return node

    def test_missing_and_unknown_drone_id_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp, DRONE_IDS[1])
            with self.assertRaises(flight.DroneIdentityError):
                node.submit_command("rtl", {"request_id": "missing-drone-001"})
            with self.assertRaises(flight.DroneIdentityError):
                node.submit_command("rtl", {"request_id": "wrong-drone-001",
                                             "drone_id": DRONE_IDS[0]})
            self.assertTrue(node._commands.empty())
            self.assertEqual(node._seen_requests, {})

    def test_legacy_default_node_still_accepts_missing_drone_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp, flight.DEFAULT_DRONE_ID)
            result = node.submit_command("rtl", {"request_id": "legacy-req-001"})
            self.assertEqual(result["drone_id"], flight.DEFAULT_DRONE_ID)
            self.assertEqual(result["run_id"], RUN_ID)
            self.assertEqual(node._commands.get_nowait()["request_id"], "legacy-req-001")

    def test_same_request_id_is_namespaced_by_drone(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self.make_node(tmp, DRONE_IDS[0])
            second = self.make_node(tmp, DRONE_IDS[1])
            payload = {"request_id": "shared-request-001", "action": "rtl"}
            first.submit_command("rtl", {**payload, "drone_id": DRONE_IDS[0]})
            second.submit_command("rtl", {**payload, "drone_id": DRONE_IDS[1]})
            self.assertEqual(first._commands.qsize(), 1)
            self.assertEqual(second._commands.qsize(), 1)
            first_key = flight.receipt_key(DRONE_IDS[0], "shared-request-001")
            second_key = flight.receipt_key(DRONE_IDS[1], "shared-request-001")
            self.assertIn(first_key, first._seen_requests)
            self.assertNotIn(second_key, first._seen_requests)
            with self.assertRaises(flight.DroneIdentityError):
                first.get_receipt("shared-request-001", DRONE_IDS[1])
            self.assertIsNotNone(first.get_receipt("shared-request-001", DRONE_IDS[0]))

            replay = first.submit_command("rtl", {**payload, "drone_id": DRONE_IDS[0]})
            self.assertTrue(replay["idempotent_replay"])
            self.assertEqual(first._commands.qsize(), 1)
            self.assertEqual(second._commands.qsize(), 1)
            replay_audits = [row for row in first.audit_rows
                             if row["decision"] == "idempotent_replay"]
            self.assertEqual(len(replay_audits), 1)
            self.assertTrue(all(row["drone_id"] == DRONE_IDS[0]
                                 for row in first.audit_rows))

    def test_receipt_persistence_isolated_and_legacy_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "command_receipts.json"
            path.write_text(json.dumps({
                "old-request-0001": {"request_id": "old-request-0001",
                                     "action": "rtl", "status": "EXECUTED"},
            }), encoding="utf-8")
            node = self.make_node(tmp, DRONE_IDS[0])
            node._load_receipts()
            self.assertEqual(node.get_receipt("old-request-0001")["drone_id"], DRONE_IDS[0])
            persisted = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn(flight.receipt_key(DRONE_IDS[0], "old-request-0001"), persisted)

    def test_b1_launch_context_infers_layout_identity_without_script_changes(self):
        run_dir = Path("/tmp") / RUN_ID / "control" / "px4_5"
        self.assertEqual(
            flight.fleet_identity_from_context(flight.DEFAULT_DRONE_ID, "/px4_5", run_dir),
            "uav_v2_06")
        self.assertEqual(flight.fleet_run_id_from_context(run_dir), RUN_ID)
        # 显式身份和旧单机目录均不得被推导覆盖。
        self.assertEqual(
            flight.fleet_identity_from_context("custom_drone", "/px4_5", run_dir),
            "custom_drone")
        self.assertEqual(
            flight.fleet_identity_from_context(
                flight.DEFAULT_DRONE_ID, "/px4_5", Path("/tmp/single-run")),
            flight.DEFAULT_DRONE_ID)

    def test_stale_status_rejects_resume_and_disarm_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp, DRONE_IDS[0])
            node._status_fresh = lambda now: False
            node._status_stale_rtl = False
            node.controller = types.SimpleNamespace()
            with self.assertRaises(control.ControlConflict):
                flight.FlightControlNode._execute_command(node, "resume", {}, 100.0)
            with self.assertRaises(control.ControlValidationError):
                node.submit_command("disarm", {"request_id": "disarm-req-0001",
                                               "drone_id": DRONE_IDS[0]})
            self.assertTrue(node._commands.empty())

    def test_status_and_audit_explicitly_carry_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            node = self.make_node(tmp, DRONE_IDS[2])
            node._now_monotonic = lambda: 100.0
            node._started_monotonic = 90.0
            node._state_lock = threading.RLock()
            node._armed = False
            node._nav_state = 1
            node._failsafe = False
            node._landed = True
            node._preflight = False
            node._last_position = None
            node._velocity = (float("nan"),) * 3
            node._last_odom_monotonic = None
            node._last_status_monotonic = 100.0
            node._last_landed_monotonic = 100.0
            node._odom_fresh = lambda now: False
            node._status_fresh = lambda now: True
            node._landed_fresh = lambda now: True
            node._home_stable = lambda now: (False, None, "offline fixture")
            node.controller = None
            node._committed_home = None
            node.orchard_manifest = None
            node._control_active = False
            node._mission_started = False
            node._emergency_rtl = False
            node._localization_fault = None
            node._max_observed_position_jump_m = 0.0
            node._odom_seq = 0
            node._last_attitude_q_wxyz = None
            status = flight.FlightControlNode.status_payload(node)
            self.assertEqual(status["drone_id"], DRONE_IDS[2])
            self.assertEqual(status["run_id"], RUN_ID)
            node.audit_path.parent.mkdir(parents=True, exist_ok=True)
            real_append = types.MethodType(flight.FlightControlNode._append_jsonl, node)
            node._append_jsonl = real_append
            node.audit = types.MethodType(flight.FlightControlNode.audit, node)
            node.audit("identity-request", "rtl", "rejected", "fixture")
            row = json.loads(node.audit_path.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(row["drone_id"], DRONE_IDS[2])
            self.assertEqual(row["run_id"], RUN_ID)
            self.assertEqual(row["request_key"],
                             flight.receipt_key(DRONE_IDS[2], "identity-request"))


class FleetProxyTests(unittest.TestCase):
    def setUp(self):
        proxy._fleet_status_cache.clear()
        self.registry = registry()
        self.real_fleet_registry = proxy.fleet_registry
        self.registry_patcher = mock.patch.object(proxy, "fleet_registry",
                                                  return_value=self.registry)
        self.registry_patcher.start()

    def tearDown(self):
        self.registry_patcher.stop()
        proxy._fleet_status_cache.clear()

    def test_eight_ports_and_ids_are_independent(self):
        self.assertEqual(len(self.registry["drones"]), 8)
        self.assertEqual([d["control_port"] for d in self.registry["drones"]],
                         list(range(8790, 8798)))
        self.assertEqual(len(self.registry["by_id"]), 8)
        for index, drone_id in enumerate(DRONE_IDS):
            self.assertEqual(self.registry["by_id"][drone_id]["instance"], index)

    def test_missing_unknown_and_stopped_run_targets_rejected(self):
        with self.assertRaises(proxy.LiveControlError) as caught:
            proxy.send_command("rtl", {"request_id": "missing-proxy-001",
                                       "confirmation": "CONFIRM_RTL"})
        self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(proxy.LiveControlError) as caught:
            proxy.send_command("rtl", {"request_id": "unknown-proxy-001",
                                       "drone_id": "uav_v2_99",
                                       "confirmation": "CONFIRM_RTL"})
        self.assertEqual(caught.exception.status, 404)
        stopped = registry(active=False)
        with mock.patch.object(proxy, "fleet_registry", return_value=stopped):
            with self.assertRaises(proxy.LiveControlError) as caught:
                proxy.send_command("rtl", {"request_id": "stopped-proxy-001",
                                           "drone_id": DRONE_IDS[0],
                                           "confirmation": "CONFIRM_RTL"})
            self.assertEqual(caught.exception.status, 409)

    def test_stale_timestamp_rejected_before_transport(self):
        with self.assertRaises(control.AuthenticationError):
            control.validate_timestamp(1, now=1000)
        # 节点 HTTP 的真实时间戳校验由旧单机测试覆盖；这里验证 401 不触发重试。
        with mock.patch.object(proxy, "_run_wsl") as transport:
            transport.side_effect = proxy.LiveControlError("timestamp expired", 401)
            with self.assertRaises(proxy.LiveControlError) as caught:
                proxy.send_command("rtl", {"request_id": "expired-proxy-001",
                                           "drone_id": DRONE_IDS[0],
                                           "timestamp": 1,
                                           "confirmation": "CONFIRM_RTL"})
            self.assertEqual(caught.exception.status, 401)
            self.assertEqual(transport.call_count, 1)

    def test_file_registry_reads_ports_and_marks_stopped_run_inactive(self):
        self.registry_patcher.stop()
        self.registry_patcher = mock.patch.object(
            proxy, "fleet_registry", side_effect=self.real_fleet_registry)
        self.registry_patcher.start()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(proxy, "FLEET_RUN_ROOT", Path(tmp)), \
             mock.patch.object(proxy, "FLEET_SESSION_PATH", Path(tmp) / "session.json"), \
             mock.patch.object(proxy, "FLEET_LATEST_PATH", Path(tmp) / "latest"):
            run_dir = Path(tmp) / RUN_ID
            run_dir.mkdir()
            (run_dir / "instances.planned.json").write_text(json.dumps(
                {"instances": self.registry["drones"]}), encoding="utf-8")
            (run_dir / "manifest.json").write_text(json.dumps(
                {"fleet_count": 8, "enable_mission": False}), encoding="utf-8")
            session = {"run_id": RUN_ID, "run_dir": str(run_dir)}
            (Path(tmp) / "session.json").write_text(json.dumps(session), encoding="utf-8")
            loaded = proxy.fleet_registry(active_only=True)
            self.assertEqual(len(loaded["drones"]), 8)
            self.assertTrue(loaded["active_session"])
            self.assertEqual(loaded["run_id"], RUN_ID)
            (run_dir / "stop_requested").write_text("1", encoding="utf-8")
            stopped = proxy.fleet_registry(active_only=True)
            self.assertTrue(stopped["available"])
            self.assertFalse(stopped["active_session"])
            self.assertEqual(len(stopped["drones"]), 8)
            history = proxy.fleet_registry()
            self.assertTrue(history["available"])
            self.assertFalse(history["active_session"])

    def test_status_cache_isolated_and_one_failure_does_not_pollute_others(self):
        calls = []

        def fake_wsl(method, path, payload=None, timeout=6, **options):
            port = options.get("control_port", 8790)
            index = port - 8790
            calls.append(port)
            if index == 3:
                raise proxy.LiveControlError("bridge stopped", 503)
            return {"drone_id": DRONE_IDS[index], "run_id": RUN_ID,
                    "connected": True, "status_fresh": True,
                    "telemetry_fresh": True, "odom_fresh": True,
                    "status_age_s": 0.2, "server_time": time.time(),
                    "odom_seq": index + 1}

        with mock.patch.object(proxy, "_run_wsl", side_effect=fake_wsl):
            first = proxy.refresh_fleet_status(self.registry)
            self.assertEqual(first["fresh_count"], 7)
            self.assertEqual(first["stale_count"], 1)
            self.assertFalse(first["drones"][3]["connected"])
            self.assertTrue(all(row["drone_id"] == DRONE_IDS[i]
                                for i, row in enumerate(first["drones"])))
            self.assertEqual(len(calls), 8)

            # 第二轮：3 号恢复，0 号冻结；其他机仍保持各自身份和序号。
            def second_wsl(method, path, payload=None, timeout=6, **options):
                port = options.get("control_port", 8790)
                index = port - 8790
                if index == 0:
                    return {"drone_id": DRONE_IDS[0], "run_id": RUN_ID,
                            "connected": True, "status_fresh": False,
                            "telemetry_fresh": False, "status_age_s": 9.0,
                            "server_time": time.time()}
                return fake_wsl(method, path, payload, timeout, **options)

            with mock.patch.object(proxy, "_run_wsl", side_effect=second_wsl):
                second = proxy.refresh_fleet_status(self.registry)
            self.assertTrue(second["drones"][0]["status_stale"])
            self.assertFalse(second["drones"][0]["connected"])
            self.assertTrue(second["drones"][3]["status_stale"])
            self.assertEqual(second["drones"][1]["drone_id"], DRONE_IDS[1])
            self.assertNotEqual(second["drones"][0].get("odom_seq"),
                                second["drones"][1].get("odom_seq"))

    def test_status_rejects_cross_drone_and_wrong_run_identity(self):
        wrong_drone = {"drone_id": "uav_v2_00", "run_id": RUN_ID,
                       "connected": True, "status_fresh": True,
                       "telemetry_fresh": True}
        with mock.patch.object(proxy, "_run_wsl", return_value=wrong_drone):
            result = proxy.refresh_fleet_status(self.registry)
        self.assertEqual(result["fresh_count"], 0)
        self.assertTrue(all(row["status_stale"] for row in result["drones"]))
        self.assertEqual(proxy._fleet_status_cache, {})

        wrong_run = {"drone_id": DRONE_IDS[0], "run_id": "other_run",
                     "connected": True, "status_fresh": True,
                     "telemetry_fresh": True}
        with mock.patch.object(proxy, "_run_wsl", return_value=wrong_run):
            result = proxy.refresh_fleet_status(self.registry)
        self.assertTrue(result["drones"][0]["status_stale"])
        self.assertNotIn(DRONE_IDS[0], proxy._fleet_status_cache)

    def test_cached_status_age_marks_stale_without_cross_drone_copy(self):
        cached = {DRONE_IDS[0]: {"drone_id": DRONE_IDS[0], "armed": True,
                                 "_cached_at": time.time() - 20}}
        proxy._fleet_status_cache.update(cached)
        drone = self.registry["drones"][0]
        row = proxy._fleet_stale_row(drone, "timeout", cached[DRONE_IDS[0]])
        self.assertTrue(row["status_stale"])
        self.assertTrue(row["cached_status"]["cache_stale"])
        self.assertEqual(row["last_status"]["armed"], True)
        self.assertNotIn(DRONE_IDS[1], proxy._fleet_status_cache)

    def test_fleet_rtl_sends_once_per_drone_and_reports_failures(self):
        calls = []

        def fake_send(action, body, registry=None):
            calls.append((action, body["drone_id"], body["request_id"]))
            if body["drone_id"] == DRONE_IDS[4]:
                raise proxy.LiveControlError("timeout; query receipt", 504,
                                              request_id=body["request_id"],
                                              drone_id=body["drone_id"])
            return {"drone_id": body["drone_id"], "request_id": body["request_id"],
                    "status": "ACCEPTED_FOR_EXECUTION"}

        request_ids = {drone_id: f"fleet-rtl-shared-{i:02d}"
                       for i, drone_id in enumerate(DRONE_IDS)}
        with mock.patch.object(proxy, "send_command", side_effect=fake_send):
            result = proxy.fleet_rtl({"confirmation": "CONFIRM_RTL",
                                      "request_ids": request_ids}, self.registry)
        self.assertEqual(result["drone_count"], 8)
        self.assertEqual(result["accepted_count"], 7)
        self.assertEqual(result["failed_count"], 1)
        self.assertFalse(result["all_accepted"])
        self.assertEqual(len(calls), 8)
        self.assertEqual(len({call[1] for call in calls}), 8)
        self.assertTrue(all(call[0] == "rtl" for call in calls))
        failed = next(row for row in result["results"] if not row["ok"])
        self.assertEqual(failed["drone_id"], DRONE_IDS[4])
        self.assertEqual(failed["request_id"], request_ids[DRONE_IDS[4]])
        self.assertEqual(result["airborne_disarm"], "NOT_PROVIDED")

    def test_fleet_rtl_never_retries_a_timeout(self):
        calls = []

        def fake_wsl(*args, **kwargs):
            calls.append(1)
            raise proxy.LiveControlError("timeout", 504)

        with mock.patch.object(proxy, "_run_wsl", side_effect=fake_wsl):
            result = proxy.fleet_rtl({"confirmation": "CONFIRM_RTL"}, self.registry)
        self.assertEqual(len(calls), 8)
        self.assertEqual(result["failed_count"], 8)
        self.assertTrue(all(row["delivery"] == "SINGLE_POST_NO_AUTOMATIC_RETRY"
                            for row in result["results"]))

    def test_no_airborne_disarm_or_unknown_action(self):
        for body in (
            {"confirmation": "CONFIRM_RTL", "disarm": True},
            {"confirmation": "CONFIRM_RTL", "force_disarm": True},
            {"confirmation": "CONFIRM_RTL", "airborne_disarm": True},
        ):
            with self.subTest(body=body):
                with self.assertRaises(proxy.LiveControlError):
                    proxy.check_confirmation("rtl", body)
        with self.assertRaises(proxy.LiveControlError):
            proxy.send_command("disarm", {"drone_id": DRONE_IDS[0]})
        with self.assertRaises(proxy.LiveControlError):
            proxy.send_command("force_disarm", {"drone_id": DRONE_IDS[0]})

    def test_corrupt_active_fleet_registry_never_falls_back_to_single(self):
        broken = {"available": False, "active_session": False,
                  "fleet_session_present": True, "drones": [], "by_id": {}}
        with mock.patch.object(proxy, "fleet_registry", return_value=broken):
            with self.assertRaises(proxy.LiveControlError) as caught:
                proxy.send_command("rtl", {"request_id": "broken-fleet-001",
                                           "drone_id": "uav_live_01",
                                           "confirmation": "CONFIRM_RTL"})
            self.assertIn(caught.exception.status, {404, 409})
            with self.assertRaises(proxy.LiveControlError):
                proxy.request_status("broken-fleet-001")

    def test_legacy_single_entry_defaults_to_uav_live_01(self):
        empty = {"available": False, "active_session": False,
                 "drones": [], "by_id": {}, "run_id": None}
        with mock.patch.object(proxy, "fleet_registry", return_value=empty), \
             mock.patch.object(proxy, "prepared_start_payload", side_effect=lambda body: body), \
             mock.patch.object(proxy, "check_confirmation"):
            captured = {}

            def fake_wsl(method, path, payload=None, timeout=6, **kwargs):
                captured.update(payload)
                return {"status": "ACCEPTED_FOR_EXECUTION"}

            with mock.patch.object(proxy, "_run_wsl", side_effect=fake_wsl):
                result = proxy.send_command("rtl", {"request_id": "legacy-b2-0001"})
        self.assertEqual(captured["drone_id"], "uav_live_01")
        self.assertEqual(result["drone_id"], "uav_live_01")


if __name__ == "__main__":
    unittest.main()
