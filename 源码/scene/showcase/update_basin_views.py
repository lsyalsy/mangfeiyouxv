import sys
from pathlib import Path
import bpy
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
sys.path.insert(0, str(SHOWCASE))
import cutout_refinement

TREES = [
    (-9.5, 1.0), (-9.0, 8.0), (-4.2, 5.0), (5.0, 1.2),
    (9.5, 7.5), (5.0, 8.8), (9.8, -4.0), (-4.6, -3.0),
]

bpy.ops.wm.open_mainfile(filepath=str(SHOWCASE / "imported_orchard_scene.blend"))
cutout_refinement.rebuild_soft_basins(TREES)
bpy.ops.file.pack_all()
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)

scene = bpy.context.scene
scene.render.filepath = str(SHOWCASE / "imported_orchard_scene.png")
scene.render.resolution_x = 1800
scene.render.resolution_y = 1300
scene.eevee.taa_render_samples = 48
bpy.ops.render.render(write_still=True)

camera = scene.camera
camera.location = (-12.0, -2.0, 2.3)
target = Vector((-9.5, 1.0, 0.85))
camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
camera.data.type = "PERSP"
camera.data.lens = 50
scene.render.resolution_x = 1400
scene.render.resolution_y = 1000
scene.render.filepath = str(SHOWCASE / "tree_root_refined.png")
bpy.ops.render.render(write_still=True)
print("BASIN_AND_VIEWS_OK")
