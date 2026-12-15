#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""点云读取、校验与哈希。

离线核心只依赖 Python 标准库和 NumPy。支持：

- XYZ/TXT：每行 ``x y z``，也接受逗号分隔；
- CSV：自动识别 ``x,y,z`` 表头，无表头时取前三列；
- PLY：ASCII、binary_little_endian、binary_big_endian 的顶点标量属性；
- LAS/LAZ：可选依赖 laspy，缺失时给出明确安装提示。

坐标单位按调用方约定（本项目为 m）。读取时拒绝 NaN/Inf，避免下游
KDTree、RANSAC 和网格算法产生难以定位的错误。
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


class PointCloudError(ValueError):
    """点云内容、格式或参数不合法。"""


class OptionalDependencyError(PointCloudError):
    """读取可选格式所需依赖未安装。"""


@dataclass
class PointCloud:
    """N×3 点云及其来源信息。"""

    points: np.ndarray
    source: str = "UNKNOWN"
    source_hash: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.points = validate_points(self.points, name="points")

    @property
    def x(self) -> np.ndarray:
        return self.points[:, 0]

    @property
    def y(self) -> np.ndarray:
        return self.points[:, 1]

    @property
    def z(self) -> np.ndarray:
        return self.points[:, 2]

    def __len__(self) -> int:
        return int(self.points.shape[0])

    @property
    def input_sha256(self) -> str:
        return self.source_hash


