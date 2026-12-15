#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批准航线与简化树干/树冠碰撞包络的静态净空复算。

默认读取 orchard_mission.json 的 start_request.waypoints 和 final_trees.csv，
输出 approved_route_clearance.json。树木 base 明确使用 CSV z（视觉实例原点），
不使用 ground_z 或 actual_height_m。

可选 --actual-track 仍可复算历史 status.jsonl，但实际轨迹是离散样本，
不具备批准航线采样的连续区间半步长保证。本脚本不启动 PX4/Gazebo、不改航线，
也不把静态结果解释为真实飞行无碰撞。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
EVIDENCE = SOURCE / "results" / "orchard_live" / "evidence"
MISSION_PATH = SCENE / "orchard_mission.json"
TREES_PATH = SCENE / "final_trees.csv"
APPROVED_OUT = EVIDENCE / "approved_route_clearance.json"
ACTUAL_OUT = EVIDENCE / "actual_track_clearance.json"

# 只导入常量、SIDES 和严格的树表读取；不执行生成器 main，也不采用其 base。
sys.dont_write_bytecode = True
if str(SCENE) not in sys.path:
    sys.path.insert(0, str(SCENE))
import prepare_orchard_details as geometry_source  # noqa: E402

PROFILES = geometry_source.PROFILES
SIDES = geometry_source.SIDES
TRUNK_BOTTOM_RADIUS = 0.18
TRUNK_TOP_RADIUS = 0.105
TRUNK_MAX_LOCAL_TOP = 2.35
TRUNK_LOWER_EXTRA = 0.35
CANOPY_MID_FRACTION = 0.53
DEFAULT_AIRCRAFT_RADIUS = 0.5
DEFAULT_SAMPLING_STEP = 0.25
EPS = 1e-9


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def relative_source(path: Path) -> str:
    try:
        return path.relative_to(SOURCE).as_posix()
    except ValueError:
        return str(path)


def collision_definition_fingerprint() -> str:
    """仅覆盖净空使用的几何定义，避免草叶/CLI 改动误报碰撞变化。"""
    definition = {
        "profiles": PROFILES,
        "sides": SIDES,
        "constants": {
            name: globals()[name] for name in (
                "TRUNK_BOTTOM_RADIUS", "TRUNK_TOP_RADIUS", "TRUNK_MAX_LOCAL_TOP",
                "TRUNK_LOWER_EXTRA", "CANOPY_MID_FRACTION", "EPS")
        },
        "make_tree_source": __import__("inspect").getsource(make_tree),
    }
    canonical = json.dumps(definition, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def surface_faces(ring_count: int):
    """与 prepare_orchard_details.cylinder_indices 相同的侧面和端盖。"""
    faces = []
    for band in range(ring_count - 1):
        a = band * SIDES
        b = a + SIDES
        for i in range(SIDES):
            j = (i + 1) % SIDES
            faces.extend([(a + i, b + i, b + j),
                          (a + i, b + j, a + j)])
    for i in range(1, SIDES - 1):
        faces.append((0, i + 1, i))
        top = (ring_count - 1) * SIDES
        faces.append((top, top + i, top + i + 1))
    return tuple(faces)


def make_part(rings):
    vertices = tuple(point for ring in rings for point in ring)
    faces = surface_faces(len(rings))
    center = tuple(sum(point[axis] for point in vertices) / len(vertices)
                   for axis in range(3))
    planes = []

    def add_plane(a, b, c):
        normal = cross(sub(b, a), sub(c, a))
        length = math.sqrt(dot(normal, normal))
        if length <= 1e-12:
            return
        normal = tuple(value / length for value in normal)
        # 所有包围面均以质心为内部参照，plane(p) <= EPS 表示在内侧。
        if dot(normal, sub(center, a)) > 0:
            normal = tuple(-value for value in normal)
        offset = -dot(normal, a)
        planes.append((normal[0], normal[1], normal[2], offset))

    for band in range(len(rings) - 1):
        for i in range(SIDES):
            j = (i + 1) % SIDES
            add_plane(rings[band][i], rings[band][j], rings[band + 1][j])
    add_plane(rings[0][0], rings[0][1], rings[0][2])
    add_plane(rings[-1][0], rings[-1][1], rings[-1][2])
    return {"kind": None, "vertices": vertices, "faces": faces, "planes": tuple(planes)}


def make_tree(row):
    variant = int(row["variant"])
    profile = PROFILES[variant]
    x, y = float(row["x"]), float(row["y"])
    base = float(row["z"])  # 明确使用视觉实例原点；不能改用 ground_z。
    sx, sy, sz = float(row["sx"]), float(row["sy"]), float(row["sz"])
    yaw = float(row["rotation_z"])
    if not all(math.isfinite(value) for value in (x, y, base, sx, sy, sz, yaw)):
        raise RuntimeError(f"{row['tree_id']} 含非有限树变换参数")
    if sx <= 0.0 or sy <= 0.0 or sz <= 0.0:
        raise RuntimeError(f"{row['tree_id']} 的 sx/sy/sz 必须为正")
    cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)

    def ring(z_local, radius, radial_scale=1.0):
        points = []
        for i in range(SIDES):
            angle = 2.0 * math.pi * i / SIDES
            lx = math.cos(angle) * radius * sx * radial_scale
            ly = math.sin(angle) * radius * sy * radial_scale
            points.append((x + lx * cos_yaw - ly * sin_yaw,
                           y + lx * sin_yaw + ly * cos_yaw,
                           base + z_local * sz))
        return tuple(points)

    trunk_top = min(TRUNK_MAX_LOCAL_TOP, profile["lower"] + TRUNK_LOWER_EXTRA)
    trunk_rings = (ring(0.0, TRUNK_BOTTOM_RADIUS),
                   ring(trunk_top, TRUNK_TOP_RADIUS))
    middle = profile["lower"] + (profile["top"] - profile["lower"]) * CANOPY_MID_FRACTION
    canopy_rings = (ring(profile["lower"], profile["radius"], 0.58),
                    ring(middle, profile["radius"], 1.0),
                    ring(profile["top"], profile["radius"], 0.08))
    trunk = make_part(trunk_rings)
    trunk["kind"] = "trunk"
    canopy = make_part(canopy_rings)
    canopy["kind"] = "canopy"
    all_points = [point for ring in trunk_rings + canopy_rings for point in ring]
    bound_radius = max(math.hypot(point[0] - x, point[1] - y) for point in all_points)
    return {
        "tree_id": row["tree_id"],
        "variant": variant,
        "x": x, "y": y, "z": base,
        "ground_z": float(row["ground_z"]) if row.get("ground_z") not in (None, "") else None,
        "sx": sx, "sy": sy, "sz": sz, "rotation_z": yaw,
        "bound_radius": bound_radius,
        "zmin": base,
        "zmax": base + profile["top"] * sz,
        "parts": (trunk, canopy),
    }


