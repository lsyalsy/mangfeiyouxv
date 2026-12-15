#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将候选树归一化到相同高度并渲染对比图，不修改正式展示场景。"""

from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent
TREE_ROOT = ROOT.parent / "assets" / "trees"
OUT = ROOT / "tree_candidates_kenney.png"
BLEND_OUT = ROOT / "tree_candidates.blend"


def reset():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for collection in (bpy.data.meshes, bpy.data.materials, bpy.data.images,
                       bpy.data.lights, bpy.data.cameras):
        for block in list(collection):
            if block.users == 0:
                collection.remove(block)


def bbox(objects):
    points = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        for corner in obj.bound_box:
            points.append(obj.matrix_world @ Vector(corner))
    if not points:
        raise RuntimeError("导入模型没有网格")
    return Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points))), \
           Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))


def import_tree(path: Path, x: float, target_height=3.6):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    bpy.context.view_layer.update()
    new_objects = [obj for obj in bpy.data.objects if obj not in before]
    low, high = bbox(new_objects)
    height = high.z - low.z
    factor = target_height / height

    empty = bpy.data.objects.new(path.stem, None)
    bpy.context.scene.collection.objects.link(empty)
    roots = [obj for obj in new_objects if obj.parent not in new_objects]
    for obj in roots:
        world = obj.matrix_world.copy()
        obj.parent = empty
        obj.matrix_world = world
    empty.location = (x, 0, 0)
    empty.scale = (factor, factor, factor)
    bpy.context.view_layer.update()
    low, _ = bbox([obj for obj in new_objects if obj.type == "MESH"])
    empty.location.z -= low.z
    bpy.context.view_layer.update()

    tris = 0
    for obj in new_objects:
        if obj.type == "MESH":
            mesh = obj.data
            mesh.calc_loop_triangles()
            tris += len(mesh.loop_triangles)
    return tris, factor


def label(text, x, y=-4.3):
    curve = bpy.data.curves.new("label_" + text, type="FONT")
    curve.body = text
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.size = 0.34
    curve.extrude = 0.002
    obj = bpy.data.objects.new("label_" + text, curve)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = (x, y, 0.025)
    obj.rotation_euler = (0, 0, 0)
    material = bpy.data.materials.new("label_dark")
    material.use_nodes = True
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.08, 0.10, 0.09, 1)
    obj.data.materials.append(material)


def main():
    reset()
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"

    ground_mat = bpy.data.materials.new("neutral_warm_ground")
    ground_mat.use_nodes = True
    bsdf = ground_mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.55, 0.58, 0.53, 1)
    bsdf.inputs["Roughness"].default_value = 0.9
    bpy.ops.mesh.primitive_plane_add(size=100)
    bpy.context.object.data.materials.append(ground_mat)

    world = scene.world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.70, 0.78, 0.86, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.55

    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.5
    sun_data.angle = 0.12
    sun = bpy.data.objects.new("sun", sun_data)
    scene.collection.objects.link(sun)
    sun.rotation_euler = (0.48, -0.30, -0.65)

    files = sorted((TREE_ROOT / "kenney").glob("*.glb"))
    spacing = 5.4
    start_x = -spacing * (len(files) - 1) / 2
    for i, path in enumerate(files):
        x = start_x + i * spacing
        tris, _ = import_tree(path, x)
        print("CANDIDATE", path.name, "triangles", tris, flush=True)
        label(f"{path.stem}\n{tris} tris", x)

    camera_data = bpy.data.cameras.new("camera")
    camera = bpy.data.objects.new("camera", camera_data)
    scene.collection.objects.link(camera)
    camera.location = (0, -25, 10.5)
    target = Vector((0, 0, 1.65))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 27.5
    scene.camera = camera

    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1700
    scene.render.resolution_y = 850
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(OUT)
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 32
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0.0

    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND_OUT))
    bpy.ops.render.render(write_still=True)
    print("COMPARE_RENDER_OK", OUT, flush=True)


if __name__ == "__main__":
    main()
