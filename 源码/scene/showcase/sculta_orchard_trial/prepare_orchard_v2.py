#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成果园 v2：全地形网格、4 区×2 机位、支路/步道与站点预留。

只写派生资产和 v2 清单，不修改 final_trees.csv、历史 drone_layout.json 或批准任务。
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
import shutil
import sys
from collections import defaultdict
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3]
SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
WEB = SCENE / "live_web"
PUBLIC = SOURCE / "platform" / "public" / "live-orchard"
DIST = SOURCE / "platform" / "dist" / "live-orchard"
EVIDENCE = SOURCE / "results" / "orchard_live" / "evidence"
sys.path.insert(0, str(SCENE))
import prepare_orchard_details as base  # noqa: E402

PAD_RADIUS = 2.35
PAD_TREE_CLEARANCE = 4.2
PAD_EDGE_SAFETY = 0.7
MAX_PAD_SLOPE = 0.20
PATH_TREE_CLEARANCE = 1.55


class TreeIndex:
    def __init__(self, rows):
        self.rows = rows
        self.bins = defaultdict(list)
        self._clearance_cache = {}
        for row in rows:
            x, y = float(row["x"]), float(row["y"])
            self.bins[(math.floor(x / 20), math.floor(y / 20))].append(row)

    def nearest(self, x, y):
        cx, cy = math.floor(x / 20), math.floor(y / 20)
        best = (math.inf, None)
        for radius in range(1, 8):
            for ix in range(cx - radius, cx + radius + 1):
                for iy in range(cy - radius, cy + radius + 1):
                    for row in self.bins.get((ix, iy), []):
                        distance = math.hypot(x - float(row["x"]), y - float(row["y"]))
                        if distance < best[0]:
                            best = (distance, row["tree_id"])
            if best[0] < radius * 20 - 20:
                break
        return best

    def count_within(self, x, y, radius):
        count = 0
        cx, cy = math.floor(x / 20), math.floor(y / 20)
        cells = math.ceil(radius / 20)
        for ix in range(cx - cells, cx + cells + 1):
            for iy in range(cy - cells, cy + cells + 1):
                for row in self.bins.get((ix, iy), []):
                    if math.hypot(x - float(row["x"]), y - float(row["y"])) <= radius:
                        count += 1
        return count

    def crown_radius(self, row):
        profile = base.PROFILES[int(row["variant"])]
        return profile["radius"] * max(float(row["sx"]), float(row["sy"]))

    def pad_clearance(self, x, y):
        """搜索邻近树并返回最小树冠表面净距，不能把未搜索当成 Infinity。"""
        cache_key = (round(x, 5), round(y, 5))
        if cache_key in self._clearance_cache:
            return dict(self._clearance_cache[cache_key])
        cx, cy = math.floor(x / 20), math.floor(y / 20)
        best = None
        found_radius = 0
        for search_radius in range(1, 9):
            for ix in range(cx - search_radius, cx + search_radius + 1):
                for iy in range(cy - search_radius, cy + search_radius + 1):
                    # 只查本圈，避免重复扫描内圈。
                    if (max(abs(ix - cx), abs(iy - cy)) != search_radius
                            and search_radius > 1):
                        continue
                    for row in self.bins.get((ix, iy), []):
                        distance = math.hypot(x - float(row["x"]), y - float(row["y"]))
                        crown = self.crown_radius(row)
                        surface = distance - crown
                        if best is None or surface < best["crown_surface_m"]:
                            best = {"trunk_center_m": distance,
                                    "crown_surface_m": surface,
                                    "crown_radius_m": crown,
                                    "tree_id": row["tree_id"],
                                    "required_trunk_center_m": crown + PAD_RADIUS + PAD_EDGE_SAFETY}
            if best is not None:
                found_radius = search_radius
                # 20m 分箱外圈的最坏可能树干距离；超过当前控制树后即可停止。
                lower_bound = max(0.0, (search_radius - 1) * 20.0 - 28.3)
                if lower_bound - 4.2 > best["crown_surface_m"]:
                    break
        if best is None:
            raise RuntimeError(f"机位 ({x:.2f},{y:.2f}) 160m 内无树，无法复核净空")
        best["search_cells"] = found_radius
        self._clearance_cache[cache_key] = dict(best)
        return best


def slope_at(terrain, x, y, epsilon=0.7):
    height = terrain.height_at
    return math.hypot(
        (height(x + epsilon, y) - height(x - epsilon, y)) / (2 * epsilon),
        (height(x, y + epsilon) - height(x, y - epsilon)) / (2 * epsilon),
    )


def point_segment_distance(x, y, segment):
    ax, ay, bx, by, width = segment
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length2))
    px, py = ax + t * dx, ay + t * dy
    return math.hypot(x - px, y - py), (px, py), t


def nearest_road(x, y, roads):
    best = None
    for road in roads:
        distance, anchor, t = point_segment_distance(x, y, road)
        if best is None or distance < best[0]:
            best = (distance, anchor, t, road)
    return best


def corridor_clearance(a, b, trees, samples=None, half_width=0.9):
    """返回通道边缘到最近树冠表面的最小值；half_width 是通行半宽。"""
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    count = samples or max(2, math.ceil(length / 0.8))
    worst = math.inf
    worst_id = None
    for index in range(count + 1):
        t = index / count
        x = a[0] + (b[0] - a[0]) * t
        y = a[1] + (b[1] - a[1]) * t
        clearance = trees.pad_clearance(x, y)
        edge_clearance = clearance["crown_surface_m"] - half_width
        if edge_clearance < worst:
            worst = edge_clearance
            worst_id = clearance["tree_id"]
    return worst, worst_id


