#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""空场景 SITL：NAVIGATE 中暂停自有 Agent 组，验证状态断流与 RTL 锁存。

不是单 VehicleStatus 话题注入：Agent 暂停会同时中断 status/odom/landed 等
DDS 传输。脚本只操作 agent.pid 对应进程组，finally 中尝试恢复。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[2] / "platform"
sys.path.insert(0, str(PLATFORM))
import live_control  # noqa: E402

_fault_script_win = live_control.SOURCE_DIR / "scripts" / "live" / "agent_process_fault.sh"
_drive = _fault_script_win.as_posix()[0].lower()
FAULT_SCRIPT = f"/mnt/{_drive}/{_fault_script_win.as_posix()[3:]}"
WSL = ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "mango", "--", "bash"]


def request(action: str, request_id: str) -> dict:
    body = {
        "request_id": request_id,
        "confirmation": {"start": "CONFIRM_SITL_TAKEOFF", "rtl": "CONFIRM_RTL"}[action],
    }
    if action == "start":
        body.update({
            "safety_ack": "EMPTY_WORLD_SITL",
            "frame": "home_relative_ned", "takeoff_altitude_m": 5,
            "geofence_radius_m": 40, "max_altitude_m": 20,
            "waypoint_timeout_s": 60, "default_hold_s": 2,
            "waypoints": [
                {"name": "north", "x": 10, "y": 0, "relative_z": 5, "hold_s": 2},
                {"name": "north_east", "x": 10, "y": 10, "relative_z": 5, "hold_s": 2},
                {"name": "east", "x": 0, "y": 10, "relative_z": 5, "hold_s": 2},
                {"name": "home_above", "x": 0, "y": 0, "relative_z": 5, "hold_s": 2},
            ],
        })
    return live_control.send_command(action, body)


def agent_fault(action: str, run_id: str) -> None:
    completed = subprocess.run(
        [*WSL, str(FAULT_SCRIPT), action, run_id], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if completed.returncode:
        raise RuntimeError(f"agent {action} failed: {completed.stdout} {completed.stderr}")


def main() -> int:
    initial = live_control.status()
    if not initial.get("connected") or initial.get("armed") is not False \
            or initial.get("preflight_pass") is not True or not initial.get("home_stable"):
        print("ABORT_PREFLIGHT", json.dumps(initial, ensure_ascii=False)[:1200])
        return 2
    run_id = initial["run_id"]
    run_dir = live_control.RESULTS_DIR / run_id
    out = run_dir / "agent_status_outage_drill.json"
    record = {
        "run_id": run_id, "scope": "EMPTY_WORLD_SITL_ONLY; AGENT_PROCESS_GROUP_SIGSTOP",
        "limitation": "同时中断 VehicleStatus/odom/landed 等 DDS 传输，不是单 status 话题注入",
        "started_at": time.time(), "result": "RUNNING", "events": [],
        "post_recovery_states": [], "agent_resume_attempted": False,
        "agent_stop_attempted": False,
    }

    def save() -> None:
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    def log(kind: str, value) -> None:
        item = {"t": time.time(), "kind": kind, "value": value}
        record["events"].append(item)
        save()
        print(kind, json.dumps(value, ensure_ascii=False)[:700], flush=True)

    def snapshot(status: dict) -> dict:
        return {key: status.get(key) for key in (
            "connected", "status_fresh", "status_age_s", "odom_fresh", "odom_age_s",
            "telemetry_fresh", "armed", "nav_state", "nav_state_name", "failsafe",
            "landed", "landed_age_s", "mission_active", "mission_state",
            "waypoint_index", "failure_reason")}

    save()
    try:
        log("start", request("start", f"agent-outage-{run_id}-start"))
        ready_deadline = time.monotonic() + 120
        stopped = False
        resumed = False
        stale_observed = False
        fresh_after_recovery = False
        rtl_observed_after_recovery = False
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            status = live_control.status()
            if not status.get("connected"):
                log("control_disconnected", status.get("error"))
                time.sleep(0.5)
                continue
            snap = snapshot(status)
            state = status.get("mission_state")
            if not stopped:
                if state == "NAVIGATE" and status.get("waypoint_index") == 0:
                    record["agent_stop_attempted"] = True
                    save()
                    agent_fault("stop", run_id)
                    stopped = True
                    record["stopped_at"] = time.time()
                    log("agent_stopped", snap)
                elif state in {"RTL", "COMPLETE", "FAILED"}:
                    record["result"] = "MISSION_ENDED_BEFORE_FAULT_WINDOW"
                    log("abort_window_missed", snap)
                    return 3
                elif time.monotonic() > ready_deadline:
                    record["result"] = "NAVIGATE_WINDOW_TIMEOUT"
                    save()
                    return 4
            elif not resumed:
                if status.get("status_fresh") is False:
                    stale_observed = True
                    record["stale_observed_at"] = time.time()
                    log("stale_observed", snap)
                    # 给节点一个以上控制周期锁存 RTL，再恢复传输。
                    time.sleep(4)
                    agent_fault("resume", run_id)
                    resumed = True
                    record["resumed_at"] = time.time()
                    record["agent_resume_attempted"] = True
                    log("agent_resumed", snap)
            else:
                record["post_recovery_states"].append({"t": time.time(), **snap})
                if state in {"NAVIGATE", "PAUSED", "HOLD", "TAKEOFF"}:
                    record["result"] = "OLD_MISSION_RESUMED_FORBIDDEN"
                    log("forbidden_old_mission_state", snap)
                    return 5
                if state == "RTL":
                    rtl_observed_after_recovery = True
                if status.get("status_fresh") and status.get("odom_fresh"):
                    if not fresh_after_recovery:
                        fresh_after_recovery = True
                        record["fresh_after_recovery_at"] = time.time()
                        log("fresh_after_recovery", snap)
                if fresh_after_recovery and state == "COMPLETE" \
                        and status.get("armed") is False and status.get("landed") is True:
                    record["completed_at"] = time.time()
                    record["result"] = "PASS" if stale_observed and rtl_observed_after_recovery \
                        else "COMPLETE_BUT_RTL_OBSERVATION_INCOMPLETE"
                    log("complete", snap)
                    save()
                    return 0 if record["result"] == "PASS" else 6
                if state == "FAILED":
                    record["result"] = "FAILED_AFTER_RECOVERY"
                    log("failed_after_recovery", snap)
                    save()
                    return 7
            time.sleep(0.5)
        record["result"] = "TIMEOUT"
        save()
        return 8
    finally:
        if record.get("agent_stop_attempted") and not record.get("agent_resume_attempted"):
            try:
                agent_fault("resume", run_id)
                record["agent_resume_attempted"] = True
                record["emergency_resume_at"] = time.time()
                log("emergency_agent_resume", {"ok": True})
            except Exception as exc:
                record["resume_error"] = str(exc)[:300]
                save()
                print("EMERGENCY_RESUME_FAILED", str(exc), flush=True)
        if record.get("result") != "PASS" and any(e["kind"] == "start" for e in record["events"]):
            try:
                current = live_control.status()
                if current.get("armed") is True or current.get("mission_active"):
                    safety = request("rtl", f"agent-outage-{run_id}-safety-rtl")
                    record["safety_rtl"] = safety
                    log("abnormal_exit_safety_rtl", safety)
            except Exception as exc:
                record["safety_rtl_error"] = str(exc)[:300]
                save()
        save()


if __name__ == "__main__":
    raise SystemExit(main())
