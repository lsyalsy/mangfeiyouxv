#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""果园地表真实感增强：多尺度土壤/草地混合 + 合并草叶几何。

仅用于 Blender 静态展示。草叶是视觉装饰，不是 Gazebo 植被资产，
也不参与碰撞、覆盖计算或株级语义。
"""

from __future__ import annotations

import math
import random

import bpy
from mathutils import Vector

from build_showcase import (
    PAD_X, PAD_Y, SITE_W, SITE_H, terrain_height,
)


def _load_image(path):
    image = bpy.data.images.load(str(path), check_existing=True)
    return image


def make_enhanced_ground_material():
    root = bpy.data.objects["terrain_cutaway"]
    grass_path = (bpy.data.filepath and None)
    # 直接从已载入的 CC0 贴图取得图像，避免重复路径逻辑。
    grass_diff = bpy.data.images.get("grass_ground_diff_1k.jpg")
    grass_normal = bpy.data.images.get("grass_ground_nor_gl_1k.jpg")
    grass_rough = bpy.data.images.get("grass_ground_rough_1k.jpg")
    soil_diff = bpy.data.images.get("farm_soil_diff_1k.jpg")
    if not all((grass_diff, grass_normal, grass_rough, soil_diff)):
        raise RuntimeError("场景中缺少已打包的草地/土壤图像")

    mat = bpy.data.materials.new("Enhanced_Orchard_Ground")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (900, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (640, 0)
    bsdf.inputs["Roughness"].default_value = 0.88
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    texcoord = nodes.new("ShaderNodeTexCoord")
    texcoord.location = (-1100, 80)

    detail_mapping = nodes.new("ShaderNodeMapping")
    detail_mapping.location = (-900, 250)
    detail_mapping.inputs["Scale"].default_value = (1.25, 1.25, 1.25)
    links.new(texcoord.outputs["UV"], detail_mapping.inputs["Vector"])

    grass = nodes.new("ShaderNodeTexImage")
    grass.image = grass_diff
    grass.location = (-680, 330)
    links.new(detail_mapping.outputs["Vector"], grass.inputs["Vector"])

    grass_adjust = nodes.new("ShaderNodeHueSaturation")
    grass_adjust.location = (-430, 330)
    grass_adjust.inputs["Saturation"].default_value = 1.42
    grass_adjust.inputs["Value"].default_value = 0.78
    links.new(grass.outputs["Color"], grass_adjust.inputs["Color"])

    green_tint = nodes.new("ShaderNodeMixRGB")
    green_tint.blend_type = "MIX"
    green_tint.inputs[0].default_value = 0.18
    green_tint.inputs[2].default_value = (0.19, 0.27, 0.095, 1)
    green_tint.location = (-190, 330)
    links.new(grass_adjust.outputs["Color"], green_tint.inputs[1])

    soil_mapping = nodes.new("ShaderNodeMapping")
    soil_mapping.location = (-880, -100)
    soil_mapping.inputs["Scale"].default_value = (1.4, 1.4, 1.4)
    links.new(texcoord.outputs["UV"], soil_mapping.inputs["Vector"])
    soil = nodes.new("ShaderNodeTexImage")
    soil.image = soil_diff
    soil.location = (-650, -80)
    links.new(soil_mapping.outputs["Vector"], soil.inputs["Vector"])
    soil_adjust = nodes.new("ShaderNodeHueSaturation")
    soil_adjust.location = (-420, -70)
    soil_adjust.inputs["Value"].default_value = 0.92
    links.new(soil.outputs["Color"], soil_adjust.inputs["Color"])

    macro_noise = nodes.new("ShaderNodeTexNoise")
    macro_noise.noise_dimensions = "3D"
    macro_noise.location = (-650, -430)
    macro_noise.inputs["Scale"].default_value = 3.1
    macro_noise.inputs["Detail"].default_value = 4.5
    macro_noise.inputs["Roughness"].default_value = 0.7
    links.new(texcoord.outputs["Generated"], macro_noise.inputs["Vector"])

    macro_ramp = nodes.new("ShaderNodeValToRGB")
    macro_ramp.location = (-400, -390)
    macro_ramp.color_ramp.elements[0].position = 0.40
    macro_ramp.color_ramp.elements[0].color = (0.16, 0.16, 0.16, 1)
    macro_ramp.color_ramp.elements[1].position = 0.61
    macro_ramp.color_ramp.elements[1].color = (0.84, 0.84, 0.84, 1)
    links.new(macro_noise.outputs.get("Factor") or macro_noise.outputs.get("Fac"),
              macro_ramp.inputs["Fac"])

    ground_mix = nodes.new("ShaderNodeMixRGB")
    ground_mix.blend_type = "MIX"
    ground_mix.location = (100, 220)
    links.new(macro_ramp.outputs["Color"], ground_mix.inputs[0])
    links.new(green_tint.outputs["Color"], ground_mix.inputs[1])
    links.new(soil_adjust.outputs["Color"], ground_mix.inputs[2])
    links.new(ground_mix.outputs["Color"], bsdf.inputs["Base Color"])

    normal = nodes.new("ShaderNodeTexImage")
    normal.image = grass_normal
    normal.image.colorspace_settings.name = "Non-Color"
    normal.location = (-400, -650)
    links.new(detail_mapping.outputs["Vector"], normal.inputs["Vector"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    normal_map.location = (-120, -520)
    normal_map.inputs["Strength"].default_value = 0.42
    links.new(normal.outputs["Color"], normal_map.inputs["Color"])
    links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])

    rough = nodes.new("ShaderNodeTexImage")
    rough.image = grass_rough
    rough.image.colorspace_settings.name = "Non-Color"
    rough.location = (80, -300)
    links.new(detail_mapping.outputs["Vector"], rough.inputs["Vector"])
    links.new(rough.outputs["Color"], bsdf.inputs["Roughness"])

    if len(root.data.materials) == 0:
        root.data.materials.append(mat)
    else:
        root.data.materials[0] = mat
    return mat


def _excluded(x, y, tree_positions):
    if abs(x) < 1.42:
        return True
    if (x - PAD_X) ** 2 + (y - PAD_Y) ** 2 < 2.45 ** 2:
        return True
    if -16.5 < x < -0.7 and abs(y - PAD_Y) < 1.12:
        return True
    for tx, ty, *_ in tree_positions:
        if (x - tx) ** 2 + (y - ty) ** 2 < 1.68 ** 2:
            return True
    if (x - 2.5) ** 2 + (y + 7.0) ** 2 < 0.62 ** 2:
        return True
    return False


def add_grass_geometry(tree_positions, seed=20261212, target_clumps=24000):
    old = bpy.data.objects.get("visual_grass_clumps")
    if old:
        bpy.data.objects.remove(old, do_unlink=True)

    rng = random.Random(seed)
    vertices = []
    colors = []
    faces = []
    accepted = 0
    attempts = 0

    while accepted < target_clumps and attempts < target_clumps * 5:
        attempts += 1
        x = rng.uniform(-SITE_W / 2 + 0.8, SITE_W / 2 - 0.8)
        y = rng.uniform(-SITE_H / 2 + 0.8, SITE_H / 2 - 0.8)
        if _excluded(x, y, tree_positions):
            continue
        accepted += 1
        z = terrain_height(x, y) + 0.026
        height = rng.uniform(0.045, 0.115)
        width = rng.uniform(0.005, 0.011)
        base_index = len(vertices)
        tint = rng.uniform(0.82, 1.16)

        for blade in range(4):
            yaw = rng.uniform(0, math.tau)
            forward = Vector((math.cos(yaw), math.sin(yaw), 0))
            side = Vector((-math.sin(yaw), math.cos(yaw), 0))
            root = Vector((x, y, z))
            h = height * rng.uniform(0.72, 1.10)
            bend = rng.uniform(0.025, 0.075)
            w = width * rng.uniform(0.75, 1.2)
            mid = root + Vector((0, 0, h * 0.55)) + forward * bend * 0.30
            tip = root + Vector((0, 0, h)) + forward * bend
            points = [
                root - side * w * 0.5,
                root + side * w * 0.5,
                mid - side * w * 0.28,
                mid + side * w * 0.28,
                tip,
            ]
            vertices.extend(tuple(p) for p in points)
            green_base = (0.105 * tint, 0.155 * tint, 0.045 * tint)
            green_mid = (0.145 * tint, 0.215 * tint, 0.060 * tint)
            green_tip = (0.205 * tint, 0.285 * tint, 0.085 * tint)
            colors.extend(((*green_base, 1), (*green_base, 1),
                            (*green_mid, 1), (*green_mid, 1),
                            (*green_tip, 1)))
            i = base_index + blade * 5
            faces.append((i, i + 1, i + 3, i + 2))
            faces.append((i + 2, i + 3, i + 4))

    mesh = bpy.data.meshes.new("visual_grass_clumps_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    color_attr = mesh.color_attributes.new(name="grass_color", type="FLOAT_COLOR", domain="POINT")
    for i, color in enumerate(colors):
        color_attr.data[i].color = color

    mat = bpy.data.materials.new("Grass_Blades_VertexColor")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.86
    vertex = nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = "grass_color"
    links.new(vertex.outputs["Color"], bsdf.inputs["Base Color"])
    mat.use_backface_culling = False

    obj = bpy.data.objects.new("visual_grass_clumps", mesh)
    obj.data.materials.append(mat)
    collection = bpy.data.collections.get("01_ORCHARD")
    (collection or bpy.context.scene.collection).objects.link(obj)
    return {"clumps": accepted, "vertices": len(vertices), "polygons": len(faces), "attempts": attempts}


def enhance_ground(tree_positions):
    make_enhanced_ground_material()
    stats = add_grass_geometry(tree_positions)
    print("GROUND_ENHANCED", stats, flush=True)
    return stats
