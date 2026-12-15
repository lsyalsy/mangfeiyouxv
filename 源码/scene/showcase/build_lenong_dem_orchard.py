#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""乐弄村公开论文点位的候选 100 亩 DEM + 低资源静态果园展示。

边界未确认，不是实测果园；不连接 Gazebo/PX4/ROS。
所有树木为少量展示性实例，共享网格；草叶只分布在近景小区。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import random
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
sys.path.insert(0, str(SHOWCASE))
import build_showcase as base  # noqa: E402
import apply_dry_ground  # noqa: E402

SOURCE = SHOWCASE.parents[1]
RESULTS = SOURCE / "results" / "dem_lenong_candidate_100mu"
ASSETS = SHOWCASE.parent / "assets" / "library"
OUT_DIR = SHOWCASE / "lenong_dem"
OUT_BLEND = OUT_DIR / "lenong_dem_orchard.blend"
OUT_BLEND_BUILD = OUT_DIR / "lenong_dem_orchard.build.blend"
OUT_OVERVIEW = OUT_DIR / "lenong_dem_overview.png"
OUT_DETAIL = OUT_DIR / "lenong_orchard_detail.png"
OUT_DRONE = OUT_DIR / "lenong_drone_detail.png"
OUT_TERRAIN = OUT_DIR / "lenong_terrain_elevations.png"
OUT_MANIFEST = OUT_DIR / "lenong_dem_orchard_manifest.json"

SITE_W = 258.2
SITE_H = 258.2
Z_MIN = 1333.913818359375
Z_MAX = 1403.01611328125
CENTER_LON = 101.7797222222
CENTER_LAT = 26.4847222222
CENTER_UTM_E = 777102.467
CENTER_UTM_N = 2932364.789


