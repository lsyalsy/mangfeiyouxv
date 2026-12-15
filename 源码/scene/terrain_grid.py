#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""株级布设使用的局部高程网格。

坐标约定（与 Gazebo heightmap 及事件生成器一致）：

* ``x`` 向东，范围 ``[0, width_m]``；
* ``y`` 向北，范围 ``[0, height_m]``；
* ``elevation[row, col]`` 的第 0 行是**南边界**，第 0 列是**西边界**；
* ``origin_e/origin_n`` 只是可选的地理元数据。默认 0 不代表已经测得真实
  UTM 原点，调用方必须同时检查 ``origin_known``，不得把占位值写成实测值。

真实 DEM 管线可把裁剪、重采样后的网格导出为 NPZ，再由 :func:`load_npz`
读取。本模块不依赖 GDAL。
"""

from __future__ import annotations

import hashlib
import io
import math
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

SYNTHETIC_TEST = "SYNTHETIC_TEST"
REAL_DEM = "REAL_DEM"
DATA_ORIGINS = (SYNTHETIC_TEST, REAL_DEM)
LOCAL_COORDINATE_MODE = "LOCAL_XY_ORIGIN_METADATA"


class TerrainError(ValueError):
    """高程网格参数、文件或来源非法。"""


class TerrainOutOfBounds(TerrainError):
    """采样点超出局部地形范围。"""


def sha256_file(path: str | Path) -> str:
    """按文件字节计算 SHA-256。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# 兼容不同调用方的命名。
hash_file = sha256_file
file_sha256 = sha256_file


def _as_float(value: Any, name: str, *, positive: bool = False) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise TerrainError(f"{name} 必须是数字") from exc
    if not math.isfinite(result):
        raise TerrainError(f"{name} 必须是有限数字")
    if positive and result <= 0:
        raise TerrainError(f"{name} 必须大于 0")
    return result


