#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拆分 Jagobo Tropical Mango Trees 的 5 个变体并生成对比预览。

原始 glTF 中每个变体由 structure / foliage / fruit 三个父节点组构成。
保留原始相对尺寸；仅将整组底部移到 z=0、水平中心移到原点。
"""

from pathlib import Path
import json
import math
import re
import bpy
from mathutils import Vector

ASSETS = Path(__file__).resolve().parent.parent / "assets"
SOURCE = ASSETS / "mango/jagobo/tropical_mango_trees.glb"
OUTDIR = ASSETS / "library/trees/mango_variants"
PREVIEW = Path(__file__).resolve().parent / "mango_variants_jagobo.png"
MANIFEST = OUTDIR / "variants_manifest.json"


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
    OUTDIR.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(SOURCE))
    imported = [o for o in bpy.data.objects if o not in before]

    groups = {}
    for obj in imported:
        match = re.match(r"^(structure|foliage|fruit)\.(\d+)_", obj.name)
        if match:
            groups.setdefault(match.group(2), {})[match.group(1)] = obj

    print("GROUPS", {k: list(v) for k, v in groups.items()}, flush=True)
    if len(groups) != 5:
        raise RuntimeError(f"预期 5 组，实际 {len(groups)}；停止以免错误拆分")

    records = []
    kept = []
    for index, (suffix, parts) in enumerate(sorted(groups.items(), key=lambda kv: int(kv[0])), start=1):
        objects = []
        for kind, obj in parts.items():
            objects.extend([obj, *obj.children_recursive])
        objects = list(dict.fromkeys(objects))
        meshes = [o for o in objects if o.type == "MESH"]
        low, high = bounds(objects)
        center_x, center_y = (low.x + high.x) / 2, (low.y + high.y) / 2

        root = bpy.data.objects.new(f"mango_variant_{index:02d}", None)
        bpy.context.scene.collection.objects.link(root)
        roots = [o for o in objects if o.parent not in objects]
        for obj in roots:
            world = obj.matrix_world.copy()
            obj.parent = root
            obj.matrix_world = world
        root.location = (-center_x, -center_y, -low.z)
        bpy.context.view_layer.update()

        bpy.ops.object.select_all(action="DESELECT")
        for obj in meshes:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        original_dims = high - low

        # 原包各变体尺寸差异过大（约 8.8~42 m）。按项目树高范围归一化，
        # 保留各变体冠形差异，不把原始数值当成真实树高。
        target_height = (3.0, 3.4, 3.8, 4.1, 4.4)[index - 1]
        factor = target_height / original_dims.z
        root.scale = (factor, factor, factor)
        bpy.context.view_layer.update()
        low, high = bounds(objects)
        root.location.x -= (low.x + high.x) * 0.5
        root.location.y -= (low.y + high.y) * 0.5
        bpy.context.view_layer.update()
        low, high = bounds(objects)
        root.location.z -= low.z
        bpy.context.view_layer.update()
        low, high = bounds(objects)
        dims = high - low
        triangles = sum(len(o.data.loop_triangles) if len(o.data.loop_triangles) else
                        sum(len(p.vertices) - 2 for p in o.data.polygons) for o in meshes)

        blend_path = OUTDIR / f"mango_jagobo_{index:02d}.blend"
        glb_path = OUTDIR / f"mango_jagobo_{index:02d}.glb"

        # 只保存当前变体：先隐藏其他组，再另存完整场景后由导出选择控制。
        bpy.ops.file.pack_all()
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

        bpy.ops.object.select_all(action="DESELECT")
        for obj in objects:
            obj.select_set(True)
        root.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.export_scene.gltf(
            filepath=str(glb_path), export_format="GLB", use_selection=True,
            export_apply=True, export_image_format="AUTO", export_cameras=False,
            export_lights=False,
        )
        record = {
            "id": f"mango_jagobo_{index:02d}",
            "source_node_suffix": suffix,
            "blend": blend_path.name,
            "glb": glb_path.name,
            "source_dimensions_m": [round(original_dims.x, 3), round(original_dims.y, 3), round(original_dims.z, 3)],
            "normalized_dimensions_m": [round(dims.x, 3), round(dims.y, 3), round(dims.z, 3)],
            "normalization_scale": round(factor, 6),
            "triangle_count_estimate": triangles,
            "has_structure": "structure" in parts,
            "has_foliage": "foliage" in parts,
            "has_fruit": "fruit" in parts,
            "license": "CC BY 4.0",
            "author": "Jagobo",
            "source_url": "https://sketchfab.com/3d-models/tropical-mango-trees-6997814540f14929bf13cf3828b5dc90",
            "note": "原包尺寸按米读入后差异异常大，已逐棵缩放到项目树高范围；这是展示尺度归一化，不是实测树高。BLEND 另存时含其他变体，GLB 仅含当前变体。",
        }
        records.append(record)
        kept.append((root, objects, index, dims))
        print("VARIANT_OK", json.dumps(record, ensure_ascii=False), flush=True)

    MANIFEST.write_text(json.dumps({"assets": records}, ensure_ascii=False, indent=2), encoding="utf-8")
    render_preview(kept)


def render_preview(kept):
    # 将 5 个根节点移到一排，相机按最大树高自动取景。
    max_h = max(item[3].z for item in kept)
    spacing = 5.2
    for i, (root, objects, index, dims) in enumerate(kept):
        root.location.x += (i - (len(kept) - 1) / 2) * spacing
        root.location.y = 0

    ground_mat = bpy.data.materials.new("mango_variant_ground")
    ground_mat.use_nodes = True
    bsdf = ground_mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.47, 0.51, 0.43, 1)
    bsdf.inputs["Roughness"].default_value = 0.9
    bpy.ops.mesh.primitive_plane_add(size=100)
    bpy.context.object.data.materials.append(ground_mat)

    world = bpy.context.scene.world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.70, 0.79, 0.88, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.5
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 2.4
    sun_data.angle = math.radians(8)
    sun = bpy.data.objects.new("sun", sun_data)
    bpy.context.scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(28), math.radians(-24), math.radians(-35))

    camera_data = bpy.data.cameras.new("variant_camera")
    camera = bpy.data.objects.new("variant_camera", camera_data)
    bpy.context.scene.collection.objects.link(camera)
    total_width = spacing * len(kept) + 3.0
    camera.location = (0, -28.0, 8.2)
    target = Vector((0, 0, max_h * 0.48))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = total_width
    bpy.context.scene.camera = camera

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1900
    scene.render.resolution_y = 900
    scene.render.filepath = str(PREVIEW)
    scene.render.image_settings.file_format = "PNG"
    scene.eevee.taa_render_samples = 40
    scene.view_settings.view_transform = "AgX"
    bpy.ops.render.render(write_still=True)
    print("VARIANT_PREVIEW_OK", PREVIEW, flush=True)


if __name__ == "__main__":
    main()
