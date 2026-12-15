#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把已下载的外部模型整理为可复用的写实单体资产。

- 保留 assets/ 下的原始下载文件；
- 输出 assets/library/<category>/<asset>.blend 与 .glb；
- 统一：米制、Z-up、脚底/最低点 z=0、模型原点在底部中心；
- 不做自动减面，不伪造骨骼或动力学；
- 生成 library_manifest.json，记录尺寸、面数、材质和来源。

只处理本地已取得且来源明确的模型；Sketchfab 待登录模型不在此脚本中。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import bpy
from mathutils import Vector

ASSETS = Path(__file__).resolve().parent.parent / "assets"
LIBRARY = ASSETS / "library"
MANIFEST_PATH = LIBRARY / "library_manifest.json"

JOBS = [
    {
        "id": "tree_mango_stealth86",
        "category": "trees",
        "source": ASSETS / "mango/stealth86/mango_tree.glb",
        "height_m": 3.8,
        "license": "CC BY 4.0",
        "author": "stealth86",
        "source_url": "https://sketchfab.com/3d-models/mango-tree-4b186052228d43d8b3fbb63213677de8",
        "note": "真正的芒果树候选；原始 130451 面，归一化到 3.8 m。需检查实际冠幅、果实和叶片材质，批量场景应使用另行减面版本。",
    },
    {
        "id": "tree_broadleaf_large_a",
        "category": "trees",
        "source": ASSETS / "realistic_trees/jungle_jim/large-a.glb",
        "height_m": 6.0,
        "license": "CC BY 4.0",
        "author": "Jungle Jim",
        "source_url": "https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad",
        "note": "原始高度约 10.3 m；为果园展示归一化到 6 m，后续应按芒果树参数再调整冠幅。",
    },
    {
        "id": "tree_broadleaf_medium_a",
        "category": "trees",
        "source": ASSETS / "realistic_trees/jungle_jim/medium-a.glb",
        "height_m": 4.2,
        "license": "CC BY 4.0",
        "author": "Jungle Jim",
        "source_url": "https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad",
        "note": "原始高度约 6.7 m；归一化到 4.2 m，冠形仅作芒果树近似。",
    },
    {
        "id": "tree_broadleaf_medium_b",
        "category": "trees",
        "source": ASSETS / "realistic_trees/jungle_jim/medium-b.glb",
        "height_m": 3.6,
        "license": "CC BY 4.0",
        "author": "Jungle Jim",
        "source_url": "https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad",
        "note": "原始高度约 4.7 m；归一化到 3.6 m，冠形仅作芒果树近似。",
    },
    {
        "id": "rock_weathered_07",
        "category": "rocks",
        "source": ASSETS / "rocks/rock_07/rock_07_1k.gltf",
        "height_m": None,
        "target_longest_edge_m": 1.2,
        "license": "CC0 1.0",
        "author": "Poly Haven",
        "source_url": "https://polyhaven.com/a/rock_07",
        "note": "保持原始比例，最长边归一化到 1.2 m；不把扁平岩石强行拉高。",
    },
    {
        "id": "rock_weathered_09",
        "category": "rocks",
        "source": ASSETS / "rocks/rock_09/rock_09_1k.gltf",
        "height_m": None,
        "target_longest_edge_m": 1.8,
        "license": "CC0 1.0",
        "author": "Poly Haven",
        "source_url": "https://polyhaven.com/a/rock_09",
        "note": "保持原始比例，最长边归一化到 1.8 m。",
    },
    {
        "id": "boulder_namaqualand_03",
        "category": "rocks",
        "source": ASSETS / "rocks/namaqualand_boulder_03/namaqualand_boulder_03_1k.gltf",
        "height_m": None,
        "target_longest_edge_m": 2.0,
        "license": "CC0 1.0",
        "author": "Poly Haven",
        "source_url": "https://polyhaven.com/a/namaqualand_boulder_03",
        "note": "保持原始比例，最长边归一化到 2.0 m；材质偏干旱地区，可在 Blender 中调色。",
    },
    {
        "id": "person_farmer_40s",
        "category": "people",
        "source": ASSETS / "people/makehuman/farmer-40s.glb",
        "height_m": 1.74,
        "license": "CC0 1.0",
        "author": "MakeHuman community / UFO@home",
        "source_url": "https://github.com/RR0/UfoAtHome/tree/main/public/models/makehuman-people",
        "note": "静态站姿，无骨骼动画。",
    },
    {
        "id": "person_overalls",
        "category": "people",
        "source": ASSETS / "people/makehuman/man-overalls.glb",
        "height_m": 1.78,
        "license": "CC0 1.0",
        "author": "MakeHuman community / UFO@home",
        "source_url": "https://github.com/RR0/UfoAtHome/tree/main/public/models/makehuman-people",
        "note": "静态站姿，无骨骼动画。",
    },
    {
        "id": "drone_mavic3_size",
        "category": "drones",
        "source": ASSETS / "drones/mavic3_size/drone.gltf",
        "height_m": None,
        "license": "CC0 1.0",
        "author": "UFO@home",
        "source_url": "https://github.com/RR0/UfoAtHome/blob/main/public/models/ufoathome-drone-quadcopter/drone.gltf",
        "note": "保持原始真实尺寸（约 0.51 m 翼展）；外观模型，不是 PX4 动力学模型。",
    },
]


