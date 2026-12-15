#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""放大检查 grass.glb，并导出其贴图供地表材质复用。"""

from pathlib import Path
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[3] / "3D资源"
OUT = Path(__file__).resolve().parent


def main():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.import_scene.gltf(filepath=str(ROOT / "grass.glb"))
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    bpy.context.view_layer.update()
    points = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    center = (low + high) / 2
    print("GRASS_BOUNDS", list(low), list(high), flush=True)

    # 导出内嵌贴图，便于检查是否可用作草皮/草叶卡片。
    for image in bpy.data.images:
        if image.source == "FILE" and image.packed_file:
            target = OUT / f"grass_asset_{Path(image.name).stem}.png"
            try:
                image.file_format = "PNG"
                image.save_render(str(target))
                print("IMAGE_EXPORT", target.name, image.size[0], image.size[1], flush=True)
            except Exception as exc:
                print("IMAGE_EXPORT_FAIL", image.name, exc, flush=True)

    camera_data = bpy.data.cameras.new("grass_cam")
    camera = bpy.data.objects.new("grass_cam", camera_data)
    bpy.context.scene.collection.objects.link(camera)
    camera.location = (center.x + 3.0, center.y - 5.0, center.z + 2.4)
    camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = max(high.x - low.x, high.y - low.y) * 1.25
    bpy.context.scene.camera = camera

    world = bpy.context.scene.world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.7, 0.79, 0.88, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.6
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.5
    sun = bpy.data.objects.new("sun", sun_data)
    bpy.context.scene.collection.objects.link(sun)
    sun.rotation_euler = (0.45, -0.3, -0.6)

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / "grass_asset_closeup.png")
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 48
    bpy.ops.render.render(write_still=True)
    print("GRASS_CLOSEUP_OK", flush=True)


if __name__ == "__main__":
    main()
