#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Low-resource visual assembly: original mountain + Sculta scale props."""
import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parent
MOUNTAIN = Path(r"D:\ExperimentTRAE\芒飞有序\3D资源\mountain_range_01.glb")
PROPS = OUT / "orchard_trial.glb"


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.render.resolution_x = 1000
    scene.render.resolution_y = 800
    scene.eevee.taa_render_samples = 12
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = False
    scene.view_settings.view_transform = "AgX"
    return scene


def import_glb(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    return [o for o in bpy.data.objects if o not in before]


def bounds(objects):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        for v in mesh.vertices:
            points.append(ev.matrix_world @ v.co)
        ev.to_mesh_clear()
    lo = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    hi = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return lo, hi


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mountain-only", action="store_true")
    parser.add_argument("--place-props", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    scene = reset()
    mountain_objects = import_glb(MOUNTAIN)
    roots = [o for o in mountain_objects if o.parent not in mountain_objects]
    print("MOUNTAIN_ROOTS", [(o.name, o.type) for o in roots], flush=True)
    for root in roots:
        root.scale = (1000, 1000, 1000)
    bpy.context.view_layer.update()
    lo, hi = bounds(mountain_objects)
    print("MOUNTAIN_BOUNDS", list(lo), list(hi), "SIZE", list(hi - lo), flush=True)
    for obj in mountain_objects:
        if obj.type == "MESH":
            print("MESH", obj.name, "world", obj.matrix_world.translation[:], "dim", obj.dimensions[:], flush=True)
            break

    world = bpy.data.worlds.new("Mountain_World") if scene.world is None else scene.world
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.55, 0.62, 0.68, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.55
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.0
    sun_data.angle = math.radians(12)
    sun = bpy.data.objects.new("sun", sun_data)
    scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(35), math.radians(-20), math.radians(-35))

    center = (lo + hi) * 0.5
    cam_data = bpy.data.cameras.new("top")
    cam = bpy.data.objects.new("top", cam_data)
    scene.collection.objects.link(cam)
    cam.location = (center.x, center.y, hi.z + 1600)
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 1180
    cam_data.clip_end = 10000
    point_at(cam, (center.x, center.y, 0))
    scene.camera = cam
    scene.render.filepath = str(OUT / "01_mountain_top.png")
    bpy.ops.render.render(write_still=True)

    iso_data = bpy.data.cameras.new("iso")
    iso = bpy.data.objects.new("iso", iso_data)
    scene.collection.objects.link(iso)
    iso.location = (center.x + 1050, center.y - 1350, hi.z + 1150)
    iso_data.type = "ORTHO"
    iso_data.ortho_scale = 1450
    iso_data.clip_end = 10000
    point_at(iso, (center.x, center.y, (lo.z + hi.z) * 0.45))
    scene.camera = iso
    scene.render.filepath = str(OUT / "02_mountain_iso.png")
    bpy.ops.render.render(write_still=True)

    if args.place_props:
        import runpy
        runpy.run_path(str(OUT / "place_props.py"), run_name="__main__")
    else:
        bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "mountain_coordinate_check.blend"))
    print("COORDINATE_CHECK_DONE", flush=True)


if __name__ == "__main__":
    main()