def validate_points(points: Any, name: str = "points") -> np.ndarray:
    """把输入转换为有限的 float64 N×3 数组，并拒绝空点云。"""

    try:
        arr = np.asarray(points, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise PointCloudError(f"{name} 必须是可转换为数值的 N×3 数组：{exc}") from exc

    if arr.ndim != 2 or arr.shape[1] != 3:
        raise PointCloudError(f"{name} 形状必须为 N×3，实际为 {arr.shape}")
    if arr.shape[0] == 0:
        raise PointCloudError(f"{name} 为空（0 个点）")

    bad = ~np.isfinite(arr)
    if np.any(bad):
        row = int(np.flatnonzero(np.any(bad, axis=1))[0])
        raise PointCloudError(
            f"{name} 第 {row + 1} 个点含 NaN/Inf 等非法坐标：{arr[row].tolist()}"
        )
    return np.ascontiguousarray(arr)


def hash_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """计算文件原始字节的 SHA-256。"""

    file_path = Path(path)
    digest = hashlib.sha256()
    try:
        with file_path.open("rb") as handle:
            while True:
                chunk = handle.read(chunk_size)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise PointCloudError(f"无法读取点云文件 {file_path}：{exc}") from exc
    return digest.hexdigest()


def hash_points(points: Any) -> str:
    """对规范化后的 float64 点数组计算 SHA-256（合成数据无文件时使用）。"""

    arr = validate_points(points)
    digest = hashlib.sha256()
    digest.update(str(arr.shape).encode("ascii"))
    digest.update(arr.tobytes(order="C"))
    return digest.hexdigest()


def sha256_file(path: str | Path) -> str:
    """``hash_file`` 的兼容别名。"""

    return hash_file(path)


def file_sha256(path: str | Path) -> str:
    """``hash_file`` 的兼容别名。"""

    return hash_file(path)


def _split_data_line(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped:
        return []
    if "," in stripped:
        try:
            return [cell.strip() for cell in next(csv.reader([stripped]))]
        except csv.Error as exc:
            raise PointCloudError(f"CSV 行解析失败：{stripped!r}") from exc
    return stripped.split()


def _header_indices(tokens: list[str]) -> tuple[int, int, int] | None:
    names = [token.strip().strip('"').strip("'").lower() for token in tokens]
    aliases = {
        "x": {"x", "x_m", "easting", "east", "utm_x"},
        "y": {"y", "y_m", "northing", "north", "utm_y"},
        "z": {"z", "z_m", "elevation", "elev", "height", "amsl"},
    }
    indices: dict[str, int] = {}
    for axis, accepted in aliases.items():
        found = [i for i, name in enumerate(names) if name in accepted]
        if found:
            indices[axis] = found[0]
    if len(indices) == 3:
        return indices["x"], indices["y"], indices["z"]

    # 没有完整 XYZ 表头时，若首行不是数值，则给出明确错误；
    # 若首行可解析为坐标，则按无表头数据处理。
    try:
        for token in tokens[:3]:
            float(token)
    except ValueError:
        raise PointCloudError(
            "表头中未找到完整 x/y/z 列；支持 x,y,z、easting,northing,elevation 等列名"
        ) from None
    return None


def _read_delimited(path: Path) -> tuple[np.ndarray, dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        # 许多旧版点云导出为系统本地编码；仅在 UTF-8 失败后尝试 GB18030。
        try:
            text = path.read_text(encoding="gb18030")
        except (OSError, UnicodeDecodeError) as exc:
            raise PointCloudError(f"点云文本编码无法识别 {path}：{exc}") from exc
    except OSError as exc:
        raise PointCloudError(f"无法读取点云文件 {path}：{exc}") from exc

    rows: list[tuple[float, float, float]] = []
    header: tuple[int, int, int] | None = None
    saw_header = False
    data_started = False
    delimiter = "," if path.suffix.lower() == ".csv" else "whitespace/comma"

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("//"):
            line = line[2:].strip()
        if line.startswith("#"):
            continue
        tokens = _split_data_line(line)
        if not tokens:
            continue

        if not data_started and not saw_header:
            # 首条非注释记录既可能是表头，也可能是第一行坐标。
            try:
                header = _header_indices(tokens)
            except PointCloudError as exc:
                raise PointCloudError(f"{path}:{line_number}: {exc}") from exc
            saw_header = True
            if header is not None:
                continue

        indices = header if header is not None else (0, 1, 2)
        if len(tokens) <= max(indices):
            raise PointCloudError(
                f"{path}:{line_number}: 字段不足，需要至少 {max(indices) + 1} 列，"
                f"实际 {len(tokens)} 列"
            )
        try:
            xyz = tuple(float(tokens[i]) for i in indices)
        except ValueError as exc:
            raise PointCloudError(
                f"{path}:{line_number}: x/y/z 含非数值内容：{tokens!r}"
            ) from exc
        if not all(np.isfinite(value) for value in xyz):
            raise PointCloudError(
                f"{path}:{line_number}: x/y/z 含 NaN/Inf：{tokens!r}"
            )
        rows.append(xyz)
        data_started = True

    if not rows:
        raise PointCloudError(f"点云为空或只有表头/注释：{path}")
    return np.asarray(rows, dtype=np.float64), {
        "format": path.suffix.lower().lstrip("."),
        "delimiter": delimiter,
        "rows": len(rows),
    }


_PLY_TYPES: dict[str, tuple[str, int]] = {
    "char": ("b", 1),
    "int8": ("b", 1),
    "uchar": ("B", 1),
    "uint8": ("B", 1),
    "short": ("h", 2),
    "int16": ("h", 2),
    "ushort": ("H", 2),
    "uint16": ("H", 2),
    "int": ("i", 4),
    "int32": ("i", 4),
    "uint": ("I", 4),
    "uint32": ("I", 4),
    "float": ("f", 4),
    "float32": ("f", 4),
    "double": ("d", 8),
    "float64": ("d", 8),
}

_PLY_NP_TYPES: dict[str, str] = {
    "char": "i1",
    "int8": "i1",
    "uchar": "u1",
    "uint8": "u1",
    "short": "<i2",
    "int16": "<i2",
    "ushort": "<u2",
    "uint16": "<u2",
    "int": "<i4",
    "int32": "<i4",
    "uint": "<u4",
    "uint32": "<u4",
    "float": "<f4",
    "float32": "<f4",
    "double": "<f8",
    "float64": "<f8",
}


def _parse_ply_header(header_bytes: bytes) -> tuple[str, list[dict[str, Any]], int]:
    end_marker = b"end_header"
    position = header_bytes.find(end_marker)
    if position < 0:
        raise PointCloudError("PLY 头缺少 end_header")
    line_end = header_bytes.find(b"\n", position)
    if line_end < 0:
        raise PointCloudError("PLY 的 end_header 后缺少换行")
    header_text = header_bytes[:line_end].decode("ascii", errors="replace")
    lines = header_text.splitlines()
    if not lines or lines[0].strip() != "ply":
        raise PointCloudError("PLY 文件头必须以 ply 开始")

    fmt = ""
    elements: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw in lines[1:]:
        parts = raw.strip().split()
        if not parts:
            continue
        keyword = parts[0]
        if keyword == "format":
            if len(parts) < 2:
                raise PointCloudError("PLY format 行不完整")
            fmt = parts[1]
        elif keyword == "element":
            if len(parts) != 3:
                raise PointCloudError(f"PLY element 行无效：{raw!r}")
            try:
                count = int(parts[2])
            except ValueError as exc:
                raise PointCloudError(f"PLY 元素数量无效：{raw!r}") from exc
            if count < 0:
                raise PointCloudError("PLY 元素数量不能为负")
            current = {"name": parts[1], "count": count, "properties": []}
            elements.append(current)
        elif keyword == "property":
            if current is None or len(parts) < 3:
                raise PointCloudError(f"PLY property 行无效：{raw!r}")
            if parts[1] == "list":
                if len(parts) != 5:
                    raise PointCloudError(f"PLY list property 行无效：{raw!r}")
                current["properties"].append(
                    {
                        "name": parts[4],
                        "kind": "list",
                        "count_type": parts[2],
                        "value_type": parts[3],
                    }
                )
            else:
                if len(parts) != 3:
                    raise PointCloudError(f"PLY property 行无效：{raw!r}")
                current["properties"].append(
                    {"name": parts[2], "kind": "scalar", "type": parts[1]}
                )

    if fmt not in {"ascii", "binary_little_endian", "binary_big_endian"}:
        raise PointCloudError(f"不支持的 PLY format：{fmt!r}")
    vertex = next((element for element in elements if element["name"] == "vertex"), None)
    if vertex is None:
        raise PointCloudError("PLY 缺少 vertex 元素")
    names = {prop["name"].lower() for prop in vertex["properties"] if prop["kind"] == "scalar"}
    missing = {"x", "y", "z"} - names
    if missing:
        raise PointCloudError(f"PLY vertex 缺少坐标属性：{sorted(missing)}")
    data_offset = line_end + 1
    return fmt, elements, data_offset


def _ply_vertex_indices(vertex: dict[str, Any]) -> tuple[int, int, int]:
    scalar_names = [p["name"].lower() for p in vertex["properties"] if p["kind"] == "scalar"]
    try:
        return scalar_names.index("x"), scalar_names.index("y"), scalar_names.index("z")
    except ValueError as exc:
        raise PointCloudError("PLY 顶点 x/y/z 属性无效") from exc


def _read_ply_ascii(data: bytes, elements: list[dict[str, Any]]) -> np.ndarray:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PointCloudError("ASCII PLY 数据不是有效 UTF-8") from exc
    lines = text.splitlines()
    position = 0
    xyz_rows: list[tuple[float, float, float]] = []

    for element in elements:
        properties = element["properties"]
        for _ in range(element["count"]):
            if position >= len(lines):
                raise PointCloudError(f"ASCII PLY 元素 {element['name']} 数据不足")
            tokens = lines[position].split()
            position += 1
            token_index = 0
            values: dict[str, float] = {}
            for prop in properties:
                if prop["kind"] == "list":
                    if token_index >= len(tokens):
                        raise PointCloudError("ASCII PLY list 数据不足")
                    try:
                        list_count = int(tokens[token_index])
                    except ValueError as exc:
                        raise PointCloudError("ASCII PLY list 数量无效") from exc
                    token_index += 1 + max(list_count, 0)
                else:
                    if token_index >= len(tokens):
                        raise PointCloudError("ASCII PLY 标量数据不足")
                    if element["name"] == "vertex" and prop["name"].lower() in {"x", "y", "z"}:
                        try:
                            values[prop["name"].lower()] = float(tokens[token_index])
                        except ValueError as exc:
                            raise PointCloudError(
                                f"PLY 顶点坐标不是数值：{tokens[token_index]!r}"
                            ) from exc
                    token_index += 1
            if element["name"] == "vertex":
                if not {"x", "y", "z"} <= values.keys():
                    raise PointCloudError("PLY vertex 行缺少 x/y/z")
                xyz_rows.append((values["x"], values["y"], values["z"]))

    if not xyz_rows:
        raise PointCloudError("PLY vertex 为空")
    return np.asarray(xyz_rows, dtype=np.float64)


def _binary_dtype(element: dict[str, Any], endian: str) -> np.dtype:
    if any(prop["kind"] == "list" for prop in element["properties"]):
        raise PointCloudError(
            "二进制 PLY 的 list 属性仅允许出现在 vertex 之后；"
            "请将 vertex 放在首位或转换为 ASCII PLY"
        )
    prefix = "<" if endian == "little" else ">"
    fields: list[tuple[str, str]] = []
    for prop in element["properties"]:
        ply_type = prop["type"]
        if ply_type not in _PLY_NP_TYPES:
            raise PointCloudError(f"不支持的 PLY 标量类型：{ply_type}")
        np_type = _PLY_NP_TYPES[ply_type]
        if np_type.startswith("<") and prefix == ">":
            np_type = ">" + np_type[1:]
        fields.append((prop["name"], np_type))
    return np.dtype(fields)


def _read_ply_binary(
    raw: bytes, data_offset: int, elements: list[dict[str, Any]], fmt: str
) -> np.ndarray:
    endian = "little" if fmt == "binary_little_endian" else "big"
    offset = data_offset
    vertex_array: np.ndarray | None = None

    for element in elements:
        dtype = _binary_dtype(element, endian)
        count = int(element["count"])
        byte_count = count * dtype.itemsize
        if offset + byte_count > len(raw):
            raise PointCloudError(f"二进制 PLY 元素 {element['name']} 数据不足")
        if element["name"] == "vertex":
            vertex_array = np.frombuffer(raw, dtype=dtype, count=count, offset=offset)
            break
        offset += byte_count

    if vertex_array is None:
        raise PointCloudError("PLY vertex 不是可直接读取的固定属性元素")
    if vertex_array.size == 0:
        raise PointCloudError("PLY vertex 为空")

    # 字段名可能包含大小写；np.dtype 保留原名，因此建立小写映射。
    fields_lower = {name.lower(): name for name in vertex_array.dtype.names or ()}
    try:
        x = vertex_array[fields_lower["x"]].astype(np.float64)
        y = vertex_array[fields_lower["y"]].astype(np.float64)
        z = vertex_array[fields_lower["z"]].astype(np.float64)
    except KeyError as exc:
        raise PointCloudError("PLY 顶点缺少 x/y/z 字段") from exc
    return np.column_stack((x, y, z))


def read_ply(path: Path) -> tuple[np.ndarray, dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise PointCloudError(f"无法读取 PLY 文件 {path}：{exc}") from exc

    fmt, elements, data_offset = _parse_ply_header(raw)
    if fmt == "ascii":
        # ASCII 数据从 end_header 后开始；只传数据段，首行不再是文件头。
        data = raw[data_offset:]
        points = _read_ply_ascii(data, elements)
    else:
        points = _read_ply_binary(raw, data_offset, elements, fmt)
    return points, {"format": "ply", "ply_format": fmt, "rows": len(points)}


def _read_las(path: Path) -> tuple[np.ndarray, dict[str, Any]]:
    try:
        import laspy  # type: ignore
    except ImportError as exc:
        raise OptionalDependencyError(
            "读取 LAS/LAZ 需要可选依赖 laspy。请先安装：\n"
            "  D:\\SoftWare\\Anaconda\\anaconda\\python.exe -m pip install laspy\n"
            "LAZ 通常还需要 laszip 或 lazrs（可安装 'laspy[lazrs]'）；"
            "也可先用 CloudCompare 导出 XYZ/CSV/PLY 后重试。"
        ) from exc

    try:
        with laspy.open(path) as reader:
            las = reader.read()
            points = np.column_stack((las.x, las.y, las.z))
    except Exception as exc:  # laspy 的异常类型随后端和版本不同
        raise PointCloudError(f"LAS/LAZ 读取失败 {path}：{exc}") from exc
    return points, {"format": path.suffix.lower().lstrip("."), "rows": len(points)}


def read_point_cloud(path: str | Path) -> PointCloud:
    """读取点云并计算原始文件 SHA-256。"""

    file_path = Path(path)
    if not file_path.exists():
        raise PointCloudError(f"点云文件不存在：{file_path}")
    if not file_path.is_file():
        raise PointCloudError(f"点云路径不是文件：{file_path}")

    suffix = file_path.suffix.lower()
    if suffix in {".xyz", ".txt", ".csv", ".tsv"}:
        points, metadata = _read_delimited(file_path)
    elif suffix == ".ply":
        points, metadata = read_ply(file_path)
    elif suffix in {".las", ".laz"}:
        points, metadata = _read_las(file_path)
    else:
        raise PointCloudError(
            f"不支持的点云扩展名 {suffix or '<空>'}：{file_path}；"
            "请使用 XYZ/TXT/CSV/PLY，或安装 laspy 后使用 LAS/LAZ"
        )

    points = validate_points(points, name=f"{file_path} 点云")
    source_hash = hash_file(file_path)
    return PointCloud(
        points=points,
        source="REAL_DATA",
        source_hash=source_hash,
        metadata={"path": str(file_path.resolve()), **metadata},
    )


def load_point_cloud(path: str | Path) -> PointCloud:
    """``read_point_cloud`` 的兼容别名。"""

    return read_point_cloud(path)


def read_xyz(path: str | Path) -> np.ndarray:
    """只读取 XYZ/CSV 并返回 N×3 数组。"""

    return read_point_cloud(path).points


def write_ply_ascii(path: str | Path, points: Any) -> Path:
    """写出仅含 x/y/z 的 ASCII PLY，主要用于测试和小样本交换。"""

    arr = validate_points(points)
    file_path = Path(path)
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with file_path.open("w", encoding="ascii", newline="\n") as handle:
            handle.write("ply\nformat ascii 1.0\n")
            handle.write(f"element vertex {arr.shape[0]}\n")
            handle.write("property float x\nproperty float y\nproperty float z\n")
            handle.write("end_header\n")
            for x, y, z in arr:
                handle.write(f"{x:.10f} {y:.10f} {z:.10f}\n")
    except OSError as exc:
        raise PointCloudError(f"写出 PLY 失败 {file_path}：{exc}") from exc
    return file_path
