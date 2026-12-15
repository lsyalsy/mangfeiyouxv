#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DEM → Gazebo Harmonic 地形管线（阶段一交付物）

输入公开 DEM（GeoTIFF）与 UTM 47N 地块范围，输出：
    heightmap.png   16 位灰度高度图（尺寸 2^n+1）
    <name>.sdf      Gazebo world（heightmap 碰撞 + 视觉）
    <name>_meta.json 元数据（范围、高程、坡度、校验和、朝向开关）

依赖（Ubuntu 24.04）：
    sudo apt install gdal-bin python3-gdal
    python3 -m pip install numpy pillow

用法：
    python3 build_terrain.py --dem ALOS_PALSAR.tif \
        --bounds 469800,2929800,470200,2930200 --out-dir out/terrain

说明：
- 公开 DEM 在 100 亩内仅约 9×9 格点，阶坎/树盘留待阶段二参数化叠加；
- `--flip-y` 默认开启（DEM 行 0 在北，Gazebo 高度图行序常需翻转）；
  若加载后南北颠倒，改用 --no-flip-y 重新生成即可；
- 高度图在 world 中的局部范围为 x∈[0,W]、y∈[0,H]，高程 z∈[zmin,zmax]。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

try:
    from osgeo import gdal
except (ImportError, OSError):
    gdal = None

try:
    import rasterio
    from rasterio.warp import Resampling, reproject
except (ImportError, OSError):
    rasterio = None
    Resampling = None
    reproject = None

import numpy as np
from PIL import Image

GENERATOR_VERSION = "1.0.0"
ALLOWED_SIZES = [33, 65, 129, 257, 513, 1025]


def parse_bounds(text: str) -> tuple:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--bounds 需要 minx,miny,maxx,maxy 四个数")
    try:
        minx, miny, maxx, maxy = (float(p) for p in parts)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"--bounds 含非数字：{exc}")
    if not (minx < maxx and miny < maxy):
        raise argparse.ArgumentTypeError("--bounds 需满足 minx<maxx 且 miny<maxy")
    return minx, miny, maxx, maxy


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def terrain_backend() -> str:
    """GDAL 优先；无 GDAL 时允许 rasterio + pyproj 完成同等操作。"""
    if gdal is not None:
        return "gdal"
    if rasterio is not None and reproject is not None:
        return "rasterio"
    raise RuntimeError(
        "未找到 GDAL 或 rasterio。Ubuntu 可执行："
        "sudo apt install gdal-bin python3-gdal；"
        "Windows 可执行 python -m pip install -r dem/requirements.txt。"
    )


def inspect_source(dem_path: Path, backend: str) -> dict:
    """检查源 CRS，并记录可追溯的实际栅格元数据。"""
    if backend == "gdal":
        source = gdal.Open(str(dem_path))
        if source is None:
            raise RuntimeError(f"无法打开 DEM：{dem_path}")
        source_crs = source.GetSpatialRef()
        if source_crs is None:
            raise RuntimeError("DEM 缺少坐标系信息，无法转换到 UTM 47N")
        name = str(source_crs.GetName() or source_crs)
        info = {"crs": name, "crs_name": name}
        try:
            width, height = int(source.RasterXSize), int(source.RasterYSize)
            info.update(width=width, height=height)
            transform = source.GetGeoTransform()
            if transform:
                info["geotransform"] = [float(v) for v in transform]
                corners = [(0, 0), (width, 0), (0, height), (width, height)]
                xs = [transform[0] + x * transform[1] + y * transform[2]
                      for x, y in corners]
                ys = [transform[3] + x * transform[4] + y * transform[5]
                      for x, y in corners]
                info["bounds"] = [min(xs), min(ys), max(xs), max(ys)]
                info["resolution"] = [abs(transform[1]), abs(transform[5])]
            band = source.GetRasterBand(1)
            info["nodata"] = band.GetNoDataValue()
        except (AttributeError, RuntimeError, TypeError):
            # 旧 fake-GDAL 测试只实现 CRS；真实 GDAL 通常可提供上述字段。
            pass
        source = None
        return info

    try:
        with rasterio.open(dem_path) as source:
            if source.crs is None:
                raise RuntimeError("DEM 缺少坐标系信息，无法转换到 UTM 47N")
            return {
                "crs": source.crs.to_wkt(),
                "crs_name": str(source.crs),
                "driver": source.driver,
                "width": source.width,
                "height": source.height,
                "count": source.count,
                "dtype": source.dtypes[0] if source.dtypes else None,
                "bounds": [float(v) for v in source.bounds],
                "transform": [float(v) for v in tuple(source.transform)[:6]],
                "resolution": [float(v) for v in source.res],
                "nodata": source.nodata,
            }
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"无法打开 DEM 或读取坐标系：{dem_path}：{exc}") from exc


