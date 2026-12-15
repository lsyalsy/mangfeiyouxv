#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""渲染已标准化的单体资产总览，不改变资产文件。"""

from pathlib import Path
import json
import math
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent.parent / "assets" / "library"
OUT = Path(__file__).resolve().parent / "asset_library_overview.png"


def reset():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)


def import_asset(relative_glb: Path, location):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(relative_glb))
    objects = [o for o in bpy.data.objects if o not in before]
    roots = [o for o in objects if o.parent not in objects]
    for obj in roots:
        obj.location += Vector(location)
    return objects


def add_text(text, location, size=0.25):
    curve = bpy.data.curves.new("label", "FONT")
    curve.body = text
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.size = size
    obj = bpy.data.objects.new("label_" + text.replace("\n", "_"), curve)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    obj.rotation_euler = (math.radians(90), 0, 0)
    mat = bpy.data.materials.new("label_mat")
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.055, 0.07, 0.06, 1)
    curve.materials.append(mat)


def main():
    reset()
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"

    ground_mat = bpy.data.materials.new("neutral studio ground")
    ground_mat.use_nodes = True
    bsdf = ground_mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.43, 0.47, 0.42, 1)
    bsdf.inputs["Roughness"].default_value = 0.88
    bpy.ops.mesh.primitive_plane_add(size=80)
    bpy.context.object.data.materials.append(ground_mat)

    world = scene.world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (0.67, 0.76, 0.85, 1)
    bg.inputs["Strength"].default_value = 0.45

    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.6
    sun_data.angle = math.radians(9)
    sun = bpy.data.objects.new("sun", sun_data)
    scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(28), math.radians(-25), math.radians(-35))

    area_data = bpy.data.lights.new("softbox", "AREA")
    area_data.energy = 1000
    area_data.shape = "DISK"
    area_data.size = 12
    area = bpy.data.objects.new("softbox", area_data)
    scene.collection.objects.link(area)
    area.location = (-8, -10, 14)

    jobs = [
        ("trees/tree_broadleaf_large_a.glb", (-8.0, 2.0, 0), "Broadleaf A\n6.0 m / 5.2k"),
        ("trees/tree_broadleaf_medium_a.glb", (-1.5, 2.0, 0), "Broadleaf B\n4.2 m / 5.3k"),
        ("trees/tree_broadleaf_medium_b.glb", (4.3, 2.0, 0), "Broadleaf C\n3.6 m / 5.3k"),
        ("rocks/rock_weathered_07.glb", (-8.0, -4.8, 0), "Rock 07\n0.8 m"),
        ("rocks/rock_weathered_09.glb", (-4.8, -4.8, 0), "Rock 09\n1.1 m"),
        ("rocks/boulder_namaqualand_03.glb", (-1.2, -4.8, 0), "Boulder\n1.6 m / 65k"),
        ("people/person_farmer_40s.glb", (3.3, -4.6, 0), "Farmer\n1.74 m"),
        ("people/person_overalls.glb", (5.0, -4.6, 0), "Worker\n1.78 m"),
        ("drones/drone_mavic3_size.glb", (8.0, -4.5, 1.35), "Quadcopter\n0.51 m wingspan"),
    ]
    for rel, loc, label in jobs:
        objects = import_asset(ROOT / rel, loc)
        print("IMPORTED", rel, len(objects), flush=True)
        if not rel.startswith("drones/"):
            add_text(label, (loc[0], loc[1] - 1.25, 0.03), 0.22)

    camera_data = bpy.data.cameras.new("overview_camera")
    camera = bpy.data.objects.new("overview_camera", camera_data)
    scene.collection.objects.link(camera)
    camera.location = (13.5, -25.5, 13.0)
    target = Vector((-1.5, -0.8, 2.1))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 18.5
    camera_data.lens = 50
    scene.camera = camera

    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1800
    scene.render.resolution_y = 1100
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(OUT)
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 48
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0.0
    bpy.ops.render.render(write_still=True)
    print("OVERVIEW_OK", OUT, flush=True)


if __name__ == "__main__":
    main()