def make_zone_candidate(segment, side, offset, along, trees, terrain, roads,
                        require_road_buffer=True, along_center=0.0):
    x1, y1, x2, y2, width = segment
    length = math.hypot(x2 - x1, y2 - y1)
    if length < 1:
        return None
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    nx, ny = -uy, ux
    center_x = ((x1 + x2) / 2 + ux * along_center
                + nx * side * offset)
    center_y = ((y1 + y2) / 2 + uy * along_center
                + ny * side * offset)
    valid = []
    # 不再强制两机关于道路对称：沿道路搜索多个独立点位，再选可连通的一对。
    for slot in (-2, -1, 0, 1, 2):
        x, y = center_x + ux * along * slot, center_y + uy * along * slot
        clearance = trees.pad_clearance(x, y)
        road_distance, _, _, _ = nearest_road(x, y, roads)
        slope = slope_at(terrain, x, y)
        required_road_distance = width * 0.5 + (2.0 if require_road_buffer else 0.0)
        if (clearance["trunk_center_m"] < PAD_TREE_CLEARANCE
                or clearance["crown_surface_m"] < PAD_RADIUS + PAD_EDGE_SAFETY
                or slope > MAX_PAD_SLOPE
                or road_distance < required_road_distance):
            continue
        z = terrain.height_at(x, y)
        if z is None:
            continue
        # 平台顶面按半径内最高地形找平，避免一侧悬空；记录所需基座高度。
        top = z
        edge_heights = [z]
        for angle in range(0, 360, 45):
            radians = math.radians(angle)
            for radius in (PAD_RADIUS * 0.65, PAD_RADIUS):
                edge_z = terrain.height_at(
                    x + math.cos(radians) * radius,
                    y + math.sin(radians) * radius)
                top = max(top, edge_z)
                edge_heights.append(edge_z)
        top += 0.10
        foundation_height = max(0.32, top - min(edge_heights) + 0.10)
        valid.append({"x": x, "y": y, "terrain_z": z, "pad_top_z": top,
                      "foundation_height_m": foundation_height,
                      "nearest_tree_m": clearance["trunk_center_m"],
                      "nearest_tree_id": clearance["tree_id"],
                      "crown_clearance": clearance,
                      "slope": slope, "road_center_distance_m": road_distance,
                      "yaw": math.atan2(-uy, ux)})
    best = None
    for first in range(len(valid)):
        for second in range(first + 1, len(valid)):
            pair = [valid[first], valid[second]]
            separation = math.hypot(pair[0]["x"] - pair[1]["x"],
                                    pair[0]["y"] - pair[1]["y"])
            if not 7.0 <= separation <= 23.0:
                continue
            bx = (pair[0]["x"] + pair[1]["x"]) / 2
            by = (pair[0]["y"] + pair[1]["y"]) / 2
            # 区中心同时是站址/道路交汇点，不能只检查两个机位。
            base_tree = trees.pad_clearance(bx, by)
            # 作业区必须仍在芒果林内，避免为了净空选到几十米无树的草坡。
            trees_35m = trees.count_within(bx, by, 35)
            if (base_tree["crown_surface_m"] < 1.3
                    or trees_35m < 30
                    or slope_at(terrain, bx, by) > 0.30
                    or terrain.height_at(bx, by) is None):
                continue
            road_distance, anchor, _, road = nearest_road(bx, by, roads)
            score = (min(pad["crown_clearance"]["crown_surface_m"] for pad in pair)
                     - 10 * max(pad["slope"] for pad in pair)
                     + min(separation, 16) * 0.12
                     + min(trees_35m, 45) * 0.16
                     + min(road_distance, 25) * 0.04)
            if best is None or score > best["score"]:
                best = {"base": (bx, by), "anchor": anchor, "pads": pair,
                        "road_segment": road,
                        "tangent": (ux, uy), "normal": (nx, ny), "score": score,
                        "pad_separation_m": separation}
    return best


