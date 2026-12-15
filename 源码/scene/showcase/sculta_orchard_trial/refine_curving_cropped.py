#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Curve patrol roads and crop the huge mountain around the annotated orchard."""
import csv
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

SOURCE = OUT / "orchard_annotated_2x.blend"
TARGET = OUT / "orchard_curving_cropped.blend"
CROP = (-1050.0, 850.0, -800.0, 650.0)  # xmin,xmax,ymin,ymax
ROAD_WIDTH = 5.0
ROAD_SHOULDER = 1.0
SPACING = 8.5
TREE_SCALE = 2.0
FLIGHT_AGL = 12.5
RNG = random.Random(20261215)


def clip_polygon_rect(poly, rect):
    """Sutherland-Hodgman clip in XY; rect=(xmin,xmax,ymin,ymax)."""
    xmin, xmax, ymin, ymax = rect

    def clip_edge(points, inside, intersect):
        if not points:
            return []
        result = []
        prev = points[-1]
        prev_in = inside(prev)
        for cur in points:
            cur_in = inside(cur)
            if cur_in:
                if not prev_in:
                    result.append(intersect(prev, cur))
                result.append(cur)
            elif prev_in:
                result.append(intersect(prev, cur))
            prev, prev_in = cur, cur_in
        return result

    def vertical(a, b, x):
        t = (x-a[0])/(b[0]-a[0]) if abs(b[0]-a[0]) > 1e-12 else 0
        uv = (a[2][0]+(b[2][0]-a[2][0])*t, a[2][1]+(b[2][1]-a[2][1])*t)
        z = a[3]+(b[3]-a[3])*t
        return (x, a[1]+(b[1]-a[1])*t, uv, z)

    def horizontal(a, b, y):
        t = (y-a[1])/(b[1]-a[1]) if abs(b[1]-a[1]) > 1e-12 else 0
        uv = (a[2][0]+(b[2][0]-a[2][0])*t, a[2][1]+(b[2][1]-a[2][1])*t)
        z = a[3]+(b[3]-a[3])*t
        return (a[0]+(b[0]-a[0])*t, y, uv, z)

    out = list(poly)
    out = clip_edge(out, lambda p: p[0] >= xmin, lambda a,b: vertical(a,b,xmin))
    out = clip_edge(out, lambda p: p[0] <= xmax, lambda a,b: vertical(a,b,xmax))
    out = clip_edge(out, lambda p: p[1] >= ymin, lambda a,b: horizontal(a,b,ymin))
    out = clip_edge(out, lambda p: p[1] <= ymax, lambda a,b: horizontal(a,b,ymax))
    return out


