#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断树根/岩石/人物周围的残留平面和透明材质。"""

from pathlib import Path
import json
import bpy
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
BLEND = SHOWCASE / "imported_orchard_scene.blend"
OUT = SHOWCASE / "cutout_diagnosis.json"
IMG_DIR = SHOWCASE / "diagnostic_textures"
IMG_DIR.mkdir(exist_ok=True)


def main():
    bpy.ops.wm.open_mainfile(filepath=str(BLEND))
    scene = bpy.context.scene
    records = []
    for mat in bpy.data.materials:
        if not mat.use_nodes:
            continue
        images = []
        for node in mat.node_tree.nodes:
            if node.bl_idname == "ShaderNodeTexImage" and node.image:
                img = node.image
                images.append({
                    "node": node.name,
                    "image": img.name,
                    "size": list(img.size),
                    "channels": img.channels,
                    "colorspace": img.colorspace_settings.name,
                    "has_data": bool(img.packed_file) or bool(img.filepath),
                })
        if images and any(k in mat.name.lower() for k in ("leaf", "bark", "rock", "object", "material", "initial")):
            records.append({"material": mat.name, "blend_method": getattr(mat, "blend_method", None),
                            "alpha_mode": getattr(mat, "surface_render_method", None), "images": images})

    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        if any(k in obj.name for k in ("orchard_tree_01", "rock_full", "safety_worker", "mavic")):
            mods = [(m.name, m.type) for m in obj.modifiers]
            print("OBJECT", obj.name, "verts", len(obj.data.vertices), "polys", len(obj.data.polygons),
                  "materials", [s.material.name if s.material else None for s in obj.material_slots], "mods", mods)

    OUT.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print("MATERIAL_RECORDS", len(records), OUT)

    # 导出树木叶片贴图，检查 alpha 是否实际存在。
    for mat_name in sorted({r["material"] for r in records}):
        mat = bpy.data.materials.get(mat_name)
        if not mat:
            continue
        for node in mat.node_tree.nodes:
            if node.bl_idname != "ShaderNodeTexImage" or not node.image:
                continue
            img = node.image
            if img.size[0] == 0:
                continue
            stem = "".join(c if c.isalnum() or c in "_-" else "_" for c in mat_name)
            target = IMG_DIR / f"{stem}_{Path(img.name).stem}.png"
            if target.exists():
                continue
            try:
                img.file_format = "PNG"
                img.save_render(str(target))
                print("EXPORTED", target.name)
            except Exception as exc:
                print("EXPORT_FAIL", img.name, exc)

    # 树根近景：第一株树。
    camera_data = bpy.data.cameras.new("root_check_cam")
    camera = bpy.data.objects.new("root_check_cam", camera_data)
    scene.collection.objects.link(camera)
    camera.location = (-12.8, -2.8, 3.2)
    target = Vector((-9.5, 1.0, 1.25))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "PERSP"
    camera_data.lens = 52
    scene.camera = camera
    scene.render.resolution_x = 1400
    scene.render.resolution_y = 1000
    scene.render.filepath = str(SHOWCASE / "tree_root_diagnosis.png")
    scene.eevee.taa_render_samples = 32
    bpy.ops.render.render(write_still=True)
    print("ROOT_DIAGNOSIS_RENDER_OK")


if __name__ == "__main__":
    main()