def reset_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for collection in (bpy.data.meshes, bpy.data.materials, bpy.data.images,
                       bpy.data.armatures, bpy.data.cameras, bpy.data.lights):
        for block in list(collection):
            if block.users == 0:
                collection.remove(block)


def scene_bounds(objects):
    bpy.context.view_layer.update()
    points = []
    for obj in objects:
        if obj.type == "MESH":
            points.extend(obj.matrix_world @ Vector(corner) for corner in obj.bound_box)
    if not points:
        raise RuntimeError("导入结果没有网格")
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return low, high


def process(job):
    reset_scene()
    before = set(bpy.data.objects)
    path = job["source"]
    if path.suffix.lower() == ".glb":
        bpy.ops.import_scene.gltf(filepath=str(path))
    else:
        bpy.ops.import_scene.gltf(filepath=str(path))
    imported = [obj for obj in bpy.data.objects if obj not in before]
    meshes = [obj for obj in imported if obj.type == "MESH"]

    low, high = scene_bounds(imported)
    dimensions = high - low
    if job.get("target_longest_edge_m") is not None:
        longest = max(dimensions.x, dimensions.y, dimensions.z)
        scale = job["target_longest_edge_m"] / longest
    elif job["height_m"] is None:
        scale = 1.0
    else:
        scale = job["height_m"] / dimensions.z

    root = bpy.data.objects.new(job["id"], None)
    bpy.context.scene.collection.objects.link(root)
    roots = [obj for obj in imported if obj.parent not in imported]
    for obj in roots:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world
    root.scale = (scale, scale, scale)
    bpy.context.view_layer.update()

    low, high = scene_bounds(imported)
    center_x = (low.x + high.x) * 0.5
    center_y = (low.y + high.y) * 0.5
    root.location.x -= center_x
    root.location.y -= center_y
    bpy.context.view_layer.update()
    low, high = scene_bounds(imported)
    root.location.z -= low.z
    bpy.context.view_layer.update()

    # 将变换应用到网格，确保后续 Gazebo/其他软件读到的尺寸就是米制。
    bpy.ops.object.select_all(action="DESELECT")
    for obj in imported:
        if obj.type == "MESH":
            obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    low, high = scene_bounds(imported)
    dimensions = high - low

    triangles = 0
    vertices = 0
    material_names = set()
    for obj in meshes:
        mesh = obj.data
        mesh.calc_loop_triangles()
        triangles += len(mesh.loop_triangles)
        vertices += len(mesh.vertices)
        for slot in obj.material_slots:
            if slot.material:
                material_names.add(slot.material.name)

    category_dir = LIBRARY / job["category"]
    category_dir.mkdir(parents=True, exist_ok=True)
    blend_path = category_dir / f'{job["id"]}.blend'
    glb_path = category_dir / f'{job["id"]}.glb'

    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    bpy.ops.object.select_all(action="DESELECT")
    for obj in imported:
        obj.select_set(True)
    root.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.export_scene.gltf(
        filepath=str(glb_path),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_image_format="AUTO",
        export_materials="EXPORT",
        export_cameras=False,
        export_lights=False,
        export_animations=True,
    )

    record = {
        "id": job["id"],
        "category": job["category"],
        "blend": str(blend_path.relative_to(LIBRARY)).replace("\\", "/"),
        "glb": str(glb_path.relative_to(LIBRARY)).replace("\\", "/"),
        "source_file": str(path.relative_to(ASSETS)).replace("\\", "/"),
        "dimensions_m": [round(dimensions.x, 4), round(dimensions.y, 4), round(dimensions.z, 4)],
        "triangle_count": triangles,
        "vertex_count": vertices,
        "mesh_object_count": len(meshes),
        "materials": sorted(material_names),
        "origin": "底部中心，z=0（无人机同样以最低点为 z=0）",
        "license": job["license"],
        "author": job["author"],
        "source_url": job["source_url"],
        "normalization_note": job["note"],
        "rigged": any(obj.type == "ARMATURE" for obj in imported),
        "simulation_ready": False,
    }
    print("ASSET_OK", json.dumps({
        "id": record["id"], "dimensions_m": record["dimensions_m"],
        "triangles": triangles, "glb_bytes": glb_path.stat().st_size,
    }, ensure_ascii=False), flush=True)
    return record


def main():
    LIBRARY.mkdir(parents=True, exist_ok=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    records = []
    for job in JOBS:
        if not job["source"].is_file():
            raise FileNotFoundError(job["source"])
        records.append(process(job))
    manifest = {
        "schema_version": 1,
        "generated_with": bpy.app.version_string,
        "coordinate_system": "Blender Z-up；glTF 导出时按标准转换为 Y-up",
        "units": "meter",
        "asset_count": len(records),
        "important": "这些是可视化资产，不等于已完成 SDF 碰撞、动力学、骨骼或真实物种校准。",
        "assets": records,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("LIBRARY_DONE", len(records), MANIFEST_PATH, flush=True)


if __name__ == "__main__":
    main()
