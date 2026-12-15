#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""使用用户下载的 Sketchfab 资产搭建静态小果园场景。

不连接 Gazebo/PX4/ROS，不生成航线或实验结论；仅检查资产导入、比例、
材质、朝向和组合展示效果。
"""

from pathlib import Path
import json
import math
import sys

import bpy
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
sys.path.insert(0, str(SHOWCASE))
import build_showcase as base  # noqa: E402
import ground_enhancement  # noqa: E402
import apply_dry_ground  # noqa: E402
import cutout_refinement  # noqa: E402

ASSETS = SHOWCASE.parent / "assets"
DOWNLOADS = SHOWCASE.parents[2] / "3D资源"
TREE_DIR = ASSETS / "library" / "trees" / "sketchfab_jungle_jim"
OUT_BLEND = SHOWCASE / "imported_orchard_scene.blend"
OUT_PNG = SHOWCASE / "imported_orchard_scene.png"
OUT_MANIFEST = SHOWCASE / "imported_orchard_manifest.json"


def import_glb(path: Path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    objects = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"{path.name} 没有网格")
    return objects, meshes


def bounds(objects):
    bpy.context.view_layer.update()
    points = []
    for obj in objects:
        if obj.type == "MESH":
            points.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return low, high


def place_asset(path, name, location, target_height=None, target_longest=None,
                rotation_z=0.0, rotation_euler=None):
    objects, meshes = import_glb(path)
    low, high = bounds(objects)
    dims = high - low
    if target_height is not None:
        scale = target_height / dims.z
    elif target_longest is not None:
        scale = target_longest / max(dims.x, dims.y, dims.z)
    else:
        scale = 1.0

    root = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(root)
    roots = [o for o in objects if o.parent not in objects]
    for obj in roots:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world
    root.scale = (scale, scale, scale)
    bpy.context.view_layer.update()

    if rotation_euler is not None:
        root.rotation_euler = rotation_euler
    else:
        root.rotation_euler.z = rotation_z
    bpy.context.view_layer.update()

    low, high = bounds(objects)
    center_x = (low.x + high.x) / 2
    center_y = (low.y + high.y) / 2
    root.location.x += location[0] - center_x
    root.location.y += location[1] - center_y
    bpy.context.view_layer.update()
    low, high = bounds(objects)
    root.location.z += location[2] - low.z
    bpy.context.view_layer.update()
    low, high = bounds(objects)
    return {
        "name": name,
        "source": path.name,
        "dimensions_m": [round(v, 3) for v in (high - low)],
        "location": [round(v, 3) for v in root.location],
        "rotation_euler_deg": [round(math.degrees(v), 2) for v in root.rotation_euler],
    }


def main():
    base.reset_scene()
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "METERS"

    orchard = base.new_collection("01_ORCHARD")
    studio = base.new_collection("02_STUDIO")
    lights = base.new_collection("03_LIGHTS")
    cameras = base.new_collection("04_CAMERAS")

    grass = base.make_pbr_material("grass_ground", "CC0_Grass", value=1.02, saturation=1.08)
    soil = base.make_pbr_material("farm_soil", "CC0_Soil", value=1.03)
    road = base.make_pbr_material("farm_soil", "CC0_Road", value=1.18, saturation=0.94)
    concrete = base.make_simple_material("Helipad_Concrete", (0.52, 0.55, 0.53), 0.84)
    marking = base.make_simple_material("Helipad_Marking", (0.88, 0.90, 0.84), 0.72)
    track = base.make_simple_material("Wheel_Tracks", (0.09, 0.062, 0.041), 0.94)

    base.build_terrain(orchard, grass, soil)
    base.build_ribbon("service_road", 0.0, -14.0, 14.0, 2.2, road, orchard,
                      segments=56, cross_segments=4, offset=0.032)
    for i, x in enumerate((-0.60, 0.60)):
        base.build_ribbon(f"wheel_track_{i}", x, -14.0, 14.0, 0.22, track, orchard,
                          segments=56, cross_segments=1, offset=0.041)
    base.build_ribbon("pad_path", -16.0, base.PAD_Y, -1.1, 1.65, road, orchard,
                      along="x", segments=36, cross_segments=3, offset=0.034)

    pad_z = base.PAD_Z
    base.add_cylinder("helipad", (base.PAD_X, base.PAD_Y, pad_z + 0.04),
                      2.05, 0.12, concrete, orchard, vertices=80)
    base.build_annulus("helipad_ring", (base.PAD_X, base.PAD_Y), 1.74, 0.09,
                       pad_z + 0.108, marking, orchard)
    for dx, sy in ((-0.44, 1), (0.44, 1)):
        base.add_box("H_vertical", (base.PAD_X + dx, base.PAD_Y, pad_z + 0.112),
                     (0.15, 1.42, 0.016), marking, orchard)
    base.add_box("H_cross", (base.PAD_X, base.PAD_Y, pad_z + 0.113),
                 (1.0, 0.15, 0.016), marking, orchard)

    records = []
    tree_positions = [
        (-9.5, 1.0, "tree_medium_a", 4.0, 8),
        (-9.0, 8.0, "tree_medium_b", 3.5, 21),
        (-4.2, 5.0, "tree_large_a", 4.5, 42),
        (5.0, 1.2, "tree_large_a", 4.5, 73),
        (9.5, 7.5, "tree_medium_a", 4.0, 105),
        (5.0, 8.8, "tree_medium_b", 3.5, 142),
        (9.8, -4.0, "tree_large_a", 4.5, 180),
        (-4.6, -3.0, "tree_medium_a", 4.0, 220),
    ]
    for i, (x, y, tree_id, height, angle) in enumerate(tree_positions, 1):
        z = base.terrain_height(x, y)
        base.build_tree_basin(f"tree_basin_{i:02d}", x, y, 1.55, soil, orchard)
        rec = place_asset(
            TREE_DIR / f"{tree_id}.glb", f"orchard_tree_{i:02d}",
            (x, y, z + 0.02), target_height=height,
            rotation_z=math.radians(angle),
        )
        records.append(rec)

    rock_specs = [
        ("full_photoscanned_rock_01.glb", (-13.3, 10.0), 1.35, 24),
        ("moss_rock_07_rock_pack_vol.1.glb", (13.2, -9.0), 1.10, -18),
    ]
    for filename, (x, y), longest, angle in rock_specs:
        z = base.terrain_height(x, y)
        records.append(place_asset(
            DOWNLOADS / filename, "rock_" + Path(filename).stem[:24],
            (x, y, z), target_longest=longest, rotation_z=math.radians(angle)
        ))

    worker_x, worker_y = 2.5, -7.0
    worker_z = base.terrain_height(worker_x, worker_y)
    records.append(place_asset(
        DOWNLOADS / "construction_worker_in_orange_safety_vest.glb",
        "safety_worker", (worker_x, worker_y, worker_z),
        target_height=1.78, rotation_z=math.radians(-18),
    ))

    if "--m350" in sys.argv:
        records.append(place_asset(
            DOWNLOADS / "dji_m350_with_zenmuse_l2_lidar_scanner.glb",
            "dji_m350_display", (base.PAD_X, base.PAD_Y, pad_z + 0.11),
            target_longest=0.82, rotation_z=math.radians(20),
        ))
    else:
        # 移除程序化大平台，改用用户下载的 Mavic 3 + 1.8 m 平台套装。
        for obj in list(bpy.context.scene.objects):
            if obj.name in {"helipad", "helipad_ring", "H_vertical", "H_vertical.001", "H_cross"}:
                bpy.data.objects.remove(obj, do_unlink=True)
        mavic_objects, mavic_meshes = import_glb(
            DOWNLOADS / "dji_mavic_3_on_a_drone_landing_pad.glb"
        )
        excluded = {"Cube", "Object_2", "Object_4", "Object_5"}
        for obj in list(mavic_objects):
            if obj.name.split(".")[0] in excluded:
                bpy.data.objects.remove(obj, do_unlink=True)
                mavic_objects.remove(obj)
        mavic_meshes = [o for o in mavic_objects if o.type == "MESH"]
        pad_part = next(o for o in mavic_meshes if o.name.startswith("Object_6"))
        points = [pad_part.matrix_world @ Vector(c) for c in pad_part.bound_box]
        pad_width = max(p.x for p in points) - min(p.x for p in points)
        if not 50.0 <= pad_width <= 100.0:
            raise RuntimeError(f"Mavic 平台宽度异常：{pad_width}")
        scale = 1.8 / pad_width
        low, high = bounds(mavic_objects)
        root = bpy.data.objects.new("mavic3_landing_pad_1p8m", None)
        orchard.objects.link(root)
        for obj in [o for o in mavic_objects if o.parent not in mavic_objects]:
            world = obj.matrix_world.copy()
            obj.parent = root
            obj.matrix_world = world
        root.scale = (scale, scale, scale)
        bpy.context.view_layer.update()
        low, high = bounds(mavic_objects)
        root.location.x += base.PAD_X - (low.x + high.x) / 2
        root.location.y += base.PAD_Y - (low.y + high.y) / 2
        bpy.context.view_layer.update()
        low, high = bounds(mavic_objects)
        root.location.z += pad_z + 0.015 - low.z
        root.rotation_euler.z = math.radians(12)
        bpy.context.view_layer.update()
        low, high = bounds(mavic_objects)
        records.append({
            "name": "mavic3_landing_pad_1p8m",
            "source": "dji_mavic_3_on_a_drone_landing_pad.glb",
            "pad_width_m": 1.8,
            "dimensions_m": [round(v, 3) for v in (high - low)],
            "excluded_parts": sorted(excluded),
        })

    ground_stats = None
    if "--procedural-grass" in sys.argv:
        ground_stats = ground_enhancement.enhance_ground(tree_positions)
    else:
        ground_stats = apply_dry_ground.apply_dry_ground()

    if "--no-cutout-refine" not in sys.argv:
        cutout_stats = cutout_refinement.refine_scene(tree_positions)
        ground_stats = {"ground": ground_stats, "cutout": cutout_stats}

    base.setup_lighting_and_camera(studio, lights, cameras)
    camera = bpy.context.scene.camera
    camera.location = (29.0, -37.0, 31.0)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 43.0
    base.point_camera(camera, (0, 0, 0.8))

    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1800
    scene.render.resolution_y = 1300
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(OUT_PNG)
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 48
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0.0

    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_BLEND))
    OUT_MANIFEST.write_text(json.dumps({
        "scope": "用户下载资产的静态组合试验；非真实果园、非真实 DEM、非仿真结果。",
        "simulation_connected": False,
        "tree_count": len(tree_positions),
        "ground_enhancement": ground_stats,
        "assets": records,
        "credits": "各 GLB asset.extras 与 ASSET_CREDITS.md；主要作者 Jungle Jim、BrainIess、Kless Gyzen、restore50、johnnokomis。",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("IMPORTED_SCENE_BUILD_OK", len(records), OUT_BLEND, flush=True)
    for rec in records:
        print("PLACED", json.dumps(rec, ensure_ascii=False), flush=True)

    bpy.ops.render.render(write_still=True)
    print("SCENE_RENDER_OK", OUT_PNG, flush=True)

    if "--ground-detail" in sys.argv:
        camera = bpy.context.scene.camera
        camera.location = (7.5, -12.5, 3.0)
        camera.data.type = "PERSP"
        camera.data.lens = 43
        base.point_camera(camera, (-3.8, -1.0, 0.85))
        scene.render.resolution_x = 1600
        scene.render.resolution_y = 1050
        scene.render.filepath = str(SHOWCASE / "ground_detail.png")
        bpy.ops.render.render(write_still=True)
        print("GROUND_DETAIL_OK", SHOWCASE / "ground_detail.png", flush=True)


if __name__ == "__main__":
    main()