def inspect_source_crs(dem_path: Path, backend: str) -> str:
    """兼容旧调用：只返回源 CRS 文本。"""
    return inspect_source(dem_path, backend)["crs"]


def warp_to_grid(dem_path: Path, bounds: tuple, size: int, tmp_dir: Path,
                 backend: str | None = None) -> Path:
    """裁到 AOI 并重采样为 size×size，统一到 EPSG:32647。"""
    backend = backend or terrain_backend()
    out_tif = tmp_dir / "aoi_resampled.tif"
    minx, miny, maxx, maxy = bounds

    if backend == "gdal":
        options = gdal.WarpOptions(
            format="GTiff",
            outputBounds=bounds,
            dstSRS="EPSG:32647",
            width=size,
            height=size,
            resampleAlg="bilinear",
            multithread=True,
        )
        dataset = gdal.Warp(str(out_tif), str(dem_path), options=options)
        if dataset is None:
            raise RuntimeError("gdal.Warp 失败：请检查 DEM 路径、坐标系与范围")
        dataset = None
        return out_tif

    if backend != "rasterio":
        raise RuntimeError(f"未知 DEM 后端：{backend}")

    from rasterio.transform import from_bounds
    from rasterio.warp import calculate_default_transform

    dst_crs = "EPSG:32647"
    dst_transform = from_bounds(minx, miny, maxx, maxy, size, size)
    try:
        with rasterio.open(dem_path) as source:
            if source.crs is None:
                raise RuntimeError("DEM 缺少坐标系信息，无法转换到 UTM 47N")
            # 让 rasterio/pyproj 先验证源 CRS 与目标变换可计算。
            calculate_default_transform(
                source.crs, dst_crs, source.width, source.height, *source.bounds)
            profile = {
                "driver": "GTiff",
                "crs": dst_crs,
                "transform": dst_transform,
                "width": size,
                "height": size,
                "count": 1,
                "dtype": "float32",
                "nodata": np.nan,
            }
            with rasterio.open(out_tif, "w", **profile) as destination:
                destination.write(np.full((size, size), np.nan, dtype=np.float32), 1)
                reproject(
                    source=rasterio.band(source, 1),
                    destination=rasterio.band(destination, 1),
                    src_transform=source.transform,
                    src_crs=source.crs,
                    src_nodata=source.nodata,
                    dst_transform=dst_transform,
                    dst_crs=dst_crs,
                    dst_nodata=np.nan,
                    resampling=Resampling.bilinear,
                )
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"rasterio 重投影失败：请检查 DEM、CRS 与范围：{exc}") from exc
    return out_tif


