#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成“芒飞有序”静态果园展示样地。

仅用于 Blender 渲染与资产检查，不读取真实 DEM，不生成株级业务属性，
也不接入 Gazebo/PX4/ROS。固定随机种子，可重复生成。

用法（Windows PowerShell）：
  & "D:\\SoftWare\\Blender Foundation\\Blender 4.5\\blender.exe" `
    --background --factory-startup --python build_showcase.py -- --preview
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector

SCRIPT_DIR = Path(__file__).resolve().parent
SCENE_DIR = SCRIPT_DIR.parent
MATERIAL_ROOT = SCENE_DIR / "assets" / "materials"
OUT_BLEND = SCRIPT_DIR / "mango_orchard_showcase.blend"
OUT_GLB = SCRIPT_DIR / "mango_orchard_showcase.glb"
OUT_FINAL_PNG = SCRIPT_DIR / "mango_orchard_showcase.png"
OUT_PREVIEW_PNG = SCRIPT_DIR / "preview.png"
OUT_MANIFEST = SCRIPT_DIR / "showcase_manifest.json"

SEED = 20261211
SITE_W = 34.0
SITE_H = 28.0
BASE_Z = -1.35
PAD_X, PAD_Y = -10.0, -9.0
TREE_XS = (-10.0, -4.0, 4.0, 10.0)
TREE_YS = (-3.0, 3.0, 9.0)


def smoothstep(edge0: float, edge1: float, value: float) -> float:
    if edge0 == edge1:
        return 0.0
    t = max(0.0, min(1.0, (value - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def raw_height(x: float, y: float) -> float:
    return (
        0.20 * math.sin(x * 0.17 + 0.4)
        + 0.13 * math.cos(y * 0.23 - 0.2)
        + 0.07 * math.sin((x + y) * 0.31)
        + 0.012 * x
    )


PAD_Z = raw_height(PAD_X, PAD_Y)


def terrain_height(x: float, y: float) -> float:
    """停机坪附近局部整平，其余保持轻微起伏。"""
    h = raw_height(x, y)
    distance = math.hypot(x - PAD_X, y - PAD_Y)
    blend = smoothstep(2.5, 4.6, distance)
    return PAD_Z * (1.0 - blend) + h * blend


def reset_scene() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for datablocks in (
        bpy.data.meshes,
        bpy.data.curves,
        bpy.data.materials,
        bpy.data.images,
        bpy.data.lights,
        bpy.data.cameras,
    ):
        for block in list(datablocks):
            if block.users == 0:
                datablocks.remove(block)


def new_collection(name: str) -> bpy.types.Collection:
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    return collection


def move_to_collection(obj: bpy.types.Object, collection: bpy.types.Collection) -> None:
    for old in list(obj.users_collection):
        old.objects.unlink(obj)
    collection.objects.link(obj)


def make_mesh_object(
    name: str,
    vertices,
    faces,
    materials=(),
    uv_per_vertex=None,
    material_indices=None,
    collection=None,
):
    mesh = bpy.data.meshes.new(name + "_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    for material in materials:
        obj.data.materials.append(material)
    if material_indices:
        for polygon, index in zip(mesh.polygons, material_indices):
            polygon.material_index = index
    if uv_per_vertex is not None:
        uv_layer = mesh.uv_layers.new(name="UVMap")
        for polygon in mesh.polygons:
            for loop_index in polygon.loop_indices:
                vertex_index = mesh.loops[loop_index].vertex_index
                uv_layer.data[loop_index].uv = uv_per_vertex[vertex_index]
    return obj


def load_image(path: Path, non_color: bool = False):
    image = bpy.data.images.load(str(path), check_existing=True)
    if non_color:
        image.colorspace_settings.name = "Non-Color"
    return image


def make_pbr_material(asset_id: str, name: str, *, value: float = 1.0, saturation: float = 1.0):
    folder = MATERIAL_ROOT / asset_id
    diff = folder / f"{asset_id}_diff_1k.jpg"
    normal = folder / f"{asset_id}_nor_gl_1k.jpg"
    rough = folder / f"{asset_id}_rough_1k.jpg"
    for path in (diff, normal, rough):
        if not path.is_file():
            raise FileNotFoundError(f"缺少材质贴图：{path}")

    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (650, 0)
    principled = nodes.new("ShaderNodeBsdfPrincipled")
    principled.location = (360, 0)
    principled.inputs["Roughness"].default_value = 0.82
    links.new(principled.outputs["BSDF"], output.inputs["Surface"])

    texcoord = nodes.new("ShaderNodeTexCoord")
    texcoord.location = (-850, 20)

    diff_node = nodes.new("ShaderNodeTexImage")
    diff_node.image = load_image(diff)
    diff_node.location = (-600, 180)
    links.new(texcoord.outputs["UV"], diff_node.inputs["Vector"])

    color_adjust = nodes.new("ShaderNodeHueSaturation")
    color_adjust.location = (-330, 180)
    color_adjust.inputs["Value"].default_value = value
    color_adjust.inputs["Saturation"].default_value = saturation
    links.new(diff_node.outputs["Color"], color_adjust.inputs["Color"])
    links.new(color_adjust.outputs["Color"], principled.inputs["Base Color"])

    rough_node = nodes.new("ShaderNodeTexImage")
    rough_node.image = load_image(rough, non_color=True)
    rough_node.location = (-580, -100)
    links.new(texcoord.outputs["UV"], rough_node.inputs["Vector"])
    links.new(rough_node.outputs["Color"], principled.inputs["Roughness"])

    normal_node = nodes.new("ShaderNodeTexImage")
    normal_node.image = load_image(normal, non_color=True)
    normal_node.location = (-590, -360)
    links.new(texcoord.outputs["UV"], normal_node.inputs["Vector"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    normal_map.location = (-300, -300)
    normal_map.inputs["Strength"].default_value = 0.55
    links.new(normal_node.outputs["Color"], normal_map.inputs["Color"])
    links.new(normal_map.outputs["Normal"], principled.inputs["Normal"])
    return material


def make_simple_material(name: str, color, roughness=0.7, metallic=0.0):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return material


def make_leaf_material(name: str, dark, light):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.78

    texcoord = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 4.8
    noise.inputs["Detail"].default_value = 3.0
    noise.inputs["Roughness"].default_value = 0.65
    links.new(texcoord.outputs["Generated"], noise.inputs["Vector"])
    noise_factor = noise.outputs.get("Factor") or noise.outputs.get("Fac")

    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (*dark, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (*light, 1.0)
    links.new(noise_factor, ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.07
    links.new(noise_factor, bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return material


def build_terrain(collection, grass, soil):
    nx, ny = 69, 57
    vertices = []
    uvs = []
    for iy in range(ny):
        y = -SITE_H / 2 + SITE_H * iy / (ny - 1)
        for ix in range(nx):
            x = -SITE_W / 2 + SITE_W * ix / (nx - 1)
            z = terrain_height(x, y)
            vertices.append((x, y, z))
            uvs.append((x / 5.0, y / 5.0))

    faces = []
    indices = []
    for iy in range(ny - 1):
        for ix in range(nx - 1):
            a = iy * nx + ix
            b = a + 1
            d = (iy + 1) * nx + ix
            c = d + 1
            faces.append((a, b, c, d))
            indices.append(0)

    boundary = []
    boundary.extend(ix for ix in range(nx))
    boundary.extend(iy * nx + nx - 1 for iy in range(1, ny))
    boundary.extend((ny - 1) * nx + ix for ix in range(nx - 2, -1, -1))
    boundary.extend(iy * nx for iy in range(ny - 2, 0, -1))

    bottom_indices = []
    for top_index in boundary:
        x, y, _ = vertices[top_index]
        bottom_indices.append(len(vertices))
        vertices.append((x, y, BASE_Z))
        uvs.append((x / 4.0, y / 4.0))

    for i, top_a in enumerate(boundary):
        j = (i + 1) % len(boundary)
        top_b = boundary[j]
        bottom_a = bottom_indices[i]
        bottom_b = bottom_indices[j]
        faces.append((top_a, bottom_a, bottom_b, top_b))
        indices.append(1)

    faces.append(tuple(reversed(bottom_indices)))
    indices.append(1)
    return make_mesh_object(
        "terrain_cutaway", vertices, faces, (grass, soil), uvs, indices, collection
    )


def build_ribbon(name, x_center, y_min, y_max, width, material, collection,
                 along="y", segments=48, cross_segments=4, offset=0.035):
    vertices, uvs, faces = [], [], []
    for i in range(segments + 1):
        t = i / segments
        for j in range(cross_segments + 1):
            lateral = (j / cross_segments - 0.5) * width
            if along == "y":
                x, y = x_center + lateral, y_min + (y_max - y_min) * t
            else:
                x, y = x_center + (x_center * 0 + 0), y_min + lateral
                # along=x 时 x_center/y_min/y_max 分别解释为起点 x、固定 y、终点 x。
                x = x_center + (y_max - x_center) * t
                y = y_min + lateral
            z = terrain_height(x, y) + offset
            vertices.append((x, y, z))
            uvs.append((x / 4.0, y / 4.0))
    row = cross_segments + 1
    for i in range(segments):
        for j in range(cross_segments):
            a = i * row + j
            b = a + 1
            c = a + row + 1
            d = a + row
            faces.append((a, b, c, d))
    return make_mesh_object(name, vertices, faces, (material,), uvs, collection=collection)


def build_tree_basin(name, x, y, radius, material, collection, segments=40):
    """随地形起伏的近圆形树盘，避免大块矩形裸土的生硬边缘。"""
    vertices = [(x, y, terrain_height(x, y) + 0.029)]
    uvs = [(0.5, 0.5)]
    for i in range(segments):
        angle = 2.0 * math.pi * i / segments
        edge_scale = 1.0 + 0.035 * math.sin(angle * 5.0 + x * 0.7)
        px = x + radius * edge_scale * math.cos(angle)
        py = y + radius * 0.90 * edge_scale * math.sin(angle)
        vertices.append((px, py, terrain_height(px, py) + 0.029))
        uvs.append((0.5 + 0.5 * math.cos(angle), 0.5 + 0.45 * math.sin(angle)))
    faces = []
    for i in range(segments):
        a = 1 + i
        b = 1 + (i + 1) % segments
        faces.append((0, a, b))
    return make_mesh_object(name, vertices, faces, (material,), uvs, collection=collection)


def build_annulus(name, center, radius, width, z, material, collection, segments=80):
    vertices, faces = [], []
    inner = radius - width
    for i in range(segments):
        angle = 2.0 * math.pi * i / segments
        for r in (radius, inner):
            vertices.append((center[0] + r * math.cos(angle),
                             center[1] + r * math.sin(angle), z))
    for i in range(segments):
        j = (i + 1) % segments
        faces.append((2 * i, 2 * j, 2 * j + 1, 2 * i + 1))
    return make_mesh_object(name, vertices, faces, (material,), collection=collection)


def add_box(name, location, dimensions, material, collection, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = dimensions
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(material)
    if bevel > 0:
        modifier = obj.modifiers.new("small_edge_bevel", "BEVEL")
        modifier.width = bevel
        modifier.segments = 2
    move_to_collection(obj, collection)
    return obj


def add_cylinder(name, location, radius, depth, material, collection, vertices=40):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=vertices, radius=radius, depth=depth, location=location
    )
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(material)
    move_to_collection(obj, collection)
    return obj


def cylinder_between(name, start, end, radius, material, collection, vertices=10):
    start, end = Vector(start), Vector(end)
    direction = end - start
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=vertices,
        radius=radius,
        depth=direction.length,
        location=(start + end) * 0.5,
    )
    obj = bpy.context.object
    obj.name = name
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(direction.normalized())
    obj.data.materials.append(material)
    move_to_collection(obj, collection)
    return obj


def join_objects(parts, name, collection):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in parts:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()
    joined = bpy.context.object
    joined.name = name
    move_to_collection(joined, collection)
    return joined


def create_tree_prototype(variant, bark, leaf_materials, fruit_material, collection):
    rng = random.Random(SEED + 100 + variant)
    parts = []

    bpy.ops.mesh.primitive_cone_add(
        vertices=12, radius1=0.22, radius2=0.105, depth=1.55,
        location=(0, 0, 0.775)
    )
    trunk = bpy.context.object
    trunk.name = "trunk"
    trunk.data.materials.append(bark)
    parts.append(trunk)

    branch_ends = [
        (-0.72, -0.20, 2.05),
        (0.68, 0.22, 2.12),
        (0.12, 0.72, 2.18),
    ]
    for i, end in enumerate(branch_ends):
        start = (0.0, 0.0, 1.10 + i * 0.10)
        parts.append(cylinder_between(
            f"branch_{i}", start, end, 0.055, bark, collection, vertices=8
        ))

    cluster_specs = [(0.0, 0.0, 2.82, 1.35, 1.22, 0.95)]
    for i in range(7):
        angle = 2.0 * math.pi * i / 7.0 + variant * 0.31
        radius = 0.83 + rng.uniform(-0.10, 0.12)
        cluster_specs.append((
            radius * math.cos(angle),
            radius * math.sin(angle),
            2.55 + rng.uniform(-0.10, 0.24),
            rng.uniform(0.82, 1.02),
            rng.uniform(0.78, 0.96),
            rng.uniform(0.66, 0.82),
        ))
    cluster_specs.extend([
        (-0.55, -0.42, 2.18, 0.82, 0.74, 0.62),
        (0.58, 0.38, 2.22, 0.78, 0.72, 0.60),
    ])

    for i, (x, y, z, sx, sy, sz) in enumerate(cluster_specs):
        bpy.ops.mesh.primitive_ico_sphere_add(
            subdivisions=2, radius=1.0, location=(x, y, z)
        )
        canopy = bpy.context.object
        canopy.name = f"canopy_lobe_{i}"
        for vertex in canopy.data.vertices:
            factor = rng.uniform(0.94, 1.06)
            vertex.co *= factor
        canopy.scale = (sx, sy, sz)
        canopy.data.materials.append(leaf_materials[(i + variant) % len(leaf_materials)])
        for polygon in canopy.data.polygons:
            polygon.use_smooth = True
        parts.append(canopy)

    for i in range(14):
        angle = 2.0 * math.pi * i / 14.0 + rng.uniform(-0.18, 0.18)
        radius = rng.uniform(1.12, 1.60)
        z = rng.uniform(2.05, 2.95)
        bpy.ops.mesh.primitive_uv_sphere_add(
            segments=8, ring_count=6, radius=1.0,
            location=(radius * math.cos(angle), radius * math.sin(angle), z)
        )
        fruit = bpy.context.object
        fruit.name = f"mango_{i:02d}"
        fruit.scale = (0.085, 0.075, 0.135)
        fruit.rotation_euler = (
            rng.uniform(-0.35, 0.35),
            rng.uniform(-0.35, 0.35),
            angle,
        )
        fruit.data.materials.append(fruit_material)
        for polygon in fruit.data.polygons:
            polygon.use_smooth = True
        parts.append(fruit)

    tree = join_objects(parts, f"mango_tree_variant_{variant + 1}", collection)
    return tree


def create_drone(collection, dark, frame, orange):
    parts = []
    parts.append(add_box("drone_body", (0, 0, 0.36), (0.44, 0.32, 0.16), dark, collection, 0.035))
    parts.append(add_box("drone_top", (0, 0, 0.455), (0.30, 0.21, 0.035), orange, collection, 0.012))

    for i, (x, y) in enumerate(((-0.46, -0.46), (-0.46, 0.46), (0.46, -0.46), (0.46, 0.46))):
        parts.append(cylinder_between(
            f"arm_{i}", (0, 0, 0.34), (x, y, 0.30), 0.032, frame, collection, vertices=8
        ))
        parts.append(add_cylinder(f"motor_{i}", (x, y, 0.31), 0.085, 0.085, dark, collection, 20))
        prop_a = add_box(f"prop_{i}_a", (x, y, 0.365), (0.48, 0.035, 0.012), frame, collection, 0.006)
        prop_a.rotation_euler.z = math.radians(18 + i * 23)
        prop_b = add_box(f"prop_{i}_b", (x, y, 0.367), (0.035, 0.48, 0.012), frame, collection, 0.006)
        prop_b.rotation_euler.z = math.radians(18 + i * 23)
        parts.extend((prop_a, prop_b))
        parts.append(cylinder_between(
            f"leg_{i}", (x * 0.35, y * 0.30, 0.29), (x * 0.48, y * 0.40, 0.08),
            0.018, frame, collection, vertices=6
        ))

    parts.append(add_box("camera_gimbal", (0, -0.08, 0.235), (0.16, 0.14, 0.11), frame, collection, 0.025))
    drone = join_objects(parts, "illustrative_quadcopter", collection)
    drone.location = (PAD_X, PAD_Y, PAD_Z + 0.11)
    drone.rotation_euler.z = math.radians(-18)
    return drone


def point_camera(camera, target):
    direction = Vector(target) - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def setup_lighting_and_camera(studio_collection, light_collection, camera_collection):
    studio_mat = make_simple_material("warm_neutral_studio", (0.69, 0.71, 0.69), 0.88)
    bpy.ops.mesh.primitive_plane_add(size=220, location=(0, 0, BASE_Z - 0.015))
    floor = bpy.context.object
    floor.name = "studio_floor"
    floor.data.materials.append(studio_mat)
    move_to_collection(floor, studio_collection)

    world = bpy.context.scene.world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.62, 0.73, 0.84, 1.0)
    background.inputs["Strength"].default_value = 0.42

    sun_data = bpy.data.lights.new("late_afternoon_sun", type="SUN")
    sun_data.energy = 2.35
    sun_data.angle = math.radians(8.0)
    sun = bpy.data.objects.new("late_afternoon_sun", sun_data)
    light_collection.objects.link(sun)
    sun.rotation_euler = (math.radians(28), math.radians(-24), math.radians(-38))

    area_data = bpy.data.lights.new("soft_fill", type="AREA")
    area_data.energy = 850
    area_data.shape = "DISK"
    area_data.size = 18
    area = bpy.data.objects.new("soft_fill", area_data)
    light_collection.objects.link(area)
    area.location = (-12, -18, 22)
    area.rotation_euler = (math.radians(24), 0, math.radians(-18))

    camera_data = bpy.data.cameras.new("showcase_camera")
    camera = bpy.data.objects.new("showcase_camera", camera_data)
    camera_collection.objects.link(camera)
    camera.location = (31.0, -39.0, 35.0)
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 50.0
    camera_data.lens = 50
    camera_data.sensor_width = 36
    camera_data.clip_start = 0.1
    camera_data.clip_end = 400
    point_camera(camera, (0.0, 0.0, 0.4))
    bpy.context.scene.camera = camera


def configure_render(preview: bool):
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1100 if preview else 1800
    scene.render.resolution_y = 850 if preview else 1400
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    scene.render.filepath = str(OUT_PREVIEW_PNG if preview else OUT_FINAL_PNG)
    scene.eevee.taa_render_samples = 24 if preview else 64
    scene.render.threads_mode = "AUTO"
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass
    scene.view_settings.exposure = 0.0
    scene.render.image_settings.color_depth = "8"


def export_glb(collection):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in collection.objects:
        if obj.type in {"MESH", "EMPTY"}:
            obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(OUT_GLB),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_image_format="AUTO",
        export_materials="EXPORT",
        export_cameras=False,
        export_lights=False,
    )


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(argv)

    random.seed(SEED)
    reset_scene()
    scene = bpy.context.scene
    scene.name = "Mango Orchard Showcase"
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "METERS"

    orchard = new_collection("01_ORCHARD")
    studio = new_collection("02_STUDIO")
    lights = new_collection("03_LIGHTS")
    cameras = new_collection("04_CAMERAS")

    grass = make_pbr_material("grass_ground", "CC0_Grass_Ground", value=1.04, saturation=1.10)
    soil = make_pbr_material("farm_soil", "CC0_Farm_Soil", value=1.08)
    road = make_pbr_material("farm_soil", "CC0_Farm_Soil_Road", value=1.22, saturation=0.92)
    bark = make_pbr_material("bark_brown_01", "CC0_Mango_Trunk_Bark")

    leaf_a = make_leaf_material("Mango_Leaf_Deep", (0.045, 0.13, 0.035), (0.15, 0.29, 0.085))
    leaf_b = make_leaf_material("Mango_Leaf_Green", (0.065, 0.17, 0.045), (0.21, 0.34, 0.105))
    leaf_c = make_leaf_material("Mango_Leaf_Young", (0.105, 0.20, 0.055), (0.29, 0.39, 0.13))
    fruit = make_simple_material("Mango_Fruit_YellowGreen", (0.55, 0.62, 0.16), 0.56)
    concrete = make_simple_material("Helipad_Warm_Concrete", (0.52, 0.55, 0.53), 0.84)
    marking = make_simple_material("Helipad_White_Marking", (0.88, 0.90, 0.84), 0.72)
    track_mat = make_simple_material("Compacted_Wheel_Tracks", (0.075, 0.052, 0.034), 0.94)
    drone_dark = make_simple_material("Drone_Carbon_Dark", (0.035, 0.045, 0.052), 0.48, 0.15)
    drone_frame = make_simple_material("Drone_Frame_Gray", (0.19, 0.22, 0.23), 0.55, 0.25)
    orange = make_simple_material("Project_Accent_Orange", (0.90, 0.34, 0.075), 0.48)

    build_terrain(orchard, grass, soil)

    build_ribbon("central_service_road", 0.0, -14.0, 14.0, 2.35, road, orchard,
                 segments=56, cross_segments=4, offset=0.032)
    for index, x in enumerate((-0.64, 0.64)):
        build_ribbon(f"wheel_track_{index + 1}", x, -14.0, 14.0, 0.24, track_mat, orchard,
                     segments=56, cross_segments=1, offset=0.041)
    build_ribbon("pad_access_path", -16.0, PAD_Y, -1.15, 1.75, road, orchard,
                 along="x", segments=36, cross_segments=3, offset=0.034)

    pad_top = PAD_Z + 0.105
    add_cylinder("helipad_base", (PAD_X, PAD_Y, PAD_Z + 0.04), 2.15, 0.13,
                 concrete, orchard, vertices=80)
    build_annulus("helipad_ring", (PAD_X, PAD_Y), 1.82, 0.10, pad_top + 0.009,
                  marking, orchard)
    add_box("helipad_H_left", (PAD_X - 0.48, PAD_Y, pad_top + 0.012),
            (0.17, 1.55, 0.018), marking, orchard)
    add_box("helipad_H_right", (PAD_X + 0.48, PAD_Y, pad_top + 0.012),
            (0.17, 1.55, 0.018), marking, orchard)
    add_box("helipad_H_cross", (PAD_X, PAD_Y, pad_top + 0.013),
            (1.12, 0.17, 0.018), marking, orchard)

    prototypes = [
        create_tree_prototype(i, bark, (leaf_a, leaf_b, leaf_c), fruit, orchard)
        for i in range(3)
    ]

    tree_records = []
    tree_index = 0
    for row, y in enumerate(TREE_YS):
        for col, x in enumerate(TREE_XS):
            tree_index += 1
            variant = (row + col) % len(prototypes)
            if tree_index <= len(prototypes):
                tree = prototypes[tree_index - 1]
            else:
                tree = bpy.data.objects.new(
                    f"mango_tree_{tree_index:02d}", prototypes[variant].data
                )
                orchard.objects.link(tree)
            tree.name = f"mango_tree_{tree_index:02d}"
            jitter_x = random.uniform(-0.10, 0.10)
            jitter_y = random.uniform(-0.12, 0.12)
            px, py = x + jitter_x, y + jitter_y
            build_tree_basin(
                f"tree_basin_{tree_index:02d}", px, py,
                1.43 + random.uniform(-0.06, 0.08), soil, orchard
            )
            tree.location = (px, py, terrain_height(px, py) + 0.025)
            tree.rotation_euler.z = random.uniform(0.0, 2.0 * math.pi)
            scale = random.uniform(0.93, 1.06)
            tree.scale = (scale, scale, random.uniform(0.96, 1.07))
            tree_records.append({
                "display_id": f"SHOW-T{tree_index:02d}",
                "x_m": round(px, 3), "y_m": round(py, 3),
                "z_m": round(tree.location.z, 3),
                "variant": variant + 1,
                "note": "仅展示位置，不是项目株级属性表或真实地块坐标",
            })

    create_drone(orchard, drone_dark, drone_frame, orange)
    setup_lighting_and_camera(studio, lights, cameras)
    configure_render(args.preview)

    credit_text = bpy.data.texts.new("ASSET_CREDITS_AND_SCOPE")
    credit_text.write(json.dumps({
        "scope": "程序化静态展示样地；非真实 DEM、非真实果园复刻、非仿真结果。",
        "seed": SEED,
        "texture_assets": {
            aid: {
                "source": f"https://polyhaven.com/a/{aid}",
                "license": "CC0 1.0 Universal",
                "resolution": "1024x1024",
            } for aid in ("grass_ground", "farm_soil", "bark_brown_01")
        },
        "geometry": "Blender 程序化低模；树木为展示模型，不是单木分割或真实冠层测量结果。",
    }, ensure_ascii=False, indent=2))

    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_BLEND))
    export_glb(orchard)

    mesh_objects = [obj for obj in orchard.objects if obj.type == "MESH"]
    polygon_count = sum(len(obj.data.polygons) for obj in mesh_objects)
    manifest = {
        "generated_by": "Blender Python / bpy",
        "blender_version": bpy.app.version_string,
        "seed": SEED,
        "site_size_m": [SITE_W, SITE_H],
        "display_tree_count": len(TREE_XS) * len(TREE_YS),
        "mesh_object_count": len(mesh_objects),
        "polygon_count_before_export_modifiers": polygon_count,
        "coordinate_note": "局部展示坐标，不是 UTM/EPSG:32647，也未与真实起飞点配准。",
        "simulation_connected": False,
        "true_dem_used": False,
        "outputs": {
            "blend": OUT_BLEND.name,
            "glb": OUT_GLB.name,
            "render": OUT_PREVIEW_PNG.name if args.preview else OUT_FINAL_PNG.name,
        },
        "trees": tree_records,
        "texture_source_manifest": "../assets/materials/polyhaven_sources.json",
    }
    OUT_MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SHOWCASE_BUILD_OK", json.dumps({
        "trees": manifest["display_tree_count"],
        "polygons": polygon_count,
        "blend": str(OUT_BLEND),
        "glb": str(OUT_GLB),
    }, ensure_ascii=False), flush=True)

    if not args.no_render:
        bpy.ops.render.render(write_still=True)
        print("RENDER_OK", bpy.context.scene.render.filepath, flush=True)


if __name__ == "__main__":
    main()
