#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为资产库生成独立 LOD1/LOD2 减面版本。

约定：
- LOD0：library 下的原始标准资产，不覆盖；
- LOD1：target_ratio=0.35，供中景；
- LOD2：target_ratio=0.12，供远景/批量块；
- 使用 Decimate Collapse，保留 UV 与材质槽；
- 树叶透明卡片减面可能破坏轮廓，因此树木 LOD2 同时保留叶片，后续需视觉检查；
- 不生成 Gazebo collision；碰撞应另用凸包/圆柱，而不是渲染网格。
"""

from pathlib import Path
import json
import bpy

ROOT = Path(__file__).resolve().parent.parent / "assets" / "library"
RATIOS = {"lod1": 0.35, "lod2": 0.12}
CATEGORIES = {"trees", "rocks"}


def main():
    manifest_path = ROOT / "library_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = []
    assets = [a for a in manifest["assets"] if a["category"] in CATEGORIES]
    for asset in assets:
        source = ROOT / asset["blend"]
        for lod, ratio in RATIOS.items():
            bpy.ops.wm.open_mainfile(filepath=str(source))
            scene = bpy.context.scene
            meshes = [obj for obj in scene.objects if obj.type == "MESH"]
            before = 0
            after = 0
            for obj in meshes:
                bpy.context.view_layer.objects.active = obj
                obj.select_set(True)
                before += len(obj.data.polygons)
                modifier = obj.modifiers.new(f"{lod}_decimate", "DECIMATE")
                modifier.decimate_type = "COLLAPSE"
                modifier.ratio = ratio
                modifier.use_collapse_triangulate = True
                bpy.ops.object.modifier_apply(modifier=modifier.name)
                obj.select_set(False)
                obj.data.calc_loop_triangles()
                after += len(obj.data.loop_triangles)

            out_dir = ROOT / asset["category"] / lod
            out_dir.mkdir(parents=True, exist_ok=True)
            blend_path = out_dir / f'{asset["id"]}_{lod}.blend'
            glb_path = out_dir / f'{asset["id"]}_{lod}.glb'
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            bpy.ops.object.select_all(action="DESELECT")
            for obj in meshes:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = meshes[0]
            bpy.ops.export_scene.gltf(
                filepath=str(glb_path), export_format="GLB", use_selection=True,
                export_apply=True, export_image_format="AUTO", export_cameras=False,
                export_lights=False,
            )
            record = {
                "id": asset["id"], "lod": lod, "ratio": ratio,
                "source": asset["glb"], "blend": str(blend_path.relative_to(ROOT)).replace("\\", "/"),
                "glb": str(glb_path.relative_to(ROOT)).replace("\\", "/"),
                "polygons_before": before, "triangles_after": after,
                "glb_bytes": glb_path.stat().st_size,
                "license": asset["license"], "author": asset["author"],
                "source_url": asset["source_url"],
                "note": "自动减面版本，尚未逐棵检查叶片轮廓、UV 和 Gazebo 碰撞。",
            }
            records.append(record)
            print("LOD_OK", asset["id"], lod, before, "->", after, glb_path.stat().st_size, flush=True)

    out = ROOT / "lod_manifest.json"
    out.write_text(json.dumps({"assets": records}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("LOD_DONE", len(records), out, flush=True)


if __name__ == "__main__":
    main()