def closest_point_on_triangle(point, a, b, c):
    """Ericson 实时碰撞检测中的点到三角形最近点算法。"""
    ab = sub(b, a)
    ac = sub(c, a)
    ap = sub(point, a)
    d1 = dot(ab, ap)
    d2 = dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return a

    bp = sub(point, b)
    d3 = dot(ab, bp)
    d4 = dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return b

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3)
        return (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2])

    cp = sub(point, c)
    d5 = dot(ab, cp)
    d6 = dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return c

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6)
        return (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2])

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return (b[0] + w * (c[0] - b[0]),
                b[1] + w * (c[1] - b[1]),
                b[2] + w * (c[2] - b[2]))

    denominator = 1.0 / (va + vb + vc)
    v = vb * denominator
    w = vc * denominator
    return (a[0] + ab[0] * v + ac[0] * w,
            a[1] + ab[1] * v + ac[1] * w,
            a[2] + ab[2] * v + ac[2] * w)


def point_to_part_distance(point, part):
    inside = True
    for nx, ny, nz, offset in part["planes"]:
        if nx * point[0] + ny * point[1] + nz * point[2] + offset > 1e-8:
            inside = False
            break
    if inside:
        return 0.0

    best_squared = math.inf
    vertices = part["vertices"]
    for ia, ib, ic in part["faces"]:
        closest = closest_point_on_triangle(point, vertices[ia], vertices[ib], vertices[ic])
        delta = sub(point, closest)
        distance_squared = dot(delta, delta)
        if distance_squared < best_squared:
            best_squared = distance_squared
            if best_squared <= EPS:
                return 0.0
    return math.sqrt(max(0.0, best_squared))


def point_to_tree_distance(point, tree, return_parts=False):
    part_distances = {part["kind"]: point_to_part_distance(point, part)
                      for part in tree["parts"]}
    best_part = min(part_distances, key=part_distances.get)
    best_distance = part_distances[best_part]
    if return_parts:
        return best_distance, best_part, part_distances
    return best_distance, best_part


