#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plant the user's annotated screen region with road-separated mango blocks.

The annotation was drawn in Blender's screen/3D-cursor plane, so the authoritative
boundary is a screen mask plus the stored view projection. Candidate tree positions
are vertical-ray grounded, projected into that mask, and tested for first-hit
visibility to avoid planting on terrain hidden behind another mountain.
"""
import csv
import json
import math
import random
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT))
import repair_natural_orchard as repair  # noqa: E402

SOURCE = OUT / "orchard_valley_patrol.blend"
REGION_FILE = OUT / "planting_region.json"
SAMPLE_FILE = OUT / "annotated_visible_region.json"
TARGET = OUT / "orchard_annotated_blocks.blend"
RNG = random.Random(20261215)

SPACING = 6.0
ROAD_WIDTH = 5.0
ROAD_SHOULDER = 1.0
ROAD_YAW = math.radians(-45.36)
PAD_CLEARANCE = 10.0


class Region:
    def __init__(self, bvh, mountain_meshes):
        self.bvh = bvh
        data = json.loads(REGION_FILE.read_text(encoding="utf-8"))
        self.width = data["width"]
        self.height = data["height"]
        self.view = Matrix(data["view_matrix"])
        self.projection = Matrix(data["projection_matrix"])
        self.view_projection = self.projection @ self.view
        # Stored projection maps to the original viewport pixel rectangle.
        # Normalize NDC directly so later headless window-size changes do not
        # alter the annotation registration.
        self.camera = Vector(data["camera"])
        image = bpy.data.images.load(str(OUT / "planting_region_mask.png"), check_existing=False)
        pixels = np.empty(self.width * self.height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        self.alpha = pixels[3::4].reshape(self.height, self.width)
        if SAMPLE_FILE.exists():
            samples = json.loads(SAMPLE_FILE.read_text(encoding="utf-8"))["samples"]
            self.u_min = min(self.u(q[0], q[1]) for q in samples) - 12
            self.u_max = max(self.u(q[0], q[1]) for q in samples) + 12
            self.v_min = min(self.v(q[0], q[1]) for q in samples) - 12
            self.v_max = max(self.v(q[0], q[1]) for q in samples) + 12
        else:
            self.u_min, self.u_max = -950, 700
            self.v_min, self.v_max = -420, 420
        self.road_segments = []
        self.road_paths = []

    @staticmethod
    def u(x, y):
        return math.cos(ROAD_YAW) * x + math.sin(ROAD_YAW) * y

    @staticmethod
    def v(x, y):
        return -math.sin(ROAD_YAW) * x + math.cos(ROAD_YAW) * y

    @staticmethod
    def xy(u, v):
        return (math.cos(ROAD_YAW) * u - math.sin(ROAD_YAW) * v,
                math.sin(ROAD_YAW) * u + math.cos(ROAD_YAW) * v)

    def ground(self, x, y):
        hit, normal, face, distance = self.bvh.ray_cast(
            Vector((x, y, 5000)), Vector((0, 0, -1)), 10000)
        if hit is None or normal.z < 0.78:
            return None
        return hit

    def on_screen(self, x, y, z, lift=1.5):
        clip = self.view_projection @ Vector((x, y, z + lift, 1.0))
        if clip.w <= 0:
            return False
        ndc_x = clip.x / clip.w
        ndc_y = clip.y / clip.w
        ix = int((ndc_x + 1.0) * 0.5 * self.width)
        iy = int((ndc_y + 1.0) * 0.5 * self.height)
        if ix < 1 or iy < 1 or ix >= self.width - 1 or iy >= self.height - 1:
            return False
        return self.alpha[iy, ix] > 0.5

    def visible(self, hit):
        target = hit + Vector((0, 0, 1.0))
        direction = target - self.camera
        distance = direction.length
        direction.normalize()
        first, normal, face, ray_distance = self.bvh.ray_cast(
            self.camera, direction, min(distance + 3.0, 60000))
        return first is not None and (first - hit).length <= 3.0

    def allowed(self, x, y, check_visibility=True):
        hit = self.ground(x, y)
        if hit is None or not self.on_screen(x, y, hit.z):
            return None
        if check_visibility and not self.visible(hit):
            return None
        return hit

    def add_road(self, name, u0, u1, fixed_v=0.0, cross=False):
        """Sample a straight road in local block coordinates; omit invalid runs."""
        step = 4.0
        length = abs(u1 - u0)
        count = max(1, math.ceil(length / step))
        centers = []
        for i in range(count + 1):
            t = i / count
            a = u0 + (u1 - u0) * t
            u, v = (fixed_v, a) if cross else (a, fixed_v)
            x, y = self.xy(u, v)
            hit = self.allowed(x, y, check_visibility=False)
            if hit is not None:
                centers.append((x, y, hit.z))
            else:
                centers.append(None)

        paths = []
        run = []
        for item in centers + [None]:
            if item is not None:
                run.append(item)
            elif len(run) >= 2:
                paths.append(run)
                run = []
            else:
                run = []
        created = []
        for index, path in enumerate(paths):
            self.road_paths.append(path)
            for a, b in zip(path, path[1:]):
                self.road_segments.append(((a[0], a[1]), (b[0], b[1])))
            obj = self.make_road_mesh(f"{name}_{index + 1:02d}", path)
            if obj:
                created.append(obj)
        return created, centers

    def make_road_mesh(self, name, path):
        half = ROAD_WIDTH * 0.5
        vertices = []
        for i, (x, y, z) in enumerate(path):
            a = path[max(0, i - 1)]
            b = path[min(len(path) - 1, i + 1)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = max(math.hypot(dx, dy), 1e-6)
            nx, ny = -dy / length, dx / length
            for side in (-1, 1):
                px, py = x + nx * half * side, y + ny * half * side
                ground = self.ground(px, py)
                pz = ground.z + 0.075 if ground else z + 0.075
                vertices.append((px, py, pz))
        faces = [(2*i, 2*i+1, 2*i+3, 2*i+2) for i in range(len(path)-1)]
        mesh = bpy.data.meshes.new(name + "_mesh")
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        repair.get_collection("09_ORCHARD_ROADS").objects.link(obj)
        mesh.materials.append(road_material())
        return obj

    def distance_to_road(self, x, y):
        if not self.road_segments:
            return 1e9
        best = 1e9
        for a, b in self.road_segments:
            dx, dy = b[0] - a[0], b[1] - a[1]
            length2 = dx * dx + dy * dy
            t = 0.0 if length2 < 1e-9 else ((x-a[0])*dx + (y-a[1])*dy) / length2
            t = max(0.0, min(1.0, t))
            px, py = a[0] + t*dx, a[1] + t*dy
            best = min(best, math.hypot(x-px, y-py))
        return best


def road_material():
    mat = bpy.data.materials.get("Road_Compacted_Earth")
    if mat:
        return mat
    mat = bpy.data.materials.new("Road_Compacted_Earth")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = 0.96
    coord = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 1.8
    noise.inputs["Detail"].default_value = 3.0
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.12, 0.085, 0.052, 1)
    ramp.color_ramp.elements[1].color = (0.30, 0.235, 0.155, 1)
    links.new(coord.outputs["Object"], noise.inputs["Vector"])
    links.new(noise.outputs[0], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def find_sites(region, main_centers):
    # Use only centers belonging to actual continuous road meshes. Sampling
    # the full bounding interval would select gaps outside the annotation.
    candidates = [p for path in region.road_paths for p in path
                  if abs(region.v(p[0], p[1])) < 1e-4]
    if len(candidates) < 5:
        raise RuntimeError("有效主路点不足，无法布置5个站点")
    candidates.sort(key=lambda p: region.u(p[0], p[1]))
    # Greedily maximize coverage along the available road while keeping at
    # least 35 m between stations, then deterministically select five.
    selected = [candidates[0]]
    for p in candidates[1:]:
        if all(math.hypot(p[0]-q[0], p[1]-q[1]) >= 35 for q in selected):
            selected.append(p)
    if len(selected) < 5:
        indices = [round(i*(len(candidates)-1)/4) for i in range(5)]
        selected = [candidates[i] for i in indices]
    else:
        indices = [round(i*(len(selected)-1)/4) for i in range(5)]
        selected = [selected[i] for i in indices]
    sites = []
    for i, p in enumerate(selected[:5], 1):
        sites.append({"site_id": f"SITE_{i:02d}", "drone_id": f"UAV_{i:03d}",
                      "x": p[0], "y": p[1], "terrain_z": p[2]})
    return sites


def move_existing_sites(sites):
    for site in sites:
        root = bpy.data.objects.get(site["site_id"])
        if not root:
            raise RuntimeError(f"缺少站点对象 {site['site_id']}")
        root.location = (site["x"], site["y"], site["terrain_z"])
        bpy.context.view_layer.update()
        site["root_object"] = root.name
        site["pad_object"] = f"PAD_{int(site['site_id'][-2:]):02d}_VISUAL"
        site["drone_object"] = f"{site['drone_id']}_VISUAL"
        site["drone_world_xyz"] = [round(v, 5) for v in bpy.data.objects[site["drone_object"]].matrix_world.translation]

    # Keep the human scale reference beside the central active patrol station.
    worker = bpy.data.objects.get("worker_1p78m")
    if worker and len(sites) >= 3:
        site = sites[len(sites)//2]
        low, high = repair.bounds([worker, *worker.children_recursive])
        worker.location.x += site["x"] + 4.0 - low.x
        worker.location.y += site["y"] - 3.0 - low.y
        worker.location.z += site["terrain_z"] + 0.01 - low.z
        bpy.context.view_layer.update()


def poisson_points(region, sites):
    """Fill the annotated region without a target-count quota."""
    cell_size = SPACING / math.sqrt(2.0)
    grid = {}
    active = []
    points = []

    def key(u, v):
        return math.floor(u/cell_size), math.floor(v/cell_size)

    def far(u, v):
        gu, gv = key(u, v)
        for iu in range(gu-2, gu+3):
            for iv in range(gv-2, gv+3):
                other = grid.get((iu, iv))
                if other is None:
                    continue
                pu, pv = points[other][3], points[other][4]
                if (u-pu)**2 + (v-pv)**2 < SPACING**2:
                    return False
        return True

    def site_clear(x, y):
        for site in sites:
            radius = PAD_CLEARANCE if site["site_id"] == "SITE_01" else 8.0
            if (x-site["x"])**2 + (y-site["y"])**2 < radius**2:
                return False
        return True

    def accept(u, v):
        x, y = region.xy(u, v)
        if region.distance_to_road(x, y) < ROAD_WIDTH*0.5 + ROAD_SHOULDER:
            return None
        if not site_clear(x, y):
            return None
        hit = region.allowed(x, y, check_visibility=True)
        if hit is None:
            return None
        # Very sparse natural gaps, much smaller than the road separators.
        if repair.value_noise(x+17.0, y-9.0, 26.0) > 0.86 and RNG.random() < 0.45:
            return None
        return hit

    first = None
    for _ in range(30000):
        u, v = RNG.uniform(region.u_min, region.u_max), RNG.uniform(region.v_min, region.v_max)
        if far(u, v):
            hit = accept(u, v)
            if hit:
                first = (u, v, hit)
                break
    if first is None:
        raise RuntimeError("未找到首个可种植点")
    u, v, hit = first
    points.append((hit.x, hit.y, hit.z, u, v))
    grid[key(u, v)] = 0
    active.append(0)

    attempts = 30
    while active and len(points) < 30000:
        ai = RNG.randrange(len(active))
        index = active[ai]
        pu, pv = points[index][3], points[index][4]
        accepted = False
        for _ in range(attempts):
            angle = RNG.uniform(0, math.tau)
            radius = RNG.uniform(SPACING, 2*SPACING)
            u, v = pu+radius*math.cos(angle), pv+radius*math.sin(angle)
            if not (region.u_min <= u <= region.u_max and region.v_min <= v <= region.v_max):
                continue
            if not far(u, v):
                continue
            hit = accept(u, v)
            if hit is None:
                continue
            new_index = len(points)
            points.append((hit.x, hit.y, hit.z, u, v))
            grid[key(u, v)] = new_index
            active.append(new_index)
            accepted = True
            if new_index % 1000 == 0:
                print("TREES_GENERATED", new_index, flush=True)
            break
        if not accepted:
            active.pop(ai)
    print("POISSON_FILLED", len(points), "road_segments", len(region.road_segments), flush=True)
    return [(x, y, z, 0) for x, y, z, u, v in points]


def validate_spacing(instances):
    grid = {}
    cell = SPACING
    minimum = 1e9
    for obj in instances:
        x, y = obj.location.x, obj.location.y
        key = (math.floor(x/cell), math.floor(y/cell))
        for ix in range(key[0]-1, key[0]+2):
            for iy in range(key[1]-1, key[1]+2):
                for other in grid.get((ix, iy), []):
                    minimum = min(minimum, math.hypot(x-other[0], y-other[1]))
        grid.setdefault(key, []).append((x, y))
    if minimum < SPACING - 0.03:
        raise RuntimeError(f"最小树距校验失败: {minimum}")
    print("TREE_MIN_DISTANCE", round(minimum, 4), flush=True)
    return minimum


def configure_cameras(scene, instances, sites, mountain_meshes):
    for obj in list(scene.objects):
        if obj.type == "CAMERA":
            bpy.data.objects.remove(obj, do_unlink=True)
    xs = [o.location.x for o in instances]
    ys = [o.location.y for o in instances]
    zs = [o.location.z for o in instances]
    center = Vector((sum(xs)/len(xs), sum(ys)/len(ys), sum(zs)/len(zs)))
    span = max(max(xs)-min(xs), max(ys)-min(ys))

    def add(name, location, target, lens=38, ortho=None):
        data = bpy.data.cameras.new(name)
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.location = location
        if ortho:
            data.type = "ORTHO"
            data.ortho_scale = ortho
            obj.rotation_euler = (0, 0, 0)
        else:
            repair.point_at(obj, target)
            data.lens = lens
        data.clip_start = 0.05
        data.clip_end = 250000 if "MOUNTAIN" in name else 100000
        return obj

    valley = add("00_ORCHARD_BLOCKS", center + Vector((span*0.75, -span*0.95, span*0.82)),
                 center + Vector((0, 0, 4)), 36)
    main_site = sites[len(sites)//2]
    sx, sy, sz = main_site["x"], main_site["y"], main_site["terrain_z"]
    add("01_MAIN_SITE_CLOSE", (sx+13, sy-20, sz+9), (sx-3, sy+1, sz+2), 45)
    top = add("03_ORCHARD_TOP", (center.x, center.y, center.z+2500), center, ortho=span*1.22)

    low, high = repair.bounds(mountain_meshes)
    mc = (low+high)*0.5
    ms = max(high.x-low.x, high.y-low.y)
    radius = (high-low).length*0.5
    mountain = add("02_MOUNTAIN_OVERVIEW",
                   mc + Vector((1, -1, 0.75)).normalized()*radius*3.6, mc, 35)
    add("04_MOUNTAIN_TOP", (mc.x, mc.y, high.z+4000), mc, ortho=ms*1.52)
    scene.camera = valley
    scene["camera_usage"] = "默认00_ORCHARD_BLOCKS；01主站近景；03片区俯视；02/04整山。小键盘0切换。"
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.clip_start = 0.02
                sp.clip_end = 100000
                sp.shading.type = "MATERIAL"
                rv = sp.region_3d
                rv.view_perspective = "CAMERA"
                rv.view_camera_zoom = 0
                rv.view_camera_offset = (0, 0)
                rv.view_location = center
                rv.view_distance = span*1.5
                rv.view_rotation = valley.rotation_euler.to_quaternion()
    return valley, top, center, span, mountain


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene = bpy.context.scene
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.eevee.taa_render_samples = 10
    mountain_meshes = [o for o in scene.objects if o.type == "MESH"
                       and any(c.name == "01_MOUNTAIN_VISUAL" for c in o.users_collection)]
    bvh, _green_faces = repair.make_terrain(mountain_meshes)
    region = Region(bvh, mountain_meshes)

    old_floor = bpy.data.objects.get("orchard_floor_30mu_conformal")
    if old_floor:
        bpy.data.objects.remove(old_floor, do_unlink=True)
    old_road_col = bpy.data.collections.get("09_ORCHARD_ROADS")
    if old_road_col:
        for obj in list(old_road_col.objects):
            bpy.data.objects.remove(obj, do_unlink=True)

    _, main_centers = region.add_road("ROAD_MAIN", region.u_min, region.u_max, 0, False)
    valid_u = []
    for i in range(161):
        u = region.u_min + (region.u_max-region.u_min)*i/160
        x, y = region.xy(u, 0)
        if region.allowed(x, y, check_visibility=False):
            valid_u.append(u)
    lo, hi = min(valid_u), max(valid_u)
    for j, fraction in enumerate((0.25, 0.50, 0.75), 1):
        u = lo+(hi-lo)*fraction
        region.add_road(f"ROAD_CROSS_{j:02d}", region.v_min, region.v_max, u, True)

    sites = find_sites(region, main_centers)
    move_existing_sites(sites)
    points = poisson_points(region, sites)
    if len(points) < 100:
        raise RuntimeError("可种植点过少，停止生成")

    for obj in list(scene.objects):
        if obj.instance_type == "COLLECTION" and obj.name.startswith("mango_"):
            bpy.data.objects.remove(obj, do_unlink=True)
    variants = []
    for i, height in enumerate(repair.TREE_HEIGHTS, 1):
        col = bpy.data.collections[f"mango_variant_{i:02d}"]
        tree = next(o for o in col.objects if o.type == "MESH")
        variants.append({"collection": col, "tree": tree, "height": height})
    instances = repair.create_instances(points, scene, repair.get_collection("10_ORCHARD_NATURAL"), variants, bvh)
    minimum_distance = validate_spacing(instances)
    missions = repair.build_inspection_routes(points, sites, bvh, scene)

    valley, top, center, span, mountain = configure_cameras(scene, instances, sites, mountain_meshes)
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(OUT / "30_annotated_blocks_overview.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = top
    scene.render.resolution_x = 1400
    scene.render.resolution_y = 1100
    scene.render.filepath = str(OUT / "31_annotated_blocks_top.png")
    bpy.ops.render.render(write_still=True)
    scene.camera = valley
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900

    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))

    with (OUT / "annotated_orchard_trees.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["tree_id", "variant", "x", "y", "ground_z", "actual_height_m"])
        for obj in instances:
            writer.writerow([obj["tree_id"], obj["variant"], round(obj.location.x, 5),
                             round(obj.location.y, 5), round(obj["ground_z"], 5),
                             round(obj["actual_height_m"], 5)])
    site_fields = ["site_id", "drone_id", "x", "y", "terrain_z", "root_object",
                   "pad_object", "drone_object", "drone_world_xyz"]
    with (OUT / "annotated_patrol_sites.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=site_fields, extrasaction="ignore")
        writer.writeheader()
        for site in sites:
            row = dict(site)
            row["drone_world_xyz"] = ";".join(str(v) for v in site["drone_world_xyz"])
            writer.writerow(row)
    (OUT / "annotated_inspection_routes.json").write_text(json.dumps({
        "coordinate_system": "Blender Z-up metres, local site coordinates; not geo-referenced",
        "status": "Road-block coverage preview; not PX4 validated",
        "sites": sites, "missions": missions,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {
        "scene": TARGET.name,
        "boundary": "用户在Blender注记层绘制的蓝色闭合区域；屏幕蒙版+视口矩阵恢复，未沿用旧椭圆边界",
        "tree_count": len(instances),
        "spacing_min_target_m": SPACING,
        "nearest_neighbor_min_measured_m": round(minimum_distance, 4),
        "layout": "泊松盘自然随机；无固定株行列表；道路与站点净空排除",
        "road_count_main": 1,
        "road_count_cross": 3,
        "road_width_m": ROAD_WIDTH,
        "road_shoulder_m": ROAD_SHOULDER,
        "blocks_note": "一条主路与三条横向路将林地分成多个片区；道路在边界/地形无效处自动截断",
        "site_count": len(sites),
        "sites": sites,
        "tree_height_m": [min(o["actual_height_m"] for o in instances),
                          max(o["actual_height_m"] for o in instances)],
        "grounding": "垂直地形射线贴地，根部+0.008m；相机首次命中检查排除遮挡远坡",
        "region_size_xy_m": [round(max(o.location.x for o in instances)-min(o.location.x for o in instances), 2),
                             round(max(o.location.y for o in instances)-min(o.location.y for o in instances), 2)],
        "default_camera": valley.name,
        "textures": "全部打包",
        "gazebo_ready": False,
        "gazebo_note": "静态视觉无人机，无PX4插件/关节/碰撞；航线尚未做碰撞和任务验证；未做ENU或地理坐标转换",
        "visual_only": "合成山体与示意果园，不是真实DEM、实测地块或已验证仿真任务",
    }
    (OUT / "orchard_annotated_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ANNOTATED_PLANTING_DONE", len(instances), TARGET.name, flush=True)


if __name__ == "__main__":
    main()
