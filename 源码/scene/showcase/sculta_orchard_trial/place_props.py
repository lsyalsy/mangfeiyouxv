#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Place Sculta trial props on the scaled mountain and render scale checks."""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

OUT = Path(__file__).resolve().parent
PROPS = OUT / "orchard_trial.glb"


def ground_hit(x, y):
    scene = bpy.context.scene
    origin = Vector((x, y, 500))
    hit, location, normal, index, obj, matrix = scene.ray_cast(
        bpy.context.evaluated_depsgraph_get(), origin, Vector((0, 0, -1)), distance=700)
    if not hit:
        raise RuntimeError(f"地面射线未命中：{x},{y}")
    return location, normal


def bounds(obj):
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    points = [ev.matrix_world @ v.co for v in mesh.vertices]
    ev.to_mesh_clear()
    lo = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    hi = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return lo, hi


def move_bottom_center(obj, x, y, bottom_z):
    lo, hi = bounds(obj)
    delta = Vector((x - (lo.x + hi.x) / 2,
                    y - (lo.y + hi.y) / 2,
                    bottom_z - lo.z))
    obj.matrix_world = Matrix.Translation(delta) @ obj.matrix_world
    bpy.context.view_layer.update()


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def import_props():
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(PROPS))
    return [o for o in bpy.data.objects if o not in before]


def find_part(prefix):
    matches = [o for o in bpy.data.objects if o.type == "MESH" and
               (o.name == prefix or o.name.startswith(prefix + "."))]
    if len(matches) != 1:
        raise RuntimeError(f"{prefix} 匹配异常：{[o.name for o in matches]}")
    return matches[0]


def camera(name, location, target, ortho, lens=45):
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    data.type = "ORTHO" if ortho else "PERSP"
    data.ortho_scale = ortho or 50
    data.lens = lens
    data.clip_end = 6000
    data.clip_start = 0.05
    point_at(obj, target)
    return obj


def main():
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 16
    center_x, center_y = 850.0, 800.0
    center, normal = ground_hit(center_x, center_y)
    slope = math.degrees(math.acos(max(-1, min(1, normal.z))))
    print("CENTER_GROUND", list(center), "SLOPE_DEG", slope, flush=True)

    offsets = {
        "tree_01": (-12, -8), "tree_02": (-4, -10), "tree_03": (5, -7),
        "tree_04": (-9, 3), "tree_05": (2, 4),
    }
    placements = {}
    for name, (dx, dy) in offsets.items():
        x, y = center_x + dx, center_y + dy
        hit, n = ground_hit(x, y)
        placements[name] = [x, y, hit.z]

    pad_x, pad_y = center_x + 12, center_y - 1
    pad_hit, pad_normal = ground_hit(pad_x, pad_y)
    pad_z = pad_hit.z - 0.035

    imported = import_props()
    print("PROP_OBJECTS", [(o.name, o.type) for o in imported], flush=True)
    for name, (x, y, z) in placements.items():
        obj = find_part(name)
        move_bottom_center(obj, x, y, z - 0.025)
        obj["display_only"] = True
        obj["layout_note"] = "Sculta比例试验；非真实芒果树；位置为示意"

    pad = find_part("pad")
    move_bottom_center(pad, pad_x, pad_y, pad_z)
    pad["display_only"] = True
    drone = find_part("drone")
    move_bottom_center(drone, pad_x, pad_y, pad_z + 0.138 + 0.003)
    drone["display_only"] = True
    drone["static_display"] = True

    target = Vector((center_x + 2, center_y - 2, center.z + 2))
    close = camera("orchard_close_camera",
                   target + Vector((43, -58, 39)), target, 48)
    wide = camera("orchard_wide_camera",
                  target + Vector((145, -185, 155)), target, 225)
    top = camera("orchard_top_camera",
                 (center_x, center_y, center.z + 220), target, 82)

    scene.camera = close
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / "03_orchard_close.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = wide
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 850
    scene.eevee.taa_render_samples = 12
    scene.render.filepath = str(OUT / "04_orchard_wide.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = top
    scene.render.resolution_x = 1000
    scene.render.resolution_y = 1000
    scene.render.filepath = str(OUT / "05_orchard_top.png")
    bpy.ops.render.render(write_still=True)

    scene.camera = close
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene["scale_trial"] = "山体1000x1000m；树2.9~3.9m；停机坪3m；无人机0.67m；合成示意，不是真实攀西果园"
    scene["collision_note"] = "本文件未制作碰撞/代理体；整山仅视觉"
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "mountain_orchard_scale.blend"))
    manifest = {
        "mountain_size_m": [1000, 1000],
        "mountain_height_range_m": [42.95, 217.02],
        "site_center_xy_m": [center_x, center_y],
        "site_ground_z_m": center.z,
        "site_slope_deg_at_center": slope,
        "trees": placements,
        "pad": [pad_x, pad_y, pad_z],
        "drone_bottom_z": pad_z + 0.141,
        "note": "位置为绿地/坡度筛选后的比例试验，非真实地块边界或实测坐标",
    }
    (OUT / "placement_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("ORCHARD_SCALE_DONE", flush=True)


if __name__ == "__main__":
    main()
