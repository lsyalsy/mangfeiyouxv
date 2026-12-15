#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DEM 管线离线测试：用假 GDAL 数据集验证自身坐标/输出契约。

不验证真实 GDAL Warp 或真实 DEM 质量；这两项仍属 Ubuntu/真实数据验收。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

# 允许直接用 Anaconda Python 执行 `python -m unittest tests.test_dem -v`，
# 与 run.py 一样加载平台对应的 .pydeps；不存在时保持既有环境行为。
from run import bootstrap_deps  # noqa: E402

bootstrap_deps()

import numpy as np  # noqa: E402

try:
    import rasterio
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_bounds
    import pyproj  # noqa: F401  # rasterio CRS 转换的实际依赖
    RASTERIO_AVAILABLE = True
except (ImportError, OSError):
    rasterio = None
    from_bounds = None
    transform_bounds = None
    RASTERIO_AVAILABLE = False


def import_build_terrain(module_name: str):
    path = SOURCE_ROOT / "dem" / "build_terrain.py"
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_with_fake_gdal(elevation: np.ndarray):
    fake_gdal = types.ModuleType("osgeo.gdal")

    class SpatialRef:
        def GetName(self):
            return "EPSG:32647"

    class Band:
        def ReadAsArray(self):
            return elevation.copy()

        def GetNoDataValue(self):
            return None

    class Dataset:
        def __init__(self, source=True):
            self.source = source

        def GetSpatialRef(self):
            return SpatialRef() if self.source else None

        def GetRasterBand(self, _index):
            return Band()

    class WarpOptions:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    def warp(dest, _source, options=None):
        Path(dest).write_bytes(b"fake-warp-output")
        return Dataset(source=False)

    def open_dataset(path):
        return Dataset(source=str(path).endswith("source.tif"))

    fake_gdal.WarpOptions = WarpOptions
    fake_gdal.Warp = warp
    fake_gdal.Open = open_dataset
    osgeo = types.ModuleType("osgeo")
    osgeo.gdal = fake_gdal
    sys.modules["osgeo"] = osgeo
    sys.modules["osgeo.gdal"] = fake_gdal

    return import_build_terrain("mango_build_terrain_fake_gdal_test")


class DemPipelineTests(unittest.TestCase):
    def test_npz_south_first_independent_of_display_flip(self):
        elevation = np.linspace(1400, 1440, 33 * 33).reshape(33, 33)
        module = load_with_fake_gdal(elevation)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            source = out / "source.tif"
            source.write_bytes(b"fake-dem")
            for flip_args in ([], ["--no-flip-y"]):
                case_out = out / ("flipped" if not flip_args else "unflipped")
                code = module.main([
                    "--dem", str(source),
                    "--bounds", "470000,2930000,470200,2930200",
                    "--out-dir", str(case_out), "--heightmap-size", "33",
                    *flip_args,
                ])
                self.assertEqual(code, 0)
                with np.load(case_out / "elevation_grid.npz") as grid:
                    actual = grid["elevation"]
                # 原始 Warp 数组 row0=北，南首行应为 vertical flip。
                np.testing.assert_allclose(actual, np.flipud(elevation), atol=1e-5)

    def test_npz_keeps_south_first_and_scene_check_passes(self):
        # row0 在 Warp 结果中代表北；高度北高南低。
        elevation = np.linspace(1400, 1440, 33 * 33).reshape(33, 33)
        module = load_with_fake_gdal(elevation)
        check_path = SOURCE_ROOT / "dem" / "check_scene.py"
        spec = importlib.util.spec_from_file_location("mango_check_scene_test", check_path)
        check_scene = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(check_scene)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            source = out / "source.tif"
            source.write_bytes(b"fake-dem")
            code = module.main([
                "--dem", str(source),
                "--bounds", "470000,2930000,470200,2930200",
                "--out-dir", str(out),
                "--heightmap-size", "33",
            ])
            self.assertEqual(code, 0)

            with np.load(out / "elevation_grid.npz") as grid:
                self.assertEqual(str(grid["data_origin"]), "REAL_DEM")
                self.assertEqual(str(grid["crs"]), "EPSG:32647")
                self.assertAlmostEqual(float(grid["origin_e"]), 470000)
                self.assertAlmostEqual(float(grid["width_m"]), 200)
                self.assertEqual(int(grid["origin_known"]), 0)
                self.assertFalse(bool(grid["bounds_known"]))
                self.assertEqual(str(grid["site_status"]), "SITE_UNCONFIRMED")
                self.assertEqual(str(grid["source_status"]),
                                 "UNSPECIFIED_PUBLIC_OR_USER_DEM")
                self.assertEqual(int(grid["nodata_cells_filled"]), 0)
                self.assertEqual(str(grid["nodata_fill_method"]), "median")
                grid_elevation = grid["elevation"]
            np.testing.assert_allclose(grid_elevation, np.flipud(elevation), atol=1e-5)

            meta = json.loads((out / "mango_terrain_meta.json").read_text("utf-8"))
            self.assertEqual(meta["elevation_grid"]["row_order"], "SOUTH_TO_NORTH")
            self.assertFalse(meta["bounds_known"])
            self.assertFalse(meta["bounds_utm"]["bounds_known"])
            self.assertEqual(meta["site_status"], "SITE_UNCONFIRMED")
            self.assertEqual(meta["source_status"], "UNSPECIFIED_PUBLIC_OR_USER_DEM")
            self.assertEqual(meta["nodata_cells_filled"], 0)
            self.assertEqual(meta["nodata_fill_method"], "median")
            self.assertTrue(any("BOUNDS_UNCONFIRMED" in w for w in meta["warnings"]))
            self.assertIn("elevation_grid_npz_sha256", meta["checksums"])

            report = out / "check.json"
            check_code = check_scene.main([
                str(out / "mango_terrain.sdf"), "--json-report", str(report)])
            self.assertEqual(check_code, 0)
            self.assertTrue(json.loads(report.read_text("utf-8"))["passed"])


