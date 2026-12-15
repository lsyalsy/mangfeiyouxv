#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""细化树木抠图边缘与树盘过渡。

- 对叶片贴图做透明区域颜色外扩，避免白色背景经 Mipmap 渗入边缘；
- 叶片使用 Alpha Clip，枝干/岩石使用 Opaque；
- 将整齐的圆形裸土盘替换为不规则、外缘渐隐的树盘；
- 不修改 3D资源/ 中的原始 GLB，不删除树冠或岩石几何。
"""

from __future__ import annotations

from pathlib import Path
import math

import bpy
import numpy as np

from build_showcase import terrain_height

TEX_OUT = Path(__file__).resolve().parent.parent / "assets" / "materials" / "alpha_decontaminated"


def _decontaminate_image(image, iterations=14):
    """把透明/半透明像素的 RGB 替换为附近不透明叶片颜色。"""
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    rgba = pixels.reshape(height, width, 4)
    rgb = rgba[:, :, :3].copy()
    alpha = rgba[:, :, 3]
    known = alpha > 0.82

    # 已经是有效叶片的像素作为颜色种子；逐步向未知区域扩散。
    for _ in range(iterations):
        if known.all():
            break
        accumulated = np.zeros_like(rgb)
        weights = np.zeros((height, width, 1), dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1),
                       (-1, -1), (-1, 1), (1, -1), (1, 1)):
            shifted_rgb = np.roll(rgb, (dy, dx), axis=(0, 1))
            shifted_known = np.roll(known, (dy, dx), axis=(0, 1))
            accumulated += shifted_rgb * shifted_known[:, :, None]
            weights += shifted_known[:, :, None]
        fill = (weights[:, :, 0] > 0) & ~known
        safe_weights = np.maximum(weights, 1.0)
        averaged = accumulated / safe_weights
        rgb[fill] = averaged[fill]
        known |= fill

    rgba[:, :, :3] = rgb
    image.pixels.foreach_set(rgba.ravel())
    image.update()

    TEX_OUT.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in "_-" else "_" for c in image.name)
    target = TEX_OUT / f"{safe_name}.png"
    image.file_format = "PNG"
    image.filepath_raw = str(target)
    image.save()
    image.filepath = str(target)
    image.pack()
    return target


def refine_tree_materials():
    stats = {"leaf_images": [], "clip_materials": [], "opaque_materials": []}
    tree_materials = set()
    tree_objects = []
    for root in bpy.data.objects:
        if not (root.type == "EMPTY" and root.name.startswith("orchard_tree_")):
            continue
        stack = [root]
        while stack:
            obj = stack.pop()
            stack.extend(obj.children)
            if obj.type == "MESH":
                tree_objects.append(obj)
                for slot in obj.material_slots:
                    if slot.material:
                        tree_materials.add(slot.material)
    print("TREE_MATERIAL_OBJECTS", len(tree_objects), "materials", [m.name for m in tree_materials], flush=True)

    for mat in tree_materials:
        name = mat.name.lower()
        if "leaf" in name or "leaves" in name:
            mat.blend_method = "CLIP"
            mat.alpha_threshold = 0.42
            mat.show_transparent_back = False
            mat.use_backface_culling = False
            stats["clip_materials"].append(mat.name)
            for node in mat.node_tree.nodes:
                if node.bl_idname != "ShaderNodeTexImage" or not node.image:
                    continue
                image = node.image
                if image.channels == 4 and image.size[0] > 0:
                    key = f"{image.name}:{image.size[0]}x{image.size[1]}"
                    if key not in stats["leaf_images"]:
                        _decontaminate_image(image)
                        stats["leaf_images"].append(key)
        else:
            mat.blend_method = "OPAQUE"
            stats["opaque_materials"].append(mat.name)

    # 岩石和人物的 Base Color 不含需要抠除的 Alpha，恢复不透明避免异常排序。
    for obj in bpy.data.objects:
        if not (obj.name.startswith("rock_") or obj.name == "safety_worker"):
            continue
        for slot in obj.material_slots:
            if slot.material:
                slot.material.blend_method = "OPAQUE"
    return stats


def _basin_material():
    mat = bpy.data.materials.new("Soft_Edge_Tree_Soil")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.94

    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (0.42, 0.42, 0.42)
    links.new(coord.outputs["UV"], mapping.inputs["Vector"])
    image = nodes.new("ShaderNodeTexImage")
    image.image = bpy.data.images.load(
        str(Path(__file__).resolve().parent.parent / "assets/materials/farm_soil/farm_soil_diff_1k.jpg"),
        check_existing=True,
    )
    links.new(mapping.outputs["Vector"], image.inputs["Vector"])
    tint = nodes.new("ShaderNodeHueSaturation")
    tint.inputs["Value"].default_value = 0.88
    links.new(image.outputs["Color"], tint.inputs["Color"])
    links.new(tint.outputs["Color"], bsdf.inputs["Base Color"])

    vertex = nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = "basin_alpha"
    links.new(vertex.outputs["Alpha"], bsdf.inputs["Alpha"])
    mat.blend_method = "HASHED"
    mat.use_transparent_shadow = False
    return mat


def rebuild_soft_basins(tree_positions):
    for obj in list(bpy.data.objects):
        if obj.name.startswith("tree_basin_"):
            bpy.data.objects.remove(obj, do_unlink=True)

    mat = _basin_material()
    collection = bpy.data.collections.get("01_ORCHARD") or bpy.context.scene.collection
    records = []
    segments = 64
    rings = 7

    for index, (tx, ty, *_rest) in enumerate(tree_positions, 1):
        radius = 1.18
        vertices = []
        uvs = []
        alphas = []

        # 中心点。
        vertices.append((tx, ty, terrain_height(tx, ty) + 0.026))
        uvs.append((0.5, 0.5))
        alphas.append(0.62)

        for ring in range(1, rings + 1):
            t = ring / rings
            for s in range(segments):
                angle = math.tau * s / segments
                irregular = (
                    1.0
                    + 0.075 * math.sin(angle * 5.0 + index * 1.7)
                    + 0.040 * math.sin(angle * 9.0 - index * 0.6)
                    + 0.020 * math.sin(angle * 13.0 + tx)
                )
                r = radius * t * (1.0 + (irregular - 1.0) * t)
                x = tx + r * math.cos(angle)
                y = ty + 0.92 * r * math.sin(angle)
                z = terrain_height(x, y) + 0.026
                vertices.append((x, y, z))
                uvs.append((0.5 + 0.5 * t * math.cos(angle), 0.5 + 0.46 * t * math.sin(angle)))
                # 内部基本不透明，最外两圈快速渐隐。
                if t < 0.64:
                    alpha = 0.54
                else:
                    alpha = 0.54 * (1.0 - (t - 0.64) / 0.36) ** 1.35
                alphas.append(max(0.0, alpha))

        faces = []
        for s in range(segments):
            faces.append((0, 1 + s, 1 + (s + 1) % segments))
        for ring in range(1, rings):
            inner = 1 + (ring - 1) * segments
            outer = 1 + ring * segments
            for s in range(segments):
                sn = (s + 1) % segments
                faces.append((inner + s, outer + s, outer + sn, inner + sn))

        mesh = bpy.data.meshes.new(f"tree_basin_{index:02d}_soft_mesh")
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        attr = mesh.color_attributes.new(name="basin_alpha", type="FLOAT_COLOR", domain="POINT")
        for i, alpha in enumerate(alphas):
            attr.data[i].color = (1.0, 1.0, 1.0, alpha)
        obj = bpy.data.objects.new(f"tree_basin_{index:02d}_soft", mesh)
        collection.objects.link(obj)
        obj.data.materials.append(mat)
        records.append(obj.name)
    return records


def refine_scene(tree_positions):
    stats = refine_tree_materials()
    stats["basins"] = rebuild_soft_basins(tree_positions)
    print("CUTOUT_REFINEMENT_OK", {k: (len(v) if isinstance(v, list) else v) for k, v in stats.items()}, flush=True)
    return stats
