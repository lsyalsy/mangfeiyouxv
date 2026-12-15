#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Double tree scale and halve planting density inside the original annotation."""
import csv
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT))
import repair_natural_orchard as repair  # noqa: E402
import plant_annotated_blocks as base  # noqa: E402

SOURCE = OUT / "orchard_annotated_blocks.blend"
TARGET = OUT / "orchard_annotated_2x.blend"
EXACT_REGION = OUT / "planting_region_exact.json"
EXACT_MASK = OUT / "planting_region_mask_exact.png"
TREE_SCALE = 2.0
SPACING = 8.5
ROAD_WIDTH = 5.0
ROAD_SHOULDER = 1.0
FLIGHT_AGL = 12.5

# Inherit the established block/road orientation but use the exact original mask.
base.REGION_FILE = EXACT_REGION
base.SPACING = SPACING
base.ROAD_WIDTH = ROAD_WIDTH
base.ROAD_SHOULDER = ROAD_SHOULDER
base.TARGET = TARGET


class Region2X(base.Region):
    def __init__(self, bvh, mountain_meshes):
        super().__init__(bvh, mountain_meshes)
        exact = json.loads(EXACT_REGION.read_text(encoding="utf-8"))
        self.width = exact["width"]
        self.height = exact["height"]
        image = bpy.data.images.load(str(EXACT_MASK), check_existing=False)
        import numpy as np
        pixels = np.empty(self.width*self.height*4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        self.alpha = pixels[3::4].reshape(self.height, self.width)


def read_existing_roads(region):
    objects = [o for o in bpy.data.objects if o.type == "MESH" and o.name.startswith("ROAD_")]
    if not objects:
        raise RuntimeError("当前场景没有可复用的道路")
    for obj in objects:
        # Every road mesh was built as a connected ribbon along 4 m samples.
        # Recover centerline segments from successive quad center vertices.
        bpy.context.view_layer.update()
        verts = [obj.matrix_world @ v.co for v in obj.data.vertices]
        for i in range(0, len(verts)-3, 2):
            a = (verts[i] + verts[i+1]) * 0.5
            b = (verts[i+2] + verts[i+3]) * 0.5
            region.road_segments.append(((a.x,a.y),(b.x,b.y)))
    print("EXISTING_ROAD_SEGMENTS", len(region.road_segments), flush=True)
    return objects


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 10
    mountain_meshes = [o for o in scene.objects if o.type == "MESH"
                       and any(c.name == "01_MOUNTAIN_VISUAL" for c in o.users_collection)]
    bvh, _ = repair.make_terrain(mountain_meshes)
    region = Region2X(bvh, mountain_meshes)
    read_existing_roads(region)

    sites = []
    for i in range(1,6):
        root = bpy.data.objects[f"SITE_{i:02d}"]
        sites.append({"site_id": root.get("site_id"), "drone_id": root.get("drone_id"),
                      "x": root.location.x, "y": root.location.y,
                      "terrain_z": root.location.z, "root_object": root.name,
                      "pad_object": f"PAD_{i:02d}_VISUAL",
                      "drone_object": f"UAV_{i:03d}_VISUAL"})

    # A dedicated deterministic RNG for this variant.
    base.RNG = __import__("random").Random(20261215)
    points = base.poisson_points(region, sites)
    print("PLANTING_2X_POINTS", len(points), "previous", 9705, flush=True)

    for obj in list(scene.objects):
        if obj.instance_type == "COLLECTION" and obj.name.startswith("mango_"):
            bpy.data.objects.remove(obj, do_unlink=True)
    variants = []
    for i, height in enumerate(repair.TREE_HEIGHTS, 1):
        col = bpy.data.collections[f"mango_variant_{i:02d}"]
        tree = next(o for o in col.objects if o.type == "MESH")
        variants.append({"collection": col, "tree": tree, "height": height})
    instances = repair.create_instances(points, scene, repair.get_collection("10_ORCHARD_NATURAL"),
                                        variants, bvh, scale_multiplier=TREE_SCALE)
    minimum = base.validate_spacing(instances)
    missions = repair.build_inspection_routes(points, sites, bvh, scene,
                                              flight_agl=FLIGHT_AGL, lane_spacing=14.0)

    valley, top, center, span, mountain = base.configure_cameras(scene, instances, sites, mountain_meshes)
    # Pull the close camera back enough for the doubled crowns.
    close = bpy.data.objects.get("01_MAIN_SITE_CLOSE")
    if close:
        main = sites[len(sites)//2]
        close.location = (main["x"]+20, main["y"]-30, main["terrain_z"]+14)
        repair.point_at(close, Vector((main["x"]-3, main["y"]+1, main["terrain_z"]+4)))

    scene.camera = valley
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT/"40_annotated_2x_overview.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = top
    scene.render.resolution_x = 1400
    scene.render.resolution_y = 1100
    scene.render.filepath = str(OUT/"41_annotated_2x_top.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = close
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT/"42_annotated_2x_close.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = valley

    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))

    with (OUT/"annotated_2x_trees.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer=csv.writer(f)
        writer.writerow(["tree_id","variant","x","y","ground_z","actual_height_m","scale_multiplier"])
        for o in instances:
            writer.writerow([o["tree_id"],o["variant"],round(o.location.x,5),round(o.location.y,5),
                             round(o["ground_z"],5),round(o["actual_height_m"],5),TREE_SCALE])
    (OUT/"annotated_2x_inspection_routes.json").write_text(json.dumps({
        "coordinate_system":"Blender Z-up metres, local site coordinates; not geo-referenced",
        "status":"Visual coverage preview, not PX4 validated",
        "flight_height_agl_m":FLIGHT_AGL,
        "sites":sites,"missions":missions,
    },ensure_ascii=False,indent=2),encoding="utf-8")
    heights=[o["actual_height_m"] for o in instances]
    manifest={
        "scene":TARGET.name,
        "source_boundary":"最初注记层全部732点，精确蒙版planting_region_mask_exact.png；未使用147点抽样轮廓",
        "tree_count":len(instances),
        "previous_tree_count":9705,
        "density_ratio":round(len(instances)/9705,4),
        "tree_scale_multiplier":TREE_SCALE,
        "tree_height_m":[round(min(heights),4),round(max(heights),4)],
        "spacing_min_target_m":SPACING,
        "nearest_neighbor_min_measured_m":round(minimum,4),
        "roads":"复用上一版1条主路+3条横向路；宽度5m；未改变道路形状",
        "sites":sites,
        "flight_height_agl_m":FLIGHT_AGL,
        "default_camera":valley.name,
        "textures":"全部打包",
        "gazebo_ready":False,
        "visual_only":"树高按用户要求加倍，超出此前项目成年树参数；不代表真实树高或实测地块",
    }
    (OUT/"orchard_annotated_2x_manifest.json").write_text(
        json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("ANNOTATED_2X_DONE",len(instances),TARGET.name,flush=True)


if __name__ == "__main__":
    main()
