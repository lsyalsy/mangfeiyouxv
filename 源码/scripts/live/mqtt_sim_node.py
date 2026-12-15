#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布明确标记 SIMULATED 的环境遥测；不是实测传感器。"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
import time
import uuid

SOURCE = Path(__file__).resolve().parents[2]
DEPS = SOURCE / ".pydeps" / f"win-cp{sys.version_info.major}{sys.version_info.minor}"
if DEPS.is_dir():
    sys.path.insert(0, str(DEPS))
import paho.mqtt.client as mqtt  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18830)
    parser.add_argument("--device-id", default="MQTT-SIM-01")
    parser.add_argument("--token", default=os.environ.get("MANGO_DEVICE_TOKEN", ""))
    parser.add_argument("--token-file", default=str(SOURCE / "platform" / "runtime" / "mqtt_sim_token"))
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--mode", choices=["valid", "bad-token", "bad-payload", "unknown-device"],
                        default="valid")
    args = parser.parse_args()
    token = args.token
    if not token and Path(args.token_file).is_file():
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
    if args.mode == "bad-token":
        token = "wrong-token-for-negative-test"
    device_id = "MQTT-UNKNOWN-TEST" if args.mode == "unknown-device" else args.device_id
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"mango-sim-{uuid.uuid4().hex[:8]}", protocol=mqtt.MQTTv311)
    client.connect(args.host, args.port, keepalive=20)
    client.loop_start()
    topic = f"mango/sites/P01/devices/{device_id}/telemetry"
    try:
        for index in range(max(1, args.count)):
            payload = {
                "temperature": round(26.0 + math.sin(index / 4) * 0.8, 2),
                "humidity": round(68.0 + math.cos(index / 5) * 1.5, 2),
                "wind_speed": round(2.0 + abs(math.sin(index / 6)) * 0.7, 2),
                "battery": max(70, 96 - index // 10),
                "status": "SIMULATED_OK",
            }
            if args.mode == "bad-payload":
                payload["humidity"] = 999
            envelope = {
                "message_id": f"sim-{uuid.uuid4().hex}",
                "device_id": device_id,
                "token": token,
                "simulated": True,
                "payload": payload,
            }
            info = client.publish(topic, json.dumps(envelope, ensure_ascii=False), qos=1)
            info.wait_for_publish(timeout=5)
            if args.interval > 0:
                time.sleep(args.interval)
        print(f"published {args.count} messages mode={args.mode} device={device_id}")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
