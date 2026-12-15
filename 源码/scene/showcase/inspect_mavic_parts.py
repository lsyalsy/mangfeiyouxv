from pathlib import Path
import bpy
from mathutils import Vector

path = Path(__file__).resolve().parents[3] / "3D资源" / "dji_mavic_3_on_a_drone_landing_pad.glb"
bpy.ops.import_scene.gltf(filepath=str(path))
bpy.context.view_layer.update()
for obj in bpy.context.scene.objects:
    if obj.type != "MESH":
        continue
    points = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    dims = [high[i] - low[i] for i in range(3)]
    mats = [s.material.name if s.material else None for s in obj.material_slots]
    print("PART", obj.name, "dims", [round(v, 3) for v in dims],
          "low", [round(v, 3) for v in low], "mats", mats)