@dataclass
class TerrainGrid:
    """row0=南、col0=西的规则高程网格，高程单位为米。"""

    elevation: np.ndarray
    width_m: float
    height_m: float
    origin_e: float = 0.0
    origin_n: float = 0.0
    data_origin: str = SYNTHETIC_TEST
    origin_known: bool = False
    source_name: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        array = np.asarray(self.elevation, dtype=np.float64)
        if array.ndim != 2 or array.shape[0] < 2 or array.shape[1] < 2:
            raise TerrainError("elevation 必须是至少 2×2 的二维数组")
        if not np.isfinite(array).all():
            raise TerrainError("elevation 不能含 NaN/Inf；请先填补 DEM NoData")
        self.elevation = array
        self.width_m = _as_float(self.width_m, "width_m", positive=True)
        self.height_m = _as_float(self.height_m, "height_m", positive=True)
        self.origin_e = _as_float(self.origin_e, "origin_e")
        self.origin_n = _as_float(self.origin_n, "origin_n")
        if self.data_origin not in DATA_ORIGINS:
            raise TerrainError(
                f"data_origin 必须是 {DATA_ORIGINS} 之一，收到 {self.data_origin!r}"
            )
        self.origin_known = bool(self.origin_known)
        if self.data_origin == SYNTHETIC_TEST:
            # 合成场景的局部原点永远不是实测地理原点。
            self.origin_known = False

    @property
    def shape(self) -> tuple[int, int]:
        return self.elevation.shape

    @property
    def zmin(self) -> float:
        return float(self.elevation.min())

    @property
    def zmax(self) -> float:
        return float(self.elevation.max())

    @property
    def origin_status(self) -> str:
        if self.data_origin == SYNTHETIC_TEST:
            return "SYNTHETIC_LOCAL_ONLY"
        return "KNOWN" if self.origin_known else "UNKNOWN_PLACEHOLDER"

    def sample(self, x: Any, y: Any) -> float | np.ndarray:
        """双线性采样局部坐标，支持标量或等形数组。

        边界 ``x=0/width_m``、``y=0/height_m`` 均可采样；任何超出闭区间的
        点抛出 :class:`TerrainOutOfBounds`，不会静默夹取。
        """
        xs, ys = np.broadcast_arrays(
            np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
        )
        if not np.isfinite(xs).all() or not np.isfinite(ys).all():
            raise TerrainOutOfBounds("采样坐标不能是 NaN/Inf")
        if np.any(xs < 0.0) or np.any(xs > self.width_m):
            raise TerrainOutOfBounds(
                f"x 超出 [0, {self.width_m}]：范围 "
                f"[{float(xs.min())}, {float(xs.max())}]"
            )
        if np.any(ys < 0.0) or np.any(ys > self.height_m):
            raise TerrainOutOfBounds(
                f"y 超出 [0, {self.height_m}]：范围 "
                f"[{float(ys.min())}, {float(ys.max())}]"
            )

        rows, cols = self.elevation.shape
        fx = xs * (cols - 1) / self.width_m
        fy = ys * (rows - 1) / self.height_m
        # 只在最后一个边界点修正索引，避免出现 cols-1+1。
        ix = np.minimum(np.floor(fx).astype(np.int64), cols - 2)
        iy = np.minimum(np.floor(fy).astype(np.int64), rows - 2)
        tx = fx - ix
        ty = fy - iy
        z00 = self.elevation[iy, ix]
        z10 = self.elevation[iy, ix + 1]
        z01 = self.elevation[iy + 1, ix]
        z11 = self.elevation[iy + 1, ix + 1]
        result = (
            z00 * (1.0 - tx) * (1.0 - ty)
            + z10 * tx * (1.0 - ty)
            + z01 * (1.0 - tx) * ty
            + z11 * tx * ty
        )
        if result.ndim == 0:
            return float(result)
        return result

    def save_npz(self, path: str | Path) -> str:
        """保存确定性的 NPZ（固定 ZIP 时间戳），返回文件 SHA-256。

        NPZ 中显式保存尺寸、原点、来源及行列约定；额外元数据放在
        ``extra_json``，避免 np.load 对对象数组的依赖。
        """
        import json

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        arrays: dict[str, np.ndarray] = {
            "elevation": self.elevation.astype(np.float64),
            "width_m": np.asarray(self.width_m, dtype=np.float64),
            "height_m": np.asarray(self.height_m, dtype=np.float64),
            "origin_e": np.asarray(self.origin_e, dtype=np.float64),
            "origin_n": np.asarray(self.origin_n, dtype=np.float64),
            "origin_known": np.asarray(int(self.origin_known), dtype=np.int64),
            "data_origin": np.asarray(self.data_origin),
            "row0": np.asarray("SOUTH"),
            "col0": np.asarray("WEST"),
            "coordinate_mode": np.asarray(LOCAL_COORDINATE_MODE),
        }
        if self.source_name:
            arrays["source_name"] = np.asarray(self.source_name)
        if self.extra:
            arrays["extra_json"] = np.asarray(
                json.dumps(self.extra, ensure_ascii=False, sort_keys=True)
            )

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for key, value in arrays.items():
                npy_buffer = io.BytesIO()
                np.save(npy_buffer, value, allow_pickle=False)
                info = zipfile.ZipInfo(f"{key}.npy", date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                archive.writestr(info, npy_buffer.getvalue())
        payload = buffer.getvalue()
        target.write_bytes(payload)
        return hashlib.sha256(payload).hexdigest()

    @classmethod
    def load_npz(
        cls, path: str | Path, expected_sha256: str | None = None
    ) -> "TerrainGrid":
        """读取 :meth:`save_npz` 格式，并可校验文件哈希。"""
        import json

        source = Path(path)
        if not source.is_file():
            raise TerrainError(f"高程 NPZ 不存在：{source}")
        actual_hash = sha256_file(source)
        if expected_sha256 and actual_hash.lower() != expected_sha256.lower():
            raise TerrainError(
                f"高程 NPZ SHA-256 不匹配：期望 {expected_sha256}，实际 {actual_hash}"
            )
        try:
            with np.load(source, allow_pickle=False) as data:
                required = {"elevation", "width_m", "height_m", "data_origin"}
                missing = required.difference(data.files)
                if missing:
                    raise TerrainError(f"高程 NPZ 缺少字段：{sorted(missing)}")
                row0 = str(data["row0"]) if "row0" in data.files else "SOUTH"
                col0 = str(data["col0"]) if "col0" in data.files else "WEST"
                if row0 != "SOUTH" or col0 != "WEST":
                    raise TerrainError(
                        f"只接受 row0=SOUTH、col0=WEST 的网格，收到 {row0}/{col0}"
                    )
                extra = {}
                if "extra_json" in data.files:
                    extra = json.loads(str(data["extra_json"]))
                origin_known = (
                    bool(int(data["origin_known"]))
                    if "origin_known" in data.files
                    else False
                )
                grid = cls(
                    elevation=np.asarray(data["elevation"], dtype=np.float64),
                    width_m=float(data["width_m"]),
                    height_m=float(data["height_m"]),
                    origin_e=float(data["origin_e"]) if "origin_e" in data.files else 0.0,
                    origin_n=float(data["origin_n"]) if "origin_n" in data.files else 0.0,
                    data_origin=str(data["data_origin"]),
                    origin_known=origin_known,
                    source_name=(
                        str(data["source_name"]) if "source_name" in data.files else None
                    ),
                    extra=extra,
                )
        except TerrainError:
            raise
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise TerrainError(f"无法读取高程 NPZ {source}: {exc}") from exc
        grid.extra.setdefault("npz_sha256", actual_hash)
        return grid


def load_npz(path: str | Path, expected_sha256: str | None = None) -> TerrainGrid:
    """模块级 NPZ 读取快捷函数。"""
    return TerrainGrid.load_npz(path, expected_sha256=expected_sha256)


def save_npz(grid: TerrainGrid, path: str | Path) -> str:
    """模块级 NPZ 保存快捷函数。"""
    return grid.save_npz(path)


def synthetic_slope(
    width: float,
    height: float,
    base: float = 1420.0,
    slope_deg: float = 12.0,
    *,
    shape: tuple[int, int] = 65,
) -> TerrainGrid:
    """生成沿 +y 抬升的明确合成坡面。

    ``shape`` 为 ``(rows, cols)``；默认 65×65。坡面是精确平面，因此双线性
    采样在任意分辨率下都与 ``base + tan(slope) * y`` 一致。
    """
    width_m = _as_float(width, "width", positive=True)
    height_m = _as_float(height, "height", positive=True)
    base_m = _as_float(base, "base")
    angle = _as_float(slope_deg, "slope_deg")
    if not 0.0 <= angle < 89.0:
        raise TerrainError("slope_deg 必须在 [0, 89) 内")
    if isinstance(shape, int):
        rows = cols = shape
    else:
        try:
            rows, cols = shape
        except (TypeError, ValueError) as exc:
            raise TerrainError("shape 必须是整数或 (rows, cols)") from exc
    if rows < 2 or cols < 2:
        raise TerrainError("shape 行列数必须至少为 2")
    y = np.linspace(0.0, height_m, rows, dtype=np.float64)[:, None]
    elevation = np.broadcast_to(
        base_m + math.tan(math.radians(angle)) * y, (rows, cols)
    ).copy()
    return TerrainGrid(
        elevation=elevation,
        width_m=width_m,
        height_m=height_m,
        origin_e=0.0,
        origin_n=0.0,
        data_origin=SYNTHETIC_TEST,
        origin_known=False,
        source_name="synthetic_slope",
        extra={"base_elev_m": base_m, "slope_deg": angle, "slope_axis": "+y"},
    )


def resample(grid: TerrainGrid, size: int) -> TerrainGrid:
    """双线性重采样为 ``size×size``，要求 ``size=2^n+1``。"""
    if not isinstance(size, int) or size < 3 or (size - 1) & (size - 2):
        raise TerrainError("heightmap size 必须是 2^n+1（如 33/65/129/257）")
    coordinates = np.linspace(0.0, grid.width_m, size)
    northings = np.linspace(0.0, grid.height_m, size)
    xx, yy = np.meshgrid(coordinates, northings)
    elevation = grid.sample(xx, yy)
    return TerrainGrid(
        elevation=np.asarray(elevation, dtype=np.float64),
        width_m=grid.width_m,
        height_m=grid.height_m,
        origin_e=grid.origin_e,
        origin_n=grid.origin_n,
        data_origin=grid.data_origin,
        origin_known=grid.origin_known,
        source_name=grid.source_name,
        extra=dict(grid.extra),
    )


def resample_to_heightmap(grid: TerrainGrid, size: int = 257) -> TerrainGrid:
    """``resample`` 的语义化别名，供 heightmap.png 使用。"""
    return resample(grid, size)


def load_asc(path: str | Path) -> TerrainGrid:
    """读取 ESRI ASCII Grid，并把常见的“首行在北”翻转为 row0=南。

    为避免像元中心/边界歧义，这里按格网节点解释：若头文件给出
    ``xllcorner/yllcorner``，局部网格宽度取 ``(ncols-1)*cellsize``；若给出
    ``xllcenter/yllcenter``，原点取最南最西节点中心。地理原点是否已知仍需
    调用方根据真实 DEM 元数据显式确认，因此默认 ``origin_known=False``。
    """
    source = Path(path)
    if not source.is_file():
        raise TerrainError(f"ASC 高程文件不存在：{source}")
    header: dict[str, float | int | str] = {}
    header_keys = {
        "ncols", "nrows", "xllcorner", "yllcorner",
        "xllcenter", "yllcenter", "cellsize", "nodata_value",
    }
    data_lines: list[str] = []
    try:
        with source.open("r", encoding="utf-8-sig") as stream:
            for line in stream:
                parts = line.split()
                if not parts:
                    continue
                key = parts[0].lower()
                if key in header_keys:
                    if len(parts) < 2:
                        raise TerrainError(f"ASC 头部字段 {key} 缺少值：{source}")
                    header[key] = (
                        int(parts[1]) if key in {"ncols", "nrows"} else float(parts[1])
                    )
                    # 不在这里按字段数停止：NODATA_value 可能位于 cellsize 后。
                    continue
                # 首个非头部 token 即数据起点；保留当前行，避免吞掉首行高程。
                data_lines.append(line)
                data_lines.extend(stream)
                break
        values = (
            np.loadtxt(data_lines, dtype=np.float64)
            if data_lines else np.empty(0, dtype=np.float64)
        )
    except TerrainError:
        raise
    except (OSError, ValueError) as exc:
        raise TerrainError(f"无法读取 ASC {source}: {exc}") from exc

    try:
        ncols = int(header["ncols"])
        nrows = int(header["nrows"])
        cellsize = float(header["cellsize"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TerrainError("ASC 头文件缺少 ncols/nrows/cellsize") from exc
    expected = nrows * ncols
    if values.size != expected:
        raise TerrainError(f"ASC 数据数量 {values.size} != nrows*ncols={expected}")
    array = values.reshape(nrows, ncols)
    nodata = header.get("nodata_value", -9999.0)
    array[array == float(nodata)] = np.nan
    if not np.isfinite(array).all():
        raise TerrainError("ASC 含 NoData/非有限高程；请先在 DEM 管线中填补")
    # ESRI ASCII 第一行通常是北；本模块统一 row0=南。
    array = np.flipud(array)
    if "xllcorner" in header:
        origin_e = float(header["xllcorner"])
        origin_n = float(header["yllcorner"])
    elif "xllcenter" in header:
        origin_e = float(header["xllcenter"])
        origin_n = float(header["yllcenter"])
    else:
        origin_e = origin_n = 0.0
    return TerrainGrid(
        elevation=array,
        width_m=(ncols - 1) * cellsize,
        height_m=(nrows - 1) * cellsize,
        origin_e=origin_e,
        origin_n=origin_n,
        data_origin=REAL_DEM,
        origin_known=False,
        source_name=source.name,
        extra={"asc_cellsize_m": cellsize, "asc_row_order": "north_to_south_source"},
    )
