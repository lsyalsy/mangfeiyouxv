#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打开已保存的组合场景，渲染无人机与岩石近景并导出 GLB。"""

from pathlib import Path
import bpy
from mathutils import Vector

SHOWCASE = Path(__file__).resolve().parent
BLEND = SHOWCASE / "imported_orchard_scene.blend"


def camera_for(name, location, target, ortho_scale, filename):
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
    data.type = "ORTHO"
    data.ortho_scale = ortho_scale
    bpy.context.scene.camera = obj
    scene = bpy.context.scene
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.filepath = str(SHOWCASE / filename)
    bpy.ops.render.render(write_still=True)


def main():
    bpy.ops.wm.open_mainfile(filepath=str(BLEND))
    scene = bpy.context.scene
    scene.eevee.taa_render_samples = 48

    drone = bpy.data.objects.get("dji_m350_display")
    if drone is None:
        raise RuntimeError("找不到无人机")
    camera_for("drone_detail_camera", (-12.0, -13.0, 4.2),
               (-10.0, -9.0, 0.35), 1.65, "m350_detail.png")

    rock = bpy.data.objects.get("rock_full_photoscanned_rock_0")
    if rock:
        camera_for("rock_detail_camera", (-15.5, 7.0, 3.2),
                   (-13.25, 10.0, 0.15), 2.5, "rock_detail.png")

    # 导出场景中的网格与父级 Empty，不包含灯光/相机。
    bpy.ops.object.select_all(action="DESELECT")
    for obj in scene.objects:
        if obj.type in {"MESH", "EMPTY"}:
            obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(SHOWCASE / "imported_orchard_scene.glb"),
        export_format="GLB", use_selection=True, export_apply=True,
        export_image_format="AUTO", export_cameras=False, export_lights=False,
    )
    print("DETAILS_AND_GLB_OK", flush=True)


if __name__ == "__main__":
    main()