def tree_distance_lower_bound(point, tree):
    """利用树木外接水平圆和 z 区间给出合法的距离下界，用于安全裁剪。"""
    dx = point[0] - tree["x"]
    dy = point[1] - tree["y"]
    horizontal_center = math.hypot(dx, dy)
    horizontal = max(0.0, horizontal_center - tree["bound_radius"])
    if point[2] < tree["zmin"]:
        vertical = tree["zmin"] - point[2]
    elif point[2] > tree["zmax"]:
        vertical = point[2] - tree["zmax"]
    else:
        vertical = 0.0
    return math.hypot(horizontal, vertical)


def evaluate_position(point, trees, aircraft_radius, half_step=0.0, safety_margin=0.0):
    """返回该位置到所有树的最小实体距离，以及阈值内的所有冲突候选。"""
    surface_threshold = aircraft_radius + half_step + safety_margin
    best_distance = math.inf
    best_tree = None
    best_part = None
    violations = []
    detailed_tree_ids = set()

    for tree in trees:
        lower_bound = tree_distance_lower_bound(point, tree)
        # 不可能更新全局最小值，也不可能进入冲突阈值时才跳过精确计算。
        if lower_bound > best_distance and lower_bound > surface_threshold + EPS:
            continue
        distance, part, part_distances = point_to_tree_distance(point, tree, return_parts=True)
        detailed_tree_ids.add(tree["tree_id"])
        if distance < best_distance:
            best_distance = distance
            best_tree = tree
            best_part = part
        for candidate_part, candidate_distance in part_distances.items():
            if candidate_distance > surface_threshold + EPS:
                continue
            sampled_contact = candidate_distance <= aircraft_radius + EPS
            conservative_clearance = candidate_distance - aircraft_radius - half_step - safety_margin
            violations.append({
                "tree_id": tree["tree_id"],
                "variant": tree["variant"],
                "part": candidate_part,
                "tree_base_z": tree["z"],
                "surface_distance_m": candidate_distance,
                "clearance_after_aircraft_radius_m": candidate_distance - aircraft_radius,
                "conservative_clearance_lower_bound_m": conservative_clearance,
                "sampled_contact_or_overlap": sampled_contact,
            })

    return {
        "xyz": point,
        "best_distance": best_distance,
        "best_tree": best_tree,
        "best_part": best_part,
        "violations": violations,
        "detailed_tree_ids": detailed_tree_ids,
    }


def rounded(value, digits=6):
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def nearest_payload(result, aircraft_radius, half_step, safety_margin):
    tree = result["best_tree"]
    if tree is None:
        return None
    distance = result["best_distance"]
    return {
        "tree_id": tree["tree_id"],
        "part": result["best_part"],
        "tree_xyz": [rounded(tree["x"]), rounded(tree["y"]), rounded(tree["z"])],
        "surface_distance_m": rounded(distance),
        "clearance_after_aircraft_radius_m": rounded(distance - aircraft_radius),
        "conservative_clearance_lower_bound_m": rounded(
            distance - aircraft_radius - half_step - safety_margin),
    }


def load_trees():
    # 复用生成器的 4921 行、必需字段和唯一 ID 校验。
    rows = geometry_source.load_trees()
    trees = [make_tree(row) for row in rows]
    if len({tree["tree_id"] for tree in trees}) != len(trees):
        raise RuntimeError("tree_id 不唯一")
    return trees


def approved_route(mission):
    home = mission["home_site"]
    request = mission["start_request"]
    if request.get("frame") != "home_relative_ned":
        raise RuntimeError(f"不支持的航线坐标系：{request.get('frame')}")
    points = []
    for index, waypoint in enumerate(request["waypoints"]):
        if "relative_z" in waypoint:
            up = float(waypoint["relative_z"])
        elif "up_m" in waypoint:
            up = float(waypoint["up_m"])
        else:
            raise RuntimeError(f"航点 {index} 缺少 relative_z/up_m")
        north, east = float(waypoint["x"]), float(waypoint["y"])
        point = (home["x"] + east, home["y"] + north, home["z"] + up)
        if not all(math.isfinite(value) for value in point):
            raise RuntimeError(f"航点 {index} 含非有限坐标")
        points.append({
            "index": index,
            "name": waypoint.get("name", f"wp{index}"),
            "north_m": north,
            "east_m": east,
            "up_m": up,
            "xyz": point,
        })
    return home, points


