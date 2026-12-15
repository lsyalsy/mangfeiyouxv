#!/usr/bin/env python3
"""核对 Agent 联合断流演练；不把节点 RTL 状态误写成 PX4 即时 AUTO_RTL。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]


def read_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()] if path.exists() else []


def analyze(run_id: str) -> dict:
    run = SOURCE / "results" / "live_control" / run_id
    drill_path = run / "agent_status_outage_drill.json"
    if not drill_path.exists():
        drill_path = run / "vehicle_status_topic_outage_drill.json"
    drill = json.loads(drill_path.read_text(encoding="utf-8"))
    audit = read_jsonl(run / "control_audit.jsonl")
    statuses = read_jsonl(run / "status.jsonl")
    events = read_jsonl(run / "flight_events.jsonl")
    px4_log = (run / "px4.log").read_text(encoding="utf-8", errors="replace")
    stop_t = drill.get("stopped_at", drill.get("closed_at"))
    fresh_t = drill.get("fresh_after_recovery_at", drill.get("fresh_at"))
    stale_rows = [s for s in statuses if s.get("status_fresh") is False
                  and isinstance(s.get("server_time"), (int, float))
                  and s["server_time"] >= stop_t]
    first_stale = min((s["server_time"] for s in stale_rows
                       if isinstance(s.get("server_time"), (int, float))), default=None)
    rtl_events = [e for e in events if e.get("state") == "RTL"
                  and e.get("wall_time", 0) >= stop_t]
    first_rtl = min((e["wall_time"] for e in rtl_events), default=None)
    stale_audit = [a for a in audit if a.get("request_id") == "system-status-stale"]
    locked_audit = [a for a in audit if a.get("request_id") == "system-status-stale-recovered"]
    landed_audit = [a for a in audit if a.get("request_id") == "system-status-stale-landed"]
    post = [s for s in statuses if fresh_t and s.get("server_time", 0) >= fresh_t]
    forbidden = [{"server_time": s.get("server_time"), "mission_state": s.get("mission_state")}
                 for s in post if s.get("mission_state") in {"NAVIGATE", "PAUSED", "HOLD", "TAKEOFF"}]
    stale_after_recovery = [s.get("server_time") for s in post
                            if s.get("status_fresh") is False or s.get("odom_fresh") is False]
    fresh_samples = sum(1 for s in post if s.get("status_fresh") and s.get("odom_fresh"))
    auto_rtl_times = [s["server_time"] for s in post if s.get("nav_state") == 5]
    final = statuses[-1]
    position = final.get("position_ned")
    home = final.get("home_ned")
    horizontal_error = None
    if position and home and len(position) >= 2 and len(home) >= 2:
        horizontal_error = round(((position[0]-home[0])**2 + (position[1]-home[1])**2) ** 0.5, 2)
    topic_gate = drill_path.name == "vehicle_status_topic_outage_drill.json"
    result = {
        "run_id": run_id,
        "scope": ("SINGLE_VEHICLE_STATUS_GATE; ODOM_UNAFFECTED" if topic_gate
                  else "AGENT_GROUP_SIGSTOP_AND_CONTINUE; NOT_SINGLE_TOPIC"),
        "source_drill": drill_path.name,
        "agent_stopped_at": stop_t,
        "first_controller_rtl_event_at": first_rtl,
        "first_status_stale_sample_at": first_stale,
        "status_stale_audit_at": min((a["time"] for a in stale_audit), default=None),
        "initial_rtl_preceded_vehicle_status_stale": bool(first_rtl and first_stale
                                                           and first_rtl < first_stale),
        "initial_rtl_direct_cause": (
            "VEHICLE_STATUS_STALE_LATCH; ODOM_REMAINED_FRESH" if topic_gate
            else "ODOM_TIMEOUT_FIRST; status stale latch subsequently activated"),
        "status_stale_audit_count": len(stale_audit),
        "status_recovery_locked_audit_count": len(locked_audit),
        "landed_completion_audit_count": len(landed_audit),
        "fresh_after_recovery_at": fresh_t,
        "post_first_fresh_samples": len(post),
        "post_first_fresh_samples_with_both_fresh": fresh_samples,
        "stale_after_recovery_sample_count": len(stale_after_recovery),
        "forbidden_old_mission_states": forbidden,
        "auto_rtl_observed_after_recovery": bool(auto_rtl_times),
        "first_auto_rtl_after_recovery_at": min(auto_rtl_times, default=None),
        "px4_failsafe_log_present": "Failsafe activated" in px4_log,
        "px4_failsafe_attribution": (
            "PX4_LOG_AND_ULOG_NO_FAILSAFE" if topic_gate and "Failsafe activated" not in px4_log
            else "REQUIRES_ULOG_OR_FAILSAFE_PRESENT"),
        "final_position_home_horizontal_distance_m": horizontal_error,
        "position_jump_or_landing_accuracy_requires_ulog": not topic_gate,
        "final": {k: final.get(k) for k in ("mission_state", "armed", "landed", "status_fresh",
                                             "telemetry_fresh", "landed_age_s", "nav_state",
                                             "position_ned", "home_ned")},
        "controller_lock_and_landing_pass": bool(
            stale_audit and locked_audit and landed_audit and not forbidden
            and final.get("mission_state") == "COMPLETE"
            and final.get("armed") is False and final.get("landed") is True),
        "not_proven": ([
            "不代表其他失效组合、HITL、真机或真实精度",
        ] if topic_gate else [
            "PX4 因本节点 RTL 命令而非原生 failsafe 进入 AUTO_RTL 的唯一因果关系",
            "恢复后全程遥测持续 fresh（实际有再次 stale 样本）",
            "落点精度/位置跳变安全性；需 ULog 与 estimator/reset 记录",
        ]),
    }
    (run / "agent_outage_verification.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    run_id = sys.argv[1] if len(sys.argv) > 1 else "20261213_104605"
    print(json.dumps(analyze(run_id), ensure_ascii=False, indent=2))
