#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成并静态校验独立的 V2 单机完整回归任务。

- 不修改历史 orchard_mission.json，不移动任何树位；
- 复用已验证的主路 7 点，仅作为新场景/SHA 绑定的回归基线；
- 用 C1 连续保守树包络做起飞前航线检查，不声称已接入机载避障；
- 输出任务与可复算证据，不发送 MAVLink、不 Arm、不起飞。
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import sys
import time

SOURCE = Path(__file__).resolve().parents[2]
SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
WEB = SCENE / "live_web"
EVIDENCE = SOURCE / "results" / "orchard_live" / "evidence"
OLD_MISSION = SCENE / "orchard_mission.json"
NEW_MISSION = SCENE / "orchard_mission_v2.json"
TREES = SCENE / "final_trees.csv"
LAYOUT = WEB / "drone_layout_v2.json"
PATHS = WEB / "paths_v2.json"
TERRAIN = WEB / "terrain_full.json"
EXPECTED_OLD_SHA = "6380a9465bd8d67161a14dca8c895093be4231fe729d4743a63ac486cb71f541"
MISSION_ID = "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE"

sys.path.insert(0, str(SOURCE / "ros2_ws" / "src" / "mango_bridge"))
from mango_bridge import collision_guard  # noqa: E402
from mango_bridge.control_logic import validate_start_request  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    return path.relative_to(SOURCE).as_posix()


