#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MQTT 环境遥测桥与只读飞行状态发布器。

订阅 mango/sites/P01/devices/+/telemetry；不订阅任何命令主题，也不导入
飞控节点。MQTT 故障不会影响 ROS Offboard 循环。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import threading
import time

PLATFORM_DIR = Path(__file__).resolve().parent
SOURCE_DIR = PLATFORM_DIR.parent
DEPS = SOURCE_DIR / ".pydeps" / f"win-cp{sys.version_info.major}{sys.version_info.minor}"
if DEPS.is_dir():
    sys.path.insert(0, str(DEPS))
# webplatform 位于源码根；无论从 platform/ 还是源码根启动都必须可导入。
sys.path.insert(0, str(SOURCE_DIR))
sys.path.insert(0, str(PLATFORM_DIR))

import paho.mqtt.client as mqtt  # noqa: E402
import mqtt_store  # noqa: E402

TOPIC_RE = "mango/sites/P01/devices/+/telemetry"
FLIGHT_TOPIC = "mango/sites/P01/flight/status"
MAX_PAYLOAD = 16 * 1024
FIELD_RANGES = {
    "temperature": (-40.0, 80.0),
    "humidity": (0.0, 100.0),
    "wind_speed": (0.0, 75.0),
    "battery": (0.0, 100.0),
}


class TelemetryValidator:
    @staticmethod
    def parse(topic: str, raw: bytes) -> tuple[str, str, dict, str | None]:
        parts = topic.split("/")
        if len(parts) != 6 or parts[:3] != ["mango", "sites", "P01"] \
                or parts[3] != "devices" or parts[5] != "telemetry":
            raise ValueError("非法主题")
        device_id = parts[4]
        if len(raw) > MAX_PAYLOAD:
            raise ValueError("载荷超过 16 KB")
        try:
            envelope = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("载荷不是 UTF-8 JSON") from exc
        if not isinstance(envelope, dict):
            raise ValueError("JSON 顶层必须是对象")
        token = envelope.get("token", "")
        message_id = str(envelope.get("message_id") or "")[:100] or None
        if envelope.get("simulated") is not True:
            raise ValueError("模拟节点消息必须显式 simulated=true；真实设备需另行登记")
        payload = envelope.get("payload", envelope.get("data"))
        if payload is None:
            payload = {key: envelope[key] for key in FIELD_RANGES if key in envelope}
        if not isinstance(payload, dict) or not payload:
            raise ValueError("payload 必须是非空对象")
        clean = {}
        for key, value in payload.items():
            if key in FIELD_RANGES:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{key} 必须是数值")
                value = float(value)
                low, high = FIELD_RANGES[key]
                if not math.isfinite(value) or not low <= value <= high:
                    raise ValueError(f"{key} 超出范围 {low}~{high}")
                clean[key] = value
            elif key in {"status", "firmware", "rssi"}:
                clean[key] = str(value)[:100] if key != "rssi" else int(value)
        if not clean:
            raise ValueError("没有可接受的遥测字段")
        clean["simulated"] = True
        clean["source"] = "MQTT_SIMULATED_NODE"
        return device_id, token, clean, message_id


