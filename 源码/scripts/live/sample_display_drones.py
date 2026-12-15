#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采样 Gazebo 展示机整机位姿与 rotor link 姿态；不连接 PX4。

用法（WSL，已设置 gz transport）：
  python3 sample_display_drones.py --partition ... --duration 3 \
      --output /mnt/d/.../display_rotor_samples.json
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

from gz.msgs10.pose_v_pb2 import Pose_V
from gz.msgs10.world_stats_pb2 import WorldStatistics
from gz.transport13 import Node


def yaw_from_quat(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y),
                      1 - 2 * (q.y * q.y + q.z * q.z))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--partition", required=True)
    parser.add_argument("--duration", type=float, default=4.0)
    parser.add_argument("--output", required=True)
    parser.add_argument("--stats-only", action="store_true",
                        help="只订阅 /stats，避免完整 pose 快照影响 RTF 测量")
    parser.add_argument("--require-x500-motion", action="store_true",
                        help="同时要求 x500 的 4 个 rotor 在采样期间反复转动")
    args = parser.parse_args()
    world = "mango_orchard_live"
    latest = {}
    stats = []
    stat_window = []

    def on_pose(msg):
        stamp = msg.header.stamp.sec + msg.header.stamp.nsec * 1e-9
        for pose in msg.pose:
            if pose.name.startswith("uav_display_") or pose.name.startswith("rotor_"):
                latest[pose.id] = {
                    "name": pose.name, "t": stamp,
                    "xyz": [pose.position.x, pose.position.y, pose.position.z],
                    "quat": [pose.orientation.x, pose.orientation.y,
                             pose.orientation.z, pose.orientation.w],
                    "yaw": yaw_from_quat(pose.orientation),
                }

    def on_stats(msg):
        sim = msg.sim_time.sec + msg.sim_time.nsec * 1e-9
        real = msg.real_time.sec + msg.real_time.nsec * 1e-9
        row = {"sim_time": sim, "real_time": real,
               "rtf": msg.real_time_factor, "iterations": msg.iterations}
        stats.append(row)
        stat_window.append(row)

    node = Node()
    if not args.stats_only:
        node.subscribe(Pose_V, f"/world/{world}/pose/info", on_pose)
    node.subscribe(WorldStatistics, f"/world/{world}/stats", on_stats)
    start = time.monotonic()
    snapshots = []
    last_snapshot = -1
    previous_angles = {}
    motion = {}
    rotor_models = {}
    while time.monotonic() - start < args.duration:
        elapsed = time.monotonic() - start
        if elapsed - last_snapshot >= 0.25 and latest:
            snapshot = json.loads(json.dumps(latest))
            for entity, pose in snapshot.items():
                if not (pose["name"].startswith("rotor_") and
                        len(pose["name"]) == len("rotor_0") and pose["name"][-1].isdigit()):
                    continue
                if entity in previous_angles:
                    delta = pose["yaw"] - previous_angles[entity]
                    delta = math.atan2(math.sin(delta), math.cos(delta))
                    item = motion.setdefault(entity, {"max_step_delta_rad": 0.0,
                                                      "moving_samples": 0})
                    item["max_step_delta_rad"] = max(item["max_step_delta_rad"], abs(delta))
                    if abs(delta) > 0.02:
                        item["moving_samples"] += 1
                previous_angles[entity] = pose["yaw"]
            snapshots.append({"wall_t": round(elapsed, 3), "poses": snapshot})
            last_snapshot = elapsed
        time.sleep(0.05)

    # pose/info 含所有模型与 link；同名 rotor 在不同模型中以实体 ID 区分。
    display_ids = {entity: pose for entity, pose in latest.items()
                   if pose["name"].startswith("uav_display_")}
    rotor_ids = {entity: pose for entity, pose in latest.items()
                 if pose["name"].startswith("rotor_")}
    initial = snapshots[0]["poses"] if snapshots else {}
    final = snapshots[-1]["poses"] if snapshots else {}
    displacement = {}
    for entity, pose in final.items():
        if not pose["name"].startswith("uav_display_") or entity not in initial:
            continue
        a, b = initial[entity]["xyz"], pose["xyz"]
        displacement[pose["name"]] = math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))
    x500_pose = next((pose for pose in latest.values() if pose["name"] == "x500_live"), None)
    for entity, pose in latest.items():
        if not (pose["name"].startswith("rotor_") and
                len(pose["name"]) == len("rotor_0") and pose["name"][-1].isdigit()):
            continue
        # 实体可能在首帧之后才被发现；机型分类不能要求它已出现在 initial。
        # pose/info 的 rotor link 位姿是 model-relative，且通常没有父模型名；
        # x500 与展示机的电机安装半径不同，用该稳定几何特征区分两组。
        radius = math.hypot(pose["xyz"][0], pose["xyz"][1])
        if abs(radius - math.hypot(0.174, 0.174)) < 0.02:
            rotor_models[entity] = "x500_live"
        elif abs(radius - math.hypot(0.3784, 0.3784)) < 0.03:
            rotor_models[entity] = "uav_display"
    real_motion = {entity: item for entity, item in motion.items()
                   if rotor_models.get(entity) == "x500_live"}
    real_rotors_moving = sum(1 for item in real_motion.values()
                             if item.get("moving_samples", 0) >= 2)
    rotor_changes = []
    for entity, pose in final.items():
        if entity not in initial or not pose["name"].startswith("rotor_"):
            continue
        delta = pose["yaw"] - initial[entity]["yaw"]
        delta = math.atan2(math.sin(delta), math.cos(delta))
        rotor_changes.append({"entity": entity, "name": pose["name"],
                              "initial_yaw": initial[entity]["yaw"],
                              "final_yaw": pose["yaw"], "wrapped_delta_rad": delta,
                              "sim_duration_s": pose["t"] - initial[entity]["t"]})
    positive = [r for r in rotor_changes if abs(r["wrapped_delta_rad"]) > 0.02]
    rtf_values = [s["rtf"] for s in stats if math.isfinite(s["rtf"]) and s["rtf"] > 0]
    summary = {
        "duration_wall_s": args.duration,
        "display_model_count": len(display_ids),
        "rotor_entity_count": len(rotor_ids),
        "rotor_with_angle_change_gt_0_02_rad": len(positive),
        "max_display_displacement_m": max(displacement.values(), default=None),
        "display_displacements_m": displacement,
        "x500_pose": x500_pose,
        "x500_rotor_count": len(real_motion),
        "x500_rotors_with_repeated_motion": real_rotors_moving,
        "rotor_motion_by_entity": motion,
        "rotor_model_by_entity": rotor_models,
        "rtf_mean": sum(rtf_values) / len(rtf_values) if rtf_values else None,
        "rtf_min": min(rtf_values) if rtf_values else None,
        "rtf_sample_count": len(rtf_values),
        "rotor_changes": rotor_changes[:32],
        "note": "rotor link yaw is wrapped; nonzero deltas prove motion, not accumulated revolutions. "
                "Display base world poses are compared by entity ID.",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"summary": summary, "snapshots": snapshots,
                                  "stats": stats}, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in ("rotor_changes", "display_displacements_m")},
                     ensure_ascii=False))
    ok = True if args.stats_only else (
        len(display_ids) == 7 and len(rotor_ids) >= 28 and len(positive) >= 4
        and summary["max_display_displacement_m"] is not None
        and summary["max_display_displacement_m"] <= 0.05
        and (not args.require_x500_motion or real_rotors_moving == 4))
    raise SystemExit(0 if ok else 2)


if __name__ == "__main__":
    main()