def available_ram_mb() -> float:
    class Status(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
            ("total_phys", ctypes.c_ulonglong), ("avail_phys", ctypes.c_ulonglong),
            ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong),
            ("avail_extended", ctypes.c_ulonglong),
        ]
    status = Status()
    status.length = ctypes.sizeof(Status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.avail_phys / 1048576.0


def require_memory(minimum_mb=650):
    free = available_ram_mb()
    print(f"MEMORY_AVAILABLE_MB {free:.0f}", flush=True)
    if free < minimum_mb:
        raise RuntimeError(f"可用内存仅 {free:.0f} MB，停止加载以避免系统过载")


def parse_args(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-render", action="store_true")
    parser.add_argument("--trees", type=int, default=20)
    parser.add_argument("--grass-clumps", type=int, default=3000)
    parser.add_argument("--overview-only", action="store_true")
    args = parser.parse_args(argv)
    args.trees = max(0, min(args.trees, 24))
    args.grass_clumps = max(0, min(args.grass_clumps, 5000))
    return args


class Terrain:
    def __init__(self):
        data = np.load(RESULTS / "elevation_grid.npz")
        self.z = data["elevation"].astype(np.float32) - Z_MIN
        self.n = self.z.shape[0]
        self.cell = SITE_W / (self.n - 1)

    def height(self, x, y):
        fx = max(0.0, min(SITE_W - 1e-5, x + SITE_W / 2)) / self.cell
        fy = max(0.0, min(SITE_H - 1e-5, y + SITE_H / 2)) / self.cell
        ix, iy = int(fx), int(fy)
        tx, ty = fx - ix, fy - iy
        ix = min(ix, self.n - 2)
        iy = min(iy, self.n - 2)
        z00 = self.z[iy, ix]
        z10 = self.z[iy, ix + 1]
        z01 = self.z[iy + 1, ix]
        z11 = self.z[iy + 1, ix + 1]
        return float((1 - ty) * ((1 - tx) * z00 + tx * z10)
                     + ty * ((1 - tx) * z01 + tx * z11))


def collection(name):
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    return col


def import_glb(path, col):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    objects = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"没有网格：{path}")
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        col.objects.link(obj)
    return objects, meshes


def world_bounds(objects):
    bpy.context.view_layer.update()
    points = [obj.matrix_world @ Vector(c) for obj in objects if obj.type == "MESH"
              for c in obj.bound_box]
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return low, high


def decimate(meshes):
    before = sum(len(o.data.polygons) for o in meshes)
    for obj in meshes:
        name = obj.name.lower()
        material_names = " ".join(
            slot.material.name.lower() for slot in obj.material_slots if slot.material)
        classification = f"{name} {material_names}"
        if any(k in classification for k in ("bark", "structure", "trunk", "branch")):
            ratio = 0.34
        elif "fruit" in classification:
            ratio = 0.65
        else:
            # 叶片与果实材质的几何不能激进塌陷，否则树冠会明显变稀。
            ratio = 1.0
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        mod = obj.modifiers.new("low_resource_display", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)
        obj.data.update()
    after = sum(len(o.data.polygons) for o in meshes)
    print(f"DECIMATE {before} -> {after}", flush=True)
    return before, after


def make_normalized_asset(path, name, col, target_height=None, target_longest=None,
                          do_decimate=False):
    objects, meshes = import_glb(path, col)
    if do_decimate:
        decimate(meshes)
    low, high = world_bounds(objects)
    dims = high - low
    if target_height is not None:
        scale = target_height / max(dims.z, 1e-6)
    else:
        scale = target_longest / max(dims.x, dims.y, dims.z)
    root = bpy.data.objects.new(name, None)
    col.objects.link(root)
    roots = [o for o in objects if o.parent not in objects]
    for obj in roots:
        matrix = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = matrix
    root.scale = (scale, scale, scale)
    bpy.context.view_layer.update()
    low, high = world_bounds(objects)
    center = (low + high) * 0.5
    root.location.x -= center.x
    root.location.y -= center.y
    bpy.context.view_layer.update()
    low, high = world_bounds(objects)
    root.location.z -= low.z
    root["source_file"] = path.name
    root["display_only"] = True
    bpy.context.view_layer.update()
    return root


def clone_hierarchy(source, col):
    objects = [source, *source.children_recursive]
    copies = {}
    for obj in objects:
        new = obj.copy()
        if obj.type == "MESH":
            new.data = obj.data
        col.objects.link(new)
        copies[obj] = new
    for old, new in copies.items():
        if old.parent is not None:
            new.parent = copies.get(old.parent, old.parent)
        new.matrix_basis = old.matrix_basis.copy()
    return copies[source]


def build_terrain(terrain, ground_col):
    n = terrain.n
    vertices = []
    uvs = []
    for iy in range(n):
        y = -SITE_H / 2 + iy * terrain.cell
        for ix in range(n):
            x = -SITE_W / 2 + ix * terrain.cell
            vertices.append((x, y, float(terrain.z[iy, ix])))
            uvs.append(((x + SITE_W / 2) / 5.0, (y + SITE_H / 2) / 5.0))
    faces = []
    for iy in range(n - 1):
        for ix in range(n - 1):
            a = iy * n + ix
            faces.append((a, a + 1, a + n + 1, a + n))
    mesh = bpy.data.meshes.new("lenong_dem_129_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        for loop_index in poly.loop_indices:
            vertex_index = mesh.loops[loop_index].vertex_index
            uv.data[loop_index].uv = uvs[vertex_index]
    obj = bpy.data.objects.new("terrain_cutaway", mesh)
    ground_col.objects.link(obj)
    obj["source"] = "Copernicus DEM GLO-30; bilinear resampling to 129x129"
    obj["site_status"] = "SITE_UNCONFIRMED_PAPER_POINT_BUFFER"
    obj["absolute_elevation_at_local_z0_m"] = Z_MIN
    obj["candidate_center_lonlat"] = (CENTER_LON, CENTER_LAT)
    apply_dry_ground.apply_dry_ground()
    refine_ground_material()
    return {"vertices": len(vertices), "faces": len(faces)}


def refine_ground_material():
    mat = bpy.data.materials.get("Dry_Short_Grass_Soil_PBR")
    if not mat:
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    diff = next((n for n in nodes if n.type == "TEX_IMAGE" and n.image
                 and n.image.name.startswith("00_image_0")), None)
    if diff and diff.inputs["Vector"].is_linked:
        mapping = diff.inputs["Vector"].links[0].from_node
        mapping.inputs["Scale"].default_value = (0.45, 0.45, 0.45)
    bsdf = nodes.get("Principled BSDF")
    if not bsdf or not bsdf.inputs["Base Color"].is_linked:
        return
    mix = bsdf.inputs["Base Color"].links[0].from_node
    coord = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.035
    noise.inputs["Detail"].default_value = 3.0
    noise.inputs["Roughness"].default_value = 0.65
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.10, 0.10, 0.10, 1)
    ramp.color_ramp.elements[1].position = 0.76
    ramp.color_ramp.elements[1].color = (0.42, 0.42, 0.42, 1)
    links.new(coord.outputs["Object"], noise.inputs["Vector"])
    links.new(noise.outputs[0], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], mix.inputs[0])