class BackendSelectionTests(unittest.TestCase):
    def test_missing_gdal_and_rasterio_returns_2_without_import_exit(self):
        module = import_build_terrain("mango_build_terrain_no_backend_test")
        module.gdal = None
        module.rasterio = None
        module.reproject = None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.tif"
            source.write_bytes(b"not-a-raster")
            code = module.main([
                "--dem", str(source),
                "--bounds", "470000,2930000,470200,2930200",
                "--out-dir", str(root / "out"), "--heightmap-size", "33",
            ])
            self.assertEqual(code, 2)
            self.assertFalse((root / "out" / "elevation_grid.npz").exists())


@unittest.skipUnless(RASTERIO_AVAILABLE, "rasterio/pyproj 不可用；跳过真实栅格后备后端测试")
class RasterioBackendTests(unittest.TestCase):
    def setUp(self):
        self.module = import_build_terrain("mango_build_terrain_rasterio_test")
        # 即使测试机装有 GDAL，也强制走 rasterio 后备路径。
        self.module.gdal = None

    def test_rasterio_nodata_count_and_all_void_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nodata.tif"
            values = np.array([
                [10, 11, 12],
                [13, -9999, 15],
                [16, 17, np.nan],
            ], dtype=np.float32)
            transform = from_bounds(470000, 2930000, 470030, 2930030, 3, 3)
            with rasterio.open(path, "w", driver="GTiff", width=3, height=3,
                               count=1, dtype="float32", crs="EPSG:32647",
                               transform=transform, nodata=-9999) as dataset:
                dataset.write(values, 1)

            elevation, stats = self.module.read_elevation(path, "rasterio")
            self.assertEqual(stats["nodata_cells_filled"], 2)
            self.assertEqual(stats["nodata_cells_total"], 2)
            self.assertEqual(stats["nodata_sentinel_cells"], 1)
            self.assertEqual(stats["nonfinite_cells"], 1)
            self.assertEqual(stats["grid_cells_total"], 9)
            self.assertEqual(stats["valid_cells"], 7)
            self.assertEqual(stats["nodata_fill_method"], "median")
            self.assertFalse(stats["filled_areas_are_measured"])
            self.assertEqual(elevation[1, 1], 13.0)
            self.assertEqual(elevation[2, 2], 13.0)

            with rasterio.open(path, "w", driver="GTiff", width=2, height=2,
                               count=1, dtype="float32", crs="EPSG:32647",
                               transform=transform, nodata=-9999) as dataset:
                dataset.write(np.full((2, 2), -9999, dtype=np.float32), 1)
            with self.assertRaisesRegex(RuntimeError, "全部为空洞"):
                self.module.read_elevation(path, "rasterio")

    def test_rasterio_warp_npz_provenance_and_scene_check(self):
        bounds = (470000.0, 2930000.0, 470200.0, 2930200.0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_wgs84 = transform_bounds("EPSG:32647", "EPSG:4326", *bounds)
            west, south, east, north = source_wgs84
            pad_lon = max(0.002, (east - west) * 0.2)
            pad_lat = max(0.002, (north - south) * 0.2)
            west, east = west - pad_lon, east + pad_lon
            south, north = south - pad_lat, north + pad_lat

            width = height = 24
            source = root / "small_dem.tif"
            transform = from_bounds(west, south, east, north, width, height)
            rows = np.arange(height, dtype=np.float32)[:, None]
            values = 1500.0 - 1.5 * rows + np.zeros((1, width), dtype=np.float32)
            # AOI 位于源瓦片中南部；空洞必须落在目标范围内才会进入 warp。
            values[11, 11] = -9999.0
            values[12, 12] = np.nan
            with rasterio.open(source, "w", driver="GTiff", width=width, height=height,
                               count=1, dtype="float32", crs="EPSG:4326",
                               transform=transform, nodata=-9999.0) as dataset:
                dataset.write(values, 1)

            source_sha = self.module.sha256_of(source)
            manifest = {
                "schema_version": "public-dem-download-v1",
                "data_origin": "PUBLIC_DEM_SITE_UNCONFIRMED",
                "bounds_known": False,
                "product": {"name": "Unit Test DEM", "tile": source.name},
                "source": {
                    "url": "https://example.invalid/small_dem.tif",
                    "attribution": "offline fixture; not a real DEM",
                },
                "download": {"local_file": source.name, "sha256": source_sha},
                "site_status": {"status": "SITE_UNCONFIRMED"},
            }
            manifest_path = root / "download_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            out = root / "out"

            code = self.module.main([
                "--dem", str(source),
                "--source-manifest", str(manifest_path),
                "--bounds", ",".join(str(v) for v in bounds),
                "--out-dir", str(out), "--heightmap-size", "33",
            ])
            self.assertEqual(code, 0)

            meta = json.loads((out / "mango_terrain_meta.json").read_text("utf-8"))
            self.assertEqual(meta["dem_backend"], "rasterio")
            self.assertEqual(meta["source_status"], "PUBLIC_DEM_SITE_UNCONFIRMED")
            self.assertEqual(meta["site_status"], "SITE_UNCONFIRMED")
            self.assertFalse(meta["bounds_known"])
            self.assertFalse(meta["bounds_utm"]["known"])
            self.assertFalse(meta["bounds_utm"]["bounds_known"])
            self.assertEqual(meta["source_dem_sha256"], source_sha)
            self.assertEqual(meta["input_sha256_status"], "MATCHED_DOWNLOAD_MANIFEST")
            self.assertEqual(meta["source_manifest"]["source"]["url"],
                             "https://example.invalid/small_dem.tif")
            self.assertGreaterEqual(meta["nodata_cells_filled"], 1)
            self.assertEqual(meta["nodata_fill_method"], "median")
            self.assertFalse(meta["nodata"]["filled_areas_are_measured"])
            self.assertTrue(any("NODATA_FILLED" in w for w in meta["warnings"]))
            self.assertTrue(any("不是实测高程" in w for w in meta["warnings"]))

            with np.load(out / "elevation_grid.npz") as grid:
                self.assertEqual(str(grid["crs"]), "EPSG:32647")
                self.assertEqual(str(grid["data_origin"]), "REAL_DEM")
                self.assertFalse(bool(grid["bounds_known"]))
                self.assertEqual(str(grid["source_status"]),
                                 "PUBLIC_DEM_SITE_UNCONFIRMED")
                self.assertEqual(str(grid["site_status"]), "SITE_UNCONFIRMED")
                self.assertEqual(str(grid["source_url"]),
                                 "https://example.invalid/small_dem.tif")
                self.assertEqual(str(grid["source_dem_sha256"]), source_sha)
                self.assertEqual(int(grid["nodata_cells_filled"]),
                                 meta["nodata_cells_filled"])
                self.assertEqual(int(grid["grid_cells_total"]), 33 * 33)
                self.assertEqual(int(grid["nodata_cells_total"]),
                                 meta["nodata_cells_filled"])
                self.assertEqual(str(grid["row0"]), "SOUTH")
                self.assertEqual(str(grid["col0"]), "WEST")
                self.assertEqual(int(grid["nodata_filled_areas_are_measured"]), 0)
                elevation = grid["elevation"]
                self.assertEqual(elevation.shape, (33, 33))
                self.assertTrue(np.isfinite(elevation).all())
                self.assertLess(float(elevation[0].mean()), float(elevation[-1].mean()))
                self.assertAlmostEqual(float(grid["origin_e"]), bounds[0], places=3)
                self.assertAlmostEqual(float(grid["origin_n"]), bounds[1], places=3)

            check_spec = importlib.util.spec_from_file_location(
                "mango_check_scene_rasterio_test", SOURCE_ROOT / "dem" / "check_scene.py")
            check_scene = importlib.util.module_from_spec(check_spec)
            assert check_spec.loader is not None
            check_spec.loader.exec_module(check_scene)
            report = out / "check.json"
            self.assertEqual(check_scene.main([
                str(out / "mango_terrain.sdf"), "--json-report", str(report)]), 0)
            self.assertTrue(json.loads(report.read_text("utf-8"))["passed"])

            # 显式确认仅改变范围状态；清单来源与原始 bounds_known 不被改写。
            confirmed_out = root / "out_confirmed"
            self.assertEqual(self.module.main([
                "--dem", str(source), "--source-manifest", str(manifest_path),
                "--bounds", ",".join(str(v) for v in bounds),
                "--bounds-known", "--out-dir", str(confirmed_out),
                "--heightmap-size", "33",
            ]), 0)
            confirmed_meta = json.loads(
                (confirmed_out / "mango_terrain_meta.json").read_text("utf-8"))
            self.assertTrue(confirmed_meta["bounds_known"])
            self.assertEqual(confirmed_meta["source_status"],
                             "PUBLIC_DEM_SITE_UNCONFIRMED")
            self.assertEqual(confirmed_meta["site_status"],
                             "SITE_BOUNDS_USER_CONFIRMED")
            self.assertEqual(confirmed_meta["site_confirmation_status"],
                             "BOUNDS_ONLY_USER_CONFIRMED")
            self.assertEqual(confirmed_meta["bounds_utm"]["status"], "KNOWN")
            self.assertEqual(confirmed_meta["source_manifest"]["bounds_known"], False)


if __name__ == "__main__":
    unittest.main()
