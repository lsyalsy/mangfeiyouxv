#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查用户下载的 Sketchfab GLB，输出尺寸、对象层级和来源元数据。"""

from pathlib import Path
import json
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[3] / "3D资源"
OUT = Path(__file__).resolve().parent / "downloaded_asset_inspection.json"


def reset():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)


def bounds(objects):
    bpy.context.view_layer.update()
    points = []
    for obj in objects:
        if obj.type == "MESH":
            points.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
    if not points:
        return None
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    return {"low": low, "high": high, "dimensions": [high[i] - low[i] for i in range(3)]}


def main():
    records = []
    for path in sorted(ROOT.glob("*.glb")):
        if "(1)" in path.stem:
            continue
        reset()
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(path))
        objects = [o for o in bpy.data.objects if o not in before]
        meshes = [o for o in objects if o.type == "MESH"]
        total = bounds(objects)
        children = []
        for obj in meshes:
            bb = bounds([obj])
            children.append({
                "name": obj.name,
                "parent": obj.parent.name if obj.parent else None,
                "location": [round(v, 3) for v in obj.matrix_world.translation],
                "dimensions": [round(v, 3) for v in bb["dimensions"]] if bb else None,
                "materials": [s.material.name if s.material else None for s in obj.material_slots],
            })
        record = {
            "file": path.name,
            "bytes": path.stat().st_size,
            "bounds": total,
            "object_count": len(objects),
            "mesh_count": len(meshes),
            "children": children,
        }
        records.append(record)
        print("ASSET", path.name, "bounds", total["dimensions"] if total else None,
              "meshes", len(meshes), flush=True)
        if "realistic_trees" in path.name:
            for child in children:
                print(" TREE_PART", child["name"], child["location"], child["dimensions"], flush=True)
    OUT.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print("INSPECTION_OK", OUT, flush=True)


if __name__ == "__main__":
    main()
