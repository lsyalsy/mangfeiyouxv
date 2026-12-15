#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MQTT 主题、认证、校验、去重与脱敏测试；不依赖 Broker/MySQL。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1]
PLATFORM = SOURCE / "platform"
sys.path.insert(0, str(PLATFORM))

import mqtt_store  # noqa: E402

spec = importlib.util.spec_from_file_location("mqtt_bridge", PLATFORM / "mqtt_bridge.py")
bridge = importlib.util.module_from_spec(spec)
sys.modules["mqtt_bridge"] = bridge
spec.loader.exec_module(bridge)


class MqttValidationTests(unittest.TestCase):
    def envelope(self, **changes):
        value = {
            "token": "secret", "simulated": True, "message_id": "msg-1",
            "payload": {"temperature": 26.4, "humidity": 68.2,
                        "wind_speed": 2.1, "battery": 92},
        }
        value.update(changes)
        return json.dumps(value).encode()

    def test_valid_topic_and_fields(self):
        device, token, payload, message_id = bridge.TelemetryValidator.parse(
            "mango/sites/P01/devices/MQTT-SIM-01/telemetry", self.envelope())
        self.assertEqual(device, "MQTT-SIM-01")
        self.assertEqual(token, "secret")
        self.assertTrue(payload["simulated"])
        self.assertEqual(message_id, "msg-1")

    def test_invalid_topics_and_size(self):
        for topic in ("other/sites/P01/devices/A/telemetry",
                      "mango/sites/P01/devices/A/command",
                      "mango/sites/P01/devices/A/telemetry/extra"):
            with self.subTest(topic=topic):
                with self.assertRaises(ValueError):
                    bridge.TelemetryValidator.parse(topic, self.envelope())
        with self.assertRaises(ValueError):
            bridge.TelemetryValidator.parse(
                "mango/sites/P01/devices/A/telemetry", b" " * (16 * 1024 + 1))

    def test_bad_json_sim_flag_and_ranges(self):
        cases = [b"{bad", self.envelope(simulated=False),
                 self.envelope(payload={"humidity": 101}),
                 self.envelope(payload={"temperature": "26"}),
                 self.envelope(payload={}), self.envelope(payload={"battery": True})]
        for raw in cases:
            with self.subTest(raw=raw[:60]):
                with self.assertRaises(ValueError):
                    bridge.TelemetryValidator.parse(
                        "mango/sites/P01/devices/A/telemetry", raw)

    def test_authentication_and_dedup_in_isolated_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = (mqtt_store.DEVICES_PATH, mqtt_store.TELEMETRY_DIR,
                        mqtt_store.RUNTIME_DIR)
            mqtt_store.DEVICES_PATH = Path(tmp) / "devices.json"
            mqtt_store.TELEMETRY_DIR = Path(tmp) / "telemetry"
            mqtt_store.RUNTIME_DIR = Path(tmp)
            try:
                device, token, created = mqtt_store.ensure_sim_device("MQTT-TEST-01")
                self.assertTrue(created)
                self.assertIsNone(mqtt_store.authenticate("MQTT-TEST-01", "wrong"))
                self.assertIsNotNone(mqtt_store.authenticate("MQTT-TEST-01", token))
                first = mqtt_store.append_telemetry("MQTT-TEST-01", {"temperature": 26}, "id-1")
                duplicate = mqtt_store.append_telemetry("MQTT-TEST-01", {"temperature": 26}, "id-1")
                self.assertFalse(first["duplicate"])
                self.assertTrue(duplicate["duplicate"])
                rows = mqtt_store.recent_telemetry("MQTT-TEST-01")
                self.assertEqual(len(rows), 1)
                serialized = mqtt_store.DEVICES_PATH.read_text(encoding="utf-8")
                self.assertNotIn(token, serialized)
            finally:
                mqtt_store.DEVICES_PATH, mqtt_store.TELEMETRY_DIR, \
                    mqtt_store.RUNTIME_DIR = original


