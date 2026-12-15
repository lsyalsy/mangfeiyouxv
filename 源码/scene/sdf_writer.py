#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""heightmap.png 与 Gazebo SDF 1.9 输出。

SDF 中地形模型沿用 ``dem/build_terrain.py`` 的 pose 约定：
``(width/2, height/2, zmin)``。树块则使用块中心 ``(cx, cy)`` 和块内最低
树盘高程 ``zmin``，其 GLB 顶点坐标已减去这三个值。

所有 mesh/heightmap URI 均为相对于 SDF 的路径，因此整个输出目录可以移动。
Gazebo 若不能直接解析相对 URI，请把场景目录加入 ``GZ_SIM_RESOURCE_PATH``。
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable, Sequence
from urllib.parse import unquote, urlparse

import numpy as np
from PIL import Image

from .terrain_grid import TerrainGrid, resample

WORLD_VERSION = "1.9"


class SDFError(ValueError):
    """heightmap 或 SDF 参数/资产非法。"""


def write_heightmap_png(
    grid: TerrainGrid,
    path: str | Path,
    size: int = 257,
) -> dict:
    """重采样到 ``2^n+1`` 并写 16 位灰度 PNG。

    输入 grid 已是 row0=南；这里不额外翻转。对应 build_terrain 在默认
    ``flip_y=True`` 后的南首行顺序。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sampled = resample(grid, size)
    zmin, zmax = sampled.zmin, sampled.zmax
    relief = zmax - zmin
    if relief > 1e-9:
        normalized = (sampled.elevation - zmin) / relief
    else:
        normalized = np.zeros_like(sampled.elevation)
    pixels = np.clip(np.rint(normalized * 65535.0), 0, 65535).astype(np.uint16)
    # 不强制 mode：Pillow 11/13 对 uint16 的显式 I;16 处理不同，
    # 由 dtype 推断可同时生成 16 位灰度 PNG。
    Image.fromarray(pixels).save(target, format="PNG")
    # 若完全平坦，仍给 Gazebo 一个很小但正的 vertical size；像素全零即平面。
    vertical_size = relief if relief > 1e-9 else 0.01
    return {
        "file": target.name,
        "size": size,
        "encoding": "uint16",
        "sampling": 2,
        "row0": "SOUTH",
        "col0": "WEST",
        "flip_y": False,
        "flip_note": "输入 NPZ 已统一为南首行；等价于 build_terrain 默认翻转后的顺序",
        "zmin": zmin,
        "zmax": zmax,
        "relief_m": relief,
        "sdf_vertical_size_m": vertical_size,
        "normalization": "round((z-zmin)/(zmax-zmin)*65535)",
    }


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attributes) -> ET.Element:
    element = ET.SubElement(parent, tag, {key: str(value) for key, value in attributes.items()})
    if text is not None:
        element.text = str(text)
    return element


def _pose(x: float, y: float, z: float) -> str:
    return f"{x:.6f} {y:.6f} {z:.6f} 0 0 0"


def _add_mesh_geometry(parent: ET.Element, uri: str) -> None:
    geometry = _sub(parent, "geometry")
    mesh = _sub(geometry, "mesh")
    _sub(mesh, "uri", uri)


def _add_heightmap_geometry(parent: ET.Element, width: float, height: float,
                           vertical: float, uri: str) -> None:
    geometry = _sub(parent, "geometry")
    heightmap = _sub(geometry, "heightmap")
    _sub(heightmap, "uri", uri)
    _sub(heightmap, "size", f"{width:.6f} {height:.6f} {vertical:.6f}")
    _sub(heightmap, "pos", "0 0 0")
    _sub(heightmap, "sampling", "2")


def _add_cylinder_geometry(parent: ET.Element, radius: float, length: float) -> None:
    geometry = _sub(parent, "geometry")
    cylinder = _sub(geometry, "cylinder")
    _sub(cylinder, "radius", f"{radius:.6f}")
    _sub(cylinder, "length", f"{length:.6f}")


def build_sdf(
    *,
    width_m: float,
    height_m: float,
    terrain_zmin: float,
    terrain_vertical_m: float,
    heightmap_uri: str,
    blocks: Sequence[dict],
    obstacles: Sequence[dict] = (),
    world_name: str = "mango_orchard",
) -> ET.ElementTree:
    """构造包含地形、每块一树块和可选障碍圆柱的 SDF 树。"""
    if width_m <= 0 or height_m <= 0 or terrain_vertical_m <= 0:
        raise SDFError("SDF 地形尺寸必须为正")
    root = ET.Element("sdf", {"version": WORLD_VERSION})
    world = _sub(root, "world", name=world_name)
    _sub(world, "gravity", "0 0 -9.8")
    physics = _sub(world, "physics", name="1ms", type="ignored")
    _sub(physics, "max_step_size", "0.001")
    _sub(physics, "real_time_factor", "1.0")
    for filename, name in (
        ("gz-sim-physics-system", "gz::sim::systems::Physics"),
        ("gz-sim-user-commands-system", "gz::sim::systems::UserCommands"),
        ("gz-sim-scene-broadcaster-system", "gz::sim::systems::SceneBroadcaster"),
    ):
        plugin = _sub(world, "plugin", filename=filename, name=name)
        plugin.text = "\n      "
    scene = _sub(world, "scene")
    _sub(scene, "ambient", "0.60 0.60 0.60 1")
    _sub(scene, "background", "0.70 0.80 0.90 1")
    _sub(scene, "shadows", "true")
    light = _sub(world, "light", name="sun", type="directional")
    _sub(light, "cast_shadows", "true")
    _sub(light, "pose", "0 0 100 0 0 0")
    _sub(light, "diffuse", "0.9 0.9 0.85 1")
    _sub(light, "direction", "-0.4 0.2 -1")

    terrain = _sub(world, "model", name="terrain")
    _sub(terrain, "static", "true")
    _sub(terrain, "pose", _pose(width_m / 2.0, height_m / 2.0, terrain_zmin))
    link = _sub(terrain, "link", name="terrain_link")
    collision = _sub(link, "collision", name="terrain_collision")
    _add_heightmap_geometry(collision, width_m, height_m, terrain_vertical_m, heightmap_uri)
    visual = _sub(link, "visual", name="terrain_visual")
    _add_heightmap_geometry(visual, width_m, height_m, terrain_vertical_m, heightmap_uri)

    for block in sorted(blocks, key=lambda item: item["block_id"]):
        block_id = block["block_id"]
        model = _sub(world, "model", name=f"block_{block_id}")
        _sub(model, "static", "true")
        _sub(model, "pose", _pose(block["cx"], block["cy"], block["zmin"]))
        link = _sub(model, "link", name=f"{block_id}_link")
        visual = _sub(link, "visual", name=f"{block_id}_visual")
        _add_mesh_geometry(visual, block["visual_uri"])
        collision = _sub(link, "collision", name=f"{block_id}_collision")
        _add_mesh_geometry(collision, block["collision_uri"])

    for index, obstacle in enumerate(obstacles, start=1):
        obstacle_id = obstacle.get("obstacle_id") or f"O-{index:03d}"
        height = float(obstacle["height_m"])
        radius = float(obstacle["radius_m"])
        x, y, ground_z = float(obstacle["x"]), float(obstacle["y"]), float(obstacle["ground_z"])
        model = _sub(world, "model", name=f"obstacle_{obstacle_id}")
        _sub(model, "static", "true")
        _sub(model, "pose", _pose(x, y, ground_z + height / 2.0))
        link = _sub(model, "link", name=f"{obstacle_id}_link")
        visual = _sub(link, "visual", name=f"{obstacle_id}_visual")
        _add_cylinder_geometry(visual, radius, height)
        collision = _sub(link, "collision", name=f"{obstacle_id}_collision")
        _add_cylinder_geometry(collision, radius, height)

    ET.indent(root, space="  ")
    return ET.ElementTree(root)


def write_sdf(path: str | Path, **kwargs) -> str:
    """写 UTF-8 SDF，返回相对文件名。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tree = build_sdf(**kwargs)
    tree.write(target, encoding="utf-8", xml_declaration=True, short_empty_elements=True)
    # ElementTree 不自动在 XML 声明后加换行；显式统一为 LF。
    payload = target.read_bytes().replace(b"\r\n", b"\n")
    if not payload.endswith(b"\n"):
        payload += b"\n"
    target.write_bytes(payload)
    return target.name


