#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将新下载的 Rough dry short grass soil 材质应用到展示地形。

使用从用户 GLB 提取并缩至 1K 的副本；原文件不修改。
不添加程序草叶几何。
"""

from pathlib import Path
import bpy

TEX = Path(__file__).resolve().parent.parent / "assets" / "materials" / "dry_short_grass_soil"


def apply_dry_ground():
    terrain = bpy.data.objects["terrain_cutaway"]
    mat = bpy.data.materials.new("Dry_Short_Grass_Soil_PBR")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (700, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (440, 0)
    bsdf.inputs["Roughness"].default_value = 0.88
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    coord = nodes.new("ShaderNodeTexCoord")
    coord.location = (-850, 100)
    mapping = nodes.new("ShaderNodeMapping")
    mapping.location = (-660, 100)
    # 地形 UV 已按 5 m 一次展开；1.8 对应约 2.78 m 平铺。
    mapping.inputs["Scale"].default_value = (1.8, 1.8, 1.8)
    links.new(coord.outputs["UV"], mapping.inputs["Vector"])

    diff = nodes.new("ShaderNodeTexImage")
    diff.image = bpy.data.images.load(str(TEX / "00_image_0_1k.jpg"), check_existing=True)
    diff.location = (-420, 240)
    links.new(mapping.outputs["Vector"], diff.inputs["Vector"])

    adjust = nodes.new("ShaderNodeHueSaturation")
    adjust.location = (-170, 240)
    adjust.inputs["Saturation"].default_value = 0.92
    adjust.inputs["Value"].default_value = 0.78
    links.new(diff.outputs["Color"], adjust.inputs["Color"])
    soil = nodes.new("ShaderNodeTexImage")
    soil.image = bpy.data.images.load(
        str(Path(__file__).resolve().parent.parent / "assets" / "materials" / "farm_soil" / "farm_soil_diff_1k.jpg"),
        check_existing=True,
    )
    soil.location = (-400, 500)
    soil_mapping = nodes.new("ShaderNodeMapping")
    soil_mapping.location = (-650, 500)
    soil_mapping.inputs["Scale"].default_value = (0.30, 0.30, 0.30)
    links.new(coord.outputs["UV"], soil_mapping.inputs["Vector"])
    links.new(soil_mapping.outputs["Vector"], soil.inputs["Vector"])

    soil_tint = nodes.new("ShaderNodeHueSaturation")
    soil_tint.location = (-160, 500)
    soil_tint.inputs["Value"].default_value = 0.72
    links.new(soil.outputs["Color"], soil_tint.inputs["Color"])

    mix = nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    mix.location = (80, 260)
    mix.inputs[0].default_value = 0.28
    links.new(adjust.outputs["Color"], mix.inputs[1])
    links.new(soil_tint.outputs["Color"], mix.inputs[2])
    links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])

    rough = nodes.new("ShaderNodeTexImage")
    rough.image = bpy.data.images.load(str(TEX / "01_image_1_1k.jpg"), check_existing=True)
    rough.image.colorspace_settings.name = "Non-Color"
    rough.location = (-400, -60)
    links.new(mapping.outputs["Vector"], rough.inputs["Vector"])
    # glTF metallicRoughness: G=roughness, B=metallic。
    separate = nodes.new("ShaderNodeSeparateColor")
    separate.location = (-150, -60)
    links.new(rough.outputs["Color"], separate.inputs["Color"])
    links.new(separate.outputs["Green"], bsdf.inputs["Roughness"])

    normal_tex = nodes.new("ShaderNodeTexImage")
    normal_tex.image = bpy.data.images.load(str(TEX / "02_image_2_1k.jpg"), check_existing=True)
    normal_tex.image.colorspace_settings.name = "Non-Color"
    normal_tex.location = (-400, -340)
    links.new(mapping.outputs["Vector"], normal_tex.inputs["Vector"])
    normal = nodes.new("ShaderNodeNormalMap")
    normal.location = (-140, -300)
    normal.inputs["Strength"].default_value = 0.30
    links.new(normal_tex.outputs["Color"], normal.inputs["Color"])
    links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])

    if len(terrain.data.materials) == 0:
        terrain.data.materials.append(mat)
    else:
        terrain.data.materials[0] = mat

    grass = bpy.data.objects.get("visual_grass_clumps")
    if grass:
        bpy.data.objects.remove(grass, do_unlink=True)
    return {"material": mat.name, "tile_m": 8.0, "procedural_grass_geometry": False}
