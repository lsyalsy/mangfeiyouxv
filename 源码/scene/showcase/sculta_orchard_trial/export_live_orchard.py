#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读导出最终果园的实时仿真/网页资产与统一坐标清单。

用法（Blender Python）：
  blender -b orchard_final_clean.blend --threads 2 --python export_live_orchard.py

不保存 Blender、不移动树、不修改原始 3D资源。Gazebo 继续使用
gazebo_import/orchard_static/meshes 中已补法线的轻量代理网格。
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import bpy
    from mathutils import Vector
except ImportError:  # --world-only 可在没有 Blender Python 的环境运行
    bpy = None
    Vector = None

OUT = Path(__file__).resolve().parent
GAZEBO = OUT / "gazebo_import"
STATIC_MODEL = GAZEBO / "orchard_static"
MESHES = STATIC_MODEL / "meshes"
LIVE_MODEL = GAZEBO / "orchard_live"
WEB = OUT / "live_web"
GAZEBO_GLB = OUT / "gazebo_glb"
RESULTS = OUT.parents[2] / "results" / "orchard_live" / "evidence"
DYNAMIC_SITE = "SITE_03"
EXPECTED_TREES = 4921
WORLD_NAME = "mango_orchard_live"


def world_position(obj):
    return obj.matrix_world.translation.copy()


def collect_trees():
    trees = [o for o in bpy.context.scene.objects
             if o.instance_type == "COLLECTION" and o.name.startswith("mango_")]
    if len(trees) != EXPECTED_TREES:
        raise RuntimeError(f"预期 {EXPECTED_TREES} 株，实际 {len(trees)}；拒绝继续")
    rows = []
    seen = set()
    for obj in sorted(trees, key=lambda o: o.name):
        tree_id = str(obj.get("tree_id") or obj.name.replace("mango_", "M"))
        if tree_id in seen:
            raise RuntimeError(f"tree_id 重复：{tree_id}")
        seen.add(tree_id)
        p = world_position(obj)
        scale = obj.matrix_world.to_scale()
        row = {
            "tree_id": tree_id,
            "object": obj.name,
            "variant": int(obj.get("variant", 0)),
            "x": round(p.x, 6), "y": round(p.y, 6),
            "z": round(p.z, 6),
            "ground_z": round(float(obj.get("ground_z", p.z - 0.008)), 6),
            "actual_height_m": round(float(obj.get("actual_height_m", 0.0)), 6),
            "scale_multiplier": float(obj.get("scale_multiplier", 2.0)),
            "sx": round(scale.x, 8), "sy": round(scale.y, 8), "sz": round(scale.z, 8),
            "rotation_z": round(obj.rotation_euler.z, 8),
        }
        if row["variant"] not in range(1, 6):
            raise RuntimeError(f"{tree_id} variant 非法：{row['variant']}")
        if abs(row["scale_multiplier"] - 2.0) > 1e-6:
            raise RuntimeError(f"{tree_id} 不是 2 倍尺度：{row['scale_multiplier']}")
        rows.append(row)
    return rows


def collect_sites():
    sites = []
    for i in range(1, 6):
        name = f"SITE_{i:02d}"
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise RuntimeError(f"缺少 {name}")
        p = world_position(obj)
        sites.append({
            "site_id": name,
            "x": round(p.x, 6), "y": round(p.y, 6), "z": round(p.z, 6),
            "dynamic": name == DYNAMIC_SITE,
            "px4_model": "x500_live" if name == DYNAMIC_SITE else None,
            "display_model": None if name == DYNAMIC_SITE else "static_proxy",
        })
    return sites


def collect_roads():
    roads = []
    for obj in sorted((o for o in bpy.context.scene.objects
                       if o.type == "MESH" and o.name.startswith("ROAD_")),
                      key=lambda o: o.name):
        me = obj.data
        if len(me.vertices) < 4 or len(me.vertices) % 2:
            continue
        # refine_final_for_gazebo.py 的 ribbon 按左右一对依次写入顶点。
        centers = []
        for i in range(0, len(me.vertices), 2):
            a = obj.matrix_world @ me.vertices[i].co
            b = obj.matrix_world @ me.vertices[i + 1].co
            centers.append([round((a.x + b.x) * 0.5, 6),
                            round((a.y + b.y) * 0.5, 6),
                            round((a.z + b.z) * 0.5, 6)])
        roads.append({"name": obj.name, "width_m": 5.0, "centerline": centers})
    if not roads:
        raise RuntimeError("未找到道路中心线")
    return roads


