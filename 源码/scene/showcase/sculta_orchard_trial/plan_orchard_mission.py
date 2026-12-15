#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从最终道路和树位生成 SITE_03 合规 SITL 演示航线（Blender 内运行）。

只读 .blend，不移动树。输出 orchard_mission.json 与 clearance report。
航线是合成场景演示，不是真实测绘/作业航线。
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parent
MISSION_ID = "ORCHARD_SITE03_ROAD_LOOP_V1"
HOME_ID = "SITE_03"
REL_ALT = 12.0
TAKEOFF_ALT = 8.0
ROUTE_STATIONS = [-55.0, -33.0, -11.0, 11.0, 33.0, 55.0, 0.0]


def dist2(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def make_terrain_bvh():
    vertices, polygons = [], []
    objects = [o for o in bpy.context.scene.objects if o.type == "MESH"
               and any(c.name == "01_MOUNTAIN_VISUAL" for c in o.users_collection)]
    for obj in objects:
        offset = len(vertices)
        vertices.extend(obj.matrix_world @ v.co for v in obj.data.vertices)
        polygons.extend(tuple(offset + i for i in p.vertices) for p in obj.data.polygons)
    return BVHTree.FromPolygons(vertices, polygons)


def ground_at(bvh, x, y):
    hit = bvh.ray_cast(Vector((x, y, 5000)), Vector((0, 0, -1)), 10000)
    return hit[0].z if hit[0] is not None else None


def main():
    home_obj = bpy.data.objects[HOME_ID]
    hx, hy, hz = home_obj.matrix_world.translation
    bvh = make_terrain_bvh()
    rows = list(csv.DictReader((OUT / "final_trees.csv").open(encoding="utf-8-sig")))
    trees = [{
        "id": r["tree_id"], "x": float(r["x"]), "y": float(r["y"]),
        "ground": float(r["ground_z"]), "height": float(r["actual_height_m"]),
    } for r in rows]

    road_obj = bpy.data.objects["ROAD_MAIN_CURVED"]
    center = []
    vertices = road_obj.data.vertices
    for i in range(0, len(vertices), 2):
        a = road_obj.matrix_world @ vertices[i].co
        b = road_obj.matrix_world @ vertices[i + 1].co
        center.append(((a.x + b.x) / 2, (a.y + b.y) / 2))
    cumulative = [0.0]
    for a, b in zip(center, center[1:]):
        cumulative.append(cumulative[-1] + dist2(a, b))
    distances = [dist2(p, (hx, hy)) for p in center]
    nearest = min(range(len(center)), key=lambda i: distances[i])
    station_home = cumulative[nearest]
    total_length = cumulative[-1]

    def at_station(distance):
        target = max(0.0, min(total_length, station_home + distance))
        index = 1
        while index < len(cumulative) and cumulative[index] < target:
            index += 1
        index = min(index, len(cumulative) - 1)
        span = cumulative[index] - cumulative[index - 1]
        t = 0 if span == 0 else (target - cumulative[index - 1]) / span
        a, b = center[index - 1], center[index]
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    waypoints = []
    report_points = []
    conflicts = []
    for i, station in enumerate(ROUTE_STATIONS):
        x, y = at_station(station)
        ground = ground_at(bvh, x, y)
        if ground is None:
            conflicts.append({"point": i, "reason": "no_terrain"})
            continue
        z = hz + REL_ALT
        # 每个航点仍保持统一 home 相对高度；若地形或树高需要更高，拒绝生成，
        # 而不是悄悄超过已批准的 30 m 上限。
        terrain_clearance = z - ground
        nearby = []
        for tree in trees:
            horizontal = dist2((x, y), (tree["x"], tree["y"]))
            if horizontal <= 7.0:
                top = tree["ground"] + tree["height"]
                nearby.append((horizontal, z - top, tree["id"]))
        nearby.sort()
        nearest_tree = nearby[0] if nearby else None
        min_top_clearance = min((item[1] for item in nearby if item[0] <= 4.0), default=None)
        if terrain_clearance < 5.0:
            conflicts.append({"point": i, "reason": "terrain_clearance", "value": terrain_clearance})
        if min_top_clearance is not None and min_top_clearance < 2.0:
            conflicts.append({"point": i, "reason": "tree_top_clearance", "value": min_top_clearance})
        north = y - hy
        east = x - hx
        waypoints.append({
            "name": "home_above" if station == 0 else f"road_{station:+.0f}m",
            "x": round(north, 4), "y": round(east, 4),
            "relative_z": REL_ALT, "hold_s": 2.5,
        })
        report_points.append({
            "index": i, "name": waypoints[-1]["name"], "station_along_road_m": station,
            "blender_x": round(x, 4), "blender_y": round(y, 4),
            "ground_z": round(ground, 4), "target_z": round(z, 4),
            "terrain_clearance_m": round(terrain_clearance, 3),
            "nearest_tree": None if nearest_tree is None else {
                "tree_id": nearest_tree[2], "horizontal_m": round(nearest_tree[0], 3),
                "vertical_above_top_m": round(nearest_tree[1], 3),
            },
        })

    # 沿每段道路中心线每 1 m 采样；检查地形和 4 m 水平范围内的树冠顶余量。
    segment_samples = []
    for i in range(len(waypoints) - 1):
        a, b = report_points[i], report_points[i + 1]
        ax, ay = a["blender_x"], a["blender_y"]
        bx, by = b["blender_x"], b["blender_y"]
        length = dist2((ax, ay), (bx, by))
        steps = max(1, math.ceil(length))
        for step in range(steps + 1):
            t = step / steps
            x = ax + (bx - ax) * t
            y = ay + (by - ay) * t
            ground = ground_at(bvh, x, y)
            z = hz + REL_ALT
            if ground is None or z - ground < 4.0:
                conflicts.append({"segment": [i, i + 1], "t": t,
                                   "reason": "terrain", "ground": ground})
            for tree in trees:
                dx, dy = x - tree["x"], y - tree["y"]
                if dx * dx + dy * dy <= 16.0:
                    top = tree["ground"] + tree["height"]
                    if z - top < 1.5:
                        conflicts.append({"segment": [i, i + 1], "t": t,
                                           "reason": "tree", "tree_id": tree["id"],
                                           "vertical": z - top})
            segment_samples.append({"segment": [i, i + 1], "t": t, "x": x, "y": y})

    max_radius = max(math.hypot(w["x"], w["y"]) for w in waypoints)
    if not (2 <= len(waypoints) <= 12):
        conflicts.append({"reason": "waypoint_count", "value": len(waypoints)})
    if max_radius > 80:
        conflicts.append({"reason": "radius", "value": max_radius})
    if not all(2 <= w["relative_z"] <= 30 for w in waypoints):
        conflicts.append({"reason": "altitude"})

    start_request = {
        "frame": "home_relative_ned",
        "takeoff_altitude_m": TAKEOFF_ALT,
        "geofence_radius_m": 70,
        "max_altitude_m": 25,
        "waypoint_timeout_s": 60,
        "default_hold_s": 2.5,
        "waypoints": waypoints,
    }
    doc = {
        "schema": "mango-orchard-mission-v1",
        "id": MISSION_ID,
        "version": 1,
        "validated": not conflicts,
        "synthetic": True,
        "georeferenced": False,
        "notice": "合成山地果园 SITL 演示航线；不是真实 DEM、实测地块或作业安全认证。",
        "site_id": HOME_ID,
        "home_site": {"x": hx, "y": hy, "z": hz},
        "coordinate_frame": "home_relative_ned: x=north, y=east; relative_z above committed home",
        "start_request": start_request,
        "summary": {
            "label": "SITE_03 主路往返演示",
            "waypoint_count": len(waypoints),
            "takeoff_altitude_m": TAKEOFF_ALT,
            "relative_altitude_m": REL_ALT,
            "max_radius_m": round(max_radius, 3),
            "route_length_m": round(sum(dist2((a["blender_x"], a["blender_y"]),
                                               (b["blender_x"], b["blender_y"]))
                                              for a, b in zip(report_points, report_points[1:])), 2),
            "estimated_flight_s": 120,
        },
        "waypoints_local": [{
            **w,
            "east_m": w["y"], "north_m": w["x"], "up_m": w["relative_z"],
            "scene_x": w["y"], "scene_y": w["relative_z"], "scene_z": -w["x"],
        } for w in waypoints],
        "clearance": {
            "conflict_count": len(conflicts),
            "conflicts": conflicts[:100],
            "point_count": len(report_points),
            "segment_sample_count": len(segment_samples),
            "terrain_margin_rule": "point>=5m, segment>=4m",
            "tree_margin_rule": "within4m horizontal: point>=2m, segment>=1.5m above root+actual_height",
            "tree_collision_note": "Gazebo 现有简化树干/树冠碰撞包络；该净空报告不能替代连续碰撞检测、真实避障或安全认证。",
            "points": report_points,
        },
    }
    (OUT / "orchard_mission.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print("MISSION_WRITTEN", doc["summary"], "conflicts", len(conflicts), flush=True)
    if conflicts:
        print(json.dumps(conflicts[:20], ensure_ascii=False), flush=True)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
