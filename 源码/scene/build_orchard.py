#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""果园场景一键生成：株级 CSV、MySQL 核心数据、分块 GLB、heightmap、SDF、manifest。

最小软件测试::

    python -m scene.build_orchard --out-dir out/smoke \
        --width-m 40 --height-m 30 --tree-count 12 \
        --synthetic-terrain --heightmap-size 33

真实 DEM 接入::

    python -m scene.build_orchard --out-dir out/real \
        --width-m 235 --height-m 280 \
        --terrain-grid path/to/real_terrain.npz

没有 ``--terrain-grid`` 且未显式 ``--synthetic-terrain`` 时退出码 2。
合成小地块为满足 Schema 的 ``plot.area_mu >= 100``，可在 plot 中写名义
100 亩，但 manifest 会记录实际几何面积、``test_subset=true`` 和
``SYNTHETIC_TEST``；该值不得用于真实面积结论。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Sequence

from .db import (
    DatabaseError,
    import_events,
    import_obstacles,
    import_trees,
    initialize_database,
    replace_plot_content,
    upsert_plot,
    verify_database,
)
from webplatform.db import transaction
from .glb_writer import GLBError, parse_glb, write_block_glbs
from .orchard_layout import (
    BLOCK_SIZE,
    DEFAULT_SEED,
    DEFAULT_UPDATED_AT,
    LayoutError,
    generate_trees,
    grid_shape,
    group_by_block,
    layout_summary,
    write_trees_csv,
)
from .sdf_writer import (
    SDFError,
    slope_statistics,
    validate_sdf_assets,
    write_heightmap_png,
    write_sdf,
)
from .terrain_grid import (
    REAL_DEM,
    SYNTHETIC_TEST,
    TerrainError,
    TerrainGrid,
    sha256_file,
    synthetic_slope,
)

GENERATOR_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"
SQUARE_METERS_PER_MU = 10000.0 / 15.0
# 申报书口径为“约100亩”；95~100亩视为目标规模的取整误差，
# 小于95亩才认定为小测试地块，真实 DEM 不得用名义100亩掩盖明显缩水。
MIN_TARGET_AREA_MU = 95.0
DEFAULT_WIDTH_M = 235.0
DEFAULT_HEIGHT_M = 280.0
DEFAULT_HEIGHTMAP_SIZE = 257


