#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成树木简化碰撞、8 机布局和近景草地叠加；只写 live 资产目录。

可用普通 Python 执行，不依赖 bpy。树位来自 final_trees.csv；冠层剖面来自
Blender 对 5 个变体材质顶点的只读包围盒测量（2026-12-15）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
MESHES = HERE / "gazebo_import" / "orchard_static" / "meshes"
LIVE = HERE / "gazebo_import" / "orchard_live"
DETAIL_MESHES = LIVE / "meshes"
MATERIALS = LIVE / "materials"
WEB = HERE / "live_web"
RESULTS = HERE.parents[2] / "results" / "orchard_live" / "evidence"
HOME = {"x": 14.960386276245117, "y": -15.149575233459473, "z": 0.3212890625}

# 局部米制；每株再乘 CSV 的 sx/sy/sz。lower/top 来自 foliage 材质顶点。
PROFILES = {
    1: {"lower": 0.672, "top": 3.000, "radius": 1.80},
    2: {"lower": 1.000, "top": 3.400, "radius": 1.80},
    3: {"lower": 0.907, "top": 3.800, "radius": 1.80},
    4: {"lower": 0.817, "top": 4.100, "radius": 1.80},
    5: {"lower": 0.950, "top": 4.400, "radius": 1.80},
}
SIDES = 5