def uri_to_path(uri: str, sdf_path: str | Path) -> Path:
    """把 SDF 中的相对 URI 或 file:// URI 解析为本地路径。"""
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        # file:///C:/... 与 file://heightmap.png 都尽量兼容。
        if parsed.netloc and parsed.netloc not in {"", "localhost"}:
            raw = f"//{parsed.netloc}{parsed.path}"
        else:
            raw = parsed.path
            if raw.startswith("/") and len(raw) > 2 and raw[2] == ":":
                raw = raw[1:]
        return Path(unquote(raw))
    if parsed.scheme and parsed.scheme != "file":
        raise SDFError(f"不支持校验非本地 URI：{uri}")
    raw = unquote(parsed.path or uri)
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    return Path(sdf_path).resolve().parent / candidate


def iter_uris(sdf_path: str | Path) -> list[str]:
    """返回 SDF 中所有 ``<uri>`` 文本。"""
    root = ET.parse(sdf_path).getroot()
    return [element.text.strip() for element in root.iter("uri") if element.text]


def validate_sdf_assets(sdf_path: str | Path) -> list[Path]:
    """解析 SDF XML 并确认所有 URI 指向的文件存在，返回解析后的路径。"""
    sdf_path = Path(sdf_path)
    root = ET.parse(sdf_path).getroot()
    if root.tag != "sdf":
        raise SDFError("根元素不是 <sdf>")
    resolved = []
    for element in root.iter("uri"):
        uri = (element.text or "").strip()
        if not uri:
            raise SDFError("SDF 含空 <uri>")
        path = uri_to_path(uri, sdf_path)
        if not path.is_file():
            raise SDFError(f"SDF 资产不存在：{uri} -> {path}")
        resolved.append(path)
    return resolved


def slope_statistics(grid: TerrainGrid) -> dict:
    """按局部格距估算平均/最大坡度（度），仅用于属性表与 manifest。"""
    rows, cols = grid.shape
    dx = grid.width_m / max(1, cols - 1)
    dy = grid.height_m / max(1, rows - 1)
    dz_dy, dz_dx = np.gradient(grid.elevation, dy, dx)
    angles = np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))
    return {
        "slope_mean_deg": round(float(angles.mean()), 6),
        "slope_max_deg": round(float(angles.max()), 6),
    }