def read_elevation(tif_path: Path, backend: str | None = None) -> tuple:
    """返回填充后的高程及原始空洞统计；空洞填充不代表实测高程。"""
    backend = backend or terrain_backend()
    if backend == "gdal":
        dataset = gdal.Open(str(tif_path))
        if dataset is None:
            raise RuntimeError(f"无法打开 {tif_path}")
        band = dataset.GetRasterBand(1)
        array = band.ReadAsArray().astype(np.float64)
        nodata = band.GetNoDataValue()
        dataset = None
    elif backend == "rasterio":
        try:
            with rasterio.open(tif_path) as dataset:
                if dataset.count < 1:
                    raise RuntimeError(f"DEM 没有波段：{tif_path}")
                array = dataset.read(1).astype(np.float64)
                nodata = dataset.nodata
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"无法读取 {tif_path}：{exc}") from exc
    else:
        raise RuntimeError(f"未知 DEM 后端：{backend}")

    if array is None or array.size == 0:
        raise RuntimeError("DEM 读取结果为空")

    nonfinite_mask = ~np.isfinite(array)
    nonfinite_cells = int(nonfinite_mask.sum())
    sentinel_mask = np.zeros(array.shape, dtype=bool)
    if nodata is not None and np.isfinite(nodata):
        sentinel_mask = array == nodata
    invalid_mask = nonfinite_mask | sentinel_mask
    nodata_cells = int(invalid_mask.sum())
    total_cells = int(array.size)

    if nodata_cells == total_cells:
        raise RuntimeError("DEM 全部为空洞（NoData），请检查数据源")
    if nodata_cells:
        array[invalid_mask] = np.nan
        fill_value = float(np.nanmedian(array))
        array[invalid_mask] = fill_value
    stats = {
        "nodata_cells_filled": nodata_cells,
        "nodata_cells_total": nodata_cells,
        "nodata_cells_detected": nodata_cells,
        "nodata_sentinel_cells": int(sentinel_mask.sum()),
        "nonfinite_cells": nonfinite_cells,
        "grid_cells_total": total_cells,
        "valid_cells": total_cells - nodata_cells,
        "nodata_fill_method": "median",
        "nodata_fill_applied": bool(nodata_cells),
        "nodata_fill_value_m": fill_value if nodata_cells else None,
        "filled_areas_are_measured": False,
    }
    return array, stats


def load_elevation(tif_path: Path) -> np.ndarray:
    """兼容旧调用：只返回填充后的数组；管线元数据请使用 read_elevation。"""
    backend = terrain_backend()
    array, _ = read_elevation(tif_path, backend)
    return array


def load_source_manifest(path: Path | None, dem_path: Path) -> dict:
    """读取可选下载清单；缺省/缺字段时不推断样地已确认。"""
    if path is None:
        return {
            "manifest_path": None,
            "data_origin": "UNSPECIFIED_PUBLIC_OR_USER_DEM",
            "source_status": "UNSPECIFIED_PUBLIC_OR_USER_DEM",
            "site_status": "UNCONFIRMED",
            "bounds_known": False,
            "provided_bounds_known": False,
        }

    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取 --source-manifest：{path}：{exc}") from exc
    if not isinstance(manifest, dict):
        raise RuntimeError("--source-manifest 顶层必须是 JSON object")

    site = manifest.get("site_status")
    if isinstance(site, dict):
        site_status = site.get("status")
    else:
        site_status = site
    data_origin = manifest.get("data_origin")
    source = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    download = manifest.get("download") if isinstance(manifest.get("download"), dict) else {}
    product = manifest.get("product") if isinstance(manifest.get("product"), dict) else {}
    source_status = manifest.get("source_status") or data_origin or "DEM_BOUNDS_UNCONFIRMED"

    download = dict(download)
    if not download.get("sha256"):
        fallback_sha256 = manifest.get("sha256") or source.get("sha256")
        if fallback_sha256:
            download["sha256"] = fallback_sha256
    source_url = source.get("url") or manifest.get("source_url") or manifest.get("url")
    if source_url and not source.get("url"):
        source = {**source, "url": source_url}
    manifest_bounds_known = manifest.get("bounds_known")
    if manifest_bounds_known is not None and not isinstance(manifest_bounds_known, bool):
        raise RuntimeError("source manifest 的 bounds_known 必须是布尔值")

    expected_name = download.get("local_file") or product.get("tile")
    if expected_name and dem_path.name != expected_name:
        print(f"警告：DEM 文件名 {dem_path.name} 与清单记录 {expected_name} 不一致；"
              "请人工核对来源，不自动继承已验证状态。")

    return {
        **manifest,
        "manifest_path": str(path.resolve()),
        "manifest_schema_version": manifest.get("schema_version"),
        "data_origin": data_origin or source_status,
        "source_status": str(source_status),
        "site_status": str(site_status or "SITE_UNCONFIRMED"),
        "bounds_known": bool(manifest_bounds_known) if manifest_bounds_known is not None else False,
        "provided_bounds_known": manifest_bounds_known is True,
        "product": product,
        "source": source,
        "download": download,
        "candidate_center": manifest.get("candidate_center"),
        "attribution": source.get("attribution"),
        "raw": manifest,
    }