def load_trees():
    with (HERE / "final_trees.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"tree_id", "variant", "x", "y", "z", "ground_z", "sx", "sy", "sz", "rotation_z"}
    if len(rows) != 4921 or not required.issubset(rows[0]):
        raise RuntimeError(f"树位数据不完整：{len(rows)} 行，字段 {sorted(required - set(rows[0]))}")
    if len({r["tree_id"] for r in rows}) != 4921:
        raise RuntimeError("tree_id 不唯一")
    return rows


class ObjTerrain:
    """只解析顶点和三角形，供地形高度与草地遮罩使用。"""

    def __init__(self, path: Path):
        self.vertices = []
        self.faces = []
        self.bins = {}
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("v "):
                self.vertices.append(tuple(float(v) for v in line.split()[1:4]))
            elif line.startswith("f "):
                face = []
                for token in line.split()[1:4]:
                    face.append(int(token.split("/")[0]) - 1)
                if len(face) == 3:
                    face_index = len(self.faces)
                    self.faces.append(tuple(face))
                    points = [self.vertices[i] for i in face]
                    min_cx = math.floor(min(p[0] for p in points) / 8)
                    max_cx = math.floor(max(p[0] for p in points) / 8)
                    min_cy = math.floor(min(p[1] for p in points) / 8)
                    max_cy = math.floor(max(p[1] for p in points) / 8)
                    for cx in range(min_cx, max_cx + 1):
                        for cy in range(min_cy, max_cy + 1):
                            self.bins.setdefault((cx, cy), []).append(face_index)

    def height_at(self, x, y):
        best = None
        cx, cy = math.floor(x / 8), math.floor(y / 8)
        nearby = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nearby.update(self.bins.get((cx + dx, cy + dy), []))
        for face_index in nearby:
            ia, ib, ic = self.faces[face_index]
            a, b, c = self.vertices[ia], self.vertices[ib], self.vertices[ic]
            minx = min(a[0], b[0], c[0]) - 0.05
            maxx = max(a[0], b[0], c[0]) + 0.05
            miny = min(a[1], b[1], c[1]) - 0.05
            maxy = max(a[1], b[1], c[1]) + 0.05
            if not (minx <= x <= maxx and miny <= y <= maxy):
                continue
            den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(den) < 1e-9:
                continue
            wa = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / den
            wb = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / den
            wc = 1 - wa - wb
            if min(wa, wb, wc) < -0.02:
                continue
            z = wa * a[2] + wb * b[2] + wc * c[2]
            best = z if best is None else best
            if abs(z - HOME["z"]) < abs(best - HOME["z"]):
                best = z
        return best


def add_mesh(writer, name, rings, indices):
    """rings: [[(x,y,z), ...], ...]；indices 为环连接方式由调用方生成。"""
    start = len(writer["v"])
    writer["o"].append(name)
    for ring in rings:
        writer["v"].extend(ring)
    for face in indices:
        writer["f"].append(tuple(start + i for i in face))


def cylinder_indices(offset, rings=2, sides=SIDES, caps=True):
    faces = []
    for band in range(rings - 1):
        a = offset + band * sides
        b = a + sides
        for i in range(sides):
            j = (i + 1) % sides
            # 环按 +Z 俯视逆时针排列；此绕序使侧面法线向外。
            faces.extend([(a + i, a + j, b + j), (a + i, b + j, b + i)])
    if caps:
        for i in range(1, sides - 1):
            faces.append((offset, offset + i + 1, offset + i))
            top = offset + (rings - 1) * sides
            faces.append((top, top + i, top + i + 1))
    return faces


def canopy_indices(offset, sides=SIDES):
    faces = cylinder_indices(offset, rings=3, sides=sides, caps=True)
    return faces


def write_collision_obj(path, triangles):
    """逐三角形展开并写法线，满足 Assimp/Gazebo 对 normal count=vertex count 的要求。"""
    lines = ["# simplified collision proxy; per-face vertices and normals",
             f"o {path.stem}"]
    vertex_index = 1
    face_lines = []
    for a, b, c in triangles:
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1],
             u[2] * v[0] - u[0] * v[2],
             u[0] * v[1] - u[1] * v[0])
        length = math.sqrt(sum(x * x for x in n)) or 1.0
        n = tuple(x / length for x in n)
        for point in (a, b, c):
            lines.append(f"v {point[0]:.6f} {point[1]:.6f} {point[2]:.6f}")
            lines.append(f"vn {n[0]:.5f} {n[1]:.5f} {n[2]:.5f}")
        face_lines.append(f"f {vertex_index}//{vertex_index} {vertex_index+1}//{vertex_index+1} {vertex_index+2}//{vertex_index+2}")
        vertex_index += 3
    lines.extend(face_lines)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def build_tree_collisions(trees):
    DETAIL_MESHES.mkdir(parents=True, exist_ok=True)
    chunks = {}
    chunk_size = 96.0
    coverage = []
    for row in trees:
        variant = int(row["variant"])
        profile = PROFILES[variant]
        x, y = float(row["x"]), float(row["y"])
        # tree_instances/Blender 的实例原点是 z；ground_z 低约 8 mm，
        # 碰撞必须与视觉实例使用同一基准，避免系统性位置偏差。
        base = float(row["z"])
        sx, sy, sz = float(row["sx"]), float(row["sy"]), float(row["sz"])
        yaw = float(row["rotation_z"])
        cos, sin = math.cos(yaw), math.sin(yaw)
        key = (math.floor(x / chunk_size), math.floor(y / chunk_size))

        def ring(z_local, radius, radii_scale=1.0):
            points = []
            for i in range(SIDES):
                angle = 2 * math.pi * i / SIDES
                lx = math.cos(angle) * radius * sx * radii_scale
                ly = math.sin(angle) * radius * sy * radii_scale
                points.append((x + lx * cos - ly * sin,
                               y + lx * sin + ly * cos,
                               base + z_local * sz))
            return points

        trunk_top = min(2.35, profile["lower"] + 0.35)
        local = {"trunk": (ring(0.0, 0.18), ring(trunk_top, 0.105)),
                 "canopy": (ring(profile["lower"], profile["radius"], 0.58),
                            ring(profile["lower"] + (profile["top"] - profile["lower"]) * 0.53,
                                 profile["radius"], 1.0),
                            ring(profile["top"], profile["radius"], 0.08))}
        tree_coverage = {
            "tree_id": row["tree_id"], "variant": variant,
            "origin": {"x": x, "y": y, "z": base},
            "scale": {"sx": sx, "sy": sy, "sz": sz},
            "rotation_z": yaw, "chunks": {}, "first_vertices": {},
        }
        for kind, rings in local.items():
            faces = cylinder_indices(0, rings=len(rings))
            points = [point for current in rings for point in current]
            target = chunks.setdefault((kind, *key), [])
            target.extend(tuple(points[i] for i in face) for face in faces)
            chunk_name = f"tree_{kind}_c{key[0]}_{key[1]}.obj"
            tree_coverage["chunks"][kind] = chunk_name
            # 每树每种代理的首环首点用于回读 OBJ 后逐树核验；
            # 它不是树心，树心与变换参数另存，避免把半径偏移误当位置误差。
            tree_coverage["first_vertices"][kind] = [round(v, 6) for v in points[0]]
        coverage.append(tree_coverage)

    manifest_chunks = []
    totals = {}
    active_files = set()
    for (kind, cx, cy), triangles in sorted(chunks.items()):
        name = f"tree_{kind}_c{cx}_{cy}.obj"
        path = DETAIL_MESHES / name
        write_collision_obj(path, triangles)
        active_files.add(name)
        manifest_chunks.append({"kind": kind, "cell": [cx, cy], "file": name,
                                 "uri": f"model://orchard_live/meshes/{name}",
                                 "triangles": len(triangles),
                                 "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        totals[kind] = totals.get(kind, 0) + len(triangles)
    # 树位或分块变化后，旧 OBJ 不应继续留在资产目录中冒充当前覆盖。
    for stale in DETAIL_MESHES.glob("tree_*_c*_*.obj"):
        if stale.name not in active_files:
            stale.unlink()
    coverage_stats = verify_collision_coverage(trees, coverage)
    (LIVE / "tree_collision_coverage.json").write_text(
        json.dumps({"schema": "mango-tree-collision-coverage-v1", **coverage_stats,
                    "trees": coverage}, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8")
    payload = {"chunk_size_m": chunk_size, "chunks": manifest_chunks,
               "total_triangles": sum(totals.values()), "triangles_by_kind": totals,
               "tree_count": len(trees), "coverage": {k: v for k, v in coverage_stats.items()
                                                     if k != "tree_count"},
               "normal_policy": "per-triangle vertex normals",
               "base_frame": "final_trees.csv z (visual instance origin)"}
    (LIVE / "tree_collision_chunks.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {**totals, "chunks": len(manifest_chunks), "triangles": sum(totals.values()),
            "coverage_verified": coverage_stats["verified_tree_kind_count"]}


def verify_collision_coverage(trees, coverage):
    """回读实际 OBJ，逐树验证 trunk/canopy 首环顶点与所属分块均存在。"""
    if len(coverage) != len(trees):
        raise RuntimeError("逐树覆盖清单数量不一致")
    by_id = {item["tree_id"]: item for item in coverage}
    if len(by_id) != len(trees):
        raise RuntimeError("逐树覆盖清单存在重复 ID")
    expected = {}
    max_origin_error = 0.0
    for row in trees:
        item = by_id[row["tree_id"]]
        for axis, field in (("x", "x"), ("y", "y"), ("z", "z")):
            error = abs(item["origin"][axis] - float(row[field]))
            max_origin_error = max(max_origin_error, error)
            if error > 1e-5:
                raise RuntimeError(f"{row['tree_id']} {axis} 位置误差 {error}")
        if set(item["chunks"]) != {"trunk", "canopy"}:
            raise RuntimeError(f"{row['tree_id']} 缺少 trunk/canopy 覆盖记录")
        yaw = float(row["rotation_z"])
        sx, sz = float(row["sx"]), float(row["sz"])
        for kind in ("trunk", "canopy"):
            radius = 0.18 if kind == "trunk" else PROFILES[int(row["variant"])]["radius"] * 0.58
            z_local = 0.0 if kind == "trunk" else PROFILES[int(row["variant"])]["lower"]
            # 独立按首环 angle=0 重建锚点，而不是只相信生成器写入的覆盖清单。
            point = (float(row["x"]) + radius * sx * math.cos(yaw),
                     float(row["y"]) + radius * sx * math.sin(yaw),
                     float(row["z"]) + z_local * sz)
            point = tuple(round(v, 6) for v in point)
            if any(abs(a - b) > 1e-5 for a, b in zip(point, item["first_vertices"][kind])):
                raise RuntimeError(f"{row['tree_id']} {kind} 锚点与 CSV 变换不一致")
            filename = item["chunks"][kind]
            expected.setdefault(filename, {}).setdefault(point, []).append(
                f"{row['tree_id']}:{kind}")
    found = set()
    for filename, points in expected.items():
        path = DETAIL_MESHES / filename
        if not path.is_file():
            raise RuntimeError(f"碰撞分块不存在：{filename}")
        remaining = set(points)
        with path.open(encoding="ascii") as handle:
            for line in handle:
                if not line.startswith("v "):
                    continue
                point = tuple(round(float(v), 6) for v in line.split()[1:4])
                if point in remaining:
                    for identity in points[point]:
                        found.add(identity)
                    remaining.remove(point)
        if remaining:
            sample = next(iter(remaining))
            raise RuntimeError(f"{filename} 缺少 {len(remaining)} 个树代理首点，例如 {sample}")
    required = {f"{row['tree_id']}:{kind}" for row in trees for kind in ("trunk", "canopy")}
    missing = required - found
    if missing:
        raise RuntimeError(f"碰撞覆盖不完整：{len(missing)}，例如 {sorted(missing)[:5]}")
    return {"tree_count": len(trees), "verified_tree_kind_count": len(found),
            "expected_tree_kind_count": 2 * len(trees), "missing_count": len(missing),
            "max_origin_error_m": max_origin_error, "position_tolerance_m": 1e-5,
            "obj_first_ring_vertices_verified": True}


def route_samples():
    mission = json.loads((HERE / "orchard_mission.json").read_text(encoding="utf-8"))
    points = [HOME]
    for wp in mission["start_request"]["waypoints"]:
        if wp["name"] == "home_above":
            continue
        points.append({"x": HOME["x"] + wp["y"], "y": HOME["y"] + wp["x"]})
    points.append({**HOME})
    segments = []
    total = 0.0
    for a, b in zip(points, points[1:]):
        length = math.hypot(b["x"] - a["x"], b["y"] - a["y"])
        segments.append((a, b, length, total))
        total += length
    return segments, total


def road_segments():
    """从已发布环境清单读取道路中心线；仅用于展示位/草叶避让。"""
    manifest = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))
    segments = []
    for road in manifest.get("roads", []):
        width = float(road.get("width_m", 5.0))
        points = road.get("centerline", [])
        for a, b in zip(points, points[1:]):
            segments.append((a[0], a[1], b[0], b[1], width))
    if not segments:
        raise RuntimeError("道路中心线为空")
    return segments


def distance_to_roads(x, y, segments):
    best = math.inf
    for ax, ay, bx, by, width in segments:
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        if length2 < 1e-9:
            continue
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length2))
        best = min(best, math.hypot(x - ax - t * dx, y - ay - t * dy) - width * 0.5)
    return best


