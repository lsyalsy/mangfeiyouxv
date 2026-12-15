#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Crop the mountain around the miniature orchard, recentre at the pad, add grass.

Sizes confirmed by the user are preserved. Output: mountain_orchard_ground.blend.
No collision or Gazebo export is generated here.
"""
import json
import math
import random
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parent
SOURCE = OUT / "mountain_orchard_real_mango.blend"
TARGET = OUT / "mountain_orchard_ground.blend"
GRASS_BLEND = Path(r"D:\ExperimentTRAE\芒飞有序\3D资源\Blend\grass.blend")
DRY_GROUND_BLEND = Path(r"D:\ExperimentTRAE\芒飞有序\3D资源\Blend\rough_dry_short_grass_soil.blend")
DRY_MATERIAL = "Dry_Short_Grass_Soil_PBR"
CROP = (-10.0, 10.0, -8.0, 8.0)  # 20×16 m：布局间距与树高同步缩至1/5
RNG = random.Random(20261213)


def mesh_bounds(objects):
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        points.extend(ev.matrix_world @ v.co for v in mesh.vertices)
        ev.to_mesh_clear()
    if not points:
        raise RuntimeError("空包围盒")
    return (Vector(tuple(min(p[i] for p in points) for i in range(3))),
            Vector(tuple(max(p[i] for p in points) for i in range(3))))


def world_vertices(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    coords = [ev.matrix_world @ v.co for v in mesh.vertices]
    polygons = [tuple(p.vertices) for p in mesh.polygons]
    uv_layer = mesh.uv_layers.active
    loops_uv = None
    if uv_layer:
        loops_uv = [tuple(uv_layer.data[i].uv) for i in range(len(uv_layer.data))]
        poly_loops = [tuple(p.loop_indices) for p in mesh.polygons]
    else:
        poly_loops = None
    ev.to_mesh_clear()
    return coords, polygons, loops_uv, poly_loops


def ground_hit(x, y):
    hit, loc, normal, index, obj, matrix = bpy.context.scene.ray_cast(
        bpy.context.evaluated_depsgraph_get(), Vector((x, y, 500)),
        Vector((0, 0, -1)), distance=700)
    return (loc, normal) if hit else (None, None)


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def configure_dry_ground():
    mat = bpy.data.materials.get(DRY_MATERIAL)
    if not mat or not mat.use_nodes:
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    images = [n for n in nodes if n.type == "TEX_IMAGE"]
    for image_node in images:
        if not image_node.inputs["Vector"].is_linked:
            mapping = nodes.new("ShaderNodeMapping")
            coord = nodes.new("ShaderNodeTexCoord")
            mapping.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
            links.new(coord.outputs["UV"], mapping.inputs["Vector"])
            links.new(mapping.outputs["Vector"], image_node.inputs["Vector"])
        else:
            source = image_node.inputs["Vector"].links[0].from_node
            if source.type == "MAPPING":
                source.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
    bsdf = nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Roughness"].default_value = 0.9
        if bsdf.inputs["Base Color"].is_linked:
            source = bsdf.inputs["Base Color"].links[0].from_node
            if source.type == "TEX_IMAGE":
                tint = nodes.new("ShaderNodeHueSaturation")
                tint.inputs["Saturation"].default_value = 0.82
                tint.inputs["Value"].default_value = 0.86
                links.new(source.outputs["Color"], tint.inputs["Color"])
                links.new(tint.outputs["Color"], bsdf.inputs["Base Color"])


def append_grass_assets():
    names = ["Grass_Reeds_LOD0_Grass_Reeds_0", "Grass_Reeds_LOD0_GrassBase_0"]
    with bpy.data.libraries.load(str(GRASS_BLEND), link=False) as (data_from, data_to):
        missing = [n for n in names if n not in data_from.objects]
        if missing:
            raise RuntimeError(f"草模型缺少: {missing}")
        data_to.objects = names
    result = {}
    for obj in data_to.objects:
        bpy.context.scene.collection.objects.link(obj)
        result["reeds" if "Reeds_0" in obj.name else "base"] = obj
    return result


def make_simple_grass():
    vertices, faces, colors = [], [], []
    for clump in range(1100):
        x, y = RNG.uniform(-30, 30), RNG.uniform(-24, 24)
        if x * x + y * y < 1.15 ** 2:
            continue
        hit, normal = ground_hit(x, y)
        if hit is None or normal.z < 0.80:
            continue
        # Local coordinates after scene recentring; ground_hit is called before recentring.
        h = RNG.uniform(0.035, 0.095)
        w = RNG.uniform(0.004, 0.009)
        tint = RNG.uniform(0.75, 1.15)
        for blade in range(3):
            yaw = RNG.uniform(0, math.tau)
            side = Vector((-math.sin(yaw), math.cos(yaw), 0))
            forward = Vector((math.cos(yaw), math.sin(yaw), 0))
            root = Vector((x, y, hit.z + 0.008))
            mid = root + Vector((0, 0, h * 0.55)) + forward * 0.012
            tip = root + Vector((0, 0, h)) + forward * 0.035
            idx = len(vertices)
            vertices.extend([root - side * w, root + side * w,
                             mid - side * w * 0.5, mid + side * w * 0.5, tip])
            colors.extend([(0.12 * tint, 0.19 * tint, 0.045 * tint, 1)] * 4)
            colors.append((0.24 * tint, 0.32 * tint, 0.08 * tint, 1))
            faces.extend([(idx, idx + 1, idx + 3, idx + 2),
                          (idx + 2, idx + 3, idx + 4)])
    mesh = bpy.data.meshes.new("mixed_short_grass_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    attr = mesh.color_attributes.new("grass_color", "FLOAT_COLOR", "POINT")
    for i, color in enumerate(colors):
        attr.data[i].color = color
    mat = bpy.data.materials.new("Mixed_Short_Grass_VertexColor")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.9
    vcol = nodes.new("ShaderNodeVertexColor")
    vcol.layer_name = "grass_color"
    links.new(vcol.outputs["Color"], bsdf.inputs["Base Color"])
    obj = bpy.data.objects.new("mixed_short_grass_1100", mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj, len(vertices)


def clip_to_rectangle(vertices, faces, bounds):
    xmin, xmax, ymin, ymax = bounds

    def clip(poly, axis, value, keep_greater):
        if not poly:
            return []
        result = []
        previous = poly[-1]
        previous_inside = previous[axis] >= value if keep_greater else previous[axis] <= value
        for current in poly:
            current_inside = current[axis] >= value if keep_greater else current[axis] <= value
            if current_inside != previous_inside:
                denominator = current[axis] - previous[axis]
                t = (value - previous[axis]) / denominator
                result.append(previous.lerp(current, t))
            if current_inside:
                result.append(current)
            previous, previous_inside = current, current_inside
        return result

    clipped_vertices, clipped_faces = [], []
    for face in faces:
        poly = [Vector(vertices[i]) for i in face]
        for axis, value, greater in ((0, xmin, True), (0, xmax, False),
                                     (1, ymin, True), (1, ymax, False)):
            poly = clip(poly, axis, value, greater)
            if not poly:
                break
        if len(poly) < 3:
            continue
        start = len(clipped_vertices)
        clipped_vertices.extend(tuple(p) for p in poly)
        clipped_faces.append(tuple(range(start, start + len(poly))))
    return clipped_vertices, clipped_faces


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 16

    pad = bpy.data.objects["pad"]
    pad_low, pad_high = mesh_bounds([pad])
    pad_center = (pad_low + pad_high) * 0.5
    origin = Vector((pad_center.x, pad_center.y, pad_low.z))
    print("ORIGIN_WORLD", list(origin), flush=True)

    # Tag assemblies, then clear parenting while preserving world transforms.
    # This lets us move each complete tree without double-applying group transforms.
    for index in range(1, 6):
        root = bpy.data.objects.get(f"tree_{index:02d}")
        if root:
            for part in [root, *root.children_recursive]:
                part["layout_group"] = f"tree_{index:02d}"
    for obj in scene.objects:
        if obj == pad or obj.name.startswith("drone"):
            obj["layout_group"] = "drone" if obj.name.startswith("drone") else "pad"
    bpy.ops.object.select_all(action="DESELECT")
    for obj in list(scene.objects):
        if obj.parent:
            world = obj.matrix_world.copy()
            obj.parent = None
            obj.matrix_world = world
    bpy.context.view_layer.update()

    # Get world-space terrain data before deleting the rest of the mountain.
    mountain_meshes = [o for o in scene.objects if o.type == "MESH" and
                       any(o.name.startswith(f"Object_{i}") for i in (2, 10, 12, 13, 14, 16, 18, 20, 22, 24, 26, 27, 29, 31, 33, 34, 35, 37, 4, 6, 8))
                       and o.data.materials and o.data.materials[0]
                       and o.data.materials[0].name == "material_0"]
    # The mountain uses material_0; mango meshes have foliage/fruit/bark names.
    mountain_meshes = [o for o in scene.objects if o.type == "MESH" and
                       any(m and m.name.startswith("material_0") for m in o.data.materials)]
    if not mountain_meshes:
        raise RuntimeError("未找到山体网格")
    print("MOUNTAIN_PARTS", len(mountain_meshes), flush=True)

    xmin, xmax, ymin, ymax = CROP
    new_vertices, new_faces, new_uvs = [], [], []
    vertex_map = {}
    for obj in mountain_meshes:
        coords, polygons, loops_uv, poly_loops = world_vertices(obj)
        local_map = {}
        for face_index, poly in enumerate(polygons):
            center = sum((coords[i] for i in poly), Vector()) / len(poly)
            rx, ry = center.x - origin.x, center.y - origin.y
            if not (xmin - 8 <= rx <= xmax + 8 and ymin - 8 <= ry <= ymax + 8):
                continue
            face = []
            for corner_index, vertex_index in enumerate(poly):
                key = (obj.name, vertex_index)
                if key not in local_map:
                    p = coords[vertex_index] - origin
                    local_map[key] = len(new_vertices)
                    new_vertices.append(tuple(p))
                    if loops_uv and poly_loops:
                        new_uvs.append(loops_uv[poly_loops[face_index][corner_index]])
                    else:
                        new_uvs.append((0, 0))
                face.append(local_map[key])
            new_faces.append(tuple(face))

    new_vertices, new_faces = clip_to_rectangle(new_vertices, new_faces, CROP)
    mesh = bpy.data.meshes.new("orchard_cropped_terrain_mesh")
    mesh.from_pydata(new_vertices, [], new_faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        p = mesh.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = ((p.x + 10.0) / 2.5, (p.y + 8.0) / 2.5)
    terrain = bpy.data.objects.new("terrain_cropped_20x16", mesh)
    scene.collection.objects.link(terrain)
    if DRY_MATERIAL not in bpy.data.materials:
        with bpy.data.libraries.load(str(DRY_GROUND_BLEND), link=False) as (data_from, data_to):
            data_to.materials = ["initialShadingGroup"]
        dry = bpy.data.materials.get("initialShadingGroup")
        if dry:
            dry.name = DRY_MATERIAL
    configure_dry_ground()
    if DRY_MATERIAL in bpy.data.materials:
        mesh.materials.append(bpy.data.materials[DRY_MATERIAL])
    elif mountain_meshes[0].data.materials:
        mesh.materials.append(mountain_meshes[0].data.materials[0])

    # Remove the original full mountain and all now-unused parent empties.
    for obj in mountain_meshes:
        bpy.data.objects.remove(obj, do_unlink=True)
    for obj in list(bpy.data.objects):
        if obj.type == "EMPTY" and not obj.children and obj.name.startswith(("Object", "root", "GLTF", "Sketchfab")):
            bpy.data.objects.remove(obj, do_unlink=True)

    # Terrain-only acceleration structure for tree and grass ground queries.
    terrain_bvh = BVHTree.FromPolygons(
        [v.co.copy() for v in terrain.data.vertices],
        [list(p.vertices) for p in terrain.data.polygons])

    # Recentre all detached objects, then scale each tree's layout offset uniformly.
    translation = __import__("mathutils").Matrix.Translation(-origin)
    for obj in list(scene.objects):
        if obj != terrain:
            obj.matrix_world = translation @ obj.matrix_world
    bpy.context.view_layer.update()
    for index in range(1, 6):
        group = f"tree_{index:02d}"
        parts = [o for o in scene.objects if o.get("layout_group") == group]
        if not parts:
            continue
        low, high = mesh_bounds(parts)
        center = (low + high) * 0.5
        dx, dy = center.x * -0.8, center.y * -0.8
        for obj in parts:
            obj.location.x += dx
            obj.location.y += dy
        bpy.context.view_layer.update()
        low, high = mesh_bounds(parts)
        tree_ground, tree_normal, tree_face, tree_distance = terrain_bvh.ray_cast(
            Vector(((low.x + high.x) / 2, (low.y + high.y) / 2, 100)),
            Vector((0, 0, -1)), 300)
        dz = (tree_ground.z - 0.012) - low.z if tree_ground is not None else -low.z
        for obj in parts:
            obj.location.z += dz
        bpy.context.view_layer.update()
    bpy.context.view_layer.update()
    scene.cursor.location = (0, 0, 0)

    # Ground queries never include tree crowns or grass.
    def local_ground(x, y):
        loc, normal, index, distance = terrain_bvh.ray_cast(
            Vector((x, y, 100)), Vector((0, 0, -1)), 300)
        return (loc, normal) if loc is not None else (None, None)

    # Append and scale the two real grass types. Their origins are normalized by bounds.
    grass = append_grass_assets()
    templates = {}
    for kind, obj in grass.items():
        low, high = mesh_bounds([obj])
        size = high - low
        target_h = 0.16 if kind == "reeds" else 0.025
        factor = target_h / max(size.z, 1e-5)
        obj.scale = (factor, factor, factor)
        bpy.context.view_layer.update()
        low, high = mesh_bounds([obj])
        # Put origin at XY center and bottom without changing world location yet.
        obj.location.x -= (low.x + high.x) / 2
        obj.location.y -= (low.y + high.y) / 2
        obj.location.z -= low.z
        bpy.context.view_layer.update()
        obj.hide_render = True
        obj.hide_viewport = True
        templates[kind] = obj

    grass_collection = bpy.data.collections.new("04_GRASS_LINKED")
    scene.collection.children.link(grass_collection)

    def clone_grass(source, index, x, y, z, scale, yaw):
        new = source.copy()
        new.data = source.data
        new.hide_render = False
        new.hide_viewport = False
        grass_collection.objects.link(new)
        new.location = (x, y, z)
        new.scale = tuple(v * scale for v in source.scale)
        new.rotation_euler.z = yaw
        new.name = f"{source.name.split('_LOD')[0]}_{index:03d}"
        return new

    counts = {"reeds": 0, "base": 0}
    for kind, target_count, xrange, yrange in [
        ("base", 90, (-9, 9), (-7, 7)),
        ("reeds", 55, (-9.5, 9.5), (-7.5, 7.5)),
    ]:
        for attempt in range(target_count * 12):
            if counts[kind] >= target_count:
                break
            x, y = RNG.uniform(*xrange), RNG.uniform(*yrange)
            if x * x + y * y < 1.45 ** 2:
                continue
            # Keep the five tree trunks clear.
            blocked = False
            for index in range(1, 6):
                tree = bpy.data.objects.get(f"tree_{index:02d}")
                if tree:
                    tx, ty = tree.location.x, tree.location.y
                    if (x - tx) ** 2 + (y - ty) ** 2 < 0.55 ** 2:
                        blocked = True
                        break
            if blocked:
                continue
            hit, normal = local_ground(x, y)
            if hit is None or normal.z < 0.76:
                continue
            scale = RNG.uniform(0.72, 1.30)
            clone_grass(templates[kind], counts[kind], x, y, hit.z - 0.012,
                        scale, RNG.uniform(0, math.tau))
            counts[kind] += 1

    simple_grass, grass_vertices = make_simple_grass() if False else (None, 0)
    # make_simple_grass uses pre-recentre world coordinates; implement local version inline below.
    verts, faces, colors = [], [], []
    accepted = 0
    for clump in range(1200):
        x, y = RNG.uniform(-9.5, 9.5), RNG.uniform(-7.5, 7.5)
        if x * x + y * y < 1.25 ** 2:
            continue
        hit, normal = local_ground(x, y)
        if hit is None or normal.z < 0.80:
            continue
        accepted += 1
        h, w = RNG.uniform(0.035, 0.095), RNG.uniform(0.004, 0.009)
        tint = RNG.uniform(0.75, 1.15)
        for blade in range(3):
            yaw = RNG.uniform(0, math.tau)
            side = Vector((-math.sin(yaw), math.cos(yaw), 0))
            forward = Vector((math.cos(yaw), math.sin(yaw), 0))
            root = Vector((x, y, hit.z + 0.008))
            mid = root + Vector((0, 0, h * 0.55)) + forward * 0.012
            tip = root + Vector((0, 0, h)) + forward * 0.035
            idx = len(verts)
            verts.extend([root - side * w, root + side * w,
                          mid - side * w * 0.5, mid + side * w * 0.5, tip])
            colors.extend([(0.12 * tint, 0.19 * tint, 0.045 * tint, 1)] * 4)
            colors.append((0.24 * tint, 0.32 * tint, 0.08 * tint, 1))
            faces.extend([(idx, idx + 1, idx + 3, idx + 2),
                          (idx + 2, idx + 3, idx + 4)])
    mesh_grass = bpy.data.meshes.new("mixed_short_grass_mesh")
    mesh_grass.from_pydata(verts, [], faces)
    mesh_grass.update()
    attr = mesh_grass.color_attributes.new("grass_color", "FLOAT_COLOR", "POINT")
    for i, color in enumerate(colors):
        attr.data[i].color = color
    mat = bpy.data.materials.new("Mixed_Short_Grass_VertexColor")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.9
    vcol = mat.node_tree.nodes.new("ShaderNodeVertexColor")
    vcol.layer_name = "grass_color"
    mat.node_tree.links.new(vcol.outputs["Color"], bsdf.inputs["Base Color"])
    grass_obj = bpy.data.objects.new("mixed_short_grass", mesh_grass)
    grass_collection.objects.link(grass_obj)

    # Cameras: use local coordinates after recentring.
    target = Vector((-1.6, -0.6, 0.25))
    cam_data = bpy.data.cameras.new("ground_orchard_camera")
    cam = bpy.data.objects.new("ground_orchard_camera", cam_data)
    scene.collection.objects.link(cam)
    cam.location = target + Vector((8, -11, 8))
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 15
    cam_data.clip_start = 0.02
    cam_data.clip_end = 2000
    point_at(cam, target)
    scene.camera = cam
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / "10_ground_orchard_preview.png")
    bpy.ops.render.render(write_still=True)

    # Top view shows crop boundaries and origin/pad relationship.
    top_data = bpy.data.cameras.new("ground_top_camera")
    top = bpy.data.objects.new("ground_top_camera", top_data)
    scene.collection.objects.link(top)
    top.location = (0, 0, 100)
    top_data.type = "ORTHO"
    top_data.ortho_scale = 24
    top_data.clip_end = 500
    point_at(top, (0, 0, 0))
    scene.camera = top
    scene.render.resolution_x = 1000
    scene.render.resolution_y = 850
    scene.render.filepath = str(OUT / "11_ground_top_preview.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = cam

    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.region_3d.view_perspective = "CAMERA"
                sp.shading.type = "MATERIAL"
                sp.clip_start = 0.02
                sp.clip_end = 2000
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))

    report = {
        "origin": "停机坪包围盒XY中心、原停机坪底部；场景坐标(0,0,0)",
        "crop_bounds_relative_to_pad_m": list(CROP),
        "terrain_vertices": len(new_vertices),
        "terrain_faces": len(new_faces),
        "grass_linked_counts": counts,
        "simple_grass_clumps": accepted,
        "tree_heights_m": {f"tree_{i:02d}": bpy.data.objects[f"tree_{i:02d}"].get("display_height_m") for i in range(1, 6)},
        "license_note": "grass.glb为Sketchfab Standard，仅本地使用，不再分发修改版；干草地材质CC-BY-4.0",
        "collision": "未生成；裁切地形仅视觉",
    }
    (OUT / "ground_crop_manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("GROUND_DONE", json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
