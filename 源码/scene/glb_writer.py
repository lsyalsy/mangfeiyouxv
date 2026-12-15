#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""无 trimesh/Blender 依赖的 GLB 2.0 写出与结构校验。

每个 GLB 只含一个 scene/node/mesh/primitive。调用方把一个 8×8 块内所有树
的主干、冠层（或碰撞圆柱）合并进同一个顶点/索引缓冲，因此不会产生“每株
一个节点”的场景膨胀。

坐标由调用方先平移到块中心和块最低高程；SDF 中再以
``pose(cx, cy, zmin)`` 放置模型。
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

GLB_MAGIC = 0x46546C67  # b"glTF" 的小端整数
GLB_VERSION = 2
JSON_CHUNK_TYPE = 0x4E4F534A
BIN_CHUNK_TYPE = 0x004E4942
COMPONENT_FLOAT = 5126
COMPONENT_UINT32 = 5125
TARGET_ARRAY_BUFFER = 34962
TARGET_ELEMENT_ARRAY_BUFFER = 34963


class GLBError(ValueError):
    """GLB 数据或结构不合法。"""


@dataclass
class MeshData:
    positions: list[tuple[float, float, float]] = field(default_factory=list)
    normals: list[tuple[float, float, float]] = field(default_factory=list)
    indices: list[int] = field(default_factory=list)

    def vertex(self, position: Sequence[float], normal: Sequence[float]) -> int:
        index = len(self.positions)
        self.positions.append((float(position[0]), float(position[1]), float(position[2])))
        self.normals.append((float(normal[0]), float(normal[1]), float(normal[2])))
        return index

    def triangle(self, a: int, b: int, c: int) -> None:
        self.indices.extend((a, b, c))

    def merge(self, other: "MeshData") -> None:
        offset = len(self.positions)
        self.positions.extend(other.positions)
        self.normals.extend(other.normals)
        self.indices.extend(index + offset for index in other.indices)

    def __len__(self) -> int:
        return len(self.positions)