def choose_display_drones(trees, terrain):
    tree_xy = [(float(r["x"]), float(r["y"])) for r in trees
               if math.hypot(float(r["x"]) - HOME["x"], float(r["y"]) - HOME["y"]) < 45]
    roads = road_segments()
    # 主坪周围经树木/道路净距筛选的展示构图。顺序对应右前、左侧、
    # 右后、左后、正前与远右；只影响无动力展示模型，不进入 PX4。
    curated = [
        {"x": 18.66, "y": -10.74, "role": "right_near", "yaw": -0.50},
        {"x": 4.96, "y": -15.15, "role": "left_near", "yaw": 0.34},
        {"x": 12.64, "y": -20.13, "role": "front_center", "yaw": -0.28},
        {"x": 8.616231767, "y": -18.107903066, "role": "front_left", "yaw": 0.42},
        {"x": 22.69, "y": -13.08, "role": "right_mid", "yaw": 0.20},
        {"x": 13.27, "y": -24.75, "role": "front_outer", "yaw": -0.62},
        {"x": 12.37, "y": -5.49, "role": "rear_left", "yaw": -0.18},
    ]
    selected = []
    for index, spot in enumerate(curated):
        x, y = spot["x"], spot["y"]
        nearest = min(math.hypot(x - tx, y - ty) for tx, ty in tree_xy)
        road_clearance = distance_to_roads(x, y, roads)
        if nearest < 4.5:
            raise RuntimeError(f"展示位 {index + 1} 树木净距不足：{nearest}")
        if road_clearance < 3.0:
            raise RuntimeError(f"展示位 {index + 1} 道路边缘净距不足：{road_clearance}")
        if math.hypot(x - HOME["x"], y - HOME["y"]) < 5.0:
            raise RuntimeError(f"展示位 {index + 1} 侵入主停机坪")
        for other in selected:
            if math.hypot(x - other["x"], y - other["y"]) < 4.5:
                raise RuntimeError(f"展示位 {index + 1} 机间距离不足")
        z = terrain.height_at(x, y)
        if z is None:
            raise RuntimeError(f"展示位 {index + 1} 缺少地形")
        selected.append({"x": x, "y": y, "ground_z": z, "route_s": 0.0,
                         "nearest_tree_m": nearest, "road_edge_clearance_m": road_clearance,
                         "composition_role": spot["role"],
                         "yaw": math.atan2(HOME["y"] - y, HOME["x"] - x)})
    drones = [{
        "id": "uav_live_01", "role": "px4_live", "dynamic": True,
        "site_id": "SITE_03", "x": HOME["x"], "y": HOME["y"],
        "z": HOME["z"] + 0.475, "ground_z": HOME["z"] + 0.24,
        "yaw_gazebo": 0.0, "scale": 1.0, "rotor": "px4_motor_plugin",
    }]
    for i, item in enumerate(selected, 1):
        drones.append({
            "id": f"uav_display_{i:02d}", "role": "display", "dynamic": False,
            "site_id": "SITE_03", "x": round(item["x"], 6), "y": round(item["y"], 6),
            "z": round(item["ground_z"] + 0.34, 6),
            "ground_z": round(item["ground_z"], 6),
            "yaw_gazebo": round(item["yaw"], 6), "scale": 0.88,
            "rotor": "joint_controller_visual",
            "nearest_tree_m": round(item["nearest_tree_m"], 3),
            "road_edge_clearance_m": round(item["road_edge_clearance_m"], 3),
            "composition_role": item["composition_role"],
        })
    if len(drones) != 8 or sum(d["dynamic"] for d in drones) != 1:
        raise RuntimeError("8 机布局约束失败")
    return {"schema": "mango-drone-layout-v1", "count": 8,
            "dynamic_count": 1, "display_count": 7, "home": HOME,
            "coordinate_frame": "Blender/Gazebo local x,y,z; yaw around +Z",
            "drones": drones}


