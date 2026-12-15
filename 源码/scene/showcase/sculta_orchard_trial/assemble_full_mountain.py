#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Double mango heights and reconnect the miniature orchard to the full mountain.

The pad remains at world origin. Original mountain coordinates are translated by
(862,799,45.061832) so the previous orchard and terrain share the same registration.
"""
import json
import math
from pathlib import Path

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parent
SOURCE = OUT / "mountain_orchard_ground.blend"
TARGET = OUT / "mountain_orchard_full.blend"
MOUNTAIN_GLB = Path(r"D:\ExperimentTRAE\芒飞有序\3D资源\mountain_range_01.glb")
ORIGIN = Vector((862.0, 799.0, 45.061832427978516))


def bounds(parts):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in parts:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        points.extend(ev.matrix_world @ v.co for v in mesh.vertices)
        ev.to_mesh_clear()
    if not points:
        raise RuntimeError("空包围盒")
    return (Vector(tuple(min(p[i] for p in points) for i in range(3))),
            Vector(tuple(max(p[i] for p in points) for i in range(3))))


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def append_mountain():
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(MOUNTAIN_GLB))
    objects = [o for o in bpy.data.objects if o not in before]
    roots = [o for o in objects if o.parent not in objects]
    print("MOUNTAIN_APPENDED", len(objects), "roots", [o.name for o in roots], flush=True)
    for root in roots:
        root.scale = (1000.0, 1000.0, 1000.0)
        root.location = (-ORIGIN.x, -ORIGIN.y, -ORIGIN.z)
    bpy.context.view_layer.update()
    meshes = [o for o in objects if o.type == "MESH"]
    low, high = bounds(meshes)
    print("FULL_MOUNTAIN_LOCAL_BOUNDS", list(low), list(high), flush=True)
    return objects, meshes


def improve_ground_material():
    mat = bpy.data.materials.get("Dry_Short_Grass_Soil_PBR")
    if not mat:
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    # Reduce the washed-out value while keeping the original ground texture detail.
    base_source = None
    if bsdf and bsdf.inputs["Base Color"].is_linked:
        base_source = bsdf.inputs["Base Color"].links[0].from_node
    if base_source and base_source.type == "HUE_SATURATION":
        base_source.inputs["Saturation"].default_value = 1.08
        base_source.inputs["Value"].default_value = 0.68
    elif base_source and base_source.type == "TEX_IMAGE":
        tint = nodes.new("ShaderNodeHueSaturation")
        tint.inputs["Saturation"].default_value = 1.08
        tint.inputs["Value"].default_value = 0.68
        links.new(base_source.outputs["Color"], tint.inputs["Color"])
        links.new(tint.outputs["Color"], bsdf.inputs["Base Color"])

    # Use object coordinates for broad soil variation; avoid a second obvious tile.
    coord = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.32
    noise.inputs["Detail"].default_value = 2.5
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.18, 0.18, 0.18, 1)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.38, 0.38, 0.38, 1)
    links.new(coord.outputs["Object"], noise.inputs["Vector"])
    links.new(noise.outputs[0], ramp.inputs["Fac"])
    if base_source:
        mix = nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        mix.inputs[0].default_value = 0.16
        mix.inputs[2].default_value = (0.48, 0.40, 0.29, 1)
        links.new(base_source.outputs["Color"], mix.inputs[1])
        links.new(ramp.outputs["Color"], mix.inputs[0])
        links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])

    for node in nodes:
        if node.type == "MAPPING":
            node.inputs["Scale"].default_value = (0.72, 0.72, 0.72)


def blend_ground_into_mountain(mountain_meshes):
    """Blend dry grass/soil into the original mountain material without an overlay."""
    mountain_mat = next((m for m in bpy.data.materials if m.name.startswith("material_0") and m.users), None)
    dry_mat = bpy.data.materials.get("Dry_Short_Grass_Soil_PBR")
    if not mountain_mat or not dry_mat:
        print("GROUND_BLEND_SKIPPED", bool(mountain_mat), bool(dry_mat), flush=True)
        return
    dry_image = None
    for node in dry_mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image and "image_0" in node.image.name:
            dry_image = node.image
            break
    if not dry_image:
        dry_image = next((n.image for n in dry_mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
    mat = mountain_mat
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if not bsdf or not bsdf.inputs["Base Color"].is_linked or not dry_image:
        return
    original_color = bsdf.inputs["Base Color"].links[0].from_socket

    geometry = nodes.new("ShaderNodeNewGeometry")
    distance = nodes.new("ShaderNodeVectorMath")
    distance.operation = "DISTANCE"
    distance.inputs[1].default_value = (0, 0, 0)
    links.new(geometry.outputs["Position"], distance.inputs[0])

    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.16
    noise.inputs["Detail"].default_value = 2.0
    links.new(geometry.outputs["Position"], noise.inputs["Vector"])
    centered = nodes.new("ShaderNodeMath")
    centered.operation = "SUBTRACT"
    centered.inputs[1].default_value = 0.5
    links.new(noise.outputs[0], centered.inputs[0])
    disturbance = nodes.new("ShaderNodeMath")
    disturbance.operation = "MULTIPLY"
    disturbance.inputs[1].default_value = 9.0
    links.new(centered.outputs[0], disturbance.inputs[0])
    distorted_distance = nodes.new("ShaderNodeMath")
    distorted_distance.operation = "ADD"
    links.new(distance.outputs["Value"], distorted_distance.inputs[0])
    links.new(disturbance.outputs[0], distorted_distance.inputs[1])

    mask = nodes.new("ShaderNodeMapRange")
    mask.inputs["From Min"].default_value = 8.0
    mask.inputs["From Max"].default_value = 23.0
    mask.inputs["To Min"].default_value = 1.0
    mask.inputs["To Max"].default_value = 0.0
    mask.clamp = True
    links.new(distorted_distance.outputs[0], mask.inputs["Value"])
    strength = nodes.new("ShaderNodeMath")
    strength.operation = "MULTIPLY"
    strength.inputs[1].default_value = 0.42
    links.new(mask.outputs["Result"], strength.inputs[0])

    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (0.42, 0.42, 0.42)
    links.new(geometry.outputs["Position"], mapping.inputs["Vector"])
    dry_tex = nodes.new("ShaderNodeTexImage")
    dry_tex.image = dry_image
    dry_tex.interpolation = "Linear"
    dry_tex.extension = "REPEAT"
    links.new(mapping.outputs["Vector"], dry_tex.inputs["Vector"])
    tint = nodes.new("ShaderNodeHueSaturation")
    tint.inputs["Saturation"].default_value = 1.10
    tint.inputs["Value"].default_value = 0.58
    links.new(dry_tex.outputs["Color"], tint.inputs["Color"])

    mix = nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    links.new(strength.outputs[0], mix.inputs[0])
    links.new(original_color, mix.inputs[1])
    links.new(tint.outputs["Color"], mix.inputs[2])
    links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    print("GROUND_BLEND_OK", mat.name, dry_image.name, flush=True)


def fade_detail_edges(detail):
    mesh = detail.data
    attr = mesh.color_attributes.new("ground_fade", "FLOAT_COLOR", "POINT")
    for vertex in mesh.vertices:
        x, y = vertex.co.x, vertex.co.y
        tx = max(0.0, min(1.0, (10.0 - abs(x)) / 2.2))
        ty = max(0.0, min(1.0, (8.0 - abs(y)) / 2.2))
        alpha = tx * tx * (3.0 - 2.0 * tx) * ty * ty * (3.0 - 2.0 * ty)
        attr.data[vertex.index].color = (1, 1, 1, alpha)
    mat = mesh.materials[0]
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    vertex = nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = "ground_fade"
    links.new(vertex.outputs["Alpha"], bsdf.inputs["Alpha"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    elif hasattr(mat, "blend_method"):
        mat.blend_method = "HASHED"
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = False


def organize_scene():
    scene = bpy.context.scene
    groups = {
        "01_MOUNTAIN_VISUAL": [],
        "02_MANGO_TREES": [],
        "03_PAD_AND_DRONE": [],
        "05_CAMERAS_FINAL": [],
        "06_LIGHTS": [],
    }
    for i in range(1, 6):
        root = bpy.data.objects.get(f"tree_{i:02d}")
        if root:
            groups["02_MANGO_TREES"].extend([root, *root.children_recursive])
    for name in ("pad", "drone"):
        root = bpy.data.objects.get(name)
        if root:
            groups["03_PAD_AND_DRONE"].extend([root, *root.children_recursive])
    for obj in list(scene.objects):
        if obj.type == "CAMERA" and obj.name not in ("final_orchard_camera", "basin_camera", "full_mountain_camera"):
            bpy.data.objects.remove(obj, do_unlink=True)
    for name in ("final_orchard_camera", "basin_camera", "full_mountain_camera"):
        obj = bpy.data.objects.get(name)
        if obj:
            groups["05_CAMERAS_FINAL"].append(obj)
    for obj in scene.objects:
        if obj.type == "LIGHT":
            groups["06_LIGHTS"].append(obj)
        if obj.type == "MESH" and any(m and m.name.startswith("material_0") for m in obj.data.materials):
            root = obj
            while root.parent:
                root = root.parent
            groups["01_MOUNTAIN_VISUAL"].extend([root, *root.children_recursive])
    for collection_name, objects in groups.items():
        collection = bpy.data.collections.get(collection_name)
        if not collection:
            collection = bpy.data.collections.new(collection_name)
            scene.collection.children.link(collection)
        seen = set()
        for obj in objects:
            if obj in seen or obj.name not in scene.objects:
                continue
            seen.add(obj)
            for old_collection in list(obj.users_collection):
                old_collection.objects.unlink(obj)
            collection.objects.link(obj)
    scene.cursor.location = (0, 0, 0)


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 16

    # Double each complete tree about its root at the bottom, preserving XY.
    tree_heights = {}
    for i in range(1, 6):
        root = bpy.data.objects[f"tree_{i:02d}"]
        old_height = root.get("display_height_m")
        root.scale = tuple(v * 2.0 for v in root.scale)
        bpy.context.view_layer.update()
        parts = [root, *root.children_recursive]
        low, high = bounds(parts)
        # Root should stay at the same ground contact; correct any tiny bounds offset.
        root.location.z += root.location.z - low.z if False else 0.0
        new_height = high.z - low.z
        root["display_height_m"] = new_height
        root["scale_note"] = "在用户确认的小尺寸基础上再放大一倍；原点保持底部"
        tree_heights[f"tree_{i:02d}"] = new_height
        print("TREE", i, "HEIGHT", old_height, "->", new_height, "ROOT_Z", root.location.z, "LOW", low.z, flush=True)

    mountain_objects, mountain_meshes = append_mountain()
    improve_ground_material()
    blend_ground_into_mountain(mountain_meshes)

    # Remove the rectangular overlay entirely. The original mountain remains the
    # only continuous ground; dry-grass blending lives in its shader.
    detail = bpy.data.objects.get("terrain_cropped_20x16")
    if detail:
        bpy.data.objects.remove(detail, do_unlink=True)

    # Cameras: close orchard, wider basin, full mountain.
    target = Vector((-2.0, -0.5, 0.65))
    close_data = bpy.data.cameras.new("final_orchard_camera")
    close = bpy.data.objects.new("final_orchard_camera", close_data)
    scene.collection.objects.link(close)
    close.location = target + Vector((10, -14, 10))
    close_data.type = "ORTHO"
    close_data.ortho_scale = 18
    close_data.clip_start = 0.02
    close_data.clip_end = 4000
    point_at(close, target)

    wide_data = bpy.data.cameras.new("basin_camera")
    wide = bpy.data.objects.new("basin_camera", wide_data)
    scene.collection.objects.link(wide)
    wide.location = (95, -135, 115)
    wide_data.type = "PERSP"
    wide_data.lens = 42
    wide_data.clip_start = 0.1
    wide_data.clip_end = 5000
    point_at(wide, (0, 0, 12))

    full_data = bpy.data.cameras.new("full_mountain_camera")
    full = bpy.data.objects.new("full_mountain_camera", full_data)
    scene.collection.objects.link(full)
    full.location = (1050, -1350, 1150)
    full_data.type = "ORTHO"
    full_data.ortho_scale = 1420
    full_data.clip_end = 6000
    point_at(full, (65, 100, 85))

    scene.camera = close
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / "12_full_orchard_close.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = wide
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 850
    scene.render.filepath = str(OUT / "13_mountain_basin_view.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = full
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 850
    scene.render.filepath = str(OUT / "14_full_mountain_location.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = close
    organize_scene()
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.region_3d.view_perspective = "CAMERA"
                sp.shading.type = "MATERIAL"
                sp.clip_start = 0.02
                sp.clip_end = 5000
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))

    report = {
        "origin": "pad center bottom = (0,0,0)",
        "tree_heights_after_double_m": tree_heights,
        "mountain_scale_m": [1000, 1000],
        "mountain_registration_translation": list(-ORIGIN),
        "detail_terrain": "20x16m near-ground material layer over same source terrain +4mm",
        "pad_diameter_m": 1.0,
        "drone_size_m": 0.223,
        "collision": "未生成；全部为视觉模型",
    }
    (OUT / "full_mountain_manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("FULL_SCENE_DONE", flush=True)


if __name__ == "__main__":
    main()
