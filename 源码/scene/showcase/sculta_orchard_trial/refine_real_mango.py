#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scale Sculta props and replace proxy trees with real mango meshes.

The previous scene remains untouched. Output is a separate BLEND.
"""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parent
SOURCE_BLEND = OUT / "mountain_orchard_scale.blend"
TARGET_BLEND = OUT / "mountain_orchard_real_mango.blend"
MANGO_BLEND = Path(r"D:\ExperimentTRAE\芒飞有序\3D资源\Blend\芒果树\mango\jagobo\tropical_mango_trees.blend")
MANGO_VARIANTS = {
    1: ["structure.002_1", "foliage.002_2", "fruit.002_3",
        "Object_4", "Object_6", "Object_8"],
    2: ["structure.003_4", "foliage.003_5", "fruit.003_6",
        "Object_10", "Object_12", "Object_13", "Object_14", "Object_16"],
}


def mesh_bounds(objects):
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        points.extend(evaluated.matrix_world @ vertex.co for vertex in mesh.vertices)
        evaluated.to_mesh_clear()
    if not points:
        raise RuntimeError("没有可计算包围盒的网格")
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return low, high


def hierarchy_roots(objects):
    ids = set(objects)
    return [obj for obj in objects if obj.parent not in ids]


def append_mango_variant(variant):
    with bpy.data.libraries.load(str(MANGO_BLEND), link=False) as (data_from, data_to):
        missing = [name for name in MANGO_VARIANTS[variant] if name not in data_from.objects]
        if missing:
            raise RuntimeError(f"芒果BLEND缺少对象: {missing}")
        data_to.objects = MANGO_VARIANTS[variant]
    objects = list(data_to.objects)
    for obj in objects:
        if obj.name not in bpy.context.scene.collection.objects:
            bpy.context.scene.collection.objects.link(obj)
    roots = [obj for obj in objects if obj.parent not in objects]
    if len(roots) != 3:
        raise RuntimeError(f"变体{variant}应有3个结构/叶/果根节点，实际: {[o.name for o in roots]}")
    root = bpy.data.objects.new(f"real_mango_{variant:02d}_root", None)
    bpy.context.scene.collection.objects.link(root)
    bpy.context.view_layer.update()
    for old_root in roots:
        matrix = old_root.matrix_world.copy()
        old_root.parent = root
        old_root.matrix_world = matrix
    return root, objects


def ground_height(x, y):
    hit, location, normal, index, obj, matrix = bpy.context.scene.ray_cast(
        bpy.context.evaluated_depsgraph_get(),
        Vector((x, y, 500)), Vector((0, 0, -1)), distance=700)
    if not hit:
        raise RuntimeError(f"未命中地面 {x}, {y}")
    return location.z


def set_hierarchy_bottom(root, x, y, bottom_z):
    low, high = mesh_bounds(root.children_recursive)
    root.location.x += x - (low.x + high.x) * 0.5
    root.location.y += y - (low.y + high.y) * 0.5
    root.location.z += bottom_z - low.z
    bpy.context.view_layer.update()


def find_mesh(name):
    obj = bpy.data.objects.get(name)
    if not obj or obj.type != "MESH":
        raise RuntimeError(f"缺少网格 {name}")
    return obj


def scale_mesh_about_bounds_center(obj, factor):
    low, high = mesh_bounds([obj])
    center = (low + high) * 0.5
    # Apply scale to the mesh data around its world-space center, preserving placement.
    matrix = obj.matrix_world.copy()
    inv = matrix.inverted()
    local_center = inv @ center
    transform = __import__("mathutils").Matrix.Translation(local_center) @ \
        __import__("mathutils").Matrix.Scale(factor, 4) @ \
        __import__("mathutils").Matrix.Translation(-local_center)
    obj.data.transform(transform)
    obj.data.update()
    bpy.context.view_layer.update()
    return mesh_bounds([obj])


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE_BLEND))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 16

    # Preserve placement from the existing manifest, not from empty node origins.
    manifest = json.loads((OUT / "placement_manifest.json").read_text(encoding="utf-8"))
    old_trees = {}
    for index in range(1, 6):
        name = f"tree_{index:02d}"
        obj = find_mesh(name)
        low, high = mesh_bounds([obj])
        old_trees[name] = {
            "height": high.z - low.z,
            "xy": [(low.x + high.x) / 2, (low.y + high.y) / 2],
        }

    # Remove only the five proxy tree meshes and their now-empty parent group.
    for name in old_trees:
        obj = find_mesh(name)
        bpy.data.objects.remove(obj, do_unlink=True)
    trees_group = bpy.data.objects.get("trees")
    if trees_group and not trees_group.children:
        bpy.data.objects.remove(trees_group, do_unlink=True)

    # Pad: scale actual mesh around its own center; keep bottom on the same surface.
    pad = find_mesh("pad")
    old_pad_low, old_pad_high = mesh_bounds([pad])
    pad_center = (old_pad_low + old_pad_high) * 0.5
    pad_bottom = old_pad_low.z
    pad_xy = Vector((pad_center.x, pad_center.y, 0))
    scale_mesh_about_bounds_center(pad, 1.0 / 3.0)
    new_pad_low, new_pad_high = mesh_bounds([pad])
    pad.location.z += pad_bottom - new_pad_low.z
    bpy.context.view_layer.update()

    # Drone is a child of an empty; scale the actual mesh around its world center.
    drone_meshes = [obj for obj in bpy.data.objects if obj.type == "MESH"
                    and (obj.name == "drone.001" or obj.name.startswith("drone.001."))]
    if len(drone_meshes) != 1:
        raise RuntimeError(f"无人机网格匹配异常: {[o.name for o in drone_meshes]}")
    drone = drone_meshes[0]
    old_drone_low, old_drone_high = mesh_bounds([drone])
    scale_mesh_about_bounds_center(drone, 1.0 / 3.0)
    new_drone_low, new_drone_high = mesh_bounds([drone])
    # Keep its previous bottom relative to the old pad top, scaled around pad center XY.
    target_drone_bottom = new_pad_high.z + 0.001
    drone.location.z += target_drone_bottom - new_drone_low.z
    bpy.context.view_layer.update()

    # Append two variants from the user-specified BLEND once; linked copies share meshes.
    templates = {}
    for variant in (1, 2):
        root, objects = append_mango_variant(variant)
        low, high = mesh_bounds(objects)
        height = high.z - low.z
        target_height = old_trees[f"tree_{variant:02d}"]["height"] / 5.0
        factor = target_height / height
        root.scale = (factor, factor, factor)
        bpy.context.view_layer.update()
        low, high = mesh_bounds(objects)
        center = (low + high) * 0.5
        root.location.x -= center.x
        root.location.y -= center.y
        bpy.context.view_layer.update()
        low, high = mesh_bounds(objects)
        root.location.z -= low.z
        root["source_file"] = MANGO_BLEND.name
        root["source_author"] = "Jagobo"
        root["source_license"] = "CC-BY-4.0"
        root["modification"] = "仅追加变体1/2并等比缩小；场景内关联复制；原BLEND未修改"
        bpy.context.view_layer.update()
        templates[variant] = root

    def clone(root, name):
        copies = {}
        objects = [root, *root.children_recursive]
        for old in objects:
            new = old.copy()
            if old.type == "MESH":
                new.data = old.data
            scene.collection.objects.link(new)
            copies[old] = new
        for old, new in copies.items():
            if old.parent:
                new.parent = copies.get(old.parent, old.parent)
            new.matrix_basis = old.matrix_basis.copy()
        copies[root].name = name
        return copies[root]

    new_records = {}
    for index in range(1, 6):
        name = f"tree_{index:02d}"
        variant = 1 if index % 2 else 2
        source = templates[variant]
        root = source if index == variant else clone(source, name)
        if root != source:
            root.name = name
        x, old_y = old_trees[name]["xy"]
        y = old_y
        root.rotation_euler.z = math.radians((index * 53) % 360)
        bpy.context.view_layer.update()
        low, high = mesh_bounds(root.children_recursive)
        current_height = high.z - low.z
        desired_height = old_trees[name]["height"] / 5.0
        root.scale = tuple(value * desired_height / current_height for value in root.scale)
        bpy.context.view_layer.update()
        z = manifest["trees"][name][2] - 0.025
        set_hierarchy_bottom(root, x, y, z)
        low, high = mesh_bounds(root.children_recursive)
        root.name = name
        root["display_height_m"] = high.z - low.z
        new_records[name] = {"xy": [x, y], "ground_z": z,
                             "height": high.z - low.z}

    # Remove unused template roots? They are the actual tree_01/tree_02 at their final positions.
    # Camera framing based on actual pad and tree bounds.
    pad_low, pad_high = mesh_bounds([pad])
    pad_center = (pad_low + pad_high) * 0.5
    target = Vector((pad_center.x - 4.0, pad_center.y - 1.5, pad_center.z + 0.30))
    close_data = bpy.data.cameras.new("real_mango_macro_camera")
    close = bpy.data.objects.new("real_mango_macro_camera", close_data)
    scene.collection.objects.link(close)
    close.location = target + Vector((19.0, -25.0, 17.0))
    close_data.type = "PERSP"
    close_data.lens = 50
    close_data.clip_start = 0.02
    close_data.clip_end = 6000
    point_at(close, target)

    pad_target = Vector((pad_center.x, pad_center.y, pad_high.z + 0.08))
    pad_data = bpy.data.cameras.new("mini_pad_drone_camera")
    pad_cam = bpy.data.objects.new("mini_pad_drone_camera", pad_data)
    scene.collection.objects.link(pad_cam)
    pad_cam.location = pad_target + Vector((2.4, -3.0, 2.2))
    pad_data.type = "PERSP"
    pad_data.lens = 60
    pad_data.clip_start = 0.01
    pad_data.clip_end = 6000
    point_at(pad_cam, pad_target)

    scene.camera = close
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / "07_real_mango_overview.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = pad_cam
    scene.render.resolution_x = 1000
    scene.render.resolution_y = 750
    scene.render.filepath = str(OUT / "08_mini_pad_drone.png")
    bpy.ops.render.render(write_still=True)

    specimen = bpy.data.objects.get("tree_03")
    if specimen:
        low, high = mesh_bounds(specimen.children_recursive)
        specimen_center = (low + high) * 0.5
        macro_target = Vector((specimen_center.x, specimen_center.y,
                               low.z + (high.z - low.z) * 0.55))
        macro_data = bpy.data.cameras.new("single_mango_detail_camera")
        macro = bpy.data.objects.new("single_mango_detail_camera", macro_data)
        scene.collection.objects.link(macro)
        macro.location = macro_target + Vector((2.0, -2.8, 1.8))
        macro_data.type = "PERSP"
        macro_data.lens = 65
        macro_data.clip_start = 0.01
        macro_data.clip_end = 6000
        point_at(macro, macro_target)
        scene.camera = macro
        scene.render.resolution_x = 900
        scene.render.resolution_y = 900
        scene.render.filepath = str(OUT / "09_single_mango_detail.png")
        bpy.ops.render.render(write_still=True)

    scene.camera = close
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.region_3d.view_perspective = "CAMERA"
                space.shading.type = "MATERIAL"
                space.clip_end = 6000
                space.clip_start = 0.02
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET_BLEND))

    result = {
        "source_scene": SOURCE_BLEND.name,
        "target_scene": TARGET_BLEND.name,
        "scale": {"pad_and_drone": 1 / 3, "trees": 1 / 5},
        "old_trees": old_trees,
        "new_trees": new_records,
        "pad_bounds": [list(pad_low), list(pad_high)],
        "real_mango_source": "Jagobo Tropical Mango Trees, CC-BY-4.0",
        "note": "树高按上一版各树高度的1/5；小尺寸仅为用户指定比例试验，不代表真实幼树或成年芒果树高度",
    }
    (OUT / "real_mango_refinement.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REAL_MANGO_DONE", json.dumps({k: v["height"] for k, v in new_records.items()}), flush=True)


if __name__ == "__main__":
    main()