def build_grass_overlay(terrain, layout, trees):
    """home 附近 2m 地形跟随网格，连续位于道路下方。

    实测道路面比地形高 0.087~0.105m，大于草地的 0.022m 抬升，
    因此无需按道路中心线挖空；整块挖除反而会在路缘形成 2m 锯齿。
    仅避开主停机坪中心区域，避免与主平台穿插。
    """
    positions, uvs = [], []
    kept_cells = 0
    step = 2.0
    radius = 82.0

    def vertex_at(x, y):
        z = terrain.height_at(x, y)
        if z is None:
            return None
        return ((x, y, z + 0.022),
                ((x - HOME["x"]) / 2.0, (y - HOME["y"]) / 2.0))

    count = int(radius / step)
    for ix in range(-count, count):
        for iy in range(-count, count):
            corners = [(HOME["x"] + ix * step, HOME["y"] + iy * step),
                       (HOME["x"] + (ix + 1) * step, HOME["y"] + iy * step),
                       (HOME["x"] + (ix + 1) * step, HOME["y"] + (iy + 1) * step),
                       (HOME["x"] + ix * step, HOME["y"] + (iy + 1) * step)]
            cx = sum(p[0] for p in corners) / 4
            cy = sum(p[1] for p in corners) / 4
            if math.hypot(cx - HOME["x"], cy - HOME["y"]) > radius:
                continue
            if math.hypot(cx - HOME["x"], cy - HOME["y"]) < 3.1:
                continue
            corner_vertices = [vertex_at(x, y) for x, y in corners]
            if any(item is None for item in corner_vertices):
                continue
            a, b, c, d = corner_vertices
            # 每格独立顶点，避免道路遮罩格之间共享 UV/高度造成裂缝。
            for triangle in ((a, b, c), (a, c, d)):
                for point, uv in triangle:
                    positions.extend(point)
                    uvs.extend(uv)
            kept_cells += 1

    obj = DETAIL_MESHES / "grass_near_home.obj"
    lines = ["mtllib grass_near_home.mtl", "o grass_near_home", "usemtl grass_near_home"]
    vertex_count = len(positions) // 3
    lines.extend(f"v {positions[i]:.6f} {positions[i+1]:.6f} {positions[i+2]:.6f}"
                 for i in range(0, len(positions), 3))
    lines.extend(f"vt {uvs[i]:.6f} {uvs[i+1]:.6f}" for i in range(0, len(uvs), 2))
    for i in range(0, len(positions), 9):
        a = positions[i:i+3]
        b = positions[i+3:i+6]
        c = positions[i+6:i+9]
        u = [b[j] - a[j] for j in range(3)]
        v = [c[j] - a[j] for j in range(3)]
        n = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
        length = math.sqrt(sum(x*x for x in n)) or 1.0
        n = [x / length for x in n]
        for _ in range(3):
            lines.append(f"vn {n[0]:.5f} {n[1]:.5f} {n[2]:.5f}")
    for i in range(1, vertex_count + 1, 3):
        # 每顶点同时写了 v/vt/vn，因此三类索引相同。
        lines.append(f"f {i}/{i}/{i} {i+1}/{i+1}/{i+1} {i+2}/{i+2}/{i+2}")
    obj.write_text("\n".join(lines) + "\n", encoding="ascii")
    # 近景草叶：确定性分布，仅网页使用，不加入 Gazebo 碰撞/PX4 物理。
    # 每株一个位置/高度/朝向/尺度/颜色种子，前端用 InstancedMesh 绘制。
    roads = road_segments()
    tree_xy = [(float(r["x"]), float(r["y"]), float(r["z"])) for r in trees
               if math.hypot(float(r["x"]) - HOME["x"], float(r["y"]) - HOME["y"]) < 24]
    exclusions = {"main_pad": 0, "road": 0, "tree_trunk": 0, "display_pad": 0, "terrain": 0}
    blades = []
    blade_radius = 25.0
    spacing = 0.215
    grid_n = int(blade_radius / spacing)
    display_xy = [(d["x"], d["y"]) for d in layout["drones"] if not d["dynamic"]]
    for ix in range(-grid_n, grid_n + 1):
        for iy in range(-grid_n, grid_n + 1):
            gx, gy = ix * spacing, iy * spacing
            if gx * gx + gy * gy > blade_radius * blade_radius:
                continue
            # 稳定哈希抖动，避免规则网格；不使用随机全局状态。
            seed = ((ix + 4096) * 73856093) ^ ((iy + 4096) * 19349663)
            jx = ((seed & 1023) / 1023.0 - 0.5) * spacing * 0.90
            jy = (((seed >> 10) & 1023) / 1023.0 - 0.5) * spacing * 0.90
            x, y = HOME["x"] + gx + jx, HOME["y"] + gy + jy
            home_distance = math.hypot(x - HOME["x"], y - HOME["y"])
            if home_distance < 2.95:
                exclusions["main_pad"] += 1
                continue
            if distance_to_roads(x, y, roads) < 0.16:
                exclusions["road"] += 1
                continue
            if any(math.hypot(x - tx, y - ty) < 0.34 for tx, ty, _ in tree_xy):
                exclusions["tree_trunk"] += 1
                continue
            if any(math.hypot(x - dx, y - dy) < 0.91 for dx, dy in display_xy):
                exclusions["display_pad"] += 1
                continue
            z = terrain.height_at(x, y)
            if z is None:
                exclusions["terrain"] += 1
                continue
            h = 0.20 + ((seed >> 20) & 255) / 255.0 * 0.22
            yaw = ((seed >> 8) & 4095) / 4095.0 * math.tau
            tint = 0.76 + ((seed >> 24) & 255) / 255.0 * 0.24
            blades.append([round(x, 5), round(y, 5), round(z + 0.026, 5),
                           round(yaw, 5), round(h, 4), round(tint, 4)])
    web = {"positions": [round(v, 6) for v in positions],
           "uvs": [round(v, 6) for v in uvs],
           "blades": blades,
           "blade_format": "[x,y,z,yaw,height,tint]",
           "blade_coordinate_frame": "Gazebo/Blender world; same as positions"}
    (WEB / "grass_near_home.json").write_text(json.dumps(web, separators=(",", ":")), encoding="utf-8")
    shutil.copy2(WEB / "grass_near_home.json",
                 HERE.parents[2] / "platform" / "public" / "live-orchard" / "grass_near_home.json")
    return {"cells": kept_cells, "triangles": vertex_count // 3, "vertices": vertex_count,
            "cell_size_m": step, "radius_m": radius, "road_mask": "none; roads are 0.087-0.105m above terrain",
            "main_pad_exclusion_radius_m": 3.1,
            "texture_repeat_m": 2.0, "surface_offset_m": 0.022,
            "blade_count": len(blades), "blade_radius_m": blade_radius,
            "blade_spacing_m": spacing, "blade_exclusions": exclusions,
            "blade_rendering": "web-only deterministic instanced geometry; no collision or PX4 effect"}