def route_derived_crosscheck(mission, route_points):
    local = mission.get("waypoints_local") or []
    local_errors = []
    for item, route in zip(local, route_points):
        if all(key in item for key in ("north_m", "east_m", "up_m")):
            local_errors.append(max(
                abs(float(item["north_m"]) - route["north_m"]),
                abs(float(item["east_m"]) - route["east_m"]),
                abs(float(item["up_m"]) - route["up_m"])))
    legacy = (mission.get("clearance") or {}).get("points") or []
    legacy_errors = []
    for item, route in zip(legacy, route_points):
        if all(key in item for key in ("blender_x", "blender_y", "target_z")):
            x, y, z = route["xyz"]
            legacy_errors.append(math.sqrt(
                (float(item["blender_x"]) - x) ** 2 +
                (float(item["blender_y"]) - y) ** 2 +
                (float(item["target_z"]) - z) ** 2))
    return {
        "waypoints_local_compared": min(len(local), len(route_points)),
        "waypoints_local_max_coordinate_error_m": rounded(max(local_errors, default=None)),
        "legacy_clearance_points_compared": min(len(legacy), len(route_points)),
        "legacy_clearance_points_max_xyz_error_m": rounded(max(legacy_errors, default=None)),
        "used_as_geometry_input": False,
    }