def choose_zones(trees, terrain, roads):
    candidates = []
    for segment in roads:
        segment_length = math.hypot(segment[2] - segment[0], segment[3] - segment[1])
        for side in (-1, 1):
            for offset in (10, 13, 17, 21):
                for along_center in ((-0.33, 0.0, 0.33) if segment_length > 45 else (0.0,)):
                    candidate = make_zone_candidate(
                        segment, side, offset, 4.0, trees, terrain, roads,
                        along_center=along_center * segment_length)
                    if candidate:
                        candidates.append(candidate)
    home = base.HOME
    zones = []
    # 按相对 home 的方位角分桶，避免所有外围节点都沿同一条路排到一侧。
    # 桶宽 90°；先在每桶内选最优，再检查区间距。若某桶无地，明确报错而不是静默堆积。
    eligible = []
    for candidate in candidates:
        x, y = candidate["base"]
        dx, dy = x - home["x"], y - home["y"]
        distance_home = math.hypot(dx, dy)
        if distance_home < 55:
            continue
        angle = math.degrees(math.atan2(dy, dx)) % 360
        candidate["distance_home"] = distance_home
        candidate["angle_deg"] = angle
        candidate["quadrant"] = ["E", "N", "W", "S"][int((angle + 45) // 90) % 4]
        eligible.append(candidate)
    for quadrant in ("E", "N", "W"):
        remaining = [c for c in eligible if c["quadrant"] == quadrant and all(
            math.hypot(c["base"][0] - z["base"][0],
                       c["base"][1] - z["base"][1]) > 60 for z in zones)]
        remaining.sort(key=lambda c: min(c["distance_home"], 180) + c["score"] * 2,
                       reverse=True)
        best = None
        rejected = []
        # 只对排序后的候选做 A*；失败的孤岛点位不进入最终布局。
        for candidate in remaining:
            trial_pads = [{**pad, "id": f"TRIAL_{i}"}
                          for i, pad in enumerate(candidate["pads"])]
            try:
                route_access(candidate["anchor"], candidate["base"], trees, terrain, roads,
                             width=2.4, all_pads=trial_pads, search_radius=20)
                for i, pad in enumerate(candidate["pads"]):
                    route_access(candidate["base"], (pad["x"], pad["y"]),
                                 trees, terrain, roads, width=1.8,
                                 all_pads=trial_pads, destination_pad=f"TRIAL_{i}",
                                 search_radius=14)
                best = candidate
                break
            except RuntimeError as exc:
                rejected.append({"base": candidate["base"], "reason": str(exc)})
        if best is None:
            raise RuntimeError(f"外围作业区方位 {quadrant} 无道路可达候选；"
                               f"已淘汰 {len(rejected)} 个孤岛点位")
        best["sector"] = quadrant
        best["route_rejected_candidates"] = rejected[:20]
        zones.append(best)
    return zones


def route_access(start, goal, trees, terrain, roads, width=2.4,
                 all_pads=(), destination_pad=None, search_radius=34.0,
                 pad_radius=PAD_RADIUS, ignored_pad_ids=()):
    """在 1.25m 网格上用 A* 找绕树/避陡坡的短支路，再做线段简化。

    主路中心线到路缘属于既有路面；从路缘外才检查新辟通道树冠净空。
    返回世界 XY 折线。失败时抛错，绝不把直线穿树冠当作已连通道路。
    """
    grid = 1.25
    half = width / 2.0
    sx, sy = start
    gx, gy = goal
    if math.hypot(gx - sx, gy - sy) > search_radius:
        # 允许主路 anchor 到区中心略远，但限制搜索框，避免全图寻路。
        if math.hypot(gx - sx, gy - sy) > search_radius * 2.2:
            raise RuntimeError("接入点距离作业区过远，需另选道路锚点")
    min_x = min(sx, gx) - search_radius
    max_x = max(sx, gx) + search_radius
    min_y = min(sy, gy) - search_radius
    max_y = max(sy, gy) + search_radius

    def key(x, y):
        return (round(x / grid), round(y / grid))

    def point_valid(x, y, for_goal=False):
        if not (min_x <= x <= max_x and min_y <= y <= max_y):
            return False
        road_distance, _, _, road = nearest_road(x, y, roads)
        existing_road = road_distance <= road[4] / 2.0 - 0.15
        if not existing_road:
            tree = trees.pad_clearance(x, y)
            if tree["crown_surface_m"] - half < 0.10:
                return False
            if terrain.height_at(x, y) is None or slope_at(terrain, x, y) > 0.34:
                return False
        for pad in all_pads:
            if destination_pad and pad["id"] == destination_pad:
                continue
            if pad["id"] in ignored_pad_ids:
                continue
            if math.hypot(x - pad["x"], y - pad["y"]) < pad_radius + half:
                return False
        return True

    def segment_valid(a, b):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        count = max(1, math.ceil(length / 0.4))
        return all(point_valid(a[0] + (b[0] - a[0]) * i / count,
                               a[1] + (b[1] - a[1]) * i / count)
                   for i in range(count + 1))

    if not segment_valid((sx, sy), (sx, sy)):
        raise RuntimeError(f"道路起点不合规：{start}")
    if not destination_pad:
        goal_road, _, _, goal_road_segment = nearest_road(gx, gy, roads)
        goal_on_road = goal_road <= goal_road_segment[4] / 2.0 - 0.15
        if not goal_on_road and not point_valid(gx, gy):
            raise RuntimeError(f"道路终点缺少地形/净空：{goal}")
    start_key, goal_key = key(sx, sy), key(gx, gy)
    # 道路锚点和机位本身可能位于检查阈值边界；允许起点，邻接线段逐步复核。
    open_heap = [(0.0, 0.0, start_key)]
    came_from = {}
    cost_so_far = {start_key: 0.0}
    directions = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
                  (1, 1, math.sqrt(2)), (1, -1, math.sqrt(2)),
                  (-1, 1, math.sqrt(2)), (-1, -1, math.sqrt(2))]
    found = None
    for _ in range(24000):
        if not open_heap:
            break
        _, _, current = heapq.heappop(open_heap)
        if current == goal_key:
            found = current
            break
        cx, cy = current[0] * grid, current[1] * grid
        for dx, dy, step in directions:
            nx, ny = (current[0] + dx) * grid, (current[1] + dy) * grid
            nkey = (current[0] + dx, current[1] + dy)
            if not point_valid(nx, ny) and nkey != goal_key:
                continue
            # 每个候选线段都做连续采样，不能只检查 1.25m 网格顶点。
            if not segment_valid((cx, cy), (nx, ny)) and nkey != goal_key:
                continue
            new_cost = cost_so_far[current] + step
            if new_cost >= cost_so_far.get(nkey, math.inf):
                continue
            cost_so_far[nkey] = new_cost
            priority = new_cost + math.hypot(gx - nx, gy - ny) / grid
            heapq.heappush(open_heap, (priority, new_cost, nkey))
            came_from[nkey] = current
    if found is None:
        raise RuntimeError(f"无法为 ({sx:.1f},{sy:.1f})→({gx:.1f},{gy:.1f}) 找到合规绕树通道")
    keys = [found]
    while keys[-1] != start_key:
        keys.append(came_from[keys[-1]])
    keys.reverse()
    raw = [(sx, sy)] + [(k[0] * grid, k[1] * grid) for k in keys[1:-1]] + [(gx, gy)]
    # 只合并经过完整线段复核的共线/近共线点；禁止“简化后穿树”。
    simplified = [raw[0]]
    index = 1
    while index < len(raw) - 1:
        candidate_end = raw[index + 1]
        if segment_valid(simplified[-1], candidate_end):
            index += 1
            continue
        simplified.append(raw[index])
        index += 1
    simplified.append(raw[-1])
    return simplified


def plan_trail(zone, trees, terrain, all_pads):
    """从区中心朝背离主路方向贪心找一条株间人行/运输步道。"""
    bx, by = zone["base"]
    road_dx = zone["anchor"][0] - bx
    road_dy = zone["anchor"][1] - by
    length = math.hypot(road_dx, road_dy) or 1
    away = (-road_dx / length, -road_dy / length)
    points = [(bx, by)]
    x, y = bx, by
    for step in range(6):
        best = None
        base_angle = math.atan2(away[1], away[0])
        for delta in range(-60, 61, 15):
            angle = base_angle + math.radians(delta)
            nx_point = x + math.cos(angle) * 4.0
            ny_point = y + math.sin(angle) * 4.0
            clearance = trees.pad_clearance(nx_point, ny_point)
            slope = slope_at(terrain, nx_point, ny_point)
            if (clearance["crown_surface_m"] - 0.675 < 0.15
                    or slope > 0.30
                    or any(math.hypot(nx_point - pad["x"], ny_point - pad["y"])
                           < PAD_RADIUS + 0.4 for pad in all_pads)):
                continue
            score = clearance["crown_surface_m"] - slope * 3 - abs(delta) * 0.015
            if best is None or score > best[0]:
                best = (score, nx_point, ny_point,
                        clearance["crown_surface_m"], clearance["tree_id"])
        if best is None:
            break
        _, x, y, _, _ = best
        points.append((x, y))
    return points


def build_grass_blades(layout, terrain, roads, trees):
    """主坪半径25m高密度，其他三区半径24m；仅网页实例化草叶。

    全林地连续草皮由 terrain_full.json 负责。道路/机位/树干避让按实际半径，
    不把草叶密度与全地形覆盖混为一谈。
    """
    blades = []
    exclusions = defaultdict(int)
    zones = [{"id": "Z1", "x": base.HOME["x"], "y": base.HOME["y"], "radius": 25.0,
              "spacing": 0.215}]
    for zone in layout["zones"]:
        if zone["id"] == "Z1":
            continue
        zones.append({"id": zone["id"], "x": zone["base"][0], "y": zone["base"][1],
                      "radius": 24.0, "spacing": 0.30})
    all_pads = [pad for zone in layout["zones"] for pad in zone["pads"]]
    for zone in zones:
        radius = zone["radius"]
        spacing = zone["spacing"]
        grid_n = math.ceil(radius / spacing)
        for ix in range(-grid_n, grid_n + 1):
            for iy in range(-grid_n, grid_n + 1):
                gx, gy = ix * spacing, iy * spacing
                if gx * gx + gy * gy > radius * radius:
                    continue
                seed = ((ix + 4096) * 73856093) ^ ((iy + 4096) * 19349663)
                jx = ((seed & 1023) / 1023.0 - 0.5) * spacing * 0.9
                jy = (((seed >> 10) & 1023) / 1023.0 - 0.5) * spacing * 0.9
                x, y = zone["x"] + gx + jx, zone["y"] + gy + jy
                if any(math.hypot(x - pad["x"], y - pad["y"]) < PAD_RADIUS + 0.12
                       for pad in all_pads):
                    exclusions["pad"] += 1
                    continue
                if base.distance_to_roads(x, y, roads) < 0.12:
                    exclusions["road"] += 1
                    continue
                tree = trees.pad_clearance(x, y)
                if tree["trunk_center_m"] < 0.36:
                    exclusions["tree_trunk"] += 1
                    continue
                z = terrain.height_at(x, y)
                if z is None:
                    exclusions["terrain"] += 1
                    continue
                height = 0.16 + ((seed >> 20) & 255) / 255.0 * 0.20
                yaw = ((seed >> 8) & 4095) / 4095.0 * math.tau
                tint = 0.76 + ((seed >> 24) & 255) / 255.0 * 0.24
                blades.append([round(x, 5), round(y, 5), round(z + 0.026, 5),
                               round(yaw, 5), round(height, 4), round(tint, 4)])
    return blades, dict(exclusions)


def build_terrain(terrain):
    positions, uvs, colors = [], [], []
    vertices = terrain.vertices
    for ia, ib, ic in terrain.faces:
        for index in (ia, ib, ic):
            x, y, z = vertices[index]
            positions.extend((x, y, z + 0.012))
            uvs.extend((x / 2.0, y / 2.0))
            variation = (0.97 + 0.035 * math.sin(x * 0.19 + math.sin(y * 0.11) * 2.1)
                         + 0.018 * math.sin(y * 0.31 - x * 0.07))
            colors.extend((variation * 0.96, variation, variation * 0.91))
    return {"schema": "orchard-v2-full-terrain", "positions": positions,
            "uvs": uvs, "colors": colors,
            "triangle_count": len(terrain.faces),
            "texture_repeat_m": 2.0,
            "coverage": "all terrain.obj triangles; not a radius-limited overlay"}


def path_polyline_clearance(points, width, trees, terrain, all_pads, roads=None,
                            destination_pad=None, pad_radius=PAD_RADIUS,
                            ignored_pad_ids=()):
    """沿折线按 0.6m 采样，检查新辟路段树冠边缘和其他机位。"""
    worst = {"crown_edge_clearance_m": math.inf, "tree_id": None,
             "public_road_samples": 0, "offroad_samples": 0,
             "slope_max": 0.0, "pad_conflicts": [], "samples": 0}
    half_width = width / 2.0
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        count = max(1, math.ceil(length / 0.6))
        for index in range(count + 1):
            t = index / count
            x = a[0] + (b[0] - a[0]) * t
            y = a[1] + (b[1] - a[1]) * t
            road_distance, _, _, road = nearest_road(x, y, roads or [])
            existing_road = road_distance <= road[4] / 2.0 - 0.15
            if existing_road:
                worst["public_road_samples"] += 1
            else:
                worst["offroad_samples"] += 1
                worst["slope_max"] = max(worst["slope_max"], slope_at(terrain, x, y))
                tree = trees.pad_clearance(x, y)
                edge = tree["crown_surface_m"] - half_width
                if edge < worst["crown_edge_clearance_m"]:
                    worst["crown_edge_clearance_m"] = edge
                    worst["tree_id"] = tree["tree_id"]
                    worst["trunk_center_m"] = tree["trunk_center_m"]
                    worst["crown_radius_m"] = tree["crown_radius_m"]
            for pad in all_pads:
                # 道路末端允许进入目的机位边缘；不允许穿过其他机位。
                if destination_pad and pad["id"] == destination_pad:
                    continue
                if pad["id"] in ignored_pad_ids:
                    continue
                if math.hypot(x - pad["x"], y - pad["y"]) < pad_radius + half_width:
                    conflict = pad["id"]
                    if conflict not in worst["pad_conflicts"]:
                        worst["pad_conflicts"].append(conflict)
    if not math.isfinite(worst["crown_edge_clearance_m"]):
        worst["crown_edge_clearance_m"] = None
    else:
        worst["crown_edge_clearance_m"] = round(worst["crown_edge_clearance_m"], 4)
    worst["slope_max"] = round(worst["slope_max"], 4)
    worst["pass"] = ((worst["crown_edge_clearance_m"] is None
                      or worst["crown_edge_clearance_m"] >= 0.10)
                     and worst["slope_max"] <= 0.36
                     and not worst["pad_conflicts"])
    return worst


def road_graph_connectivity(zones, ribbons, roads):
    """主路 anchor—区中心—机位为显式路径；端点用 0.05m 容差核对。"""
    result = {}
    for zone in zones:
        bx, by = zone["base"]
        connected_pads = []
        for pad in zone["pads"]:
            end = (pad["x"], pad["y"])
            link = next((r for r in ribbons
                         if r["name"] == f'{zone["id"]}_{pad["id"]}_link'), None)
            if math.hypot(end[0] - bx, end[1] - by) <= 0.5:
                linked = True
            else:
                linked = bool(link and (
                    math.hypot(link["points"][0][0] - bx, link["points"][0][1] - by) <= 0.05
                    or math.hypot(link["points"][-1][0] - bx, link["points"][-1][1] - by) <= 0.05
                ) and (
                    math.hypot(link["points"][0][0] - end[0], link["points"][0][1] - end[1]) <= 0.05
                    or math.hypot(link["points"][-1][0] - end[0], link["points"][-1][1] - end[1]) <= 0.05
                ))
            connected_pads.append({"pad_id": pad["id"], "linked_to_zone_base": linked})
        spur = next((r for r in ribbons if r["name"] == f'{zone["id"]}_road_spur'), None)
        anchor = zone["anchor"]
        road_distance, _, _, road = nearest_road(anchor[0], anchor[1], roads)
        anchor_on_public_road = road_distance <= road[4] / 2.0 + 0.05
        spur_base_linked = bool(spur and (
            math.hypot(spur["points"][0][0] - bx, spur["points"][0][1] - by) <= 0.05
            or math.hypot(spur["points"][-1][0] - bx, spur["points"][-1][1] - by) <= 0.05
        ))
        result[zone["id"]] = {
            "spur_to_public_road": bool(spur and len(spur["points"]) >= 2
                                        and anchor_on_public_road),
            "road_anchor_distance_m": round(road_distance, 4),
            "road_width_m": road[4], "spur_base_linked": spur_base_linked,
            "road_anchor_xy": zone["anchor"], "base_xy": zone["base"],
            "pads": connected_pads,
            "all_pads_connected": all(p["linked_to_zone_base"] for p in connected_pads),
        }
    return result


def densify_path(points, spacing=0.8):
    result = [tuple(points[0])]
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        count = max(1, math.ceil(length / spacing))
        for index in range(1, count + 1):
            t = index / count
            result.append((a[0] + (b[0] - a[0]) * t,
                           a[1] + (b[1] - a[1]) * t))
    return result


def ribbon(points, width, terrain, name, kind):
    """沿中心线生成贴地带状网格；折角使用斜接，避免道路一节节断开。"""
    points = densify_path(points)
    vertices, uvs, indices = [], [], []
    distance_along = 0.0
    heights = []
    for index, (x, y) in enumerate(points):
        if index:
            distance_along += math.hypot(x - points[index-1][0], y - points[index-1][1])
        previous = points[max(0, index-1)]
        following = points[min(len(points)-1, index+1)]
        dx, dy = following[0] - previous[0], following[1] - previous[1]
        length = math.hypot(dx, dy) or 1
        nx, ny = -dy / length, dx / length
        # 斜接向量：相邻两段法线之和；限制极端折角，防止尖刺。
        if 0 < index < len(points) - 1:
            pdx, pdy = x - previous[0], y - previous[1]
            plen = math.hypot(pdx, pdy) or 1
            pnx, pny = -pdy / plen, pdx / plen
            nx, ny = pnx + nx, pny + ny
            nlen = math.hypot(nx, ny) or 1
            nx, ny = nx / nlen, ny / nlen
            miter = max(0.65, min(1.8, (pnx * nx + pny * ny)))
        else:
            miter = 1.0
        for side in (-1, 1):
            px, py = x + nx * side * width / (2 * miter), y + ny * side * width / (2 * miter)
            z = terrain.height_at(px, py)
            if z is None:
                z = terrain.height_at(x, y)
            if z is None and heights:
                z = heights[-1]
            if z is None:
                raise RuntimeError(f"道路 {name} 在 ({px:.2f},{py:.2f}) 缺少地形")
            heights.append(z)
            vertices.extend((px, py, z + 0.055))
            uvs.extend((0 if side < 0 else 1, distance_along / 2.0))
        if index:
            base = index * 2
            # 法线朝上（Blender +Z），供 Web/Three 与常规背面裁剪使用。
            indices.extend((base-2, base, base-1, base-1, base, base+1))
    return {"name": name, "kind": kind, "width_m": width,
            "points": points, "positions": vertices, "uvs": uvs, "indices": indices}


def main():
    rows = base.load_trees()
    terrain = base.ObjTerrain(base.MESHES / "terrain.obj")
    roads = base.road_segments()
    trees = TreeIndex(rows)
    zones = choose_zones(trees, terrain, roads)
    home = base.HOME
    home_terrain = terrain.height_at(home["x"], home["y"])
    home_clearance = trees.pad_clearance(home["x"], home["y"])
    all_zones = [{
        "id": "Z1", "sector": "HOME", "base": [home["x"] + 6.0, home["y"] - 5.0],
        "anchor": nearest_road(home["x"] + 6.0, home["y"] - 5.0, roads)[1],
        "pads": [{
            "id": "UAV_01", "x": home["x"], "y": home["y"],
            "pad_top_z": home["z"] + 0.24, "terrain_z": home_terrain,
            "nearest_tree_m": trees.nearest(home["x"], home["y"])[0],
            "crown_clearance": home_clearance,
            "clearance_exception": "historical main pad; requires crown trimming or explicit acceptance if below threshold",
            "slope": slope_at(terrain, home["x"], home["y"]),
            "yaw": 0.0, "existing_main_pad": True,
        }],
        "station": {"type": "central_maintenance_reserved", "planned": True,
                     "charging": False, "battery_swap": False},
    }]
    # Z1 第二机位复用旧布局已验证的 uav_display_02；不重新引入拥挤点位。
    old_layout = json.loads((SCENE / "drone_layout.json").read_text(encoding="utf-8"))
    second_source = next(d for d in old_layout["drones"] if d["id"] == "uav_display_02")
    sx, sy = second_source["x"], second_source["y"]
    nearest, nearest_id = trees.nearest(sx, sy)
    second_clearance = trees.pad_clearance(sx, sy)
    slope = slope_at(terrain, sx, sy)
    road_distance, anchor, _, _ = nearest_road(sx, sy, roads)
    second_top = terrain.height_at(sx, sy) + 0.10
    second_pad = {
        "x": sx, "y": sy, "terrain_z": terrain.height_at(sx, sy),
        "pad_top_z": second_top,
        "foundation_height_m": 0.32,
        "nearest_tree_m": nearest, "nearest_tree_id": nearest_id,
        "crown_clearance": second_clearance,
        "slope": slope, "road_center_distance_m": road_distance,
        "yaw": second_source["yaw_gazebo"], "id": "UAV_02",
    }
    second_pad["road_center_distance_m"], second_anchor, _, _ = nearest_road(sx, sy, roads)
    all_zones[0]["pads"].append(second_pad)
    # 区中心放在两机之间，主支路和两条机位连接线都显式生成，不能漏掉主机位。
    all_zones[0]["base"] = [(home["x"] + sx) / 2.0, (home["y"] + sy) / 2.0]
    all_zones[0]["anchor"] = list(nearest_road(*all_zones[0]["base"], roads)[1])
    all_zones[0]["second_pad_original_anchor"] = list(second_anchor)

    for zi, zone in enumerate(zones, start=2):
        pads = []
        for pi, pad in enumerate(zone["pads"], start=1):
            pad = dict(pad)
            pad["id"] = f"UAV_{(zi-1)*2+pi:02d}"
            pads.append(pad)
        all_zones.append({
            "id": f"Z{zi}", "sector": zone["sector"], "base": list(zone["base"]),
            "anchor": list(zone["anchor"]), "pads": pads,
            "station": {"type": "power_data_interface_reserved", "planned": True,
                        "charging": False, "battery_swap": False},
        })

    all_pads = []
    for zone in all_zones:
        for pad in zone["pads"]:
            all_pads.append({**pad, "zone_id": zone["id"]})

    ribbons = []
    path_audits = []
    for zone in all_zones:
        bx, by = zone["base"]
        anchor = zone["anchor"]
        spur = route_access(anchor, (bx, by), trees, terrain, roads,
                            width=2.4, all_pads=all_pads, search_radius=28)
        spur_mesh = ribbon(spur, 2.4, terrain, f'{zone["id"]}_road_spur', "road_spur")
        ribbons.append(spur_mesh)
        path_audits.append({"name": spur_mesh["name"], "kind": "road_spur",
                            **path_polyline_clearance(spur, 2.4, trees, terrain, all_pads, roads)})
        for pad in zone["pads"]:
            end = (pad["x"], pad["y"])
            if math.hypot(end[0]-bx, end[1]-by) > 0.5:
                points = route_access((bx, by), end, trees, terrain, roads,
                                      width=1.8, all_pads=all_pads,
                                      destination_pad=pad["id"], search_radius=18)
                link = ribbon(points, 1.8, terrain,
                              f'{zone["id"]}_{pad["id"]}_link', "pad_link")
                ribbons.append(link)
                path_audits.append({"name": link["name"], "kind": "pad_link",
                                    **path_polyline_clearance(
                                        points, 1.8, trees, terrain, all_pads, roads, pad["id"])})
        # 从区中心朝背离主路方向进入株间；目标点不可达时逐步缩短距离。
        road_dx, road_dy = bx - anchor[0], by - anchor[1]
        road_length = math.hypot(road_dx, road_dy) or 1.0
        ux, uy = road_dx / road_length, road_dy / road_length
        trail = None
        for angle_offset in (0.0, -0.52, 0.52, -1.05, 1.05, 1.57, -1.57):
            cos_a, sin_a = math.cos(angle_offset), math.sin(angle_offset)
            dx, dy = ux * cos_a - uy * sin_a, ux * sin_a + uy * cos_a
            for distance in (22.0, 16.0, 10.0):
                goal = (bx + dx * distance, by + dy * distance)
                try:
                    candidate = route_access((bx, by), goal, trees, terrain, roads,
                                             width=1.35, all_pads=all_pads,
                                             search_radius=18)
                    if path_polyline_clearance(candidate, 1.35, trees, terrain,
                                               all_pads, roads)["pass"]:
                        if trail is None or len(candidate) > len(trail):
                            trail = candidate
                        break
                except RuntimeError:
                    continue
            if trail is not None:
                break
        if trail is None and zone["id"] == "Z1":
            # 主坪本身连接既有主路，保留绕开机位的短步行联络线。
            trail = route_access((bx, by), (home["x"], home["y"]),
                                 trees, terrain, roads, width=1.35,
                                 all_pads=all_pads, destination_pad="UAV_01",
                                 search_radius=14)
        if trail is None:
            raise RuntimeError(f'{zone["id"]} 未找到可步行株间通道')
        zone["pedestrian_trail"] = trail
        if len(trail) >= 2:
            walking = ribbon(trail, 1.35, terrain,
                             f'{zone["id"]}_pedestrian_trail', "pedestrian_trail")
            ribbons.append(walking)
            path_audits.append({"name": walking["name"], "kind": "pedestrian_trail",
                                **path_polyline_clearance(
                                    trail, 1.35, trees, terrain, all_pads, roads)})
    # 既有主路也做加密贴地视觉覆盖，修复长线段跨坡时被地形截断；
    # 不修改 manifest 中心线/宽度，也不把既有开放路面算作新伐通道。
    manifest = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))
    public_road_count = 0
    for road in manifest.get("roads", []):
        points = [(float(p[0]), float(p[1])) for p in road.get("centerline", [])]
        if len(points) < 2:
            continue
        mesh = ribbon(points, float(road.get("width_m", 5.0)), terrain,
                      f'PUBLIC_{road["name"]}', "public_road")
        ribbons.append(mesh)
        public_road_count += 1

    failed_paths = [p for p in path_audits if not p["pass"]]
    connectivity = road_graph_connectivity(all_zones, ribbons, roads)
    failed_connections = [z for z, item in connectivity.items()
                          if not item["spur_to_public_road"]
                          or not item["spur_base_linked"]
                          or not item["all_pads_connected"]]
    if failed_connections:
        raise RuntimeError(f"机位路网不连通：{failed_connections}")
    if failed_paths:
        # 不能把穿树冠/穿其他机位的道路标成可用；重新选址或人工批准例外后才能发布。
        raise RuntimeError("道路净空审计失败：" + json.dumps(failed_paths, ensure_ascii=False))

    drones = []
    for zone in all_zones:
        for pad in zone["pads"]:
            index = len(drones)
            dynamic = index == 0  # 阶段 A 兼容现有网页；B 阶段全部改独立 PX4。
            drones.append({
                "id": f"uav_v2_{index+1:02d}", "legacy_display_id": (
                    "uav_live_01" if index == 0 else f"uav_display_{index:02d}"),
                "role": "px4_sitl" if dynamic else "px4_sitl_target_display_only",
                "dynamic": dynamic, "px4_instance": index,
                "zone_id": zone["id"], "pad_id": pad["id"],
                "x": pad["x"], "y": pad["y"], "z": pad["pad_top_z"] + 0.235,
                "ground_z": pad["terrain_z"], "pad_top_z": pad["pad_top_z"],
                "foundation_height_m": pad.get("foundation_height_m", 0.58),
                "yaw_gazebo": pad["yaw"], "scale": 0.88 if not dynamic else 1.0,
                "target_px4": True, "power_interface_reserved": True,
            })
    layout = {
        "schema": "mango-drone-layout-v2", "phase": "A_visual_1_dynamic_7_target_px4",
        "count": 8, "dynamic_count": 1, "display_count": 7,
        "target_px4_count": 8, "home": home,
        "coordinate_frame": "Blender/Gazebo local x,y,z; yaw around +Z",
        "zones": all_zones, "drones": drones,
        "clearance_policy": {"pad_radius_m": PAD_RADIUS,
                             "trunk_center_min_m": PAD_TREE_CLEARANCE,
                             "crown_rule": "trunk center >= measured crown radius + pad radius + 0.7m",
                             "pad_edge_safety_m": PAD_EDGE_SAFETY,
                             "max_pad_slope": MAX_PAD_SLOPE,
                             "path_trunk_center_min_m": PATH_TREE_CLEARANCE},
        "station_note": "仅站址、棚体和电/通信接口预留；未实现充电、换电或维修自动化。",
        "historical_layout": "drone_layout.json preserved for R7; not overwritten",
    }
    terrain_web = build_terrain(terrain)
    grass_blades, grass_exclusions = build_grass_blades(layout, terrain, roads, trees)
    paths_web = {"schema": "orchard-v2-path-ribbons", "home": home,
                 "ribbons": ribbons}
    grass_path = WEB / "grass_near_home.json"
    grass_web = json.loads(grass_path.read_text(encoding="utf-8"))
    # 保留旧 positions/uvs 作为 fallback；v2 前端在 fullTerrain 存在时隐藏旧圆网格。
    grass_web["blades"] = grass_blades
    grass_web["blade_scope"] = "Z1 radius25m + Z2/Z3/Z4 radius24m; full terrain material handles all ground"
    grass_web["blade_exclusions_v2"] = grass_exclusions
    for name, payload in [("drone_layout_v2.json", layout),
                          ("terrain_full.json", terrain_web),
                          ("paths_v2.json", paths_web),
                          ("grass_near_home.json", grass_web)]:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False)
        (WEB / name).write_text(text, encoding="utf-8")
        PUBLIC.mkdir(parents=True, exist_ok=True)
        shutil.copy2(WEB / name, PUBLIC / name)
        if DIST.is_dir():
            shutil.copy2(WEB / name, DIST / name)
    # 审计摘要保留可读缩进，路径中心线和净距可核查。
    summary = {
        "layout_sha256": hashlib.sha256((WEB / "drone_layout_v2.json").read_bytes()).hexdigest(),
        "zone_count": len(all_zones), "pad_count": len(drones),
        "zones": [{**{k: v for k, v in zone.items() if k != "pads"},
                   "pads": zone["pads"]} for zone in all_zones],
        "path_count": len(ribbons),
        "path_kinds": {kind: sum(r["kind"] == kind for r in ribbons)
                       for kind in ("road_spur", "pad_link", "pedestrian_trail")},
        "path_audits": path_audits,
        "road_connectivity": connectivity,
        "pad_separation_min_m": min(
            math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            for index, a in enumerate(drones) for b in drones[index + 1:]),
        "planned_station_count": sum(z["station"]["planned"] is True for z in all_zones),
        "terrain_triangles": terrain_web["triangle_count"],
        "grass_blade_count": len(grass_blades),
        "grass_blade_exclusions": grass_exclusions,
        "old_mission_sha256": hashlib.sha256((SCENE / "orchard_mission.json").read_bytes()).hexdigest(),
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "orchard_v2_infrastructure.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    print("ORCHARD_V2_OK", json.dumps({"zones": len(all_zones), "pads": len(drones),
                                       "paths": len(ribbons),
                                       "terrain_triangles": terrain_web["triangle_count"]},
                                      ensure_ascii=False))
    for zone in all_zones:
        print("ZONE", zone["id"], zone["sector"], "base", [round(v, 2) for v in zone["base"]],
              "pads", [(p["id"], round(p["x"], 1), round(p["y"], 1),
                        round(p["nearest_tree_m"], 2)) for p in zone["pads"]],
              "trail_points", len(zone.get("pedestrian_trail", [])))


if __name__ == "__main__":
    main()
