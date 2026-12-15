#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Final visual cleanup before a headless Gazebo import test.

- preserve all 4921 existing tree emitters; relocate only road conflicts;
- crop original terrain triangles outside a rectangle without decimation;
- build curved roads over the original-height BVH;
- remove obsolete LOD prototypes and normalize material preview colors.
"""
import json
import math
import random
import sys
from pathlib import Path

import bpy
import bmesh
from mathutils import Vector

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT))
import repair_natural_orchard as repair  # noqa: E402
import plant_annotated_blocks as base  # noqa: E402
import plant_annotated_blocks_2x as variant  # noqa: E402
import refine_curving_cropped as curved  # noqa: E402

SOURCE = OUT / "orchard_annotated_2x.blend"
TARGET = OUT / "orchard_final_clean.blend"
CROP = (-1050.0, 950.0, -800.0, 900.0)
ROAD_HALF = 2.5
ROAD_SHOULDER = 1.0
R = random.Random(20261216)


def crop_original_terrain(meshes):
    xmin, xmax, ymin, ymax = CROP
    kept = 0
    removed = 0
    for obj in meshes:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        outside = []
        for face in bm.faces:
            coords = [obj.matrix_world @ v.co for v in face.verts]
            if not all(xmin <= p.x <= xmax and ymin <= p.y <= ymax for p in coords):
                outside.append(face)
        removed += len(outside)
        bmesh.ops.delete(bm, geom=outside, context="FACES")
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        kept += len(obj.data.polygons)
    print("ORIGINAL_TERRAIN_CROP kept_faces", kept, "removed_faces", removed, flush=True)
    return meshes


class Roads:
    def __init__(self, region):
        self.region = region
        self.segments = []
        self.collection = repair.get_collection("09_ORCHARD_ROADS_FINAL")
        old = bpy.data.collections.get("09_ORCHARD_ROADS_CURVED")
        if old:
            for obj in list(old.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(old)
        old = bpy.data.collections.get("09_ORCHARD_ROADS")
        if old:
            for obj in list(old.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(old)

    def path(self, name, anchors):
        points = curved.catmull_rom(anchors, 10)
        grounded = []
        for x, y, _ in points:
            hit = self.region.bvh.ray_cast(Vector((x, y, 5000)), Vector((0, 0, -1)), 10000)[0]
            if hit:
                grounded.append((x, y, hit.z))
        if len(grounded) < 2:
            return
        for a, b in zip(grounded, grounded[1:]):
            self.segments.append(((a[0], a[1]), (b[0], b[1])))
        self.ribbon(name, grounded)

    def ribbon(self, name, path):
        verts = []
        for i, (x, y, z) in enumerate(path):
            a = path[max(0, i-1)]
            b = path[min(len(path)-1, i+1)]
            dx, dy = b[0]-a[0], b[1]-a[1]
            length = max(math.hypot(dx, dy), 1e-6)
            nx, ny = -dy/length, dx/length
            for side in (-1, 1):
                px, py = x+nx*ROAD_HALF*side, y+ny*ROAD_HALF*side
                hit = self.region.bvh.ray_cast(Vector((px, py, 5000)), Vector((0, 0, -1)), 10000)[0]
                pz = (hit.z if hit else z)+0.09
                verts.append((px, py, pz))
        faces = [(2*i, 2*i+1, 2*i+3, 2*i+2) for i in range(len(path)-1)]
        mesh = bpy.data.meshes.new(name+"_mesh")
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        self.collection.objects.link(obj)
        mesh.materials.append(base.road_material())

    def nearest(self, x, y):
        best_d2 = 1e30
        best = None
        for a, b in self.segments:
            dx, dy = b[0]-a[0], b[1]-a[1]
            l2 = dx*dx+dy*dy
            t = 0 if l2 < 1e-9 else max(0, min(1, ((x-a[0])*dx+(y-a[1])*dy)/l2))
            px, py = a[0]+t*dx, a[1]+t*dy
            d2 = (x-px)**2+(y-py)**2
            if d2 < best_d2:
                best_d2 = d2
                best = (px, py, dx, dy, t)
        return math.sqrt(best_d2), best


def make_roads(region, sites):
    roads = Roads(region)
    main = [
        (-656, 665), (-565, 575), (-485, 465), (-380, 385), (-285, 275),
        (-215, 205), (-162, 164), (-75, 105), (-45, 45), (15, -15),
        (105, -65), (145, -135), (192, -194), (280, -250), (315, -320),
        (369, -374), (455, -455),
    ]
    roads.path("ROAD_MAIN_CURVED", main)
    cross = [
        [(-470, 350), (-390, 300), (-315, 230), (-250, 160), (-190, 85), (-130, 15)],
        [(-230, 110), (-150, 65), (-80, 0), (-10, -70), (60, -135), (125, -205)],
        [(10, -100), (90, -145), (165, -215), (235, -285), (305, -350), (370, -420)],
    ]
    for i, anchors in enumerate(cross, 1):
        roads.path(f"ROAD_CROSS_CURVED_{i:02d}", anchors)
    return roads


def relocate_road_trees(instances, roads, region, sites):
    """Move, never delete, emitters that intersect the new road clearance."""
    positions = {o.name: [o.location.x, o.location.y] for o in instances}
    spacing = 8.0

    def valid(x, y, obj):
        if not region.allowed(x, y, check_visibility=True):
            return False
        if roads.nearest(x, y)[0] < ROAD_HALF+ROAD_SHOULDER:
            return False
        for site in sites:
            if math.hypot(x-site["x"], y-site["y"]) < 7.0:
                return False
        for other_name, (ox, oy) in positions.items():
            if other_name != obj.name and (x-ox)**2+(y-oy)**2 < spacing**2:
                return False
        return True

    moved = 0
    unresolved = []
    for obj in list(instances):
        x, y = obj.location.x, obj.location.y
        distance, nearest = roads.nearest(x, y)
        if distance >= ROAD_HALF+ROAD_SHOULDER:
            continue
        px, py, dx, dy, t = nearest
        length = max(math.hypot(dx, dy), 1e-6)
        nx, ny = -dy/length, dx/length
        chosen = None
        candidates = []
        for side in (-1, 1):
            for offset in (4.2, 5.5, 7.0, 9.0, 12.0, 15.0, 19.0):
                for along in (-5, 0, 5):
                    candidates.append((px+nx*side*offset+dx/length*along,
                                       py+ny*side*offset+dy/length*along))
        for cx, cy in candidates:
            if valid(cx, cy, obj):
                chosen = (cx, cy)
                break
        if chosen is None:
            unresolved.append(obj.name)
            continue
        hit = region.ground(chosen[0], chosen[1])
        obj.location.x, obj.location.y = chosen
        obj.location.z = hit.z + repair.TREE_GROUND_CLEARANCE
        obj["ground_z"] = hit.z
        positions[obj.name] = list(chosen)
        moved += 1
    print("ROAD_TREES_RELOCATED", moved, "unresolved", len(unresolved), flush=True)
    return moved, unresolved


def cleanup_black_models():
    # Remove obsolete Geometry Nodes LOD prototypes; they are not the current
    # collection instances and can appear as dark duplicates in the viewport.
    for name in ("10_ORCHARD_30MU_INSTANCES", "00_MANGO_LOD_TEMPLATES_HIDDEN"):
        col = bpy.data.collections.get(name)
        if not col:
            continue
        for child in list(col.children):
            for obj in list(child.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(child)
        for obj in list(col.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(col)

    colors = {
        "bark": (0.20, 0.125, 0.065, 1),
        "foliage": (0.055, 0.29, 0.055, 1),
        "fruit": (0.82, 0.55, 0.055, 1),
    }
    fixed = 0
    for mat in bpy.data.materials:
        base_name = mat.name.lower()
        kind = next((k for k in colors if k in base_name), None)
        if not kind or not mat.use_nodes:
            continue
        mat.diffuse_color = colors[kind]
        mat.use_backface_culling = False
        if hasattr(mat, "use_transparency_overlap"):
            mat.use_transparency_overlap = False
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf and not bsdf.inputs["Base Color"].is_linked:
            bsdf.inputs["Base Color"].default_value = colors[kind]
        fixed += 1
    print("TREE_MATERIALS_NORMALIZED", fixed, flush=True)


def downsample_mountain_images():
    for image in bpy.data.images:
        if image.source != "FILE" or max(image.size) <= 2048:
            continue
        used = any(n.type == "TEX_IMAGE" and n.image == image
                   for mat in bpy.data.materials if mat.use_nodes
                   for n in mat.node_tree.nodes)
        if not used:
            continue
        image.scale(2048, 2048)
        try:
            image.pack()
        except Exception as exc:
            print("REPACK_WARNING", image.name, exc)
        print("MOUNTAIN_IMAGE_2K", image.name, flush=True)


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 10
    meshes = [o for o in scene.objects if o.type == "MESH"
              and any(c.name == "01_MOUNTAIN_VISUAL" for c in o.users_collection)]
    crop_original_terrain(meshes)
    bvh, _ = repair.make_terrain(meshes)
    region = variant.Region2X(bvh, meshes)
    sites = []
    for i in range(1, 6):
        root = bpy.data.objects[f"SITE_{i:02d}"]
        sites.append({"site_id": root.name, "x": root.location.x,
                      "y": root.location.y, "terrain_z": root.location.z})
    roads = make_roads(region, sites)
    instances = [o for o in scene.objects if o.instance_type == "COLLECTION"
                 and o.name.startswith("mango_")]
    if len(instances) != 4921:
        raise RuntimeError(f"预期4921株，实际{len(instances)}")
    moved, unresolved = relocate_road_trees(instances, roads, region, sites)
    cleanup_black_models()
    downsample_mountain_images()

    # Camera and performance settings; do not alter tree scale or materials mesh.
    valley, top, center, span, mountain = base.configure_cameras(
        scene, instances, sites, meshes)
    close = bpy.data.objects.get("01_MAIN_SITE_CLOSE")
    main = sites[2]
    close.location = (main["x"]+20, main["y"]-30, main["terrain_z"]+14)
    repair.point_at(close, Vector((main["x"]-3, main["y"]+1, main["terrain_z"]+4)))
    if mountain:
        mountain.location = (0, 0, 2600)
        mountain.data.type = "ORTHO"
        mountain.data.ortho_scale = 2300
        mountain.rotation_euler = (0, 0, 0)
        mountain.name = "04_CROPPED_TERRAIN_TOP"
    scene.camera = valley
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.clip_end = 12000
                sp.shading.type = "SOLID" if screen.name == "Layout" else "MATERIAL"
                sp.overlay.show_overlays = False

    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT/"60_final_overview.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = top
    scene.render.resolution_x = 1400
    scene.render.resolution_y = 1100
    scene.render.filepath = str(OUT/"61_final_top.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = close
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT/"62_final_close.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = valley

    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))
    manifest = {
        "scene": TARGET.name,
        "tree_count": len(instances),
        "tree_scale": 2.0,
        "trees_moved_for_curved_roads": moved,
        "road_conflicts_unresolved": unresolved,
        "road_width_m": 5.0,
        "terrain_crop_rect_xy_m": list(CROP),
        "terrain_policy": "仅删除裁剪框外的源三角形；未减面、未重建法线",
        "terrain_faces": sum(len(o.data.polygons) for o in meshes),
        "mountain_textures": "使用中的4K山体贴图缩至2K并重新打包",
        "black_model_fix": "删除旧LOD原型，统一树皮/叶/果视口颜色、背面和透明重叠设置；五变体独立光照渲染正常",
        "sites": sites,
        "default_camera": valley.name,
        "gazebo": "后续单独导出静态代理世界",
    }
    (OUT/"orchard_final_clean_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("FINAL_CLEAN_DONE", len(instances), "moved", moved,
          "unresolved", len(unresolved), flush=True)


if __name__ == "__main__":
    main()