def check_approved_route(mission, trees, aircraft_radius, sampling_step, safety_margin):
    home, waypoints = approved_route(mission)
    half_step = sampling_step / 2.0
    point_reports = []
    segment_reports = []
    conflicts = {}
    detailed_tree_ids = set()
    global_best = None
    conflict_record_count = 0
    sampled_contact_record_count = 0
    conflict_positions = set()
    contact_positions = set()

    def absorb(result, route_kind, route_index, context=None):
        nonlocal global_best, conflict_record_count, sampled_contact_record_count
        context = context or {}
        position_key = (route_kind, route_index, context.get("t"))
        if result["violations"]:
            conflict_positions.add(position_key)
        if any(item["sampled_contact_or_overlap"] for item in result["violations"]):
            contact_positions.add(position_key)
        detailed_tree_ids.update(result["detailed_tree_ids"])
        if result["best_tree"] is not None:
            distance = result["best_distance"]
            if global_best is None or distance < global_best["surface_distance_m"]:
                global_best = {
                    "surface_distance_m": distance,
                    "tree_id": result["best_tree"]["tree_id"],
                    "part": result["best_part"],
                    "route_kind": route_kind,
                    "route_index": route_index,
                    "sample_xyz": result["xyz"],
                    "context": context or {},
                }
        for violation in result["violations"]:
            conflict_record_count += 1
            if violation["sampled_contact_or_overlap"]:
                sampled_contact_record_count += 1
            key = (route_kind, route_index, violation["tree_id"], violation["part"])
            existing = conflicts.get(key)
            if existing is None:
                existing = {
                    "route_kind": route_kind,
                    "route_index": route_index,
                    "tree_id": violation["tree_id"],
                    "variant": violation["variant"],
                    "part": violation["part"],
                    "sample_count": 0,
                    "sampled_contact_sample_count": 0,
                    "_worst_distance": math.inf,
                }
                conflicts[key] = existing
            existing["sample_count"] += 1
            existing["sampled_contact_sample_count"] += int(violation["sampled_contact_or_overlap"])
            if violation["surface_distance_m"] < existing["_worst_distance"]:
                existing["_worst_distance"] = violation["surface_distance_m"]
                existing["worst_sample"] = {
                    **(context or {}),
                    "sample_xyz": [rounded(value) for value in result["xyz"]],
                    "tree_base_z": rounded(violation["tree_base_z"]),
                    "surface_distance_m": rounded(violation["surface_distance_m"]),
                    "clearance_after_aircraft_radius_m": rounded(
                        violation["clearance_after_aircraft_radius_m"]),
                    "conservative_clearance_lower_bound_m": rounded(
                        violation["conservative_clearance_lower_bound_m"]),
                    "sampled_contact_or_overlap": violation["sampled_contact_or_overlap"],
                }

    for waypoint in waypoints:
        result = evaluate_position(waypoint["xyz"], trees, aircraft_radius,
                                   half_step=0.0, safety_margin=safety_margin)
        # 航点本身是离散点，不把相邻线段的半步长重复计入点检查。
        absorb(result, "point", waypoint["index"], {"name": waypoint["name"]})
        point_reports.append({
            "index": waypoint["index"],
            "name": waypoint["name"],
            "north_m": waypoint["north_m"],
            "east_m": waypoint["east_m"],
            "up_m": waypoint["up_m"],
            "xyz": [rounded(value) for value in waypoint["xyz"]],
            "nearest_tree": nearest_payload(result, aircraft_radius, 0.0, safety_margin),
        })

    evaluated_sample_count = len(waypoints)
    unique_route_sample_count = len(waypoints)
    route_length = 0.0
    for index, (start, end) in enumerate(zip(waypoints, waypoints[1:])):
        ax, ay, az = start["xyz"]
        bx, by, bz = end["xyz"]
        length = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)
        route_length += length
        subdivisions = max(1, math.ceil(length / sampling_step))
        segment_best = None
        segment_conflict_samples = 0
        for step in range(subdivisions + 1):
            fraction = step / subdivisions
            point = (ax + (bx - ax) * fraction,
                     ay + (by - ay) * fraction,
                     az + (bz - az) * fraction)
            result = evaluate_position(point, trees, aircraft_radius,
                                       half_step=half_step, safety_margin=safety_margin)
            evaluated_sample_count += 1
            if 0 < step < subdivisions:
                unique_route_sample_count += 1
            before = conflict_record_count
            absorb(result, "segment", index, {
                "segment": [index, index + 1],
                "t": rounded(fraction, 9),
                "from": start["name"],
                "to": end["name"],
            })
            segment_conflict_samples += conflict_record_count - before
            if result["best_tree"] is not None and (
                    segment_best is None or
                    result["best_distance"] < segment_best["surface_distance_m"]):
                segment_best = {
                    "surface_distance_m": result["best_distance"],
                    "tree_id": result["best_tree"]["tree_id"],
                    "part": result["best_part"],
                    "t": fraction,
                    "sample_xyz": point,
                }
        nearest = None
        if segment_best is not None:
            distance = segment_best["surface_distance_m"]
            nearest = {
                "tree_id": segment_best["tree_id"],
                "part": segment_best["part"],
                "t": rounded(segment_best["t"], 9),
                "sample_xyz": [rounded(value) for value in segment_best["sample_xyz"]],
                "surface_distance_m": rounded(distance),
                "clearance_after_aircraft_radius_m": rounded(distance - aircraft_radius),
                "conservative_clearance_lower_bound_m": rounded(
                    distance - aircraft_radius - half_step - safety_margin),
            }
        segment_reports.append({
            "index": index,
            "from_index": index,
            "to_index": index + 1,
            "from": start["name"],
            "to": end["name"],
            "length_m": rounded(length),
            "subdivisions": subdivisions,
            "sample_count_including_endpoints": subdivisions + 1,
            "conflict_record_count": segment_conflict_samples,
            "minimum": nearest,
        })

    conflict_list = sorted(conflicts.values(), key=lambda item: (
        item["worst_sample"]["conservative_clearance_lower_bound_m"],
        item["route_kind"], item["route_index"], item["tree_id"], item["part"]))
    for item in conflict_list:
        item.pop("_worst_distance", None)
    conflicting_trees = {item["tree_id"] for item in conflict_list}
    conflicting_points = {item["route_index"] for item in conflict_list
                           if item["route_kind"] == "point"}
    conflicting_segments = {item["route_index"] for item in conflict_list
                            if item["route_kind"] == "segment"}

    minimum_surface = global_best["surface_distance_m"] if global_best else None
    minimum_clearance = (minimum_surface - aircraft_radius
                         if minimum_surface is not None else None)
    minimum_conservative = (minimum_clearance - half_step - safety_margin
                            if minimum_clearance is not None else None)
    static_pass = not conflict_list
    profiles = {str(key): value for key, value in sorted(PROFILES.items())}
    inputs = {
        "mission": {"path": relative_source(MISSION_PATH), "sha256": sha256_file(MISSION_PATH)},
        "trees_csv": {"path": relative_source(TREES_PATH), "sha256": sha256_file(TREES_PATH)},
        "geometry_source": {
            "path": relative_source(SCENE / "prepare_orchard_details.py"),
            "sha256": sha256_file(SCENE / "prepare_orchard_details.py"),
            "scope": "full generator file; changes to grass/CLI also affect this digest",
        },
        "collision_definition": {
            "sha256": collision_definition_fingerprint(),
            "construction": "canonical JSON of PROFILES/SIDES, trunk/canopy constants and make_tree source",
            "scope": "actual static clearance geometry only; excludes grass, display layout and export CLI",
        },
    }
    approved_summary = {
        "mission_id": mission.get("id"),
        "route_source": "start_request.waypoints",
        "route_is_approved_7_points": len(waypoints) == 7,
        "point_count": len(waypoints),
        "segment_count": max(0, len(waypoints) - 1),
        "unique_sample_count": unique_route_sample_count,
        "conflict_count": len(conflict_list),
        "conflict_count_unit": (
            "unique (route_kind,route_index,tree_id,part) tuples; "
            "one tuple may contain multiple offending samples"),
        "minimum_surface_distance_m": rounded(minimum_surface),
        "minimum_clearance_after_aircraft_radius_m": rounded(minimum_clearance),
        "minimum_conservative_clearance_lower_bound_m": rounded(minimum_conservative),
        "static_result": "PASS" if static_pass else "CONFLICTS_FOUND",
        "real_flight_collision_free": None,
    }
    report = {
        "schema": "approved-route-tree-clearance-v1",
        "evidence_type": "static_geometry_recheck_only",
        "approved_route": approved_summary,
        "mission_id": mission.get("id"),
        "mission_version": mission.get("version"),
        "mission_validated_flag": mission.get("validated"),
        "route_source": "start_request.waypoints",
        "route_is_approved_7_points": len(waypoints) == 7,
        "home_site": home,
        "coordinate_frame": (
            "Blender/Gazebo local x,y,z, +Z up; approved home_relative_ned x=north,y=east,"
            "relative_z=up; world_xyz=(home.x+east,home.y+north,home.z+up)"),
        "tree_base_coordinate": "CSV z as visual instance origin; ground_z intentionally not used",
        "tree_count": len(trees),
        "tree_coverage_count": len(trees),
        "tree_coverage": {
            "csv_rows": len(trees),
            "unique_tree_ids": len({tree["tree_id"] for tree in trees}),
            "with_trunk_and_canopy": len(trees),
            "variants": {str(key): sum(tree["variant"] == key for tree in trees)
                         for key in sorted(PROFILES)},
            "considered_by_conservative_lower_bound_at_every_position": len(trees),
            "geometry_detail_evaluated_tree_count": len(detailed_tree_ids),
            "pruning_note": (
                "Every position loops over all indexed trees. Exact closed-solid distance is "
                "computed only when the tree's horizontal-circumcircle/z-range lower bound can "
                "affect the global minimum or conflict threshold; skipped trees are farther."),
        },
        "route_point_count": len(waypoints),
        "route_segment_count": max(0, len(waypoints) - 1),
        "route_length_m": rounded(route_length),
        "sampling": {
            "step_m_max": sampling_step,
            "requested_step_m": sampling_step,
            "half_step_conservative_extension_m": half_step,
            "approved_point_evaluations": len(waypoints),
            "segment_evaluated_sample_count_including_duplicate_endpoints": (
                evaluated_sample_count - len(waypoints)),
            "evaluated_position_count_including_duplicate_endpoints": evaluated_sample_count,
            "unique_route_sample_count": unique_route_sample_count,
        },
        "thresholds": {
            "aircraft_bounding_sphere_radius_m": aircraft_radius,
            "aircraft_radius_source": (
                "explicit CLI parameter/default assumption 0.5m; not a verified x500_vision "
                "bounding-sphere measurement"),
            "additional_safety_margin_m": safety_margin,
            "minimum_net_clearance_threshold_m": 0.0,
            "required_surface_distance_at_sample_m": aircraft_radius + safety_margin,
            "conservative_surface_distance_threshold_m": (
                aircraft_radius + safety_margin + half_step),
            "conflict_rule": (
                "conflict when solid surface distance <= aircraft radius + safety margin + "
                "half sampling step at a route sample/tree; equality counts as contact. "
                "The half-step term is a Lipschitz bound for unsampled positions on straight segments."),
        },
        "geometry_definition": {
            "source": "prepare_orchard_details.PROFILES and SIDES; evaluator uses CSV z explicitly",
            "sides": SIDES,
            "trunk": {
                "bottom_radius_local_m": TRUNK_BOTTOM_RADIUS,
                "top_radius_local_m": TRUNK_TOP_RADIUS,
                "top_local_z": "min(2.35, profile.lower + 0.35)",
            },
            "canopy": {
                "ring_local_z": ["profile.lower",
                                 "lower + (top-lower)*0.53",
                                 "profile.top"],
                "ring_radius_multipliers_of_profile_radius": [0.58, 1.0, 0.08],
                "profile_radius_m": 1.8,
            },
            "per_tree_transform": "radii multiplied by CSV sx/sy; rotation_z around +Z; z_local multiplied by sz; base=CSV z",
            "distance_definition": "Euclidean distance to closed pentagonal frustum surface; 0 for a point inside the solid",
            "profiles": profiles,
        },
        "conflict_count": len(conflict_list),
        "conflicting_evaluated_position_count": len(conflict_positions),
        "sampled_contact_or_overlap_position_count": len(contact_positions),
        "conflict_sample_tree_part_record_count": conflict_record_count,
        "sampled_contact_tree_part_record_count": sampled_contact_record_count,
        "conflicting_tree_count": len(conflicting_trees),
        "conflicting_point_count": len(conflicting_points),
        "conflicting_segment_count": len(conflicting_segments),
        "conflicting_tree_ids": sorted(conflicting_trees),
        "minimum_surface_distance_m": rounded(minimum_surface),
        "minimum_clearance_m": rounded(minimum_clearance),
        "minimum_conservative_clearance_lower_bound_m": rounded(minimum_conservative),
        "minimum_location": None if global_best is None else {
            "route_kind": global_best["route_kind"],
            "route_index": global_best["route_index"],
            **global_best["context"],
            "sample_xyz": [rounded(value) for value in global_best["sample_xyz"]],
            "tree_id": global_best["tree_id"],
            "part": global_best["part"],
        },
        "static_route_clearance_pass": static_pass,
        "static_result": "PASS" if static_pass else "CONFLICTS_FOUND",
        "points": point_reports,
        "segments": segment_reports,
        "conflicts": conflict_list,
        "derived_route_crosscheck": route_derived_crosscheck(mission, waypoints),
        "inputs": inputs,
        "flight_regression": {
            "status": "not_run_by_this_script",
            "px4_or_gazebo_started": False,
            "real_flight_collision_free": None,
            "ac3_note": "仅覆盖 AC-3 的静态部分；完整/受控 PX4 飞行回归仍须单独执行并保留证据。",
        },
        "limitations": [
            "只检查 start_request 中已批准的 7 点折线及航点，不检查起飞、RTL、降落、悬停偏移、跟踪误差或备降路径。",
            "检查对象是五边形树干和三环树冠简化封闭包络，不是树叶、细枝、真实树体、地形、道路、停机坪或其他障碍物。",
            "飞机包围球半径是显式参数，不是机型实测；航线采样半步长只覆盖直线段上的采样间漏检，不覆盖控制偏差或动态扰动。",
            "静态无冲突不等于真实飞行无碰撞，也不构成避障、作业安全或真机安全认证。",
        ],
    }
    return report