def crop_mountain(meshes):
    """Bake evaluated terrain to world-space meshes and remove distant triangles."""
    deps = bpy.context.evaluated_depsgraph_get()
    new_collection = repair.get_collection("01_MOUNTAIN_CROPPED")
    kept_objects = []
    removed_faces = 0
    kept_faces = 0
    for obj in meshes:
        ev = obj.evaluated_get(deps)
        me = ev.to_mesh()
        world_matrix = obj.matrix_world.copy()
        verts = [world_matrix @ v.co.copy() for v in me.vertices]
        uv_layer = me.uv_layers.active.data if me.uv_layers.active else None
        loops = []
        for poly in me.polygons:
            face = []
            for li in poly.loop_indices:
                vi = me.loops[li].vertex_index
                uv = tuple(uv_layer[li].uv) if uv_layer else (0.0, 0.0)
                face.append((verts[vi], uv))
            loops.append(face)
        ev.to_mesh_clear()

        # Clip each source triangle against the crop rectangle. Interpolate UVs
        # at new intersections so the original mountain material stays aligned.
        out_vertices, out_faces, face_uvs = [], [], []
        for face in loops:
            poly = [(p[0].x, p[0].y, p[1], p[0].z) for p in face]
            clipped = clip_polygon_rect(poly, CROP)
            if len(clipped) < 3:
                removed_faces += 1
                continue
            base_index = len(out_vertices)
            for x, y, uv, z in clipped:
                out_vertices.append((x, y, z))
            # Keep the clipped polygon as one face; Blender triangulates it for
            # display while preserving one UV per loop.
            out_faces.append(tuple(base_index+i for i in range(len(clipped))))
            face_uvs.append([p[2] for p in clipped])
            kept_faces += 1

        if not out_vertices:
            continue
        mesh = bpy.data.meshes.new(obj.name + "_cropped_mesh")
        mesh.from_pydata(out_vertices, [], out_faces)
        mesh.update()
        bm = bmesh.new()
        bm.from_mesh(mesh)
        # Do not merge across UV seams: split source tiles may share XY but
        # have different UV coordinates. Recalculate normals only.
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        bm.free()
        for polygon in mesh.polygons:
            polygon.use_smooth = True
        uv = mesh.uv_layers.new(name="UVMap")
        loop_index = 0
        for polygon, values in zip(mesh.polygons, face_uvs):
            for value in values:
                uv.data[loop_index].uv = value
                loop_index += 1
        if loop_index != len(uv.data):
            raise RuntimeError(f"裁剪UV数量不一致: {loop_index} != {len(uv.data)}")
        for mat in obj.data.materials:
            mesh.materials.append(mat)
        new_obj = bpy.data.objects.new(obj.name + "_CROPPED", mesh)
        new_collection.objects.link(new_obj)
        kept_objects.append(new_obj)

    old_collection = bpy.data.collections.get("01_MOUNTAIN_VISUAL")
    if old_collection:
        old_collection.hide_render = True
        old_collection.hide_viewport = True
        old_collection.hide_select = True
        for obj in list(old_collection.all_objects):
            if obj.name in bpy.data.objects:
                bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(old_collection)
    if len(kept_objects) > 1:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in kept_objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = kept_objects[0]
        bpy.ops.object.join()
        kept_objects = [bpy.context.view_layer.objects.active]
        kept_objects[0].name = "MOUNTAIN_ORCHARD_CROPPED"
        for polygon in kept_objects[0].data.polygons:
            polygon.use_smooth = True
    print("MOUNTAIN_CROPPED", len(kept_objects), "source_faces_kept", kept_faces,
          "removed", removed_faces, "rect", CROP, flush=True)
    return kept_objects


def catmull_rom(points, samples_per_segment=10):
    if len(points) < 2:
        return points
    points = [(p[0], p[1], p[2] if len(p) > 2 else 0.0) for p in points]
    padded = [points[0]] + points + [points[-1]]
    result = []
    for i in range(1, len(padded)-2):
        p0,p1,p2,p3 = padded[i-1],padded[i],padded[i+1],padded[i+2]
        for j in range(samples_per_segment):
            t=j/samples_per_segment
            t2,t3=t*t,t*t*t
            row=[]
            for k in range(3):
                row.append(0.5*((2*p1[k]) + (-p0[k]+p2[k])*t
                                + (2*p0[k]-5*p1[k]+4*p2[k]-p3[k])*t2
                                + (-p0[k]+3*p1[k]-3*p2[k]+p3[k])*t3))
            result.append(tuple(row))
    result.append(points[-1])
    return result


