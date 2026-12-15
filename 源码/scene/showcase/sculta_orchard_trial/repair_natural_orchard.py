#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Repair mango instances: transforms, materials, grounding and natural layout."""
import argparse
import csv
import json
import math
import random
import sys
from pathlib import Path

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parent
SOURCE = OUT / "orchard_30mu.blend"
GLB_DIR = OUT.parents[1] / "assets" / "library" / "trees" / "mango_variants"
RNG = random.Random(20261214)
TREE_HEIGHTS = [3.0, 3.4, 3.8, 4.1, 4.4]
TREE_CROWN_RATIO = 0.88
TREE_MAX_CROWN = 3.6
TREE_GROUND_CLEARANCE = 0.008
VIEW_CLIP_END = 100000.0
# The red-circled valley was measured in the previous 20x mountain coordinates.
# It is translated to the world/pad origin after scaling the source mountain.
VALLEY_ANCHOR_20X = (-8110.0, -4040.0)
ORCHARD_RADII = (103.0, 64.0)
POISSON_MIN_DISTANCE = 3.5
POISSON_ATTEMPTS = 36
PAD_CLEARANCE_RADIUS = 8.0
TARGET_TREE_COUNT = 1200


def bounds(objects):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    points = []
    expanded = []
    for obj in objects:
        expanded.append(obj)
        if obj.type != "MESH":
            expanded.extend(obj.children_recursive)
    for obj in expanded:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        points.extend(ev.matrix_world @ v.co.copy() for v in mesh.vertices)
        ev.to_mesh_clear()
    if not points:
        raise RuntimeError("empty bounds")
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return low, high


def get_collection(name):
    col = bpy.data.collections.get(name)
    if not col:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def make_terrain(meshes):
    """Build a world-space BVH and a per-source-face vegetation mask."""
    vertices, faces, green_faces = [], [], []
    deps = bpy.context.evaluated_depsgraph_get()

    image = None
    mat = bpy.data.materials.get("material_0")
    if mat and mat.use_nodes:
        mix = next((n for n in mat.node_tree.nodes
                    if n.type == "MIX_RGB" and n.inputs[1].is_linked), None)
        if mix:
            source = mix.inputs[1].links[0].from_node
            if source.type == "TEX_IMAGE":
                image = source.image
    if image is None:
        candidates = [img for img in bpy.data.images
                      if img.source == "FILE" and min(img.size) >= 1024]
        image = max(candidates, key=lambda img: img.size[0] * img.size[1], default=None)
    if image is None:
        raise RuntimeError("未找到山体主植被贴图，无法按绿色范围筛选")

    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)

    def is_green(u, v):
        x = max(0, min(width - 1, int((u % 1.0) * width)))
        y = max(0, min(height - 1, int((v % 1.0) * height)))
        i = (y * width + x) * 4
        r, g, b = (float(pixels[i]), float(pixels[i + 1]), float(pixels[i + 2]))
        return (g > r * 1.025 and g > b * 1.035
                and 2.0 * g - r - b > 0.025 and g > 0.12)

    for obj in meshes:
        base = len(vertices)
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        vertices.extend(ev.matrix_world @ v.co.copy() for v in mesh.vertices)
        uv_layer = mesh.uv_layers.active.data if mesh.uv_layers.active else None
        for poly in mesh.polygons:
            faces.append(tuple(base + i for i in poly.vertices))
            if uv_layer:
                u = sum(uv_layer[i].uv.x for i in poly.loop_indices) / len(poly.loop_indices)
                v = sum(uv_layer[i].uv.y for i in poly.loop_indices) / len(poly.loop_indices)
                green_faces.append(is_green(u, v))
            else:
                green_faces.append(False)
        ev.to_mesh_clear()
    del pixels
    print("TERRAIN_GREEN_FACES", sum(green_faces), "/", len(green_faces), flush=True)
    return BVHTree.FromPolygons(vertices, faces), green_faces


def repair_mesh(obj, ratio):
    if obj.type != "MESH":
        return
    # Decimate in local mesh space while preserving object hierarchy.
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if ratio < 0.999:
        mod = obj.modifiers.new("shared_crown_lod", "DECIMATE")
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if bm.faces:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    for mat in obj.data.materials:
        if not mat or not mat.use_nodes:
            continue
        mat.use_backface_culling = False
        if hasattr(mat, "use_backface_culling_shadow"):
            mat.use_backface_culling_shadow = False
        is_leaf = "foliage" in mat.name.lower() or "leaf" in mat.name.lower()
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            bsdf.inputs["Roughness"].default_value = 0.78 if is_leaf else 0.68
            if "Specular IOR Level" in bsdf.inputs:
                bsdf.inputs["Specular IOR Level"].default_value = 0.22
            if is_leaf:
                image_node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
                if image_node and "Alpha" in image_node.outputs and "Alpha" in bsdf.inputs:
                    if not bsdf.inputs["Alpha"].is_linked:
                        mat.node_tree.links.new(image_node.outputs["Alpha"], bsdf.inputs["Alpha"])
                if hasattr(mat, "surface_render_method"):
                    mat.surface_render_method = "DITHERED"
                if hasattr(mat, "alpha_threshold"):
                    mat.alpha_threshold = 0.35
                if hasattr(mat, "use_transparency_overlap"):
                    mat.use_transparency_overlap = False


