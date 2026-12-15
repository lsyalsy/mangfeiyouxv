#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""带单株真值的合成果园点云。

仅用于离线算法回归，不代表真实果树形态、真实采集噪声或真实精度。
场景为水平/缓坡地面上的分离良好乔木，树冠用椭球表面与少量内部点近似。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .io import PointCloud, hash_points, validate_points


SYNTHETIC_ORIGIN = "SYNTHETIC_TEST"
SYNTHETIC_TEST = SYNTHETIC_ORIGIN


@dataclass
class SyntheticCloud:
    """合成点云、逐株真值和逐点标签（0=地面/噪声，>0=树序号）。"""

    points: np.ndarray
    trees: list[dict[str, Any]]
    labels: np.ndarray
    seed: int
    parameters: dict[str, Any] = field(default_factory=dict)
    source: str = SYNTHETIC_ORIGIN

    def __post_init__(self) -> None:
        self.points = validate_points(self.points)
        self.labels = np.asarray(self.labels, dtype=np.int64)
        if self.labels.shape != (len(self.points),):
            raise ValueError("labels 长度必须与 points 相同")
        if self.source != SYNTHETIC_ORIGIN:
            raise ValueError("合成数据来源标记必须为 SYNTHETIC_TEST")

    @property
    def ground_truth(self) -> list[dict[str, Any]]:
        return self.trees

    @property
    def truth(self) -> list[dict[str, Any]]:
        return self.trees

    @property
    def input_sha256(self) -> str:
        return hash_points(self.points)

    def to_point_cloud(self) -> PointCloud:
        return PointCloud(
            points=self.points.copy(),
            source=SYNTHETIC_ORIGIN,
            source_hash=self.input_sha256,
            metadata={
                "seed": self.seed,
                "parameters": self.parameters,
                "truth_tree_count": len(self.trees),
                "accuracy_warning": "仅为合成测试，不代表真实点云精度",
            },
        )

    def truth_xyz(self) -> np.ndarray:
        return np.asarray(
            [[tree["x"], tree["y"], tree["z"]] for tree in self.trees],
            dtype=np.float64,
        )


def terrain_z(
    x: np.ndarray | float,
    y: np.ndarray | float,
    slope_x: float = 0.025,
    slope_y: float = -0.015,
    intercept: float = 100.0,
) -> np.ndarray:
    """合成地形高程；真值树 z 为树心处的地面高程。"""

    return intercept + slope_x * np.asarray(x) + slope_y * np.asarray(y)


def _require_positive(name: str, value: float) -> float:
    value = float(value)
    if not np.isfinite(value) or value <= 0:
        raise ValueError(f"{name} 必须是有限正数，实际为 {value!r}")
    return value


def _require_nonnegative(name: str, value: float) -> float:
    value = float(value)
    if not np.isfinite(value) or value < 0:
        raise ValueError(f"{name} 必须是有限非负数，实际为 {value!r}")
    return value


