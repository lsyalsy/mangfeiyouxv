#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通过平台同一白名单代理执行果园 SITL 任务并保存连续证据。

用法（Windows Python）：
  python run_orchard_mission.py --request-id orchard-verify-02-start
  python run_orchard_mission.py --pause-resume
  python run_orchard_mission.py --rtl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time

PLATFORM = Path(__file__).resolve().parents[2] / "platform"
sys.path.insert(0, str(PLATFORM))
import live_control  # noqa: E402


def request(action, request_id, mission_id=None):
    confirmation = {
        "start": "CONFIRM_SITL_TAKEOFF", "pause": "CONFIRM_PAUSE",
        "resume": "CONFIRM_RESUME", "rtl": "CONFIRM_RTL",
    }[action]
    body = {"action": action, "request_id": request_id,
            "confirmation": confirmation}
    if action == "start":
        body.update({"mission_id": mission_id, "safety_ack": "ORCHARD_SYNTHETIC_SITL"})
    return live_control.send_command(action, body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request-id", default=f"orchard-{int(time.time())}-start")
    parser.add_argument(
        "--mission-id", default=None,
        help="服务端白名单 mission_id；缺省保持旧 V1 行为",
    )
    parser.add_argument("--pause-resume", action="store_true")
    parser.add_argument("--rtl", action="store_true")
    parser.add_argument("--pause-after-s", type=float, default=0)
    parser.add_argument("--timeout-s", type=float, default=300)
    args = parser.parse_args()

    initial = live_control.status()
    if not initial.get("connected"):
        print("ABORT disconnected", initial.get("error")); return 2
    run_id = initial["run_id"]
    runtime_dir = live_control.SOURCE_DIR / "results" / "orchard_live" / run_id
    runtime_dir.mkdir(parents=True, exist_ok=True)
    out = runtime_dir / "mission_driver.json"
    record = {"run_id": run_id, "mode": "ORCHARD_SYNTHETIC_SITL",
              "started_at": time.time(), "events": [], "samples": [],
              "result": "RUNNING"}

    def save():
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    def log(kind, value):
        record["events"].append({"t": time.time(), "kind": kind, "value": value})
        print(kind, json.dumps(value, ensure_ascii=False)[:700], flush=True)
        save()

    if args.rtl:
        result = request("rtl", args.request_id)
        log("rtl_requested", result)
        return 0

    mission = live_control.orchard_mission(args.mission_id)
    if not mission.get("available"):
        print("ABORT mission unavailable", mission.get("error")); return 2
    mission_id = mission["mission"]["id"]
    if initial.get("mission_id") and initial["mission_id"] != mission_id:
        print("ABORT gateway mission mismatch", initial["mission_id"], mission_id)
        return 2
    mission_path = live_control.ORCHARD_MISSION_REGISTRY[mission_id]
    record["mission_sha256"] = hashlib.sha256(mission_path.read_bytes()).hexdigest()
    record["scene_binding"] = mission.get("mission", {}).get("scene_binding")
    record["acceptance_scope"] = mission.get("mission", {}).get("acceptance_scope")
    if initial.get("armed") is not False or not initial.get("preflight_pass") \
            or not initial.get("home_stable") or not initial.get("odom_fresh"):
        print("ABORT preflight", json.dumps(initial, ensure_ascii=False)); return 2

    try:
        result = request("start", args.request_id, mission_id)
        log("start_accepted", result)
    except Exception as exc:
        record["result"] = "START_REJECTED"; record["error"] = str(exc)
        log("start_rejected", str(exc)); return 3

    pause_done = False
    resume_done = False
    pause_at = None
    last_state = None
    last_sample = 0
    deadline = time.monotonic() + args.timeout_s
    while time.monotonic() < deadline:
        status = live_control.read_session() or live_control.status()
        now = time.time()
        if now - last_sample >= 0.5:
            sp = status.get("scene_pose") or {}
            record["samples"].append({
                "t": now, "state": status.get("mission_state"),
                "armed": status.get("armed"), "nav_state": status.get("nav_state"),
                "index": status.get("waypoint_index"),
                "east": sp.get("east_m"), "north": sp.get("north_m"),
                "up": sp.get("up_m"), "seq": status.get("odom_seq"),
                "position_ned": status.get("position_ned"),
            })
            last_sample = now
        state = status.get("mission_state")
        if state != last_state:
            log("state", {k: status.get(k) for k in (
                "mission_state", "armed", "nav_state", "waypoint_index",
                "position_ned", "failure_reason")})
            last_state = state
        if state == "FAILED":
            record["result"] = "FAILED"; record["failure_reason"] = status.get("failure_reason")
            log("failed", status.get("failure_reason")); return 4
        if state == "COMPLETE" and not status.get("mission_active"):
            # 状态机理论上只在 RTL 后 landed+disarmed 进入 COMPLETE；驱动
            # 仍独立核对当前快照，避免仅凭状态字符串出具飞行通过结论。
            if status.get("armed") is False and status.get("landed") is True:
                record["result"] = "COMPLETE_LANDED_DISARMED"
                record["completed_at"] = time.time()
                log("complete", {k: status.get(k) for k in (
                    "armed", "landed", "mission_state", "waypoint_index", "scene_pose")})
                save(); return 0
            record["result"] = "COMPLETE_BUT_LANDING_STATE_UNCONFIRMED"
            log("landing_unconfirmed", {k: status.get(k) for k in (
                "armed", "landed", "mission_state", "mission_active")})
            save(); return 6
        if args.pause_resume and not pause_done and state == "NAVIGATE" \
                and status.get("armed") is True:
            pos, home = status.get("position_ned"), status.get("home_ned")
            if pos and home and math.hypot(pos[0]-home[0], pos[1]-home[1]) > 8:
                result = request("pause", f"{args.request_id}-pause")
                pause_done = True; pause_at = time.time()
                log("pause_requested", result)
        elif pause_done and not resume_done and state == "PAUSED" and pause_at \
                and time.time() - pause_at >= 6:
            result = request("resume", f"{args.request_id}-resume")
            resume_done = True
            log("resume_requested", result)
        time.sleep(0.25)

    record["result"] = "TIMEOUT"; save()
    log("timeout", "sending safety RTL")
    try:
        request("rtl", f"{args.request_id}-safety-rtl")
    except Exception as exc:
        log("safety_rtl_error", str(exc))
    return 5


if __name__ == "__main__":
    raise SystemExit(main())