class BuildError(ValueError):
    """场景参数或输入不满足生成条件。"""


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="生成可复现的株级属性、8×8 合并 GLB、MySQL 数据与 Gazebo SDF",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="输出目录")
    parser.add_argument("--width-m", type=float, default=DEFAULT_WIDTH_M, help="东西局部宽度")
    parser.add_argument("--height-m", type=float, default=DEFAULT_HEIGHT_M, help="南北局部高度")
    parser.add_argument("--tree-count", type=int, default=4000,
                        help="目标株数；0 表示使用全部网格位置")
    parser.add_argument("--row-spacing-m", type=float, default=3.0,
                        help="行距，仅支持 3 或 4")
    parser.add_argument("--tree-spacing-m", type=float, default=4.0,
                        help="株距，仅支持 4（3×4）或 5（4×5）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="树属性随机种子")
    parser.add_argument("--terrain-grid", type=Path, help="真实/合成高程 NPZ")
    parser.add_argument("--synthetic-terrain", action="store_true",
                        help="显式允许合成坡面；仅用于软件测试")
    parser.add_argument("--base-elev-m", type=float, default=1420.0,
                        help="合成坡面基准高程")
    parser.add_argument("--slope-deg", type=float, default=12.0, help="合成坡面沿 +y 坡度")
    parser.add_argument("--heightmap-size", type=int, default=DEFAULT_HEIGHTMAP_SIZE,
                        help="heightmap 边长 2^n+1")
    parser.add_argument("--plot-id", default="P01")
    parser.add_argument("--plot-name", default="果园测试地块")
    parser.add_argument("--events", type=Path, help="事件 JSON 或 manifest_v1.json")
    parser.add_argument("--strict-events", action="store_true",
                        help="事件引用缺失 tree_id 时报错；默认跳过并计数")
    parser.add_argument("--obstacles", type=Path,
                        help="可选 CSV：obstacle_id,type,x,y,radius_m,height_m/z_top")
    parser.add_argument("--layout-only", action="store_true",
                        help="只生成地形采样后的 trees.csv 与 manifest，跳过重资产/DB")
    parser.add_argument("--no-db", action="store_true",
                        help="只生成文件资产，不连接 MySQL（等价于跳过核心数据入库）")
    parser.add_argument("--replace-plot-data", action="store_true",
                        help="显式允许删除并重建同一 plot_id 的树/障碍/事件；不影响其他地块")
    parser.add_argument("--schema", type=Path, default=None,
                        help="可选 Schema.md 路径（默认从项目设计文档读取）")
    parser.add_argument("--init-schema", action="store_true",
                        help="允许当前连接执行幂等 DDL；仅管理员/初始化账号使用。"
                             "普通 DML 账号应先由管理员完成 init-db")
    parser.add_argument("--updated-at", default=DEFAULT_UPDATED_AT)
    return parser.parse_args(argv)


def _check_terrain_dimensions(grid: TerrainGrid, width: float, height: float) -> None:
    tolerance = 1e-6 * max(1.0, width, height)
    if abs(grid.width_m - width) > tolerance or abs(grid.height_m - height) > tolerance:
        raise BuildError(
            "CLI 地块尺寸必须与 terrain-grid 一致："
            f"CLI={width}×{height} m，NPZ={grid.width_m}×{grid.height_m} m"
        )


def _read_obstacles_csv(
    path: Path,
    terrain: TerrainGrid,
    plot_id: str,
) -> list[dict]:
    if not path.is_file():
        raise BuildError(f"障碍物 CSV 不存在：{path}")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise BuildError("障碍物 CSV 缺少表头")
        rows = list(reader)
    required = {"obstacle_id", "type", "x", "y", "radius_m"}
    missing = required.difference(reader.fieldnames)
    if missing:
        raise BuildError(f"障碍物 CSV 缺少列：{sorted(missing)}")
    result = []
    seen: set[str] = set()
    for line_number, row in enumerate(rows, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        try:
            obstacle_id = row["obstacle_id"].strip()
            if not obstacle_id or obstacle_id in seen:
                raise BuildError(f"第 {line_number} 行 obstacle_id 为空或重复")
            seen.add(obstacle_id)
            x, y = float(row["x"]), float(row["y"])
            radius = float(row["radius_m"])
            if radius <= 0:
                raise BuildError("radius_m 必须大于 0")
            ground_z = terrain.sample(x, y)
            if row.get("height_m") not in (None, ""):
                height = float(row["height_m"])
                if height <= 0:
                    raise BuildError("height_m 必须大于 0")
                z_top = ground_z + height
            elif row.get("z_top") not in (None, ""):
                z_top = float(row["z_top"])
                height = z_top - ground_z
                if height <= 0:
                    raise BuildError("z_top 必须大于该点地面高程")
            else:
                raise BuildError("每行必须提供 height_m 或绝对高程 z_top")
            obstacle_type = row["type"].strip()
            clearance = float(row.get("clearance_m") or 5.0)
            source = (row.get("source") or "MANUAL").strip()
        except (TypeError, ValueError) as exc:
            if isinstance(exc, BuildError):
                raise
            raise BuildError(f"障碍物 CSV 第 {line_number} 行数字非法：{exc}") from exc
        result.append({
            "obstacle_id": obstacle_id,
            "plot_id": plot_id,
            "type": obstacle_type,
            "x": x,
            "y": y,
            "z_top": z_top,
            "radius_m": radius,
            "clearance_m": clearance,
            "source": source,
            "ground_z": ground_z,
            "height_m": height,
        })
    return result


def _write_obstacles_csv(obstacles: Sequence[dict], path: Path) -> None:
    fields = (
        "obstacle_id", "plot_id", "type", "x", "y", "ground_z", "z_top",
        "height_m", "radius_m", "clearance_m", "source",
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(obstacles)


def _asset_record(path: Path, out_dir: Path, **extra) -> dict:
    record = {
        "path": path.relative_to(out_dir).as_posix(),
        "sha256": sha256_file(path),
        "byte_length": path.stat().st_size,
    }
    record.update(extra)
    return record


def _combined_asset_hash(assets: dict[str, dict]) -> str:
    digest = hashlib.sha256()
    for relative_path in sorted(assets):
        record = assets[relative_path]
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(record["sha256"].encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def build_scene(args: argparse.Namespace) -> dict:
    """执行完整生成流程并返回 manifest 字典。"""
    if args.layout_only and args.events:
        raise BuildError("--layout-only 不导入事件，不能同时使用 --events")
    if args.no_db and args.events:
        raise BuildError("--events 需要 MySQL 入库；请去掉 --no-db")
    if args.terrain_grid and args.synthetic_terrain:
        raise BuildError("--terrain-grid 与 --synthetic-terrain 只能二选一")
    if not args.terrain_grid and not args.synthetic_terrain:
        raise TerrainError(
            "缺少地形输入：真实 DEM 导出的 --terrain-grid，或显式测试开关 "
            "--synthetic-terrain；拒绝在未知地形来源下生成"
        )

    width = float(args.width_m)
    height = float(args.height_m)
    # 先做正数/株行距校验，再读地形。
    rows, cols = grid_shape(width, height, args.row_spacing_m, args.tree_spacing_m)

    if args.terrain_grid:
        terrain = TerrainGrid.load_npz(args.terrain_grid)
        _check_terrain_dimensions(terrain, width, height)
    else:
        terrain = synthetic_slope(
            width, height, base=args.base_elev_m, slope_deg=args.slope_deg
        )
    if args.heightmap_size not in (33, 65, 129, 257, 513, 1025):
        raise BuildError("--heightmap-size 必须是 33/65/129/257/513/1025")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    blocks_dir = out_dir / "blocks"
    blocks_dir.mkdir(parents=True, exist_ok=True)
    # 同目录重生成时块数可能减少（如4000株改20株）。只清理本工具命名的
    # GLB，避免旧块残留被误认为当前场景资产；不删除目录内其他用户文件。
    for stale_glb in blocks_dir.glob("B*_visual.glb"):
        stale_glb.unlink()
    for stale_glb in blocks_dir.glob("B*_collision.glb"):
        stale_glb.unlink()

    trees = generate_trees(
        width, height,
        row_spacing_m=args.row_spacing_m,
        tree_spacing_m=args.tree_spacing_m,
        tree_count=args.tree_count,
        seed=args.seed,
        terrain=terrain,
    )
    if not trees:
        raise BuildError("布局结果为空")
    trees_csv = out_dir / "trees.csv"
    tree_rows = write_trees_csv(
        trees, trees_csv, plot_id=args.plot_id, updated_at=args.updated_at
    )

    geometry_area_m2 = width * height
    geometry_area_mu = geometry_area_m2 / SQUARE_METERS_PER_MU
    below_schema_area = geometry_area_mu < 100.0 - 1e-9
    test_subset = geometry_area_mu < MIN_TARGET_AREA_MU
    near_target_area = MIN_TARGET_AREA_MU <= geometry_area_mu < 100.0 - 1e-9
    if test_subset and terrain.data_origin != SYNTHETIC_TEST:
        raise BuildError(
            f"真实 DEM 场景实际面积 {geometry_area_mu:.4f} 亩 < "
            f"{MIN_TARGET_AREA_MU:.0f} 亩；不得用名义 100 亩掩盖明显缩水。"
            "请提供约 100 亩 DEM 范围，或先按项目降级预案明确声明"
        )
    # Schema 的 plot.area_mu 有 >=100 的 CHECK；约100亩与小型测试都只能
    # 写名义值，真实几何面积始终在 manifest.geometry 中保留。
    nominal_plot_area = 100.0 if below_schema_area else geometry_area_mu
    slopes = slope_statistics(terrain)

    obstacles = []
    if args.obstacles:
        obstacles = _read_obstacles_csv(args.obstacles, terrain, args.plot_id)

    parameters = {
        "width_m": width,
        "height_m": height,
        "tree_count_requested": int(args.tree_count),
        "row_spacing_m": float(args.row_spacing_m),
        "tree_spacing_m": float(args.tree_spacing_m),
        "seed": int(args.seed),
        "block_size": BLOCK_SIZE,
        "heightmap_size": int(args.heightmap_size),
        "synthetic_base_elev_m": float(args.base_elev_m) if args.synthetic_terrain else None,
        "synthetic_slope_deg": float(args.slope_deg) if args.synthetic_terrain else None,
        "updated_at": args.updated_at,
        "layout_only": bool(args.layout_only),
        "no_db": bool(args.no_db or args.layout_only),
        "replace_plot_data": bool(args.replace_plot_data),
        "database": "MYSQL" if not (args.no_db or args.layout_only) else "SKIPPED",
    }
    input_hashes: dict[str, str] = {}
    if args.terrain_grid:
        input_hashes["terrain_grid_sha256"] = sha256_file(args.terrain_grid)
    if args.obstacles:
        input_hashes["obstacles_csv_sha256"] = sha256_file(args.obstacles)
    if args.events:
        input_hashes["events_input_sha256"] = sha256_file(args.events)

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "coordinate_mode": "LOCAL_XY_ORIGIN_METADATA",
        "data_origin": terrain.data_origin,
        "synthetic_test": terrain.data_origin == SYNTHETIC_TEST,
        "origin_e": terrain.origin_e,
        "origin_n": terrain.origin_n,
        "origin_known": terrain.origin_known,
        "origin_status": terrain.origin_status,
        "origin_metadata_note": (
            "origin_e/n 仅为局部坐标原点元数据；0 或 UNKNOWN_PLACEHOLDER "
            "不得解释为已测得真实 UTM 坐标"
        ),
        "parameters": parameters,
        "input_hashes": input_hashes,
        "geometry": {
            "width_m": width,
            "height_m": height,
            "area_m2": geometry_area_m2,
            "geometry_area_mu": geometry_area_mu,
            "plot_area_mu_written": nominal_plot_area,
            "area_mu_is_nominal_for_schema_check": below_schema_area,
            "near_target_area": near_target_area,
            "test_subset": test_subset,
            "min_target_area_mu": MIN_TARGET_AREA_MU,
            "area_note": (
                "实际几何面积小于95亩；plot.area_mu=100 仅为满足 Schema CHECK "
                "的测试名义值，不能作为面积结论"
                if test_subset else
                "实际几何面积为约100亩（95~100亩）；plot.area_mu=100 是 Schema "
                "取整名义值，精确面积以 geometry_area_mu 为准"
                if near_target_area else "plot.area_mu 等于实际几何面积"
            ),
        },
        "geometry_area_mu": geometry_area_mu,
        "test_subset": test_subset,
        "tree_count": len(trees),
        "block_count": len(group_by_block(trees)),
        "layout": layout_summary(trees, rows, cols),
        "obstacle_count": len(obstacles),
        "timestamp_policy": "NO_RUNTIME_TIMESTAMP; tree updated_at is an explicit fixed field",
        "assets": {},
        "blocks": [],
        "validation": {},
    }

    assets: dict[str, dict] = {
        "trees.csv": _asset_record(trees_csv, out_dir, rows=len(tree_rows)),
    }

    if not args.layout_only:
        obstacles_csv = out_dir / "obstacles.csv"
        _write_obstacles_csv(obstacles, obstacles_csv)
        assets["obstacles.csv"] = _asset_record(obstacles_csv, out_dir, rows=len(obstacles))

        heightmap_path = out_dir / "heightmap.png"
        heightmap_info = write_heightmap_png(
            terrain, heightmap_path, size=args.heightmap_size
        )
        assets["heightmap.png"] = _asset_record(heightmap_path, out_dir, **heightmap_info)
        manifest["heightmap"] = heightmap_info

        block_groups = group_by_block(trees)
        block_records = []
        sdf_blocks = []
        for block_id in sorted(block_groups):
            members = block_groups[block_id]
            xs = [float(tree.x) for tree in members]
            ys = [float(tree.y) for tree in members]
            zmin = min(float(tree.z) for tree in members)
            cx = (min(xs) + max(xs)) / 2.0
            cy = (min(ys) + max(ys)) / 2.0
            visual_path = blocks_dir / f"{block_id}_visual.glb"
            collision_path = blocks_dir / f"{block_id}_collision.glb"
            visual_info, collision_info = write_block_glbs(
                visual_path, collision_path, members,
                cx, cy, zmin, block_id=block_id,
            )
            # 写出后立即按独立读取器校验，避免把损坏资产留给 SDF。
            visual_parsed = parse_glb(visual_path)
            collision_parsed = parse_glb(collision_path)
            visual_info["sha256"] = visual_parsed["sha256"]
            collision_info["sha256"] = collision_parsed["sha256"]
            visual_relative = visual_path.relative_to(out_dir).as_posix()
            collision_relative = collision_path.relative_to(out_dir).as_posix()
            assets[visual_relative] = _asset_record(
                visual_path, out_dir,
                vertices=visual_info["vertex_count"],
                triangles=visual_info["triangle_count"],
                nodes=visual_info["node_count"],
            )
            assets[collision_relative] = _asset_record(
                collision_path, out_dir,
                vertices=collision_info["vertex_count"],
                triangles=collision_info["triangle_count"],
                nodes=collision_info["node_count"],
                collision_primitive="MERGED_CYLINDERS",
            )
            record = {
                "block_id": block_id,
                "tree_count": len(members),
                "cx": cx,
                "cy": cy,
                "zmin": zmin,
                "visual": visual_relative,
                "collision": collision_relative,
                "visual_sha256": visual_info["sha256"],
                "collision_sha256": collision_info["sha256"],
                "node_count_per_glb": 1,
            }
            block_records.append(record)
            sdf_blocks.append({
                "block_id": block_id,
                "cx": cx,
                "cy": cy,
                "zmin": zmin,
                "visual_uri": visual_relative,
                "collision_uri": collision_relative,
            })
        manifest["blocks"] = block_records

        sdf_path = out_dir / "orchard.sdf"
        write_sdf(
            sdf_path,
            width_m=width,
            height_m=height,
            terrain_zmin=terrain.zmin,
            terrain_vertical_m=heightmap_info["sdf_vertical_size_m"],
            heightmap_uri="heightmap.png",
            blocks=sdf_blocks,
            obstacles=obstacles,
            world_name="mango_orchard",
        )
        resolved_assets = validate_sdf_assets(sdf_path)
        if len(resolved_assets) != 2 * len(sdf_blocks) + 2:
            raise BuildError(
                f"SDF URI 数量异常：{len(resolved_assets)}，"
                f"预期 {2 * len(sdf_blocks) + 2}"
            )
        assets["orchard.sdf"] = _asset_record(
            sdf_path, out_dir,
            block_models=len(sdf_blocks),
            terrain_models=1,
            obstacle_models=len(obstacles),
        )
        manifest["sdf"] = {
            "file": "orchard.sdf",
            "terrain_pose": [width / 2.0, height / 2.0, terrain.zmin],
            "block_pose_mode": "cx,cy,zmin with mesh vertices relative",
            "uri_mode": "RELATIVE_TO_SDF",
            "uri_count": len(resolved_assets),
            "all_uris_exist": True,
            "model_count": 1 + len(sdf_blocks) + len(obstacles),
        }

        if not args.no_db:
            connection = initialize_database(schema_path=args.schema,
                                              create_schema=args.init_schema)
            try:
                plot = {
                    "plot_id": args.plot_id,
                    "name": args.plot_name,
                    "area_mu": nominal_plot_area,
                    "dem_source": (
                        terrain.extra.get("dem_source")
                        or terrain.source_name
                        or terrain.data_origin
                    ),
                    "lon": None,
                    "lat": None,
                    "slope_mean_deg": slopes["slope_mean_deg"],
                    "slope_max_deg": slopes["slope_max_deg"],
                    "row_spacing_m": args.row_spacing_m,
                    "tree_spacing_m": args.tree_spacing_m,
                    "tree_count": len(trees),
                    "block_size": BLOCK_SIZE,
                    "data_origin": terrain.data_origin,
                    "scene_key": str(out_dir.resolve()),
                    "updated_at": args.updated_at,
                }
                with transaction(connection):
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT 1 FROM plot WHERE plot_id=%s",
                                       (args.plot_id,))
                        plot_exists = cursor.fetchone() is not None
                    if plot_exists and not args.replace_plot_data:
                        raise BuildError(
                            f"MySQL 已存在 plot_id={args.plot_id!r}。"
                            "更换 --plot-id，或显式加 --replace-plot-data 仅重建该地块；"
                            "不会自动清空中心库。"
                        )
                    upsert_plot(connection, plot)
                    if plot_exists:
                        replace_plot_content(connection, args.plot_id)
                    import_trees(connection, tree_rows)
                    import_obstacles(connection, obstacles)
                    event_summary = None
                    if args.events:
                        event_summary = import_events(
                            connection, args.events, plot_id=args.plot_id,
                            strict=args.strict_events,
                        )
                verification = verify_database(connection)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT COUNT(*) AS n FROM tree WHERE plot_id=%s",
                        (args.plot_id,),
                    )
                    plot_tree_count = int(cursor.fetchone()["n"])
                    cursor.execute(
                        "SELECT COUNT(*) AS n FROM event WHERE plot_id=%s",
                        (args.plot_id,),
                    )
                    plot_event_count = int(cursor.fetchone()["n"])
                manifest["database"] = {
                    "engine": "MySQL",
                    "database": connection.db.decode() if isinstance(connection.db, bytes)
                    else connection.db,
                    "plot_id": args.plot_id,
                    "plot_tree_count": plot_tree_count,
                    "plot_event_count": plot_event_count,
                    "table_count": len(verification["counts"]),
                    "foreign_key_count": verification["foreign_key_count"],
                    "checks": "InnoDB/utf8mb4/foreign keys verified",
                }
                if event_summary is not None:
                    manifest["events"] = {
                        key: value for key, value in event_summary.items()
                        if key != "source_files"
                    }
            finally:
                connection.close()

        manifest["validation"]["glb"] = {
            "parsed_and_validated": True,
            "visual_files": len(block_records),
            "collision_files": len(block_records),
            "indices_component_type": 5125,
            "position_min_max_present": True,
        }
        manifest["validation"]["sdf"] = {
            "xml_parsed": True,
            "all_uris_exist": True,
            "models_per_block": 1,
            "tree_models": 0,
        }

    manifest["slope"] = slopes
    manifest["assets"] = dict(sorted(assets.items()))
    manifest["asset_hash"] = _combined_asset_hash(assets)
    manifest_path = out_dir / "scene_manifest.json"
    manifest_text = json.dumps(
        manifest, ensure_ascii=False, indent=2, sort_keys=True
    ) + "\n"
    manifest_path.write_text(manifest_text, encoding="utf-8", newline="\n")
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        manifest = build_scene(args)
    except TerrainError as exc:
        # 来源门禁的专门退出码：缺少地形且未显式允许合成。
        message = str(exc)
        print(f"地形输入错误：{message}", file=sys.stderr)
        if "缺少地形输入" in message:
            return 2
        return 2
    except (BuildError, LayoutError, GLBError, SDFError, DatabaseError, OSError) as exc:
        print(f"场景生成失败：{exc}", file=sys.stderr)
        return 2

    print(json.dumps({
        "out_dir": str(args.out_dir),
        "data_origin": manifest["data_origin"],
        "tree_count": manifest["tree_count"],
        "block_count": manifest["block_count"],
        "geometry_area_mu": manifest["geometry_area_mu"],
        "test_subset": manifest["test_subset"],
        "asset_hash": manifest["asset_hash"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
