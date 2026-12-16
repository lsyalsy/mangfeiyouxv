#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 status.jsonl / flight_events.jsonl 自动汇总一次实时 SITL 运行。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]


def read_jsonl(path):
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    except FileNotFoundError:
        pass
    return rows


def read_json_file(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def waypoint_hold_indexes(events, statuses):
    """HOLD 只由 NAVIGATE 到达判定后进入；事件与 2 Hz 状态样本可互为补充。"""
    indexes = set()
    for row in events:
        if row.get("state") == "HOLD" and isinstance(row.get("index"), int):
            indexes.add(row["index"])
    for row in statuses:
        if row.get("mission_state") == "HOLD" and isinstance(row.get("waypoint_index"), int):
            indexes.add(row["waypoint_index"])
    return indexes


def pause_timing(audit, statuses, preflight):
    """用已执行的 pause/resume 审计 wall_time 计算真实暂停时长。

    超时阈值取暂停时当前航点的 timeout_s；旧 preflight 没有逐点字段时回退
    到 config.waypoint_timeout_s。缺少任何基准时返回 None，禁止臆造 false。
    """
    rows = sorted(
        (row for row in audit if row.get("action") in {"pause", "resume"}
         and row.get("decision") == "executed"
         and isinstance(row.get("time"), (int, float))),
        key=lambda row: float(row["time"]),
    )
    points = preflight.get("waypoints") if isinstance(preflight, dict) else None
    if not isinstance(points, list):
        points = []
    default_timeout = None
    if isinstance(preflight, dict) and isinstance(preflight.get("config"), dict):
        value = preflight["config"].get("waypoint_timeout_s")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            default_timeout = float(value)

    intervals = []
    pending = None
    for row in rows:
        if row["action"] == "pause":
            pending = row
            continue
        if row["action"] == "resume" and pending is not None:
            started = float(pending["time"])
            ended = float(row["time"])
            duration = round(max(0.0, ended - started), 3)
            sample = None
            candidates = [s for s in statuses
                          if isinstance(s.get("server_time"), (int, float))]
            if candidates:
                sample = min(candidates,
                             key=lambda s: abs(float(s["server_time"]) - started))
                if abs(float(sample["server_time"]) - started) > 5.0:
                    sample = None
            index = sample.get("waypoint_index") if sample else None
            timeout = default_timeout
            if isinstance(index, int) and 0 <= index < len(points):
                point = points[index]
                if isinstance(point, dict) and isinstance(point.get("timeout_s"), (int, float)):
                    timeout = float(point["timeout_s"])
            intervals.append({
                "pause_request_id": pending.get("request_id"),
                "resume_request_id": row.get("request_id"),
                "started_at": started,
                "resumed_at": ended,
                "duration_s": duration,
                "waypoint_index": index,
                "original_timeout_s": timeout,
                "longer_than_timeout": duration > timeout if timeout else None,
                "longer_than_half_timeout": duration >= timeout / 2 if timeout else None,
            })
            pending = None
    known = [item for item in intervals if item["original_timeout_s"]]
    return {
        "completed_pauses": intervals,
        "max_pause_duration_s": max((item["duration_s"] for item in intervals), default=None),
        "long_pause_beyond_original_timeout": (
            any(item["longer_than_timeout"] for item in known) if known else None
        ),
        "pause_beyond_half_original_timeout": (
            any(item["longer_than_half_timeout"] for item in known) if known else None
        ),
        "timeout_comparison_available": bool(known),
    }


def build_summary(run_id: str, run: Path) -> dict:
    statuses = read_jsonl(run / "status.jsonl")
    events = read_jsonl(run / "flight_events.jsonl")
    audit = read_jsonl(run / "control_audit.jsonl")
    preflight = read_json_file(run / "preflight.json", {})
    stale_drill = read_json_file(run / "status_stale_drill.json", {})
    states = []
    for event in events:
        state = event.get("state")
        if state and (not states or states[-1] != state):
            states.append(state)
    def status_time(row, index):
        value = row.get("server_time")
        return float(value) if isinstance(value, (int, float)) else float(index)

    ordered_statuses = sorted(enumerate(statuses), key=lambda pair: status_time(pair[1], pair[0]))
    statuses = [row for _, row in ordered_statuses]
    final = statuses[-1] if statuses else {}
    freshness_fields = ("status_fresh", "telemetry_fresh", "landed_age_s")
    freshness_schema = "CURRENT" if any(key in final for key in freshness_fields) else "LEGACY_MISSING_FRESHNESS"
    # 只有显式 true 才能证明新鲜；缺失/None 是 unknown，绝不能默认 true。
    final_fresh = final.get("status_fresh") is True and final.get("telemetry_fresh") is True
    if isinstance(final.get("status_age_s"), (int, float)):
        final_fresh = final_fresh and 0 <= float(final["status_age_s"]) <= 3.0
    else:
        final_fresh = False
    landed_fresh = final.get("landed") is True
    landed_freshness_known = isinstance(final.get("landed_age_s"), (int, float))
    if landed_freshness_known:
        landed_fresh = landed_fresh and 0 <= float(final["landed_age_s"]) <= 3.0
    else:
        landed_fresh = False
    armed_true = any(row.get("armed") is True for row in statuses)
    offboard = any(row.get("nav_state") == 14 for row in statuses)
    auto_rtl = any(row.get("nav_state") == 5 for row in statuses)
    paused = "PAUSED" in states or any(
        row.get("action") == "pause" and row.get("decision") == "executed" for row in audit)
    resumed = any(e.get("event") == "resumed" for e in events) or any(
        row.get("action") == "resume" and row.get("decision") == "executed" for row in audit)
    wp_indexes = sorted({int(row.get("waypoint_index", 0)) for row in statuses
                         if isinstance(row.get("waypoint_index"), int)})
    hold_indexes = waypoint_hold_indexes(events, statuses)
    raw_landed_disarmed = final.get("mission_state") == "COMPLETE" \
        and final.get("armed") is False and final.get("landed") is True
    complete = raw_landed_disarmed and landed_fresh and final_fresh
    waypoint_count = final.get("waypoint_count")
    if not isinstance(waypoint_count, int):
        waypoint_count = len(preflight.get("waypoints_ned") or []) \
            if isinstance(preflight, dict) else 0
    final_index = final.get("waypoint_index")
    all_requested_waypoints_finished = (
        waypoint_count >= 4 and isinstance(final_index, int)
        and final_index == waypoint_count
    )
    requested_hold_indexes_complete = (
        waypoint_count >= 2
        and all(index in hold_indexes for index in range(waypoint_count))
    )
    rtl_sequence = auto_rtl and "RTL" in states
    four_waypoint_evidence = (
        all(index in hold_indexes for index in range(4))
        and all_requested_waypoints_finished and rtl_sequence and complete
    )
    approved_mission_id = preflight.get("approved_mission_id") or final.get("mission_id")
    orchard_run = bool(approved_mission_id or final.get("orchard"))
    event_times = [float(row["wall_time"]) for row in events
                   if isinstance(row.get("wall_time"), (int, float))]
    event_order_valid = bool(events) and len(event_times) == len(events) \
        and all(a <= b for a, b in zip(event_times, event_times[1:]))
    hold_wall_times = {}
    for row in events:
        if row.get("state") == "HOLD" and isinstance(row.get("index"), int):
            timestamp = row.get("wall_time", row.get("monotonic_s"))
            if isinstance(timestamp, (int, float)):
                hold_wall_times.setdefault(row["index"], []).append(float(timestamp))
    ordered_hold_times = [min(hold_wall_times[i]) for i in range(4) if i in hold_wall_times]
    hold_order_valid = len(ordered_hold_times) == 4 and all(
        a < b for a, b in zip(ordered_hold_times, ordered_hold_times[1:])
    )
    if not hold_wall_times and len(ordered_hold_times) == 0 and all(
            index in hold_indexes for index in range(4)):
        # 极旧证据若完全没有时间字段，只保留 HOLD 集合判定，并明确顺序
        # 不可独立复核；不能把“无时间戳”解释成顺序通过。
        hold_order_valid = False
    four_waypoint_evidence = four_waypoint_evidence and event_order_valid and hold_order_valid
    timing = pause_timing(audit, statuses, preflight)
    long_pause_check = timing.get("pause_beyond_half_original_timeout")
    summary = {
        "run_id": run_id,
        "evidence_scope": "ORCHARD_SYNTHETIC_SITL_ONLY" if orchard_run else "EMPTY_WORLD_PX4_SITL_ONLY",
        "approved_mission_id": approved_mission_id,
        "approved_mission_sha256": preflight.get("approved_mission_sha256"),
        "status_samples": len(statuses),
        "state_sequence": states,
        "observed": {
            "armed": armed_true,
            "offboard": offboard,
            "auto_rtl": auto_rtl,
            "paused": paused,
            "resumed": resumed,
            "waypoint_indexes": wp_indexes,
            "waypoint_hold_indexes": sorted(hold_indexes),
            "final_waypoint_index": final_index,
            "waypoint_count": waypoint_count,
            "all_requested_waypoints_finished": all_requested_waypoints_finished,
            "all_requested_hold_indexes_complete": requested_hold_indexes_complete,
            "landed_and_disarmed": complete,
            "raw_landed_and_disarmed": raw_landed_disarmed,
            "freshness_schema": freshness_schema,
            "final_status_fresh": True if final_fresh else (
                False if final.get("status_fresh") is False else "unknown"),
            "final_landed_fresh": True if landed_fresh else (
                False if "landed_age_s" in final else "unknown"),
            "landed_freshness_age_known": landed_freshness_known,
            "event_order_valid": event_order_valid,
            "hold_order_valid": hold_order_valid,
            "failsafe_seen": any(row.get("failsafe") for row in statuses),
        },
        "pause_timing": timing,
        "audit_request_ids": sorted({row.get("request_id") for row in audit
                                     if row.get("request_id")}),
        "final": {key: final.get(key) for key in (
            "armed", "landed", "nav_state", "mission_state", "position_ned",
            "home_ned", "failure_reason")},
        "manual_rtl_driver": (run / "manual_rtl_driver.json").exists(),
        "mission_driver": (run / "mission_driver.json").exists(),
        "notes": "自动生成；不代表 HITL、真机、果园航线、多机协同或真实精度。",
    }
    summary["checks"] = {
        "basic_arm_offboard_rtl_land": armed_true and offboard and auto_rtl and complete,
        "orchard_full_mission": bool(
            orchard_run and requested_hold_indexes_complete
            and all_requested_waypoints_finished and rtl_sequence and complete
            and event_order_valid),
        "four_waypoints": four_waypoint_evidence,
        "pause_and_resume": paused and resumed,
        "manual_rtl_request": any(
            row.get("action") == "rtl" and row.get("decision") == "executed"
            and not str(row.get("request_id", "")).startswith("system-")
            for row in audit),
        "no_failsafe_observed": not summary["observed"]["failsafe_seen"],
        "status_freshness_tested": bool(
            isinstance(stale_drill, dict) and stale_drill.get("result") == "PASS"),
        "long_pause_beyond_original_timeout": timing[
            "long_pause_beyond_original_timeout"],
        "pause_beyond_half_original_timeout": timing[
            "pause_beyond_half_original_timeout"],
    }
    summary["ac3_scope_pass"] = summary["checks"]["four_waypoints"] \
        and summary["checks"]["pause_and_resume"] and complete
    summary["ac3_legacy_observations_pass"] = bool(
        freshness_schema.startswith("LEGACY")
        and all(index in hold_indexes for index in range(4))
        and all_requested_waypoints_finished and rtl_sequence
        and raw_landed_disarmed and event_order_valid and hold_order_valid
        and summary["checks"]["pause_and_resume"])
    # AC-3 原文只要求“等待超过正常航点超时的一部分”，没有固定比例。
    # 单独给出 >=50% 与 >100% 两种严格证据；None=缺少可比较基准。
    summary["ac3_extended_pause_evidence_pass"] = bool(
        summary["ac3_scope_pass"] and long_pause_check is True)
    summary["ac3_longer_than_timeout_pass"] = bool(
        (summary["ac3_scope_pass"] or summary["ac3_legacy_observations_pass"])
        and timing.get("long_pause_beyond_original_timeout") is True)
    summary["ac4_manual_rtl_pass"] = summary["checks"]["manual_rtl_request"] \
        and (complete or (freshness_schema.startswith("LEGACY") and raw_landed_disarmed))
    # 兼容旧读取字段，但明确它只是基础流程，不是 AC-1~9 总验收。
    summary["pass_scope"] = summary["checks"]["basic_arm_offboard_rtl_land"]
    summary["acceptance_note"] = (
        "orchard_full_mission 仅表示该果园架次完成全部已批准航点/HOLD、RTL、"
        "新鲜落地与 disarm；不证明连续避障、四区作业或多机协同。"
        if orchard_run else
        "pass_scope 仅表示基础 Arm/Offboard/RTL/落地；AC-3/4/5/6/7/8 需查看 checks 与独立 review。"
    )
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run_id", nargs="?", default=None)
    args = parser.parse_args()
    root = SOURCE / "results" / "live_control"
    run_id = args.run_id or (root / "latest_run_id").read_text(encoding="utf-8").strip()
    run = root / run_id
    if not run.is_dir():
        raise SystemExit(f"运行目录不存在：{run}")
    summary = build_summary(run_id, run)
    path = run / "run_summary.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"SUMMARY={path}")


if __name__ == "__main__":
    main()
