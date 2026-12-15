#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从用户下载的 Realistic Trees Collection 拆出三株独立树并归一化。"""

from pathlib import Path
import json
import bpy
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
SOURCE = SHOWCASE.parents[2] / "3D资源" / "realistic_trees_collection.glb"
OUT = SHOWCASE.parent / "assets" / "library" / "trees" / "sketchfab_jungle_jim"

VARIANTS = [
    ("tree_medium_a", "Medium010", 4.0),
    ("tree_medium_b", "Medium011", 3.5),
    ("tree_large_a", "Large001", 4.5),
]


def reset():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)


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
    OUT.mkdir(parents=True, exist_ok=True)
    records = []
    for asset_id, token, target_height in VARIANTS:
        reset()
        bpy.ops.import_scene.gltf(filepath=str(SOURCE))
        all_objects = list(bpy.context.scene.objects)
        selected = [o for o in all_objects if o.type == "MESH" and token in o.name]
        if not selected:
            raise RuntimeError(f"找不到 {token}")
        for obj in all_objects:
            if obj not in selected:
                bpy.data.objects.remove(obj, do_unlink=True)

        low, high = bounds(selected)
        source_dims = high - low
        factor = target_height / source_dims.z
        root = bpy.data.objects.new(asset_id, None)
        bpy.context.scene.collection.objects.link(root)
        for obj in selected:
            world = obj.matrix_world.copy()
            obj.parent = root
            obj.matrix_world = world
        root.scale = (factor, factor, factor)
        bpy.context.view_layer.update()
        low, high = bounds(selected)
        root.location = (-(low.x + high.x) / 2, -(low.y + high.y) / 2, -low.z)
        bpy.context.view_layer.update()
        low, high = bounds(selected)
        dims = high - low

        blend = OUT / f"{asset_id}.blend"
        glb = OUT / f"{asset_id}.glb"
        bpy.ops.file.pack_all()
        bpy.ops.wm.save_as_mainfile(filepath=str(blend))
        bpy.ops.object.select_all(action="DESELECT")
        for obj in selected:
            obj.select_set(True)
        root.select_set(True)
        bpy.context.view_layer.objects.active = selected[0]
        bpy.ops.export_scene.gltf(
            filepath=str(glb), export_format="GLB", use_selection=True,
            export_apply=True, export_image_format="AUTO", export_cameras=False,
            export_lights=False,
        )
        record = {
            "id": asset_id, "token": token,
            "source_dimensions": list(source_dims),
            "dimensions_m": list(dims), "scale": factor,
            "mesh_parts": [o.name for o in selected],
            "glb": glb.name, "blend": blend.name,
            "author": "Jungle Jim", "license": "CC BY 4.0",
            "source_url": "https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad",
            "modification": "从原集合按名称拆出单株，等比缩放并将底部中心移至原点；未做植物学物种校准。",
        }
        records.append(record)
        print("TREE_VARIANT_OK", json.dumps(record, ensure_ascii=False), flush=True)
    (OUT / "variants.json").write_text(json.dumps({"assets": records}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