def source_provenance(args, source_crs: str, dem_sha256: str,
                      nodata_stats: dict, backend: str, manifest: dict) -> dict:
    """统一生成 meta/NPZ 来源与范围状态，防止把候选范围写成已确认。"""
    bounds_known = bool(args.bounds_known)
    # site_status 描述本次范围确认层级；完整样地/权属/现场仍由
    # site_confirmation_status 单独表示，不能由 --bounds-known 自动升级。
    if bounds_known:
        site_status = "SITE_BOUNDS_USER_CONFIRMED"
        site_confirmation_status = "BOUNDS_ONLY_USER_CONFIRMED"
    else:
        site_status = "SITE_UNCONFIRMED"
        site_confirmation_status = "UNCONFIRMED"
    expected_sha256 = manifest.get("download", {}).get("sha256")
    sha256_mismatch = bool(
        expected_sha256 and dem_sha256.lower() != str(expected_sha256).lower())
    if expected_sha256 and not sha256_mismatch:
        sha256_status = "MATCHED_DOWNLOAD_MANIFEST"
    elif sha256_mismatch:
        sha256_status = "MISMATCH"
    elif args.source_manifest is None:
        sha256_status = "UNVERIFIED_NO_SOURCE_MANIFEST"
    else:
        sha256_status = "NO_SHA256_IN_SOURCE_MANIFEST"

    if manifest["data_origin"] == "PUBLIC_DEM_SITE_UNCONFIRMED":
        # source_status 只描述来源，不随 CLI 的范围确认旗标变化。
        source_status = "PUBLIC_DEM_SITE_UNCONFIRMED"
    elif args.source_manifest is None:
        source_status = "UNSPECIFIED_PUBLIC_OR_USER_DEM"
    else:
        source_status = manifest["source_status"] or "DEM_BOUNDS_UNCONFIRMED"

    warnings = []
    if sha256_mismatch:
        warnings.append(
            "SOURCE_SHA256_MISMATCH: 实际输入哈希与清单不一致；本次产物只能视为"
            "由未核实文件生成，不得继承清单的下载完整性结论。"
        )
    if not bounds_known:
        warnings.append("BOUNDS_UNCONFIRMED: 当前 bounds 仅用于候选区域与管线验证，"
                        "不是已核实的真实样地边界、面积或原点。")
    if not args.bounds_known:
        warnings.append("SITE_UNCONFIRMED: 未提供真实样地确认；公开/用户 DEM 不代表合作果园已确认。")
    else:
        warnings.append("SITE_NOT_FULLY_CONFIRMED: --bounds-known 仅表示用户明确确认本次"
                        "处理范围，不代表样地权属、现场、原点或行向均已核实。")
    if args.source_manifest is None:
        warnings.append("SOURCE_UNSPECIFIED: 未提供 --source-manifest，数据来源、URL、"
                        "许可与输入哈希未获清单佐证。")
    filled = nodata_stats["nodata_cells_filled"]
    if filled:
        warnings.append(
            f"NODATA_FILLED: {filled}/{nodata_stats['grid_cells_total']} 个重投影格点"
            "原始为 NoData/非有限值，已用有效高程中位数填充；填充值不是实测高程。"
        )

    return {
        "source_dem": str(args.dem.resolve()),
        "source_dem_sha256": dem_sha256,
        "source_download_sha256": expected_sha256,
        "source_url": manifest.get("source", {}).get("url") if manifest.get("source") else None,
        "source_crs": source_crs,
        "target_crs": "EPSG:32647",
        "backend": backend,
        "source_manifest": manifest,
        "source_status": source_status,
        "site_status": site_status,
        "site_confirmation_status": site_confirmation_status,
        "bounds_known": bounds_known,
        "bounds_confirmation": "CLI_USER_CONFIRMED" if bounds_known else "UNCONFIRMED_CANDIDATE",
        "input_sha256_status": sha256_status,
        "nodata": nodata_stats,
        "warnings": warnings,
    }


