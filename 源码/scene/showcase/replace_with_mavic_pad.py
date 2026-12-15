#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用用户下载的 Mavic 3 + landing pad 替换演示场景中的大圆形平台。"""

from pathlib import Path
import json
import math
import bpy
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
SCENE_DIR = SHOWCASE.parent
SOURCE = SHOWCASE.parents[2] / "3D资源" / "dji_mavic_3_on_a_drone_landing_pad.glb"
BLEND = SHOWCASE / "imported_orchard_scene.blend"
MANIFEST = SHOWCASE / "imported_orchard_manifest.json"
PAD_X, PAD_Y, PAD_Z = -10.0, -9.0, None


def bounds(objects):
    bpy.context.view_layer.update()
    points = []
    for obj in objects:
        if obj.type == "MESH":
            points.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return low, high


def main():
    bpy.ops.wm.open_mainfile(filepath=str(BLEND))
    base_z = None
    old_pad = bpy.data.objects.get("helipad")
    if old_pad:
        base_z = old_pad.location.z - 0.04
    for name in ("helipad", "helipad_ring", "H_vertical", "H_vertical.001", "H_cross"):
        obj = bpy.data.objects.get(name)
        if obj:
            bpy.data.objects.remove(obj, do_unlink=True)
    drone = bpy.data.objects.get("dji_m350_display")
    if drone:
        bpy.data.objects.remove(drone, do_unlink=True)
    if base_z is None:
        base_z = -0.1

    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(SOURCE))
    imported = [o for o in bpy.data.objects if o not in before]

    # Cube 是导入器辅助对象；Object_2/4/5 是背景/大地板，不是本次所需平台。
    excluded = {"Cube", "Object_2", "Object_4", "Object_5"}
    kept = []
    for obj in imported:
        base_name = obj.name.split(".")[0]
        if base_name in excluded:
            bpy.data.objects.remove(obj, do_unlink=True)
        else:
            kept.append(obj)
    meshes = [o for o in kept if o.type == "MESH"]
    low, high = bounds(kept)

    pad_part = next((o for o in meshes if o.name.startswith("Object_6")), None)
    pad_width = 75.0
    if pad_part:
        points = [pad_part.matrix_world @ Vector(c) for c in pad_part.bound_box]
        pad_width = max(p.x for p in points) - min(p.x for p in points)
    print("PAD_SOURCE_WIDTH", pad_width, "object", pad_part.name if pad_part else None, flush=True)
    if not 50.0 <= pad_width <= 100.0:
        raise RuntimeError(f"平台宽度识别异常：{pad_width}，停止以免错误缩放")
    scale = 1.8 / pad_width

    root = bpy.data.objects.new("mavic3_landing_pad_1p8m", None)
    bpy.context.scene.collection.objects.link(root)
    for obj in [o for o in kept if o.parent not in kept]:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world
    root.scale = (scale, scale, scale)
    bpy.context.view_layer.update()

    low, high = bounds(kept)
    center_x = (low.x + high.x) / 2
    center_y = (low.y + high.y) / 2
    root.location.x += PAD_X - center_x
    root.location.y += PAD_Y - center_y
    bpy.context.view_layer.update()
    low, high = bounds(kept)
    root.location.z += base_z + 0.015 - low.z
    root.rotation_euler.z = math.radians(12)
    bpy.context.view_layer.update()
    low, high = bounds(kept)

    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND))

    if MANIFEST.is_file():
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        data["landing_pad"] = {
            "source": SOURCE.name,
            "author": "Eyes On Ukraine",
            "license": "CC BY 4.0",
            "source_url": "https://sketchfab.com/3d-models/dji-mavic-3-on-a-drone-landing-pad-e380b27d1c2d40c485f60a0c73bb874d",
            "pad_width_m": 1.8,
            "scale": scale,
            "excluded_parts": sorted(excluded),
            "dimensions_with_aircraft_m": [round(v, 3) for v in (high - low)],
            "note": "只保留平台、标识与 Mavic 3；排除背景大板。尺寸为展示归一化，不是实测。",
        }
        data["assets"] = [a for a in data.get("assets", []) if a.get("name") != "dji_m350_display"]
        MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    print("PAD_REPLACED", "scale", scale, "bounds", list(high - low), flush=True)


if __name__ == "__main__":
    main()
