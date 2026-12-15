#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""渲染用户提供并已确认来源的芒果树。"""

from pathlib import Path
import math
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent.parent / "assets" / "library" / "trees"
OUT = Path(__file__).resolve().parent / "mango_tree_preview.png"


def main():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)

    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(ROOT / "tree_mango_stealth86.glb"))
    objects = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in objects if o.type == "MESH"]
    print("MANGO_OBJECTS", [(o.name, o.type) for o in objects], flush=True)
    for obj in meshes:
        print("MANGO_MESH", obj.name, "materials", [s.material.name if s.material else None for s in obj.material_slots], flush=True)

    ground_mat = bpy.data.materials.new("mango_preview_ground")
    ground_mat.use_nodes = True
    bsdf = ground_mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.48, 0.52, 0.45, 1)
    bsdf.inputs["Roughness"].default_value = 0.88
    bpy.ops.mesh.primitive_plane_add(size=40)
    bpy.context.object.data.materials.append(ground_mat)

    world = bpy.context.scene.world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.70, 0.79, 0.88, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.5

    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.5
    sun_data.angle = math.radians(8)
    sun = bpy.data.objects.new("sun", sun_data)
    bpy.context.scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(28), math.radians(-24), math.radians(-35))

    camera_data = bpy.data.cameras.new("mango_camera")
    camera = bpy.data.objects.new("mango_camera", camera_data)
    bpy.context.scene.collection.objects.link(camera)
    camera.location = (7.2, -11.5, 6.0)
    target = Vector((0, 0, 1.9))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 5.8
    bpy.context.scene.camera = camera

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 1300
    scene.render.filepath = str(OUT)
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 48
    scene.view_settings.view_transform = "AgX"
    bpy.ops.render.render(write_still=True)
    print("MANGO_PREVIEW_OK", OUT, flush=True)


if __name__ == "__main__":
    main()
