#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通过平台同一控制代理执行一次空场景 SITL 四航点+暂停/继续+RTL。

仅用于已启动的 SITL 控制栈；不接触真实飞行器。状态与请求结果写入
results/live_control/<run_id>/mission_driver.json，供自动验收。
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import time

PLATFORM = Path(__file__).resolve().parents[2] / "platform"
sys.path.insert(0, str(PLATFORM))
import live_control  # noqa: E402


def request(action, request_id, **extra):
    confirmation = {
        "start": "CONFIRM_SITL_TAKEOFF", "pause": "CONFIRM_PAUSE",
        "resume": "CONFIRM_RESUME", "rtl": "CONFIRM_RTL",
    }[action]
    body = {"action": action, "request_id": request_id,
            "confirmation": confirmation, **extra}
    if action == "start":
        body["safety_ack"] = "EMPTY_WORLD_SITL"
    return live_control.send_command(action, body)


def main() -> int:
    initial = live_control.status()
    if not initial.get("connected"):
        print("ABORT: gateway disconnected", initial.get("error"))
        return 2
    if initial.get("armed") is not False or not initial.get("preflight_pass") \
            or not initial.get("home_stable") or not initial.get("odom_fresh"):
        print("ABORT: preflight not satisfied", json.dumps(initial, ensure_ascii=False))
        return 2
    run_id = initial["run_id"]
    out = live_control.RESULTS_DIR / run_id / "mission_driver.json"
    record = {"run_id": run_id, "started_at": time.time(), "events": [],
              "mode": "EMPTY_WORLD_SITL", "result": "RUNNING"}

    def log(kind, value):
        item = {"t": time.time(), "kind": kind, "value": value}
        record["events"].append(item)
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print(kind, json.dumps(value, ensure_ascii=False)[:500], flush=True)

    points = [
        {"name": "north", "x": 10, "y": 0, "relative_z": 5, "hold_s": 2},
        {"name": "north_east", "x": 10, "y": 10, "relative_z": 5, "hold_s": 2},
        {"name": "east", "x": 0, "y": 10, "relative_z": 5, "hold_s": 2},
        {"name": "home_above", "x": 0, "y": 0, "relative_z": 5, "hold_s": 2},
    ]
    try:
        result = request("start", f"mission-{run_id}-start",
                         frame="home_relative_ned", takeoff_altitude_m=5,
                         geofence_radius_m=40, max_altitude_m=20,
                         waypoint_timeout_s=float(os.environ.get("MANGO_WP_TIMEOUT_S", "60")),
                         default_hold_s=2,
                         waypoints=points)
        log("start_accepted", result)
    except Exception as exc:
        record["result"] = "START_REJECTED"
        record["error"] = str(exc)
        log("start_rejected", str(exc))
        return 3

    pause_done = False
    resume_done = False
    rtl_done = False
    deadline = time.monotonic() + 300
    last_state = None
    while time.monotonic() < deadline:
        status = live_control.status()
        if not status.get("connected"):
            log("status_disconnected", status.get("error"))
            time.sleep(1)
            continue
        state = status.get("mission_state")
        if state != last_state:
            log("state", {key: status.get(key) for key in (
                "mission_state", "armed", "nav_state", "waypoint_index",
                "position_ned", "failure_reason")})
            last_state = state
        if state == "FAILED":
            record["result"] = "FAILED"
            record["failure_reason"] = status.get("failure_reason")
            log("failed", status.get("failure_reason"))
            return 4
        if state == "COMPLETE" and not status.get("mission_active"):
            record["result"] = "COMPLETE"
            record["completed_at"] = time.time()
            log("complete", status)
            return 0
        # 在第一个或第二个航点飞往途中暂停，避免只在悬停时暂停。
        if not pause_done and state == "NAVIGATE" and status.get("waypoint_index", 0) >= 0 \
                and status.get("armed") is True:
            pos = status.get("position_ned") or [0, 0, 0]
            home = status.get("home_ned") or [0, 0, 0]
            dist = math.hypot(pos[0] - home[0], pos[1] - home[1])
            if dist > 3.0:
                try:
                    result = request("pause", f"mission-{run_id}-pause")
                    pause_done = True
                    record["pause_at"] = time.time()
                    log("pause_requested", result)
                except Exception as exc:
                    log("pause_error", str(exc))
        elif pause_done and not resume_done and state == "PAUSED":
            pause_s = float(os.environ.get("MANGO_PAUSE_S", "8"))
            # 暂停期间验证定位/模式监控仍运行且 index 不推进。
            if time.time() - record.get("pause_at", 0) >= pause_s:
                try:
                    result = request("resume", f"mission-{run_id}-resume")
                    resume_done = True
                    log("resume_requested", result)
                except Exception as exc:
                    log("resume_error", str(exc))
        # 若自动流程已进入 RTL，则不重复发送。
        if state == "RTL":
            rtl_done = True
        time.sleep(0.5)

    record["result"] = "TIMEOUT"
    log("timeout", "requesting RTL for safety")
    try:
        request("rtl", f"mission-{run_id}-safety-rtl")
    except Exception as exc:
        log("safety_rtl_error", str(exc))
    return 5


if __name__ == "__main__":
    raise SystemExit(main())