def build_grass(terrain, tree_positions, count, col):
    rng = random.Random(20261212)
    vertices, colors, faces = [], [], []
    accepted = 0
    for _ in range(count * 5):
        if accepted >= count:
            break
        x = rng.uniform(-10, 49)
        y = rng.uniform(-108, -61)
        if any((x - tx) ** 2 + (y - ty) ** 2 < 1.1 ** 2 for tx, ty in tree_positions):
            continue
        accepted += 1
        z = terrain.height(x, y) + 0.025
        h = rng.uniform(0.045, 0.105)
        w = rng.uniform(0.005, 0.010)
        tint = rng.uniform(0.8, 1.15)
        for blade in range(3):
            yaw = rng.uniform(0, math.tau)
            forward = Vector((math.cos(yaw), math.sin(yaw), 0))
            side = Vector((-math.sin(yaw), math.cos(yaw), 0))
            root = Vector((x, y, z))
            mid = root + Vector((0, 0, h * 0.55)) + forward * 0.018
            tip = root + Vector((0, 0, h)) + forward * 0.04
            points = [root - side * w, root + side * w,
                      mid - side * w * 0.5, mid + side * w * 0.5, tip]
            index = len(vertices)
            vertices.extend(tuple(p) for p in points)
            colors.extend([(0.10 * tint, 0.15 * tint, 0.04 * tint, 1)] * 4)
            colors.append((0.19 * tint, 0.26 * tint, 0.075 * tint, 1))
            faces.append((index, index + 1, index + 3, index + 2))
            faces.append((index + 2, index + 3, index + 4))
    mesh = bpy.data.meshes.new("near_grass_merged_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    attr = mesh.color_attributes.new(name="grass_color", type="FLOAT_COLOR", domain="POINT")
    for i, color in enumerate(colors):
        attr.data[i].color = color
    mat = bpy.data.materials.new("Dry_Grass_Blades")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.9
    vertex = nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = "grass_color"
    links.new(vertex.outputs["Color"], bsdf.inputs["Base Color"])
    obj = bpy.data.objects.new("visual_grass_clumps", mesh)
    col.objects.link(obj)
    obj["scope"] = "仅近景视觉草叶，不参与仿真、碰撞或覆盖计算"
    return {"clumps": accepted, "vertices": len(vertices), "faces": len(faces)}


def point_camera(camera, target):
    camera.rotation_euler = (Vector(target) - camera.location).to_track_quat("-Z", "Y").to_euler()


def setup_cameras(lights_col, camera_col, terrain, drone_x, drone_y):
    world = bpy.context.scene.world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.66, 0.75, 0.83, 1)
    background.inputs["Strength"].default_value = 0.35
    sun_data = bpy.data.lights.new("sun_low_resource", type="SUN")
    sun_data.energy = 2.2
    sun_data.angle = math.radians(9)
    sun = bpy.data.objects.new("sun_low_resource", sun_data)
    lights_col.objects.link(sun)
    sun.rotation_euler = (math.radians(31), math.radians(-24), math.radians(-38))

    camera_data = bpy.data.cameras.new("overview_camera")
    camera = bpy.data.objects.new("overview_camera", camera_data)
    camera_col.objects.link(camera)
    camera.location = (82, -137, 105)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 106
    point_camera(camera, (22, -79, 46))
    bpy.context.scene.camera = camera

    detail_data = bpy.data.cameras.new("orchard_detail_camera")
    detail = bpy.data.objects.new("orchard_detail_camera", detail_data)
    camera_col.objects.link(detail)
    detail.location = (48, -116, 58)
    detail.data.lens = 43
    point_camera(detail, (23, -82, 49))

    drone_data = bpy.data.cameras.new("drone_detail_camera")
    drone_cam = bpy.data.objects.new("drone_detail_camera", drone_data)
    camera_col.objects.link(drone_cam)
    drone_cam.location = (drone_x + 2.1, drone_y - 2.8,
                          terrain.height(drone_x, drone_y) + 1.65)
    drone_data.lens = 58
    point_camera(drone_cam, (drone_x, drone_y,
                             terrain.height(drone_x, drone_y) + 0.12))

    terrain_data = bpy.data.cameras.new("terrain_elevation_camera")
    terrain_cam = bpy.data.objects.new("terrain_elevation_camera", terrain_data)
    camera_col.objects.link(terrain_cam)
    terrain_cam.location = (0, 0, 310)
    terrain_data.type = "ORTHO"
    terrain_data.ortho_scale = 286
    point_camera(terrain_cam, (0, 0, 40))
    return camera, detail, drone_cam, terrain_cam