def verify_actual_track(aircraft_radius, actual_run):
    """可选：以同一实体几何复核旧 status.jsonl，不修改任何飞行记录。"""
    run_dir = SOURCE / "results" / "orchard_live" / actual_run
    status_path = run_dir / "status.jsonl"
    rows = [json.loads(line) for line in status_path.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    mission = json.loads(MISSION_PATH.read_text(encoding="utf-8"))
    home, waypoints = approved_route(mission)
    all_trees = load_trees()
    # 与旧脚本一致，只复核 home 附近 95m 的实际轨迹树；报告明确该范围。
    trees = [tree for tree in all_trees
             if math.hypot(tree["x"] - home["x"], tree["y"] - home["y"]) < 95.0 + tree["bound_radius"]]
    holds = {waypoint["index"]: [] for waypoint in waypoints}
    for row in rows:
        index = row.get("waypoint_index")
        if row.get("mission_state") == "HOLD" and index in holds:
            holds[index].append(row)

    waypoint_report = []
    for waypoint in waypoints:
        errors = []
        for row in holds[waypoint["index"]]:
            pose = row.get("scene_pose") or {}
            north, east = pose.get("north_m"), pose.get("east_m")
            if north is not None and east is not None:
                errors.append(math.hypot(north - waypoint["north_m"], east - waypoint["east_m"]))
        waypoint_report.append({
            "index": waypoint["index"],
            "name": waypoint["name"],
            "hold_samples": len(holds[waypoint["index"]]),
            "horizontal_error_mean_m": rounded(sum(errors) / len(errors)) if errors else None,
            "horizontal_error_max_m": rounded(max(errors)) if errors else None,
        })

    minimum = None
    violations = []
    checked = 0
    for row in rows:
        pose = row.get("scene_pose") or {}
        if not row.get("armed") or (pose.get("up_m") or 0) < 1:
            continue
        north, east, up = pose.get("north_m"), pose.get("east_m"), pose.get("up_m")
        if north is None or east is None or up is None:
            continue
        point = (home["x"] + east, home["y"] + north, home["z"] + up)
        result = evaluate_position(point, trees, aircraft_radius)
        checked += 1
        if result["best_tree"] is not None:
            distance = result["best_distance"]
            if minimum is None or distance < minimum["surface_distance_m"]:
                minimum = {
                    "run_id": row.get("run_id"),
                    "server_time": row.get("server_time"),
                    "state": row.get("mission_state"),
                    "tree_id": result["best_tree"]["tree_id"],
                    "part": result["best_part"],
                    "surface_distance_m": rounded(distance),
                    "clearance_after_aircraft_radius_m": rounded(distance - aircraft_radius),
                    "sample_xyz": [rounded(value) for value in point],
                }
        for item in result["violations"]:
            violations.append({
                "run_id": row.get("run_id"),
                "server_time": row.get("server_time"),
                "state": row.get("mission_state"),
                "tree_id": item["tree_id"],
                "part": item["part"],
                "surface_distance_m": rounded(item["surface_distance_m"]),
                "clearance_after_aircraft_radius_m": rounded(
                    item["clearance_after_aircraft_radius_m"]),
            })
    violations.sort(key=lambda item: item["surface_distance_m"])
    return {
        "schema": "actual-track-tree-clearance-v2",
        "run_id": actual_run,
        "status_source": relative_source(status_path),
        "evidence_type": "historical_actual_track_sample_recheck",
        "coordinate_frame": "same home-relative NED to Blender/Gazebo mapping as approved route",
        "tree_base_coordinate": "CSV z; no actual_height_m",
        "tree_search_scope": "home 95m plus tree bound radius",
        "aircraft_bounding_sphere_radius_m": aircraft_radius,
        "waypoints": waypoint_report,
        "airborne_samples_checked": checked,
        "minimum": minimum,
        "sample_conflict_count": len(violations),
        "violations_sample": violations[:20],
        "limitation": "仅为离散历史状态样本的几何复核；未覆盖样本间运动、定位漂移和真实接触，不能证明真实飞行无碰撞。",
    }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aircraft-radius", type=float, default=DEFAULT_AIRCRAFT_RADIUS,
                        help="飞机包围球半径，米；默认 0.5")
    parser.add_argument("--sampling-step", type=float, default=DEFAULT_SAMPLING_STEP,
                        help="航线采样最大步长，米；必须 <=0.25")
    parser.add_argument("--safety-margin", type=float, default=0.0,
                        help="附加净空余量，米；默认 0")
    parser.add_argument("--output", type=Path, default=APPROVED_OUT,
                        help="批准航线 JSON 输出路径")
    parser.add_argument("--actual-track", action="store_true",
                        help="同时复核历史实际轨迹并写 actual_track_clearance.json")
    parser.add_argument("--actual-run", default="orchard_final_11",
                        help="历史轨迹运行目录名，默认 orchard_final_11")
    args = parser.parse_args()
    if args.aircraft_radius < 0 or not math.isfinite(args.aircraft_radius):
        parser.error("--aircraft-radius 必须是非负有限数")
    if args.safety_margin < 0 or not math.isfinite(args.safety_margin):
        parser.error("--safety-margin 必须是非负有限数")
    if not (0 < args.sampling_step <= DEFAULT_SAMPLING_STEP) or not math.isfinite(args.sampling_step):
        parser.error("--sampling-step 必须在 (0, 0.25] 内")
    return args


