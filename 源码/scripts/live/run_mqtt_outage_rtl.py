#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MQTT 飞行中停 Broker + 独立 WSL 控制链 RTL 演练（仅空场景 SITL）。

Broker 的停止/重启由调用方通过命令 ID 完成时，不使用全局 kill。
本脚本只负责等待飞行窗口、记录控制链证据并发送一次手动 RTL。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[2] / "platform"
sys.path.insert(0, str(PLATFORM))
import live_control  # noqa: E402


def request(action, request_id):
    return live_control.send_command(action, {
        "request_id": request_id,
        "confirmation": {"start": "CONFIRM_SITL_TAKEOFF", "rtl": "CONFIRM_RTL"}[action],
        **({"safety_ack": "EMPTY_WORLD_SITL",
            "frame": "home_relative_ned", "takeoff_altitude_m": 5,
            "geofence_radius_m": 40, "max_altitude_m": 20,
            "waypoint_timeout_s": 60, "default_hold_s": 2,
            "waypoints": [
                {"name": "north", "x": 10, "y": 0, "relative_z": 5, "hold_s": 2},
                {"name": "north_east", "x": 10, "y": 10, "relative_z": 5, "hold_s": 2},
                {"name": "east", "x": 0, "y": 10, "relative_z": 5, "hold_s": 2},
                {"name": "home_above", "x": 0, "y": 0, "relative_z": 5, "hold_s": 2},
            ]} if action == "start" else {}),
    })


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto-broker", action="store_true",
                        help="由本脚本启动/停止/重启自己的 Broker 子进程")
    args = parser.parse_args()
    broker_process = None
    if args.auto_broker:
        python = sys.executable
        broker_script = live_control.SOURCE_DIR / "scripts" / "live" / "start_mqtt_broker.py"
        broker_log = (live_control.RUNTIME_DIR / "mqtt_outage_broker.log").open("w", encoding="utf-8")
        broker_process = subprocess.Popen([python, str(broker_script)], stdout=broker_log,
                                          stderr=subprocess.STDOUT,
                                          creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))

        def ensure_broker_recovered():
            if broker_process.poll() is not None:
                return
            broker_process.terminate()
            try:
                broker_process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                broker_process.kill()

        atexit.register(ensure_broker_recovered)
        time.sleep(2)
    initial = live_control.status()
    if not initial.get("connected") or initial.get("armed") is not False \
            or initial.get("preflight_pass") is not True or not initial.get("home_stable"):
        print("ABORT_PREFLIGHT", json.dumps(initial, ensure_ascii=False)[:1200])
        return 2
    run_id = initial["run_id"]
    out = live_control.RESULTS_DIR / run_id / "mqtt_outage_rtl_drill.json"
    record = {"run_id": run_id, "mode": "EMPTY_WORLD_SITL", "started_at": time.time(),
              "result": "RUNNING", "events": [], "final_command_sent": False,
              "broker_was_stopped": bool(args.auto_broker)}

    def save():
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    def log(kind, value):
        record["events"].append({"t": time.time(), "kind": kind, "value": value})
        save()
        print(kind, json.dumps(value, ensure_ascii=False)[:500], flush=True)

    save()
    try:
        log("start", request("start", f"mqtt-outage-{run_id}-start"))
    except Exception as exc:
        record["result"] = "START_REJECTED"
        log("start_error", str(exc))
        return 3

    deadline = time.monotonic() + 150
    outage_deadline = time.monotonic() + 75
    rtl_sent = False
    while time.monotonic() < deadline:
        status = live_control.status()
        if not status.get("connected"):
            log("control_disconnected", status.get("error"))
            time.sleep(0.5)
            continue
        state = status.get("mission_state")
        if state == "FAILED":
            record["result"] = "FAILED"
            log("failed", status.get("failure_reason"))
            save()
            return 4
        if state == "COMPLETE" and not rtl_sent:
            record["result"] = "FLIGHT_ENDED_BEFORE_RTL"
            log("ended_before_manual_rtl", status.get("failure_reason"))
            save()
            return 4
        if not rtl_sent and record.get("outage_ready_at") \
                and time.time() - record["outage_ready_at"] >= 1.0:
            if args.auto_broker and broker_process is not None and broker_process.poll() is None:
                broker_process.terminate()
                try:
                    broker_process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    broker_process.kill()
                record["broker_stopped_at"] = time.time()
                log("broker_stopped_for_flight_outage", {"pid": broker_process.pid})
            # 停 Broker 后立即用独立 WSL 控制链读取状态并请求 RTL。
            before = {k: status.get(k) for k in (
                "connected", "status_fresh", "odom_fresh", "armed", "nav_state",
                "mission_state", "waypoint_index", "status_age_s")}
            log("before_rtl_during_outage", before)
            if not before["status_fresh"] or not before["odom_fresh"]:
                record["result"] = "CONTROL_NOT_FRESH_DURING_OUTAGE"
                save()
                return 5
            result = request("rtl", f"mqtt-outage-{run_id}-rtl")
            record["final_command_sent"] = True
            rtl_sent = True
            log("manual_rtl_sent", result)
        if state == "NAVIGATE" and not rtl_sent and not record.get("outage_ready_at"):
            record["outage_ready_at"] = time.time()
            log("outage_ready", {"mission_state": state,
                                 "waypoint_index": status.get("waypoint_index")})
        if not rtl_sent and time.monotonic() > outage_deadline:
            record["result"] = "TIMING_WINDOW_MISSED"
            log("timing_timeout", "未在飞行窗口内收到 .rtl 触发文件")
            try:
                request("rtl", f"mqtt-outage-{run_id}-safety-rtl")
            except Exception:
                pass
            save()
            return 6
        if rtl_sent and status.get("mission_state") == "COMPLETE" \
                and status.get("armed") is False and status.get("landed") is True:
            record["result"] = "RTL_LANDED_DISARMED"
            record["completed_at"] = time.time()
            log("complete", {k: status.get(k) for k in (
                "armed", "landed", "nav_state", "mission_state", "status_fresh")})
            if args.auto_broker:
                broker_script = live_control.SOURCE_DIR / "scripts" / "live" / "start_mqtt_broker.py"
                recovery_log = (live_control.RUNTIME_DIR / "mqtt_outage_broker_recovery.log").open("w", encoding="utf-8")
                recovered = subprocess.Popen(
                    [sys.executable, str(broker_script)], stdout=recovery_log,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
                record["recovered_broker_pid"] = recovered.pid
                time.sleep(4)
                sim_script = live_control.SOURCE_DIR / "scripts" / "live" / "mqtt_sim_node.py"
                published = subprocess.run(
                    [sys.executable, str(sim_script), "--count", "5", "--interval", "0.2"],
                    capture_output=True, text=True, encoding="utf-8", timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                record["recovery_publish_exit"] = published.returncode
                log("broker_recovered_and_messages_published", {
                    "returncode": published.returncode,
                    "output": (published.stdout or published.stderr or "")[-300:]})
                before_count = live_control.mqtt_status().get("accepted", 0)
                time.sleep(1)
                after = live_control.mqtt_status()
                record["mqtt_after_recovery"] = {
                    "connected": after.get("connected"),
                    "accepted": after.get("accepted"),
                    "rejected": after.get("rejected"),
                    "before_recovery_accepted": before_count,
                }
                record["result"] = "PASS" if after.get("connected") and published.returncode == 0 \
                    else "RTL_PASS_MQTT_RECOVERY_FAIL"
            save()
            return 0 if record["result"] == "PASS" else 8
        time.sleep(0.25)
    record["result"] = "TIMEOUT"
    save()
    return 7


if __name__ == "__main__":
    raise SystemExit(main())