def apply_terrace(array: np.ndarray, step_m: float) -> np.ndarray:
    """把连续高程量化为台地阶坎（阶段二可用更精细的阶坎+树盘模型替换）。"""
    base = float(array.min())
    terrace = np.floor((array - base) / step_m) * step_m + base + step_m / 2.0
    return np.clip(terrace, base, None)


def slope_stats(array: np.ndarray, size_x_m: float, size_y_m: float) -> tuple:
    dx = size_x_m / max(1, array.shape[1] - 1)
    dy = size_y_m / max(1, array.shape[0] - 1)
    dz_dy, dz_dx = np.gradient(array, dy, dx)
    slope_rad = np.arctan(np.hypot(dz_dx, dz_dy))
    slope_deg = np.degrees(slope_rad)
    return float(slope_deg.mean()), float(slope_deg.max())


def write_world(path: Path, name: str, world_name: str, size_m: tuple,
                model_pose: tuple, heightmap_uri: str) -> None:
    width, height, vertical = size_m
    px, py, pz = model_pose
    heightmap_xml = f"""            <heightmap>
              <uri>{heightmap_uri}</uri>
              <size>{width:.2f} {height:.2f} {vertical:.3f}</size>
              <pos>0 0 0</pos>
              <sampling>2</sampling>
            </heightmap>"""
    world = f"""<?xml version="1.0" ?>
<sdf version="1.9">
  <world name="{world_name}">
    <physics name="1ms" type="ignored">
      <max_step_size>0.001</max_step_size>
      <real_time_factor>1.0</real_time_factor>
    </physics>
    <gravity>0 0 -9.8</gravity>
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <scene>
      <ambient>0.60 0.60 0.60 1</ambient>
      <background>0.70 0.80 0.90 1</background>
      <shadows>true</shadows>
    </scene>
    <light type="directional" name="sun">
      <cast_shadows>true</cast_shadows>
      <pose>0 0 100 0 0 0</pose>
      <diffuse>0.90 0.90 0.85 1</diffuse>
      <specular>0.20 0.20 0.20 1</specular>
      <direction>-0.40 0.20 -1</direction>
    </light>
    <model name="{name}">
      <static>true</static>
      <pose>{px:.2f} {py:.2f} {pz:.3f} 0 0 0</pose>
      <link name="terrain_link">
        <collision name="terrain_collision">
          <geometry>
{heightmap_xml}
          </geometry>
        </collision>
        <visual name="terrain_visual">
          <geometry>
{heightmap_xml}
          </geometry>
          <material>
            <ambient>0.42 0.48 0.32 1</ambient>
            <diffuse>0.52 0.58 0.38 1</diffuse>
            <specular>0.08 0.08 0.08 1</specular>
          </material>
        </visual>
      </link>
    </model>
  </world>
</sdf>
"""
    path.write_text(world, encoding="utf-8", newline="\n")


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="把 GeoTIFF DEM 转成 Gazebo Harmonic 可加载的 heightmap world",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--dem", type=Path, required=True, help="输入 DEM（GeoTIFF）")
    parser.add_argument("--source-manifest", type=Path, default=None,
                        help="可选 download_manifest.json；用于记录 URL、下载 sha256 与来源状态")
    parser.add_argument("--bounds", type=parse_bounds, required=True,
                        help="UTM 47N 范围 minx,miny,maxx,maxy（m）")
    parser.add_argument("--bounds-known", action="store_true",
                        help="明确确认 --bounds 是真实样地范围；默认仅视为待核实占位值")
    parser.add_argument("--out-dir", type=Path, default=Path("out/terrain"), help="输出目录")
    parser.add_argument("--name", default="mango_terrain", help="模型名")
    parser.add_argument("--world-name", default="mango_orchard", help="world 名")
    parser.add_argument("--heightmap-size", type=int, default=257,
                        help="高度图边长，必须为 2^n+1")
    parser.add_argument("--terrace-step", type=float, default=0.0,
                        help="台地阶坎高度（m），0 表示不叠加")
    parser.add_argument("--flip-y", dest="flip_y", action="store_true", default=True,
                        help="翻转高度图行序（默认开启）")
    parser.add_argument("--no-flip-y", dest="flip_y", action="store_false",
                        help="不翻转高度图行序")
    parser.add_argument("--relative-uri", action="store_true",
                        help="world 内用相对 URI（需设置 GZ_SIM_RESOURCE_PATH）")
    args = parser.parse_args(argv)

    if args.heightmap_size not in ALLOWED_SIZES:
        parser.error(f"--heightmap-size 必须是 {ALLOWED_SIZES} 之一")
    if not args.dem.is_file():
        parser.error(f"DEM 不存在：{args.dem}")
    if args.terrace_step < 0:
        parser.error("--terrace-step 不能为负")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    try:
        backend = terrain_backend()
        dem_sha256 = sha256_of(args.dem)
        manifest = load_source_manifest(args.source_manifest, args.dem)
        expected_sha256 = manifest.get("download", {}).get("sha256")
        if expected_sha256 and not isinstance(expected_sha256, str):
            raise RuntimeError("source manifest 的 download.sha256 必须是字符串")

        source_crs = inspect_source_crs(args.dem, backend)
        print(f"源 DEM：{args.dem}  坐标系：{source_crs}  后端：{backend}")

        with tempfile.TemporaryDirectory(prefix="mango_dem_") as tmp:
            resampled = warp_to_grid(
                args.dem, args.bounds, args.heightmap_size, Path(tmp), backend)
            elevation, nodata_stats = read_elevation(resampled, backend)
        provenance = source_provenance(
            args, source_crs, dem_sha256, nodata_stats, backend, manifest)
    except RuntimeError as exc:
        print(f"DEM 处理失败：{exc}", file=sys.stderr)
        return 2

    if args.terrace_step > 0:
        elevation = apply_terrace(elevation, args.terrace_step)

    zmin, zmax = float(elevation.min()), float(elevation.max())
    if zmax - zmin < 0.5:
        print(f"高程差仅 {zmax - zmin:.2f} m，无法生成有效地形")
        return 2

    if args.flip_y:
        elevation = np.flipud(elevation)

    size = args.heightmap_size
    width_m = args.bounds[2] - args.bounds[0]
    height_m = args.bounds[3] - args.bounds[1]
    vertical_m = zmax - zmin
    slope_mean, slope_max = slope_stats(elevation, width_m, height_m)

    # 供株级布设采样：DEM 原始 row0 在北，因此统一转成 row0=南、col0=西。
    # 注意上面的 flip_y 已改变用于 PNG 的 elevation：默认 True 时它已经是
    # 南首行；False 时仍为北首行，需要在这里翻转。显示开关不改变采样约定。
    elevation_south_first = elevation if args.flip_y else np.flipud(elevation)
    grid_path = args.out_dir / "elevation_grid.npz"
    source_url = provenance["source_manifest"].get("source", {}).get("url") or ""
    np.savez_compressed(
        grid_path,
        elevation=elevation_south_first.astype(np.float32),
        width_m=np.float64(width_m),
        height_m=np.float64(height_m),
        origin_e=np.float64(args.bounds[0]),
        origin_n=np.float64(args.bounds[1]),
        origin_known=np.int64(1 if args.bounds_known else 0),
        bounds_known=np.bool_(args.bounds_known),
        site_status=provenance["site_status"],
        source_status=provenance["source_status"],
        crs="EPSG:32647",
        row0="SOUTH",
        col0="WEST",
        coordinate_mode="LOCAL_XY_ORIGIN_METADATA",
        data_origin="REAL_DEM",
        source_dem=str(args.dem.resolve()),
        source_dem_sha256=dem_sha256,
        source_url=source_url,
        source_crs=source_crs,
        source_backend=backend,
        source_manifest_json=json.dumps(
            provenance["source_manifest"], ensure_ascii=False),
        nodata_cells_filled=np.int64(nodata_stats["nodata_cells_filled"]),
        nodata_cells_total=np.int64(nodata_stats["nodata_cells_total"]),
        nodata_sentinel_cells=np.int64(nodata_stats["nodata_sentinel_cells"]),
        nonfinite_cells=np.int64(nodata_stats["nonfinite_cells"]),
        grid_cells_total=np.int64(nodata_stats["grid_cells_total"]),
        nodata_fill_method=nodata_stats["nodata_fill_method"],
        nodata_filled_areas_are_measured=np.int64(0),
        warnings_json=json.dumps(provenance["warnings"], ensure_ascii=False),
        pixel_size_x_m=np.float64(width_m / size),
        pixel_size_y_m=np.float64(height_m / size),
        node_spacing_x_m=np.float64(width_m / max(1, size - 1)),
        node_spacing_y_m=np.float64(height_m / max(1, size - 1)),
        resampling="bilinear",
        flip_y=bool(args.flip_y),
    )

    png_path = args.out_dir / "heightmap.png"
    normalized = (elevation - zmin) / vertical_m
    pixels = np.clip(np.round(normalized * 65535.0), 0, 65535).astype(np.uint16)
    Image.fromarray(pixels).save(png_path)

    world_path = args.out_dir / f"{args.name}.sdf"
    if args.relative_uri:
        uri = "file://heightmap.png"
    else:
        uri = "file://" + png_path.resolve().as_posix()
    model_pose = (width_m / 2.0, height_m / 2.0, zmin)
    write_world(world_path, args.name, args.world_name,
                (width_m, height_m, vertical_m), model_pose, uri)

    metadata = {
        "schema_version": "1.0",
        "generator_version": GENERATOR_VERSION,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "name": args.name,
        "world_name": args.world_name,
        "source_dem": provenance["source_dem"],
        "source_dem_sha256": dem_sha256,
        "source_download_sha256": provenance["source_download_sha256"],
        "source_url": provenance["source_url"],
        "source_crs": "EPSG:32647",
        "input_source_crs": source_crs,
        "target_crs": "EPSG:32647",
        "dem_backend": backend,
        "source_manifest": provenance["source_manifest"],
        "source_status": provenance["source_status"],
        "site_status": provenance["site_status"],
        "site_confirmation_status": provenance["site_confirmation_status"],
        "bounds_known": args.bounds_known,
        "bounds_confirmation": provenance["bounds_confirmation"],
        "input_sha256_status": provenance["input_sha256_status"],
        "nodata_cells_filled": nodata_stats["nodata_cells_filled"],
        "nodata_fill_method": nodata_stats["nodata_fill_method"],
        "nodata": nodata_stats,
        "warnings": provenance["warnings"],
        "bounds_utm": {
            "minx": args.bounds[0], "miny": args.bounds[1],
            "maxx": args.bounds[2], "maxy": args.bounds[3],
            "known": args.bounds_known,
            "bounds_known": args.bounds_known,
            "status": "KNOWN" if args.bounds_known else "UNKNOWN_PLACEHOLDER",
            "site_status": provenance["site_status"],
        },
        "size_m": {"x": round(width_m, 2), "y": round(height_m, 2)},
        "raster_grid": {
            "width": size,
            "height": size,
            "pixel_size_x_m": width_m / size,
            "pixel_size_y_m": height_m / size,
            "node_spacing_x_m": width_m / max(1, size - 1),
            "node_spacing_y_m": height_m / max(1, size - 1),
            "resampling": "bilinear",
            "crs": "EPSG:32647",
            "note": "warp 像元覆盖整个 bounds；株级采样器把首尾格点映射到边界，"
                    "因此采样节点间距另见 node_spacing_*。",
        },
        "heightmap": {
            "file": png_path.name,
            "size": size,
            "encoding": "uint16",
            "flip_y": args.flip_y,
            "sampling": 2,
        },
        "elevation_m": {"min": round(zmin, 2), "max": round(zmax, 2),
                        "range": round(vertical_m, 2)},
        "slope_deg": {"mean": round(slope_mean, 2), "max": round(slope_max, 2)},
        "terrace_step_m": args.terrace_step,
        "model_pose": {"x": round(model_pose[0], 2), "y": round(model_pose[1], 2),
                       "z": round(model_pose[2], 2)},
        "files": {"heightmap_png": png_path.name, "world_sdf": world_path.name,
                  "elevation_grid_npz": grid_path.name},
        "elevation_grid": {
            "file": grid_path.name,
            "row_order": "SOUTH_TO_NORTH",
            "col_order": "WEST_TO_EAST",
            "crs": "EPSG:32647",
            "data_origin": "REAL_DEM",
            "origin_known": args.bounds_known,
            "bounds_known": args.bounds_known,
            "site_status": provenance["site_status"],
            "source_status": provenance["source_status"],
            "nodata_cells_filled": nodata_stats["nodata_cells_filled"],
            "nodata_fill_method": nodata_stats["nodata_fill_method"],
            "filled_areas_are_measured": False,
        },
        "checksums": {
            "heightmap_png_sha256": sha256_of(png_path),
            "world_sdf_sha256": sha256_of(world_path),
            "elevation_grid_npz_sha256": sha256_of(grid_path),
        },
    }
    meta_path = args.out_dir / f"{args.name}_meta.json"
    meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8", newline="\n")

    print(f"高度图：{png_path}  {size}×{size} uint16")
    print(f"world ：{world_path}")
    print(f"范围  ：{width_m:.1f}×{height_m:.1f} m，高程 {zmin:.1f}~{zmax:.1f} m")
    print(f"坡度  ：均值 {slope_mean:.1f}°，最大 {slope_max:.1f}°"
          + ("（已叠加阶坎）" if args.terrace_step > 0 else ""))
    print(f"元数据：{meta_path}")
    print(f"来源  ：{provenance['source_status']} / {provenance['site_status']} / "
          f"bounds_known={str(args.bounds_known).lower()}")
    if nodata_stats["nodata_cells_filled"]:
        print(f"警告  ：{nodata_stats['nodata_cells_filled']} 个原始空洞/非有限格点"
              "已用中位数填充，不是实测高程；详见 meta warnings。")
    if not args.bounds_known:
        print("警告  ：当前范围仍是未核实候选 bounds，不得称为已确认样地。")
    print(f"\n加载：gz sim -r {world_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