class MqttMysqlOutboxTests(unittest.TestCase):
    def test_failed_sync_is_retried_after_duplicate_without_local_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp) / "outbox.json"
            original_path = mqtt_store.MYSQL_OUTBOX_PATH
            mqtt_store.MYSQL_OUTBOX_PATH = outbox
            bridge_obj = object.__new__(bridge.MqttBridge)
            bridge_obj.mysql_synced = 0
            bridge_obj.mysql_pending = 0
            bridge_obj.mysql_last_error = ""
            bridge_obj._mysql_retry_after = 0.0
            payload = {"temperature": 26.0, "simulated": True}
            try:
                with mock.patch.object(mqtt_store, "mysql_sync_enabled", return_value=True):
                    first_id = mqtt_store.mysql_outbox_enqueue("MQTT-SIM-01", payload, "msg-1")
                    duplicate_id = mqtt_store.mysql_outbox_enqueue("MQTT-SIM-01", payload, "msg-1")
                    self.assertEqual(first_id, duplicate_id)
                    self.assertEqual(mqtt_store.mysql_outbox_count(), 1)

                    calls = []

                    def fail_once(device_id, row, message_id):
                        calls.append((device_id, message_id))
                        if len(calls) == 1:
                            raise ConnectionError("mysql unavailable")
                        return True

                    with mock.patch.object(bridge_obj, "persist_mysql", side_effect=fail_once):
                        bridge_obj.sync_outbox()
                        self.assertEqual(mqtt_store.mysql_outbox_count(), 1)
                        bridge_obj._mysql_retry_after = 0.0
                        bridge_obj.sync_outbox()
                    self.assertEqual(mqtt_store.mysql_outbox_count(), 0)
                    self.assertEqual(calls, [("MQTT-SIM-01", "msg-1")] * 2)
                    self.assertEqual(bridge_obj.mysql_synced, 1)
            finally:
                mqtt_store.MYSQL_OUTBOX_PATH = original_path

    def test_outbox_retention_cannot_drop_old_pending_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "outbox.json"
            original = mqtt_store.MYSQL_OUTBOX_PATH
            mqtt_store.MYSQL_OUTBOX_PATH = path
            try:
                mqtt_store._write_outbox([
                    {"outbox_id": "old-pending", "synced_at": None},
                    *[{"outbox_id": f"synced-{i}", "synced_at": time.time()}
                      for i in range(600)],
                ])
                pending = mqtt_store.mysql_outbox_pending(10)
                self.assertEqual([row["outbox_id"] for row in pending], ["old-pending"])
            finally:
                mqtt_store.MYSQL_OUTBOX_PATH = original

    def test_non_default_sim_device_cannot_overwrite_default_token_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            original = (mqtt_store.DEVICES_PATH, mqtt_store.RUNTIME_DIR)
            mqtt_store.DEVICES_PATH = runtime / "devices.json"
            mqtt_store.RUNTIME_DIR = runtime
            try:
                default, default_token, _ = mqtt_store.ensure_sim_device("MQTT-SIM-01")
                other, other_token, _ = mqtt_store.ensure_sim_device("MQTT-TEST-02")
                self.assertNotEqual(default_token, other_token)
                self.assertEqual((runtime / "mqtt_sim_token").read_text(), default_token)
                self.assertNotEqual((runtime / "mqtt_sim_token_MQTT-TEST-02").read_text(),
                                    default_token)
                # 再次初始化默认设备返回空 token，因为本机文件仍匹配。
                _, replay_token, created = mqtt_store.ensure_sim_device("MQTT-SIM-01")
                self.assertFalse(created)
                self.assertEqual(replay_token, "")
                self.assertIsNotNone(mqtt_store.authenticate("MQTT-SIM-01", default_token))
            finally:
                mqtt_store.DEVICES_PATH, mqtt_store.RUNTIME_DIR = original

    def test_source_root_import_and_device_id_contract(self):
        # 延迟导入路径已在模块导入时加入；无 MySQL 配置时不得因路径缺失
        # 报 ModuleNotFoundError（连接失败是另一类可重试错误）。
        self.assertIn(str(SOURCE), sys.path)
        source = (PLATFORM / "mqtt_bridge.py").read_text(encoding="utf-8")
        self.assertIn("WHERE id=%s", source)
        self.assertNotIn("WHERE name=%s", source)


if __name__ == "__main__":
    unittest.main()
