#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""读取写实树集合中每个网格的世界包围盒，用于辨认独立植株。"""

from pathlib import Path
import bpy
from mathutils import Vector

SOURCE = Path(__file__).resolve().parents[3] / "3D资源" / "realistic_trees_collection.glb"


def main():
    bpy.ops.import_scene.gltf(filepath=str(SOURCE))
    bpy.context.view_layer.update()
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        points = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        low = [min(p[i] for p in points) for i in range(3)]
        high = [max(p[i] for p in points) for i in range(3)]
        center = [(low[i] + high[i]) / 2 for i in range(3)]
        dims = [high[i] - low[i] for i in range(3)]
        print("PART", obj.name)
        print(" low", [round(v, 2) for v in low], "high", [round(v, 2) for v in high],
              "center", [round(v, 2) for v in center], "dims", [round(v, 2) for v in dims])


if __name__ == "__main__":
    main()