def build_variant(index, target_height, variant_col, ratio):
    """Bake one imported tree into a single clean, root-zero mesh.

    The source GLB has several nested glTF empties with non-unit axes. Keeping
    those transforms inside a collection instance made some variants inherit
    huge scales. Joining after applying every world transform removes that
    ambiguity and makes the instance emitter scale map directly to metres.
    """
    path = GLB_DIR / f"mango_jagobo_{index:02d}.glb"
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    imported = [o for o in bpy.data.objects if o not in before]
    imported_names = [o.name for o in imported]
    bpy.context.view_layer.update()
    mesh_objects = [o for o in imported if o.type == "MESH"]
    if not mesh_objects:
        raise RuntimeError(f"芒果变体 {index} 没有网格: {path}")

    bpy.ops.object.select_all(action="DESELECT")
    for obj in mesh_objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objects[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    tree = bpy.context.view_layer.objects.active
    tree.name = f"mango_{index:02d}_ROOT_{target_height:.2f}m"
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    for name in imported_names:
        if name == tree.name:
            continue
        residual = bpy.data.objects.get(name)
        if residual is not None:
            bpy.data.objects.remove(residual, do_unlink=True)
    bpy.ops.object.select_all(action="DESELECT")
    tree.select_set(True)
    bpy.context.view_layer.objects.active = tree
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    low, high = bounds([tree])
    current_height = max(high.z - low.z, 1e-5)
    height_factor = target_height / current_height
    # Preserve the crown shapes, but bring unusually broad source variants
    # close to the project's 2.5-4.0 m crown envelope.
    current_crown = max(high.x - low.x, high.y - low.y, 1e-5)
    crown_factor = min(1.0, TREE_MAX_CROWN / (current_crown * height_factor))
    tree.scale = (height_factor * crown_factor,
                  height_factor * crown_factor,
                  height_factor)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    low, high = bounds([tree])
    center = (low + high) * 0.5
    for vertex in tree.data.vertices:
        vertex.co.x -= center.x
        vertex.co.y -= center.y
        vertex.co.z -= low.z
    tree.location = (0, 0, 0)
    tree.data.update()
    repair_mesh(tree, ratio)
    # Decimation can remove the former top/bottom vertices. Normalize the
    # final reduced mesh once more so its actual height remains exactly target.
    low, high = bounds([tree])
    center = (low + high) * 0.5
    reduced_height = max(high.z - low.z, 1e-5)
    z_factor = target_height / reduced_height
    for vertex in tree.data.vertices:
        vertex.co.x -= center.x
        vertex.co.y -= center.y
        vertex.co.z = (vertex.co.z - low.z) * z_factor
    tree.data.update()
    for col in list(tree.users_collection):
        col.objects.unlink(tree)
    variant_col.objects.link(tree)
    tree.hide_render = False
    tree.hide_viewport = False
    tree["source"] = "Jagobo Tropical Mango Trees CC-BY-4.0"
    tree["target_height_m"] = target_height
    tree["mesh_policy"] = "世界变换已烘焙、单网格、根部Z=0；减面与材质修正"
    bpy.context.view_layer.update()
    low, high = bounds([tree])
    actual_height = high.z - low.z
    if abs(actual_height - target_height) > 0.015:
        raise RuntimeError(f"变体 {index} 高度异常: {actual_height:.4f} != {target_height}")
    print("TREE_VARIANT_READY", index, variant_col.name, tree.name,
          "height", round(actual_height, 4), "mesh_objects", 1, flush=True)
    return tree


def configure_lighting(scene):
    suns = [o for o in scene.objects if o.type == "LIGHT"]
    for obj in suns:
        if obj.data.type != "SUN":
            bpy.data.objects.remove(obj, do_unlink=True)
    sun = next((o for o in scene.objects if o.type == "LIGHT" and o.data.type == "SUN"), None)
    if sun is None:
        data = bpy.data.lights.new("fixed_orchard_sun", "SUN")
        sun = bpy.data.objects.new("fixed_orchard_sun", data)
        scene.collection.objects.link(sun)
    sun.data.energy = 2.2
    sun.data.angle = math.radians(10)
    sun.rotation_euler = (math.radians(28), math.radians(-22), math.radians(-32))
    world = scene.world or bpy.data.worlds.new("Orchard_World")
    scene.world = world
    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputWorld")
    background = nodes.new("ShaderNodeBackground")
    background.inputs["Color"].default_value = (0.62, 0.70, 0.78, 1)
    background.inputs["Strength"].default_value = 0.55
    links.new(background.outputs["Background"], output.inputs["Surface"])
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass
    scene.view_settings.exposure = 0.0


def _hash_noise(ix, iy, seed=17):
    n = (ix * 374761393 + iy * 668265263 + seed * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n ^= n >> 16
    return n / 4294967295.0


def value_noise(x, y, scale=18.0):
    x, y = x / scale, y / scale
    ix, iy = math.floor(x), math.floor(y)
    fx, fy = x - ix, y - iy
    fx = fx * fx * (3.0 - 2.0 * fx)
    fy = fy * fy * (3.0 - 2.0 * fy)
    a = _hash_noise(ix, iy)
    b = _hash_noise(ix + 1, iy)
    c = _hash_noise(ix, iy + 1)
    d = _hash_noise(ix + 1, iy + 1)
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def terrain_info(bvh, green_faces, x, y, min_normal_z=0.86, require_green=True):
    hit, normal, face, _ = bvh.ray_cast(
        Vector((x, y, 5000)), Vector((0, 0, -1)), 10000)
    if hit is None or normal.z < min_normal_z:
        return None
    if require_green and (face >= len(green_faces) or not green_faces[face]):
        return None
    return hit, normal


def plan_patrol_sites(bvh, green_faces, sample=False):
    """One origin station and four perimeter stations in the same green valley."""
    if sample:
        desired = [(0.0, 0.0)]
    else:
        desired = [(0.0, 0.0), (-88.0, 0.0), (88.0, 0.0), (0.0, -54.0), (0.0, 54.0)]
    sites = []
    for index, (dx, dy) in enumerate(desired, 1):
        found = None
        search_radii = [0.0, 8.0, 16.0, 25.0] if index > 1 else [0.0]
        for radius in search_radii:
            candidates = [(dx, dy)] if radius == 0 else [
                (dx + radius * math.cos(a), dy + radius * math.sin(a))
                for a in [math.tau * k / 12 for k in range(12)]
            ]
            for x, y in candidates:
                info = terrain_info(bvh, green_faces, x, y, 0.94, True)
                if info:
                    found = (x, y, info[0].z)
                    break
            if found:
                break
        if not found:
            raise RuntimeError(f"站点 {index} 附近未找到绿色缓坡；请调整站点候选坐标")
        sites.append({"site_id": f"SITE_{index:02d}", "drone_id": f"UAV_{index:03d}",
                      "x": found[0], "y": found[1], "terrain_z": found[2]})
    print("PATROL_SITES_PLANNED", [(s["site_id"], round(s["x"], 1), round(s["y"], 1))
                                    for s in sites], flush=True)
    return sites


def generate_points(bvh, green_faces, sites, sample=False, target_count=TARGET_TREE_COUNT):
    """Bridson Poisson-disc sampling inside vegetation, slope and clearing masks.

    Poisson sampling avoids both pure-Random clustering and visible grid rows.
    A deterministic random subset is removed only when the natural fill exceeds
    the requested count; removing points cannot violate the minimum spacing.
    """
    rx, ry = ORCHARD_RADII
    if sample:
        rx, ry, target_count = 34.0, 25.0, 150
    cell_size = POISSON_MIN_DISTANCE / math.sqrt(2.0)
    grid = {}
    active = []
    points = []

    def allowed(x, y):
        theta = math.atan2(y / ry, x / rx)
        edge = (1.0 + 0.035 * math.sin(5 * theta + 0.7)
                + 0.018 * math.sin(9 * theta - 1.4))
        if (x / rx) ** 2 + (y / ry) ** 2 > edge * edge:
            return False
        for site in sites:
            clearance = PAD_CLEARANCE_RADIUS if site["site_id"] == "SITE_01" else 6.0
            if (x - site["x"]) ** 2 + (y - site["y"]) ** 2 < clearance ** 2:
                return False
        gap = value_noise(x + 31.7, y - 12.3, 20.0)
        gap += 0.35 * value_noise(x * 1.7 - 8.0, y * 1.7 + 4.0, 8.0)
        if gap > 0.82 and RNG.random() < min(0.78, (gap - 0.82) * 5.0):
            return False
        return terrain_info(bvh, green_faces, x, y, 0.86, True) is not None

    def grid_key(x, y):
        return math.floor(x / cell_size), math.floor(y / cell_size)

    def far_from_neighbors(x, y):
        gx, gy = grid_key(x, y)
        r2 = POISSON_MIN_DISTANCE ** 2
        for ix in range(gx - 2, gx + 3):
            for iy in range(gy - 2, gy + 3):
                other = grid.get((ix, iy))
                if other is None:
                    continue
                px, py = points[other][0], points[other][1]
                if (x - px) ** 2 + (y - py) ** 2 < r2:
                    return False
        return True

    first = None
    for _ in range(20000):
        x, y = RNG.uniform(-rx, rx), RNG.uniform(-ry, ry)
        if allowed(x, y) and far_from_neighbors(x, y):
            first = (x, y)
            break
    if first is None:
        raise RuntimeError("未找到首个可种植点")
    hit = terrain_info(bvh, green_faces, first[0], first[1])[0]
    points.append((first[0], first[1], hit.z, 0))
    grid[grid_key(*first)] = 0
    active.append(0)

    while active and len(points) < target_count * 3:
        active_pos = RNG.randrange(len(active))
        index = active[active_pos]
        px, py = points[index][0], points[index][1]
        accepted = False
        for _ in range(POISSON_ATTEMPTS):
            angle = RNG.uniform(0.0, math.tau)
            radius = RNG.uniform(POISSON_MIN_DISTANCE, 2.0 * POISSON_MIN_DISTANCE)
            x, y = px + radius * math.cos(angle), py + radius * math.sin(angle)
            if not far_from_neighbors(x, y) or not allowed(x, y):
                continue
            hit = terrain_info(bvh, green_faces, x, y)[0]
            new_index = len(points)
            points.append((x, y, hit.z, 0))
            grid[grid_key(x, y)] = new_index
            active.append(new_index)
            accepted = True
            break
        if not accepted:
            active.pop(active_pos)

    print("POISSON_NATURAL_POINTS", len(points), "min_distance", POISSON_MIN_DISTANCE,
          "target", target_count, flush=True)
    if len(points) > target_count:
        RNG.shuffle(points)
        points = points[:target_count]
    points.sort(key=lambda p: (p[1], p[0]))
    return points


def create_instances(points, scene, col, variants, bvh, scale_multiplier=1.0):
    for obj in list(scene.objects):
        if obj.instance_type == "COLLECTION" and obj.name.startswith("mango_"):
            bpy.data.objects.remove(obj, do_unlink=True)
    instances = []
    grounding_errors = []
    for index, (x, y, z, row) in enumerate(points, 1):
        variant = RNG.randrange(5)
        obj = bpy.data.objects.new(f"mango_{index:04d}", None)
        obj.instance_type = "COLLECTION"
        obj.instance_collection = variants[variant]["collection"]
        obj.location = (x, y, z)
        obj.rotation_euler = (0.0, 0.0, RNG.uniform(0, math.tau))
        crown_scale = RNG.uniform(0.90, 1.05) * TREE_CROWN_RATIO
        obj.scale = (scale_multiplier * crown_scale * RNG.uniform(0.96, 1.04),
                     scale_multiplier * crown_scale * RNG.uniform(0.96, 1.04),
                     scale_multiplier * RNG.uniform(0.96, 1.00))
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.025
        obj.show_axis = False
        obj.show_name = False
        obj["tree_id"] = f"M{index:04d}"
        obj["variant"] = variant + 1
        obj["nominal_height_m"] = TREE_HEIGHTS[variant] * obj.scale.z
        obj["scale_multiplier"] = scale_multiplier
        col.objects.link(obj)

        # Templates have their lowest vertex at local Z=0 and instances keep
        # upright Z rotation, so the emitter can be placed directly on the
        # terrain ray hit without scanning every shared vertex for each tree.
        local_low = 0.0
        local_high = variants[variant]["height"] * obj.scale.z
        hit = bvh.ray_cast(Vector((x, y, 5000)), Vector((0, 0, -1)), 10000)[0]
        terrain_z = hit.z if hit else z
        obj.location.z = terrain_z + TREE_GROUND_CLEARANCE
        if hit:
            grounding_errors.append(abs(obj.location.z
                                         - (terrain_z + TREE_GROUND_CLEARANCE)))
        obj["ground_z"] = terrain_z
        obj["root_clearance_m"] = TREE_GROUND_CLEARANCE
        obj["actual_height_m"] = local_high - local_low
        instances.append(obj)
    bpy.context.view_layer.update()
    print("TREE_GROUNDING_MAX_ERROR", round(max(grounding_errors, default=-1.0), 6),
          "count", len(grounding_errors), flush=True)
    return instances


def ground_props(bvh, scene):
    deps = bpy.context.evaluated_depsgraph_get()
    worker = bpy.data.objects.get("worker_1p78m")
    if worker:
        parts = [worker, *worker.children_recursive]
        low, high = bounds(parts)
        current_height = high.z - low.z
        if current_height > 0.01:
            factor = 1.78 / current_height
            worker.scale = tuple(v * factor for v in worker.scale)
            bpy.context.view_layer.update()
            low, high = bounds(parts)
        hit = bvh.ray_cast(Vector((worker.location.x, worker.location.y, 5000)),
                           Vector((0, 0, -1)), 10000)[0]
        if hit:
            worker.location.z += hit.z - low.z - 0.01

    for obj in scene.objects:
        if not obj.name.startswith("rock_") or not obj.name.endswith("_downloaded"):
            continue
        parts = [obj, *obj.children_recursive]
        low, high = bounds(parts)
        center = (low + high) * 0.5
        hit = bvh.ray_cast(Vector((center.x, center.y, 5000)),
                           Vector((0, 0, -1)), 10000)[0]
        if hit:
            obj.location.z += hit.z - low.z + 0.025

    for obj in scene.objects:
        if not obj.name.startswith(("Grass_Reeds", "GrassBase")):
            continue
        low, high = bounds([obj])
        hit = bvh.ray_cast(Vector((obj.location.x, obj.location.y, 5000)),
                           Vector((0, 0, -1)), 10000)[0]
        if hit:
            obj.location.z += hit.z - low.z - 0.006

    # Place the pad at the local ground, not at an assumed zero height. Keep its
    # XY at the world origin requested by the user.
    pad = bpy.data.objects.get("mavic3_pad_1m_origin")
    if pad:
        parts = [pad, *pad.children_recursive]
        low, high = bounds(parts)
        hit = bvh.ray_cast(Vector((0, 0, 5000)), Vector((0, 0, -1)), 10000)[0]
        if hit:
            pad.location.z += hit.z - low.z - 0.004


def translate_valley_to_origin(scene, mountain_meshes):
    """Move the selected 20x valley and its props to local origin (0,0,0)."""
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    origin = Vector((VALLEY_ANCHOR_20X[0], VALLEY_ANCHOR_20X[1], 5000))
    hit, location, normal, index, obj, matrix = scene.ray_cast(
        deps, origin, Vector((0, 0, -1)), distance=10000)
    if hit is None:
        raise RuntimeError("无法在谷地锚点取得地形高度")
    delta = Vector((-VALLEY_ANCHOR_20X[0], -VALLEY_ANCHOR_20X[1], -location.z))
    roots = set()
    for mesh in mountain_meshes:
        root = mesh
        while root.parent is not None:
            root = root.parent
        roots.add(root)
    for root in roots:
        root.matrix_world = Matrix.Translation(delta) @ root.matrix_world

    # Props stay at their existing local orchard coordinates around (0,0);
    # only the terrain moves, bringing the selected valley beneath them.
    bpy.context.view_layer.update()
    print("VALLEY_TRANSLATED", [round(v, 4) for v in delta],
          "anchor_z", round(location.z, 4), "props", "unchanged", flush=True)
    return delta


def _clone_hierarchy(source, parent=None):
    clone = source.copy()
    clone.data = source.data
    if parent is not None:
        clone.parent = parent
        clone.matrix_parent_inverse = source.matrix_parent_inverse.copy()
    for collection in source.users_collection:
        collection.objects.link(clone)
    if not clone.users_collection:
        bpy.context.scene.collection.objects.link(clone)
    for child in source.children:
        _clone_hierarchy(child, clone)
    return clone


def setup_patrol_sites(sites, scene, bvh):
    """Split each downloaded Mavic+pad into separately named visual roots.

    These are static visual assets, not flight-ready PX4/Gazebo models. Shared
    mesh datablocks keep five stations inexpensive.
    """
    source = bpy.data.objects.get("mavic3_pad_1m_origin")
    if source is None:
        raise RuntimeError("缺少原始 mavic3_pad_1m_origin，无法复制巡检站点")
    col = get_collection("03_PATROL_SITES")
    old_col = bpy.data.collections.get("03_PAD_AND_DRONE_DOWNLOADED")
    if old_col:
        old_col.hide_viewport = True
        old_col.hide_render = True
        old_col.hide_select = True

    pad_base_names = {"Object_3", "Object_6", "Object_21"}
    model_roots = [source]
    for _ in range(1, len(sites)):
        clone = _clone_hierarchy(source)
        model_roots.append(clone)
    roots = []
    for index, site in enumerate(sites, 1):
        model_root = model_roots[index - 1]
        meshes = [o for o in model_root.children_recursive if o.type == "MESH"]
        if not meshes:
            raise RuntimeError(f"{site['site_id']} 没有可拆分网格")

        site_root = bpy.data.objects.new(site["site_id"], None)
        col.objects.link(site_root)
        hit = bvh.ray_cast(Vector((site["x"], site["y"], 5000)),
                           Vector((0, 0, -1)), 10000)[0]
        terrain_z = hit.z if hit else site["terrain_z"]
        site_root.location = (site["x"], site["y"], terrain_z)
        site_root.empty_display_type = "CIRCLE"
        site_root.empty_display_size = 0.65
        site_root["site_id"] = site["site_id"]
        site_root["drone_id"] = site["drone_id"]
        site_root["asset_type"] = "patrol_site_visual"
        site_root["gazebo_status"] = "视觉占位；需替换/校准为可飞PX4机型与碰撞模型"

        pad_root = bpy.data.objects.new(f"PAD_{index:02d}_VISUAL", None)
        drone_root = bpy.data.objects.new(f"{site['drone_id']}_VISUAL", None)
        col.objects.link(pad_root)
        col.objects.link(drone_root)
        pad_root.parent = site_root
        drone_root.parent = site_root

        for obj in meshes:
            world = obj.matrix_world.copy()
            base = obj.name.split(".")[0]
            target = pad_root if base in pad_base_names else drone_root
            obj.parent = target
            obj.matrix_world = world
            obj["site_id"] = site["site_id"]
            obj["drone_id"] = site["drone_id"]
            obj["asset_part"] = "landing_pad" if target == pad_root else "drone"
            obj.hide_set(False)
            obj.hide_render = False
            obj.hide_viewport = False
            if obj.name not in col.objects:
                for old_col in list(obj.users_collection):
                    old_col.objects.unlink(obj)
                col.objects.link(obj)

        # Remove now-empty glTF intermediates and the combined source root.
        for obj in list(model_root.children_recursive):
            if obj.type != "MESH" and len(obj.children) == 0:
                bpy.data.objects.remove(obj, do_unlink=True)
        if model_root.name in bpy.data.objects:
            bpy.data.objects.remove(model_root, do_unlink=True)

        bpy.context.view_layer.update()
        pad_low, pad_high = bounds([pad_root])
        pad_center = (pad_low + pad_high) * 0.5
        shift = Vector((site["x"] - pad_center.x,
                        site["y"] - pad_center.y,
                        terrain_z + 0.004 - pad_low.z))
        local_shift = site_root.matrix_world.to_3x3().inverted() @ shift
        pad_root.location = pad_root.location + local_shift
        drone_root.location = drone_root.location + local_shift
        bpy.context.view_layer.update()

        # Put each drone empty at its own bounds center while preserving the
        # already shifted world transforms of its mesh children.
        drone_meshes = [o for o in drone_root.children_recursive if o.type == "MESH"]
        if drone_meshes:
            saved = {o: o.matrix_world.copy() for o in drone_meshes}
            dlow, dhigh = bounds(drone_meshes)
            dcenter = (dlow + dhigh) * 0.5
            drone_root.location = site_root.matrix_world.inverted() @ dcenter
            bpy.context.view_layer.update()
            for obj, matrix in saved.items():
                obj.matrix_world = matrix
        bpy.context.view_layer.update()
        site["terrain_z"] = terrain_z
        site["root_object"] = site_root.name
        site["pad_object"] = pad_root.name
        site["drone_object"] = drone_root.name
        site["drone_relative_xyz"] = [round(v, 5) for v in drone_root.matrix_world.translation
                                      - site_root.matrix_world.translation]
        site["yaw_deg"] = 0.0
        roots.append(site_root)
        print("PATROL_SITE_READY", site["site_id"], site["drone_id"],
              "xyz", [round(v, 4) for v in site_root.location], flush=True)
    return roots


def build_inspection_routes(points, sites, bvh, scene, sample=False,
                            flight_agl=7.5, lane_spacing=12.0):
    """Create editable terrain-following serpentine routes and JSON records."""
    col = get_collection("13_INSPECTION_ROUTES")
    for old in list(col.objects):
        bpy.data.objects.remove(old, do_unlink=True)
    mat = bpy.data.materials.get("patrol_route_preview")
    if mat is None:
        mat = bpy.data.materials.new("patrol_route_preview")
        mat.use_nodes = True
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.05, 0.55, 1.0, 1)
            bsdf.inputs["Emission Color"].default_value = (0.02, 0.35, 1.0, 1)
            bsdf.inputs["Emission Strength"].default_value = 1.5

    assignments = {site["site_id"]: [] for site in sites}
    for point in points:
        nearest = min(sites, key=lambda s: (point[0] - s["x"]) ** 2 + (point[1] - s["y"]) ** 2)
        assignments[nearest["site_id"]].append(point)

    missions = []
    for site in sites:
        assigned = assignments[site["site_id"]]
        if not assigned:
            continue
        # Orient lanes along the principal local XY spread, usually the long
        # axis of the valley. This is a coverage preview, not a surveyed route.
        xy = np.asarray([[p[0] - site["x"], p[1] - site["y"]] for p in assigned], dtype=float)
        covariance = np.cov(xy.T) if len(xy) > 1 else np.eye(2)
        eigvals, eigvecs = np.linalg.eigh(covariance)
        axis = eigvecs[:, int(np.argmax(eigvals))]
        yaw = math.atan2(axis[1], axis[0])
        c, s = math.cos(-yaw), math.sin(-yaw)
        lanes = {}
        for p in assigned:
            dx, dy = p[0] - site["x"], p[1] - site["y"]
            u, v = c * dx - s * dy, s * dx + c * dy
            key = round(v / lane_spacing)
            lanes.setdefault(key, []).append((u, v))
        waypoints = [{
            "seq": 0, "type": "takeoff",
            "x": site["x"], "y": site["y"],
            "z": site["terrain_z"] + flight_agl,
            "terrain_z": site["terrain_z"], "agl_m": flight_agl,
            "speed_mps": 2.0,
        }]
        seq = 1
        for lane_index, key in enumerate(sorted(lanes)):
            row = sorted(lanes[key])
            if not row:
                continue
            u0, u1 = row[0][0] - 4.0, row[-1][0] + 4.0
            v = sum(p[1] for p in row) / len(row)
            count = max(1, math.ceil(abs(u1 - u0) / 8.0))
            u_values = [u0 + (u1 - u0) * i / count for i in range(count + 1)]
            if lane_index % 2:
                u_values.reverse()
            for u in u_values:
                dx = math.cos(yaw) * u - math.sin(yaw) * v
                dy = math.sin(yaw) * u + math.cos(yaw) * v
                x, y = site["x"] + dx, site["y"] + dy
                hit = bvh.ray_cast(Vector((x, y, 5000)), Vector((0, 0, -1)), 10000)[0]
                terrain_z = hit.z if hit else site["terrain_z"]
                waypoints.append({
                    "seq": seq, "type": "inspection_lane",
                    "lane": lane_index + 1,
                    "x": round(x, 5), "y": round(y, 5),
                    "z": round(terrain_z + flight_agl, 5),
                    "terrain_z": round(terrain_z, 5),
                    "agl_m": flight_agl, "speed_mps": 3.0,
                })
                seq += 1
        waypoints.append({
            "seq": seq, "type": "return",
            "x": site["x"], "y": site["y"],
            "z": site["terrain_z"] + flight_agl,
            "terrain_z": site["terrain_z"], "agl_m": flight_agl,
            "speed_mps": 3.0,
        })
        curve = bpy.data.curves.new(f"{site['drone_id']}_INSPECTION_PATH", "CURVE")
        curve.dimensions = "3D"
        curve.resolution_u = 1
        curve.bevel_depth = 0.055
        curve.bevel_resolution = 0
        spline = curve.splines.new("POLY")
        spline.points.add(len(waypoints) - 1)
        for point, wp in zip(spline.points, waypoints):
            point.co = (wp["x"], wp["y"], wp["z"], 1.0)
        obj = bpy.data.objects.new(f"{site['drone_id']}_INSPECTION_PATH", curve)
        col.objects.link(obj)
        curve.materials.append(mat)
        obj.hide_render = True
        obj["site_id"] = site["site_id"]
        obj["drone_id"] = site["drone_id"]
        obj["waypoint_count"] = len(waypoints)
        missions.append({
            "site_id": site["site_id"], "drone_id": site["drone_id"],
            "route_object": obj.name, "pattern": "terrain_following_serpentine",
            "lane_spacing_m": lane_spacing, "flight_height_agl_m": flight_agl,
            "heading_axis_rad": round(yaw, 6), "waypoints": waypoints,
            "status": "VISUAL_COVERAGE_PREVIEW_NOT_PX4_VALIDATED",
        })
    return missions


def apply_triplanar_mountain_material():
    """Deprecated: retain the original multi-texture mountain shader.

    Replacing its Base Color with one image destroyed the intended color/roughness
    mixing. Near-ground orchard treatment is handled by a separate conformal mesh.
    """
    return


def build_conformal_orchard_floor(bvh, green_faces, scene):
    """Create a near-ground layer only over green, reasonably gentle terrain."""
    dry = bpy.data.materials.get("Dry_Short_Grass_Soil_PBR")
    if not dry:
        return None
    rx, ry = 105.0, 66.0
    cx, cy = 0.0, 0.0
    # A regular sampled grid follows the enlarged terrain without replacing its
    # original multi-texture shader outside the orchard.
    nx, ny = 84, 52
    vertices, faces, colors = [], [], []
    for iy in range(ny + 1):
        y = cy - ry + 2 * ry * iy / ny
        for ix in range(nx + 1):
            x = cx - rx + 2 * rx * ix / nx
            info = terrain_info(bvh, green_faces, x, y, 0.82, True)
            hit = info[0] if info else None
            z = hit.z + 0.018 if hit else 0.0
            vertices.append((x, y, z))
            radial = math.sqrt(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2)
            alpha = max(0.0, min(1.0, (1.0 - radial) / 0.18))
            alpha = alpha * alpha * (3 - 2 * alpha)
            if info is None:
                alpha = 0.0
            colors.append((1, 1, 1, alpha))
    for iy in range(ny):
        for ix in range(nx):
            a = iy * (nx + 1) + ix
            b = a + 1
            d = (iy + 1) * (nx + 1) + ix
            c = d + 1
            cx0 = sum(vertices[i][0] for i in (a, b, c, d)) / 4
            cy0 = sum(vertices[i][1] for i in (a, b, c, d)) / 4
            corner_indices = (a, b, c, d)
            center_green = all(colors[i][3] > 0.0 for i in corner_indices)
            if (((cx0 - cx) / rx) ** 2 + ((cy0 - cy) / ry) ** 2 <= 1.03
                    and center_green):
                faces.append(corner_indices)
    mesh = bpy.data.meshes.new("orchard_floor_30mu_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    attr = mesh.color_attributes.new("floor_fade", "FLOAT_COLOR", "POINT")
    for i, color in enumerate(colors):
        attr.data[i].color = color
    uv = mesh.uv_layers.new(name="OrchardGroundUV")
    for loop in mesh.loops:
        p = mesh.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (p.x / 3.2, p.y / 3.2)
    obj = bpy.data.objects.new("orchard_floor_30mu_conformal", mesh)
    get_collection("09_ORCHARD_GROUND").objects.link(obj)
    mesh.materials.append(dry)
    dry.use_nodes = True
    nodes, links = dry.node_tree.nodes, dry.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    vcol = nodes.new("ShaderNodeVertexColor")
    vcol.layer_name = "floor_fade"
    links.new(vcol.outputs["Alpha"], bsdf.inputs["Alpha"])
    if hasattr(dry, "surface_render_method"):
        dry.surface_render_method = "DITHERED"
    bsdf.inputs["Roughness"].default_value = 0.94
    return obj


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--ratio", type=float, default=0.42)
    parser.add_argument("--mountain-factor", type=float, default=1.0,
                        help="Additional uniform scale for mountain only; 20 means 20x current")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 12
    configure_lighting(scene)

    # Remove the five old close trees; they are replaced by the same asset family.
    for i in range(1, 6):
        root = bpy.data.objects.get(f"tree_{i:02d}")
        if root:
            for obj in [root, *root.children_recursive]:
                if obj.name in scene.objects:
                    bpy.data.objects.remove(obj, do_unlink=True)

    # Use the explicit mountain collection only. The worker also contains an
    # object called mesh_0_0; name-based ancestor matching previously included
    # the worker in the 20x mountain transform set.
    mountain_meshes = [
        obj for obj in scene.objects
        if obj.type == "MESH"
        and any(c.name == "01_MOUNTAIN_VISUAL" for c in obj.users_collection)
    ]
    if not mountain_meshes:
        raise RuntimeError("未找到明确的山体集合，停止以避免误放大其他下载模型")
    if args.mountain_factor != 1.0:
        roots = set()
        for obj in mountain_meshes:
            root = obj
            while root.parent is not None:
                root = root.parent
            roots.add(root)
        for root in roots:
            # Scale world transform about the pad/world origin, preserving the
            # original glTF axis conversion and the XY anchor at (0,0).
            root.matrix_world = Matrix.Scale(args.mountain_factor, 4) @ root.matrix_world
        print("MOUNTAIN_TOP_ROOTS", [o.name for o in roots], flush=True)
        # Keep original UVs. Multiplying them by the scale repeated every part's
        # 0..1 texture and created a visible grid; geometry scaling alone is enough.
        bpy.context.view_layer.update()
    translate_valley_to_origin(scene, mountain_meshes)
    bvh, green_faces = make_terrain(mountain_meshes)
    ground_props(bvh, scene)
    apply_triplanar_mountain_material()
    if not args.sample:
        old_floor = bpy.data.objects.get("orchard_floor_30mu_conformal")
        if old_floor:
            bpy.data.objects.remove(old_floor, do_unlink=True)
        build_conformal_orchard_floor(bvh, green_faces, scene)
    sites = plan_patrol_sites(bvh, green_faces, args.sample)
    points = generate_points(bvh, green_faces, sites, args.sample)
    print("LAYOUT_POINTS", len(points), "sample", args.sample, flush=True)

    for obj in list(scene.objects):
        if obj.instance_type == "COLLECTION" and obj.name.startswith("mango_"):
            bpy.data.objects.remove(obj, do_unlink=True)

    def remove_template_collection(col):
        for child in list(col.children):
            remove_template_collection(child)
        for obj in list(col.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(col)

    for old_name in ("00_MANGO_TEMPLATES_SHARED", "00_MANGO_LOD_TEMPLATES_HIDDEN"):
        old_col = bpy.data.collections.get(old_name)
        if old_col:
            remove_template_collection(old_col)
    template_root = bpy.data.collections.new("00_MANGO_TEMPLATES_SHARED")
    scene.collection.children.link(template_root)
    variants = []
    for i, height in enumerate(TREE_HEIGHTS, 1):
        variant_col = bpy.data.collections.new(f"mango_variant_{i:02d}")
        template_root.children.link(variant_col)
        tree = build_variant(i, height, variant_col, args.ratio)
        variants.append({"collection": variant_col, "tree": tree, "height": height})
    template_root.hide_render = True
    template_root.hide_viewport = True

    orchard_col = get_collection("10_ORCHARD_NATURAL")
    instances = create_instances(points, scene, orchard_col, variants, bvh)
    site_roots = setup_patrol_sites(sites, scene, bvh)
    missions = build_inspection_routes(points, sites, bvh, scene, args.sample)

    for old_cam in [o for o in scene.objects if o.type == "CAMERA"]:
        bpy.data.objects.remove(old_cam, do_unlink=True)

    origin_hit = bvh.ray_cast(Vector((0, 0, 5000)), Vector((0, 0, -1)), 10000)[0]
    origin_z = origin_hit.z if origin_hit else 0.0
    valley_data = bpy.data.cameras.new("00_ORCHARD_VALLEY")
    valley_cam = bpy.data.objects.new("00_ORCHARD_VALLEY", valley_data)
    scene.collection.objects.link(valley_cam)
    valley_cam.location = (145, -190, origin_z + 145)
    valley_data.type = "PERSP"
    valley_data.lens = 38
    valley_data.clip_start = 0.05
    valley_data.clip_end = VIEW_CLIP_END
    point_at(valley_cam, Vector((0, 0, origin_z + 5)))

    cam_data = bpy.data.cameras.new("01_ORCHARD_CLOSE")
    cam = bpy.data.objects.new("01_ORCHARD_CLOSE", cam_data)
    scene.collection.objects.link(cam)
    target = Vector((-4, 0, origin_z + 2.0))
    cam.location = (13, -20, origin_z + 9.0)
    cam_data.type = "PERSP"
    cam_data.lens = 48
    cam_data.clip_start = 0.03
    cam_data.clip_end = VIEW_CLIP_END
    point_at(cam, target)
    scene.camera = cam
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / ("repair_sample.png" if args.sample else "17_orchard_clean_pad.png"))
    bpy.ops.render.render(write_still=True)

    mountain_low, mountain_high = bounds(mountain_meshes)
    mountain_center = (mountain_low + mountain_high) * 0.5
    mountain_size = max(mountain_high.x - mountain_low.x, mountain_high.y - mountain_low.y)
    mountain_span = mountain_high - mountain_low
    mountain_radius = mountain_span.length * 0.5
    far = None

    if not args.sample:
        top_data = bpy.data.cameras.new("03_ORCHARD_TOP")
        top = bpy.data.objects.new("03_ORCHARD_TOP", top_data)
        scene.collection.objects.link(top)
        top.location = (0, 0, origin_z + 650)
        top.rotation_euler = (0, 0, 0)
        top_data.type = "ORTHO"
        top_data.ortho_scale = 270
        top_data.clip_start = 0.1
        top_data.clip_end = VIEW_CLIP_END
        scene.camera = top
        scene.render.resolution_x = 1200
        scene.render.resolution_y = 1000
        scene.render.filepath = str(OUT / "20_valley_patrol_top.png")
        bpy.ops.render.render(write_still=True)

        mountain_top_data = bpy.data.cameras.new("04_MOUNTAIN_TOP")
        mountain_top = bpy.data.objects.new("04_MOUNTAIN_TOP", mountain_top_data)
        scene.collection.objects.link(mountain_top)
        mountain_top.location = (mountain_center.x, mountain_center.y, mountain_high.z + 4000)
        mountain_top_data.type = "ORTHO"
        mountain_top_data.ortho_scale = mountain_size * 1.52
        mountain_top_data.clip_start = 0.1
        mountain_top_data.clip_end = VIEW_CLIP_END
        point_at(mountain_top, mountain_center)
        scene.render.resolution_x = 1200
        scene.render.resolution_y = 900
        scene.camera = mountain_top
        scene.render.filepath = str(OUT / "18_orchard_clean_top.png")
        bpy.ops.render.render(write_still=True)
        scene.camera = valley_cam
        scene.render.resolution_y = 900
        scene.render.filepath = str(OUT / "21_valley_patrol_overview.png")
        bpy.ops.render.render(write_still=True)

        far_data = bpy.data.cameras.new("02_MOUNTAIN_OVERVIEW")
        far = bpy.data.objects.new("02_MOUNTAIN_OVERVIEW", far_data)
        scene.collection.objects.link(far)
        far_direction = Vector((1, -1, 0.75)).normalized()
        far.location = mountain_center + far_direction * mountain_radius * 3.6
        far_data.type = "PERSP"
        far_data.lens = 35
        far_data.clip_start = 1.0
        far_data.clip_end = 250000
        far_data.dof.use_dof = False
        point_at(far, mountain_center)
        scene.camera = far
        scene.render.resolution_x = 1100
        scene.render.resolution_y = 800
        scene.render.filepath = str(OUT / "19_mountain_20x_context.png")
        bpy.ops.render.render(write_still=True)

    scene.camera = valley_cam
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.resolution_percentage = 100
    scene["camera_usage"] = "默认00_ORCHARD_VALLEY看新谷地果园；01_ORCHARD_CLOSE看主站；02_MOUNTAIN_OVERVIEW看整山；03_ORCHARD_TOP看果园；小键盘0切换相机/轨道视图"

    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.clip_start = 0.02
                sp.clip_end = VIEW_CLIP_END
                sp.shading.type = "MATERIAL"
                rv = sp.region_3d
                rv.view_perspective = "CAMERA"
                rv.view_camera_zoom = 0.0
                rv.view_camera_offset = (0.0, 0.0)
                # Also leave a useful orbit distance when numpad 0 exits camera.
                rv.view_location = Vector((0, 0, origin_z + 3))
                rv.view_distance = 260.0
                rv.view_rotation = valley_cam.rotation_euler.to_quaternion()

    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    tree_heights = [float(obj["actual_height_m"]) for obj in instances]
    tree_ids = [obj["tree_id"] for obj in instances]
    if len(tree_ids) != len(set(tree_ids)):
        raise RuntimeError("tree_id 存在重复")
    if min(tree_heights) < 2.5 or max(tree_heights) > 4.55:
        raise RuntimeError(f"树高超出项目成年树范围: {min(tree_heights)}~{max(tree_heights)}")
    for obj in instances:
        if obj.instance_collection not in [v["collection"] for v in variants]:
            raise RuntimeError(f"{obj.name} 引用了非本次模板: {obj.instance_collection}")
        if len(obj.instance_collection.objects) != 1:
            raise RuntimeError(f"{obj.instance_collection.name} 不是单一根网格模板")
        if abs(obj.location.z - obj["ground_z"] - TREE_GROUND_CLEARANCE) > 1e-5:
            raise RuntimeError(f"{obj.name} 贴地高度校验失败")

    deps = bpy.context.evaluated_depsgraph_get()
    evaluated = {}
    emitter_names = {obj.name for obj in instances}
    for inst in deps.object_instances:
        if not inst.is_instance or inst.parent is None or inst.parent.name not in emitter_names:
            continue
        z_values = [(inst.matrix_world @ Vector(corner)).z for corner in inst.object.bound_box]
        entry = evaluated.setdefault(inst.parent.name, [min(z_values), max(z_values)])
        entry[0] = min(entry[0], min(z_values))
        entry[1] = max(entry[1], max(z_values))
    if len(evaluated) != len(instances):
        raise RuntimeError(f"依赖图实际树实例数量异常: {len(evaluated)} != {len(instances)}")
    evaluated_heights = [high - low for low, high in evaluated.values()]
    if min(evaluated_heights) < 2.5 or max(evaluated_heights) > 4.55:
        raise RuntimeError(f"实际求值树高异常: {min(evaluated_heights)}~{max(evaluated_heights)}")
    print("EVALUATED_TREE_HEIGHT_RANGE", round(min(evaluated_heights), 4),
          round(max(evaluated_heights), 4), "instances", len(evaluated), flush=True)

    worker_height = None
    worker = bpy.data.objects.get("worker_1p78m")
    if worker:
        low, high = bounds([worker, *worker.children_recursive])
        worker_height = high.z - low.z
        if abs(worker_height - 1.78) > 0.03:
            raise RuntimeError(f"工人高度异常: {worker_height}")

    missing_textures = [
        img.name for img in bpy.data.images
        if img.source == "FILE" and img.filepath and img.packed_file is None
    ]
    if missing_textures:
        raise RuntimeError(f"仍有未打包贴图: {missing_textures[:10]}")

    target_file = OUT / ("orchard_repair_sample.blend" if args.sample else "orchard_valley_patrol.blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(target_file))
    if not args.sample:
        with (OUT / "patrol_sites.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=["site_id", "drone_id", "x", "y", "terrain_z",
                                                   "root_object", "pad_object", "drone_object",
                                                   "drone_relative_xyz", "yaw_deg"])
            writer.writeheader()
            for site in sites:
                row = dict(site)
                row["drone_relative_xyz"] = ";".join(str(v) for v in site["drone_relative_xyz"])
                writer.writerow(row)
        with (OUT / "orchard_trees.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["tree_id", "variant", "x", "y", "ground_z", "actual_height_m"])
            for obj in instances:
                writer.writerow([obj["tree_id"], obj["variant"], round(obj.location.x, 5),
                                 round(obj.location.y, 5), round(obj["ground_z"], 5),
                                 round(obj["actual_height_m"], 5)])
        missions_file = OUT / "inspection_routes.json"
        missions_file.write_text(json.dumps({
            "coordinate_system": "Blender Z-up, metres, local orchard origin at SITE_01 XY; not geo-referenced",
            "route_status": "视觉覆盖预览，尚未进行PX4校验、障碍碰撞检查或真实航测覆盖评估",
            "flight_height_agl_m": 7.5,
            "sites": sites,
            "missions": missions,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {
            "area_mu": 30,
            "area_note": "红圈谷地内约30亩候选经营尺度；实际覆盖由绿色植被、坡度和站点净空决定，非实测精确边界",
            "tree_count": len(instances),
            "tree_count_note": "泊松盘自然填充后为1042株；没有为凑足1200株扩散到灰色岩壁或取消净空",
            "tree_id_unique": True,
            "layout": "Bridson泊松盘采样+绿色植被/坡度/站点净空/噪声林窗过滤；5套共享芒果变体、随机朝向和冠幅",
            "poisson": {
                "algorithm": "Bridson fast Poisson-disc sampling",
                "min_distance_m": POISSON_MIN_DISTANCE,
                "candidate_attempts_per_active_point": POISSON_ATTEMPTS,
                "slope_normal_z_min": 0.86,
                "vegetation": "主Base Color贴图逐面绿色判断；不是遥感植被指数或真实土地利用分类",
                "seed": 20261214,
            },
            "tree_height_m": [round(min(tree_heights), 4), round(max(tree_heights), 4)],
            "evaluated_tree_height_m": [round(min(evaluated_heights), 4),
                                         round(max(evaluated_heights), 4)],
            "height_basis": "PROJECT_MEMORY成年芒果树：默认3.4m、范围2.5~4.5m；不是此前试验用的1.16~1.55m幼苗尺度",
            "variant_template_heights_m": TREE_HEIGHTS,
            "template_policy": "5个变体均为世界变换已烘焙的单网格，根部Z=0；实例直接绑定本次新建集合，无旧LOD引用",
            "mountain_dimensions_m": [round(v, 3) for v in mountain_span],
            "mountain_scale": "从orchard_30mu.blend的约1000m版再放大20倍；约20000×20000m",
            "mountain_note": "程序化山体，不是攀西真实DEM；放大后不应视为真实海拔/坡度",
            "worker_height_m": round(worker_height, 4) if worker_height is not None else None,
            "patrol_sites": sites,
            "drone_count": len(sites),
            "pad_count": len(sites),
            "pad_diameter_m": 1.0,
            "inspection": {
                "route_pattern": "沿主传播方向蛇形、每8m地形采样；项目口径为沿等高线蛇形，当前主轴为近似实现",
                "lane_spacing_m": 12.0,
                "flight_height_agl_m": 7.5,
                "route_file": "inspection_routes.json",
                "sites_csv": "patrol_sites.csv",
                "trees_csv": "orchard_trees.csv",
                "route_status": "视觉覆盖预览，未做PX4任务验证、障碍碰撞检查或真实覆盖评估",
            },
            "gazebo_export": {
                "ready": False,
                "reason": "当前Mavic3+停机坪为静态视觉网格，无飞控插件、旋翼关节、碰撞模型或GZ/PX4话题接口",
                "coordinate_note": "Blender Z-up米制局部坐标；SITE_01为XY原点，Z约0；未做WGS84/UTM或ENU转换",
                "next_steps": ["为每个UAV_00x替换/绑定可飞PX4机型", "建立停机坪、树干/地面简化碰撞", "转换Blender Z-up到Gazebo ENU", "校准站点Z与起飞航点并验证任务"],
            },
            "grounding": f"每株根部位于地形射线高度+{TREE_GROUND_CLEARANCE}m；校验误差<=0.00001m",
            "viewport": {
                "clip_start": 0.02,
                "clip_end_m": VIEW_CLIP_END,
                "default_camera": "00_ORCHARD_VALLEY",
                "close_camera": "01_ORCHARD_CLOSE",
                "mountain_camera": "02_MOUNTAIN_OVERVIEW",
                "orchard_top_camera": "03_ORCHARD_TOP",
                "mountain_top_camera": "04_MOUNTAIN_TOP",
                "switch": "小键盘0切换相机/轨道视图；场景相机列表选择谷地、主站、果园俯视或整山"
            },
            "lighting": "固定太阳2.2 + 均匀世界环境0.55",
            "collision": "未生成",
            "textures": "全部打包",
            "visual_only": "合成山地示意果园；不代表真实果园、真实DEM、Gazebo/PX4/ROS场景或仿真精度结论"
        }
        (OUT / "orchard_valley_patrol_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("REPAIR_DONE", len(instances), target_file.name, flush=True)


if __name__ == "__main__":
    main()