def install_grass_material():
    MATERIALS.mkdir(parents=True, exist_ok=True)
    web_textures = WEB / "textures"
    web_textures.mkdir(parents=True, exist_ok=True)
    source = HERE.parents[1] / "assets" / "materials" / "grass_ground"
    for suffix in ("nor_gl", "rough"):
        src = source / f"grass_ground_{suffix}_1k.jpg"
        if not src.is_file():
            raise FileNotFoundError(src)
        for target in (MATERIALS, DETAIL_MESHES, web_textures,
                       HERE.parents[2] / "platform" / "public" / "live-orchard"):
            shutil.copy2(src, target / src.name)
    # 原贴图偏枯黄；派生为果园草地绿，保留高频土壤/草叶变化，不改原素材。
    from PIL import Image
    diff = Image.open(source / "grass_ground_diff_1k.jpg").convert("RGB")
    pixels = []
    for r, g, b in diff.getdata():
        luminance = 0.30 * r + 0.59 * g + 0.11 * b
        green = min(255, int(g * 0.72 + luminance * 0.24 + 5))
        pixels.append((min(255, int(r * 0.68 + 5)), green, min(255, int(b * 0.56 + 3))))
    diff.putdata(pixels)
    for target in (MATERIALS, DETAIL_MESHES, web_textures,
                   HERE.parents[2] / "platform" / "public" / "live-orchard"):
        diff.save(target / "grass_ground_diff_1k.jpg", quality=91, optimize=True)
    mtl = ("newmtl grass_near_home\nKa 0.42 0.48 0.36\nKd 0.72 0.82 0.62\n"
           "Ks 0.01 0.01 0.01\nNs 4\nillum 2\nmap_Kd grass_ground_diff_1k.jpg\n"
           "map_Bump -bm 0.25 grass_ground_nor_gl_1k.jpg\n")
    (MATERIALS / "grass_near_home.mtl").write_text(mtl, encoding="ascii")
    (DETAIL_MESHES / "grass_near_home.mtl").write_text(mtl, encoding="ascii")


