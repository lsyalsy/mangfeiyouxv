#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""预览用户新增的草地/土壤资产，不修改原始下载文件。"""

from pathlib import Path
import math
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[3] / "3D资源"
OUT = Path(__file__).resolve().parent / "new_ground_assets_preview.png"


def reset():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)


def import_asset(name, location):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(ROOT / name))
    objects = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in objects if o.type == "MESH"]
    bpy.context.view_layer.update()
    points = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    dims = high - low
    root = bpy.data.objects.new(Path(name).stem + "_root", None)
    bpy.context.scene.collection.objects.link(root)
    for obj in [o for o in objects if o.parent not in objects]:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world
    scale = 4.0 / max(dims.x, dims.y) if "soil" in name else 1.0 / max(dims.x, dims.y)
    root.scale = (scale, scale, scale)
    bpy.context.view_layer.update()
    points = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    root.location = (location[0] - (min(p.x for p in points) + max(p.x for p in points)) / 2,
                     location[1] - (min(p.y for p in points) + max(p.y for p in points)) / 2,
                     location[2] - low.z)
    bpy.context.view_layer.update()
    points = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    print("ASSET", name, "source_dims", list(dims), "scale", scale,
          "placed_dims", list(high - low), flush=True)


def main():
    reset()
    ground_mat = bpy.data.materials.new("studio_floor")
    ground_mat.use_nodes = True
    bsdf = ground_mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.36, 0.39, 0.34, 1)
    bsdf.inputs["Roughness"].default_value = 0.9
    bpy.ops.mesh.primitive_plane_add(size=40)
    bpy.context.object.data.materials.append(ground_mat)

    import_asset("rough_dry_short_grass_soil.glb", (-2.8, 0, 0))
    import_asset("grass.glb", (3.0, 0, 0))

    world = bpy.context.scene.world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.7, 0.79, 0.88, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.5
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.5
    sun_data.angle = math.radians(8)
    sun = bpy.data.objects.new("sun", sun_data)
    bpy.context.scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(28), math.radians(-24), math.radians(-35))

    camera_data = bpy.data.cameras.new("camera")
    camera = bpy.data.objects.new("camera", camera_data)
    bpy.context.scene.collection.objects.link(camera)
    camera.location = (7.5, -12.5, 7.0)
    target = Vector((0, 0, 0.35))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 9.0
    bpy.context.scene.camera = camera

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1500
    scene.render.resolution_y = 1000
    scene.render.filepath = str(OUT)
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 48
    scene.view_settings.view_transform = "AgX"
    bpy.ops.render.render(write_still=True)
    print("PREVIEW_OK", OUT, flush=True)


if __name__ == "__main__":
    main()
