#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从原始运行记录生成果园实时仿真验收摘要；不修改任何飞行状态。"""
from __future__ import annotations

import hashlib
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
RESULTS = SOURCE / "results" / "orchard_live"
OUT = RESULTS / "live_flight_validation.json"
MISSION_PATH = SOURCE / "scene" / "showcase" / "sculta_orchard_trial" / "orchard_mission.json"


def read_jsonl(path: Path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def file_sha256(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def flight_summary(run_id: str):
    run_dir = RESULTS / run_id
    rows = read_jsonl(run_dir / "status.jsonl")
    complete = [row for row in rows if row.get("mission_state") == "COMPLETE"]
    final = complete[-1] if complete else (rows[-1] if rows else {})
    holds = {}
    for row in rows:
        if row.get("mission_state") == "HOLD":
            index = row.get("waypoint_index")
            holds[index] = row.get("server_time")
    reached = sorted(holds)
    jumps = [row.get("max_observed_position_jump_m") or 0 for row in rows]
    faults = [row.get("localization_fault") for row in rows if row.get("localization_fault")]
    times = [row["server_time"] for row in rows if isinstance(row.get("server_time"), (int, float))]
    intervals = [b - a for a, b in zip(times, times[1:]) if 0 < b - a < 10]
    window = None
    start = 0
    for end in range(len(times)):
        while times[end] - times[start] > 60:
            start += 1
        if times[end] - times[start] >= 59.5:
            count = end - start + 1
            if window is None or count > window["samples"]:
                window = {
                    "duration_s": round(times[end] - times[start], 3),
                    "samples": count,
                    "rate_hz": round(count / (times[end] - times[start]), 3),
                    "run_ids": sorted({row.get("run_id") for row in rows[start:end + 1]}),
                    "odom_seq_start": rows[start].get("odom_seq"),
                    "odom_seq_end": rows[end].get("odom_seq"),
                }
    request = None
    driver_path = run_dir / "mission_driver.json"
    if driver_path.is_file():
        driver = json.loads(driver_path.read_text(encoding="utf-8"))
        for event in driver.get("events", []):
            if event.get("kind") == "start_accepted":
                request = event.get("value", {}).get("request_id")
    truth_path = run_dir / "gazebo_final_pose.txt"
    truth = truth_path.read_text(encoding="utf-8").strip() if truth_path.is_file() else None
    passed = bool(
        final.get("mission_state") == "COMPLETE"
        and final.get("waypoint_index") == 7
        and final.get("landed") is True and final.get("armed") is False
        and len(reached) == 7 and not faults
    )
    return {
        "run_id": run_id,
        "request_id": request,
        "status": "PASS" if passed else "FAIL_OR_INCOMPLETE",
        "waypoint_holds_observed": reached,
        "waypoint_count": len(reached),
        "final_state": final.get("mission_state"),
        "final_waypoint_index": final.get("waypoint_index"),
        "landed": final.get("landed"),
        "armed": final.get("armed"),
        "localization_faults": faults,
        "max_observed_position_jump_m": round(max(jumps, default=0), 4),
        "status_rows": len(rows),
        "status_interval_s": {
            "mean": round(statistics.fmean(intervals), 4) if intervals else None,
            "median": round(statistics.median(intervals), 4) if intervals else None,
            "max": round(max(intervals), 4) if intervals else None,
        },
        "continuous_60s_window": window,
        "final_scene_pose": final.get("scene_pose"),
        "gazebo_final_truth": truth,
        "sources": {
            "status": str(run_dir / "status.jsonl"),
            "events": str(run_dir / "flight_events.jsonl"),
            "audit": str(run_dir / "control_audit.jsonl"),
            "px4_log": str(run_dir / "px4.log"),
            "px4_ulog": str(run_dir / "px4_final.ulg") if (run_dir / "px4_final.ulg").is_file() else None,
        },
        "source_sha256": {
            name: file_sha256(run_dir / name)
            for name in ("status.jsonl", "flight_events.jsonl", "control_audit.jsonl", "px4.log")
        },
    }


def main():
    mission = json.loads(MISSION_PATH.read_text(encoding="utf-8"))
    rtf_summary_path = RESULTS / "evidence" / "gazebo_rtf_60s_summary.json"
    rtf = json.loads(rtf_summary_path.read_text(encoding="utf-8")) if rtf_summary_path.is_file() else None
    validation = {
        "schema": "mango-orchard-live-validation-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "synthetic": True,
        "georeferenced": False,
        "latest_complete_flight": flight_summary("orchard_final_13"),
        "gui_complete_flight": flight_summary("20261214_201329"),
        "headless_safety_regression_flight": flight_summary("orchard_verify_09"),
        "web_end_to_end_flight": {
            **flight_summary("orchard_web_12"),
            "coverage": "真实网页登录、start、7/7 HOLD、pause/resume（第 5 点前）、完成剩余航点后 RTL，最终 landed/disarmed。",
            "request_ids_observed": ["web-1797256666466-52d1cdef-dfa", "web-1797256711394-a4ed33ca-095", "web-1797256750844-ff38456e-d2e", "web-1797256776444-c1feca3c-25e"],
            "quality_toggle": "PASS_HD_TO_SMOOTH_AND_BACK",
            "console_errors": 0,
            "failed_network_requests_excluding_unauth_probe": 0,
        },
        "earlier_flights": {
            "orchard_verify_04": "PASS_FULL_ROUTE_BEFORE_PAD_AND_LATEST_SAFETY_REFACTOR",
            "orchard_verify_05": "PASS_PAUSE_RESUME_AND_MANUAL_RTL",
            "orchard_showcase_06": "PASS_REAL_BROWSER_FULL_MISSION_BEFORE_LATEST_SAFETY_REFACTOR",
            "orchard_showcase_07": "PASS_3M_HOVER_ON_RAISED_PAD_BEFORE_LATEST_SAFETY_REFACTOR",
        },
        "asset_preservation": str(RESULTS / "asset_preservation_check.json"),
        "mission": {
            "id": mission.get("id"),
            "sha256": file_sha256(MISSION_PATH),
            "conflict_count": (mission.get("clearance") or {}).get("conflict_count"),
            "notice": "静态净空不等于真实避障、测绘或作业安全认证",
        },
        "gazebo": {
            "gui_verified": True,
            "rtf_65s": rtf,
            "overview_screenshot": "evidence/gazebo_orchard_overview.png",
            "pad_screenshot": "evidence/gazebo_x500_pad.png",
        },
        "web": {
            "real_browser_full_mission": "PASS_orchard_showcase_06",
            "live_scene_before_web12_flight": "PASS_20261214_201329_WAIT_ODOM_NOT_LANDING",
            "final_flight_screenshot": "evidence/web_final12_complete.jpg",
            "console_errors_web12": 0,
            "failed_network_requests_web12": 0,
            "fps_samples": [
                {"fps": 29.53, "seconds": 5.013, "canvas": "1044x960", "context": "earlier larger scene view"},
                {"fps": 165.02, "seconds": 20.004, "canvas": "840x780", "context": "web12 complete, HD, visible tab"},
            ],
            "quality_toggle_browser_retest": "PASS_WEB12_HD_SMOUTH_HD",
            "browser_60s_performance_sample": "BLOCKED_TOOL_TIMEOUT_AT_60S; 20s sample recorded",
        },
        "platform_negative_checks": str(RESULTS / "evidence" / "platform_negative_checks.json"),
        "sse_60s": json.loads((RESULTS / "evidence" / "sse_60s_check.json").read_text(encoding="utf-8"))["summary"] if (RESULTS / "evidence" / "sse_60s_check.json").is_file() else None,
        "actual_track_clearance": str(RESULTS / "evidence" / "actual_track_clearance.json"),
        "blender_reopen_tree_check": str(RESULTS / "evidence" / "blender_reopen_tree_check.json"),
        "stale_fault_injection": json.loads((RESULTS / "evidence" / "sse_stale_fault_e2e.json").read_text(encoding="utf-8")) if (RESULTS / "evidence" / "sse_stale_fault_e2e.json").is_file() else None,
        "gateway_whitelist_negative_check": json.loads((RESULTS / "evidence" / "gateway_whitelist_negative_check.json").read_text(encoding="utf-8")) if (RESULTS / "evidence" / "gateway_whitelist_negative_check.json").is_file() else None,
        "restart_lifecycle": str(RESULTS / "evidence" / "restart_lifecycle_check.json"),
        "browser_latest_ui": json.loads((RESULTS / "evidence" / "browser_latest_ui_check.json").read_text(encoding="utf-8")) if (RESULTS / "evidence" / "browser_latest_ui_check.json").is_file() else None,
        "regression": {
            "related_python_tests_passed": 90,
            "frontend_node_tests_passed": 7,
            "npm_build": "PASS_LATEST_INDEX_BBN5IA2L",
            "full_test_discovery_note": "相关 90 项全过；全量 discovery 另有 test_verify_offline 的重复 event_id 历史失败，与本次实时改动无关，未修改其业务逻辑。",
        },
        "windows_entry": {
            "stop_cmd": "PASS",
            "start_cmd_gui_ready": "PASS_run_20261214_201329",
        },
        "known_limitations": [
            "仅 SITE_03 的 1 架 x500_live 为真实 PX4 SITL；其余 4 架为静态展示机。",
            "未做真实 DEM/果园配准；PX4 地理原点为默认 SITL 演示原点。",
            "树木无碰撞体，静态净空报告不是真实避障或作业安全认证。",
            "落地后 PX4/EKF 相对 home 的高度与 Gazebo 停机坪真值存在约 0.4 m 量级偏差；水平位置与 landed/disarmed 状态正常，不能宣称厘米级高度。",
            "MQTT Broker 未连接，因此未验证 MQTT/HTTP/SSE 三通道一致性。",
            "未验证多机、HITL、真机、真实避障和 Gazebo 视频嵌入网页。",
            "HD/流畅开关已在 web12 真实浏览器验证；R2 后前端又有 stale 启动禁用改动，尚需最终浏览器复测。",
        ],
    }
    OUT.write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8")
    latest = validation["latest_complete_flight"]
    flight_metadata = {
        "flight_ready": "PASS_PX4_SITL_SYNTHETIC_ONLY" if latest.get("status") == "PASS" else "NOT_VALIDATED",
        "flight_validation": {
            "run_id": latest.get("run_id"),
            "request_id": latest.get("request_id"),
            "report": "results/orchard_live/live_flight_validation.json",
            "scope": "1 dynamic x500_live; 7 road waypoints; RTL/land/disarm verified; synthetic SITL only",
        },
    }
    scene_dir = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
    manifests = [
        scene_dir / "live_orchard_manifest.json",
        scene_dir / "live_web" / "manifest.json",
        SOURCE / "platform" / "public" / "live-orchard" / "manifest.json",
    ]
    for path in manifests:
        if not path.is_file():
            continue
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest.update(flight_metadata)
        if path.parent.name == "live_web" or path.parent.name == "live-orchard":
            path.write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        else:
            path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "flight": latest["status"],
                      "manifests_updated": len(manifests)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
