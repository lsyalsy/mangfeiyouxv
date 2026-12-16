#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 V2 基线派生 V3 双舱场景任务；不改 V1/V2 或任何树位。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import time

SOURCE = Path(__file__).resolve().parents[2]
SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
WEB = SCENE / "live_web"
EVIDENCE = SOURCE / "results" / "orchard_live" / "evidence"
sys.path.insert(0, str(SOURCE / "ros2_ws" / "src" / "mango_bridge"))
from mango_bridge import collision_guard  # noqa: E402

MISSION_ID = "ORCHARD_SITE03_ROAD_LOOP_V3_DOCKS"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    v2_path = SCENE / "orchard_mission_v2.json"
    out_path = SCENE / "orchard_mission_v3.json"
    layout_path = WEB / "drone_layout_v3.json"
    paths_path = WEB / "paths_v3.json"
    old_path = SCENE / "orchard_mission.json"
    old_sha = sha(old_path)
    if old_sha != "6380a9465bd8d67161a14dca8c895093be4231fe729d4743a63ac486cb71f541":
        raise SystemExit("历史 V1 任务 SHA 改变，拒绝生成 V3")
    mission = json.loads(v2_path.read_text(encoding="utf-8"))
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    paths = json.loads(paths_path.read_text(encoding="utf-8"))
    if layout["schema"] != "mango-drone-layout-v3-docks" or len(layout["drones"]) != 8:
        raise SystemExit("V3 布局无效")
    primary = next(d for d in layout["drones"] if d.get("primary"))
    if primary["pad_id"] != "UAV_01":
        raise SystemExit("V3 primary 必须是 UAV_01")
    old_home = dict(mission["home_site"])
    mission["id"] = MISSION_ID
    mission["version"] = 3
    mission["home_site"] = {
        **old_home,
        "z": primary["world_support_top_z"],
        "reference": "UAV_01 extended tray support top; not aircraft spawn z",
        "legacy_ground_z": old_home["z"],
    }
    mission["notice"] = (
        "合成山地果园 SITL 单机完整回归；复用主路 7 点，场景为 V3 用户双舱。"
        "不是四区采摘/运输作业航线，不是真实 DEM、实测地块或避障安全认证。"
    )
    mission["baseline"] = {
        **mission.get("baseline", {}),
        "derived_from_mission_id": "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE",
        "source_v1_sha256": old_sha,
        "route_scope": "SINGLE_DRONE_MAIN_ROAD_7_WAYPOINT_REGRESSION_V3_DOCKS",
    }
    mission["scene_binding"] = {
        "layout_v3": {"path": "scene/showcase/sculta_orchard_trial/live_web/drone_layout_v3.json",
                      "sha256": sha(layout_path), "docks": 4, "pads": 8},
        "paths_v3": {"path": "scene/showcase/sculta_orchard_trial/live_web/paths_v3.json",
                     "sha256": sha(paths_path), "ribbons": len(paths["ribbons"])},
        "trees_csv": mission["scene_binding"]["trees_csv"],
        "primary_pad": {
            "pad_id": primary["pad_id"], "drone_id": primary["id"],
            "world_support_top_z": primary["world_support_top_z"],
            "spawn_z": primary["z"], "yaw_gazebo": primary["yaw_gazebo"],
        },
    }
    mission["summary"]["label"] = "SITE_03 主路完整回归 V3 双舱（7 点基线，非四区作业航线）"
    points = collision_guard.mission_route_points(mission)
    guard = collision_guard.CollisionGuard.from_csv(SCENE / "final_trees.csv")
    assessment = guard.assess_path(points, include_series=False,
                                   segment_prefix="v3_actual_relative_route")
    if assessment["summary"]["safety_alert_child_count"]:
        raise SystemExit("V3 实际高度航线触发保守树包络告警，拒绝放行")
    mission["clearance"]["continuous_tree_guard"] = {
        "result": "PASS_OFFLINE_PREFLIGHT_ONLY",
        "summary": assessment["summary"],
        "config": assessment["config"],
        "limitations": mission["clearance"]["continuous_tree_guard"]["limitations"],
    }
    mission["acceptance_scope"] = {
        "approved_flight": "SINGLE_DRONE_FULL_REGRESSION_ONLY",
        "obstacle_approach_probe": "NOT_RUN",
        "multi_drone_flight": "NOT_RUN",
        "four_zone_work_mission": "NOT_RUN",
        "automatic_charging_or_battery_swap": "VISUAL_ONLY_NOT_IMPLEMENTED",
    }
    out_path.write_text(json.dumps(mission, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    collision = {
        "schema": "c2-mission-v3-route-collision-v1",
        "generated_at": time.time(), "mission_id": MISSION_ID,
        "mission_sha256": sha(out_path), "assessment": assessment,
    }
    (EVIDENCE / "c2_mission_v3_route_collision.json").write_text(
        json.dumps(collision, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    evidence = {
        "schema": "c2-mission-v3-static-validation-v1",
        "generated_at": time.time(), "result": "PASS_STATIC_ONLY",
        "mission_id": MISSION_ID, "mission_sha256": sha(out_path),
        "layout_sha256": sha(layout_path), "paths_sha256": sha(paths_path),
        "historical_v1_sha256": old_sha, "historical_v1_unchanged": sha(old_path) == old_sha,
        "home_site": mission["home_site"],
        "waypoint_count": len(mission["start_request"]["waypoints"]),
        "alert_children": assessment["summary"]["safety_alert_child_count"],
        "flight_execution": "NOT_RUN_BY_THIS_SCRIPT",
    }
    (EVIDENCE / "c2_mission_v3_static_validation.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"result": "ORCHARD_MISSION_V3_OK", "id": MISSION_ID,
                      "sha256": sha(out_path), "home_z": mission["home_site"]["z"],
                      "alerts": evidence["alert_children"], "old_sha256": old_sha},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
