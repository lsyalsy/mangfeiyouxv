import bpy
import math
from pathlib import Path
from mathutils import Vector

OUT = Path(__file__).resolve().parent
scene = bpy.context.scene
scene.render.threads_mode = "FIXED"
scene.render.threads = 2
scene.eevee.taa_render_samples = 16
scene.view_settings.exposure = 0.65
scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.8
sun = bpy.data.objects.get("sun")
if sun:
    sun.data.energy = 2.8

pad = bpy.data.objects["pad"]
bpy.context.view_layer.update()
depsgraph = bpy.context.evaluated_depsgraph_get()
ev = pad.evaluated_get(depsgraph)
mesh = ev.to_mesh()
points = [ev.matrix_world @ v.co for v in mesh.vertices]
lo = Vector(tuple(min(p[i] for p in points) for i in range(3)))
hi = Vector(tuple(max(p[i] for p in points) for i in range(3)))
ev.to_mesh_clear()
center = (lo + hi) * 0.5
target = Vector((center.x, center.y, hi.z + 0.20))
print("PAD_GEOMETRY_CENTER", list(center), "BOUNDS", list(lo), list(hi))
data = bpy.data.cameras.new("pad_close_camera")
cam = bpy.data.objects.new("pad_close_camera", data)
scene.collection.objects.link(cam)
cam.location = target + Vector((5.8, -7.2, 5.0))
data.type = "PERSP"
data.lens = 52
data.clip_start = 0.03
data.clip_end = 6000
cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
scene.camera = cam
scene.render.resolution_x = 1100
scene.render.resolution_y = 800
scene.render.filepath = str(OUT / "06_pad_drone_close.png")
bpy.ops.render.render(write_still=True)

# Re-render the two main viewpoints with the brighter inspection lighting.
scene.camera = bpy.data.objects["orchard_close_camera"]
scene.render.resolution_x = 1200
scene.render.resolution_y = 900
scene.render.filepath = str(OUT / "03_orchard_close.png")
bpy.ops.render.render(write_still=True)
scene.camera = bpy.data.objects["orchard_wide_camera"]
scene.render.resolution_x = 1100
scene.render.resolution_y = 850
scene.render.filepath = str(OUT / "04_orchard_wide.png")
bpy.ops.render.render(write_still=True)

scene.camera = bpy.data.objects["orchard_close_camera"]
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "mountain_orchard_scale.blend"))
print("FINAL_PREVIEW_DONE")
