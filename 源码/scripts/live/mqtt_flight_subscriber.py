#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读订阅飞行状态主题，保存少量样例用于验证。"""
import json
from pathlib import Path
import sys
import time

SOURCE = Path(__file__).resolve().parents[2]
DEPS = SOURCE / ".pydeps" / f"win-cp{sys.version_info.major}{sys.version_info.minor}"
if DEPS.is_dir():
    sys.path.insert(0, str(DEPS))
import paho.mqtt.client as mqtt

count_target = int(sys.argv[1]) if len(sys.argv) > 1 else 10
messages = []
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311)

def on_connect(c, u, f, rc, p=None):
    if rc == 0:
        c.subscribe("mango/sites/P01/flight/status", qos=0)

def on_message(c, u, msg):
    try:
        value = json.loads(msg.payload.decode("utf-8"))
        if value.get("schema") == "mango-live-flight-v1":
            messages.append(value)
    except ValueError:
        pass

client.on_connect = on_connect
client.on_message = on_message
client.connect("127.0.0.1", 18830, 20)
client.loop_start()
deadline = time.monotonic() + 12
while len(messages) < count_target and time.monotonic() < deadline:
    time.sleep(0.2)
client.loop_stop()
client.disconnect()
out = SOURCE / "results" / "live_control" / "mqtt_flight_status_samples.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps({"count": len(messages), "messages": messages},
                          ensure_ascii=False, indent=2), encoding="utf-8")
print(f"flight_status_messages={len(messages)} target={count_target}")
if messages:
    latest = messages[-1]
    print(json.dumps({k: latest.get(k) for k in ("mode", "armed", "landed", "mission_state", "run_id")}, ensure_ascii=False))
raise SystemExit(0 if len(messages) >= count_target else 1)