def make_elevation_material(terrain_obj):
    mat = bpy.data.materials.new("DEM_Elevation_1334_1403m")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    emission = nodes.new("ShaderNodeEmission")
    ramp = nodes.new("ShaderNodeValToRGB")
    separate = nodes.new("ShaderNodeSeparateXYZ")
    geometry = nodes.new("ShaderNodeNewGeometry")
    map_range = nodes.new("ShaderNodeMapRange")
    map_range.inputs["From Min"].default_value = 0.0
    map_range.inputs["From Max"].default_value = Z_MAX - Z_MIN
    colors = [
        (0.00, (0.16, 0.30, 0.55, 1)),
        (0.22, (0.20, 0.55, 0.55, 1)),
        (0.43, (0.36, 0.65, 0.34, 1)),
        (0.64, (0.80, 0.75, 0.35, 1)),
        (0.82, (0.62, 0.40, 0.22, 1)),
        (1.00, (0.88, 0.86, 0.78, 1)),
    ]
    cr = ramp.color_ramp
    cr.elements.remove(cr.elements[1])
    cr.elements[0].position = colors[0][0]
    cr.elements[0].color = colors[0][1]
    for position, color in colors[1:]:
        element = cr.elements.new(position)
        element.color = color
    links.new(geometry.outputs["Position"], separate.inputs["Vector"])
    links.new(separate.outputs["Z"], map_range.inputs["Value"])
    links.new(map_range.outputs["Result"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], emission.inputs["Color"])
    emission.inputs["Strength"].default_value = 1.0
    links.new(emission.outputs["Emission"], out.inputs["Surface"])
    terrain_obj.data.materials.append(mat)
    return mat


def configure_render():
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.render.use_persistent_data = False
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 760
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.filepath = str(OUT_OVERVIEW)
    scene.eevee.taa_render_samples = 16
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0.15
    scene.render.film_transparent = False


def save_scene():
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    for path in (OUT_BLEND_BUILD, Path(str(OUT_BLEND_BUILD) + "@")):
        if path.exists():
            path.unlink()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_BLEND_BUILD))
    print("BLEND_BUILD_SAVED", OUT_BLEND_BUILD, flush=True)


