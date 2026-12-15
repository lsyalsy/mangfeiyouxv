#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""点云预处理、地面归一化、单木分割与冠层参数反演。

算法保持可解释、无 Open3D 依赖：

1. 体素下采样；
2. 可选统计/半径离群点去除；
3. 地面 RANSAC 平面或分位数格网归一化；
4. CHM 最大值栅格化、平滑与局部峰值；
5. 按 XY 最近峰值归属冠层点（等价于以峰值为种子的 Voronoi 分区）；
6. 逐株位置、树高、平均冠幅与凸包体积。

真实数据的分割精度和体积误差仍需带标注实测，不能由合成结果推断。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Literal

from math import prod

import numpy as np
from scipy.ndimage import (
    distance_transform_edt,
    gaussian_filter,
    map_coordinates,
    maximum_filter,
)
from scipy.spatial import ConvexHull, cKDTree
from scipy.spatial import QhullError

from .io import PointCloud, PointCloudError, hash_points, validate_points
from .synthetic import SYNTHETIC_TEST


class PipelineError(PointCloudError):
    """点云管线参数或处理结果错误。"""


class NoTreesDetectedError(PipelineError):
    """地面/植被点中没有可检测的树冠峰值。"""


@dataclass
class PipelineConfig:
    """全部长度单位为 m；设为 0/False 可关闭对应步骤。"""

    voxel_size: float = 0.08
    statistical_filter: bool = True
    statistical_k: int = 16
    statistical_std_ratio: float = 2.5
    radius_filter: bool = False
    radius: float = 0.35
    radius_min_neighbors: int = 4

    ground_method: str = "ransac"
    ground_distance_threshold: float = 0.08
    ground_max_iterations: int = 160
    ground_quantile: float = 0.05
    ground_cell_size: float = 2.0

    chm_resolution: float = 0.12
    chm_smooth_sigma: float = 0.65
    min_tree_height: float = 1.8
    min_peak_distance: float = 2.1
    assign_min_height: float = 0.45
    crown_height_fraction: float = 0.22
    crown_min_height: float = 0.65
    height_percentile: float = 98.0
    crown_percentile_low: float = 1.0
    crown_percentile_high: float = 99.0

    def __post_init__(self) -> None:
        nonnegative = [
            "voxel_size",
            "chm_smooth_sigma",
            "assign_min_height",
        ]
        positive = [
            "statistical_std_ratio",
            "radius",
            "ground_distance_threshold",
            "ground_cell_size",
            "chm_resolution",
            "min_tree_height",
            "min_peak_distance",
            "crown_min_height",
        ]
        for name in nonnegative:
            value = float(getattr(self, name))
            if not np.isfinite(value) or value < 0:
                raise PipelineError(f"{name} 必须是有限非负数，实际 {value!r}")
            setattr(self, name, value)
        for name in positive:
            value = float(getattr(self, name))
            if not np.isfinite(value) or value <= 0:
                raise PipelineError(f"{name} 必须是有限正数，实际 {value!r}")
            setattr(self, name, value)

        for name in ("statistical_k", "ground_max_iterations", "radius_min_neighbors"):
            value = getattr(self, name)
            if not isinstance(value, int) or value < 1:
                raise PipelineError(f"{name} 必须是正整数，实际 {value!r}")
        if self.ground_method not in {"ransac", "quantile"}:
            raise PipelineError(
                f"ground_method 必须是 ransac 或 quantile，实际 {self.ground_method!r}"
            )
        if not 0.0 < float(self.ground_quantile) < 0.5:
            raise PipelineError("ground_quantile 必须位于 (0, 0.5)")
        if not 0.0 <= float(self.crown_height_fraction) < 1.0:
            raise PipelineError("crown_height_fraction 必须位于 [0, 1)")
        if not 50.0 <= float(self.height_percentile) <= 100.0:
            raise PipelineError("height_percentile 必须位于 [50, 100]")
        if not 0.0 <= self.crown_percentile_low < self.crown_percentile_high <= 100.0:
            raise PipelineError("冠幅百分位必须满足 0 <= low < high <= 100")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_config(
    config: PipelineConfig | dict[str, Any] | None = None, **overrides: Any
) -> PipelineConfig:
    """从配置对象/字典创建参数；未知字段直接报错，避免静默拼错参数。"""

    if config is None:
        data: dict[str, Any] = {}
    elif isinstance(config, PipelineConfig):
        data = config.to_dict()
    elif isinstance(config, dict):
        data = dict(config)
    else:
        raise PipelineError("config 必须是 PipelineConfig、dict 或 None")
    data.update(overrides)
    known = {field.name for field in fields(PipelineConfig)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise PipelineError(f"未知点云处理参数：{unknown}")
    try:
        return PipelineConfig(**data)
    except TypeError as exc:
        raise PipelineError(f"点云参数不完整或类型错误：{exc}") from exc


def voxel_downsample(points: Any, voxel_size: float = 0.08) -> np.ndarray:
    """按体素对点取平均；``voxel_size<=0`` 时返回原数组副本。"""

    arr = validate_points(points)
    voxel_size = float(voxel_size)
    if not np.isfinite(voxel_size) or voxel_size < 0:
        raise PipelineError("voxel_size 必须是有限非负数")
    if voxel_size == 0:
        return arr.copy()

    scaled = arr / voxel_size
    int64_limit = float(np.iinfo(np.int64).max)
    if (
        not np.all(np.isfinite(scaled))
        or np.max(np.abs(scaled)) > int64_limit
        or np.max(np.ptp(scaled, axis=0)) > int64_limit - 2.0
    ):
        raise PipelineError(
            "坐标或坐标范围相对 voxel_size 过大，体素索引会溢出；"
            "请增大体素、检查坐标单位或先平移坐标原点"
        )
    keys = np.floor(scaled).astype(np.int64)
    # 平移到非负整数后编码，避免负坐标在 unique 时产生歧义。
    minima = keys.min(axis=0)
    keys -= minima
    spans = keys.max(axis=0) + 1
    total_cells = prod(int(span) for span in spans)
    if total_cells > np.iinfo(np.int64).max:
        # 极大范围/极小体素时不构造可能溢出的扁平化键，直接按行 unique。
        _, inverse = np.unique(keys, axis=0, return_inverse=True)
    else:
        flat = (keys[:, 0] * spans[1] + keys[:, 1]) * spans[2] + keys[:, 2]
        _, inverse = np.unique(flat, return_inverse=True)

    count = int(inverse.max()) + 1
    sums = np.zeros((count, 3), dtype=np.float64)
    np.add.at(sums, inverse, arr)
    counts = np.bincount(inverse, minlength=count).astype(np.float64)
    return np.ascontiguousarray(sums / counts[:, None])


def statistical_outlier_mask(
    points: Any, k: int = 16, std_ratio: float = 2.5
) -> tuple[np.ndarray, dict[str, Any]]:
    """返回统计离群点保留掩码和阈值信息。"""

    arr = validate_points(points)
    if not isinstance(k, int) or k < 1:
        raise PipelineError("k 必须是正整数")
    if not np.isfinite(std_ratio) or std_ratio <= 0:
        raise PipelineError("std_ratio 必须是有限正数")
    n = len(arr)
    if n <= k + 1:
        return np.ones(n, dtype=bool), {
            "enabled": True,
            "skipped": True,
            "reason": "点数不足以计算 k 邻域",
            "removed": 0,
        }

    tree = cKDTree(arr)
    distances, _ = tree.query(arr, k=k + 1)
    mean_distances = np.mean(distances[:, 1:], axis=1)
    global_mean = float(np.mean(mean_distances))
    global_std = float(np.std(mean_distances))
    threshold = global_mean + std_ratio * global_std
    keep = mean_distances <= threshold
    return keep, {
        "enabled": True,
        "skipped": False,
        "k": k,
        "std_ratio": std_ratio,
        "mean_neighbor_distance": global_mean,
        "std_neighbor_distance": global_std,
        "threshold_m": float(threshold),
        "removed": int(np.count_nonzero(~keep)),
    }


def remove_statistical_outliers(
    points: Any, k: int = 16, std_ratio: float = 2.5
) -> np.ndarray:
    """移除平均邻域距离超过全局均值 + ``std_ratio`` 倍标准差的点。"""

    arr = validate_points(points)
    keep, _ = statistical_outlier_mask(arr, k=k, std_ratio=std_ratio)
    return arr[keep]


def radius_outlier_mask(
    points: Any, radius: float = 0.35, min_neighbors: int = 4
) -> tuple[np.ndarray, dict[str, Any]]:
    """保留半径内至少有 ``min_neighbors`` 个其他点的点。"""

    arr = validate_points(points)
    radius = float(radius)
    if not np.isfinite(radius) or radius <= 0:
        raise PipelineError("radius 必须是有限正数")
    if not isinstance(min_neighbors, int) or min_neighbors < 1:
        raise PipelineError("min_neighbors 必须是正整数")

    n = len(arr)
    if n == 1:
        return np.zeros(1, dtype=bool), {
            "enabled": True,
            "removed": 1,
            "radius_m": radius,
            "min_neighbors": min_neighbors,
        }
    tree = cKDTree(arr)
    counts = np.asarray(tree.query_ball_point(arr, r=radius, return_length=True))
    # query_ball_point 包含点自身。
    keep = counts - 1 >= min_neighbors
    return keep, {
        "enabled": True,
        "radius_m": radius,
        "min_neighbors": min_neighbors,
        "removed": int(np.count_nonzero(~keep)),
    }


def remove_radius_outliers(
    points: Any, radius: float = 0.35, min_neighbors: int = 4
) -> np.ndarray:
    """半径离群点去除的数组接口。"""

    arr = validate_points(points)
    keep, _ = radius_outlier_mask(arr, radius=radius, min_neighbors=min_neighbors)
    return arr[keep]


def preprocess_point_cloud(
    points: Any, config: PipelineConfig | dict[str, Any] | None = None, **overrides: Any
) -> tuple[np.ndarray, dict[str, Any]]:
    """体素下采样及可选离群去除，返回处理后点和计数审计信息。"""

    cfg = make_config(config, **overrides)
    arr = validate_points(points)
    info: dict[str, Any] = {
        "input_count": len(arr),
        "voxel_size_m": cfg.voxel_size,
        "statistical": {"enabled": cfg.statistical_filter},
        "radius": {"enabled": cfg.radius_filter},
    }
    processed = voxel_downsample(arr, cfg.voxel_size)
    info["after_voxel_count"] = len(processed)

    if cfg.statistical_filter:
        keep, stat_info = statistical_outlier_mask(
            processed, k=cfg.statistical_k, std_ratio=cfg.statistical_std_ratio
        )
        processed = processed[keep]
        info["statistical"] = stat_info

    if cfg.radius_filter:
        keep, radius_info = radius_outlier_mask(
            processed, radius=cfg.radius, min_neighbors=cfg.radius_min_neighbors
        )
        processed = processed[keep]
        info["radius"] = radius_info

    if len(processed) < 3:
        raise PipelineError("离群点去除后剩余点不足 3 个，无法继续地面估计")
    info["output_count"] = len(processed)
    return processed, info


class GroundModel:
    """平面或分位数格网地面模型，可对任意 XY 查询地面高程。"""

    def __init__(
        self,
        method: str,
        *,
        coefficients: tuple[float, float, float] | None = None,
        x_min: float | None = None,
        y_min: float | None = None,
        cell_size: float | None = None,
        grid: np.ndarray | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.method = method
        self.coefficients = coefficients
        self.x_min = x_min
        self.y_min = y_min
        self.cell_size = cell_size
        self.grid = grid
        self.metadata = metadata or {}

    def ground_z(self, x: Any, y: Any) -> Any:
        """查询地面 AMSL 高程；标量输入返回 float，数组输入返回 ndarray。"""

        x_arr = np.asarray(x, dtype=np.float64)
        y_arr = np.asarray(y, dtype=np.float64)
        if x_arr.shape != y_arr.shape:
            raise PipelineError("ground_z 的 x/y 形状必须一致")
        scalar_query = x_arr.ndim == 0 and y_arr.ndim == 0
        x_arr = np.atleast_1d(x_arr)
        y_arr = np.atleast_1d(y_arr)
        if self.method == "ransac":
            assert self.coefficients is not None
            a, b, c = self.coefficients
            z = a * x_arr + b * y_arr + c
        elif self.method == "quantile":
            assert self.grid is not None
            assert self.x_min is not None and self.y_min is not None
            assert self.cell_size is not None
            rows, cols = self.grid.shape
            # grid[r, c] 对应格网中心 (x_min+(c+0.5)*cell,
            # y_min+(r+0.5)*cell)，因此查询坐标需减去半个格网。
            col_index = (x_arr - self.x_min) / self.cell_size - 0.5
            row_index = (y_arr - self.y_min) / self.cell_size - 0.5
            z = map_coordinates(
                self.grid,
                [row_index, col_index],
                order=1,
                mode="nearest",
                prefilter=False,
            )
        else:  # pragma: no cover - 构造时已限制
            raise PipelineError(f"未知地面模型：{self.method}")
        if scalar_query:
            return float(z[0])
        return z

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"method": self.method, **self.metadata}
        if self.coefficients is not None:
            result["plane_coefficients"] = list(self.coefficients)
        if self.grid is not None:
            result["grid_shape"] = list(self.grid.shape)
            result["cell_size_m"] = self.cell_size
        return result


def _fit_plane(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> tuple[float, float, float]:
    design = np.column_stack((x, y, np.ones_like(x)))
    coef, _, _, _ = np.linalg.lstsq(design, z, rcond=None)
    return float(coef[0]), float(coef[1]), float(coef[2])


def ground_ransac(
    points: Any,
    distance_threshold: float = 0.08,
    max_iterations: int = 160,
    random_seed: int = 20261204,
) -> tuple[GroundModel, np.ndarray]:
    """确定性 RANSAC 平面拟合，返回模型和地面内点掩码。

    对明显坡地可用；真实地形起伏较大时应改用 ``quantile`` 格网或
    外部 DEM。当前平面模型不是完整的复杂地形滤波算法。
    """

    arr = validate_points(points)
    if len(arr) < 3:
        raise PipelineError("RANSAC 地面拟合至少需要 3 个点")
    if not np.isfinite(distance_threshold) or distance_threshold <= 0:
        raise PipelineError("distance_threshold 必须是有限正数")
    if not isinstance(max_iterations, int) or max_iterations < 1:
        raise PipelineError("max_iterations 必须是正整数")

    x, y, z = arr[:, 0], arr[:, 1], arr[:, 2]
    x_mean, y_mean = float(np.mean(x)), float(np.mean(y))
    xc, yc = x - x_mean, y - y_mean
    rng = np.random.default_rng(random_seed)
    best_mask = np.zeros(len(arr), dtype=bool)
    best_count = -1
    best_coef: tuple[float, float, float] | None = None

    for _ in range(max_iterations):
        sample = rng.choice(len(arr), size=3, replace=False)
        sx, sy, sz = xc[sample], yc[sample], z[sample]
        determinant = (sx[1] - sx[0]) * (sy[2] - sy[0]) - (sx[2] - sx[0]) * (
            sy[1] - sy[0]
        )
        if abs(determinant) < 1e-12:
            continue
        try:
            a, b, c0 = _fit_plane(sx, sy, sz)
        except np.linalg.LinAlgError:
            continue
        residual = np.abs(z - (a * xc + b * yc + c0))
        mask = residual <= distance_threshold
        count = int(np.count_nonzero(mask))
        if count > best_count:
            best_count = count
            best_mask = mask
            best_coef = (a, b, c0)

    if best_coef is None or best_count < 3:
        raise PipelineError("RANSAC 未能找到稳定地面平面，可尝试 ground_method='quantile'")

    # 用全部内点迭代精化，并把中心化平面换回原坐标。
    coef = best_coef
    mask = best_mask
    for _ in range(3):
        a, b, c0 = _fit_plane(xc[mask], yc[mask], z[mask])
        residual = np.abs(z - (a * xc + b * yc + c0))
        new_mask = residual <= distance_threshold
        if np.count_nonzero(new_mask) < 3:
            break
        if np.array_equal(new_mask, mask):
            mask = new_mask
            coef = (a, b, c0)
            break
        mask = new_mask
        coef = (a, b, c0)

    a, b, c0 = coef
    coefficients = (a, b, float(c0 - a * x_mean - b * y_mean))
    model = GroundModel(
        "ransac",
        coefficients=coefficients,
        metadata={
            "distance_threshold_m": float(distance_threshold),
            "iterations": max_iterations,
            "ground_inlier_count": int(np.count_nonzero(mask)),
            "ground_inlier_fraction": float(np.mean(mask)),
            "random_seed": random_seed,
            "terrain_limit": "单平面近似；复杂起伏地形请使用 quantile 或外部 DEM",
        },
    )
    return model, mask


def ground_quantile_grid(
    points: Any,
    cell_size: float = 2.0,
    quantile: float = 0.05,
) -> GroundModel:
    """分位数地面格网；空格网由最近有效单元填补，再双线性查询。"""

    arr = validate_points(points)
    cell_size = float(cell_size)
    if not np.isfinite(cell_size) or cell_size <= 0:
        raise PipelineError("ground_cell_size 必须是有限正数")
    if not 0 < quantile < 0.5:
        raise PipelineError("ground_quantile 必须位于 (0, 0.5)")

    x, y, z = arr[:, 0], arr[:, 1], arr[:, 2]
    x_min, y_min = float(x.min()), float(y.min())
    x_max, y_max = float(x.max()), float(y.max())
    cols = max(1, int(np.floor((x_max - x_min) / cell_size)) + 1)
    rows = max(1, int(np.floor((y_max - y_min) / cell_size)) + 1)
    col_index = np.minimum(((x - x_min) / cell_size).astype(int), cols - 1)
    row_index = np.minimum(((y - y_min) / cell_size).astype(int), rows - 1)
    flat = row_index * cols + col_index
    grid = np.full(rows * cols, np.nan, dtype=np.float64)

    # 按格网一次性排序后分组，避免“每个格网扫描全部点”的 O(C×N) 退化。
    order = np.argsort(flat, kind="stable")
    sorted_cells = flat[order]
    sorted_z = z[order]
    unique_cells, starts = np.unique(sorted_cells, return_index=True)
    ends = np.r_[starts[1:], len(sorted_z)]
    for cell, start, end in zip(unique_cells, starts, ends):
        # 小样本单元的低分位数不稳定，但仍保留；空格才进行最近邻填补。
        grid[int(cell)] = float(np.quantile(sorted_z[start:end], quantile))

    valid = np.isfinite(grid)
    if not np.any(valid):  # pragma: no cover - 至少一个点时必然有有效单元
        raise PipelineError("分位数地面格网没有有效单元")
    filled = grid.copy()
    if not np.all(valid):
        indices = distance_transform_edt(~valid.reshape(rows, cols), return_distances=False, return_indices=True)
        grid_2d = grid.reshape(rows, cols)
        filled_2d = grid_2d[tuple(indices)]
    else:
        filled_2d = grid.reshape(rows, cols).copy()

    return GroundModel(
        "quantile",
        x_min=x_min,
        y_min=y_min,
        cell_size=cell_size,
        grid=np.ascontiguousarray(filled_2d),
        metadata={
            "quantile": float(quantile),
            "cell_size_m": cell_size,
            "valid_cells": int(np.count_nonzero(valid)),
            "total_cells": rows * cols,
            "empty_cells_filled": int(rows * cols - np.count_nonzero(valid)),
        },
    )


def normalize_ground(
    points: Any,
    method: Literal["ransac", "quantile"] = "ransac",
    *,
    distance_threshold: float = 0.08,
    max_iterations: int = 160,
    quantile: float = 0.05,
    cell_size: float = 2.0,
) -> tuple[np.ndarray, GroundModel]:
    """返回地面归一化点（z 为相对地面高度）和地面模型。"""

    arr = validate_points(points)
    if method == "ransac":
        model, _ = ground_ransac(
            arr,
            distance_threshold=distance_threshold,
            max_iterations=max_iterations,
        )
    elif method == "quantile":
        model = ground_quantile_grid(arr, cell_size=cell_size, quantile=quantile)
    else:
        raise PipelineError(f"未知地面归一化方法：{method!r}")

    normalized = arr.copy()
    normalized[:, 2] = arr[:, 2] - model.ground_z(arr[:, 0], arr[:, 1])
    if not np.all(np.isfinite(normalized)):
        raise PipelineError("地面归一化产生非法坐标")
    return normalized, model


def _chm_grid(
    normalized: np.ndarray, resolution: float
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    x, y, h = normalized[:, 0], normalized[:, 1], normalized[:, 2]
    x_min, y_min = float(x.min()), float(y.min())
    x_max, y_max = float(x.max()), float(y.max())
    cols = max(1, int(np.floor((x_max - x_min) / resolution)) + 1)
    rows = max(1, int(np.floor((y_max - y_min) / resolution)) + 1)
    col = np.clip(((x - x_min) / resolution).astype(int), 0, cols - 1)
    row = np.clip(((y - y_min) / resolution).astype(int), 0, rows - 1)

    # 只使用可能形成冠层的点，避免地面噪声把 CHM 空白填充为近地值。
    canopy = h >= 0.30
    if not np.any(canopy):
        raise NoTreesDetectedError("没有高于地面 0.30 m 的植被点，无法生成 CHM")
    chm = np.full((rows, cols), np.nan, dtype=np.float64)
    flat = row[canopy] * cols + col[canopy]
    heights = h[canopy]
    maximum = np.full(rows * cols, -np.inf, dtype=np.float64)
    np.maximum.at(maximum, flat, heights)
    maximum[~np.isfinite(maximum)] = np.nan
    chm = maximum.reshape(rows, cols)

    valid = np.isfinite(chm)
    if not np.any(valid):
        raise NoTreesDetectedError("CHM 没有有效高度")
    observed = valid.copy()
    if not np.all(valid):
        indices = distance_transform_edt(
            ~valid, return_distances=False, return_indices=True
        )
        chm = chm[tuple(indices)]
    return chm, observed, {
        "x_min": x_min,
        "y_min": y_min,
        "x_max": x_max,
        "y_max": y_max,
        "rows": rows,
        "cols": cols,
        "resolution_m": resolution,
    }


def detect_tree_peaks(
    normalized: np.ndarray, config: PipelineConfig
) -> tuple[list[dict[str, float]], np.ndarray, dict[str, Any]]:
    """CHM 局部峰值 + 高度排序非极大值抑制。"""

    chm, observed, bounds = _chm_grid(normalized, config.chm_resolution)
    if config.chm_smooth_sigma > 0:
        smoothed = gaussian_filter(chm, sigma=config.chm_smooth_sigma, mode="nearest")
    else:
        smoothed = chm
    peak_radius_cells = max(
        1, int(np.floor(config.min_peak_distance / config.chm_resolution / 2.0))
    )
    footprint_size = 2 * peak_radius_cells + 1
    local_max = maximum_filter(smoothed, size=footprint_size, mode="nearest")
    # 平滑后的峰值可能偏移到少数空栅格；只允许邻近真实 CHM 支撑的峰，
    # 不允许在远离冠层的插值空地/样地边缘制造检测结果。
    support_distance = distance_transform_edt(~observed)
    support_radius_cells = max(1, int(np.ceil(0.35 / config.chm_resolution)))
    candidates = np.argwhere(
        (support_distance <= support_radius_cells)
        & (smoothed >= config.min_tree_height)
        & (smoothed >= local_max - 1e-12)
    )
    if candidates.size == 0:
        raise NoTreesDetectedError(
            f"未检测到高于 {config.min_tree_height:.2f} m 的树冠峰值；"
            "请检查是否只有地面点、树高阈值是否过大或地面归一化是否错误"
        )

    candidates_sorted = sorted(
        candidates,
        key=lambda rc: float(smoothed[rc[0], rc[1]]),
        reverse=True,
    )
    selected: list[tuple[int, int]] = []
    selected_xy: list[tuple[float, float]] = []
    for row, col in candidates_sorted:
        x = bounds["x_min"] + (col + 0.5) * config.chm_resolution
        y = bounds["y_min"] + (row + 0.5) * config.chm_resolution
        if any(
            (x - old_x) ** 2 + (y - old_y) ** 2
            < config.min_peak_distance**2
            for old_x, old_y in selected_xy
        ):
            continue
        selected.append((int(row), int(col)))
        selected_xy.append((x, y))

    peaks = [
        {
            "x": xy[0],
            "y": xy[1],
            "chm_height": float(smoothed[row, col]),
            "row": row,
            "col": col,
        }
        for (row, col), xy in zip(selected, selected_xy)
    ]
    # 按 y、x 排序，使 ID 与输入顺序无关且报告可复现。
    peaks.sort(key=lambda peak: (peak["y"], peak["x"]))
    info = {
        "method": "CHM local maxima + height-sorted NMS",
        "candidate_count": int(len(candidates)),
        "peak_count": len(peaks),
        "min_peak_distance_m": config.min_peak_distance,
        "min_tree_height_m": config.min_tree_height,
        "bounds": bounds,
        "chm_max_m": float(np.nanmax(smoothed)),
    }
    return peaks, smoothed, info


def _crown_volume(points: np.ndarray) -> tuple[float, str]:
    """凸包体积；退化/共面点使用包围盒椭球近似兜底。"""

    if len(points) >= 4:
        try:
            hull = ConvexHull(points[:, :3])
            volume = float(hull.volume)
            if np.isfinite(volume) and volume > 0:
                return volume, "convex_hull"
        except QhullError:
            pass

    xyz_range = np.ptp(points, axis=0)
    dx, dy, dz = (max(float(value), 0.05) for value in xyz_range)
    # 半轴为范围的一半，椭球体积 pi/6 * dx*dy*dz。
    volume = float(np.pi / 6.0 * dx * dy * dz)
    return volume, "ellipsoid_range_fallback"


def segment_trees(
    normalized_points: Any,
    config: PipelineConfig | dict[str, Any] | None = None,
    ground_model: GroundModel | None = None,
    **overrides: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """对地面归一化点进行峰值检测和逐株参数反演。

    返回 ``(trees, segmentation_info)``。每株同时提供 Schema 风格字段
    （``height_m/crown_diam_m/crown_volume_m3``）和任务短字段
    （``height/crown_diam/crown_volume``），便于不同调用方读取。
    """

    cfg = make_config(config, **overrides)
    arr = validate_points(normalized_points)
    peaks, _, info = detect_tree_peaks(arr, cfg)
    peak_xy = np.asarray([[peak["x"], peak["y"]] for peak in peaks], dtype=np.float64)

    heights = arr[:, 2]
    assignable = heights >= cfg.assign_min_height
    if not np.any(assignable):
        raise NoTreesDetectedError("没有足够高的冠层点可分配到峰值")
    assign_indices = np.flatnonzero(assignable)
    query_points = arr[assign_indices]
    _, nearest = cKDTree(peak_xy).query(query_points[:, :2], k=1)

    trees: list[dict[str, Any]] = []
    for index, peak in enumerate(peaks):
        member_indices = assign_indices[nearest == index]
        if member_indices.size == 0:
            # NMS 后理论上不会发生；保留明确错误而不是伪造空树参数。
            raise PipelineError(f"峰值 {index + 1} 没有分配到任何点")
        member = arr[member_indices]
        h = member[:, 2]
        height = float(np.percentile(h, cfg.height_percentile))
        crown_cutoff = max(cfg.crown_min_height, cfg.crown_height_fraction * height)
        crown = member[h >= crown_cutoff]
        if len(crown) < 4:
            crown = member

        low = cfg.crown_percentile_low
        high = cfg.crown_percentile_high
        x_low, x_high = np.percentile(crown[:, 0], [low, high])
        y_low, y_high = np.percentile(crown[:, 1], [low, high])
        crown_diameter = float(((x_high - x_low) + (y_high - y_low)) / 2.0)
        if crown_diameter <= 0:
            crown_diameter = float(max(np.ptp(crown[:, 0]), np.ptp(crown[:, 1]), 0.05))
        volume, volume_method = _crown_volume(crown)

        x = float(peak["x"])
        y = float(peak["y"])
        if ground_model is not None:
            z = float(ground_model.ground_z(x, y))
        else:
            # 没有地面模型时，z 保持输入的原始 z 语义；若输入已归一化，
            # 则 z=0，调用方应传入 GroundModel 以获得 AMSL 高程。
            z = 0.0

        tree_id = f"T{index + 1:04d}"
        tree = {
            "tree_id": tree_id,
            "x": x,
            "y": y,
            "z": z,
            "height_m": height,
            "crown_diam_m": crown_diameter,
            "crown_volume_m3": volume,
            # 任务描述中的短字段兼容别名。
            "height": height,
            "crown_diam": crown_diameter,
            "crown_volume": volume,
            "point_count": int(len(member)),
            "crown_point_count": int(len(crown)),
            "peak_height_m": float(peak["chm_height"]),
            "crown_volume_method": volume_method,
            "segmentation": "nearest_peak_xy",
        }
        trees.append(tree)

    info.update(
        {
            "assignment": "nearest CHM peak in XY",
            "assign_min_height_m": cfg.assign_min_height,
            "assigned_point_count": int(len(query_points)),
            "unassigned_below_height_count": int(len(arr) - len(query_points)),
        }
    )
    return trees, info


def run_pipeline(
    points: Any | PointCloud,
    config: PipelineConfig | dict[str, Any] | None = None,
    *,
    source: str | None = None,
    source_hash: str | None = None,
    input_path: str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """执行完整预处理/归一化/分割并返回可 JSON 序列化的报告。

    真实文件的 ``source_hash`` 应为原始文件 SHA-256；合成数组未提供时
    使用规范化点数组哈希，二者在报告中通过 ``hash_basis`` 区分。
    """

    if isinstance(points, PointCloud):
        cloud = points
        arr = cloud.points
        source = source or cloud.source
        source_hash = source_hash or cloud.source_hash
        input_path = input_path or cloud.metadata.get("path")
    else:
        arr = validate_points(points)
        cloud = None

    cfg = make_config(config, **overrides)
    origin = (source or "UNKNOWN").upper()
    if "SYNTHETIC" in origin:
        origin = SYNTHETIC_TEST
    elif origin not in {"REAL_DATA", "UNKNOWN"}:
        origin = origin

    if source_hash:
        input_sha256 = source_hash
        hash_basis = "source_file_sha256" if input_path else "provided_sha256"
    else:
        input_sha256 = hash_points(arr)
        hash_basis = "normalized_float64_points_sha256"

    processed, preprocess_info = preprocess_point_cloud(arr, cfg)
    normalized, ground_model = normalize_ground(
        processed,
        method=cfg.ground_method,
        distance_threshold=cfg.ground_distance_threshold,
        max_iterations=cfg.ground_max_iterations,
        quantile=cfg.ground_quantile,
        cell_size=cfg.ground_cell_size,
    )
    trees, segmentation_info = segment_trees(normalized, cfg, ground_model=ground_model)

    report: dict[str, Any] = {
        "schema_version": "pointcloud-v1",
        "data_origin": origin,
        "source": origin,
        "input_path": str(input_path) if input_path else None,
        "input_sha256": input_sha256,
        "input_hash": input_sha256,
        "hash_basis": hash_basis,
        "parameters": cfg.to_dict(),
        "preprocessing": preprocess_info,
        "ground": ground_model.to_dict(),
        "segmentation": segmentation_info,
        "tree_count": len(trees),
        "trees": trees,
        "accuracy_scope": (
            "SYNTHETIC_ONLY_NOT_REAL_ACCURACY"
            if origin == SYNTHETIC_TEST
            else "REAL_REFERENCE_NOT_YET_VALIDATED"
        ),
        "accuracy_warning": (
            "仅为合成数据算法回归，不是真实果园精度。"
            if origin == SYNTHETIC_TEST
            else "真实点云结果尚未经独立真值和样地实测验证，不能宣称真实精度。"
        ),
        "real_world_accuracy_status": (
            "NOT_APPLICABLE_SYNTHETIC"
            if origin == SYNTHETIC_TEST
            else "BLOCKED_EXTERNAL"
        ),
    }
    if cloud is not None and cloud.metadata:
        report["source_metadata"] = cloud.metadata
    return report


def process_point_cloud(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """``run_pipeline`` 的兼容别名。"""

    return run_pipeline(*args, **kwargs)


def detect_trees(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
    """仅返回逐株列表的便捷接口。"""

    return run_pipeline(*args, **kwargs)["trees"]