class MqttBridge:
    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.accepted = 0
        self.rejected = 0
        self.duplicates = 0
        self.mysql_synced = 0
        self.mysql_pending = 0
        self.mysql_last_error = ""
        self._mysql_retry_after = 0.0
        self.last_error = ""
        self.last_message_at = None
        self.devices = {}
        self.connected = False
        self.stop_event = threading.Event()
        self._last_heartbeat = 0.0
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"mango-bridge-{int(time.time())}",
                                  protocol=mqtt.MQTTv311)
        self.client.reconnect_delay_set(min_delay=1, max_delay=15)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self._lock = threading.RLock()

    def publish_flight_loop(self):
        last_payload = ""
        while not self.stop_event.is_set():
            try:
                path = mqtt_store.RUNTIME_DIR / "live_flight_session.json"
                payload = json.loads(path.read_text(encoding="utf-8"))
                # 只发布明确来自当前网关的缓存；是否新鲜由消息字段保留。
                if payload.get("schema") == "mango-live-flight-v1":
                    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                                         sort_keys=True)
                    if encoded != last_payload and self.connected:
                        info = self.client.publish(FLIGHT_TOPIC, encoded, qos=0, retain=False)
                        if info.rc == mqtt.MQTT_ERR_SUCCESS:
                            last_payload = encoded
            except (OSError, ValueError, TypeError):
                pass
            self.stop_event.wait(0.5)

    def persist_mysql(self, device_id: str, payload: dict, message_id: str | None):
        """可选中心库同步；失败只记录，不影响本地 spool。

        成功返回 True；中心库无对应设备或暂不可用返回 False。调用方把失败
        记录放入持久化 outbox，后续重复消息/后台重试均可补写，不会因本地
        JSONL 已去重而永久丢失中心库同步机会。
        """
        if not mqtt_store.mysql_sync_enabled():
            return False
        # 延迟导入，避免未配置数据库时影响纯 MQTT 联调。
        from webplatform.db import MySQLConfig, connect, transaction
        from webplatform.auth import iso_now
        config = MySQLConfig.from_env()
        conn = connect(config)
        try:
            with transaction(conn):
                with conn.cursor() as cursor:
                    # 必须按稳定设备 ID 匹配，不能按可能重复的显示名称匹配。
                    cursor.execute("SELECT id FROM device WHERE id=%s", (device_id,))
                    if not cursor.fetchone():
                        raise ValueError("设备 ID 未在 MySQL 登记")
                    if message_id:
                        cursor.execute("SELECT id FROM telemetry WHERE device_id=%s AND source_key=%s",
                                       (device_id, message_id))
                        if cursor.fetchone():
                            return True
                    cursor.execute(
                        "INSERT INTO telemetry (device_id,received_at,remote,payload_json,source_key) "
                        "VALUES (%s,%s,'mqtt-local',%s,%s)",
                        (device_id, iso_now(), json.dumps(payload, ensure_ascii=False), message_id),
                    )
                    latest = {k: payload[k] for k in FIELD_RANGES if k in payload}
                    cursor.execute(
                        "UPDATE device SET last_seen_at=%s,telemetry_count=telemetry_count+1,"
                        "latest_json=%s,adapter_status='MQTT_BRIDGE_CONNECTED' WHERE id=%s",
                        (iso_now(), json.dumps(latest, ensure_ascii=False), device_id),
                    )
            return True
        finally:
            conn.close()

    def sync_outbox(self, limit: int = 20):
        if not mqtt_store.mysql_sync_enabled() or time.monotonic() < self._mysql_retry_after:
            return
        pending = mqtt_store.mysql_outbox_pending(limit)
        succeeded = []
        for item in pending:
            try:
                if self.persist_mysql(item["device_id"], item["payload"],
                                      item.get("message_id")):
                    succeeded.append(item["outbox_id"])
                    self.mysql_last_error = ""
            except Exception as exc:
                self.mysql_last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                self._mysql_retry_after = time.monotonic() + 10
                break
        if succeeded:
            mqtt_store.mysql_outbox_mark_synced(succeeded)
            self.mysql_synced += len(succeeded)
        self.mysql_pending = mqtt_store.mysql_outbox_count()

    def on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = reason_code == 0
        if self.connected:
            client.subscribe(TOPIC_RE, qos=1)
            self.last_error = ""
        self.write_state()

    def on_disconnect(self, client, userdata, *args, **kwargs):
        self.connected = False
        self.write_state()

    def on_message(self, client, userdata, message):
        try:
            device_id, token, payload, message_id = TelemetryValidator.parse(
                message.topic, message.payload)
            device = mqtt_store.authenticate(device_id, token)
            if device is None:
                raise PermissionError("设备不存在、未启用或 Token 无效")
            result = mqtt_store.append_telemetry(device_id, payload, message_id)
            if result.get("duplicate"):
                with self._lock:
                    self.duplicates += 1
            if mqtt_store.mysql_sync_enabled():
                # 无论是否本地重复，都确保中心库有待同步项；outbox 自身按
                # device_id+message_id 去重，因此 QoS1 重放不会重复入队。
                mqtt_store.mysql_outbox_enqueue(device_id, payload, message_id)
                try:
                    self.sync_outbox(limit=10)
                except Exception as exc:
                    self.mysql_last_error = type(exc).__name__
            if not result.get("duplicate"):
                with self._lock:
                    self.accepted += 1
                    self.last_message_at = time.time()
                    self.devices[device_id] = {
                        "online": True, "last_message_at": self.last_message_at,
                        "last_payload": payload, "simulated": True,
                    }
            self.last_error = ""
        except Exception as exc:
            with self._lock:
                self.rejected += 1
                self.last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
        self.write_state()

    def write_state(self):
        with self._lock:
            mqtt_store.write_state({
                "configured": True,
                "broker": f"{self.host}:{self.port}",
                "connected": self.connected,
                "subscription": TOPIC_RE,
                "flight_topic": FLIGHT_TOPIC,
                "flight_read_only": True,
                "accepted": self.accepted,
                "rejected": self.rejected,
                "duplicates": self.duplicates,
                "last_message_at": self.last_message_at,
                "last_error": self.last_error,
                "devices": self.devices,
                "storage": "LOCAL_JSONL+MYSQL_OUTBOX" if mqtt_store.mysql_sync_enabled()
                else "LOCAL_JSONL",
                "mysql_sync_enabled": mqtt_store.mysql_sync_enabled(),
                "mysql_synced": self.mysql_synced,
                "mysql_pending": mqtt_store.mysql_outbox_count()
                if mqtt_store.mysql_sync_enabled() else 0,
                "mysql_last_error": self.mysql_last_error,
            })

    def run(self, seconds: float | None = None):
        self.client.connect(self.host, self.port, keepalive=20)
        self.client.loop_start()
        publisher = threading.Thread(target=self.publish_flight_loop,
                                     name="mqtt-flight-publish", daemon=True)
        publisher.start()
        started = time.monotonic()
        try:
            while not self.stop_event.is_set():
                if seconds is not None and time.monotonic() - started >= seconds:
                    break
                self.sync_outbox(limit=20)
                if time.monotonic() - self._last_heartbeat >= 5:
                    self._last_heartbeat = time.monotonic()
                    self.write_state()
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop_event.set()
            self.client.loop_stop()
            self.client.disconnect()
            self.connected = False
            self.write_state()


def main():
    parser = argparse.ArgumentParser(description="本机 MQTT 遥测桥（无飞行命令入口）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18830)
    parser.add_argument("--run-seconds", type=float, default=None)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("仅允许回环地址")
    bridge = MqttBridge(args.host, args.port)
    bridge.run(args.run_seconds)


if __name__ == "__main__":
    main()