def main():
    args = parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    require_memory()
    base.reset_scene()
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "METERS"

    ground_col = collection("01_TERRAIN_AND_GROUND")
    tree_col = collection("02_MANGO_TREES_LINKED")
    rock_col = collection("03_ROCKS")
    grass_col = collection("04_NEAR_GRASS")
    drone_col = collection("05_DRONE_DISPLAY")
    light_col = collection("06_LIGHTS")
    camera_col = collection("07_CAMERAS")

    terrain = Terrain()
    terrain_stats = build_terrain(terrain, ground_col)
    require_memory()

    placements = []
    for row in range(4):
        for col in range(6):
            if len(placements) >= args.trees:
                break
            x = 5.0 + col * 5.2 + (row % 2) * 0.8
            y = -91.0 + row * 5.3
            placements.append((x, y, (row + col) % 2))

    roots = []
    base_scales = {}
    for variant in (0, 1):
        if not any(p[2] == variant for p in placements):
            continue
        path = ASSETS / "trees" / "mango_variants" / f"mango_jagobo_{variant + 1:02d}.glb"
        root = make_normalized_asset(
            path, f"mango_template_{variant + 1:02d}", tree_col,
            target_height=3.35 + variant * 0.25, do_decimate=True,
        )
        roots.append(root)
        base_scales[variant] = tuple(root.scale)
        require_memory()

    tree_records = []
    for index, (x, y, variant) in enumerate(placements, 1):
        source = roots[variant] if len(roots) == 2 else roots[0]
        root = source if index == 1 else None
        # 每个变体的第一株由该模板承担，其余复制。
        if source.get("used_by_instance"):
            root = clone_hierarchy(source, tree_col)
        else:
            root = source
            source["used_by_instance"] = True
        factor = 0.92 + ((index * 37) % 17) / 100.0
        root.scale = tuple(v * factor for v in base_scales[variant])
        root.location = (x, y, terrain.height(x, y) + 0.025)
        root.rotation_euler.z = math.radians((index * 47) % 360)
        root.name = f"mango_tree_{index:02d}"
        root["instance_note"] = "共享网格的展示实例；位置为示意，非真实果园株行距"
        tree_records.append({"id": index, "x": x, "y": y,
                             "ground_local_z": round(terrain.height(x, y), 3)})
    bpy.context.view_layer.update()
    print("MANGO_TREES", len(tree_records), flush=True)

    rock_specs = [
        ("rock_weathered_07.glb", (0.5, -96.0), 1.25, 18),
        ("rock_weathered_09.glb", (37.5, -68.0), 1.05, -22),
        ("rock_weathered_07.glb", (34.0, -101.0), 0.75, 64),
    ]
    for i, (filename, (x, y), size, angle) in enumerate(rock_specs, 1):
        root = make_normalized_asset(
            ASSETS / "rocks" / filename, f"rock_{i:02d}", rock_col,
            target_longest=size,
        )
        root.location = (x, y, terrain.height(x, y) - 0.08)
        root.rotation_euler.z = math.radians(angle)

    drone = make_normalized_asset(
        ASSETS / "drones" / "drone_mavic3_size.glb", "display_drone", drone_col,
        target_longest=0.55,
    )
    drone_x, drone_y = 31.5, -92.0
    drone.location = (drone_x, drone_y, terrain.height(drone_x, drone_y) + 0.035)
    drone.rotation_euler.z = math.radians(24)
    drone["flight_note"] = "地面静态展示位置，不是 PX4 航点或仿真飞行状态"

    grass_stats = build_grass(
        terrain, [(r["x"], r["y"]) for r in tree_records], args.grass_clumps, grass_col)
    overview, detail, drone_cam, terrain_cam = setup_cameras(
        light_col, camera_col, terrain, drone_x, drone_y)
    configure_render()
    make_elevation_material(bpy.data.objects["terrain_cutaway"])

    stats = {
        "scope": "公开论文点位的候选100亩DEM与局部展示性果园；非实测地块、非真实株行布局、非仿真结果",
        "site_status": "SITE_UNCONFIRMED",
        "bounds_known": False,
        "paper_point": {
            "name": "攀枝花市仁和区乐弄村三组，26度果园基地",
            "lonlat_assumed_wgs84": [CENTER_LON, CENTER_LAT],
            "coordinate_reference_note": "论文坐标暂按WGS84用于DEM采样和UTM47N换算，原文大地基准尚未核实；不得直接作为测绘边界或无人机航点",
            "paper_elevation_m": 1390,
            "paper_slope_deg": 8,
            "source": "胡斌等，间种绿肥及其还田对攀枝花地区芒果园土壤养分和芒果产量的影响，2021，DOI 10.19675/j.cnki.1006-687x.2021.01063",
        },
        "candidate_bounds_utm47n": [776973.367, 2932235.689, 777231.567, 2932493.889],
        "size_m": [SITE_W, SITE_H],
        "area_mu": 100.0,
        "elevation_absolute_range_m": [1333.91, 1403.02],
        "display_z_offset_m": Z_MIN,
        "dem_resolution": "源GLO-30约30m；显示重采样129x129；不能识别台地坎、树行或树盘",
        "terrain": terrain_stats,
        "trees": {"count": len(tree_records), "linked_meshes": True,
                  "layout": "4行×6列范围内的示意补位，不是实测行向/株行距"},
        "grass": grass_stats,
        "rocks": len(rock_specs),
        "drone": "Mavic 3尺寸示意模型，静态展示",
        "render": {"threads": 2, "samples": 16, "resolution": [1100, 760]},
        "simulation_connected": False,
    }
    OUT_MANIFEST.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    save_scene()
    require_memory(550)

    if not args.no_render:
        scene.render.filepath = str(OUT_OVERVIEW)
        bpy.ops.render.render(write_still=True)
        print("OVERVIEW_RENDER_OK", OUT_OVERVIEW, flush=True)
        if not args.overview_only:
            require_memory(500)
            scene.camera = detail
            scene.render.filepath = str(OUT_DETAIL)
            bpy.ops.render.render(write_still=True)
            print("DETAIL_RENDER_OK", OUT_DETAIL, flush=True)

            require_memory(500)
            scene.camera = drone_cam
            scene.render.resolution_x = 900
            scene.render.resolution_y = 650
            scene.render.filepath = str(OUT_DRONE)
            bpy.ops.render.render(write_still=True)
            print("DRONE_RENDER_OK", OUT_DRONE, flush=True)

            require_memory(500)
            elevation_mat = bpy.data.materials["DEM_Elevation_1334_1403m"]
            for polygon in bpy.data.objects["terrain_cutaway"].data.polygons:
                polygon.material_index = 1
            for collection_name in ("02_MANGO_TREES_LINKED", "03_ROCKS",
                                    "04_NEAR_GRASS", "05_DRONE_DISPLAY"):
                bpy.data.collections[collection_name].hide_render = True
            scene.camera = terrain_cam
            scene.render.resolution_x = 900
            scene.render.resolution_y = 900
            scene.eevee.taa_render_samples = 8
            scene.render.filepath = str(OUT_TERRAIN)
            bpy.ops.render.render(write_still=True)
            print("TERRAIN_RENDER_OK", OUT_TERRAIN, flush=True)
            bpy.data.collections["02_MANGO_TREES_LINKED"].hide_render = False
            bpy.data.collections["03_ROCKS"].hide_render = False
            bpy.data.collections["04_NEAR_GRASS"].hide_render = False
            bpy.data.collections["05_DRONE_DISPLAY"].hide_render = False
            terrain = bpy.data.objects["terrain_cutaway"]
            for polygon in terrain.data.polygons:
                polygon.material_index = 0
            terrain.active_material_index = 0
            scene.camera = overview
            scene.render.resolution_x = 1100
            scene.render.resolution_y = 760
    print("LENONG_SCENE_DONE", flush=True)


if __name__ == "__main__":
    main()
