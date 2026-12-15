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


def export_tree_variants():
    files = []
    export_col = bpy.data.collections.new("_WEB_EXPORT_TEMP")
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
            obj.name = f"WEB_TREE_VARIANT_{variant:02d}"
            obj.parent = None
            obj.matrix_world = source.matrix_world.copy()
            export_col.objects.link(obj)
            triangle_count = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
            target_triangles = 1400
            if triangle_count > target_triangles:
                decimate = obj.modifiers.new("WEB_ONLY_decimate", "DECIMATE")
                decimate.decimate_type = "COLLAPSE"
                decimate.ratio = target_triangles / triangle_count
                decimate.use_collapse_triangulate = True
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.modifier_apply(modifier=decimate.name)
            print("WEB_VARIANT_LOD", variant, triangle_count, "->",
                  sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons), flush=True)
            obj.hide_set(False)
            obj.hide_viewport = False
            obj.hide_render = False
            bpy.context.view_layer.update()
            if not obj.visible_get():
                raise RuntimeError(f"变体 {variant} 临时导出副本仍不可见")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            target = WEB / f"mango_variant_{variant:02d}.glb"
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


def write_live_sdf(sites, home):
    LIVE_MODEL.mkdir(parents=True, exist_ok=True)
    build_upward_road_visual()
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
      <visual name="canopy_visual"><geometry><mesh><uri>model://orchard_static/meshes/tree_canopies.obj</uri></mesh></geometry></visual>
      <visual name="trunk_visual"><geometry><mesh><uri>model://orchard_static/meshes/tree_trunks.obj</uri></mesh></geometry></visual>
      <visual name="pads_visual"><geometry><mesh><uri>model://orchard_static/meshes/pads.obj</uri></mesh></geometry></visual>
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

    layout_path = OUT / "drone_layout.json"
    if not layout_path.is_file():
        raise RuntimeError("缺少 drone_layout.json，请先运行 prepare_orchard_details.py")
    drone_layout = json.loads(layout_path.read_text(encoding="utf-8"))
    if len(drone_layout.get("drones", [])) != 8:
        raise RuntimeError("无人机布局必须恰好包含 8 架")
    if sum(bool(d.get("dynamic")) for d in drone_layout["drones"]) != 1:
        raise RuntimeError("无人机布局必须恰好包含 1 架 dynamic")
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

    static_drones = [display_drone_sdf(drone) for drone in drone_layout["drones"] if not drone["dynamic"]]

    hx, hy, hz = home["x"], home["y"], home["z"]
    # SITE_03 原橙色圆垫只有约 1 m 半径且没有碰撞。新增 5 m 平整平台。
    # 2026-12-14 对 terrain.obj 中心三角形实测：半径 2.5 m 边缘约
    # hz-0.156 .. hz+0.156 m；旧顶面 hz+0.06 会埋住低侧，故取 hz+0.24。
    # x500 起落架最低点约在 model origin 下方 0.23 m。
    pad_top = hz + 0.24
    pad_thickness = 0.58
    pad_center_z = pad_top - pad_thickness / 2
    drone_spawn_z = pad_top + 0.235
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
    {landing_pad}
    {''.join(static_drones)}
    <include>
      <uri>model://x500_vision</uri>
      <name>x500_live</name>
      <pose>{hx:.5f} {hy:.5f} {drone_spawn_z:.5f} 0 0 0</pose>
    </include>
  </world>
</sdf>
'''
    target = GAZEBO / "orchard_live.sdf"
    target.write_text(world, encoding="utf-8")
    return target


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    if "--world-only" in argv:
        previous = json.loads((OUT / "live_orchard_manifest.json").read_text(encoding="utf-8"))
        home = previous["home_site"]
        world_path = write_live_sdf(previous["sites"], home)
        # world-only 不重建 Blender 几何，但必须让网页/网关 manifest 与
        # 当前碰撞、8 机和草地表资产一致；保留既有飞行验证结论字段。
        chunks = json.loads((LIVE_MODEL / "tree_collision_chunks.json").read_text(encoding="utf-8"))
        previous["meshes"].update({
            "collision_policy": "terrain + 4921 trees with simplified trunk/canopy hulls; "
                                "96m chunks and per-tree OBJ coverage audit",
            "collision_triangles": chunks["total_triangles"],
            "collision_coverage": "tree_collision_coverage.json",
        })
        previous["drone_layout"] = "drone_layout.json"
        previous["static_drone_policy"] = (
            "1 PX4 x500_live + 7 fixed-base display models; "
            "display rotors are visual joint controllers without lift")
        previous["grass"] = {
            "visual": "model://orchard_live/meshes/grass_near_home.obj",
            "texture_repeat_m": 2.0,
            "coverage": "near-home terrain cells with main-pad exclusion; roads sit above the grass surface and are not cut out",
            "road_mask": "none; measured road surface is above the grass overlay",
        }
        manifest_text = json.dumps(previous, ensure_ascii=False, indent=2) + "\n"
        (OUT / "live_orchard_manifest.json").write_text(manifest_text, encoding="utf-8")
        (WEB / "manifest.json").write_text(manifest_text, encoding="utf-8")
        public = OUT.parents[2] / "platform" / "public" / "live-orchard"
        if public.is_dir():
            (public / "manifest.json").write_text(manifest_text, encoding="utf-8")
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
