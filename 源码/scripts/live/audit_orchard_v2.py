#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A1：只读审计 4921 树位、地形贴合、道路净距与 GLB 材质。

不修改树位、资产或任务；异常列表只包含可追溯 tree_id。
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import math
import struct
import sys
from pathlib import Path

from PIL import Image

SOURCE = Path(__file__).resolve().parents[2]
SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
EVIDENCE = SOURCE / "results" / "orchard_live" / "evidence"
sys.path.insert(0, str(SCENE))
import prepare_orchard_details as geometry  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def quantiles(values: list[float]) -> dict:
    if not values:
        return {}
    values = sorted(values)

    def at(fraction: float) -> float:
        return round(values[min(len(values) - 1, int(fraction * (len(values) - 1)))], 6)

    return {str(q): at(q) for q in (0, 0.01, 0.05, 0.5, 0.95, 0.99, 1)}


def inspect_glb(path: Path) -> dict:
    data = path.read_bytes()
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise RuntimeError(f"非法 GLB：{path.name}")
    offset = 12
    chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
    offset += 8
    gltf = json.loads(data[offset:offset + chunk_length].decode("utf-8"))
    offset += chunk_length
    bin_length, bin_type = struct.unpack_from("<II", data, offset)
    if bin_type != 0x004E4942:
        raise RuntimeError(f"GLB 缺少 BIN：{path.name}")
    bin_offset = offset + 8
    materials = []
    for index, material in enumerate(gltf.get("materials", [])):
        pbr = material.get("pbrMetallicRoughness", {})
        texture_index = pbr.get("baseColorTexture", {}).get("index")
        texture = None
        if texture_index is not None:
            image_index = gltf["textures"][texture_index].get("source")
            image = gltf["images"][image_index]
            view = gltf["bufferViews"][image["bufferView"]]
            start = bin_offset + view.get("byteOffset", 0)
            raw = data[start:start + view["byteLength"]]
            with Image.open(io.BytesIO(raw)) as pil:
                texture = {"name": image.get("name"), "format": pil.format,
                           "size": list(pil.size), "mode": pil.mode}
                if pil.mode == "RGBA":
                    histogram = pil.getchannel("A").histogram()
                    total_pixels = sum(histogram)
                    texture["alpha_zero_fraction"] = round(histogram[0] / total_pixels, 6)
                    texture["alpha_below_16_fraction"] = round(
                        sum(histogram[:16]) / total_pixels, 6)
        materials.append({
            "index": index, "name": material.get("name"),
            "alpha_mode": material.get("alphaMode", "OPAQUE"),
            "alpha_cutoff": material.get("alphaCutoff"),
            "double_sided": material.get("doubleSided", False),
            "base_color_factor": pbr.get("baseColorFactor"),
            "texture": texture,
        })
    positions = []
    for mesh in gltf.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            accessor = gltf["accessors"][primitive["attributes"]["POSITION"]]
            positions.append({"mesh": mesh.get("name"), "material": primitive.get("material"),
                              "vertices": accessor["count"], "triangles": (
                                  gltf["accessors"][primitive["indices"]]["count"] // 3
                                  if "indices" in primitive else accessor["count"] // 3),
                              "min": accessor.get("min"), "max": accessor.get("max")})
    return {"path": path.name, "sha256": sha256(path), "bytes": len(data),
            "materials": materials, "primitives": positions}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path,
                        default=EVIDENCE / "orchard_v2_tree_audit.json")
    args = parser.parse_args()
    rows = geometry.load_trees()
    terrain = geometry.ObjTerrain(geometry.MESHES / "terrain.obj")
    roads = geometry.road_segments()
    z_diffs, road_distances, scales, heights = [], [], [], []
    missing_terrain, floating_or_buried, inside_road = [], [], []
    for row in rows:
        tree_id = row["tree_id"]
        x, y, z = float(row["x"]), float(row["y"]), float(row["z"])
        terrain_z = terrain.height_at(x, y)
        if terrain_z is None:
            missing_terrain.append(tree_id)
        else:
            difference = z - terrain_z
            z_diffs.append(difference)
            if abs(difference) > 0.2:
                floating_or_buried.append({"tree_id": tree_id, "difference_m": difference})
        road_distance = geometry.distance_to_roads(x, y, roads)
        road_distances.append(road_distance)
        if road_distance < 0:
            inside_road.append({"tree_id": tree_id, "road_edge_signed_m": road_distance})
        scales.append([float(row["sx"]), float(row["sy"]), float(row["sz"])])
        heights.append(float(row["actual_height_m"]))

    bins = collections.defaultdict(list)
    for row in rows:
        bins[(math.floor(float(row["x"]) / 20), math.floor(float(row["y"]) / 20))].append(row)
    nearest = []
    for row in rows:
        x, y = float(row["x"]), float(row["y"])
        cx, cy = math.floor(x / 20), math.floor(y / 20)
        best = math.inf
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in bins.get((cx + dx, cy + dy), []):
                    if other is row:
                        continue
                    best = min(best, math.hypot(x - float(other["x"]),
                                                y - float(other["y"])))
        nearest.append(best)

    xs = [float(row["x"]) for row in rows]
    ys = [float(row["y"]) for row in rows]
    glbs = [inspect_glb(SCENE / "live_web" / f"mango_variant_{i:02d}.glb")
            for i in range(1, 6)]
    shared_foliage = collections.Counter()
    for glb in glbs:
        for material in glb["materials"]:
            texture = material.get("texture")
            if material["alpha_mode"] == "MASK" and texture:
                shared_foliage[(texture["size"][0], texture["size"][1],
                                texture.get("alpha_below_16_fraction"))] += 1

    report = {
        "schema": "orchard-v2-tree-audit-v1",
        "evidence_type": "read_only_data_and_asset_audit",
        "tree_count": len(rows),
        "tree_csv_sha256": sha256(SCENE / "final_trees.csv"),
        "bounds_blender_xy_m": {"min_x": min(xs), "max_x": max(xs),
                                "min_y": min(ys), "max_y": max(ys),
                                "width": max(xs) - min(xs), "height": max(ys) - min(ys)},
        "coordinate_scope_note": (
            "当前 final_trees.csv 是大范围合成林地/多个 site 语境，不能与旧候选 DEM "
            "235x280m、约98.7亩直接等同；旧 DEM 口径见 源码/README.md。"
            "home/SITE_03 只是当前演示核心区，不代表全部树位都在 100 亩内。"
        ),
        "terrain_fit": {
            "missing_terrain_count": len(missing_terrain),
            "missing_terrain_ids": missing_terrain,
            "tree_origin_minus_terrain_m_quantiles": quantiles(z_diffs),
            "abs_over_0_2m_count": len(floating_or_buried),
            "floating_or_buried_over_0_2m": floating_or_buried,
            "max_abs_difference_m": max(abs(v) for v in z_diffs),
        },
        "road_clearance": {
            "signed_distance_definition": "正数为距路面边缘外的距离，负数为树干中心在路面内",
            "inside_pavement_count": len(inside_road),
            "inside_pavement": inside_road,
            "under_0_75m_count": sum(v < 0.75 for v in road_distances),
            "under_1_5m_count": sum(v < 1.5 for v in road_distances),
            "under_3m_count": sum(v < 3 for v in road_distances),
            "quantiles_m": quantiles(road_distances),
        },
        "spacing": {
            "nearest_neighbor_m_quantiles": quantiles(nearest),
            "under_3m_count": sum(v < 3 for v in nearest),
            "under_2m_count": sum(v < 2 for v in nearest),
            "under_1_5m_count": sum(v < 1.5 for v in nearest),
            "interpretation": "株距不支持‘全部树挤在一起’；排列呈合成散布而非规则行列，是否符合芒果园农艺需另行确认。",
        },
        "scale_and_height": {
            "height_m_quantiles": quantiles(heights),
            "sx_quantiles": quantiles([v[0] for v in scales]),
            "sy_quantiles": quantiles([v[1] for v in scales]),
            "sz_quantiles": quantiles([v[2] for v in scales]),
        },
        "glb_assets": glbs,
        "foliage_texture_summary": [
            {"size": list(key[:2]), "alpha_below_16_fraction": key[2], "variant_material_count": count}
            for key, count in shared_foliage.items()
        ],
        "initial_conclusions": [
            "未发现大面积树基悬空/埋地或树干位于主路内，不应以全局重排代替视觉修复。",
            "5 个变体叶片均为 MASK，且共用同一尺寸/透明比例贴图；几何叶量与材质压暗是优先排查项。",
            "树位分布范围远大于旧 235x280m 候选 DEM 口径，页面需区分旧 DEM、合成林地和 SITE_03 核心区。",
        ],
        "not_proven": [
            "尚未证明所有叶片材质在浏览器中的实际渲染正确；需结合控制台、资源加载与截图。",
            "尚未评估每株树冠与道路/机位的净空；树干在路外不代表树冠不侵路。",
            "未确认实际农艺行距与品种树形，不擅自把合成树位重排为规则果园。",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps({
        "output": str(args.output), "trees": len(rows),
        "terrain_missing": len(missing_terrain), "over_0_2m": len(floating_or_buried),
        "inside_road": len(inside_road), "nn_min": min(nearest),
        "bounds": report["bounds_blender_xy_m"], "glbs": len(glbs),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