def _normalized(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = vector
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-12:
        return 0.0, 0.0, 1.0
    return x / length, y / length, z / length


def append_cylinder(
    mesh: MeshData,
    cx: float,
    cy: float,
    z0: float,
    radius: float,
    height: float,
    segments: int = 8,
    *,
    z_top_radius: float | None = None,
    caps: bool = True,
) -> None:
    """追加闭合并外向绕序的低边数圆柱/圆台。

    ``z_top_radius`` 可用于主干轻微收窄；碰撞圆柱保持上下同半径。
    """
    if radius <= 0 or height <= 0 or segments < 3:
        raise GLBError("圆柱半径、高度必须为正，segments>=3")
    top_radius = radius if z_top_radius is None else z_top_radius
    if top_radius <= 0:
        raise GLBError("圆柱顶半径必须为正")

    slope = (radius - top_radius) / height
    side_bottom: list[int] = []
    side_top: list[int] = []
    for i in range(segments):
        angle = 2.0 * math.pi * i / segments
        c, s = math.cos(angle), math.sin(angle)
        normal = _normalized((c, s, slope))
        side_bottom.append(mesh.vertex((cx + radius * c, cy + radius * s, z0), normal))
        side_top.append(
            mesh.vertex((cx + top_radius * c, cy + top_radius * s, z0 + height), normal)
        )
    for i in range(segments):
        j = (i + 1) % segments
        # 从外侧看，底边 i→j、顶边 j 构成逆时针。
        mesh.triangle(side_bottom[i], side_bottom[j], side_top[j])
        mesh.triangle(side_bottom[i], side_top[j], side_top[i])

    if caps:
        bottom_center = mesh.vertex((cx, cy, z0), (0.0, 0.0, -1.0))
        top_center = mesh.vertex((cx, cy, z0 + height), (0.0, 0.0, 1.0))
        bottom_ring = []
        top_ring = []
        for i in range(segments):
            angle = 2.0 * math.pi * i / segments
            c, s = math.cos(angle), math.sin(angle)
            bottom_ring.append(
                mesh.vertex((cx + radius * c, cy + radius * s, z0), (0.0, 0.0, -1.0))
            )
            top_ring.append(
                mesh.vertex(
                    (cx + top_radius * c, cy + top_radius * s, z0 + height),
                    (0.0, 0.0, 1.0),
                )
            )
        for i in range(segments):
            j = (i + 1) % segments
            mesh.triangle(bottom_center, bottom_ring[j], bottom_ring[i])
            mesh.triangle(top_center, top_ring[i], top_ring[j])


def append_ellipsoid(
    mesh: MeshData,
    cx: float,
    cy: float,
    cz: float,
    rx: float,
    ry: float,
    rz: float,
    *,
    longitude_segments: int = 8,
    latitude_segments: int = 4,
) -> None:
    """追加低面数椭球冠层；顶点法线按椭球梯度近似。"""
    if min(rx, ry, rz) <= 0:
        raise GLBError("椭球半径必须为正")
    if longitude_segments < 3 or latitude_segments < 2:
        raise GLBError("椭球分段数不足")

    rings: list[list[int]] = []
    for lat in range(1, latitude_segments):
        theta = math.pi * lat / latitude_segments
        sin_theta, cos_theta = math.sin(theta), math.cos(theta)
        ring = []
        for lon in range(longitude_segments):
            phi = 2.0 * math.pi * lon / longitude_segments
            c, s = math.cos(phi), math.sin(phi)
            px, py, pz = rx * sin_theta * c, ry * sin_theta * s, rz * cos_theta
            normal = _normalized((px / (rx * rx), py / (ry * ry), pz / (rz * rz)))
            ring.append(mesh.vertex((cx + px, cy + py, cz + pz), normal))
        rings.append(ring)

    top = mesh.vertex((cx, cy, cz + rz), (0.0, 0.0, 1.0))
    bottom = mesh.vertex((cx, cy, cz - rz), (0.0, 0.0, -1.0))
    first = rings[0]
    last = rings[-1]
    for lon in range(longitude_segments):
        nxt = (lon + 1) % longitude_segments
        mesh.triangle(top, first[lon], first[nxt])
        mesh.triangle(bottom, last[nxt], last[lon])

    for ring_index in range(len(rings) - 1):
        upper = rings[ring_index]
        lower = rings[ring_index + 1]
        for lon in range(longitude_segments):
            nxt = (lon + 1) % longitude_segments
            mesh.triangle(upper[lon], lower[lon], lower[nxt])
            mesh.triangle(upper[lon], lower[nxt], upper[nxt])


def append_tree_visual(
    mesh: MeshData,
    tree: object,
    cx: float,
    cy: float,
    zmin: float,
    *,
    trunk_segments: int = 6,
    canopy_longitudes: int = 8,
    canopy_latitudes: int = 4,
) -> None:
    """向 ``mesh`` 追加单株视觉几何。"""
    x = float(_get(tree, "x")) - cx
    y = float(_get(tree, "y")) - cy
    z = float(_get(tree, "z")) - zmin
    height = float(_get(tree, "height_m"))
    crown = float(_get(tree, "crown_diam_m"))
    if height <= 0 or crown <= 0:
        raise GLBError("树高和冠幅必须为正")
    trunk_height = height * 0.48
    append_cylinder(
        mesh, x, y, z, 0.12, trunk_height, trunk_segments, z_top_radius=0.075
    )
    append_ellipsoid(
        mesh,
        x, y, z + height * 0.72,
        crown / 2.0, crown / 2.0, height * 0.34,
        longitude_segments=canopy_longitudes,
        latitude_segments=canopy_latitudes,
    )


def append_tree_collision(
    mesh: MeshData,
    tree: object,
    cx: float,
    cy: float,
    zmin: float,
    *,
    segments: int = 6,
) -> None:
    """向 ``mesh`` 追加一株树的低边数碰撞圆柱。"""
    x = float(_get(tree, "x")) - cx
    y = float(_get(tree, "y")) - cy
    z = float(_get(tree, "z")) - zmin
    height = float(_get(tree, "height_m"))
    crown = float(_get(tree, "crown_diam_m"))
    append_cylinder(
        mesh, x, y, z, max(0.2, crown / 2.0), height, segments, caps=True
    )


def build_block_mesh(
    trees: Iterable[object],
    cx: float,
    cy: float,
    zmin: float,
    *,
    collision: bool = False,
) -> MeshData:
    """合并一个块的所有树；``collision=True`` 时只含圆柱。"""
    mesh = MeshData()
    count = 0
    for tree in trees:
        count += 1
        if collision:
            append_tree_collision(mesh, tree, cx, cy, zmin)
        else:
            append_tree_visual(mesh, tree, cx, cy, zmin)
    if count == 0:
        raise GLBError("空块不能生成 GLB")
    return mesh


def _get(item: object, key: str) -> object:
    if isinstance(item, dict):
        return item[key]
    return getattr(item, key)


def write_glb(
    path: str | Path,
    positions: Sequence[Sequence[float]] | np.ndarray,
    indices: Sequence[int] | np.ndarray,
    normals: Sequence[Sequence[float]] | np.ndarray | None = None,
    *,
    name: str = "merged_block",
    material_color: tuple[float, float, float, float] = (0.22, 0.42, 0.16, 1.0),
    material_name: str = "orchill_material",
) -> dict:
    """写出合法 GLB 2.0，返回含 sha256/长度/计数的摘要。

    输入 positions/normals 使用项目统一的 Gazebo/局部 Z-up 坐标 (x,y,z)。
    glTF 2.0 规范为 Y-up，因此写入时统一变换为 (x,z,-y)。SDF 模型节点仍是
    Gazebo Z-up，不能再对 SDF pose 做同样的轴交换；实际渲染朝向待 Ubuntu
    的 Gazebo 加载确认。
    """
    pos_input = np.asarray(positions, dtype="<f4")
    if pos_input.ndim != 2 or pos_input.shape[1] != 3 or pos_input.shape[0] == 0:
        raise GLBError("positions 必须是非空 N×3 数组")
    if not np.isfinite(pos_input).all():
        raise GLBError("positions 含非有限值")
    pos = pos_input[:, [0, 2, 1]] * np.asarray([1.0, 1.0, -1.0], dtype="<f4")
    idx = np.asarray(indices, dtype="<u4")
    if idx.ndim > 1:
        idx = idx.reshape(-1)
    if idx.ndim != 1 or idx.size == 0 or idx.size % 3:
        raise GLBError("indices 必须是数量为 3 的倍数的三角形索引")
    if int(idx.max()) >= pos.shape[0]:
        raise GLBError("indices 存在越界顶点")
    if normals is not None:
        normal_input = np.asarray(normals, dtype="<f4")
        if normal_input.shape != pos_input.shape:
            raise GLBError("normals 必须与 positions 同为 N×3")
        if not np.isfinite(normal_input).all():
            raise GLBError("normals 含非有限值")
        normal_array = normal_input[:, [0, 2, 1]] * np.asarray(
            [1.0, 1.0, -1.0], dtype="<f4")
    else:
        normal_array = None

    bin_blob = bytearray()
    buffer_views: list[dict] = []
    accessors: list[dict] = []

    def add_view(payload: bytes, target: int) -> int:
        while len(bin_blob) % 4:
            bin_blob.append(0)
        offset = len(bin_blob)
        bin_blob.extend(payload)
        view_index = len(buffer_views)
        buffer_views.append({
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(payload),
            "target": target,
        })
        return view_index

    pos_bytes = pos.tobytes(order="C")
    pos_view = add_view(pos_bytes, TARGET_ARRAY_BUFFER)
    pos_min = [float(value) for value in pos.min(axis=0)]
    pos_max = [float(value) for value in pos.max(axis=0)]
    pos_accessor = len(accessors)
    accessors.append({
        "bufferView": pos_view,
        "byteOffset": 0,
        "componentType": COMPONENT_FLOAT,
        "count": int(pos.shape[0]),
        "type": "VEC3",
        "min": pos_min,
        "max": pos_max,
    })

    attributes = {"POSITION": pos_accessor}
    if normal_array is not None:
        normal_view = add_view(normal_array.tobytes(order="C"), TARGET_ARRAY_BUFFER)
        normal_accessor = len(accessors)
        accessors.append({
            "bufferView": normal_view,
            "byteOffset": 0,
            "componentType": COMPONENT_FLOAT,
            "count": int(normal_array.shape[0]),
            "type": "VEC3",
        })
        attributes["NORMAL"] = normal_accessor

    idx_bytes = idx.tobytes(order="C")
    idx_view = add_view(idx_bytes, TARGET_ELEMENT_ARRAY_BUFFER)
    idx_accessor = len(accessors)
    accessors.append({
        "bufferView": idx_view,
        "byteOffset": 0,
        "componentType": COMPONENT_UINT32,
        "count": int(idx.size),
        "type": "SCALAR",
        "min": [int(idx.min())],
        "max": [int(idx.max())],
    })

    while len(bin_blob) % 4:
        bin_blob.append(0)

    gltf = {
        "asset": {"version": "2.0", "generator": "mango-orchard-scene"},
        "scene": 0,
        "scenes": [{"name": "orchard", "nodes": [0]}],
        "nodes": [{"name": name, "mesh": 0}],
        "meshes": [{
            "name": name,
            "primitives": [{
                "attributes": attributes,
                "indices": idx_accessor,
                "material": 0,
                "mode": 4,
            }],
        }],
        "materials": [{
            "name": material_name,
            "pbrMetallicRoughness": {
                "baseColorFactor": [float(value) for value in material_color],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.85,
            },
        }],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_bytes = json.dumps(
        gltf, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "

    total_length = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    header = struct.pack("<III", GLB_MAGIC, GLB_VERSION, total_length)
    json_header = struct.pack("<II", len(json_bytes), JSON_CHUNK_TYPE)
    bin_header = struct.pack("<II", len(bin_blob), BIN_CHUNK_TYPE)
    payload = header + json_header + json_bytes + bin_header + bytes(bin_blob)

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return {
        "file": target.name,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "byte_length": len(payload),
        "vertex_count": int(pos.shape[0]),
        "triangle_count": int(idx.size // 3),
        "node_count": 1,
        "mesh_count": 1,
        "accessor_count": len(accessors),
        "buffer_view_count": len(buffer_views),
    }


def write_mesh(path: str | Path, mesh: MeshData, **kwargs) -> dict:
    """写出 :class:`MeshData` 的快捷函数。"""
    return write_glb(
        path, mesh.positions, mesh.indices, mesh.normals, **kwargs
    )


def write_block_glbs(
    visual_path: str | Path,
    collision_path: str | Path,
    trees: Iterable[object],
    cx: float,
    cy: float,
    zmin: float,
    *,
    block_id: str = "block",
) -> tuple[dict, dict]:
    """同时写一个块的视觉与碰撞 GLB。"""
    visual = build_block_mesh(trees, cx, cy, zmin, collision=False)
    collision = build_block_mesh(trees, cx, cy, zmin, collision=True)
    visual_summary = write_mesh(
        visual_path,
        visual,
        name=f"{block_id}_visual",
        material_color=(0.20, 0.43, 0.15, 1.0),
        material_name="canopy_and_trunk",
    )
    collision_summary = write_mesh(
        collision_path,
        collision,
        name=f"{block_id}_collision",
        material_color=(0.55, 0.45, 0.30, 1.0),
        material_name="collision_only",
    )
    return visual_summary, collision_summary


_COMPONENT_INFO = {
    5120: (1, "b"),
    5121: (1, "B"),
    5122: (2, "h"),
    5123: (2, "H"),
    5125: (4, "I"),
    5126: (4, "f"),
}
_TYPE_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def parse_glb(path: str | Path, *, validate: bool = True) -> dict:
    """读取 GLB 2.0 的 JSON/BIN，并可严格校验长度和 accessor。

    返回字典包含 ``json``/``gltf``、``bin``、``chunks``、``declared_length``。
    校验覆盖：文件头、总长度、chunk 边界、buffer/bufferView/accessor 长度、
    POSITION min/max、uint32 索引以及索引上界。
    """
    source = Path(path)
    payload = source.read_bytes()
    if len(payload) < 20:
        raise GLBError(f"GLB 过短：{source}")
    magic, version, total_length = struct.unpack_from("<III", payload, 0)
    if magic != GLB_MAGIC:
        raise GLBError(f"不是 GLB 文件（magic=0x{magic:08X}）：{source}")
    if version != GLB_VERSION:
        raise GLBError(f"仅支持 GLB 2.0，收到 {version}")
    if total_length != len(payload):
        raise GLBError(
            f"GLB 头总长度 {total_length} 与文件 {len(payload)} 不一致：{source}"
        )

    offset = 12
    chunks: list[dict] = []
    json_chunk: bytes | None = None
    bin_chunk = b""
    while offset < len(payload):
        if offset + 8 > len(payload):
            raise GLBError("GLB chunk 头被截断")
        chunk_length, chunk_type = struct.unpack_from("<II", payload, offset)
        offset += 8
        if chunk_length % 4:
            raise GLBError(f"chunk 长度不是 4 的倍数：{chunk_length}")
        if offset + chunk_length > len(payload):
            raise GLBError(f"chunk 内容越界：需要 {chunk_length} 字节")
        chunk_payload = payload[offset:offset + chunk_length]
        chunks.append({"type": chunk_type, "length": chunk_length})
        if chunk_type == JSON_CHUNK_TYPE and json_chunk is None:
            json_chunk = chunk_payload
        elif chunk_type == BIN_CHUNK_TYPE and not bin_chunk:
            bin_chunk = chunk_payload
        offset += chunk_length
    if offset != total_length or json_chunk is None:
        raise GLBError("GLB 缺少 JSON chunk 或 chunk 后存在多余字节")
    try:
        gltf = json.loads(json_chunk.decode("utf-8").strip(" \t\r\n"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GLBError(f"GLB JSON 无法解析：{exc}") from exc

    result = {
        "path": str(source),
        "json": gltf,
        "gltf": gltf,
        "bin": bin_chunk,
        "chunks": chunks,
        "declared_length": total_length,
        "actual_length": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    if validate:
        validate_gltf(gltf, bin_chunk)
    return result


def validate_gltf(gltf: dict, bin_chunk: bytes) -> None:
    """校验 GLB JSON 与 BIN 的布局自洽性（不依赖文件路径）。"""
    if not isinstance(gltf, dict) or gltf.get("asset", {}).get("version") != "2.0":
        raise GLBError("glTF asset.version 必须为 2.0")
    buffers = gltf.get("buffers", [])
    if not buffers:
        raise GLBError("glTF 缺少 buffer")
    for buffer in buffers:
        byte_length = int(buffer.get("byteLength", -1))
        if byte_length < 0 or byte_length > len(bin_chunk):
            raise GLBError(
                f"buffer.byteLength={byte_length} 超出 BIN chunk {len(bin_chunk)}"
            )
    views = gltf.get("bufferViews", [])
    for index, view in enumerate(views):
        buffer_index = int(view.get("buffer", 0))
        if buffer_index >= len(buffers):
            raise GLBError(f"bufferView {index} 的 buffer 索引越界")
        offset = int(view.get("byteOffset", 0))
        length = int(view.get("byteLength", -1))
        if offset < 0 or length <= 0 or offset + length > int(buffers[buffer_index]["byteLength"]):
            raise GLBError(f"bufferView {index} 长度/偏移越界")

    accessors = gltf.get("accessors", [])
    position_accessor_indices = {
        int(primitive["attributes"]["POSITION"])
        for mesh in gltf.get("meshes", [])
        for primitive in mesh.get("primitives", [])
        if "POSITION" in primitive.get("attributes", {})
    }
    decoded_positions = {}
    for index, accessor in enumerate(accessors):
        component_type = int(accessor.get("componentType", 0))
        accessor_type = accessor.get("type")
        count = int(accessor.get("count", -1))
        if component_type not in _COMPONENT_INFO:
            raise GLBError(f"accessor {index} componentType 不支持：{component_type}")
        if accessor_type not in _TYPE_COMPONENTS:
            raise GLBError(f"accessor {index} type 非法：{accessor_type}")
        if count < 0:
            raise GLBError(f"accessor {index} count 非法")
        component_size, _ = _COMPONENT_INFO[component_type]
        element_size = component_size * _TYPE_COMPONENTS[accessor_type]
        view_index = accessor.get("bufferView")
        if view_index is not None:
            view_index = int(view_index)
            if view_index >= len(views):
                raise GLBError(f"accessor {index} 的 bufferView 越界")
            view = views[view_index]
            view_offset = int(view.get("byteOffset", 0))
            accessor_offset = int(accessor.get("byteOffset", 0))
            if accessor_offset % component_size:
                raise GLBError(f"accessor {index} byteOffset 未按组件对齐")
            needed = accessor_offset + count * element_size
            if needed > int(view["byteLength"]):
                raise GLBError(
                    f"accessor {index} 需要 {needed} 字节，bufferView 仅 {view['byteLength']}"
                )
            absolute_offset = view_offset + accessor_offset
            if absolute_offset % 4:
                raise GLBError(f"accessor {index} 未按 4 字节对齐")
            if component_type == COMPONENT_FLOAT and accessor_type == "VEC3":
                values = np.frombuffer(
                    bin_chunk,
                    dtype="<f4",
                    count=count * 3,
                    offset=absolute_offset,
                ).reshape(count, 3)
                if not np.isfinite(values).all():
                    raise GLBError(f"accessor {index} 含 NaN/Inf")
                decoded_positions[index] = values
        if index in position_accessor_indices:
            if "min" not in accessor or "max" not in accessor:
                raise GLBError(f"POSITION accessor {index} 必须有 min/max")
            if len(accessor["min"]) != 3 or len(accessor["max"]) != 3:
                raise GLBError(f"accessor {index} min/max 必须为 3 分量")
            if index in decoded_positions:
                np.testing.assert_allclose(
                    np.asarray(accessor["min"], dtype=np.float64),
                    decoded_positions[index].min(axis=0),
                    rtol=0.0,
                    atol=1e-7,
                    err_msg=f"accessor {index} min 与实际数据不符",
                )
                np.testing.assert_allclose(
                    np.asarray(accessor["max"], dtype=np.float64),
                    decoded_positions[index].max(axis=0),
                    rtol=0.0,
                    atol=1e-7,
                    err_msg=f"accessor {index} max 与实际数据不符",
                )

    for mesh_index, mesh in enumerate(gltf.get("meshes", [])):
        for primitive_index, primitive in enumerate(mesh.get("primitives", [])):
            attributes = primitive.get("attributes", {})
            if "POSITION" not in attributes:
                raise GLBError(f"mesh {mesh_index} primitive {primitive_index} 缺 POSITION")
            position_accessor = int(attributes["POSITION"])
            if position_accessor < 0 or position_accessor >= len(accessors):
                raise GLBError("POSITION accessor 越界")
            if position_accessor not in decoded_positions:
                raise GLBError("POSITION 必须引用 bufferView")
            index_accessor_index = primitive.get("indices")
            if index_accessor_index is None:
                continue
            index_accessor_index = int(index_accessor_index)
            if index_accessor_index >= len(accessors):
                raise GLBError("indices accessor 越界")
            accessor = accessors[index_accessor_index]
            if int(accessor.get("componentType", 0)) != COMPONENT_UINT32:
                raise GLBError("本项目的索引 accessor 必须使用 uint32(5125)")
            if accessor.get("type") != "SCALAR":
                raise GLBError("indices accessor 必须为 SCALAR")
            view = views[int(accessor["bufferView"])]
            offset = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
            indices = np.frombuffer(
                bin_chunk, dtype="<u4", count=int(accessor["count"]), offset=offset
            )
            vertex_count = int(accessors[position_accessor]["count"])
            if indices.size == 0 or indices.size % 3:
                raise GLBError("索引数量必须为非零且为 3 的倍数")
            if int(indices.max()) >= vertex_count:
                raise GLBError("索引超出 POSITION 顶点范围")


def glb_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