def main():
    args = parse_args()
    mission = json.loads(MISSION_PATH.read_text(encoding="utf-8"))
    trees = load_trees()
    report = check_approved_route(mission, trees, args.aircraft_radius,
                                  args.sampling_step, args.safety_margin)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("APPROVED_ROUTE_CLEARANCE", json.dumps({
        "output": str(args.output),
        "trees": report["tree_coverage_count"],
        "points": report["route_point_count"],
        "segments": report["route_segment_count"],
        "samples": report["sampling"]["unique_route_sample_count"],
        "conflicts": report["conflict_count"],
        "sampled_contact_positions": report["sampled_contact_or_overlap_position_count"],
        "minimum_clearance_m": report["minimum_clearance_m"],
        "minimum_conservative_clearance_m": report["minimum_conservative_clearance_lower_bound_m"],
        "static_result": report["static_result"],
        "flight_regression": report["flight_regression"]["status"],
    }, ensure_ascii=False))

    if args.actual_track:
        actual = verify_actual_track(args.aircraft_radius, args.actual_run)
        ACTUAL_OUT.write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
        print("ACTUAL_TRACK_CLEARANCE", json.dumps({
            "output": str(ACTUAL_OUT),
            "run_id": actual["run_id"],
            "samples": actual["airborne_samples_checked"],
            "conflicts": actual["sample_conflict_count"],
            "minimum": actual["minimum"],
        }, ensure_ascii=False))
    return 2 if report["conflict_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