def main() -> int:
    old_sha_before = sha256(OLD_MISSION)
    if old_sha_before != EXPECTED_OLD_SHA:
        raise SystemExit(f"历史任务 SHA 不符，拒绝生成：{old_sha_before}")
    old = json.loads(OLD_MISSION.read_text(encoding="utf-8"))
    layout = json.loads(LAYOUT.read_text(encoding="utf-8"))
    paths = json.loads(PATHS.read_text(encoding="utf-8"))
    terrain = json.loads(TERRAIN.read_text(encoding="utf-8"))

    if len(layout.get("zones", [])) != 4 or len(layout.get("drones", [])) != 8:
        raise SystemExit("layout_v2 必须包含 4 区/8 机")
    if len(paths.get("ribbons", [])) != 20:
        raise SystemExit("paths_v2 必须包含 20 条道路/步道")

    # 静态边界检查使用零 home；实际 home_ned 会在网关启动时再次校验，
    # 且 ensure_approved_start 会逐字段比较完整航点与配置。
    validated = validate_start_request(copy.deepcopy(old["start_request"]), (0, 0, 0))
    if len(validated["waypoints"]) != 7:
        raise SystemExit("基线必须包含 7 个航点")

    guard = collision_guard.CollisionGuard.from_csv(TREES)
    points = collision_guard.mission_route_points(old)
    assessment = guard.assess_path(points, include_series=False,
                                   segment_prefix="legacy_road_baseline")
    summary = assessment["summary"]
    if summary["safety_alert_child_count"] != 0:
        raise SystemExit(
            f"连续保守包络发现 {summary['safety_alert_child_count']} 个告警子段，拒绝放行"
        )
    old_conflicts = int(old.get("clearance", {}).get("conflict_count", -1))
    if old_conflicts != 0:
        raise SystemExit(f"历史净空报告存在 {old_conflicts} 个冲突")

    start_request = copy.deepcopy(old["start_request"])
    waypoints_local = copy.deepcopy(old.get("waypoints_local", []))
    max_radius = max(
        math_hypot(w["x"], w["y"]) for w in start_request["waypoints"]
    )
    doc = {
        "schema": "mango-orchard-mission-v2",
        "id": MISSION_ID,
        "version": 2,
        "validated": True,
        "synthetic": True,
        "georeferenced": False,
        "notice": (
            "合成果园 SITL 完整回归基线；复用旧主路 7 点，不代表四区采摘/"
            "运输作业航线，不是真实 DEM、实测地块或避障安全认证。"
        ),
        "site_id": old["site_id"],
        "home_site": copy.deepcopy(old["home_site"]),
        "coordinate_frame": old["coordinate_frame"],
        "baseline": {
            "source_mission_id": old["id"],
            "source_mission_path": rel(OLD_MISSION),
            "source_mission_sha256": old_sha_before,
            "route_scope": "HISTORICAL_MAIN_ROAD_7_WAYPOINT_SINGLE_SITL_REGRESSION",
            "four_zone_work_mission": False,
        },
        "scene_binding": {
            "layout_v2": {"path": rel(LAYOUT), "sha256": sha256(LAYOUT),
                          "zones": 4, "pads": 8},
            "paths_v2": {"path": rel(PATHS), "sha256": sha256(PATHS),
                         "ribbons": 20},
            "terrain_full": {"path": rel(TERRAIN), "sha256": sha256(TERRAIN)},
            "trees_csv": {"path": rel(TREES), "sha256": sha256(TREES),
                          "count": len(guard.trees)},
        },
        "start_request": start_request,
        "summary": {
            "label": "SITE_03 主路完整回归 V2（7 点基线，非四区作业航线）",
            "waypoint_count": len(start_request["waypoints"]),
            "takeoff_altitude_m": start_request["takeoff_altitude_m"],
            "relative_altitude_m": 12.0,
            "max_radius_m": round(max_radius, 3),
            "route_length_m": summary["route_length_m"],
            "estimated_flight_s": old.get("summary", {}).get("estimated_flight_s", 120),
        },
        "waypoints_local": waypoints_local,
        "clearance": {
            "conflict_count": 0,
            "conflicts": [],
            "legacy_terrain_and_tree_top_report": {
                "path": rel(OLD_MISSION),
                "sha256": old_sha_before,
                "conflict_count": old_conflicts,
                "point_count": old["clearance"].get("point_count"),
                "segment_sample_count": old["clearance"].get("segment_sample_count"),
                "terrain_margin_rule": old["clearance"].get("terrain_margin_rule"),
                "tree_margin_rule": old["clearance"].get("tree_margin_rule"),
            },
            "continuous_tree_guard": {
                "result": "PASS_OFFLINE_PREFLIGHT_ONLY",
                "summary": summary,
                "config": assessment["config"],
                "coordinate_frame": assessment["coordinate_frame"],
                "limitations": [
                    "仅树木简化包络；不含地形、机坪、其他飞机、人员和动态障碍",
                    "不是机载实时避障、Offboard 减速/悬停/绕行或 SITL 接近探针",
                    "最小距离为端点/子段中点评估值，连续下界另按 child_length/2 放宽",
                ],
                "full_assessment_evidence": (
                    "results/orchard_live/evidence/c2_mission_v2_route_collision.json"
                ),
            },
        },
        "acceptance_scope": {
            "approved_flight": "SINGLE_DRONE_FULL_REGRESSION_ONLY",
            "obstacle_approach_probe": "NOT_RUN",
            "multi_drone_flight": "NOT_RUN",
            "automatic_charging_or_battery_swap": "NOT_IMPLEMENTED",
        },
    }
    NEW_MISSION.write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if sha256(OLD_MISSION) != old_sha_before:
        raise SystemExit("历史任务在生成过程中被修改")

    evidence = {
        "schema": "c2-mission-v2-static-validation-v1",
        "generated_at": time.time(),
        "result": "PASS_STATIC_ONLY",
        "mission": {"id": MISSION_ID, "path": rel(NEW_MISSION),
                    "sha256": sha256(NEW_MISSION)},
        "historical_mission": {"path": rel(OLD_MISSION),
                               "sha256": old_sha_before, "unchanged": True},
        "checks": {
            "seven_waypoints": True,
            "home_relative_ned": True,
            "geofence_and_altitude_bounds": True,
            "legacy_clearance_zero_conflicts": True,
            "continuous_tree_guard_zero_alerts": True,
            "layout_4_zones_8_pads": True,
            "paths_20_ribbons": True,
        },
        "validated_start_config": validated["config"].__dict__,
        "route_summary": summary,
        "flight_execution": "NOT_RUN_BY_THIS_SCRIPT",
        "mavlink_sent": False,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "c2_mission_v2_static_validation.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    collision_doc = {
        "schema": "c2-mission-v2-route-collision-v1",
        "generated_at": time.time(),
        "mission_id": MISSION_ID,
        "mission_sha256": sha256(NEW_MISSION),
        "historical_mission_sha256": old_sha_before,
        "assessment": assessment,
    }
    (EVIDENCE / "c2_mission_v2_route_collision.json").write_text(
        json.dumps(collision_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "result": "ORCHARD_MISSION_V2_OK",
        "mission": rel(NEW_MISSION),
        "sha256": sha256(NEW_MISSION),
        "waypoints": len(start_request["waypoints"]),
        "children": summary["child_count"],
        "alerts": summary["safety_alert_child_count"],
        "old_sha256": old_sha_before,
    }, ensure_ascii=False))
    return 0


def math_hypot(x: float, y: float) -> float:
    return (x * x + y * y) ** 0.5


if __name__ == "__main__":
    raise SystemExit(main())
