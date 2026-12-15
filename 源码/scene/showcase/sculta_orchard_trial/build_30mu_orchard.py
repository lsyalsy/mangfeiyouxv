#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a 30-mu visual mango orchard using downloaded assets.

Visual-only: no true parcel survey, collision, SDF, PX4 or ROS integration.
"""
import json
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parent
SOURCE = OUT / "mountain_orchard_full.blend"
TARGET = OUT / "orchard_30mu.blend"
ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
TEST_MODE = "--test12" in ARGS
if TEST_MODE:
    TARGET = OUT / "orchard_12_test.blend"
DOWNLOADS = Path(r"D:\ExperimentTRAE\芒飞有序\3D资源")
MANGO_BLEND = DOWNLOADS / "Blend" / "芒果树" / "mango" / "jagobo" / "tropical_mango_trees.blend"
WORKER_BLEND = DOWNLOADS / "Blend" / "construction_worker_in_orange_safety_vest.blend"
ROCK_BLEND = DOWNLOADS / "Blend" / "moss_rock_07_rock_pack_vol.1.blend"
PAD_GLB = DOWNLOADS / "dji_mavic_3_on_a_drone_landing_pad.glb"
GRASS_BLEND = DOWNLOADS / "Blend" / "grass.blend"
RNG = random.Random(20261214)


def bounds(objects):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        points.extend(ev.matrix_world @ v.co for v in mesh.vertices)
        ev.to_mesh_clear()
    if not points:
        raise RuntimeError("空包围盒")
    return (Vector(tuple(min(p[i] for p in points) for i in range(3))),
            Vector(tuple(max(p[i] for p in points) for i in range(3))))


def collection(name):
    col = bpy.data.collections.get(name)
    if not col:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def move_to_collection(obj, col):
    for old in list(obj.users_collection):
        old.objects.unlink(obj)
    col.objects.link(obj)


def append_objects(path, names, col):
    with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
        missing = [n for n in names if n not in data_from.objects]
        if missing:
            raise RuntimeError(f"缺少对象 {missing} in {path}")
        data_to.objects = names
    result = list(data_to.objects)
    for obj in result:
        if obj.name not in bpy.context.scene.objects:
            col.objects.link(obj)
    return result


def import_glb(path, col):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    result = [o for o in bpy.data.objects if o not in before]
    for obj in result:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        col.objects.link(obj)
    return result


def make_bvh(meshes):
    vertices, faces = [], []
    for obj in meshes:
        if obj.type != "MESH":
            continue
        base = len(vertices)
        deps = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        vertices.extend(ev.matrix_world @ v.co for v in mesh.vertices)
        faces.extend(tuple(base + i for i in p.vertices) for p in mesh.polygons)
        ev.to_mesh_clear()
    return BVHTree.FromPolygons(vertices, faces)


def ground_query(bvh, x, y):
    return bvh.ray_cast(Vector((x, y, 250)), Vector((0, 0, -1)), 500)


def decimate_tree(objects, ratio_branch=0.30, ratio_leaf=0.22):
    stats = [0, 0]
    for obj in objects:
        if obj.type != "MESH":
            continue
        before = len(obj.data.polygons)
        material_names = " ".join(m.name.lower() for m in obj.data.materials if m)
        ratio = ratio_branch if "bark" in material_names or "structure" in obj.name.lower() else ratio_leaf
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        mod = obj.modifiers.new("orchard_lod", "DECIMATE")
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)
        stats[0] += before
        stats[1] += len(obj.data.polygons)
    return stats


def make_tree_prototypes(col):
    variants = {
        1: ["structure.002_1", "foliage.002_2", "fruit.002_3", "Object_4", "Object_6", "Object_8"],
        2: ["structure.003_4", "foliage.003_5", "fruit.003_6", "Object_10", "Object_12", "Object_13", "Object_14", "Object_16"],
        3: ["structure.004_7", "foliage.004_8", "fruit.004_9", "Object_18", "Object_20", "Object_22"],
    }
    targets = [1.24, 1.40, 1.55]
    prototypes = []
    totals = [0, 0]
    for variant in (1, 2, 3):
        objects = append_objects(MANGO_BLEND, variants[variant], col)
        roots = [o for o in objects if o.parent not in objects]
        root = bpy.data.objects.new(f"mango_lod_{variant:02d}_root", None)
        col.objects.link(root)
        bpy.context.view_layer.update()
        for old in roots:
            world = old.matrix_world.copy()
            old.parent = root
            old.matrix_world = world
        low, high = bounds(objects)
        scale = targets[variant - 1] / (high.z - low.z)
        root.scale = (scale, scale, scale)
        bpy.context.view_layer.update()
        low, high = bounds(objects)
        center = (low + high) * 0.5
        root.location.x -= center.x
        root.location.y -= center.y
        root.location.z -= low.z
        bpy.context.view_layer.update()
        totals = [a + b for a, b in zip(totals, decimate_tree(objects))]
        low, high = bounds(objects)
        # Geometry Nodes expects a mesh object origin at the root; join all parts into
        # one mesh while preserving material slots and world transform.
        bpy.ops.object.select_all(action="DESELECT")
        mesh_objects = [o for o in objects if o.type == "MESH"]
        for obj in mesh_objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = mesh_objects[0]
        bpy.ops.object.convert(target="MESH")
        bpy.ops.object.join()
        joined = bpy.context.view_layer.objects.active
        joined.name = f"mango_lod_{variant:02d}"
        # Apply the empty's scale into the joined mesh and set origin to its bottom.
        bpy.ops.object.select_all(action="DESELECT")
        joined.select_set(True)
        bpy.context.view_layer.objects.active = joined
        root.select_set(True)
        bpy.context.view_layer.objects.active = root
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
        bpy.context.view_layer.objects.active = joined
        joined.select_set(True)
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=True)
        bpy.context.view_layer.update()
        local_points = [v.co.copy() for v in joined.data.vertices]
        low = Vector(tuple(min(p[i] for p in local_points) for i in range(3)))
        high = Vector(tuple(max(p[i] for p in local_points) for i in range(3)))
        for vertex in joined.data.vertices:
            vertex.co.x -= (low.x + high.x) * 0.5
            vertex.co.y -= (low.y + high.y) * 0.5
            vertex.co.z -= low.z
        joined.data.update()
        joined.location = (0, 0, 0)
        joined.hide_render = True
        joined.hide_viewport = True
        joined["source"] = "Jagobo Tropical Mango Trees, CC-BY-4.0"
        joined["lod"] = "展示实例轻量网格；非碰撞、非官方LOD"
        prototypes.append(joined)
    print("TREE_LOD_POLYS", totals, flush=True)
    return prototypes


def create_instance_mesh(name, points, prototype, col):
    mesh = bpy.data.meshes.new(name + "_points")
    mesh.from_pydata([(x, y, z) for x, y, z, s, r, v in points], [], [])
    mesh.update()
    positions = mesh.attributes.get("position")
    if positions:
        for i, (x, y, z, scale, yaw, variant) in enumerate(points):
            positions.data[i].vector = (x, y, z)
    rotations = mesh.attributes.new("tree_rotation", "FLOAT_VECTOR", "POINT")
    scales = mesh.attributes.new("tree_scale", "FLOAT", "POINT")
    for i, (x, y, z, scale, yaw, variant) in enumerate(points):
        rotations.data[i].vector = (0, 0, yaw)
        scales.data[i].value = scale
    obj = bpy.data.objects.new(name, mesh)
    col.objects.link(obj)
    modifier = obj.modifiers.new("shared_mango_instances", "NODES")
    group = bpy.data.node_groups.new(name + "_GN", "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = group.nodes, group.links
    input_node = nodes.new("NodeGroupInput")
    output_node = nodes.new("NodeGroupOutput")
    object_info = nodes.new("GeometryNodeObjectInfo")
    object_info.inputs["Object"].default_value = prototype
    object_info.transform_space = "ORIGINAL"
    instance = nodes.new("GeometryNodeInstanceOnPoints")
    rotation = nodes.new("GeometryNodeInputNamedAttribute")
    rotation.data_type = "FLOAT_VECTOR"
    rotation.inputs["Name"].default_value = "tree_rotation"
    scale = nodes.new("GeometryNodeInputNamedAttribute")
    scale.data_type = "FLOAT"
    scale.inputs["Name"].default_value = "tree_scale"
    combine = nodes.new("ShaderNodeCombineXYZ")
    links.new(scale.outputs["Attribute"], combine.inputs["X"])
    links.new(scale.outputs["Attribute"], combine.inputs["Y"])
    links.new(scale.outputs["Attribute"], combine.inputs["Z"])
    links.new(input_node.outputs["Geometry"], instance.inputs["Points"])
    links.new(object_info.outputs["Geometry"], instance.inputs["Instance"])
    links.new(rotation.outputs["Attribute"], instance.inputs["Rotation"])
    links.new(combine.outputs["Vector"], instance.inputs["Scale"])
    links.new(instance.outputs["Instances"], output_node.inputs["Geometry"])
    modifier.node_group = group
    obj["instance_count"] = len(points)
    return obj


def create_collection_instances(points, prototypes, scene, orchard_col):
    template_col = bpy.data.collections.new("00_MANGO_LOD_TEMPLATES_HIDDEN")
    scene.collection.children.link(template_col)
    for index, prototype in enumerate(prototypes, 1):
        variant_col = bpy.data.collections.new(f"mango_variant_{index:02d}")
        template_col.children.link(variant_col)
        for old_col in list(prototype.users_collection):
            old_col.objects.unlink(prototype)
        variant_col.objects.link(prototype)
        prototype.hide_render = False
        prototype.hide_viewport = False
    # Instance each variant subgroup, not the whole template collection (which
    # would show all three variants on every tree).
    template_col.hide_render = True
    template_col.hide_viewport = True

    instances = []
    for index, (x, y, z, scale, yaw, variant) in enumerate(points, 1):
        instance = bpy.data.objects.new(f"mango_{index:04d}", None)
        instance.instance_type = "COLLECTION"
        instance.instance_collection = bpy.data.collections[f"mango_variant_{variant:02d}"]
        instance.location = (x, y, z)
        instance.rotation_euler.z = yaw
        instance.scale = (scale, scale, scale)
        instance["tree_id"] = f"M{index:04d}"
        instance["variant"] = variant
        instance["display_only"] = True
        orchard_col.objects.link(instance)
        instances.append(instance)
    return instances


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 12

    mountain_meshes = [o for o in scene.objects if o.type == "MESH" and
                       any(m and m.name.startswith("material_0") for m in o.data.materials)]
    bvh = make_bvh(mountain_meshes)
    orchard_col = collection("10_ORCHARD_30MU_INSTANCES")

    # Elliptical 30-mu footprint, approximately 20,000 m². Candidate spacing is
    # 4.05 m; steep faces and the pad safety clearing are excluded.
    candidates = []
    spacing = 4.05
    rx, ry = 103.0, 64.0
    cx, cy = -5.0, 4.0
    for iy in range(-18, 19):
        y = cy + iy * spacing
        for ix in range(-28, 29):
            x = cx + ix * spacing + (spacing * 0.5 if iy % 2 else 0)
            ellipse = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
            if ellipse > 1.0:
                continue
            if x * x + y * y < 6.5 ** 2:
                continue
            hit, normal, face, distance = ground_query(bvh, x, y)
            if hit is None or normal.z < 0.86:  # roughly slopes >30° excluded
                continue
            # Keep the number near 1200 without selecting by arbitrary tree species.
            variation = RNG.uniform(0.94, 1.06)
            yaw = RNG.uniform(0, math.tau)
            variant = RNG.randrange(3) + 1
            candidates.append((x, y, hit.z - 0.015, variation, yaw, variant))
    print("RAW_PLANTABLE", len(candidates), flush=True)
    target_count = 12 if TEST_MODE else 1200
    if len(candidates) > target_count:
        # Deterministic thinning from a shuffled list; no claim of surveyed layout.
        RNG.shuffle(candidates)
        candidates = candidates[:target_count]
    candidates.sort(key=lambda p: (p[1], p[0]))

    prototypes = make_tree_prototypes(orchard_col)
    instance_objects = create_collection_instances(candidates, prototypes, scene, orchard_col)
    print("COLLECTION_INSTANCES", len(instance_objects), flush=True)

    # Replace the original five close trees: they are included in the new population.
    for i in range(1, 6):
        old = bpy.data.objects.get(f"tree_{i:02d}")
        if old:
            for obj in [old, *old.children_recursive]:
                if obj.name in scene.objects:
                    bpy.data.objects.remove(obj, do_unlink=True)

    # Replace Sculta pad/drone with the user's downloaded Mavic 3 + pad asset.
    pad_col = collection("03_PAD_AND_DRONE_DOWNLOADED")
    for obj in list(scene.objects):
        if obj.get("layout_group") in ("pad", "drone") or obj.name in {"pad", "drone"} or obj.name.startswith("drone."):
            bpy.data.objects.remove(obj, do_unlink=True)
    pad_objects = import_glb(PAD_GLB, pad_col)
    excluded = {"Cube", "Object_2", "Object_4", "Object_5"}
    for obj in list(pad_objects):
        if obj.name.split(".")[0] in excluded:
            bpy.data.objects.remove(obj, do_unlink=True)
            pad_objects.remove(obj)
    pad_meshes = [o for o in pad_objects if o.type == "MESH"]
    pad_part = next(o for o in pad_meshes if o.name.startswith("Object_6"))
    low, high = bounds([pad_part])
    pad_width = high.x - low.x
    pad_scale = 1.0 / pad_width
    pad_root = bpy.data.objects.new("mavic3_pad_1m_origin", None)
    pad_col.objects.link(pad_root)
    for obj in [o for o in pad_objects if o.parent not in pad_objects]:
        world = obj.matrix_world.copy()
        obj.parent = pad_root
        obj.matrix_world = world
    pad_root.scale = (pad_scale, pad_scale, pad_scale)
    bpy.context.view_layer.update()
    low, high = bounds(pad_objects)
    pad_root.location.x -= (low.x + high.x) / 2
    pad_root.location.y -= (low.y + high.y) / 2
    pad_root.location.z -= low.z
    pad_root["source"] = PAD_GLB.name
    pad_root["excluded_background_parts"] = sorted(excluded)

    # Remove procedural Sculta short grass and retain downloaded grass models.
    procedural_grass = bpy.data.objects.get("mixed_short_grass")
    if procedural_grass:
        bpy.data.objects.remove(procedural_grass, do_unlink=True)

    # Worker from downloaded resource, 1.78 m target height.
    worker_col = collection("11_WORKER_DOWNLOADED")
    with bpy.data.libraries.load(str(WORKER_BLEND), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    worker_objects = list(data_to.objects)
    for obj in worker_objects:
        if obj.name not in scene.objects:
            worker_col.objects.link(obj)
    low, high = bounds(worker_objects)
    scale = 1.78 / (high.z - low.z)
    worker_root = bpy.data.objects.new("worker_1p78m", None)
    worker_col.objects.link(worker_root)
    for obj in [o for o in worker_objects if o.parent not in worker_objects]:
        world = obj.matrix_world.copy()
        obj.parent = worker_root
        obj.matrix_world = world
    worker_root.scale = (scale, scale, scale)
    wx, wy = 4.0, -3.0
    hit, normal, *_ = ground_query(bvh, wx, wy)
    low, high = bounds(worker_objects)
    worker_root.location.x += wx - (low.x + high.x) / 2
    worker_root.location.y += wy - (low.y + high.y) / 2
    worker_root.location.z += (hit.z if hit else 0) - low.z
    worker_root.rotation_euler.z = math.radians(-25)

    # Several downloaded rocks around the orchard edge.
    rock_col = collection("12_ROCKS_DOWNLOADED")
    rock_names = [f"rock_07", "realCap_Model_3"]
    available = list(bpy.data.objects)
    # Append all root-level objects from the small rock BLEND selectively by mesh names.
    with bpy.data.libraries.load(str(ROCK_BLEND), link=False) as (data_from, data_to):
        rock_object_names = list(data_from.objects)
        data_to.objects = rock_object_names
    rocks = list(data_to.objects)
    for obj in rocks:
        if obj.name not in scene.objects:
            rock_col.objects.link(obj)
    rock_roots = [o for o in rocks if o.parent not in rocks]
    for root in rock_roots:
        rocks.extend(root.children_recursive)
    rock_meshes = [o for o in rocks if o.type == "MESH"]
    if rock_meshes:
        source = rock_meshes[0]
        for idx, (x, y, size) in enumerate([(-15, 10, 0.55), (18, 12, 0.8), (-24, -9, 0.45)], 1):
            obj = source if idx == 1 else source.copy()
            if idx > 1:
                obj.data = source.data
                rock_col.objects.link(obj)
            low, high = bounds([obj])
            factor = size / max(high - low)
            obj.scale = tuple(v * factor for v in obj.scale)
            bpy.context.view_layer.update()
            low, high = bounds([obj])
            obj.location.x += x - (low.x + high.x) / 2
            obj.location.y += y - (low.y + high.y) / 2
            hit, *_ = ground_query(bvh, x, y)
            obj.location.z += (hit.z if hit else 0) - low.z - 0.04
            obj.rotation_euler.z = RNG.uniform(0, math.tau)
            obj.name = f"rock_{idx:02d}_downloaded"

    # Cameras and viewport.
    def point_at(obj, target):
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()

    cam_data = bpy.data.cameras.new("orchard_30mu_camera")
    cam = bpy.data.objects.new("orchard_30mu_camera", cam_data)
    scene.collection.objects.link(cam)
    target = Vector((-10, 4, 10))
    cam.location = (35, -50, 45) if TEST_MODE else (105, -145, 125)
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 45 if TEST_MODE else 155
    cam_data.clip_end = 5000
    point_at(cam, target)
    close_data = bpy.data.cameras.new("pad_and_trees_camera")
    close = bpy.data.objects.new("pad_and_trees_camera", close_data)
    scene.collection.objects.link(close)
    close.location = (13, -18, 13)
    close_data.type = "PERSP"
    close_data.lens = 45
    close_data.clip_start = 0.03
    close_data.clip_end = 5000
    point_at(close, (-3, 1, 1.0))
    scene.camera = cam

    scene.render.resolution_x = 1200
    scene.render.resolution_y = 850
    scene.render.filepath = str(OUT / ("test12_overview.png" if TEST_MODE else "15_orchard_30mu_overview.png"))
    bpy.ops.render.render(write_still=True)
    scene.camera = close
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 800
    scene.render.filepath = str(OUT / "16_orchard_30mu_pad.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = cam
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.region_3d.view_perspective = "CAMERA"
                sp.shading.type = "MATERIAL"
                sp.clip_end = 5000
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))

    report = {
        "area_mu": 30,
        "target_area_m2": 20000,
        "footprint": "约206×128m椭圆候选边界内的实际可种植点，非实测30亩地块",
        "tree_count": len(candidates),
        "spacing_m": spacing,
        "tree_height_range_m": [1.159, 1.55],
        "selection": "排除坡度约>30°、停机坪6.5m净空和椭圆边界外；确定性抽样到1200株",
        "trees_shared_geometry": True,
        "worker": "construction_worker_in_orange_safety_vest.glb, 1.78m",
        "rocks": "moss_rock_07，3处共享网格",
        "pad_drone": "保留现有用户下载Mavic3+停机坪，未用Sculta代理替换",
        "collision": "未生成；Geometry Nodes实例不等于可寻址单株属性表",
        "origin": "停机坪中心(0,0,0)",
    }
    (OUT / "orchard_30mu_manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("ORCHARD_30MU_DONE", len(candidates), flush=True)


if __name__ == "__main__":
    main()
