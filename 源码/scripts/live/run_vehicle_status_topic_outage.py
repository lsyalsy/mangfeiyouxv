#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""仅阻断 VehicleStatus gate 的空场景 SITL 演练；odom/setpoint 不经过 gate。"""
from __future__ import annotations

import json
import time

from run_agent_status_outage import request, live_control  # noqa: E402


def snapshot(status: dict) -> dict:
    return {key: status.get(key) for key in (
        "connected", "status_fresh", "status_age_s", "odom_fresh", "odom_age_s",
        "telemetry_fresh", "armed", "nav_state", "nav_state_name", "failsafe",
        "landed", "landed_age_s", "mission_active", "mission_state",
        "waypoint_index", "failure_reason")}


def set_gate(run_dir, value: str) -> None:
    (run_dir / "status_gate.txt").write_text(value + "\n", encoding="utf-8")


def main() -> int:
    initial = live_control.status()
    if not initial.get("connected") or initial.get("armed") is not False \
            or initial.get("preflight_pass") is True or not initial.get("home_stable"):
        # gate 启动初期可能尚未收到 status，因此 preflight_pass 允许等待；
        # 但 armed=false、home/odom 与连通性必须先满足。
        if not (initial.get("connected") and initial.get("armed") is False
                and initial.get("home_stable")):
            print("ABORT_PREFLIGHT", json.dumps(initial, ensure_ascii=False)[:1200])
            return 2
    run_id = initial["run_id"]
    run_dir = live_control.RESULTS_DIR / run_id
    gate_file = run_dir / "status_gate.txt"
    if not gate_file.exists():
        print("ABORT: MANGO_STATUS_GATE=1 status_gate.txt missing")
        return 2
    for _ in range(20):
        current = live_control.status()
        if current.get("preflight_pass") is True and current.get("status_fresh"):
            break
        time.sleep(1)
    else:
        print("ABORT: gated VehicleStatus never became fresh")
        return 2

    out = run_dir / "vehicle_status_topic_outage_drill.json"
    record = {"run_id": run_id, "scope": "SINGLE_VEHICLE_STATUS_GATE; ODOM_UNAFFECTED",
              "started_at": time.time(), "result": "RUNNING", "events": [],
              "post_recovery_states": []}

    def save():
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    def log(kind, value):
        record["events"].append({"t": time.time(), "kind": kind, "value": value})
        save()
        print(kind, json.dumps(value, ensure_ascii=False)[:650], flush=True)

    try:
        log("start", request("start", f"status-topic-outage-{run_id}-start"))
        deadline = time.monotonic() + 180
        closed = resumed = stale = fresh = False
        rtl_seen = False
        while time.monotonic() < deadline:
            status = live_control.status()
            if not status.get("connected"):
                time.sleep(0.3)
                continue
            snap = snapshot(status)
            state = status.get("mission_state")
            if not closed:
                if state == "NAVIGATE" and status.get("waypoint_index") == 0:
                    set_gate(run_dir, "CLOSED")
                    closed = True
                    record["closed_at"] = time.time()
                    log("status_gate_closed", snap)
                elif state in {"RTL", "COMPLETE", "FAILED"}:
                    record["result"] = "WINDOW_MISSED"
                    save()
                    return 3
            elif not resumed:
                if status.get("status_fresh") is False:
                    stale = True
                    record["stale_at"] = time.time()
                    log("status_stale_with_odom", snap)
                    if status.get("odom_fresh") is False:
                        record["odom_not_independent"] = True
                    time.sleep(4)
                    set_gate(run_dir, "OPEN")
                    resumed = True
                    record["opened_at"] = time.time()
                    log("status_gate_opened", snap)
            else:
                record["post_recovery_states"].append({"t": time.time(), **snap})
                if state in {"NAVIGATE", "PAUSED", "HOLD", "TAKEOFF"}:
                    record["result"] = "OLD_MISSION_RESUMED_FORBIDDEN"
                    log("forbidden_old_state", snap)
                    return 4
                if state == "RTL":
                    rtl_seen = True
                if status.get("status_fresh") and not fresh:
                    fresh = True
                    record["fresh_at"] = time.time()
                    log("status_recovered", snap)
                if fresh and state == "COMPLETE" and status.get("armed") is False \
                        and status.get("landed") is True:
                    record["result"] = "CONTROLLER_LOCK_PASS" if stale and rtl_seen else \
                        "COMPLETE_RTL_OBSERVATION_INCOMPLETE"
                    record["completed_at"] = time.time()
                    log("complete", snap)
                    save()
                    return 0 if record["result"] == "CONTROLLER_LOCK_PASS" else 5
                if state == "FAILED":
                    record["result"] = "FAILED"
                    log("failed", snap)
                    save()
                    return 6
            time.sleep(0.4)
        record["result"] = "TIMEOUT"
        save()
        return 7
    finally:
        try:
            set_gate(run_dir, "OPEN")
            record["gate_reopened_in_finally"] = True
        except OSError as exc:
            record["gate_reopen_error"] = str(exc)
        if record.get("result") not in {"CONTROLLER_LOCK_PASS"}:
            try:
                current = live_control.status()
                if current.get("armed") is True or current.get("mission_active"):
                    request("rtl", f"status-topic-outage-{run_id}-safety-rtl")
            except Exception as exc:
                record["safety_rtl_error"] = str(exc)[:200]
        save()


if __name__ == "__main__":
    raise SystemExit(main())