def validate_obj_indices(path):
    lines = path.read_text(encoding="ascii").splitlines()
    counts = {"v": 0, "vt": 0, "vn": 0}
    for line in lines:
        if line.startswith(("v ", "vt ", "vn ")):
            counts[line.split()[0]] += 1
    for line in lines:
        if not line.startswith("f "):
            continue
        for token in line.split()[1:]:
            for part, kind in zip(token.split("/"), ("v", "vt", "vn")):
                if not part:
                    continue
                index = int(part)
                if index == 0 or abs(index) > counts[kind]:
                    raise RuntimeError(f"{path.name} {kind} 索引非法：{token}，总数 {counts[kind]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--grass-only", action="store_true",
                        help="只重建网页/近景草层，不重写布局、树木碰撞或 SDF")
    args = parser.parse_args()
    for directory in (DETAIL_MESHES, MATERIALS, WEB, RESULTS):
        directory.mkdir(parents=True, exist_ok=True)
    trees = load_trees()
    terrain = ObjTerrain(MESHES / "terrain.obj")
    if args.grass_only:
        layout = json.loads((HERE / "drone_layout.json").read_text(encoding="utf-8"))
        collision_stats = {"skipped": "grass-only; existing collision OBJs untouched"}
    else:
        collision_stats = build_tree_collisions(trees)
        layout = choose_display_drones(trees, terrain)
        (HERE / "drone_layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
        (WEB / "drone_layout.json").write_text(json.dumps(layout, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        public_scene = HERE.parents[2] / "platform" / "public" / "live-orchard"
        public_scene.mkdir(parents=True, exist_ok=True)
        shutil.copy2(WEB / "drone_layout.json", public_scene / "drone_layout.json")
    grass = build_grass_overlay(terrain, layout, trees)
    install_grass_material()
    validate_obj_indices(DETAIL_MESHES / "grass_near_home.obj")
    for path in DETAIL_MESHES.glob("tree_*_c*_*.obj"):
        validate_obj_indices(path)
    report = {"tree_count": len(trees), "profiles": PROFILES, "collisions": collision_stats,
              "drone_layout": {k: v for k, v in layout.items() if k != "drones"},
              "display_positions": layout["drones"][1:], "grass": grass,
              "collision_policy": "5-sided tapered trunk + 3-ring canopy hull per tree; static trimesh"}
    report_path = RESULTS / "scene_detail_generation.json"
    if args.grass_only and report_path.is_file():
        previous = json.loads(report_path.read_text(encoding="utf-8"))
        previous["grass"] = grass
        previous["last_generation_mode"] = "grass-only; collisions/layout preserved from prior full generation"
        report = previous
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SCENE_DETAILS_OK", json.dumps({
        "trees": len(trees), "collision_triangles": collision_stats.get("triangles", 0),
        "drones": len(layout["drones"]), "grass_triangles": grass["triangles"]}, ensure_ascii=False))
    for d in layout["drones"][1:]:
        print("DISPLAY", d["id"], round(d["x"], 2), round(d["y"], 2), round(d["z"], 2), "tree", d["nearest_tree_m"])


if __name__ == "__main__":
    main()