def generate_synthetic_orchard(
    rows: int = 4,
    cols: int = 4,
    *,
    spacing_x: float = 4.5,
    spacing_y: float = 4.5,
    height_range: tuple[float, float] = (3.0, 4.2),
    crown_radius_range: tuple[float, float] = (1.0, 1.25),
    points_per_tree: int = 420,
    ground_points_per_m2: float = 10.0,
    ground_noise_m: float = 0.015,
    canopy_noise_m: float = 0.018,
    position_jitter_m: float = 0.06,
    outlier_count: int = 8,
    seed: int = 20261204,
    slope_x: float = 0.025,
    slope_y: float = -0.015,
    ground_intercept: float = 100.0,
) -> SyntheticCloud:
    """生成确定性的分离林分。

    同种子、同参数下点坐标、顺序、标签与真值完全一致。默认 4×4、
    4.5 m 株行距、约 2.0~2.5 m 冠幅，树冠之间有明显间隙。
    """

    if not isinstance(rows, int) or not isinstance(cols, int) or rows < 1 or cols < 1:
        raise ValueError(f"rows/cols 必须为正整数，实际 rows={rows!r}, cols={cols!r}")
    if not isinstance(points_per_tree, int) or points_per_tree < 10:
        raise ValueError("points_per_tree 必须是 >=10 的整数")
    if not isinstance(outlier_count, int) or outlier_count < 0:
        raise ValueError("outlier_count 必须是非负整数")
    spacing_x = _require_positive("spacing_x", spacing_x)
    spacing_y = _require_positive("spacing_y", spacing_y)
    ground_points_per_m2 = _require_positive(
        "ground_points_per_m2", ground_points_per_m2
    )
    ground_noise_m = _require_nonnegative("ground_noise_m", ground_noise_m)
    canopy_noise_m = _require_nonnegative("canopy_noise_m", canopy_noise_m)
    position_jitter_m = _require_nonnegative("position_jitter_m", position_jitter_m)
    slope_x = float(slope_x)
    slope_y = float(slope_y)
    ground_intercept = float(ground_intercept)
    if not all(np.isfinite(value) for value in (slope_x, slope_y, ground_intercept)):
        raise ValueError("slope_x/slope_y/ground_intercept 必须是有限数值")

    h_min, h_max = map(float, height_range)
    r_min, r_max = map(float, crown_radius_range)
    if not (0.5 <= h_min <= h_max):
        raise ValueError("height_range 必须满足 0.5 <= min <= max")
    if not (0.1 <= r_min <= r_max):
        raise ValueError("crown_radius_range 必须满足 0.1 <= min <= max")
    if r_max * 2.0 >= min(spacing_x, spacing_y) * 0.9:
        raise ValueError("树冠过大或株行距过小，无法保证默认测试所需的分离性")

    rng = np.random.default_rng(int(seed))
    parameters = {
        "rows": rows,
        "cols": cols,
        "spacing_x_m": spacing_x,
        "spacing_y_m": spacing_y,
        "height_range_m": [h_min, h_max],
        "crown_radius_range_m": [r_min, r_max],
        "points_per_tree": points_per_tree,
        "ground_points_per_m2": ground_points_per_m2,
        "ground_noise_m": ground_noise_m,
        "canopy_noise_m": canopy_noise_m,
        "position_jitter_m": position_jitter_m,
        "outlier_count": outlier_count,
        "seed": int(seed),
        "terrain": {
            "model": "plane",
            "slope_x": slope_x,
            "slope_y": slope_y,
            "intercept_m": ground_intercept,
        },
        "origin": SYNTHETIC_ORIGIN,
    }

    x_extent = (cols - 1) * spacing_x
    y_extent = (rows - 1) * spacing_y
    margin = max(2.0, min(spacing_x, spacing_y) * 0.6)
    x_min, x_max = -x_extent / 2 - margin, x_extent / 2 + margin
    y_min, y_max = -y_extent / 2 - margin, y_extent / 2 + margin
    area = (x_max - x_min) * (y_max - y_min)
    ground_count = max(100, int(round(area * ground_points_per_m2)))

    gx = rng.uniform(x_min, x_max, ground_count)
    gy = rng.uniform(y_min, y_max, ground_count)
    gz = terrain_z(gx, gy, slope_x, slope_y, ground_intercept)
    gz += rng.normal(0.0, ground_noise_m, ground_count)
    ground = np.column_stack((gx, gy, gz))
    point_chunks = [ground]
    label_chunks = [np.zeros(ground_count, dtype=np.int64)]
    trees: list[dict[str, Any]] = []

    tree_index = 0
    for row in range(1, rows + 1):
        for col in range(1, cols + 1):
            tree_index += 1
            cx = (col - 1 - (cols - 1) / 2) * spacing_x
            cy = (row - 1 - (rows - 1) / 2) * spacing_y
            if position_jitter_m:
                cx += rng.uniform(-position_jitter_m, position_jitter_m)
                cy += rng.uniform(-position_jitter_m, position_jitter_m)

            height = float(rng.uniform(h_min, h_max))
            radius = float(rng.uniform(r_min, r_max))
            rx = radius * float(rng.uniform(0.96, 1.04))
            ry = radius * float(rng.uniform(0.96, 1.04))
            ground_at_center = float(
                terrain_z(cx, cy, slope_x, slope_y, ground_intercept)
            )

            crown_bottom = 0.28 * height
            crown_top = height
            center_z = (crown_bottom + crown_top) / 2.0
            vertical_radius = (crown_top - crown_bottom) / 2.0

            n_surface = int(round(points_per_tree * 0.86))
            n_inner = points_per_tree - n_surface
            directions = rng.normal(size=(n_surface, 3))
            directions /= np.linalg.norm(directions, axis=1, keepdims=True)
            surface = directions
            if n_inner:
                inner_directions = rng.normal(size=(n_inner, 3))
                inner_directions /= np.linalg.norm(
                    inner_directions, axis=1, keepdims=True
                )
                radial = rng.uniform(0.35, 0.95, size=(n_inner, 1))
                inner = inner_directions * radial
                local = np.vstack((surface, inner))
            else:
                local = surface

            # 顶部加密，降低 CHM 峰值恰好落在网格空穴或侧面的概率。
            top_count = max(8, points_per_tree // 35)
            top_theta = rng.uniform(0.0, 2.0 * np.pi, top_count)
            top_r = radius * rng.uniform(0.0, 0.16, top_count)
            top_z = height - top_r * top_r / max(radius * radius, 1e-9) * vertical_radius
            top_local = np.column_stack(
                (
                    top_r * np.cos(top_theta) / max(rx, 1e-9),
                    top_r * np.sin(top_theta) / max(ry, 1e-9),
                    (top_z - center_z) / vertical_radius,
                )
            )
            local = np.vstack((local, top_local))

            # 少量树干点有助于形成完整株级点云，但不参与树冠凸包的主体。
            trunk_count = max(6, points_per_tree // 70)
            trunk_z = rng.uniform(0.05, crown_bottom, trunk_count)
            trunk_angle = rng.uniform(0.0, 2.0 * np.pi, trunk_count)
            trunk_r = rng.uniform(0.0, 0.055, trunk_count)
            trunk_local = np.column_stack(
                (
                    trunk_r * np.cos(trunk_angle),
                    trunk_r * np.sin(trunk_angle),
                    (trunk_z - center_z) / vertical_radius,
                )
            )

            crown_x = cx + local[:, 0] * rx
            crown_y = cy + local[:, 1] * ry
            relative_z = center_z + local[:, 2] * vertical_radius
            crown_z = terrain_z(crown_x, crown_y, slope_x, slope_y, ground_intercept)
            crown_z += relative_z
            crown_z += rng.normal(0.0, canopy_noise_m, len(crown_z))

            trunk_x = cx + trunk_local[:, 0]
            trunk_y = cy + trunk_local[:, 1]
            trunk_relative_z = center_z + trunk_local[:, 2] * vertical_radius
            trunk_z_abs = terrain_z(
                trunk_x, trunk_y, slope_x, slope_y, ground_intercept
            ) + trunk_relative_z
            trunk_z_abs += rng.normal(0.0, canopy_noise_m * 0.4, trunk_count)

            tree_points = np.vstack(
                (
                    np.column_stack((crown_x, crown_y, crown_z)),
                    np.column_stack((trunk_x, trunk_y, trunk_z_abs)),
                )
            )
            point_chunks.append(tree_points)
            label_chunks.append(np.full(len(tree_points), tree_index, dtype=np.int64))

            truth_volume = (
                4.0 / 3.0 * np.pi * rx * ry * vertical_radius
            )
            trees.append(
                {
                    "tree_id": f"R{row:02d}-T{col:02d}",
                    "row_no": row,
                    "col_no": col,
                    "x": float(cx),
                    "y": float(cy),
                    "z": ground_at_center,
                    "height_m": height,
                    "crown_diam_m": float(2.0 * radius),
                    "crown_volume_m3": float(truth_volume),
                    "crown_radius_x_m": float(rx),
                    "crown_radius_y_m": float(ry),
                    "source": SYNTHETIC_ORIGIN,
                }
            )

    if outlier_count:
        # 低位孤立噪声远离树冠顶部；统计滤波仍可识别其中的稀疏点。
        ox = rng.uniform(x_min - 2.0, x_max + 2.0, outlier_count)
        oy = rng.uniform(y_min - 2.0, y_max + 2.0, outlier_count)
        oz = terrain_z(ox, oy, slope_x, slope_y, ground_intercept)
        oz += rng.uniform(0.15, 0.45, outlier_count)
        outliers = np.column_stack((ox, oy, oz))
        point_chunks.append(outliers)
        label_chunks.append(np.zeros(outlier_count, dtype=np.int64))

    points = np.vstack(point_chunks)
    labels = np.concatenate(label_chunks)

    # 固定种子的打乱，避免输入顺序隐含“先地面后每株”的有利结构。
    order = rng.permutation(len(points))
    points = np.ascontiguousarray(points[order])
    labels = np.ascontiguousarray(labels[order])

    parameters["point_count"] = int(len(points))
    parameters["truth_tree_count"] = len(trees)
    return SyntheticCloud(
        points=points,
        trees=trees,
        labels=labels,
        seed=int(seed),
        parameters=parameters,
    )


def generate_synthetic_point_cloud(
    *args: Any, **kwargs: Any
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """返回 ``(points, truth_trees)`` 的简捷接口。"""

    scene = generate_synthetic_orchard(*args, **kwargs)
    return scene.points.copy(), scene.trees


def make_synthetic_dataset(*args: Any, **kwargs: Any) -> SyntheticCloud:
    """``generate_synthetic_orchard`` 的兼容别名。"""

    return generate_synthetic_orchard(*args, **kwargs)