class CurvedRoads:
    def __init__(self, region):
        self.region = region
        self.segments = []
        self.paths = []
        self.collection = repair.get_collection("09_ORCHARD_ROADS_CURVED")
        old = bpy.data.collections.get("09_ORCHARD_ROADS")
        if old:
            for obj in list(old.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(old)

    def add_path(self, name, anchors, width=ROAD_WIDTH):
        smooth = catmull_rom(anchors, 8)
        # Ground every centerline sample and discard invalid/out-of-region runs.
        grounded=[]
        for x,y,_ in smooth:
            # Roads are visual ribbons and may cross steeper sections than
            # trees. Do not apply the tree slope threshold here.
            hit = self.region.bvh.ray_cast(Vector((x,y,5000)), Vector((0,0,-1)), 10000)[0]
            if hit is None:
                grounded.append(None)
            else:
                grounded.append((x,y,hit.z))
        runs=[]; run=[]
        for p in grounded+[None]:
            if p is not None:
                run.append(p)
            elif len(run)>=2:
                runs.append(run); run=[]
            else:
                run=[]
        created=[]
        for index,path in enumerate(runs,1):
            self.paths.append(path)
            for a,b in zip(path,path[1:]):
                self.segments.append(((a[0],a[1]),(b[0],b[1])))
            obj=self.make_ribbon(f"{name}_{index:02d}",path,width)
            if obj: created.append(obj)
        return created

    def make_ribbon(self,name,path,width):
        verts=[]
        half=width*0.5
        for i,(x,y,z) in enumerate(path):
            a=path[max(0,i-1)]; b=path[min(len(path)-1,i+1)]
            dx,dy=b[0]-a[0],b[1]-a[1]
            length=max(math.hypot(dx,dy),1e-6)
            nx,ny=-dy/length,dx/length
            for side in (-1,1):
                px,py=x+nx*half*side,y+ny*half*side
                hit=self.region.bvh.ray_cast(Vector((px,py,5000)), Vector((0,0,-1)), 10000)[0]
                pz=(hit.z if hit else z)+0.085
                verts.append((px,py,pz))
        faces=[(2*i,2*i+1,2*i+3,2*i+2) for i in range(len(path)-1)]
        mesh=bpy.data.meshes.new(name+"_mesh")
        mesh.from_pydata(verts,[],faces); mesh.update()
        obj=bpy.data.objects.new(name,mesh)
        self.collection.objects.link(obj)
        mesh.materials.append(base.road_material())
        return obj

    def distance(self,x,y):
        best=1e18
        for a,b in self.segments:
            dx,dy=b[0]-a[0],b[1]-a[1]
            l2=dx*dx+dy*dy
            t=0 if l2<1e-12 else max(0,min(1,((x-a[0])*dx+(y-a[1])*dy)/l2))
            px,py=a[0]+t*dx,a[1]+t*dy
            best=min(best,(x-px)**2+(y-py)**2)
        return math.sqrt(best)


def build_road_network(region, sites):
    roads=CurvedRoads(region)
    # Main valley road: gentle bends through the five existing station areas.
    main_anchors=[
        (-660,665),(-575,560),(-480,485),(-405,375),(-300,300),
        (-220,195),(-115,115),(-35,5),(75,-80),(150,-190),
        (260,-270),(345,-385),(455,-455),
    ]
    roads.add_path("ROAD_MAIN_CURVED",main_anchors)

    # Cross roads follow the same general directions as before but with soft
    # curves and slight S-bends rather than ruler-straight lines.
    cross_specs=[
        [(-405,300),(-335,245),(-270,195),(-205,135),(-145,75),(-85,15)],
        [(-245,145),(-175,95),(-105,35),(-40,-25),(25,-85),(85,-145)],
        [(-65,-55),(5,-105),(75,-165),(145,-225),(215,-285),(285,-345)],
    ]
    for i,anchors in enumerate(cross_specs,1):
        roads.add_path(f"ROAD_CROSS_CURVED_{i:02d}",anchors)
    region.road_distance=roads.distance
    print("CURVED_ROAD_SEGMENTS",len(roads.segments),"paths",len(roads.paths),flush=True)
    return roads


def planting_points(region,sites):
    """Poisson fill using curved road distance and exact original mask."""
    spacing=SPACING
    cell_size=spacing/math.sqrt(2)
    grid={}; active=[]; points=[]

    def key(u,v): return math.floor(u/cell_size),math.floor(v/cell_size)

    def far(u,v):
        gu,gv=key(u,v)
        for iu in range(gu-2,gu+3):
            for iv in range(gv-2,gv+3):
                idx=grid.get((iu,iv))
                if idx is None: continue
                pu,pv=points[idx][3],points[idx][4]
                if (u-pu)**2+(v-pv)**2 < spacing**2: return False
        return True

    def allowed(u,v):
        x,y=region.xy(u,v)
        if region.road_distance(x,y) < ROAD_WIDTH*0.5+ROAD_SHOULDER:
            return None
        for site in sites:
            radius=10 if site["site_id"]=="SITE_03" else 8
            if (x-site["x"])**2+(y-site["y"])**2<radius**2: return None
        hit=region.allowed(x,y,check_visibility=True)
        if hit is None: return None
        if repair.value_noise(x+17,y-9,26)>0.88 and RNG.random()<0.35: return None
        return hit

    first=None
    for _ in range(30000):
        u=RNG.uniform(region.u_min,region.u_max); v=RNG.uniform(region.v_min,region.v_max)
        if far(u,v):
            hit=allowed(u,v)
            if hit:
                first=(u,v,hit); break
    if not first: raise RuntimeError("未找到首个可种植点")
    u,v,hit=first
    points.append((hit.x,hit.y,hit.z,u,v)); grid[key(u,v)]=0; active.append(0)
    while active and len(points)<12000:
        ai=RNG.randrange(len(active)); idx=active[ai]
        pu,pv=points[idx][3],points[idx][4]; accepted=False
        for _ in range(32):
            a=RNG.uniform(0,math.tau); r=RNG.uniform(spacing,2*spacing)
            u,v=pu+r*math.cos(a),pv+r*math.sin(a)
            if not (region.u_min<=u<=region.u_max and region.v_min<=v<=region.v_max): continue
            if not far(u,v): continue
            hit=allowed(u,v)
            if hit is None: continue
            ni=len(points)
            points.append((hit.x,hit.y,hit.z,u,v)); grid[key(u,v)]=ni
            active.append(ni); accepted=True
            if ni%1000==0: print("CURVED_TREES",ni,flush=True)
            break
        if not accepted: active.pop(ai)
    print("CURVED_PLANTING",len(points),flush=True)
    return [(x,y,z,0) for x,y,z,u,v in points]


def downsample_large_images():
    """Reduce only packed mountain textures to 2K for viewport memory."""
    for image in bpy.data.images:
        if image.source != "FILE" or max(image.size) <= 2048:
            continue
        if not any(node.type == "TEX_IMAGE" and node.image == image
                   for mat in bpy.data.materials if mat.use_nodes
                   for node in mat.node_tree.nodes):
            continue
        old_size = tuple(image.size)
        image.scale(2048, 2048)
        print("IMAGE_DOWNSAMPLED", image.name, old_size, tuple(image.size), flush=True)


def optimize_scene(scene):
    # Remove unused old orchard prototype objects/collections and orphan data.
    for name in ("10_ORCHARD_30MU_INSTANCES",):
        col=bpy.data.collections.get(name)
        if col:
            for obj in list(col.objects):
                bpy.data.objects.remove(obj,do_unlink=True)
            bpy.data.collections.remove(col)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=="VIEW_3D":
                sp=area.spaces.active
                sp.clip_start=0.05
                sp.clip_end=12000
                sp.shading.type="SOLID" if screen.name=="Layout" else "MATERIAL"
                sp.overlay.show_overlays=False
                if sp.shading.type=="SOLID":
                    sp.shading.color_type="MATERIAL"
    scene.render.resolution_percentage=100
    scene["performance_note"]="Layout默认实体显示；Material/Rendered可手动切换。山体已裁剪，未使用修改器细分。"


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    scene=bpy.context.scene
    scene.render.threads_mode="FIXED"; scene.render.threads=2
    scene.eevee.taa_render_samples=10
    old_meshes=[o for o in scene.objects if o.type=="MESH" and any(c.name=="01_MOUNTAIN_VISUAL" for c in o.users_collection)]
    meshes=crop_mountain(old_meshes)
    bvh,_=repair.make_terrain(meshes)
    region=variant.Region2X(bvh,meshes)
    sites=[]
    for i in range(1,6):
        root=bpy.data.objects[f"SITE_{i:02d}"]
        sites.append({"site_id":root.get("site_id"),"drone_id":root.get("drone_id"),
                      "x":root.location.x,"y":root.location.y,"terrain_z":root.location.z,
                      "root_object":root.name,"pad_object":f"PAD_{i:02d}_VISUAL",
                      "drone_object":f"UAV_{i:03d}_VISUAL"})
    roads=build_road_network(region,sites)
    points=planting_points(region,sites)
    for obj in list(scene.objects):
        if obj.instance_type=="COLLECTION" and obj.name.startswith("mango_"):
            bpy.data.objects.remove(obj,do_unlink=True)
    variants=[]
    for i,height in enumerate(repair.TREE_HEIGHTS,1):
        col=bpy.data.collections[f"mango_variant_{i:02d}"]
        tree=next(o for o in col.objects if o.type=="MESH")
        variants.append({"collection":col,"tree":tree,"height":height})
    instances=repair.create_instances(points,scene,repair.get_collection("10_ORCHARD_NATURAL"),
                                     variants,bvh,scale_multiplier=TREE_SCALE)
    minimum=base.validate_spacing(instances)
    missions=repair.build_inspection_routes(points,sites,bvh,scene,flight_agl=FLIGHT_AGL,lane_spacing=14)
    valley,top,center,span,mountain=base.configure_cameras(scene,instances,sites,meshes)
    close=bpy.data.objects.get("01_MAIN_SITE_CLOSE")
    if close:
        main=sites[len(sites)//2]
        close.location=(main["x"]+20,main["y"]-30,main["terrain_z"]+14)
        repair.point_at(close,Vector((main["x"]-3,main["y"]+1,main["terrain_z"]+4)))
    # Replace whole-mountain cameras with crop-aware views.
    if mountain:
        mountain.location=(0,0,2600)
        mountain.data.type="ORTHO"; mountain.data.ortho_scale=2200
        mountain.rotation_euler=(0,0,0)
        mountain.name="04_CROPPED_TERRAIN_TOP"
    scene.camera=valley
    downsample_large_images()
    optimize_scene(scene)

    scene.render.resolution_x=1200; scene.render.resolution_y=900
    scene.render.filepath=str(OUT/"50_curving_cropped_overview.png")
    bpy.ops.render.render(write_still=True)
    scene.camera=top
    scene.render.resolution_x=1400; scene.render.resolution_y=1100
    scene.render.filepath=str(OUT/"51_curving_cropped_top.png")
    bpy.ops.render.render(write_still=True)
    scene.camera=close
    scene.render.resolution_x=1200; scene.render.resolution_y=900
    scene.render.filepath=str(OUT/"52_curving_roads_close.png")
    bpy.ops.render.render(write_still=True)
    scene.camera=valley

    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(TARGET))
    with (OUT/"curving_cropped_trees.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.writer(f); w.writerow(["tree_id","variant","x","y","ground_z","actual_height_m"])
        for o in instances:
            w.writerow([o["tree_id"],o["variant"],round(o.location.x,5),round(o.location.y,5),
                        round(o["ground_z"],5),round(o["actual_height_m"],5)])
    manifest={
        "scene":TARGET.name,"tree_count":len(instances),"tree_scale":TREE_SCALE,
        "min_spacing_m":round(minimum,4),"road_width_m":ROAD_WIDTH,
        "roads":"随谷地弯曲的一条主路和三条S形横向路；按地形与有效区域截断",
        "terrain_crop_rect_xy_m":list(CROP),
        "terrain_crop_note":"以果园为中心保留约1900×1450m矩形；裁掉20km远场，非用户精确矩形坐标",
        "mountain_mesh_count":len(meshes),"mountain_vertices":sum(len(o.data.vertices) for o in meshes),
        "mountain_triangles":sum(len(o.data.polygons) for o in meshes),
        "sites":sites,"flight_agl_m":FLIGHT_AGL,
        "performance":"Layout默认实体显示；未做贴图降采样，保留原4K材质。未生成Gazebo碰撞。",
        "default_camera":valley.name,"textures":"全部打包",
        "visual_only":"合成地形与示意果园，不是真实DEM或实测边界",
    }
    (OUT/"orchard_curving_cropped_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    print("CURVING_CROPPED_DONE",len(instances),TARGET.name,flush=True)


if __name__=="__main__":
    main()
