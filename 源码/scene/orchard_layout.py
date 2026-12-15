#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""规则果园布设、8×8 分块和可复现株级属性。

行号 ``row_no`` 从南向北递增，列号 ``col_no`` 从西向东递增，二者均为 1 基。
树 ID 与 ``events/gen_events.py`` 保持一致：``R{row:02d}-T{col:02d}``。
当目标株数少于网格位置数时，使用与事件生成器完全相同的等距抽稀，确保
同尺寸、同株数下事件库中的树锚点能够在属性库中找到。
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .terrain_grid import TerrainGrid

DEFAULT_UPDATED_AT = "2026-12-06T00:00:00"
DEFAULT_SEED = 20261204
BLOCK_SIZE = 8
SUPPORTED_SPACINGS = ((3.0, 4.0), (4.0, 5.0))

TREE_FIELDS = (
    "tree_id",
    "plot_id",
    "row_no",
    "col_no",
    "x",
    "y",
    "z",
    "height_m",
    "crown_diam_m",
    "crown_volume_m3",
    "canopy_density",
    "health_class",
    "block_id",
    "mesh_lod",
    "updated_at",
)


class LayoutError(ValueError):
    """果园尺寸、株行距、株数或种子非法。"""


@dataclass(frozen=True)
class Tree:
    tree_id: str
    row_no: int
    col_no: int
    x: float
    y: float
    z: float
    height_m: float
    crown_diam_m: float
    crown_volume_m3: float
    canopy_density: float
    health_class: int
    block_id: str
    mesh_lod: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def _finite_positive(value: float, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise LayoutError(f"{name} 必须是数字") from exc
    if not math.isfinite(number) or number <= 0:
        raise LayoutError(f"{name} 必须是有限正数")
    return number


def validate_spacings(row_spacing_m: float, tree_spacing_m: float) -> tuple[float, float]:
    row = _finite_positive(row_spacing_m, "row_spacing_m")
    col = _finite_positive(tree_spacing_m, "tree_spacing_m")
    if (row, col) not in SUPPORTED_SPACINGS:
        raise LayoutError(
            "仅支持 3×4 m（row=3,tree=4）或 4×5 m（row=4,tree=5）株行距；"
            f"收到 row={row}, tree={col}"
        )
    return row, col


def grid_shape(
    width_m: float, height_m: float, row_spacing_m: float = 3.0, tree_spacing_m: float = 4.0
) -> tuple[int, int]:
    """返回 ``(rows, cols)``；与 gen_events 一样至少为 1。"""
    width = _finite_positive(width_m, "width_m")
    height = _finite_positive(height_m, "height_m")
    row_spacing, tree_spacing = validate_spacings(row_spacing_m, tree_spacing_m)
    rows = max(1, int(height // row_spacing))
    cols = max(1, int(width // tree_spacing))
    return rows, cols


def select_slots(
    rows: int, cols: int, tree_count: int
) -> list[tuple[int, int]]:
    """按 gen_events.build_trees 的顺序和等距索引选择网格位置。

    ``tree_count == 0`` 表示全部位置；负数或超过可用位置数均报错。
    """
    if not isinstance(rows, int) or rows < 1 or not isinstance(cols, int) or cols < 1:
        raise LayoutError("rows/cols 必须是正整数")
    try:
        count = int(tree_count)
    except (TypeError, ValueError) as exc:
        raise LayoutError("tree_count 必须是整数") from exc
    if count != tree_count:
        raise LayoutError("tree_count 必须是整数")
    slots = [(r, c) for r in range(rows) for c in range(cols)]
    if count < 0:
        raise LayoutError("tree_count 不能为负")
    if count > len(slots):
        raise LayoutError(
            f"tree_count={count} 超过当前网格可用位置 {len(slots)}（{rows} 行×{cols} 列）"
        )
    if 0 < count < len(slots):
        step = len(slots) / count
        slots = [slots[int(i * step)] for i in range(count)]
    return slots


def build_trees(
    width_m: float,
    height_m: float,
    row_spacing_m: float,
    tree_spacing_m: float,
    tree_count: int,
    rng: random.Random | None = None,
) -> dict[tuple[int, int], tuple[str, float, float]]:
    """与 ``gen_events.build_trees`` 相同的 ID/坐标/抽稀结果。

    保留 ``rng`` 参数是为了兼容原函数调用；等距抽稀本身不消耗随机数。
    """
    del rng  # 与事件生成器一致：布局是确定性的。
    width = _finite_positive(width_m, "width_m")
    height = _finite_positive(height_m, "height_m")
    row_spacing, tree_spacing = validate_spacings(row_spacing_m, tree_spacing_m)
    rows, cols = grid_shape(width, height, row_spacing, tree_spacing)
    slots = select_slots(rows, cols, tree_count)
    trees: dict[tuple[int, int], tuple[str, float, float]] = {}
    for r, c in slots:
        tree_id = f"R{r + 1:02d}-T{c + 1:02d}"
        x = c * tree_spacing + tree_spacing / 2.0
        y = r * row_spacing + row_spacing / 2.0
        if x > width or y > height:
            raise LayoutError(
                f"树 {tree_id} 的中心 ({x}, {y}) 超出地块 ({width}, {height})；"
                "请增大地块尺寸"
            )
        trees[(r, c)] = (tree_id, x, y)
    return trees


def block_id_for(row_no: int, col_no: int) -> str:
    """1 基行列号 → 8×8 块号，如 R08/T08 → B00-00，R09/T09 → B01-01。"""
    if row_no < 1 or col_no < 1:
        raise LayoutError("row_no/col_no 必须为 1 基正整数")
    return f"B{(row_no - 1) // BLOCK_SIZE:02d}-{(col_no - 1) // BLOCK_SIZE:02d}"


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def generate_trees(
    width_m: float,
    height_m: float,
    row_spacing_m: float = 3.0,
    tree_spacing_m: float = 4.0,
    tree_count: int = 4000,
    seed: int = DEFAULT_SEED,
    terrain: TerrainGrid | None = None,
) -> list[Tree]:
    """生成带扰动属性和地面高程的树列表，按行、列升序排列。"""
    if not isinstance(seed, int):
        raise LayoutError("seed 必须是整数")
    width = _finite_positive(width_m, "width_m")
    height = _finite_positive(height_m, "height_m")
    anchors = build_trees(
        width, height, row_spacing_m, tree_spacing_m, tree_count
    )
    rng = random.Random(seed)
    trees: list[Tree] = []
    for (r, c), (tree_id, x, y) in anchors.items():
        z = float(terrain.sample(x, y)) if terrain is not None else 0.0
        height_m = round(_clamp(rng.gauss(3.5, 0.25), 3.0, 4.0), 3)
        crown = round(_clamp(rng.gauss(3.2, 0.35), 2.5, 4.0), 3)
        density = round(rng.uniform(0.55, 0.95), 4)
        health = rng.choices([0, 1, 2, 3], weights=[0.72, 0.18, 0.07, 0.03], k=1)[0]
        # 以近似椭球冠体积给出占位值；真实反演值可由点云管线覆盖。
        crown_volume = round(math.pi * (crown / 2.0) ** 2 * height_m * 0.45, 3)
        row_no, col_no = r + 1, c + 1
        trees.append(
            Tree(
                tree_id=tree_id,
                row_no=row_no,
                col_no=col_no,
                x=round(x, 6),
                y=round(y, 6),
                z=z,
                height_m=height_m,
                crown_diam_m=crown,
                crown_volume_m3=crown_volume,
                canopy_density=density,
                health_class=health,
                block_id=block_id_for(row_no, col_no),
            )
        )
    return trees


# 语义化别名，供外部管线使用。
build_layout = generate_trees
generate_layout = generate_trees


def to_tree_rows(
    trees: Iterable[Tree | dict],
    plot_id: str = "P01",
    updated_at: str = DEFAULT_UPDATED_AT,
) -> list[dict]:
    """转换成与 Schema ``tree`` 表一致的字典行。"""
    rows: list[dict] = []
    for item in trees:
        tree = item.to_dict() if isinstance(item, Tree) else dict(item)
        missing = [
            key for key in TREE_FIELDS
            if key not in tree and key not in {"plot_id", "updated_at", "mesh_lod"}
        ]
        if missing:
            raise LayoutError(f"树记录缺少字段：{missing}")
        row = {key: tree.get(key) for key in TREE_FIELDS}
        row["plot_id"] = plot_id
        row["updated_at"] = updated_at
        row.setdefault("mesh_lod", 0)
        rows.append(row)
    return rows


def write_trees_csv(
    trees: Iterable[Tree | dict],
    path: str | Path,
    plot_id: str = "P01",
    updated_at: str = DEFAULT_UPDATED_AT,
) -> list[dict]:
    """写 UTF-8（含 BOM 与否取决于调用方；此处纯 UTF-8）树表 CSV。"""
    rows = to_tree_rows(trees, plot_id=plot_id, updated_at=updated_at)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=TREE_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return rows


def read_trees_csv(path: str | Path) -> list[dict]:
    """读取树 CSV，并把数值字段转换为 Python 数值类型。"""
    numeric = {
        "row_no", "col_no", "health_class", "mesh_lod",
        "x", "y", "z", "height_m", "crown_diam_m", "crown_volume_m3",
        "canopy_density",
    }
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        for key in numeric:
            if row.get(key) in (None, ""):
                continue
            row[key] = int(row[key]) if key in {"row_no", "col_no", "health_class", "mesh_lod"} else float(row[key])
    return rows


def group_by_block(trees: Iterable[Tree | dict]) -> dict[str, list[Tree | dict]]:
    """按 ``block_id`` 分组，组内保持输入顺序。"""
    blocks: dict[str, list[Tree | dict]] = {}
    for tree in trees:
        block_id = tree.block_id if isinstance(tree, Tree) else tree["block_id"]
        blocks.setdefault(block_id, []).append(tree)
    return blocks


def layout_summary(trees: Sequence[Tree], rows: int, cols: int, slots: int | None = None) -> dict:
    """生成 manifest 所需的布局摘要，不包含时间或输出路径。"""
    if slots is None:
        slots = rows * cols
    blocks = group_by_block(trees)
    return {
        "rows": rows,
        "cols": cols,
        "slots": slots,
        "tree_count": len(trees),
        "block_count": len(blocks),
        "block_size": BLOCK_SIZE,
        "blocks": {key: len(values) for key, values in sorted(blocks.items())},
    }