def export_csv(rows):
    path = OUT / "final_trees.csv"
    fields = ["tree_id", "object", "variant", "x", "y", "z", "ground_z",
              "actual_height_m", "scale_multiplier", "sx", "sy", "sz", "rotation_z"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


def export_web_environment(site):
    WEB.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    selected = []
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        in_terrain = any(c.name == "01_MOUNTAIN_VISUAL" for c in obj.users_collection)
        is_road = obj.name.startswith("ROAD_")
        is_pad = False
        parent = obj.parent
        while parent is not None:
            if parent.name.startswith("PAD_"):
                is_pad = True
                break
            parent = parent.parent
        if in_terrain or is_road or is_pad:
            obj.select_set(True)
            selected.append(obj)
    if not selected:
        raise RuntimeError("没有可导出的地形/道路/停机坪")
    bpy.context.view_layer.objects.active = selected[0]
    target = WEB / "orchard_environment.glb"
    bpy.ops.export_scene.gltf(
        filepath=str(target), export_format="GLB", use_selection=True,
        export_apply=True, export_yup=True, export_image_format="JPEG",
        export_image_quality=82, export_texture_dir="",
        export_unused_images=False, export_unused_textures=False,
        export_loglevel=-1,
    )
    return target, len(selected)


def layer_collection_for(collection):
    def walk(layer):
        if layer.collection == collection:
            return layer
        for child in layer.children:
            found = walk(child)
            if found is not None:
                return found
        return None
    return walk(bpy.context.view_layer.layer_collection)


def export_tree_variants(target_dir=WEB, apply_lod=True):
    target_dir.mkdir(parents=True, exist_ok=True)
    files = []
    export_col = bpy.data.collections.new("_TREE_EXPORT_TEMP")
    bpy.context.scene.collection.children.link(export_col)
    try:
        for variant in range(1, 6):
            col = bpy.data.collections.get(f"mango_variant_{variant:02d}")
            if col is None:
                raise RuntimeError(f"缺少变体集合 {variant}")
            meshes = [o for o in col.objects if o.type == "MESH"]
            if len(meshes) != 1:
                raise RuntimeError(f"变体 {variant} 预期 1 个网格，实际 {len(meshes)}")
            source = meshes[0]
            bpy.ops.object.select_all(action="DESELECT")
            obj = source.copy()
            obj.data = source.data.copy()
            obj.name = f"GAZEBO_TREE_VARIANT_{variant:02d}"
            obj.parent = None
            obj.matrix_world = source.matrix_world.copy()
            export_col.objects.link(obj)
            triangle_count = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
            target_triangles = 1400
            if apply_lod and triangle_count > target_triangles:
                decimate = obj.modifiers.new("WEB_ONLY_decimate", "DECIMATE")
                decimate.decimate_type = "COLLAPSE"
                decimate.ratio = target_triangles / triangle_count
                decimate.use_collapse_triangulate = True
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.modifier_apply(modifier=decimate.name)
            print("TREE_VARIANT_EXPORT", variant, "lod", apply_lod, triangle_count, "->",
                  sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons), flush=True)
            obj.hide_set(False)
            obj.hide_viewport = False
            obj.hide_render = False
            bpy.context.view_layer.update()
            if not obj.visible_get():
                raise RuntimeError(f"变体 {variant} 临时导出副本仍不可见")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            target = target_dir / f"mango_variant_{variant:02d}.glb"
            bpy.ops.export_scene.gltf(
                filepath=str(target), export_format="GLB", use_selection=True,
                export_apply=True, export_yup=True, export_image_format="JPEG",
                export_image_quality=80, export_unused_images=False,
                export_unused_textures=False, export_loglevel=-1,
            )
            bpy.data.objects.remove(obj, do_unlink=True)
            if target.stat().st_size < 10000:
                raise RuntimeError(f"变体 {variant} 导出异常小：{target.stat().st_size}")
            files.append(target.name)
    finally:
        for obj in list(export_col.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(export_col)
    return files


def obj_bounds(path):
    minimum = [math.inf] * 3
    maximum = [-math.inf] * 3
    vertices = 0
    faces = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("v "):
                values = [float(v) for v in line.split()[1:4]]
                for i, value in enumerate(values):
                    minimum[i] = min(minimum[i], value)
                    maximum[i] = max(maximum[i], value)
                vertices += 1
            elif line.startswith("f "):
                faces += 1
    return {"vertices": vertices, "faces": faces,
            "min": minimum, "max": maximum}


def build_upward_road_visual():
    """复制道路视觉并反转朝下的面/法线；不改变顶点位置或物理。"""
    source = MESHES / "roads.obj"
    lines = source.read_text(encoding="utf-8").splitlines()
    output = ["# visual-only upward winding copy of roads.obj; geometry unchanged"]
    for line in lines:
        if line.startswith("f "):
            output.append("f " + " ".join(reversed(line.split()[1:])))
        elif line.startswith("vn "):
            values = line.split()
            output.append("vn " + " ".join([values[1], values[2], f"{-float(values[3]):.6f}"]))
        else:
            output.append(line)
    target = LIVE_MODEL / "meshes" / "roads_visual_up.obj"
    target.write_text("\n".join(output) + "\n", encoding="utf-8")
    (LIVE_MODEL / "meshes" / "roads.mtl").write_text(
        "newmtl road_mat\n"
        "Kd 0.19 0.135 0.085\n"
        "Ka 0.055 0.040 0.026\n"
        "Ks 0.005 0.005 0.005\n"
        "Ns 8\n", encoding="utf-8")
    vertices = [tuple(map(float, line.split()[1:4])) for line in lines if line.startswith("v ")]
    first_face = next(line for line in lines if line.startswith("f "))
    tokens = first_face.split()[1:]
    a = vertices[int(tokens[0].split("/")[0]) - 1]
    b = vertices[int(tokens[1].split("/")[0]) - 1]
    c = vertices[int(tokens[2].split("/")[0]) - 1]
    ux, uy = b[0] - a[0], b[1] - a[1]
    wx, wy = c[0] - a[0], c[1] - a[1]
    if ux * wy - uy * wx >= 0:
        raise RuntimeError("道路原始绕序不再是预期的朝下方向；请重新检查修复")
    return target


def write_v2_visual_sdf():
    """v2 道路/机位/近景树；缺少资产时明确失败，不静默退回旧场景。"""
    layout_path = WEB / "drone_layout_v2.json"
    assets_path = RESULTS / "orchard_v2_gazebo_assets.json"
    coverage_path = LIVE_MODEL / "tree_collision_coverage.json"
    if not layout_path.is_file() or not assets_path.is_file():
        raise RuntimeError("缺少 v2 布局或视觉资产报告；先运行 prepare_orchard_v2.py 和 export_orchard_v2_visuals.py")
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    assets = json.loads(assets_path.read_text(encoding="utf-8"))
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
    selected = set(assets["visual_tree_ids"])
    calibration = assets.get("glb_axis_calibration", {})
    if set(calibration) != {str(i) for i in range(1, 6)}:
        raise RuntimeError("缺少五变体 GLB 轴向/高度标定；请重新运行 export_orchard_v2_visuals.py")
    hidden = []
    for tree in coverage["trees"]:
        if tree["tree_id"] in selected:
            hidden.append(tree)
    # 近景每株直接引用原始 GLB；只生成 visual，不生成 collision。
    # Gazebo 不会自动把 glTF Y-up 转成世界 Z-up：visual 做 +90° X 旋转。
    # <mesh><scale> 先于该旋转作用于 glTF 局部坐标，所以三元组必须是
    # (world X=sx, glTF Y=树高 sz, glTF Z=world Y=sy)，不能直接照抄 CSV。
    tree_models = []
    with (OUT / "final_trees.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = {row["tree_id"]: row for row in csv.DictReader(handle)}
    for index, tree_id in enumerate(sorted(selected)):
        row = rows[tree_id]
        x, y, z = float(row["x"]), float(row["y"]), float(row["z"])
        yaw = float(row["rotation_z"])
        sx, sy, sz = float(row["sx"]), float(row["sy"]), float(row["sz"])
        variant = int(row["variant"])
        cal = calibration[str(variant)]
        tx, ty, tz = cal["translation_after_rotation"]
        base_scale = float(cal["base_scale"])
        # p_link = T + R_x(+90) * S_glb * p_glb。T 是 link 系平移，
        # 不随 visual 旋转；ty 对应 world Y，tz 对应世界/模板高度 Z。
        visual_pose = (f"{tx * sx:.8f} {ty * sy:.8f} {tz * sz:.8f} "
                       f"{math.pi / 2:.10f} 0 0")
        tree_models.append(f'''
    <model name="v2_near_tree_{tree_id}">
      <static>true</static>
      <pose>{x:.6f} {y:.6f} {z:.6f} 0 0 {yaw:.8f}</pose>
      <link name="visual_link">
        <visual name="glb_visual">
          <pose>{visual_pose}</pose>
          <geometry><mesh><uri>model://orchard_live/meshes/mango_variant_{variant:02d}.glb</uri>
            <scale>{base_scale * sx:.10f} {base_scale * sz:.10f} {base_scale * sy:.10f}</scale></mesh></geometry>
        </visual>
      </link>
    </model>''')
    station_models = []
    for zone in layout["zones"]:
        bx, by = zone["base"]
        bz = zone["pads"][0]["pad_top_z"]
        post_xml = "".join(f'''<visual name="post_{ix}_{iy}"><pose>{ix} {iy} 1.28 0 0 0</pose>
          <geometry><cylinder><radius>0.055</radius><length>2.55</length></cylinder></geometry>
          <material><ambient>0.20 0.23 0.20 1</ambient><diffuse>0.42 0.46 0.41 1</diffuse></material>
        </visual>''' for ix in (-2.25, 2.25) for iy in (-1.35, 1.35))
        station_models.append(f'''
    <model name="{zone['id']}_planned_station_NOT_BUILT">
      <static>true</static>
      <pose>{bx + 3.2:.6f} {by + 3.2:.6f} {bz:.6f} 0 0 0</pose>
      <link name="station_visual_link">
        <visual name="roof_reserved"><pose>0 0 2.6 0 0 0</pose>
          <geometry><box><size>5.2 3.4 0.16</size></box></geometry>
          <material><ambient>0.28 0.34 0.30 1</ambient><diffuse>0.52 0.60 0.54 0.45</diffuse></material>
        </visual>
        {post_xml}
      </link>
    </model>''')
    pad_collisions = []
    for zone in layout["zones"]:
        for pad in zone["pads"]:
            if pad.get("existing_main_pad"):
                continue
            top = float(pad["pad_top_z"])
            height = max(0.32, float(pad.get("foundation_height_m", 0.58)))
            center_z = top - height / 2.0
            pad_collisions.append(f'''
      <collision name="v2_pad_collision_{pad['id']}">
        <pose>{pad['x']:.6f} {pad['y']:.6f} {center_z:.6f} 0 0 0</pose>
        <geometry><cylinder><radius>2.35</radius><length>{height:.6f}</length></cylinder></geometry>
        <surface><friction><ode><mu>1.0</mu><mu2>1.0</mu2></ode></friction></surface>
      </collision>''')
    collision_xml = "".join(pad_collisions)
    ground_xml = f'''
      {collision_xml}
      <visual name="v2_paths_visual">
        <geometry><mesh><uri>model://orchard_live/meshes/orchard_paths_v2.obj</uri></mesh></geometry>
        <material><ambient>0.16 0.11 0.065 1</ambient><diffuse>0.36 0.26 0.15 1</diffuse></material>
      </visual>
      <visual name="v2_pads_visual">
        <geometry><mesh><uri>model://orchard_live/meshes/orchard_pads_v2.obj</uri></mesh></geometry>
        <material><ambient>0.18 0.21 0.18 1</ambient><diffuse>0.38 0.42 0.37 1</diffuse></material>
      </visual>'''
    # 树模型、旧棚体和旧地面分开返回；V3 只复用树，不带回旧机位/棚体。
    return ''.join(tree_models), ''.join(station_models), ground_xml


V3_TRAY_SUPPORT_TOP_Z = 0.6235
V3_DOCK_FOUNDATION_SIZE = [4.10, 3.00]
V3_DOCK_FOUNDATION_CENTER_XY = [0.0, -0.43]
V3_TRAY_COLLISION = {
    "A": {"center_xy": [-0.805, -1.265], "size_xy": [1.2025, 1.2725]},
    "B": {"center_xy": [0.805, -1.265], "size_xy": [1.2025, 1.2725]},
}
V3_FRICTION = {"concrete_mu": 0.90, "body_mu": 0.90, "tray_mu": 1.00}


def write_v3_paths_visual(paths, source_name="paths_v3"):
    """仅导出舱前支路/步道；4 条公共主路继续使用既有道路网格。

    mesh 文件名保留 orchard_paths_v3.obj 以兼容 SDF；source_name 只记录
    实际中心线来源。V4 是网页/静态视觉平滑，不是已批准飞控航线。
    """
    target = LIVE_MODEL / "meshes" / "orchard_paths_v3.obj"
    mtl_name = "orchard_v3_ground.mtl"
    lines = [f"mtllib {mtl_name}"]
    vertex_offset = 0
    normal_count = 0
    counts = {"road_spur": 0, "pad_link": 0, "pedestrian_trail": 0,
              "triangles": 0, "public_road_skipped": 0}
    for ribbon in paths["ribbons"]:
        kind = ribbon["kind"]
        if kind == "public_road":
            counts["public_road_skipped"] += 1
            continue
        if kind not in counts:
            raise RuntimeError(f"未知 V3 道路类型：{kind}")
        positions = ribbon["positions"]
        uvs = ribbon["uvs"]
        indices = ribbon["indices"]
        if len(positions) % 3 or len(uvs) % 2 or len(indices) % 3:
            raise RuntimeError(f"V3 道路数据长度非法：{ribbon['name']}")
        lines.append(f"usemtl v3_{kind}")
        vertex_count = len(positions) // 3
        for i in range(vertex_count):
            x, y, z = positions[i * 3:i * 3 + 3]
            u, v = uvs[i * 2:i * 2 + 2]
            lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
            lines.append(f"vt {u:.6f} {v:.6f}")
        # prepare_orchard_v2.ribbon 的原始面朝下；这里只反转视觉绕序，
        # 不修改 paths_v3.json，也不改变道路中心线/高度。
        for i in range(0, len(indices), 3):
            ia, ib, ic = indices[i:i + 3]
            a = positions[ia * 3:ia * 3 + 3]
            b = positions[ib * 3:ib * 3 + 3]
            c = positions[ic * 3:ic * 3 + 3]
            ux, uy, uz = (b[j] - a[j] for j in range(3))
            vx, vy, vz = (c[j] - a[j] for j in range(3))
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length < 1e-12:
                nx, ny, nz, length = 0.0, 0.0, 1.0, 1.0
            normal_count += 1
            lines.append(f"vn {nx / length:.6f} {ny / length:.6f} {nz / length:.6f}")
            lines.append(f"f {vertex_offset + ia + 1}/{vertex_offset + ia + 1}/{normal_count} "
                         f"{vertex_offset + ic + 1}/{vertex_offset + ic + 1}/{normal_count} "
                         f"{vertex_offset + ib + 1}/{vertex_offset + ib + 1}/{normal_count}")
            counts["triangles"] += 1
        vertex_offset += vertex_count
        counts[kind] += 1
    target.write_text("\n".join(lines) + "\n", encoding="ascii")
    (LIVE_MODEL / "meshes" / mtl_name).write_text("""newmtl v3_road_spur
Kd 0.34 0.25 0.15
Ka 0.16 0.12 0.08
Ks 0.005 0.005 0.005

newmtl v3_pad_link
Kd 0.43 0.33 0.20
Ka 0.18 0.14 0.09
Ks 0.005 0.005 0.005

newmtl v3_pedestrian_trail
Kd 0.52 0.43 0.28
Ka 0.20 0.17 0.12
Ks 0.005 0.005 0.005
""", encoding="ascii")
    counts["source_name"] = source_name
    return counts


def box_collision(name, pose_xyz, size_xyz, mu):
    return f'''
      <collision name="{name}">
        <pose>{pose_xyz[0]:.8f} {pose_xyz[1]:.8f} {pose_xyz[2]:.8f} 0 0 0</pose>
        <geometry><box><size>{size_xyz[0]:.8f} {size_xyz[1]:.8f} {size_xyz[2]:.8f}</size></box></geometry>
        <surface><friction><ode><mu>{mu:.2f}</mu><mu2>{mu:.2f}</mu2></ode></friction></surface>
      </collision>'''


def write_v3_dock_models(layout):
    """每舱 6 个盒体：基座、下舱体、后设备舱、舱顶、A/B 托盘。

    不使用 GLB trimesh，不碰撞舱门、气象站或细小零件。模型原点在
    基座顶面中心；视觉 GLB 与碰撞共用 zone yaw 和 foundation_top。
    """
    asset = layout["dock_asset"]["asset"]
    expected_sha = layout["dock_asset"]["sha256"]
    asset_path = LIVE_MODEL / "meshes" / asset
    if not asset_path.is_file():
        raise RuntimeError(f"缺少 V3 双舱 GLB：{asset_path}")
    if hashlib.sha256(asset_path.read_bytes()).hexdigest() != expected_sha:
        raise RuntimeError("V3 双舱 GLB 与 layout SHA 不一致")
    models = []
    collision_records = []
    for zone in layout["zones"]:
        zid = zone["id"]
        cx, cy = zone["base"]
        yaw = float(zone["yaw"])
        foundation_top = float(zone["pads"][0]["dock_foundation_top_z"])
        for pad in zone["pads"]:
            if abs(float(pad["dock_foundation_top_z"]) - foundation_top) > 1e-6:
                raise RuntimeError(f"{zid} 两机位基座高度不一致")
            expected_support = foundation_top + V3_TRAY_SUPPORT_TOP_Z
            if abs(float(pad["world_support_top_z"]) - expected_support) > 1e-6:
                raise RuntimeError(f"{pad['id']} 托盘顶高与 0.6235 常量不一致")
        height = max(0.32, float(zone["pads"][0]["foundation_height_m"]))
        fx, fy = V3_DOCK_FOUNDATION_CENTER_XY
        foundation_size = [*V3_DOCK_FOUNDATION_SIZE, height]
        collisions = [
            (f"{zid}_foundation", (fx, fy, -height / 2), foundation_size,
             V3_FRICTION["concrete_mu"], "concrete foundation; top=local Z 0"),
            (f"{zid}_lower_body", (0, 0.02, 0.20), [3.36, 1.90, 0.40],
             V3_FRICTION["body_mu"], "lower body only; keeps open bays clear"),
            (f"{zid}_rear_equipment_body", (0, 0.72, 1.02), [3.30, 0.62, 1.24],
             V3_FRICTION["body_mu"], "rear fixed equipment volume, not doors/weather"),
            (f"{zid}_roof", (0, 0.018, 1.71), [3.46, 2.03, 0.16],
             V3_FRICTION["body_mu"], "closed roof safety surface"),
        ]
        for bay in ("A", "B"):
            spec = V3_TRAY_COLLISION[bay]
            tx, ty = spec["center_xy"]
            sx, sy = spec["size_xy"]
            thickness = 0.12
            collisions.append((f"{zid}_tray_{bay}", (tx, ty, V3_TRAY_SUPPORT_TOP_Z - thickness / 2),
                               [sx, sy, thickness], V3_FRICTION["tray_mu"],
                               f"replaceable pad support top=local Z {V3_TRAY_SUPPORT_TOP_Z}"))
        collision_xml = "".join(box_collision(*row[:4]) for row in collisions)
        foundation_visual = f'''
        <visual name="foundation_visual">
          <pose>{fx:.8f} {fy:.8f} {-height / 2:.8f} 0 0 0</pose>
          <geometry><box><size>{V3_DOCK_FOUNDATION_SIZE[0]:.8f} {V3_DOCK_FOUNDATION_SIZE[1]:.8f} {height:.8f}</size></box></geometry>
          <material><ambient>0.28 0.30 0.27 1</ambient><diffuse>0.46 0.48 0.43 1</diffuse></material>
        </visual>'''
        models.append(f'''
    <model name="{zid}_DUAL_DOCK">
      <static>true</static>
      <pose>{cx:.8f} {cy:.8f} {foundation_top:.8f} 0 0 {yaw:.10f}</pose>
      <link name="dock_link">
        <self_collide>false</self_collide>
        <visual name="user_dock_open_visual">
          <pose>0 0 0 {math.pi / 2:.10f} 0 0</pose>
          <geometry><mesh><uri>model://orchard_live/meshes/{asset}</uri></mesh></geometry>
        </visual>{foundation_visual}
        {collision_xml}
      </link>
    </model>''')
        for name, pose, size, mu, purpose in collisions:
            collision_records.append({
                "name": name, "zone_id": zid, "type": "box", "pose_xyz_local": pose,
                "size_xyz": size, "friction_mu_mu2": mu, "purpose": purpose,
            })
    return "".join(models), collision_records


def requested_layout(argv):
    version = "v3"
    for index, arg in enumerate(argv):
        if arg == "--layout" and index + 1 < len(argv):
            version = argv[index + 1]
    if version not in ("v2", "v3"):
        raise SystemExit("--layout 只允许 v2 或 v3")
    return version


def write_live_sdf(sites, home, layout_version="v3"):
    LIVE_MODEL.mkdir(parents=True, exist_ok=True)
    build_upward_road_visual()
    v2_tree_models_xml, v2_station_models_xml, v2_ground_xml = write_v2_visual_sdf()
    if layout_version == "v3":
        layout_path = WEB / "drone_layout_v3.json"
        paths_path = WEB / "paths_v4.json"
        if not paths_path.is_file():
            paths_path = WEB / "paths_v3.json"
        if not layout_path.is_file() or not paths_path.is_file():
            raise RuntimeError("缺少 V3 layout/paths；拒绝回退到 V2 坐标")
        drone_layout = json.loads(layout_path.read_text(encoding="utf-8"))
        paths = json.loads(paths_path.read_text(encoding="utf-8"))
        if drone_layout.get("schema") != "mango-drone-layout-v3-docks":
            raise RuntimeError("V3 layout schema 不符")
        if len(drone_layout.get("zones", [])) != 4 or len(drone_layout.get("drones", [])) != 8:
            raise RuntimeError("V3 必须为 4 舱/8 个 PX4 目标")
        dock_models_xml, dock_collision_records = write_v3_dock_models(drone_layout)
        path_counts = write_v3_paths_visual(paths, paths_path.stem)
        ground_xml = '''
      <visual name="v3_paths_visual">
        <geometry><mesh><uri>model://orchard_live/meshes/orchard_paths_v3.obj</uri></mesh></geometry>
        <material><ambient>0.18 0.13 0.075 1</ambient><diffuse>0.38 0.28 0.16 1</diffuse></material>
      </visual>'''
        legacy_base_pads_xml = ""
        station_models_xml = ""
    else:
        layout_path = WEB / "drone_layout_v2.json"
        drone_layout = json.loads(layout_path.read_text(encoding="utf-8"))
        dock_models_xml = ""
        dock_collision_records = []
        path_counts = None
        ground_xml = v2_ground_xml
        legacy_base_pads_xml = '''      <visual name="pads_visual"><geometry><mesh><uri>model://orchard_static/meshes/pads.obj</uri></mesh></geometry></visual>'''
        station_models_xml = v2_station_models_xml
    # 碰撞按空间分块，避免 ODE 对单个超大 trimesh 建立失败。
    collision_manifest_path = LIVE_MODEL / "tree_collision_chunks.json"
    if not collision_manifest_path.is_file():
        raise RuntimeError("缺少 tree_collision_chunks.json，请先运行 prepare_orchard_details.py")
    collision_manifest = json.loads(collision_manifest_path.read_text(encoding="utf-8"))
    tree_collision_xml = "\n".join(f'''      <collision name="tree_{chunk['kind']}_{chunk['cell'][0]}_{chunk['cell'][1]}">
        <geometry><mesh><uri>{chunk['uri']}</uri></mesh></geometry>
        <surface><friction><ode><mu>{0.65 if chunk['kind'] == 'trunk' else 0.45}</mu><mu2>{0.65 if chunk['kind'] == 'trunk' else 0.45}</mu2></ode></friction></surface>
      </collision>''' for chunk in collision_manifest["chunks"])
    # 跨模型引用 orchard_static/meshes，避免复制 4K/2K 贴图和大 OBJ。
    model = f'''<?xml version="1.0"?>
<sdf version="1.9">
  <model name="orchard_live">
    <static>true</static>
    <link name="environment_link">
      <collision name="terrain_collision">
        <geometry><mesh><uri>model://orchard_static/meshes/terrain.obj</uri></mesh></geometry>
        <surface><friction><ode><mu>0.8</mu><mu2>0.8</mu2></ode></friction></surface>
      </collision>
      {tree_collision_xml}
      <visual name="terrain_visual"><geometry><mesh><uri>model://orchard_static/meshes/terrain.obj</uri></mesh></geometry></visual>
      <visual name="grass_near_home_visual">
        <geometry><mesh><uri>model://orchard_live/meshes/grass_near_home.obj</uri></mesh></geometry>
      </visual>
      <visual name="roads_visual"><geometry><mesh><uri>model://orchard_live/meshes/roads_visual_up.obj</uri></mesh></geometry></visual>
      <visual name="canopy_visual"><geometry><mesh><uri>model://orchard_live/meshes/trees_far_v2_canopy.obj</uri></mesh></geometry><material><ambient>0.04 0.12 0.03 1</ambient><diffuse>0.07 0.28 0.055 1</diffuse><specular>0.01 0.01 0.01 1</specular></material></visual>
      <visual name="trunk_visual"><geometry><mesh><uri>model://orchard_live/meshes/trees_far_v2_trunk.obj</uri></mesh></geometry><material><ambient>0.08 0.05 0.025 1</ambient><diffuse>0.20 0.12 0.06 1</diffuse></material></visual>
      {legacy_base_pads_xml}
      {ground_xml}
    </link>
  </model>
</sdf>
'''
    (LIVE_MODEL / "model.sdf").write_text(model, encoding="utf-8")
    (LIVE_MODEL / "model.config").write_text(
        '<?xml version="1.0"?><model><name>orchard_live</name><version>1.0</version>'
        '<sdf version="1.9">model.sdf</sdf><author><name>Mango Orchard Project</name></author>'
        '<description>Static orchard with terrain and simplified trunk/canopy collision proxies.</description></model>',
        encoding="utf-8")

    if len(drone_layout.get("drones", [])) != 8:
        raise RuntimeError("无人机布局必须恰好包含 8 个目标")
    if layout_version == "v3":
        if sum(bool(d.get("target_px4")) for d in drone_layout["drones"]) != 8:
            raise RuntimeError("V3 必须有 8 个 PX4 目标")
        primary = [d for d in drone_layout["drones"] if d.get("primary")]
        if len(primary) != 1 or primary[0]["pad_id"] != "UAV_01":
            raise RuntimeError("V3 唯一主目标必须是 UAV_01")
        primary_drone = primary[0]
        hx, hy, drone_spawn_z = (float(primary_drone[k]) for k in ("x", "y", "z"))
        model_yaw = float(primary_drone["yaw_gazebo"])
        pad_top = float(primary_drone["world_support_top_z"])
        pad_thickness = 0.12
        # V3 不再生成历史 5m 橙色圆盘；只保留 UAV_01 的原始 x500_live，
        # 其支撑来自 Z1 双舱 A 托盘。其余 7 架由 fleet 脚本生成。
        landing_pad = ""
        h_marks_xml = ""
        pad_center_z = pad_top - pad_thickness / 2
    else:
        if sum(bool(d.get("dynamic")) for d in drone_layout["drones"]) != 1:
            raise RuntimeError("V2 兼容布局必须恰好包含 1 架 dynamic")
        hx, hy = home["x"], home["y"]
        hz = home["z"]
        model_yaw = 0.0
        pad_top = hz + 0.24
        pad_thickness = 0.58
        pad_center_z = pad_top - pad_thickness / 2
        drone_spawn_z = pad_top + 0.235
    collision_coverage_path = LIVE_MODEL / "tree_collision_coverage.json"
    if not collision_coverage_path.is_file():
        raise RuntimeError("缺少逐树碰撞覆盖清单，请重新运行 prepare_orchard_details.py")
    collision_coverage = json.loads(collision_coverage_path.read_text(encoding="utf-8"))
    if collision_coverage.get("missing_count") != 0 or \
            collision_coverage.get("verified_tree_kind_count") != 9842:
        raise RuntimeError("逐树碰撞覆盖未通过 4921×2 校验")
    for chunk in collision_manifest["chunks"]:
        mesh_path = LIVE_MODEL / "meshes" / chunk["file"]
        if not mesh_path.is_file():
            raise RuntimeError(f"碰撞网格不存在：{chunk['file']}")
        if hashlib.sha256(mesh_path.read_bytes()).hexdigest() != chunk["sha256"]:
            raise RuntimeError(f"碰撞网格与清单哈希不一致：{chunk['file']}")

    def display_drone_sdf(drone):
        s = float(drone.get("scale", 0.88))
        x, y, z = drone["x"], drone["y"], drone["z"]
        model_yaw = drone.get("yaw_gazebo", 0.0)
        arms = []
        rotors = []
        plugins = []
        for i, (rx, ry, direction) in enumerate([
            (-0.43, -0.43, 1), (0.43, -0.43, -1),
            (-0.43, 0.43, -1), (0.43, 0.43, 1),
        ]):
            rx, ry = rx * s, ry * s
            yaw = math.atan2(ry, rx)
            # cylinder 默认沿 +Z；pitch=90° 后水平，yaw 指向对应电机。
            arms.append(f'''
        <visual name="arm_{i}"><pose>{rx * 0.52:.4f} {ry * 0.52:.4f} {0.12 * s:.4f} 0 {math.pi / 2:.6f} {yaw:.6f}</pose>
          <geometry><cylinder><radius>{0.026 * s:.4f}</radius><length>{0.72 * s:.4f}</length></cylinder></geometry>
          <material><ambient>0.08 0.10 0.09 1</ambient><diffuse>0.16 0.20 0.18 1</diffuse></material>
        </visual>''')
            rotors.append(f'''
      <link name="rotor_{i}">
        <pose>{rx:.5f} {ry:.5f} {0.235 * s:.5f} 0 0 0</pose>
        <inertial><mass>0.008</mass><inertia>
          <ixx>0.00002</ixx><ixy>0</ixy><ixz>0</ixz>
          <iyy>0.00002</iyy><iyz>0</iyz><izz>0.00004</izz>
        </inertia></inertial>
        <visual name="blade_{i}">
          <geometry><box><size>{0.68 * s:.4f} {0.055 * s:.4f} 0.008</size></box></geometry>
          <material><ambient>0.10 0.12 0.11 1</ambient><diffuse>0.22 0.25 0.23 1</diffuse></material>
        </visual>
      </link>
      <joint name="rotor_{i}_joint" type="revolute">
        <parent>base_link</parent><child>rotor_{i}</child>
        <axis><xyz>0 0 1</xyz><limit><lower>-1e9</lower><upper>1e9</upper><effort>1.0</effort><velocity>100.0</velocity></limit></axis>
      </joint>''')
            plugins.append(f'''
      <plugin filename="gz-sim-joint-controller-system" name="gz::sim::systems::JointController">
        <joint_name>rotor_{i}_joint</joint_name>
        <initial_velocity>{18.0 * direction:.2f}</initial_velocity>
      </plugin>''')
        return f'''
    <model name="{drone['id']}"><static>false</static><self_collide>false</self_collide>
      <pose>{x:.5f} {y:.5f} {z:.5f} 0 0 {model_yaw:.6f}</pose>
      <link name="base_link">
        <visual name="display_pad"><pose>0 0 {-0.32 * s:.4f} 0 0 0</pose>
          <geometry><cylinder><radius>{0.64 * s:.4f}</radius><length>0.026</length></cylinder></geometry>
          <material><ambient>0.16 0.19 0.17 1</ambient><diffuse>0.30 0.35 0.31 1</diffuse></material>
        </visual>
        <inertial><mass>0.8</mass><inertia>
          <ixx>0.01</ixx><ixy>0</ixy><ixz>0</ixz><iyy>0.01</iyy><iyz>0</iyz><izz>0.02</izz>
        </inertia></inertial>
        <visual name="body"><pose>0 0 {0.14 * s:.4f} 0 0 0</pose>
          <geometry><box><size>{0.54 * s:.4f} {0.40 * s:.4f} {0.18 * s:.4f}</size></box></geometry>
          <material><ambient>0.55 0.22 0.04 1</ambient><diffuse>0.92 0.43 0.09 1</diffuse></material>
        </visual>
        <visual name="canopy"><pose>0 {-0.02 * s:.4f} {0.26 * s:.4f} 0 0 0</pose>
          <geometry><box><size>{0.30 * s:.4f} {0.26 * s:.4f} {0.10 * s:.4f}</size></box></geometry>
          <material><ambient>0.07 0.10 0.09 1</ambient><diffuse>0.16 0.21 0.19 1</diffuse></material>
        </visual>{''.join(arms)}
      </link>
      <joint name="world_fixed" type="fixed"><parent>world</parent><child>base_link</child></joint>
      {''.join(rotors)}{''.join(plugins)}
    </model>'''

    # B1 起 UAV_02..08 由独立 PX4 实例在各自机位生成；禁止再放同 ID 固定展示机。
    static_drones = []

    hz = home["z"]
    if layout_version == "v2":
        # 仅显式重建 V2 时保留历史主圆坪；V3 世界不得出现这个旧圆盘。
        h_marks = []
        for i, (mx, my, myaw, msx, msy) in enumerate([
            (-0.48, 0, 0, 0.16, 1.45), (0.48, 0, 0, 0.16, 1.45),
            (0, 0, 0, 0.96, 0.16),
        ]):
            h_marks.append(
                f'<visual name="h_mark_{i}"><pose>{mx:.3f} {my:.3f} '
                f'{pad_top + 0.004 - pad_center_z:.4f} 0 0 {myaw:.3f}</pose>'
                f'<geometry><box><size>{msx:.3f} {msy:.3f} 0.008</size></box></geometry>'
                '<material><ambient>0.94 0.95 0.88 1</ambient>'
                '<diffuse>0.98 0.98 0.92 1</diffuse></material></visual>'
            )
        h_marks_xml = "".join(h_marks)
        landing_pad = f'''
    <model name="site_03_flight_pad"><static>true</static>
      <pose>{hx:.5f} {hy:.5f} {pad_center_z:.5f} 0 0 0</pose>
      <link name="pad_link">
        <collision name="pad_collision">
          <geometry><cylinder><radius>2.5</radius><length>{pad_thickness}</length></cylinder></geometry>
          <surface><friction><ode><mu>1.0</mu><mu2>1.0</mu2></ode></friction></surface>
        </collision>
        <visual name="pad_visual">
          <geometry><cylinder><radius>2.5</radius><length>{pad_thickness}</length></cylinder></geometry>
          <material><ambient>0.72 0.30 0.045 1</ambient><diffuse>0.92 0.43 0.07 1</diffuse></material>
        </visual>
        {h_marks_xml}
      </link>
    </model>'''
    world = f'''<?xml version="1.0"?>
<sdf version="1.9">
  <world name="{WORLD_NAME}">
    <physics name="ode_4ms" type="ode">
      <max_step_size>0.004</max_step_size>
      <real_time_factor>1.0</real_time_factor>
      <real_time_update_rate>250</real_time_update_rate>
    </physics>
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <plugin filename="gz-sim-contact-system" name="gz::sim::systems::Contact"/>
    <plugin filename="gz-sim-imu-system" name="gz::sim::systems::Imu"/>
    <plugin filename="gz-sim-air-pressure-system" name="gz::sim::systems::AirPressure"/>
    <plugin filename="gz-sim-navsat-system" name="gz::sim::systems::NavSat"/>
    <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors">
      <render_engine>ogre2</render_engine>
    </plugin>
    <gui fullscreen="false">
      <plugin filename="MinimalScene" name="3D View">
        <gz-gui><title>芒果园 SITL</title><property type="bool" key="showTitleBar">false</property><property type="string" key="state">docked</property></gz-gui>
        <engine>ogre2</engine><scene>scene</scene>
        <ambient_light>0.55 0.58 0.52</ambient_light>
        <background_color>0.68 0.78 0.86</background_color>
        <camera_pose>{hx - 4.5:.5f} {hy + 5.2:.5f} {hz + 2.8:.5f} 0 0.29921 -0.85744</camera_pose>
        <camera_clip><near>0.2</near><far>12000</far></camera_clip>
      </plugin>
      <plugin filename="GzSceneManager" name="Scene Manager">
        <gz-gui><property key="resizable" type="bool">false</property><property key="width" type="double">5</property><property key="height" type="double">5</property><property key="state" type="string">floating</property><property key="showTitleBar" type="bool">false</property></gz-gui>
      </plugin>
      <plugin filename="InteractiveViewControl" name="Interactive view control">
        <gz-gui><property key="resizable" type="bool">false</property><property key="width" type="double">5</property><property key="height" type="double">5</property><property key="state" type="string">floating</property><property key="showTitleBar" type="bool">false</property></gz-gui>
      </plugin>
      <plugin filename="CameraTracking" name="Camera Tracking">
        <gz-gui><property key="resizable" type="bool">false</property><property key="width" type="double">5</property><property key="height" type="double">5</property><property key="state" type="string">floating</property><property key="showTitleBar" type="bool">false</property></gz-gui>
      </plugin>
      <plugin filename="SelectEntities" name="Select Entities">
        <gz-gui><property key="resizable" type="bool">false</property><property key="width" type="double">5</property><property key="height" type="double">5</property><property key="state" type="string">floating</property><property key="showTitleBar" type="bool">false</property></gz-gui>
      </plugin>
      <plugin filename="WorldControl" name="World control">
        <gz-gui><title>World control</title><property type="bool" key="showTitleBar">false</property><property type="string" key="state">floating</property><anchors target="3D View"><line own="left" target="left"/><line own="bottom" target="bottom"/></anchors></gz-gui>
        <play_pause>1</play_pause><step>1</step><start_paused>0</start_paused>
      </plugin>
      <plugin filename="WorldStats" name="World stats">
        <gz-gui><title>World stats</title><property type="bool" key="showTitleBar">false</property><property type="string" key="state">floating</property><anchors target="3D View"><line own="right" target="right"/><line own="bottom" target="bottom"/></anchors></gz-gui>
        <sim_time>1</sim_time><real_time>1</real_time><real_time_factor>1</real_time_factor><iterations>1</iterations>
      </plugin>
      <plugin filename="EntityTree" name="Entity tree"/>
    </gui>
    <gravity>0 0 -9.8</gravity>
    <magnetic_field>6e-06 2.3e-05 -4.2e-05</magnetic_field>
    <atmosphere type="adiabatic"/>
    <spherical_coordinates>
      <surface_model>EARTH_WGS84</surface_model>
      <world_frame_orientation>ENU</world_frame_orientation>
      <!-- 仅为 PX4 SITL 提供稳定演示地理原点，不是果园真实经纬度。 -->
      <latitude_deg>47.397971057728974</latitude_deg>
      <longitude_deg>8.546163739800146</longitude_deg>
      <elevation>0</elevation>
    </spherical_coordinates>
    <scene><grid>false</grid><ambient>0.5 0.52 0.48 1</ambient><background>0.68 0.78 0.86 1</background><shadows>true</shadows><sky/></scene>
    <light name="sun" type="directional">
      <pose>{hx:.3f} {hy:.3f} {hz + 180:.3f} 0 0 0</pose>
      <cast_shadows>true</cast_shadows><intensity>1.15</intensity>
      <direction>-0.45 -0.35 -0.82</direction>
      <diffuse>1.0 0.96 0.86 1</diffuse><specular>0.18 0.18 0.16 1</specular>
    </light>
    <include><uri>model://orchard_live</uri></include>
    {dock_models_xml}
    {landing_pad}
    {''.join(static_drones)}
    {v2_tree_models_xml}
    <include>
      <uri>model://x500_vision</uri>
      <name>x500_live</name>
      <pose>{hx:.8f} {hy:.8f} {drone_spawn_z:.8f} 0 0 {model_yaw:.10f}</pose>
    </include>
  </world>
</sdf>
'''
    target = GAZEBO / "orchard_live.sdf"
    target.write_text(world, encoding="utf-8")
    if layout_version == "v3":
        finalize_v3_binding(drone_layout, paths_path, layout_path, target,
                             collision_manifest, collision_coverage,
                             dock_collision_records, path_counts)
    return target


def finalize_v3_binding(layout, paths_path, layout_path, world_path,
                        collision_manifest, collision_coverage,
                        dock_collisions, path_counts):
    """静态结构审计 + manifest SHA 绑定；不启动 Gazebo、不触碰树木网格。"""
    model_path = LIVE_MODEL / "model.sdf"
    world_root = ET.fromstring(world_path.read_text(encoding="utf-8"))
    model_root = ET.fromstring(model_path.read_text(encoding="utf-8"))
    world = world_root.find("world")
    if world is None:
        raise RuntimeError("V3 world 缺少 <world>")
    dock_models = [m for m in world.findall("model")
                   if m.attrib.get("name", "").endswith("_DUAL_DOCK")]
    if len(dock_models) != 4:
        raise RuntimeError(f"V3 舱体模型数必须为 4，实际 {len(dock_models)}")
    for model in dock_models:
        if model.findtext("static") != "true":
            raise RuntimeError(f"舱体不是 static：{model.attrib.get('name')}")
        if len(model.findall("link/collision")) != 6:
            raise RuntimeError(f"舱体碰撞数必须为 6：{model.attrib.get('name')}")
    if world.findall("model[@name='site_03_flight_pad']"):
        raise RuntimeError("V3 仍包含旧 site_03 圆坪")
    forbidden = [m.attrib.get("name", "") for m in world.iter("model")
                 if m.attrib.get("name", "").startswith(("uav_display_", "uav_v2_"))]
    if forbidden:
        raise RuntimeError(f"V3 含重复展示机：{forbidden}")
    x500 = [inc for inc in world.findall("include") if inc.findtext("name") == "x500_live"]
    if len(x500) != 1:
        raise RuntimeError("V3 必须恰好保留 1 架 x500_live")
    expected_primary = next(d for d in layout["drones"] if d.get("primary"))
    actual_pose = [float(v) for v in x500[0].findtext("pose").split()]
    expected_pose = [expected_primary["x"], expected_primary["y"], expected_primary["z"],
                     0, 0, expected_primary["yaw_gazebo"]]
    if any(abs(a - b) > 1e-6 for a, b in zip(actual_pose, expected_pose)):
        raise RuntimeError(f"x500_live pose 与 V3 UAV_01 不符：{actual_pose}")
    environment_link = model_root.find("model/link[@name='environment_link']")
    collisions = environment_link.findall("collision")
    tree_nodes = [c for c in collisions if c.attrib.get("name", "").startswith("tree_")]
    if len(tree_nodes) != 178 or len(collision_manifest["chunks"]) != 178:
        raise RuntimeError("树木碰撞 chunk 数不是 178")
    if collision_coverage.get("missing_count") != 0 or \
            collision_coverage.get("verified_tree_kind_count") != 9842:
        raise RuntimeError("9842 树木包络覆盖校验失败")
    if len(dock_collisions) != 24:
        raise RuntimeError("V3 舱体碰撞记录必须为 24")
    layout_sha = hashlib.sha256(layout_path.read_bytes()).hexdigest()
    expected_layout_sha = layout.get("_sha256")
    if expected_layout_sha and expected_layout_sha != layout_sha:
        raise RuntimeError("layout 在导出过程中发生变化")
    chunk_hash_by_file = {c["file"]: c["sha256"] for c in collision_manifest["chunks"]}
    tree_files = [LIVE_MODEL / "meshes" / name for name in sorted(chunk_hash_by_file)]
    extra_legacy_tree_objs = sorted(
        p.name for p in (LIVE_MODEL / "meshes").glob("tree_*.obj")
        if p.name not in chunk_hash_by_file)
    tree_hashes = {}
    for path in tree_files:
        if not path.is_file():
            raise RuntimeError(f"缺少 manifest 树木碰撞网格：{path.name}")
        tree_hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name, digest in tree_hashes.items():
        if digest != chunk_hash_by_file[name]:
            raise RuntimeError(f"树木碰撞网格哈希改变：{name}")
    evidence = {
        "schema": "orchard-v3-gazebo-scene-binding-v1",
        "layout": "drone_layout_v3.json",
        "layout_sha256": layout_sha,
        "paths_v3_sha256": hashlib.sha256(paths_path.read_bytes()).hexdigest(),
        "world_file": str(world_path),
        "world_sha256": hashlib.sha256(world_path.read_bytes()).hexdigest(),
        "model_sdf": str(model_path),
        "model_sdf_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
        "dock_asset": layout["dock_asset"]["asset"],
        "dock_asset_sha256": layout["dock_asset"]["sha256"],
        "dock_count": len(dock_models),
        "dock_collision_count": len(dock_collisions),
        "dock_collisions": dock_collisions,
        "tray_support_top_local_z": V3_TRAY_SUPPORT_TOP_Z,
        "tray_world_top_z_by_zone": {
            z["id"]: z["pads"][0]["world_support_top_z"] for z in layout["zones"]},
        "spawn_z_by_pad": {d["pad_id"]: d["z"] for d in layout["drones"]},
        "friction": V3_FRICTION,
        "foundation_size_xy_m": V3_DOCK_FOUNDATION_SIZE,
        "foundation_center_xy_local": V3_DOCK_FOUNDATION_CENTER_XY,
        "tree_collision_sdf_nodes": len(tree_nodes),
        "tree_collision_chunk_count": len(collision_manifest["chunks"]),
        "verified_tree_kind_count": collision_coverage["verified_tree_kind_count"],
        "tree_count": collision_coverage.get("tree_count", 4921),
        "tree_collision_obj_count": len(tree_files),
        "unreferenced_legacy_tree_objs_not_modified": extra_legacy_tree_objs,
        "tree_collision_obj_sha256": tree_hashes,
        "tree_collision_chunks_manifest_sha256": hashlib.sha256(
            (LIVE_MODEL / "tree_collision_chunks.json").read_bytes()).hexdigest(),
        "tree_collision_coverage_sha256": hashlib.sha256(
            (LIVE_MODEL / "tree_collision_coverage.json").read_bytes()).hexdigest(),
        "final_trees_csv_sha256": hashlib.sha256((OUT / "final_trees.csv").read_bytes()).hexdigest(),
        "terrain_visual_and_collision_retained": True,
        "main_road_visual_retained": "roads_visual",
        "v3_paths": path_counts,
        "near_tree_visual_models": sum(
            m.attrib.get("name", "").startswith("v2_near_tree_")
            for m in world.findall("model")),
        "old_v2_pad_collisions": 0,
        "old_v2_station_models": 0,
        "old_static_display_drones": len(forbidden),
        "x500_live_count": 1,
        "x500_live_pose": actual_pose,
        "charging_implemented": False,
        "battery_swap_implemented": False,
        "limitations": [
            "盒式碰撞只覆盖基座、下舱体、后设备舱、舱顶和托盘；不含舱门/气象站/细小零件。",
            "静态 SDF 结构审计不等于 PX4 起飞、充电、干燥或换电验证。",
            "V3 新坐标尚无新的 PX4 任务/飞行结论；旧 B1 证据仍属于 V2。",
        ],
    }
    evidence_path = RESULTS / "orchard_v3_scene_binding.json"
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    print("V3_SCENE_BINDING_OK", json.dumps({
        "docks": len(dock_models), "dock_collisions": len(dock_collisions),
        "tree_chunks": len(tree_nodes), "tree_kinds": 9842,
        "near_trees": evidence["near_tree_visual_models"],
        "layout_sha256": layout_sha}, ensure_ascii=False), flush=True)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    if "--gazebo-trees-only" in argv:
        if bpy is None or not bpy.data.filepath:
            raise SystemExit("--gazebo-trees-only 需要 Blender Python 与已打开的最终场景")
        files = export_tree_variants(target_dir=GAZEBO_GLB, apply_lod=False)
        print("GAZEBO_FULL_TREE_GLBS_OK", json.dumps(files), flush=True)
        return
    layout_version = requested_layout(argv)
    if "--sdf-only" in argv:
        previous = json.loads((OUT / "live_orchard_manifest.json").read_text(encoding="utf-8"))
        world_path = write_live_sdf(previous["sites"], previous["home_site"], layout_version)
        print("GAZEBO_SDF_ONLY_OK", world_path, flush=True)
        return
    if "--world-only" in argv:
        previous = json.loads((OUT / "live_orchard_manifest.json").read_text(encoding="utf-8"))
        home = previous["home_site"]
        world_path = write_live_sdf(previous["sites"], home, layout_version)
        # world-only 不重建 Blender 几何，但必须让网页/网关 manifest 与
        # 当前碰撞、8 机和草地表资产一致；保留既有飞行验证结论字段。
        chunks = json.loads((LIVE_MODEL / "tree_collision_chunks.json").read_text(encoding="utf-8"))
        previous["meshes"].update({
            "collision_policy": "terrain + 4921 trees with simplified trunk/canopy hulls; "
                                "96m chunks and per-tree OBJ coverage audit",
            "collision_triangles": chunks["total_triangles"],
            "collision_coverage": "tree_collision_coverage.json",
        })
        layout_filename = f"drone_layout_{layout_version}.json" if layout_version != "v1" else "drone_layout.json"
        previous["drone_layout"] = layout_filename
        if layout_version == "v3":
            binding = json.loads((RESULTS / "orchard_v3_scene_binding.json").read_text(encoding="utf-8"))
            previous["gazebo_v3"] = {
                "schema": binding["schema"],
                "layout_sha256": binding["layout_sha256"],
                "paths_v3_sha256": binding["paths_v3_sha256"],
                "world_sha256": binding["world_sha256"],
                "model_sdf_sha256": binding["model_sdf_sha256"],
                "dock_asset_sha256": binding["dock_asset_sha256"],
                "dock_count": 4, "dock_collision_count": 24,
                "tray_support_top_local_z": V3_TRAY_SUPPORT_TOP_Z,
                "tree_collision_chunk_count": 178,
                "verified_tree_kind_count": 9842,
                "evidence": "results/orchard_live/evidence/orchard_v3_scene_binding.json",
                "preview_evidence": "results/orchard_live/evidence/orchard_v3_gazebo_docks.json",
            }
            previous["static_drone_policy"] = (
                "V3 4 user dual docks/8 PX4 targets; Gazebo contains only UAV_01 x500_live at "
                "V3 spawn_z; UAV_02..08 are spawned by fleet scripts; no old pads, transparent "
                "stations or uav_display_*; charging/drying/swap not connected")
        else:
            previous.pop("gazebo_v3", None)
            previous["static_drone_policy"] = (
                "v2 4 zones/8 pads; phase A web has 1 dynamic + 7 target placeholders; "
                "Gazebo world contains only UAV_01 x500_live until B1 spawns independent PX4 instances; "
                "no fixed duplicate UAV_02..08 models")
        previous["grass"] = {
            "visual": "full terrain grass material on web; Gazebo legacy near-home mesh retained",
            "texture_repeat_m": 2.0,
            "coverage": "web: all 4284 terrain.obj triangles; grass blades near Z1-Z4 only; "
                        "Gazebo: near-home mesh, full-terrain Gazebo material pending verification",
            "road_mask": ("V3 front-hub ribbons above terrain; main roads unchanged"
                           if layout_version == "v3" else
                           "v2 ribbons sit above terrain; existing main road remains above grass"),
        }
        manifest_text = json.dumps(previous, ensure_ascii=False, indent=2) + "\n"
        (OUT / "live_orchard_manifest.json").write_text(manifest_text, encoding="utf-8")
        (WEB / "manifest.json").write_text(manifest_text, encoding="utf-8")
        public = OUT.parents[2] / "platform" / "public" / "live-orchard"
        if public.is_dir():
            (public / "manifest.json").write_text(manifest_text, encoding="utf-8")
        dist = OUT.parents[2] / "platform" / "dist" / "live-orchard"
        if dist.is_dir():
            (dist / "manifest.json").write_text(manifest_text, encoding="utf-8")
        print("LIVE_WORLD_ONLY_OK", world_path, flush=True)
        return
    if bpy is not None and bpy.data.filepath and Path(bpy.data.filepath).resolve() != (OUT / "orchard_final_clean.blend").resolve():
        print("WARNING: 当前不是预期最终文件：", bpy.data.filepath)
    rows = collect_trees()
    sites = collect_sites()
    home = next(s for s in sites if s["site_id"] == DYNAMIC_SITE)
    roads = collect_roads()
    csv_path = export_csv(rows)
    environment_glb, selected = export_web_environment(home)
    variants = export_tree_variants()
    world_path = write_live_sdf(sites, home)

    terrain_stats = obj_bounds(MESHES / "terrain.obj")
    tree_stats = {
        "count": len(rows),
        "unique_ids": len({r["tree_id"] for r in rows}),
        "scale_multiplier_values": sorted({r["scale_multiplier"] for r in rows}),
        "height_m": [min(r["actual_height_m"] for r in rows),
                     max(r["actual_height_m"] for r in rows)],
        "min_root_spacing_note": "道路迁移后的实测最小间距由独立校验脚本计算",
    }
    manifest = {
        "schema": "mango-orchard-live-scene-v1",
        "status": "SYNTHETIC_NOT_GEOREFERENCED",
        "source_blend": str(OUT / "orchard_final_clean.blend"),
        "source_blend_saved_by_export": False,
        "world_name": WORLD_NAME,
        "dynamic_site": DYNAMIC_SITE,
        "home_site": home,
        "coordinate_frames": {
            "blender": {"up": "Z", "units": "m", "origin": "synthetic project origin"},
            "gazebo": {"up": "Z", "units": "m", "enu_world": True},
            "px4_ned": {"x": "north", "y": "east", "z": "down",
                        "origin": "EKF current home; subtract home_ned before display"},
            "web_three": {"x": "east", "y": "up", "z": "-north",
                          "origin": DYNAMIC_SITE, "units": "m"},
            "px4_to_gazebo_bridge": "gz=(ned_y,ned_x,-ned_z) for EKF origin only",
            "home_relative": "east=ned_y-home_y; north=ned_x-home_x; up=-(ned_z-home_z)",
        },
        "sites": sites,
        "trees": {**tree_stats, "csv": "final_trees.csv",
                  "instances_web": "tree_instances.json"},
        "roads": roads,
        "meshes": {
            "terrain": "model://orchard_static/meshes/terrain.obj",
            "roads": "model://orchard_static/meshes/roads.obj",
            "canopies": "model://orchard_static/meshes/tree_canopies.obj",
            "trunks": "model://orchard_static/meshes/tree_trunks.obj",
            "terrain_stats": terrain_stats,
            "collision_policy": "terrain + 4921 trees with simplified trunk/canopy hulls; "
                                "96m chunks and per-tree OBJ coverage audit",
            "collision_triangles": collision_manifest["total_triangles"],
            "collision_coverage": "tree_collision_coverage.json",
        },
        "web": {
            "environment_glb": environment_glb.name,
            "tree_variant_glbs": variants,
            "environment_selected_mesh_objects": selected,
            "tree_rendering": "five shared glTF variants with InstancedMesh; count remains 4921",
            "texture_policy": "exported JPEG copies only; source assets unchanged",
        },
        "gazebo_world": str(world_path),
        "drone_layout": "drone_layout.json",
        "static_drone_policy": "1 PX4 x500_live + 7 fixed-base display models; "
                               "display rotors are visual joint controllers without lift",
        "flight_ready": "NOT_TESTED_UNTIL_SITL_VALIDATION",
    }
    collision_report_path = (OUT.parents[2] / "results" / "orchard_live" / "evidence"
                             / "collision_realism_verification.json")
    if collision_report_path.is_file():
        collision_report = json.loads(collision_report_path.read_text(encoding="utf-8"))
        regression = collision_report.get("px4_regression") or {}
        runs = regression.get("runs") or []
        passing_runs = [run for run in runs if run.get("waypoints") == "7/7"
                         and run.get("rtl") and run.get("landed")
                         and run.get("armed_after_completion") is False]
        if passing_runs:
            latest = passing_runs[-1]
            manifest["flight_ready"] = "PASS_PX4_SITL_SYNTHETIC_ONLY"
            manifest["flight_validation"] = {
                "run_id": latest["run_id"],
                "report": "results/orchard_live/evidence/collision_realism_verification.json",
                "mission_driver": latest.get("mission_driver"),
                "scope": "historical post-collision SITL regression; 7/7 waypoints, RTL/land/disarm; "
                         "not a new flight after final display/grass changes, continuous truth contact proof, "
                         "real georeferencing or obstacle avoidance",
                "caveat": latest.get("caveat"),
                "legacy_validation_index": "results/orchard_live/live_flight_validation.json "
                                            "still has latest_complete_flight=orchard_final_13 and was not rewritten",
            }
    validation_path = OUT.parents[2] / "results" / "orchard_live" / "live_flight_validation.json"
    if "flight_validation" not in manifest and validation_path.is_file():
        validation = json.loads(validation_path.read_text(encoding="utf-8"))
        latest = validation.get("latest_complete_flight") or {}
        if latest.get("status") == "PASS":
            manifest["flight_ready"] = "PASS_PX4_SITL_SYNTHETIC_ONLY"
            manifest["flight_validation"] = {
                "run_id": latest.get("run_id"),
                "request_id": latest.get("request_id"),
                "report": "results/orchard_live/live_flight_validation.json",
                "scope": "1 dynamic x500_live; 7 road waypoints; RTL/land/disarm verified; not real georeferencing or obstacle avoidance",
                "known_height_reference_limitation": "PX4/EKF home-relative altitude after landing may differ from Gazebo ground truth by several tenths of a metre",
            }
    (OUT / "live_orchard_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    compact = [[r["tree_id"], r["variant"], r["x"], r["y"], r["z"],
                r["sx"], r["sy"], r["sz"], r["rotation_z"], r["actual_height_m"]]
               for r in rows]
    (WEB / "tree_instances.json").write_text(
        json.dumps(compact, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (WEB / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for name in ["orchard_environment.glb", *variants, "tree_instances.json"]:
        p = WEB / name
        print("WEB_ASSET", name, p.stat().st_size,
              hashlib.sha256(p.read_bytes()).hexdigest()[:16], flush=True)
    print("LIVE_SCENE_EXPORT_OK trees", len(rows), "roads", len(roads),
          "home", home, "world", world_path, flush=True)


if __name__ == "__main__":
    main()
